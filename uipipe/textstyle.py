"""Measure how a text line looks in the reference (ink box, colour, outline, shadow) and pick the closest font.

Everything is measured from pixels; nothing is guessed from the role name:
  glyph_mask   -> which pixels are letters (polarity picked automatically: light-on-dark or dark-on-light)
  measure      -> ink box, core colour, outline colour/size, drop shadow
  match_fonts  -> ranks a font library by shape similarity of the rendered string vs the ink mask
  fit_size     -> Godot font_size + letter spacing that reproduce the ink height and width
  label_box    -> where a top-aligned Godot Label must sit so its ink lands on the measured ink box
"""
import glob
import json
import os
import re
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_LIB = os.environ.get("UIPIPE_FONTS", os.path.join(os.path.dirname(__file__), "..", "fonts"))


def family_of(path):
    return re.split(r"[-\[]", os.path.basename(path))[0]


def has_chars(path, chars):
    from fontTools.ttLib import TTFont
    cm = TTFont(path, lazy=True).getBestCmap()
    return all(ord(c) in cm for c in chars)


def font_library(pool=None, require=None):
    """All library fonts, or only those whose family is in `pool`. A pool entry may be a style tag from
    fonts/catalog.json (fantasy, horror, cartoon, scifi, pixel, sans) or a family name."""
    files = sorted(glob.glob(os.path.join(FONT_LIB, "*.ttf")))
    if pool:
        cat_path = os.path.join(FONT_LIB, "catalog.json")
        cat = json.load(open(cat_path, encoding="utf-8")) if os.path.exists(cat_path) else {}
        fams = set()
        for p in pool:
            fams.update(cat.get(p, [p]))
        files = [f for f in files if family_of(f) in fams]
    if require:  # e.g. Turkish: a game font that cannot write "ğ ş İ" is no candidate
        files = [f for f in files if has_chars(f, require)]
    return files


@lru_cache(maxsize=4096)
def _font(path, size):
    return ImageFont.truetype(path, size)


# ---------------------------------------------------------------- pixels
def _otsu_masks(gray):
    t, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return (gray > t).astype(np.uint8), (gray <= t).astype(np.uint8)


def _holes(m):
    inv = (1 - m).astype(np.uint8)
    ff = np.zeros((m.shape[0] + 2, m.shape[1] + 2), np.uint8)
    for seed in ((0, 0), (m.shape[1] - 1, 0), (0, m.shape[0] - 1), (m.shape[1] - 1, m.shape[0] - 1)):
        if inv[seed[1], seed[0]]:
            cv2.floodFill(inv, ff, seed, 0)
    return inv


def _hollow_fix(m):
    """If the chosen class is a dark OUTLINE around light letters, the letters are its holes: return the holes
    (so the fill colour and the outline are measured the right way round)."""
    filled = m.copy()
    ff = np.zeros((m.shape[0] + 2, m.shape[1] + 2), np.uint8)
    inv = (1 - m).astype(np.uint8)
    cv2.floodFill(inv, ff, (0, 0), 0)  # inv now = holes only (background connected to the corner removed)
    holes = inv
    if holes.sum() > 0.7 * m.sum() and holes.sum() > 20:
        return holes
    return m


def glyph_mask(img, box, pad=4, core=None, text=None):
    """Return (mask, origin) for the letters inside an OCR box. The text class is the Otsu class
    that touches the crop border least (letters sit inside the box, background surrounds them)."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, box[0] - pad), max(0, box[1] - pad), min(W, box[2] + pad), min(H, box[3] + pad)
    crop = img[y0:y1, x0:x1]
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    best = None
    ch_h = crop.shape[0]

    def letter_like(m):
        n, _, st, _ = cv2.connectedComponentsWithStats(m, 8)
        hs = [st[i, 3] for i in range(1, n) if st[i, 4] >= 4]
        return float(np.median(hs)) / ch_h if hs else 0.0

    pad_t, pad_b = box[1] - y0, y1 - box[3]

    def clean(m):
        """Keep letter components: not background blobs glued to the border, not strips of frame,
        not pieces of the line above/below that reach into the padding."""
        n, lbl, st, _ = cv2.connectedComponentsWithStats(m, 8)
        keep = np.zeros_like(m)
        h, w = m.shape
        inner = [st[i, 4] for i in range(1, n) if not (st[i, 0] == 0 or st[i, 1] == 0 or st[i, 0] + st[i, 2] >= w or st[i, 1] + st[i, 3] >= h)]
        med_a = float(np.median(inner)) if inner else 0
        for i in range(1, n):
            tx, ty, tw, th_, ta = st[i]
            if (tx == 0 or ty == 0 or tx + tw >= w or ty + th_ >= h) and ta < 0.5 * med_a:
                continue  # frame rivets / slivers cut by the crop edge
            x, y, cw, chh, a = st[i]
            touches = x == 0 or y == 0 or x + cw >= w or y + chh >= h
            if a < 4 or (touches and (cw > 0.6 * w or chh > 0.9 * h)):
                continue
            if touches and chh < 0.3 * h and cw > 2 * chh:
                continue
            cy = y + chh / 2
            if cy < pad_t or cy > h - pad_b:
                continue
            keep[lbl == i] = 1
        return keep

    cands = []
    for ch in (lab[:, :, 0], cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 1]):
        for m in _otsu_masks(cv2.GaussianBlur(ch, (3, 3), 0)):
            cands.append((ch, m))
            holes = _holes(m)  # light letters inside a dark outline are holes of the outline class
            if holes.sum() > 20:
                cands.append((ch, holes))
    # top-hat: strokes brighter (or darker) than their local surroundings, robust to gradients and plates
    ks = max(7, int(0.6 * (box[3] - box[1]))) | 1
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks))
    for op in (cv2.MORPH_TOPHAT, cv2.MORPH_BLACKHAT):
        th = cv2.morphologyEx(lab[:, :, 0], op, se)
        if th.max() > 20:
            _, tm = cv2.threshold(cv2.GaussianBlur(th, (3, 3), 0), 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            cands.append((lab[:, :, 0], tm.astype(np.uint8)))
    # three-colour cases (white text over a coloured bar on a dark frame): each k-means colour is a candidate
    Z = cv2.GaussianBlur(lab, (3, 3), 0).reshape(-1, 3).astype(np.float32)
    if len(Z) >= 30:
        _, lb, _ = cv2.kmeans(Z, 3, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 2, cv2.KMEANS_PP_CENTERS)
        lb = lb.reshape(crop.shape[:2])
        for k in range(3):
            cands.append((lab[:, :, 0], (lb == k).astype(np.uint8)))
    for ch, m0 in cands:
        m = clean(m0)
        if m.sum() < 8:
            continue
        border = np.concatenate([m0[0], m0[-1], m0[:, 0], m0[:, -1]]).mean() * 0.5 + \
            np.concatenate([m[0], m[-1], m[:, 0], m[:, -1]]).mean() * 0.5
        fill = m0.mean()
        if fill < 0.04 or fill > 0.7:
            continue
        score = border - 0.15 * abs(float(ch[m > 0].mean()) - float(ch[m == 0].mean())) / 255
        score -= 0.8 * min(letter_like(m), 0.6)  # letters are tall components, counters/noise are not
        if text:  # about one component per printed character
            nch = len(re.sub(r"\s", "", text))
            ncomp = cv2.connectedComponents(m, connectivity=8)[0] - 1
            score += 0.4 * min(1.0, abs(ncomp - nch) / max(nch, 1))
        cb = core if core is not None else box  # where OCR says the text is
        cx0, cy0, cx1, cy1 = max(0, cb[0] - x0), max(0, cb[1] - y0), cb[2] - x0, cb[3] - y0
        sub = m[cy0:cy1, cx0:cx1]
        if sub.size:
            # letters cover most columns of the OCR box and most of its height; fragments and frame bits do not
            cov_x = (sub.sum(0) > 0).mean()
            rows = np.nonzero(sub.sum(1))[0]
            cov_y = (rows[-1] - rows[0] + 1) / sub.shape[0] if len(rows) else 0
            score -= 0.5 * cov_x + 0.3 * min(cov_y / 0.75, 1.0)
        if core is not None:  # OCR box inside a larger search area: text pixels concentrate there
            inside = sub.sum() / (m.sum() + 1e-6)
            score -= 0.6 * inside
        if os.environ.get("UIPIPE_DEBUG_MASK"):
            print("cand", round(score, 3), "border", round(border, 2), "cov", round(float(cov_x), 2), round(float(cov_y), 2), "fill", round(float(fill), 2))
        if best is None or score < best[0]:
            best = (score, m)
    if best is None:
        return np.zeros(crop.shape[:2], np.uint8), (x0, y0)
    return best[1], (x0, y0)


def ink_box(mask, origin):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    # robust to a few stray pixels
    x0, x1 = np.percentile(xs, 0.5), np.percentile(xs, 99.5)
    y0, y1 = np.percentile(ys, 1), np.percentile(ys, 99)
    return [int(x0) + origin[0], int(y0) + origin[1], int(x1) + 1 + origin[0], int(y1) + 1 + origin[1]]


def measure(img, box, core=None, text=None):
    """Ink box, fill colour, outline and shadow of one text line (BGR image, OCR box)."""
    mask, org = glyph_mask(img, box, core=core, text=text)
    ib = ink_box(mask, org)
    if ib is None:
        return None
    x0, y0 = org
    crop = img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]].astype(np.float32)
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    core = cv2.erode(mask, k3) if cv2.erode(mask, k3).sum() > 20 else mask
    fill = np.median(crop[core > 0], axis=0)
    # brightest/most saturated part of the fill (gradient text) – median is kept as the Godot colour
    ring1 = cv2.dilate(mask, k3, iterations=2) - mask
    ring2 = cv2.dilate(mask, k3, iterations=6) - cv2.dilate(mask, k3, iterations=3)
    bg = np.median(crop[ring2 > 0], axis=0) if ring2.any() else fill * 0
    lum = lambda c: float(0.114 * c[0] + 0.587 * c[1] + 0.299 * c[2])
    out = {"ink": ib, "colour": [round(float(fill[2]) / 255, 3), round(float(fill[1]) / 255, 3), round(float(fill[0]) / 255, 3)],
           "bg_lum": round(lum(bg) / 255, 3), "fill_lum": round(lum(fill) / 255, 3)}
    if ring1.any():
        rc = np.median(crop[ring1 > 0], axis=0)
        # an outline is a ring that is darker (or lighter) than BOTH the fill and the surrounding background
        if (lum(rc) < lum(fill) - 40 and lum(rc) < lum(bg) - 18) or (lum(rc) > lum(fill) + 40 and lum(rc) > lum(bg) + 18):
            size = 1
            for it in (2, 3, 4):
                rk = cv2.dilate(mask, k3, iterations=it) - cv2.dilate(mask, k3, iterations=it - 1)
                if rk.any() and abs(lum(np.median(crop[rk > 0], axis=0)) - lum(rc)) < 22:
                    size = it
            out["outline"] = {"size": size, "colour": [round(float(rc[2]) / 255, 3), round(float(rc[1]) / 255, 3), round(float(rc[0]) / 255, 3)]}
    # drop shadow: pixels just below-right of the glyphs are darker than those above-left
    sh = np.roll(np.roll(mask, 2, 0), 2, 1) & (1 - mask)
    hl = np.roll(np.roll(mask, -2, 0), -2, 1) & (1 - mask)
    if sh.sum() > 20 and hl.sum() > 20:
        d = lum(np.median(crop[hl > 0], axis=0)) - lum(np.median(crop[sh > 0], axis=0))
        if d > 25 and "outline" not in out:
            out["shadow"] = {"offset": [2, 2], "alpha": round(min(0.8, d / 120), 2)}
    # soft coverage (anti-aliasing kept): 0 = background, 1 = fill colour. Compared against anti-aliased
    # renders this judges stroke weight far better than a thresholded mask does at small sizes.
    L = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    den = lum(fill) - lum(bg)
    alpha = np.clip((L - lum(bg)) / den, 0, 1) if abs(den) > 15 else mask.astype(np.float32)
    near = cv2.dilate(mask, k3, iterations=2)
    out["_alpha"] = (alpha * near).astype(np.float32)
    out["_mask"], out["_org"] = mask, org
    return out


# ---------------------------------------------------------------- fonts
def render_mask(path, text, size=100):
    f = _font(path, size)
    l, t, r, b = f.getbbox(text, anchor="ls")
    w, h = r - l + 4, b - t + 4
    im = Image.new("L", (max(w, 1), max(h, 1)), 0)
    ImageDraw.Draw(im).text((2 - l, 2 - t), text, font=f, fill=255, anchor="ls")
    a = np.array(im)
    return (a > 127).astype(np.uint8), (l, t, r, b)


def _norm(mask, shape=(48, 256)):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return np.zeros(shape, np.float32)
    c = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    c = cv2.resize(c, (shape[1], shape[0]), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(c, (0, 0), 1.2)


def shape_score(ref_mask, path, text):
    """Soft Dice between the reference ink and the string rendered in `path` (both stretched to one box),
    minus a penalty for the aspect-ratio change the stretch needed (= letter spacing we'd have to fake)."""
    if not text.strip():
        return -1
    rm, (l, t, r, b) = render_mask(path, text)
    ys, xs = np.nonzero(ref_mask)
    if len(xs) == 0 or rm.sum() == 0:
        return -1
    ar_ref = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
    ry, rx = np.nonzero(rm)
    ar_f = (rx.max() - rx.min() + 1) / (ry.max() - ry.min() + 1)
    shp = (48, int(np.clip(48 * ar_ref, 24, 900)))
    a, bm = _norm(ref_mask, shp), _norm(rm, shp)
    dice = 2 * (a * bm).sum() / (a.sum() + bm.sum() + 1e-6)
    # stroke weight: ink fraction inside the box
    wa, wb = a.mean(), bm.mean()
    return float(dice - 0.35 * abs(np.log(ar_ref / ar_f)) - 0.6 * abs(wa - wb))


def match_fonts(samples, pool=None, top=5):
    """samples: [(ref_mask, text)] all of one role. Returns [(score, font_path)] best first."""
    res = []
    for p in font_library(pool):
        try:
            s = [shape_score(m, p, t) for m, t in samples]
        except Exception:
            continue
        res.append((float(np.mean(s)), p))
    res.sort(reverse=True)
    return res[:top]


def fit_size(path, text, ink_w, ink_h):
    """Godot font_size reproducing the ink height, and glyph spacing (px) reproducing the ink width."""
    _, (l, t, r, b) = render_mask(path, text, 100)
    size = max(8, int(round(100 * ink_h / max(1, b - t))))
    f = _font(path, size)
    l2, t2, r2, b2 = f.getbbox(text, anchor="ls")
    n = max(1, len(text) - 1)
    spacing = (ink_w - (r2 - l2)) / n
    # big positive spacing means the width did not come from the letters (a dropped space, an icon read as a
    # letter): cap it so one bad OCR read cannot stretch a label across its button (Merchant 'RATIONS18G')
    return size, float(np.clip(spacing, -4, max(2.0, 0.08 * size)))


def metrics(path, size):
    f = _font(path, size)
    asc, desc = f.getmetrics()
    return asc, desc


def label_geometry(path, size, text, ink, spacing=0.0):
    """Top-aligned Label rect so the rendered ink starts at ink[0], ink[1]. Returns (x, y, line_h, ink_w_at_size)."""
    f = _font(path, size)
    asc, desc = f.getmetrics()
    l, t, r, b = f.getbbox(text, anchor="ls")
    y = ink[1] - (asc + t)          # t is negative (above baseline)
    x = ink[0] - l
    return int(round(x)), int(round(y)), asc + desc, (r - l) + spacing * max(0, len(text) - 1)


def godot_like_mask(path, text, size, spacing):
    """Rasterise the string the way a Godot Label with glyph spacing would (per-glyph advance + spacing)."""
    f = _font(path, size)
    asc, desc = f.getmetrics()
    w = int(f.getlength(text) + abs(spacing) * len(text) + size)
    im = Image.new("L", (w, asc + desc + 8), 0)
    d = ImageDraw.Draw(im)
    x = size * 0.25
    for ch in text:
        d.text((x, 4 + asc), ch, font=f, fill=255, anchor="ls")
        x += f.getlength(ch) + spacing
    return (np.array(im) > 127).astype(np.uint8)


def _crop_ink(m):
    ys, xs = np.nonzero(m)
    if len(xs) == 0:
        return None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def render_score(ref_mask, path, text):
    """Dice between the reference ink and what Godot would draw after fit_size (same height, width via spacing).
    Spacing that has to be faked is penalised a little; nothing is stretched."""
    a = _crop_ink(ref_mask)
    if a is None or not text.strip():
        return -1
    ih, iw = a.shape
    size, sp = fit_size(path, text, iw, ih)
    b = _crop_ink(godot_like_mask(path, text, size, sp))
    if b is None:
        return -1
    H, W = max(ih, b.shape[0]), max(iw, b.shape[1])
    A = np.zeros((H, W), np.float32); B = np.zeros((H, W), np.float32)
    A[:ih, :iw] = a; B[:b.shape[0], :b.shape[1]] = b
    A, B = cv2.GaussianBlur(A, (0, 0), 0.8), cv2.GaussianBlur(B, (0, 0), 0.8)
    dice = 2 * (A * B).sum() / (A.sum() + B.sum() + 1e-6)
    return float(dice - 0.02 * abs(sp) * 10 / max(ih, 1) * 3)


def match_fonts(samples, pool=None, top=5, scorer=None):
    """samples: [(ref_mask, text)] for one role. Two-stage: cheap shape_score shortlist, then render_score."""
    files = font_library(pool)
    coarse = []
    for p in files:
        try:
            coarse.append((float(np.mean([shape_score(m, p, t) for m, t in samples])), p))
        except Exception:
            pass
    coarse.sort(reverse=True)
    fine = []
    for _, p in coarse[:40]:
        try:
            fine.append((float(np.mean([render_score(m, p, t) for m, t in samples])), p))
        except Exception:
            pass
    fine.sort(reverse=True)
    return fine[:top]


def stroke_width(m):
    """Median stroke thickness (px) of a binary glyph mask."""
    m = (m > 0).astype(np.uint8)
    if m.sum() < 10:
        return 0.0
    dt = cv2.distanceTransform(np.pad(m, 2), cv2.DIST_L2, 3)
    sk = cv2.ximgproc.thinning(np.pad(m, 2) * 255) if hasattr(cv2, "ximgproc") else None
    vals = dt[sk > 0] if sk is not None and (sk > 0).any() else dt[dt >= np.percentile(dt[dt > 0], 80)]
    return float(2 * np.median(vals) - 1)


def fit_style(path, text, ref_ink):
    """Parameters a Godot FontVariation needs so `text` in `path` covers ref_ink (cropped binary mask):
    size (ink height), glyph spacing (ink width) and embolden (stroke width).
    Calibrated in Godot 4.7: variation_transform does NOT change advances, so width is matched with
    spacing_glyph only; embolden e grows each stroke side by e*size/16 px."""
    ih, iw = ref_ink.shape
    _, (l, t, r, b) = render_mask(path, text, 100)
    gh, gw = max(1, b - t), max(1, r - l)
    if len(text.strip()) == 1 and gw > 1.8 * gh:  # "-" and similar: the long side is the reliable one
        size = max(8, int(round(100 * iw / gw)))
    else:
        size = max(8, int(round(100 * ih / gh)))
    f = _font(path, size)
    nat = max(1, f.getbbox(text, anchor="ls")[2] - f.getbbox(text, anchor="ls")[0])
    gaps = max(1, len(text) - 1)
    spacing = (iw - nat) / gaps
    if spacing < -1.5 and len(text) > 2:  # crushing letters (and word gaps) looks worse than slightly smaller text
        k = (iw + 1.5 * gaps) / nat  # size factor that leaves spacing at -1.5
        size = max(8, int(round(size * (k + 1) / 2)))  # split the difference between height and width
        f = _font(path, size)
        nat = max(1, f.getbbox(text, anchor="ls")[2] - f.getbbox(text, anchor="ls")[0])
        spacing = (iw - nat) / gaps
    # a wide positive spacing is almost never real letter-spacing: the measured width came from a dropped space or
    # an icon read as a letter (Merchant 'RATIONS18G' -> spacing 10 at 40 px, text ran off the button). Cap it.
    spacing = float(np.clip(spacing, -2, max(2.0, 0.08 * size)))
    gi = _crop_ink(godot_like_mask(path, text, size, 0))
    emb, dil = 0.0, 0
    if gi is not None:
        delta = stroke_width(ref_ink) - stroke_width(gi)
        if delta > 1.5:  # prefer a heavier static weight from the library; embolden only beyond that
            emb = float(np.clip(delta / 2 * 16 / size, 0, 1.5))
            dil = int(round(delta / 2))
    return {"size": size, "sx": 1.0, "spacing": int(round(spacing)), "embolden": round(emb, 2), "_dil": dil}


def styled_alpha(path, text, st):
    """Anti-aliased coverage of what Godot would draw (no threshold), cropped to its ink box."""
    f = _font(path, st["size"])
    asc, desc = f.getmetrics()
    w = int(f.getlength(text) + abs(st["spacing"]) * len(text) + st["size"])
    im = Image.new("L", (w, asc + desc + 8), 0)
    d = ImageDraw.Draw(im)
    x = st["size"] * 0.25
    for ch in text:
        d.text((x, 4 + asc), ch, font=f, fill=255, anchor="ls")
        x += f.getlength(ch) + st["spacing"]
    a = np.array(im).astype(np.float32) / 255
    if st.get("_dil"):
        a = cv2.dilate(a, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * st["_dil"] + 1,) * 2))
    ys, xs = np.nonzero(a > 0.5)
    if len(xs) == 0:
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def soft_score(ref_alpha, ref_mask, path, text):
    """Fuzzy Dice between the reference coverage and the anti-aliased render (aligned on the ink box)."""
    ys, xs = np.nonzero(ref_mask)
    if len(xs) == 0 or not text.strip():
        return -1
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    A0 = ref_alpha[y0:y1, x0:x1]
    st = fit_style(path, text, ref_mask[y0:y1, x0:x1])
    B0 = styled_alpha(path, text, st)
    if B0 is None:
        return -1
    H, W = max(A0.shape[0], B0.shape[0]), max(A0.shape[1], B0.shape[1])
    A = np.zeros((H, W), np.float32); B = np.zeros((H, W), np.float32)
    A[:A0.shape[0], :A0.shape[1]] = A0; B[:B0.shape[0], :B0.shape[1]] = B0
    A, B = cv2.GaussianBlur(A, (0, 0), 0.7), cv2.GaussianBlur(B, (0, 0), 0.7)
    fd = 2 * np.minimum(A, B).sum() / (A.sum() + B.sum() + 1e-6)
    r = np.corrcoef(cv2.resize(A.mean(1, keepdims=True), (1, 24)).ravel(), cv2.resize(B.mean(1, keepdims=True), (1, 24)).ravel())[0, 1]
    return float(fd + 0.3 * (0 if np.isnan(r) else r) - 0.012 * abs(st["spacing"]) * 24 / max(H, 12) - 0.05 * st["embolden"])


def styled_mask(path, text, st):
    m = godot_like_mask(path, text, st["size"], st["spacing"] / st["sx"])
    m = _crop_ink(m)
    if m is None:
        return None
    if st["sx"] != 1.0:
        m = (cv2.resize(m.astype(np.float32), (max(1, int(round(m.shape[1] * st["sx"]))), m.shape[0]), interpolation=cv2.INTER_AREA) > 0.5).astype(np.uint8)
    if st.get("_dil"):
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * st["_dil"] + 1, 2 * st["_dil"] + 1))
        m = cv2.dilate(m, k)
    return m


def render_score(ref_mask, path, text):
    a = _crop_ink(ref_mask)
    if a is None or not text.strip():
        return -1
    st = fit_style(path, text, a)
    b = styled_mask(path, text, st)
    if b is None:
        return -1
    H, W = max(a.shape[0], b.shape[0]), max(a.shape[1], b.shape[1])
    A = np.zeros((H, W), np.float32); B = np.zeros((H, W), np.float32)
    A[:a.shape[0], :a.shape[1]] = a; B[:b.shape[0], :b.shape[1]] = b
    A, B = cv2.GaussianBlur(A, (0, 0), 0.8), cv2.GaussianBlur(B, (0, 0), 0.8)
    dice = 2 * (A * B).sum() / (A.sum() + B.sum() + 1e-6)
    # distortion we had to apply costs a little: prefer fonts that already have the right proportions
    # faked spacing / weight cost a little: prefer fonts that already have the right proportions
    return float(dice - 0.012 * abs(st["spacing"]) * 24 / max(a.shape[0], 12) - 0.05 * st["embolden"])


def row_profile(m, n=24):
    a = _crop_ink(m)
    if a is None:
        return np.zeros(n)
    p = cv2.resize(a.astype(np.float32).mean(1, keepdims=True), (1, n), interpolation=cv2.INTER_AREA).ravel()
    return p / (p.mean() + 1e-6)


def _score_full(ref_mask, path, text, w_prof=0.35):
    """Pixel overlap (dice) + similarity of the horizontal ink profile. The profile is what tells serif from
    sans: serifs widen every letter at the cap line and the baseline, sans letters are uniform top to bottom."""
    a = _crop_ink(ref_mask)
    if a is None or not text.strip():
        return -1
    base = render_score(ref_mask, path, text)
    b = styled_mask(path, text, fit_style(path, text, a))
    if b is None:
        return -1
    r = np.corrcoef(row_profile(a), row_profile(b))[0, 1]
    return float(base + w_prof * (0 if np.isnan(r) else r))


def match_fonts(samples, pool=None, top=5, require=None):
    """samples: [(ref_mask, text)] or [(ref_mask, text, ref_alpha)] of one font group. Best first."""
    res = []
    for p in font_library(pool, require):
        try:
            sc = [soft_score(s[2], s[0], p, s[1]) if len(s) > 2 else _score_full(s[0], p, s[1]) for s in samples]
            res.append((float(np.mean(sc)), p))
        except Exception:
            pass
    res.sort(reverse=True)
    return res[:top]


def word_colours(img, m, text, min_de=45):
    """Words of one line that are painted in a different colour ("+20% DMG" red, "Next Fight" gold).
    Returns [(word, rgb)] when the line is multi-coloured, else None."""
    words = text.split()
    if len(words) < 2:
        return None
    mask, (x0, y0) = m["_mask"], m["_org"]
    n, lbl, st, _ = cv2.connectedComponentsWithStats(mask, 8)
    comps = sorted([(st[i, 0], st[i, 0] + st[i, 2], i) for i in range(1, n) if st[i, 4] >= 3])
    if not comps:
        return None
    med_h = float(np.median([st[c[2], 3] for c in comps]))
    gaps = sorted([(comps[i + 1][0] - max(c[1] for c in comps[:i + 1]), i) for i in range(len(comps) - 1)], reverse=True)
    cuts = sorted(i for g, i in gaps[:len(words) - 1] if g > 0.25 * med_h)
    if len(cuts) != len(words) - 1:
        return None
    crop = img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]].astype(np.float32)
    groups, start = [], 0
    for c in cuts + [len(comps) - 1]:
        groups.append(comps[start:c + 1])
        start = c + 1
    cols = []
    for g in groups:
        sel = np.isin(lbl, [c[2] for c in g])
        bgr = np.median(crop[sel], axis=0)
        cols.append([round(float(bgr[2]) / 255, 3), round(float(bgr[1]) / 255, 3), round(float(bgr[0]) / 255, 3)])
    lab = [cv2.cvtColor(np.uint8([[[c[2] * 255, c[1] * 255, c[0] * 255]]]), cv2.COLOR_BGR2LAB)[0, 0].astype(float) for c in cols]
    if max(np.linalg.norm(a - b) for a in lab for b in lab) < min_de:
        return None
    return list(zip(words, cols))


def strip_icons(img, m, text, max_de=38):
    """Drop icon clusters glued to either end of a text line (heart, coin, brain, torch…). A cluster is a run of
    ink components separated from the next by a gap wider than half a letter; an end cluster is an icon if it
    is clearly taller than the letters or its colour is far from the text colour."""
    mask, org = m["_mask"], m["_org"]
    n, lbl, st, _ = cv2.connectedComponentsWithStats(mask, 8)
    comps = [(st[i, 0], st[i, 1], st[i, 0] + st[i, 2], st[i, 1] + st[i, 3], i) for i in range(1, n) if st[i, 4] >= 3]
    if len(comps) < 2:
        return m, text
    comps.sort()
    x0, y0 = org
    lab = cv2.cvtColor(img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]], cv2.COLOR_BGR2LAB).astype(np.float32)

    def colour(cs):
        return np.median(lab[np.isin(lbl, [c[4] for c in cs])], axis=0)

    def is_icon(c, others):
        h, w = c[3] - c[1], c[2] - c[0]
        rh = float(np.median([o[3] - o[1] for o in others]))
        if h < 0.9 * rh or w > 1.7 * h or w < 0.55 * h:  # marks (+ -), brackets/bars and wide runs are never icons
            return False
        if h > 1.15 * rh:
            return True
        # colour alone only counts where OCR also read a symbol there (coin read as "+", "@" …)
        edge_char = text.strip()[:1] if c is comps[0] else text.strip()[-1:]
        return (not edge_char.isalnum()) and np.linalg.norm(colour([c]) - colour(others)) > 35

    def drop(side):
        nonlocal comps
        if len(comps) < 3:
            return False
        c = comps[0] if side == "lead" else comps[-1]
        rest = [o for o in comps if o is not c]
        if not is_icon(c, rest):
            return False
        gone = [o for o in comps if o is c or (c[0] - 2 <= (o[0] + o[2]) / 2 <= c[2] + 2)]  # icon fragments
        for o in gone:
            mask[lbl == o[4]] = 0
        comps = [o for o in comps if o not in gone]
        return True

    lead = drop("lead")
    tail = drop("tail") if text.strip()[-1:] and not text.strip()[-1].isalnum() and text.strip()[-1] not in "%)]>" else False
    if not (lead or tail):
        return m, text
    t = text
    if lead and t and not t[0].isalnum():
        t = t[1:].lstrip()
    if tail and t and not t[-1].isalnum() and t[-1] not in "%)]>":
        t = t[:-1].rstrip()
    ib = ink_box(mask, org)
    if ib:
        m["ink"] = ib
        k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        core = cv2.erode(mask, k3)
        core = core if core.sum() > 20 else mask
        fill = np.median(img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]][core > 0].astype(np.float32), axis=0)
        m["colour"] = [round(float(fill[2]) / 255, 3), round(float(fill[1]) / 255, 3), round(float(fill[0]) / 255, 3)]
        m["_alpha"] = m["_alpha"] * cv2.dilate(mask, k3, iterations=2)
    m["icons_removed"] = int(lead) + int(tail)
    return m, t
