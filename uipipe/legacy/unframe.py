"""Take the shared frame (and dark backing) off a set of item icons, so items sit bare on any card like in the
mockup. The frame is learned from the set itself: pixels that look the same on most icons (low spread across the
set) are frame; what differs from icon to icon is the item.

    python -m uipipe.unframe <icon_folder> [--out <folder>] [--preview sheet.png]

Originals are never overwritten unless --out equals the input (then *.orig.png copies are kept).
Lesson (Merge Fate Merchant): the mockup shows bare, glowing items; the game's 64 item PNGs each carry a dark
square frame, the biggest visual gap between the live screen and the reference."""
import argparse
import glob
import os
import shutil

import cv2
import numpy as np


def learn(ims, groups):
    models = {}
    for g in set(groups):
        st = np.stack([im.astype(np.float32) for im, gg in zip(ims, groups) if gg == g])
        if len(st) < 5:
            continue
        med = np.median(st, axis=0)
        mad = np.median(np.abs(st - med), axis=0)
        spread = mad[:, :, :3].mean(axis=2)
        frame = (spread < 10) & (med[:, :, 3] > 128)
        frame = cv2.morphologyEx(frame.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) > 0
        models[g] = (med, frame)
    return models


def strip(im, med, frame, t0=14.0, t1=40.0):
    lab = cv2.cvtColor(im[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32)
    mlab = cv2.cvtColor(np.clip(med[:, :, :3], 0, 255).astype(np.uint8), cv2.COLOR_BGR2LAB).astype(np.float32)
    d = np.linalg.norm(lab - mlab, axis=2)
    keep = np.clip((d - t0) / (t1 - t0), 0, 1)  # far from the shared frame/backing colour -> item
    keep = np.where(frame, keep, 1.0)
    keep = cv2.GaussianBlur(keep, (3, 3), 0)
    out = im.copy()
    out[:, :, 3] = (im[:, :, 3].astype(np.float32) * keep).astype(np.uint8)
    # tiny leftovers of the frame (rivets, corner bits) -> drop components not touching the item mass
    a = (out[:, :, 3] > 40).astype(np.uint8)
    n, l, st, _ = cv2.connectedComponentsWithStats(a, 8)
    if n > 2:
        big = 1 + int(np.argmax(st[1:, 4]))
        for i in range(1, n):
            if i != big and st[i, 4] < 0.02 * st[big, 4]:
                out[:, :, 3][l == i] = 0
    return out


def grabcut_item(im, inset=0.12, band=0.07, iters=5):
    """Item vs frame+backing by GrabCut: the outer band is surely background (frame), the inner box is 'probably
    item'. Colour models separate the item from the dark backing even though every icon's frame is drawn a bit
    differently (median frame model failed: Gemini redraws the frame per icon)."""
    h, w = im.shape[:2]
    bgr = im[:, :, :3].copy()
    a0 = im[:, :, 3]
    bgr[a0 < 30] = (30, 28, 26)
    mask = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    x0, y0, x1, y1 = int(w * inset), int(h * inset), int(w * (1 - inset)), int(h * (1 - inset))
    mask[y0:y1, x0:x1] = cv2.GC_PR_FGD
    b = int(min(h, w) * band)
    mask[:b, :] = mask[-b:, :] = cv2.GC_BGD
    mask[:, :b] = mask[:, -b:] = cv2.GC_BGD
    mask[a0 < 30] = cv2.GC_BGD
    # the dark backing inside the frame: seed it from the four inner corners and grow it over pixels of the
    # same colour; it reaches around the item, so GrabCut cannot call it "item"
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    c = int(min(h, w) * 0.07)
    i0 = int(min(h, w) * 0.095)
    seeds = [(i0, i0), (i0, w - i0 - c), (h - i0 - c, i0), (h - i0 - c, w - i0 - c)]
    corner_px = np.concatenate([lab[y:y + c, x:x + c].reshape(-1, 3) for y, x in seeds])
    backing = np.median(corner_px, axis=0)
    near = (np.linalg.norm(lab - backing, axis=2) < 13).astype(np.uint8)
    n_, l_, _, _ = cv2.connectedComponentsWithStats(near, 4)
    grow = np.zeros((h, w), bool)
    for y, x in seeds:
        for lab_id in np.unique(l_[y:y + c, x:x + c]):
            if lab_id:
                grow |= l_ == lab_id
    if grow.mean() < 0.85:  # not the whole icon (a dark item on a dark backing would be eaten)
        mask[grow & (mask != cv2.GC_BGD)] = cv2.GC_PR_BGD
        for y, x in seeds:
            mask[y:y + c, x:x + c] = cv2.GC_BGD
    # bright or saturated pixels well inside are surely item
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    sure = ((hsv[:, :, 2] > 150) | (hsv[:, :, 1] > 120)) & (mask == cv2.GC_PR_FGD)
    mask[sure] = cv2.GC_FGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(bgr, mask, None, bgd, fgd, iters, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return im
    fg = ((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)).astype(np.float32)
    fg = cv2.GaussianBlur(fg, (5, 5), 0)
    n, l, st, _ = cv2.connectedComponentsWithStats((fg > 0.5).astype(np.uint8), 8)
    if n > 2:
        big = 1 + int(np.argmax(st[1:, 4]))
        for i in range(1, n):
            if i != big and st[i, 4] < 0.03 * st[big, 4]:
                fg[l == i] = 0
    out = im.copy()
    out[:, :, 3] = (a0.astype(np.float32) * np.clip(fg, 0, 1)).astype(np.uint8)
    return out


def isnet_item(im, session, band=0.06):
    """rembg IS-Net (CPU, ~1-3 s/icon, weights from GitHub releases): best on dark items on dark backings, where
    colour rules fail (Merge Fate: chainmail, daggers, flails survived only with this). The outer band is the
    frame on every icon, so it is cleared afterwards."""
    from rembg import remove
    h, w = im.shape[:2]
    bgr = im[:, :, :3].copy()
    if im.shape[2] == 4:
        bgr[im[:, :, 3] < 30] = (30, 28, 26)
    o = np.array(remove(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), session=session))
    a = o[:, :, 3].astype(np.float32)
    b = int(min(h, w) * band)
    a[:b, :] = a[-b:, :] = 0
    a[:, :b] = a[:, -b:] = 0
    if im.shape[2] == 4:
        a = np.minimum(a, im[:, :, 3].astype(np.float32))
    a[a < 70] = 0  # faint halo of the dark backing left by the soft matte
    n, l, st, _ = cv2.connectedComponentsWithStats((a > 40).astype(np.uint8), 8)
    if n > 2:
        big = 1 + int(np.argmax(st[1:, 4]))
        for i in range(1, n):
            if i != big and st[i, 4] < 0.02 * st[big, 4]:
                a[l == i] = 0
    out = np.dstack([im[:, :, :3], a.astype(np.uint8)])
    return refit(out)


def refit(rgba, fill=0.9):
    """With the frame gone the item floats small in the middle: crop to the item and scale it to fill the square
    (Merchant lesson: the ring shrank to a dot)."""
    h, w = rgba.shape[:2]
    ys, xs = np.nonzero(rgba[:, :, 3] > 40)
    if len(xs) == 0:
        return rgba
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    crop = rgba[y0:y1, x0:x1]
    k = fill * min(w / crop.shape[1], h / crop.shape[0])
    k = min(k, 1.6)
    c = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    out = np.zeros_like(rgba)
    oy, ox = (h - c.shape[0]) // 2, (w - c.shape[1]) // 2
    out[oy:oy + c.shape[0], ox:ox + c.shape[1]] = c
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--out")
    ap.add_argument("--preview")
    ap.add_argument("--method", default="isnet", choices=["isnet", "grabcut"], help="isnet needs `pip install rembg[cpu]`")
    a = ap.parse_args()
    fs = sorted(f for f in glob.glob(os.path.join(a.folder, "*.png")) if not f.endswith(".orig.png"))
    ims = [cv2.imread(f, cv2.IMREAD_UNCHANGED) for f in fs]
    size = max(set(im.shape[:2] for im in ims), key=lambda s: sum(im.shape[:2] == s for im in ims))
    use = [(f, im) for f, im in zip(fs, ims) if im.shape[:2] == size and im.shape[2] == 4]
    h, w = size
    groups = [int(im[int(h * .23), int(w * .23), 3] > 200) for _, im in use]  # dark backing or open frame
    models = learn([im for _, im in use], groups)
    out = a.out or a.folder
    os.makedirs(out, exist_ok=True)
    tiles = []
    session = None
    if a.method == "isnet":
        try:
            from rembg import new_session
            session = new_session("isnet-general-use")
        except Exception as ex:
            print("rembg yok (%s), grabcut kullanılıyor" % ex)
    for (f, im), g in zip(use, groups):
        r = isnet_item(im, session) if session is not None else grabcut_item(im)
        dst = os.path.join(out, os.path.basename(f))
        if os.path.abspath(dst) == os.path.abspath(f):
            shutil.copy(f, os.path.splitext(f)[0] + ".orig.png")
        cv2.imwrite(dst, r)
        if a.preview and len(tiles) < 24:
            bg = np.full((h, w, 3), (40, 36, 34), np.float32)
            al = r[:, :, 3:] / 255.0
            tiles.append(np.hstack([im[:, :, :3], (r[:, :, :3] * al + bg * (1 - al)).astype(np.uint8)]))
    if a.preview and tiles:
        rows = [np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles) - len(tiles) % 3, 3)]
        cv2.imwrite(a.preview, cv2.resize(np.vstack(rows), None, fx=0.5, fy=0.5))
    print("unframed %d icons -> %s" % (len(use), out))


if __name__ == "__main__":
    main()
