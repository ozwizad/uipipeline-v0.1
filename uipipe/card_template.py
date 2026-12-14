"""Reusable helpers for dynamic card templates (Tarot, Blessing, Deck, Inventory) extracted from painted references.

Encodes the Blessing & Tarot lessons so future screens get:
- rounded-corner RGBA card silhouettes + matching snug golden selection glow (no sharp 90-deg corners),
- ink-only erasure inside curved ribbons (preserves top/bottom ribbon outlines),
- batch Gemini 4-point star un-blending on card art folders,
- RIBBON_TITLE_GD: drop-in Godot 4 Control class that arches vector TTF text along a curved ribbon.
"""
import glob, os
import cv2, numpy as np

from . import assets as _assets, refscreen as _rs


def rounded_rect_mask(h, w, r=12):
    """Anti-aliased-ready uint8 rounded-rectangle mask (255 inside, 0 outside)."""
    m = np.zeros((h, w), np.uint8)
    cv2.rectangle(m, (r, 0), (w - r - 1, h - 1), 255, -1)
    cv2.rectangle(m, (0, r), (w - 1, h - r - 1), 255, -1)
    for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
        cv2.circle(m, (cx, cy), r, 255, -1)
    return m


def make_rounded_sel_glow(h, w, r=12, pad=22, bgr=(68, 178, 240), bright_bgr=(175, 238, 255)):
    """Snug warm-gold selection halo hugging a rounded card silhouette (transparent interior, place OVER FrameTex)."""
    outer = rounded_rect_mask(h, w, r)
    gh, gw = h + 2 * pad, w + 2 * pad
    card_pad = np.zeros((gh, gw), np.uint8)
    card_pad[pad:pad + h, pad:pad + w] = outer
    rim_out = cv2.dilate(card_pad, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    rim_in = cv2.erode(card_pad, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    rim = ((rim_out > 0) & (rim_in == 0)).astype(np.float32)
    halo = cv2.GaussianBlur((rim_out > 0).astype(np.float32), (0, 0), 9.0) * 1.45
    a = np.clip(np.maximum(rim * 0.95, halo * (1.0 - (rim_in > 0).astype(np.float32) * 0.85)), 0, 1)
    gold = np.array(bgr, np.float32)
    bright = np.array(bright_bgr, np.float32)
    core = np.clip(rim[..., None], 0, 1)
    col = gold * (1 - core) + bright * core
    return np.dstack([np.broadcast_to(col, (gh, gw, 3)), a * 255]).astype(np.uint8)


def erase_ink_only(img, rect, lum_thr=140, inset_y=3, inset_x=2, iters=500, noise=1.0):
    """Erase dark text inside a curved ribbon or parchment box WITHOUT blurring the surrounding ink outlines."""
    x0, y0, x1, y1 = [int(v) for v in rect]
    roi = img[y0:y1, x0:x1]
    g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    m = np.zeros_like(g)
    sl_y = slice(inset_y, max(inset_y + 1, g.shape[0] - inset_y))
    sl_x = slice(inset_x, max(inset_x + 1, g.shape[1] - inset_x))
    m[sl_y, sl_x] = (g[sl_y, sl_x] < lum_thr).astype(np.uint8) * 255
    m = cv2.dilate(m, np.ones((3, 3), np.uint8))
    full = np.zeros(img.shape[:2], np.uint8)
    full[y0:y1, x0:x1] = m
    return _rs.hfill(img, full, iters=iters, noise=noise)


def clean_art_sparkles(folder, pattern="*.png", min_frac=0.55):
    """Scan card/icon artwork in a folder and un-blend bottom-right Gemini 4-point stars without smearing art."""
    cleaned = []
    for p in sorted(glob.glob(os.path.join(folder, pattern))):
        im = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            continue
        H, W = im.shape[:2]
        hits = _assets.gemini_sparkle(cv2.cvtColor(im, cv2.COLOR_BGR2BGRA))
        did = False
        for x, y, w, h in hits:
            if x > min_frac * W and y > min_frac * H:
                im, alpha = _rs.unsparkle(im, x + w // 2, y + h // 2, int(max(w, h) * 0.72))
                did = True
                cleaned.append((os.path.basename(p), (x + w // 2, y + h // 2), round(float(alpha), 2)))
        if did:
            ok, buf = cv2.imencode(".png", im)
            if ok:
                buf.tofile(p)
    return cleaned


RIBBON_TITLE_GD = '''class RibbonTitle extends Control:
	var text: String = ""
	var font: Font
	var font_size: int = 16
	var font_color: Color = Color(0.11, 0.07, 0.04, 1.0)
	var arch_px: float = 5.5

	func _draw() -> void:
		if not font or text.is_empty():
			return
		var widths: Array[float] = []
		var tot_w := 0.0
		for i in range(text.length()):
			var ch := text.substr(i, 1)
			var cw := font.get_string_size(ch, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x
			widths.append(cw)
			tot_w += cw
		var half_span := maxf(24.0, size.x * 0.5)
		var x_cur := (size.x - tot_w) * 0.5
		var base_y := size.y * 0.48
		var asc := font.get_ascent(font_size) * 0.42
		for i in range(text.length()):
			var ch := text.substr(i, 1)
			var cw := widths[i]
			var cx := x_cur + cw * 0.5
			var t := clampf((cx - size.x * 0.5) / half_span, -1.0, 1.0)
			var cy := base_y + arch_px * t * t
			var ang := atan2(2.0 * arch_px * t, half_span)
			draw_set_transform(Vector2(cx, cy), ang, Vector2.ONE)
			draw_string(font, Vector2(-cw * 0.5, asc), ch, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size, font_color)
			x_cur += cw
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
'''
