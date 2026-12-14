"""Cut elements out of the reference: remove baked text/content, build 9-slice textures."""
import cv2
import numpy as np

from .. import inpaint as _inp


def auto_margins(w, h):
    """Default 9-slice border: a quarter of the short side, clamped. Override per element in the spec."""
    m = int(np.clip(round(0.25 * min(w, h)), 8, 64))
    return (m, m, m, m)


def rect_mask(shape, rects, grow=2):
    m = np.zeros(shape[:2], np.uint8)
    for x0, y0, x1, y1 in rects:
        m[max(0, y0 - grow):y1 + grow, max(0, x0 - grow):x1 + grow] = 255
    return m


def text_pixels_mask(crop, rects, thresh=125, grow=3):
    """Bright text pixels inside the given OCR rects (local coords) -> mask."""
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    m = np.zeros(g.shape, np.uint8)
    for x0, y0, x1, y1 in rects:
        x0, y0 = max(0, x0 - 2), max(0, y0 - 2)
        m[y0:y1 + 2, x0:x1 + 2] = np.maximum(m[y0:y1 + 2, x0:x1 + 2], (g[y0:y1 + 2, x0:x1 + 2] > thresh) * 255)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1))
    return cv2.dilate(m, k)


def clean_crop(img, box, child_boxes=(), text_boxes=(), mode="rect", glyphs=None):
    """Crop `box`; remove children (rect masks) and text (bright-pixel masks), inpaint.
    mode 'rect' masks whole text rects (dark panels with art behind), 'pixels' only the glyph pixels."""
    x0, y0, x1, y1 = box
    crop = img[y0:y1, x0:x1].copy()
    loc = lambda b: (b[0] - x0, b[1] - y0, b[2] - x0, b[3] - y0)
    mask = rect_mask(crop.shape, [loc(b) for b in child_boxes], 2) if child_boxes else np.zeros(crop.shape[:2], np.uint8)
    if text_boxes:
        if mode == "rect":
            mask = np.maximum(mask, rect_mask(crop.shape, [loc(b) for b in text_boxes], 2))
        elif glyphs is not None:  # measured glyph pixels (+outline/shadow), restricted to these text boxes
            sel = rect_mask(crop.shape, [loc(b) for b in text_boxes], 6)
            mask = np.maximum(mask, np.where(sel > 0, glyphs[y0:y1, x0:x1], 0).astype(np.uint8))
        else:
            mask = np.maximum(mask, text_pixels_mask(crop, [loc(b) for b in text_boxes]))
    if mask.any():
        crop = _inp.inpaint(crop, mask)
    return crop, mask


def _blend_to_flat(tex, margins, band_inner, flat, falloff=12, corner_r=(54, 14)):
    h, w = tex.shape[:2]
    l, t, r, b = margins
    out = tex.astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.minimum.reduce([xx, yy, w - 1 - xx, h - 1 - yy])
    wgt = np.clip((d - band_inner) / falloff, 0, 1)
    scale = min(l, t, r, b) / 52.0  # corner blend radius scales with the margin
    for cx0, cy0, inx, iny in ((0, 0, xx < l, yy < t), (w - 1, 0, xx >= w - r, yy < t),
                               (0, h - 1, xx < l, yy >= h - b), (w - 1, h - 1, xx >= w - r, yy >= h - b)):
        sq = inx & iny
        rr = np.sqrt((xx - cx0) ** 2 + (yy - cy0) ** 2)
        cw = np.clip((rr - corner_r[0] * scale) / (corner_r[1] * scale + 1e-6), 0, 1)
        wgt[sq] = cw[sq]
    wgt = wgt[..., None]
    return (out * (1 - wgt) + np.array(flat, np.float32)[None, None, :] * wgt).astype(np.uint8)


def flat_colour(clean, margins, content_mask):
    """Median colour of the interior (outside the border ring and outside removed content)."""
    h, w = clean.shape[:2]
    l, t, r, b = margins
    valid = np.zeros((h, w), bool)
    valid[t:h - b, l:w - r] = True
    valid &= content_mask == 0
    px = clean[valid]
    if len(px) < 50:
        px = clean[t:h - b, l:w - r].reshape(-1, 3)
    return np.median(px, axis=0)


def make_ninepatch(clean, margins, content_mask, band=None, src_dx=0, blend=True):
    """Assemble a compact 9-slice texture (corners + stretchable bands + flat centre)."""
    ch, cw = clean.shape[:2]
    l, t, r, b = margins
    bw = band or int(np.clip(min(cw - l - r, ch - t - b) - 2, 16, 64))
    cx, cy = cw // 2 + src_dx, ch // 2
    cx = int(np.clip(cx, l + bw // 2, cw - r - bw // 2))
    cy = int(np.clip(cy, t + bw // 2, ch - b - bw // 2))
    tw, th = l + bw + r, t + bw + b
    tex = np.zeros((th, tw, clean.shape[2]), np.uint8)
    tex[:t, :l] = clean[:t, :l]
    tex[:t, tw - r:] = clean[:t, cw - r:]
    tex[th - b:, :l] = clean[ch - b:, :l]
    tex[th - b:, tw - r:] = clean[ch - b:, cw - r:]
    xs = slice(cx - bw // 2, cx - bw // 2 + bw)
    ys = slice(cy - bw // 2, cy - bw // 2 + bw)
    tex[:t, l:l + bw] = clean[:t, xs]
    tex[th - b:, l:l + bw] = clean[ch - b:, xs]
    tex[t:t + bw, :l] = clean[ys, :l]
    tex[t:t + bw, tw - r:] = clean[ys, cw - r:]
    tex[t:t + bw, l:l + bw] = clean[ys, xs]
    if blend:
        flat = flat_colour(clean[:, :, :3], margins, content_mask)
        ring = max(10, int(min(margins) * 0.75))
        tex[:, :, :3] = _blend_to_flat(tex[:, :, :3], margins, ring, flat)
    return tex


def bright_colour(img, box, pct=92):
    """Text colour: mean of the brightest pixels in the box, returned as RGB floats 0..1."""
    x0, y0, x1, y1 = box
    sub = img[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
    lum = sub.mean(1)
    sel = sub[lum >= np.percentile(lum, pct)]
    return [round(float(v), 3) for v in sel.mean(0)[::-1] / 255.0]


# ---------------------------------------------------------------- alpha / geometry (no ML models needed)
def grabcut_alpha(crop, inner=(0.10, 0.15, 0.90, 0.73), sure=(0.18, 0.29, 0.82, 0.62), iters=6, soften=1.2):
    """Matte for an ornate plate: GrabCut seeded with fractions of the crop (probable / sure foreground)."""
    h, w = crop.shape[:2]
    m = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    m[:3, :] = m[-3:, :] = cv2.GC_BGD
    m[:, :3] = m[:, -3:] = cv2.GC_BGD
    f = lambda fr: (int(fr[0] * w), int(fr[1] * h), int(fr[2] * w), int(fr[3] * h))
    x0, y0, x1, y1 = f(inner)
    m[y0:y1, x0:x1] = cv2.GC_PR_FGD
    x0, y0, x1, y1 = f(sure)
    m[y0:y1, x0:x1] = cv2.GC_FGD
    cv2.grabCut(crop, m, None, np.zeros((1, 65)), np.zeros((1, 65)), iters, cv2.GC_INIT_WITH_MASK)
    a = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)).astype(np.float32)
    return np.clip(cv2.GaussianBlur(a, (0, 0), soften), 0, 1)


def circle_alpha(h, w, R, feather=1.5):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt((xx - (w - 1) / 2) ** 2 + (yy - (h - 1) / 2) ** 2)
    return np.clip((R - d) / feather + 0.5, 0, 1)


def to_bgra(bgr, alpha):
    return np.dstack([bgr, (np.clip(alpha, 0, 1) * 255).astype(np.uint8)])


def warp_quad(img, pts):
    """Perspective-unwarp a (possibly rotated) card. pts = TL, TR, BR, BL. Returns (upright crop, centre, angle_rad)."""
    p = np.array(pts, np.float32)
    w = int(round(np.linalg.norm(p[1] - p[0])))
    h = int(round(np.linalg.norm(p[3] - p[0])))
    M = cv2.getPerspectiveTransform(p, np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32))
    out = cv2.warpPerspective(img, M, (w, h), flags=cv2.INTER_CUBIC)
    ang = float(np.arctan2(p[1][1] - p[0][1], p[1][0] - p[0][0]))
    return out, p.mean(0), ang


def symbol_icon(img, button_box, sym_box, t0=14, t1=42):
    """Cut a symbol (+, -, arrow) out of a button as an RGBA icon: alpha from the colour distance to the
    plate colour around it. Icon buttons in games keep the symbol as Button.icon, not as text."""
    x0, y0, x1, y1 = sym_box
    pad = 4
    crop = img[y0 - pad:y1 + pad, x0 - pad:x1 + pad]
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    ring = np.ones(crop.shape[:2], bool)
    ring[pad + 2:-pad - 2, pad + 2:-pad - 2] = False
    plate = np.median(lab[ring], axis=0)
    d = np.linalg.norm(lab - plate, axis=2)
    a = np.clip((d - t0) / (t1 - t0), 0, 1)
    a = cv2.GaussianBlur(a, (3, 3), 0)
    n, lbl, st, _ = cv2.connectedComponentsWithStats((a > 0.5).astype(np.uint8), 8)
    if n > 1:  # keep the biggest blob (the symbol), drop rivets at the edges
        k = 1 + int(np.argmax(st[1:, 4]))
        keepm = cv2.dilate((lbl == k).astype(np.uint8), np.ones((5, 5), np.uint8))
        a = a * keepm
    return to_bgra(crop, a)


def plate_silhouette(img, box, grow=(0.12, 0.9, 0.12, 0.6), iters=8, R=None):
    """Alpha of an ornate plate (spikes, crests, chains) around its rectangular body, by GrabCut seeded with
    the body as foreground and the far border as background. Returns (region, alpha uint8 0/255)."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if R is None:
        R = [max(0, x0 - int(grow[0] * w)), max(0, y0 - int(grow[1] * h)), min(W, x1 + int(grow[2] * w)), min(H, y1 + int(grow[3] * h))]
    crop = img[R[1]:R[3], R[0]:R[2]]
    m = np.full(crop.shape[:2], cv2.GC_PR_BGD, np.uint8)
    bx = [x0 - R[0], y0 - R[1], x1 - R[0], y1 - R[1]]
    m[bx[1]:bx[3], bx[0]:bx[2]] = cv2.GC_PR_FGD
    m[bx[1] + 6:bx[3] - 6, bx[0] + 6:bx[2] - 6] = cv2.GC_FGD
    m[:3, :] = cv2.GC_BGD
    m[-3:, :] = cv2.GC_BGD
    m[:, :3] = cv2.GC_BGD
    m[:, -3:] = cv2.GC_BGD
    cv2.grabCut(crop, m, None, np.zeros((1, 65)), np.zeros((1, 65)), iters, cv2.GC_INIT_WITH_MASK)
    a = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)).astype(np.uint8)
    a = cv2.morphologyEx(a, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(a, 8)  # keep what is attached to the body
    body_lbl = lbl[(bx[1] + bx[3]) // 2, (bx[0] + bx[2]) // 2]
    a = (lbl == body_lbl).astype(np.uint8) if body_lbl else a
    a[bx[1]:bx[3], bx[0]:bx[2]] = 1
    return R, a * 255


def ornate_plate(img, box, text_mask, margins, grow=(0.10, 0.55, 0.10, 0.45), feather=10):
    """Ornate plate -> (9-slice BGRA texture, texture margins, region, ornaments=[]).
    The plate is cut with everything around it (spikes, crests, chains) and a feathered edge, because a
    rectangle of the same scene blends into the background far better than a wrong silhouette.
    The stretch band is the column window where the image changes least horizontally, so resizing the plate
    repeats plain metal instead of smearing an ornament."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    R = [max(0, x0 - int(grow[0] * w)), max(0, y0 - int(grow[1] * h)), min(W, x1 + int(grow[2] * w)), min(H, y1 + int(grow[3] * h))]
    crop = img[R[1]:R[3], R[0]:R[2]].copy()
    tm = cv2.dilate(text_mask[R[1]:R[3], R[0]:R[2]], np.ones((5, 5), np.uint8))
    if tm.any():
        crop = _inp.inpaint(crop, tm)
    ch, cw = crop.shape[:2]
    yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
    d = np.minimum.reduce([xx, yy, cw - 1 - xx, ch - 1 - yy])
    alpha = np.clip(d / feather, 0, 1)
    l, t, r, b = margins
    bx = [x0 - R[0], y0 - R[1], x1 - R[0], y1 - R[1]]
    band = 32
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
    E = np.abs(np.diff(g, axis=1)).mean(0)
    E = np.append(E, E[-1])
    # side margins: the ornamented ends (spikes, scrolls) have high horizontal detail; the margin must reach
    # past them to where the plain middle starts, or they would be stretched away
    Es = np.convolve(E, np.ones(9) / 9, mode="same")
    plain = np.median(Es[bx[0] + (bx[2] - bx[0]) // 3: bx[2] - (bx[2] - bx[0]) // 3]) * 1.35
    tcols = tm.any(0)
    lm = bx[0] + l
    while lm < cw // 2 - band and (Es[lm] > plain or tcols[lm]) and lm < bx[0] + (bx[2] - bx[0]) // 3:
        lm += 1
    rm = bx[2] - r
    while rm > cw // 2 + band and (Es[rm] > plain or tcols[rm]) and rm > bx[2] - (bx[2] - bx[0]) // 3:
        rm -= 1
    M = [lm, bx[1] + t, cw - rm, ch - bx[3] + b]
    E = E + 50 * tcols  # never take the band through erased text
    best, cx = None, cw // 2
    for x in range(M[0], cw - M[2] - band):
        e = E[x:x + band].sum() + 0.5 * abs(g[:, x] - g[:, x + band]).mean() * band / 8  # seamless repeat
        if best is None or e < best:
            best, cx = e, x + band // 2
    # above/below the body in the stretch zone: transparent (stretched background would smear), except
    # ornaments (crests, chains) found by the silhouette, which become separate sprites
    _, sil = plate_silhouette(img, box, R=R)
    zone = np.zeros((ch, cw), np.uint8)
    zone[:, M[0]:cw - M[2]] = 1
    zone[bx[1]:bx[3], :] = 0
    alpha[zone > 0] = 0
    orn = ((sil > 0) & (zone > 0)).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(orn, 8)
    ornaments = []
    for i in range(1, n):
        x, y, w_, h_, ar = st[i]
        if ar < 60:
            continue
        pm = cv2.GaussianBlur((lbl == i).astype(np.float32), (3, 3), 0)
        sub = np.dstack([crop, (pm * 255).astype(np.uint8)])[y:y + h_, x:x + w_]
        ornaments.append((sub, [R[0] + x, R[1] + y, R[0] + x + w_, R[1] + y + h_]))
    rgba = np.dstack([crop, (alpha * 255).astype(np.uint8)])
    tex = make_ninepatch(rgba, M, None, band=band, src_dx=cx - cw // 2, blend=False)
    return tex, M, R, ornaments


def progress_bar(img, box, glyphs=None, border=4):
    """A drawn progress bar -> (under texture, progress texture, value 0..1, border px).
    Fill colour = the leftmost inner columns; fill end = last column (from the left) where most non-text pixels
    still have that colour. The under texture is the bar with the fill replaced by the empty trough, the
    progress texture the bar completely filled; Godot's TextureProgressBar does the rest."""
    x0, y0, x1, y1 = box
    raw = img[y0:y1, x0:x1].copy()
    gm = cv2.dilate(glyphs[y0:y1, x0:x1], np.ones((3, 3), np.uint8), iterations=1) if glyphs is not None \
        else np.zeros(raw.shape[:2], np.uint8)
    crop = _inp.inpaint(raw, gm) if gm.any() else raw
    h, w = crop.shape[:2]
    b = border
    inner = crop[b:h - b, b:w - b]
    inner_raw = raw[b:h - b, b:w - b]  # measure on real pixels: inpainting smears the fill colour into the text
    lab = cv2.cvtColor(inner_raw, cv2.COLOR_BGR2LAB).astype(np.float32)
    fill = np.median(lab[:, 1:5].reshape(-1, 3), axis=0)
    empty = np.median(lab[:, -6:-1].reshape(-1, 3), axis=0)
    if np.linalg.norm(fill[1:] - empty[1:]) < 10:  # no coloured fill (or completely full)
        return None
    txt = gm[b:h - b, b:w - b] > 0
    # judge by colour (a,b), not lightness: white value text over the fill must not count as fill
    ab, fab, eab = lab[:, :, 1:], fill[1:], empty[1:]
    hue = np.arctan2(ab[:, :, 1] - 128, ab[:, :, 0] - 128)
    fh = np.arctan2(fab[1] - 128, fab[0] - 128)
    dh = np.abs(np.angle(np.exp(1j * (hue - fh))))
    close = (np.linalg.norm(ab - 128, axis=2) > 0.25 * np.linalg.norm(fab - 128)) & (dh < np.radians(40))
    # text sits in the middle rows; the fill shows above and below it, so judge each column by its edge rows
    edge = np.maximum(close[[0, 1]].mean(0), close[[-2, -1]].mean(0))
    end, gap = 0, 0
    for x in range(inner.shape[1]):
        if edge[x] >= 0.5:
            end, gap = x + 1, 0
        else:
            gap += 1
            if gap > 3:
                break
    value = end / inner.shape[1]
    # rebuild clean textures instead of copying pixels (the value text sits on top of both states):
    # frame ring from the reference, inner = one vertical profile tiled across
    ih, iw = inner.shape[:2]
    empty_prof = np.median(inner_raw[:, -5:-1].astype(np.float32), axis=1)
    fill_prof = np.zeros((ih, 3), np.float32)
    for r in range(ih):
        sel = inner_raw[r, 1:max(2, end - 1)][close[r, 1:max(2, end - 1)]]
        fill_prof[r] = np.median(sel, axis=0) if len(sel) >= 3 else np.median(inner_raw[:, 1:5].reshape(-1, 3), axis=0)
    under = raw.copy()
    progress = raw.copy()
    under[b:h - b, b:w - b] = np.repeat(empty_prof[:, None], iw, axis=1).astype(np.uint8)
    progress[b:h - b, b:w - b] = np.repeat(fill_prof[:, None], iw, axis=1).astype(np.uint8)
    return under, progress, round(value, 3), b


def icon_matte(crop_bgr, ring=4, t0=10.0, t1=34.0):
    """Icon drawn on a fairly flat panel interior -> soft alpha by colour distance from that interior (median of
    the crop's border ring). Glows keep partial alpha. Returns BGRA, or None if the border is not flat enough to
    trust (then the rectangle crop stays). Lesson (Merchant): rectangular icon crops showed dark boxes on cards."""
    h, w = crop_bgr.shape[:2]
    if min(h, w) < 3 * ring:
        return None
    lab = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    rim = np.concatenate([lab[:ring].reshape(-1, 3), lab[-ring:].reshape(-1, 3), lab[:, :ring].reshape(-1, 3), lab[:, -ring:].reshape(-1, 3)])
    bg = np.median(rim, axis=0)
    rd = np.linalg.norm(rim - bg, axis=1)
    if np.percentile(rd, 50) > 18:  # busy background (scene art): matting would eat the picture
        return None
    d = np.linalg.norm(lab - bg, axis=2)
    a = np.clip((d - t0) / (t1 - t0), 0, 1)
    a = cv2.GaussianBlur(a, (3, 3), 0)
    if a.mean() < 0.05:
        return None
    out = np.dstack([crop_bgr, (a * 255).astype(np.uint8)])
    return out


def icon_matte_ctx(img_bgr, box, crop_bgr, out_ring=8, t0=10.0, t1=34.0):
    """Like icon_matte, but the background colour comes from a ring just OUTSIDE the icon box (the panel's own
    interior), so icons whose glow touches their box edge still get a matte (Merchant potion/crystal lesson)."""
    H, W = img_bgr.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in box]
    X0, Y0, X1, Y1 = max(0, x0 - out_ring), max(0, y0 - out_ring), min(W, x1 + out_ring), min(H, y1 + out_ring)
    big = cv2.cvtColor(img_bgr[Y0:Y1, X0:X1], cv2.COLOR_BGR2LAB).astype(np.float32)
    m = np.ones(big.shape[:2], bool)
    m[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = False
    ring = big[m]
    if len(ring) < 20:
        return None
    bg = np.median(ring, axis=0)
    if np.percentile(np.linalg.norm(ring - bg, axis=1), 50) > 18:
        return None
    lab = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    a = np.clip((np.linalg.norm(lab - bg, axis=2) - t0) / (t1 - t0), 0, 1)
    a = cv2.GaussianBlur(a, (3, 3), 0)
    if a.mean() < 0.05 or a.mean() > 0.97:
        return None
    return np.dstack([crop_bgr, (a * 255).astype(np.uint8)])
