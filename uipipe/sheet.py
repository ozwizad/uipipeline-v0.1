"""Asset-sheet mode: Gemini draws the UI parts separately (empty plates, button states, bars, alphabet) on a flat
background; this cuts them out with clean alpha and turns them into a reusable Godot UI kit:
9-slice StyleBoxes, a Button with real normal/hover/pressed/disabled art, TextureProgressBar scenes and a bitmap
font built from the drawn alphabet. No inpainting anywhere.

    python -m uipipe.sheet kit.json --out out_kit [--godot path]
kit.json:
  {"name": "merge_fate",
   "sheets": [{"file": "sheet.png", "items": ["title_plate", "stat_bar", ...reading order...],
               "glyph_rows": ["ABCDEFGHIJKLM", "NOPQRSTUVWXYZ", "0123456789", "%&+-/:,.()[]>"]},
              {"file": "lower.png", "glyph_rows": ["abcdefghijklmnopqrstuvwxyz"]}],
   "font_cap_px": 48,
   "button": ["btn_normal", "btn_hover", "btn_pressed", "btn_disabled"],
   "bars": {"empty": "bar_empty", "fills": ["bar_red", "bar_violet", "bar_amber"]}}
"""
import argparse
import json
import os

import cv2
import numpy as np

from . import emit


def background(img):
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    b = np.vstack([lab[:12].reshape(-1, 3), lab[-12:].reshape(-1, 3), lab[:, :12].reshape(-1, 3), lab[:, -12:].reshape(-1, 3)])
    return lab, np.median(b, axis=0)


def _holes_filled(m):
    ff = m.copy()
    h, w = m.shape
    mask = np.zeros((h + 2, w + 2), np.uint8)
    cv2.floodFill(ff, mask, (0, 0), 255)
    return m | cv2.bitwise_not(ff)


def silhouettes(img, region=None, min_area=2000, thresh=14):
    """Items on the sheet: [(x0, y0, x1, y1)] in reading order (rows, then left to right)."""
    lab, bg = background(img)
    d = np.linalg.norm(lab - bg, axis=2)
    m = (d > thresh).astype(np.uint8) * 255
    if region:
        keep = np.zeros_like(m)
        keep[region[1]:region[3], region[0]:region[2]] = 255
        m &= keep
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(m, np.ones((15, 15), np.uint8)), 8)
    boxes = [(st[i, 0], st[i, 1], st[i, 0] + st[i, 2], st[i, 1] + st[i, 3]) for i in range(1, n) if st[i, 4] >= min_area]
    # small detached bits (a spike, a crest above a plate) belong to the nearest big item
    if boxes:
        area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
        big = max(area(b) for b in boxes)
        main = [list(b) for b in boxes if area(b) >= 0.02 * big]
        for b in boxes:
            if area(b) < 0.02 * big and main:
                cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                k = min(range(len(main)), key=lambda i: max(0, main[i][0] - cx, cx - main[i][2]) + max(0, main[i][1] - cy, cy - main[i][3]))
                m_ = main[k]
                main[k] = [min(m_[0], b[0]), min(m_[1], b[1]), max(m_[2], b[2]), max(m_[3], b[3])]
        boxes = [tuple(b) for b in main]
    boxes.sort(key=lambda b: b[1])
    rows, cur = [], []
    for b in boxes:  # group into rows by vertical overlap
        if cur and b[1] > min(c[3] for c in cur) - 0.3 * (b[3] - b[1]):
            rows.append(cur)
            cur = []
        cur.append(b)
    if cur:
        rows.append(cur)
    return [b for r in rows for b in sorted(r)]


def cut(img, box, thresh=10, feather=1.5, pad=6):
    """RGBA cut-out: solid silhouette (inner holes filled, so dark panel centres stay opaque), soft edge."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, box[0] - pad), max(0, box[1] - pad), min(W, box[2] + pad), min(H, box[3] + pad)
    crop = img[y0:y1, x0:x1]
    lab, bg = background(img)
    d = np.linalg.norm(lab[y0:y1, x0:x1] - bg, axis=2)
    m = (d > thresh).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(m, 8)
    if n > 1:
        k = 1 + int(np.argmax(st[1:, 4]))
        big = (lbl == k).astype(np.uint8) * 255
        # keep also detached parts that are reasonably big (glow, separate spikes)
        for i in range(1, n):
            if i != k and st[i, 4] > 0.002 * st[k, 4]:
                big[lbl == i] = 255
        m = big
    m = _holes_filled(m)
    inside = cv2.distanceTransform((m > 0).astype(np.uint8), cv2.DIST_L2, 3)
    soft = np.clip(d / (thresh * 2.5), 0, 1)  # glows / anti-aliased rims fade out naturally
    a = np.where(inside > feather, 1.0, np.maximum(inside / feather, 0) * soft)
    return np.dstack([crop, (np.clip(a, 0, 1) * 255).astype(np.uint8)])


def plain_margins(rgba, frac=0.5):
    """9-slice margins: from each side, go inward past the ornaments (high detail) to where the plate is plain."""
    g = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
    a = rgba[:, :, 3].astype(np.float32) / 255
    h, w = g.shape

    def scan(profile, n):
        p = np.convolve(profile, np.ones(9) / 9, mode="same")
        mid = np.median(p[n // 3: 2 * n // 3])
        lo = 0
        while lo < n // 2 - 8 and p[lo] > mid * 1.4:
            lo += 1
        hi = n - 1
        while hi > n // 2 + 8 and p[hi] > mid * 1.4:
            hi -= 1
        return lo, n - 1 - hi

    ys, xs = np.nonzero(a > 0.5)
    X0, X1, Y0, Y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    gi, ai = g[Y0:Y1, X0:X1], a[Y0:Y1, X0:X1]
    # detail = edges + alpha changes; rows/cols of a plain plate body have little of either
    ex = np.abs(np.diff(gi, axis=1)).mean(0) + np.abs(np.diff(ai, axis=1)).mean(0) * 255 + (1 - ai.mean(0)[1:]) * 40
    ey = np.abs(np.diff(gi, axis=0)).mean(1) + np.abs(np.diff(ai, axis=0)).mean(1) * 255 + (1 - ai.mean(1)[1:]) * 40
    l, r = scan(ex, len(ex))
    t, b = scan(ey, len(ey))
    m = [X0 + l + 6, Y0 + t + 6, (w - X1) + r + 6, (h - Y1) + b + 6]
    m[0] = min(m[0], int(w * frac) - 4)
    m[2] = min(m[2], int(w * frac) - 4)
    m[1] = min(m[1], int(h * frac) - 4)
    m[3] = min(m[3], int(h * frac) - 4)
    return [int(v) for v in m]


def glyphs_from_rows(img, rows_text, region=None, thresh=12):
    """Cut a drawn alphabet: known characters in known order, row by row. Returns {char: (rgba, baseline_y_in_crop)}
    and the cap height (uppercase) or x-height+ascender reference of this sheet."""
    lab, bg = background(img)
    d = np.linalg.norm(lab - bg, axis=2)
    m = (d > thresh).astype(np.uint8)
    if region:
        keep = np.zeros_like(m)
        keep[region[1]:region[3], region[0]:region[2]] = 1
        m &= keep
    n, lbl, st, _ = cv2.connectedComponentsWithStats(m, 8)
    comps = [[st[i, 0], st[i, 1], st[i, 0] + st[i, 2], st[i, 1] + st[i, 3], st[i, 4]] for i in range(1, n) if st[i, 4] >= 25]
    # rows: cluster components by vertical centre
    comps.sort(key=lambda c: (c[1] + c[3]) / 2)
    rows, cur = [], []
    for c in comps:
        cy = (c[1] + c[3]) / 2
        if cur:
            h_ = np.median([k[3] - k[1] for k in cur])
            ccy = np.median([(k[1] + k[3]) / 2 for k in cur])
            if abs(cy - ccy) > 0.6 * h_:
                rows.append(cur)
                cur = []
        cur.append(c)
    if cur:
        rows.append(cur)
    rows = [r for r in rows if len(r) >= 2]
    out = {}
    for text, r in zip(rows_text, rows):
        r.sort(key=lambda c: c[0])
        merged = []
        for c in r:  # dots of i j : ; and the parts of % join the character they overlap horizontally
            if merged:
                p = merged[-1]
                ov = min(p[2], c[2]) - max(p[0], c[0])
                if ov > 0.35 * min(p[2] - p[0], c[2] - c[0]):
                    merged[-1] = [min(p[0], c[0]), min(p[1], c[1]), max(p[2], c[2]), max(p[3], c[3]), p[4] + c[4]]
                    continue
            merged.append(list(c))
        chars = [ch for ch in text if not ch.isspace()]
        if len(merged) != len(chars):
            # '%' style symbols made of separate parts: merge the smallest gaps until counts match
            while len(merged) > len(chars):
                gaps = [merged[i + 1][0] - merged[i][2] for i in range(len(merged) - 1)]
                i = int(np.argmin(gaps))
                a_, b_ = merged[i], merged.pop(i + 1)
                merged[i] = [min(a_[0], b_[0]), min(a_[1], b_[1]), max(a_[2], b_[2]), max(a_[3], b_[3]), a_[4] + b_[4]]
            if len(merged) != len(chars):
                print("  row %r: %d shapes for %d characters, skipped" % (text, len(merged), len(chars)))
                continue
        base = float(np.median([c[3] for c, ch in zip(merged, chars) if ch not in "gjpqyQ,;()[]"] or [max(c[3] for c in merged)]))
        for c, ch in zip(merged, chars):
            pad = 4
            x0, y0, x1, y1 = c[0] - pad, c[1] - pad, c[2] + pad, c[3] + pad
            crop = img[y0:y1, x0:x1]
            dd = d[y0:y1, x0:x1]
            a = np.clip((dd - thresh * 0.6) / (thresh * 1.6), 0, 1)
            # only this character's pixels (+ their outline): drop bits of neighbours entering the pad
            own = (lbl[y0:y1, x0:x1] > 0) & (np.isin(lbl[y0:y1, x0:x1], [i for i in range(1, n) if c[0] <= st[i, 0] + st[i, 2] / 2 <= c[2]]))
            reach = cv2.dilate(own.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
            a = a * reach
            out[ch] = (np.dstack([crop, (a * 255).astype(np.uint8)]), base - y0, c[3] - c[1])
    return out


def build_font(glyph_sets, out_dir, name, cap_px=48, fallback_ttf=None):
    """glyph_sets: list of {char: (rgba, baseline_in_crop, ink_h)} from different sheets (different scales).
    Every set is scaled so its letters share one cap height; lowercase sets are scaled by their ascenders."""
    norm = {}
    for gs in glyph_sets:
        caps = [v[2] for ch, v in gs.items() if ch in "HIEFLTNMKXZ"]
        asc = [v[2] for ch, v in gs.items() if ch in "bdhkl"]
        ref = float(np.median(caps)) if caps else (float(np.median(asc)) / 1.03 if asc else None)
        if not ref:
            continue
        s = cap_px / ref
        for ch, (rgba, base, _) in gs.items():
            g = cv2.resize(rgba, (max(1, int(round(rgba.shape[1] * s))), max(1, int(round(rgba.shape[0] * s)))), interpolation=cv2.INTER_AREA)
            norm[ch] = (g, base * s)
    if not norm:
        return None
    if fallback_ttf:  # Turkish and other accented letters composed from the drawn letters
        from . import diacritics
        norm.update(diacritics.compose(norm, fallback_ttf))
    ascent = int(round(cap_px * 1.25))
    line_h = int(round(cap_px * 1.75))
    gap = max(2, int(round(cap_px * 0.06)))
    order = sorted(norm)
    W = 1024
    x = y = row_h = 0
    places = {}
    for ch in order:
        g = norm[ch][0]
        if x + g.shape[1] + 2 > W:
            x, y, row_h = 0, y + row_h + 2, 0
        places[ch] = (x, y)
        x += g.shape[1] + 2
        row_h = max(row_h, g.shape[0])
    atlas = np.zeros((y + row_h + 2, W, 4), np.uint8)
    lines = []
    for ch in order:
        g, base = norm[ch]
        px, py = places[ch]
        atlas[py:py + g.shape[0], px:px + g.shape[1]] = g
        pad = int(round(4 * cap_px / 100))  # the cut-out padding, scaled
        lines.append("char id=%d x=%d y=%d width=%d height=%d xoffset=%d yoffset=%d xadvance=%d page=0 chnl=15"
                     % (ord(ch), px, py, g.shape[1], g.shape[0], -pad, int(round(ascent - base)), g.shape[1] - 2 * pad + gap))
    lines.append("char id=32 x=0 y=0 width=0 height=0 xoffset=0 yoffset=0 xadvance=%d page=0 chnl=15" % int(cap_px * 0.32))
    os.makedirs(out_dir, exist_ok=True)
    cv2.imwrite(os.path.join(out_dir, name + ".png"), atlas)
    size = int(round(cap_px / 0.7))
    head = ['info face="%s" size=%d bold=0 italic=0 charset="" unicode=1 stretchH=100 smooth=1 aa=1 padding=0,0,0,0 spacing=0,0' % (name, size),
            "common lineHeight=%d base=%d scaleW=%d scaleH=%d pages=1 packed=0" % (line_h, ascent, W, atlas.shape[0]),
            'page id=0 file="%s.png"' % name, "chars count=%d" % len(lines)]
    open(os.path.join(out_dir, name + ".fnt"), "w", encoding="utf-8").write("\n".join(head + lines) + "\n")
    open(os.path.join(out_dir, name + ".fnt.import"), "w", encoding="utf-8").write(
        '[remap]\n\nimporter="font_data_bmfont"\ntype="FontFile"\n\n[params]\n\nfallbacks=[]\ncompress=true\nscaling_mode=2\n')
    return {"size": size, "chars": "".join(order)}


def bar_textures(empty, fill):
    """Progress texture = the empty bar with its trough replaced by the fill wherever the two differ:
    the frame always comes from the empty bar, so defects on a fill bar's frame do not matter."""
    h, w = empty.shape[:2]
    f = cv2.resize(fill, (w, h), interpolation=cv2.INTER_AREA)
    lab_e = cv2.cvtColor(empty[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32)
    lab_f = cv2.cvtColor(f[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32)
    diff = np.linalg.norm(lab_e - lab_f, axis=2)
    trough = (diff > 25).astype(np.uint8)
    trough = cv2.morphologyEx(trough, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(trough, 8)
    if n > 1:
        k = 1 + int(np.argmax(st[1:, 4]))
        x, y, ww, hh, _ = st[k]
        trough = np.zeros_like(trough)
        trough[y:y + hh, x:x + ww] = 1  # the fill area is a clean rectangle
        margin = int(x + 2), int(w - (x + ww) + 2)
    else:
        margin = (w // 20, w // 20)
    tw = cv2.GaussianBlur(trough.astype(np.float32), (5, 5), 0)[:, :, None]
    prog = empty.copy().astype(np.float32)
    prog[:, :, :3] = prog[:, :, :3] * (1 - tw) + f[:, :, :3].astype(np.float32) * tw
    return prog.astype(np.uint8), margin


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kit")
    ap.add_argument("--out", required=True)
    ap.add_argument("--godot")
    a = ap.parse_args()
    kit = json.load(open(a.kit, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(a.kit))
    out = a.out
    for d in ("assets/ui/kit", "assets/fonts", "themes", "scenes"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    parts, glyph_sets = {}, []
    for sh in kit["sheets"]:
        img = cv2.imread(os.path.join(base, sh["file"]))
        exact = None
        if sh.get("file_black"):  # same sheet on black -> exact alpha (glows, soft shadows)
            from . import matting
            exact, shift = matting.matte(img, cv2.imread(os.path.join(base, sh["file_black"])))
            print(sh["file"], "white/black matte, alignment shift", shift)
            al = exact[:, :, 3:].astype(np.float32) / 255
            img = (exact[:, :, :3] * al + np.array([32, 32, 32], np.float32) * (1 - al)).astype(np.uint8)  # flat view for detection
        if sh.get("items"):
            boxes = silhouettes(img, sh.get("items_region"))
            print(sh["file"], "items found:", len(boxes), "named:", len(sh["items"]))
            for name, b in zip(sh["items"], boxes):
                if exact is not None:
                    pad = 6
                    H_, W_ = exact.shape[:2]
                    parts[name] = exact[max(0, b[1] - pad):min(H_, b[3] + pad), max(0, b[0] - pad):min(W_, b[2] + pad)].copy()
                else:
                    parts[name] = cut(img, b)
        if sh.get("glyph_rows"):
            gs = glyphs_from_rows(img, sh["glyph_rows"], sh.get("glyph_region"))
            print(sh["file"], "glyphs:", "".join(sorted(gs)))
            glyph_sets.append(gs)
    report = {"parts": {}}
    theme = emit.Theme()
    scale = kit.get("scale", 0.5)  # sheets are drawn big; parts are stored at the size the game shows them
    bars = kit.get("bars") or {}
    bar_names = [bars.get("empty")] + bars.get("fills", [])
    for name in list(parts):
        rgba = parts[name]
        k = (kit.get("bar_height", 44) / rgba.shape[0]) if name in bar_names else scale
        parts[name] = cv2.resize(rgba, (max(1, int(round(rgba.shape[1] * k))), max(1, int(round(rgba.shape[0] * k)))), interpolation=cv2.INTER_AREA)
    for name, rgba in parts.items():
        p = "assets/ui/kit/%s.png" % name
        cv2.imwrite(os.path.join(out, p), rgba)
        report["parts"][name] = {"size": [rgba.shape[1], rgba.shape[0]], "margins": plain_margins(rgba)}
    from . import textstyle as ts_
    fb = kit.get("fallback_font") or "Gelasio-w600.ttf"
    fb = fb if os.path.isabs(fb) else os.path.join(ts_.FONT_LIB, fb)
    font = build_font(glyph_sets, os.path.join(out, "assets/fonts"), kit.get("name", "kit") + "_font", kit.get("font_cap_px", 48), fb)
    report["font"] = font
    fv = None
    if font:
        f = theme.ext_res("FontFile", "assets/fonts/%s_font.fnt" % kit.get("name", "kit"))
        theme.res += ['default_font = ExtResource("%s")' % f, "default_font_size = %d" % kit.get("font_size", 26)]
    # panels / plates
    for name, info in report["parts"].items():
        if name in kit.get("button", []) or name in bar_names or name in kit.get("fixed", []):
            continue
        mg = [int(v * scale) for v in info["margins"]]
        theme.stylebox("sb_" + name, "assets/ui/kit/%s.png" % name, info["margins"])
        theme.res += ['%s/base_type = &"Panel"' % name.title().replace("_", ""), '%s/styles/panel = SubResource("sb_%s")' % (name.title().replace("_", ""), name)]
    # button with real state art
    if kit.get("button") and all(b in parts for b in kit["button"]):
        nm = kit["button"][0]
        mg = report["parts"][nm]["margins"]
        for st, part in zip(("normal", "hover", "pressed", "disabled"), kit["button"]):
            theme.stylebox("sb_btn_" + st, "assets/ui/kit/%s.png" % part, report["parts"][part]["margins"])
            theme.res.append('Button/styles/%s = SubResource("sb_btn_%s")' % (st, st))
        theme.sub.append('[sub_resource type="StyleBoxEmpty" id="sb_btn_focus"]\n')
        theme.res += ['Button/styles/focus = SubResource("sb_btn_focus")', "Button/colors/font_color = Color(1, 1, 1, 1)",
                      "Button/colors/font_hover_color = Color(1.1, 1.05, 0.95, 1)", "Button/colors/font_pressed_color = Color(0.8, 0.8, 0.8, 1)",
                      "Button/colors/font_disabled_color = Color(0.55, 0.55, 0.55, 0.8)"]
    # progress bars -> one scene per fill
    bars = kit.get("bars")
    bar_scenes = []
    if bars and bars["empty"] in parts:
        e = parts[bars["empty"]]
        cv2.imwrite(os.path.join(out, "assets/ui/kit/bar_under.png"), e)
        for fname in bars["fills"]:
            if fname not in parts:
                continue
            prog, (ml, mr) = bar_textures(e, parts[fname])
            cv2.imwrite(os.path.join(out, "assets/ui/kit/%s_progress.png" % fname), prog)
            sc = emit.Scene()
            tu = sc.ext_res("Texture2D", "assets/ui/kit/bar_under.png")
            tp = sc.ext_res("Texture2D", "assets/ui/kit/%s_progress.png" % fname)
            h = e.shape[0]
            sc.node(fname, "TextureProgressBar", None, [
                "custom_minimum_size = Vector2(%d, %d)" % (ml + mr + 16, h),
                "offset_right = %d.0" % e.shape[1], "offset_bottom = %d.0" % h,
                "value = 65.0", "nine_patch_stretch = true", "stretch_margin_left = %d" % ml, "stretch_margin_right = %d" % mr,
                "stretch_margin_top = 4", "stretch_margin_bottom = 4", 'texture_under = ExtResource("%s")' % tu,
                'texture_progress = ExtResource("%s")' % tp])
            open(os.path.join(out, "scenes/%s.tscn" % fname), "w", encoding="utf-8").write(sc.text())
            bar_scenes.append(fname)
    open(os.path.join(out, "themes/kit_theme.tres"), "w", encoding="utf-8").write(theme.text())
    # demo scene: every piece in use, so the kit can be checked at a glance
    sc = emit.Scene()
    th = sc.ext_res("Theme", "themes/kit_theme.tres")
    sc.node("KitDemo", "Control", None, ["layout_mode = 3", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0",
                                         'theme = ExtResource("%s")' % th])
    sc.node("BG", "ColorRect", ".", ["layout_mode = 1", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0",
                                     "color = Color(0.11, 0.1, 0.1, 1)"])
    y = 30
    demo = kit.get("demo", {})
    for name in demo.get("panels", []):
        if name not in report["parts"]:
            continue
        nw, nh = report["parts"][name]["size"]
        w_ = demo.get("panel_width", {}).get(name, min(nw, 660))
        h_ = nh
        x_ = (720 - w_) // 2
        if name in kit.get("fixed", []):
            t = sc.ext_res("Texture2D", "assets/ui/kit/%s.png" % name)
            sc.node(name, "TextureRect", ".", ["layout_mode = 0", "offset_left = %d.0" % x_, "offset_top = %d.0" % y, "offset_right = %d.0" % (x_ + w_),
                                               "offset_bottom = %d.0" % (y + h_ * w_ // nw), 'texture = ExtResource("%s")' % t, "expand_mode = 1", "stretch_mode = 5"])
            y += h_ * w_ // nw + 16
            continue
        v = name.title().replace("_", "")
        sc.node(name, "Panel", ".", ["layout_mode = 0", "offset_left = %d.0" % x_, "offset_top = %d.0" % y, "offset_right = %d.0" % (x_ + w_),
                                     "offset_bottom = %d.0" % (y + h_), 'theme_type_variation = &"%s"' % v])
        if name in demo.get("titles", {}):
            sc.node("Title", "Label", name, ["layout_mode = 1", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0",
                                             'text = "%s"' % demo["titles"][name], "horizontal_alignment = 1", "vertical_alignment = 1"])
        y += h_ + 16
    x = 30
    for i, (label, disabled) in enumerate(demo.get("buttons", [])):
        bw, bh = report["parts"][kit["button"][0]]["size"] if kit.get("button") else (200, 70)
        sc.node("Button%d" % i, "Button", ".", ["layout_mode = 0", "offset_left = %d.0" % x, "offset_top = %d.0" % y,
                                               "offset_right = %d.0" % (x + max(200, bw)), "offset_bottom = %d.0" % (y + bh),
                                               'text = "%s"' % label] + (["disabled = true"] if disabled else []))
        x += max(200, bw) + 20
    y += bh + 30
    for i, fname in enumerate(bar_scenes):
        ps = sc.ext_res("PackedScene", "scenes/%s.tscn" % fname)
        sc.nodes.append('[node name="Bar%d" parent="." instance=ExtResource("%s")]\nlayout_mode = 0\noffset_left = 30.0\noffset_top = %d.0\noffset_right = 690.0\noffset_bottom = %d.0\nvalue = %d\n'
                        % (i, ps, y, y + kit.get("bar_height", 44), [72, 55, 42][i % 3]))
        y += kit.get("bar_height", 44) + 14
    if demo.get("sample_text"):
        sc.node("Sample", "Label", ".", ["layout_mode = 0", "offset_left = 30.0", "offset_top = %d.0" % y, "offset_right = 690.0",
                                         "offset_bottom = %d.0" % (y + 200), 'text = "%s"' % demo["sample_text"], "autowrap_mode = 3"])
    open(os.path.join(out, "scenes/kit_demo.tscn"), "w", encoding="utf-8").write(sc.text())
    emit.write_project(out, "uipipe kit", "kit_demo", 720, 1280)
    json.dump(report, open(os.path.join(out, "kit_report.json"), "w", encoding="utf-8"), indent=1)
    if a.godot:
        from . import verify
        errs = verify.render(a.godot, out, "res://scenes/kit_demo.tscn", os.path.join(out, "kit_demo.png"), (720, 1280))
        print("godot errors:", errs)


if __name__ == "__main__":
    main()
