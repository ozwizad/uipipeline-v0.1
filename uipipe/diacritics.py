"""Letters the drawn alphabet never showed (Turkish ç ğ ı İ ö ş ü …) are composed from the drawn base letter plus
the accent shape of a TTF, painted in the base letter's own fill and outline colours. So a game text like
"Şövalye Gücü" never falls back to a different font in the middle of a word."""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

COMPOSE = {"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "Ç": "C", "Ğ": "G", "İ": "I", "Ö": "O", "Ş": "S", "Ü": "U",
           "â": "a", "î": "i", "û": "u", "Â": "A", "Î": "I", "Û": "U", "é": "e", "è": "e", "á": "a", "ñ": "n", "ä": "a", "Ä": "A"}


def _ttf_mask(path, ch, size):
    f = ImageFont.truetype(path, size)
    W = size * 3
    im = Image.new("L", (W, W), 0)
    ImageDraw.Draw(im).text((size, int(size * 2.1)), ch, font=f, fill=255, anchor="ls")
    return np.array(im) > 127, (size, int(size * 2.1))


def _colours(rgba):
    a = rgba[:, :, 3] > 200
    rgb = rgba[:, :, :3].astype(np.float32)
    lum = rgb.mean(2)
    inside = a & (lum >= np.percentile(lum[a], 45)) if a.any() else a
    fill = np.median(rgb[inside], axis=0) if inside.any() else np.array([200, 200, 200], np.float32)
    k = np.ones((3, 3), np.uint8)
    ring = (rgba[:, :, 3] > 100) & ~cv2.erode(a.astype(np.uint8), k, iterations=2).astype(bool)
    dark = ring & (lum < np.percentile(lum[a], 30)) if a.any() else ring
    outline = np.median(rgb[dark], axis=0) if dark.sum() > 5 else fill * 0.2
    ow = 2 if dark.sum() > 5 else 0
    return fill, outline, ow


def compose(glyphs, ttf, want=None):
    """glyphs: {char: (rgba, baseline_y_in_crop)}. Returns new entries for composable chars that are missing."""
    out = {}
    for ch, base_ch in COMPOSE.items():
        if ch in glyphs or base_ch not in glyphs or (want and ch not in want):
            continue
        rgba, base = glyphs[base_ch]
        g = rgba.copy()
        al = g[:, :, 3] > 127
        ys, xs = np.nonzero(al)
        if len(xs) == 0:
            continue
        if ch == "ı":  # dotless i: clear everything above the emptiest row between the dot and the stem
            prof = (g[:, :, 3].astype(np.float32) / 255).sum(1)
            top, bot = ys.min(), ys.max()
            upper = range(top + 1, top + int(0.55 * (bot - top)))
            if len(upper):
                cut = min(upper, key=lambda r: prof[r])
                if prof[cut] < 0.35 * prof[top:bot + 1].max():
                    g[:cut + 1, :, 3] = 0
            out[ch] = (g, base)
            continue
        # accent shape from the TTF, scaled so the TTF base letter has the drawn letter's ink height
        ink_h = ys.max() - ys.min() + 1
        bm, (ox, oy) = _ttf_mask(ttf, base_ch, 100)
        by, bx = np.nonzero(bm)
        s = ink_h / max(1, by.max() - by.min() + 1)
        size = max(8, int(round(100 * s)))
        bm, (ox, oy) = _ttf_mask(ttf, base_ch, size)
        am, _ = _ttf_mask(ttf, ch, size)
        mark = am & ~cv2.dilate(bm.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        my, mx = np.nonzero(mark)
        if len(mx) == 0:
            continue
        by, bx = np.nonzero(bm)
        # position of the mark relative to the TTF base letter's ink box -> same offset from the drawn ink box
        dx = (mx.min() + mx.max()) / 2 - (bx.min() + bx.max()) / 2
        above = my.max() < by.min() + 0.3 * (by.max() - by.min())
        dy_top = my.min() - by.min()
        dy_bot = my.min() - by.max()
        mark_c = mark[my.min():my.max() + 1, mx.min():mx.max() + 1].astype(np.uint8)
        fill, outline, ow = _colours(rgba)
        cx = (xs.min() + xs.max()) / 2 + dx
        y0 = (ys.min() + dy_top) if above else (ys.max() + dy_bot)
        mh, mw = mark_c.shape
        x0 = int(round(cx - mw / 2))
        y0 = int(round(y0))
        # grow the canvas if the mark sticks out
        pad_t = max(0, -(y0 - ow - 2))
        pad_b = max(0, y0 + mh + ow + 2 - g.shape[0])
        pad_l = max(0, -(x0 - ow - 2))
        pad_r = max(0, x0 + mw + ow + 2 - g.shape[1])
        g = cv2.copyMakeBorder(g, pad_t, pad_b, pad_l, pad_r, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
        x0 += pad_l
        y0 += pad_t
        canvas = np.zeros(g.shape[:2], np.uint8)
        canvas[y0:y0 + mh, x0:x0 + mw] = mark_c * 255
        soft = cv2.GaussianBlur(canvas.astype(np.float32) / 255, (3, 3), 0)
        if ow:
            ring = cv2.GaussianBlur(cv2.dilate(canvas, np.ones((2 * ow + 1, 2 * ow + 1), np.uint8)).astype(np.float32) / 255, (3, 3), 0)
            for c in range(3):
                g[:, :, c] = (g[:, :, c] * (1 - ring) + outline[c] * ring).astype(np.uint8)
            g[:, :, 3] = np.maximum(g[:, :, 3], (ring * 255).astype(np.uint8))
        for c in range(3):
            g[:, :, c] = (g[:, :, c] * (1 - soft) + fill[c] * soft).astype(np.uint8)
        g[:, :, 3] = np.maximum(g[:, :, 3], (soft * 255).astype(np.uint8))
        out[ch] = (g, base + pad_t)
    return out
