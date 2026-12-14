"""Text stage: measure every text line, choose fonts per font group, derive per-role Godot text styles,
and place Labels / Button text so the rendered ink lands where the reference ink is."""
import statistics

import cv2
import numpy as np

from .. import textstyle as ts


def _med(xs):
    return float(statistics.median(xs))


def group_of(game, role):
    return game["roles"][role].get("font", "display")


import os


def font_groups(game):
    """game["fonts"]: {group: "path.ttf"} (pinned) or {group: {"pool": [...], "font": optional pinned path}}."""
    import os

    def res(f):
        if f and not os.path.isabs(f) and not os.path.exists(f):
            return os.path.join(ts.FONT_LIB, f)
        return f
    out = {}
    for g, v in game["fonts"].items():
        if isinstance(v, str):
            out[g] = {"font": res(v), "pool": None}
        else:
            out[g] = {"font": res(v.get("font")), "pool": v.get("pool")}
    return out


def measure_items(img, items):
    """items: [{'key','role','lines':[{'box','text'}], ...}] -> adds line['m'] (measurement) in place."""
    for it in items:
        keep = []
        for ln in it["lines"]:
            m = ts.measure(img, ln["box"], ln.get("core"), ln["text"])
            if m is None:
                continue
            m, ln["text"] = ts.strip_icons(img, m, ln["text"])
            ln["m"] = m
            ln["words"] = ts.word_colours(img, m, ln["text"])
            keep.append(ln)
        it["lines"] = keep
    return items


def choose_fonts(items_by_screen, game, max_samples=14):
    """Pick one font per group from text samples (possibly from several screens). Pinned fonts are kept."""
    groups = font_groups(game)
    chosen = {}
    for g, cfg in groups.items():
        req = game.get("require_chars")
        if cfg["font"] and (not req or ts.has_chars(cfg["font"], req)):
            chosen[g] = (cfg["font"], None)
            continue
        if cfg["font"]:
            print("  pinned font %s lacks %s -> choosing another" % (os.path.basename(cfg["font"]), req))
        samples = []
        for items in items_by_screen:
            for it in items:
                if group_of(game, it["role"]) != g:
                    continue
                for ln in it["lines"]:
                    if "m" in ln and len(ln["text"].strip()) >= 2:
                        samples.append((ln["m"]["ink"][3] - ln["m"]["ink"][1], ln["m"]["_mask"], ln["text"], ln["m"]["_alpha"]))
        if not samples:
            continue
        # tall, long lines carry the style: small labels (14 px) are mostly anti-aliasing noise
        hmax = max(s[0] for s in samples)
        samples = [s for s in samples if s[0] >= 0.55 * hmax]
        samples.sort(key=lambda s: -(s[0] * min(len(s[2]), 20)))
        best = ts.match_fonts([(m, t, a) for _, m, t, a in samples[:max_samples]], pool=cfg["pool"], top=5, require=req)
        chosen[g] = (best[0][1], [(round(s, 3), ts.family_of(p) + ":" + p.rsplit("/", 1)[-1]) for s, p in best])
    return chosen


def line_style(path, ln):
    a = ts._crop_ink(ln["m"]["_mask"])
    return ts.fit_style(path, ln["text"], a)


def role_styles(items, game, fonts):
    """Per style key: font, size, x-scale, spacing, embolden, colours, outline, shadow (medians over lines).
    Every line also keeps its own size/colour so outliers can be overridden on the node."""
    acc = {}
    for it in items:
        g = group_of(game, it["role"])
        if g not in fonts:
            continue
        path = fonts[g][0]
        for ln in it["lines"]:
            if "m" not in ln:
                continue
            st = line_style(path, ln)
            ln["style"] = st
            acc.setdefault(it["key"], {"path": path, "lines": []})["lines"].append((ln, st))
    styles = {}
    for key, a in acc.items():
        L = a["lines"]
        cols = [ln["m"]["colour"] for ln, _ in L]
        outl = [ln["m"]["outline"] for ln, _ in L if "outline" in ln["m"]]
        shad = [ln["m"]["shadow"] for ln, _ in L if "shadow" in ln["m"]]
        s = {"path": a["path"],
             "size": int(round(_med([st["size"] for _, st in L]))),
             "sx": round(_med([st["sx"] for _, st in L]), 3),
             "spacing": int(round(_med([st["spacing"] for _, st in L]))),
             "embolden": round(_med([st["embolden"] for _, st in L]), 2),
             "colour": [round(_med([c[i] for c in cols]), 3) for i in range(3)]}
        if len(outl) * 2 > len(L):
            s["outline"] = {"size": int(round(_med([o["size"] for o in outl]))),
                            "colour": [round(_med([o["colour"][i] for o in outl]), 3) for i in range(3)]}
        if len(shad) * 2 > len(L):
            s["shadow"] = shad[0]
        styles[key] = s
    return styles


def colour_dist(a, b):
    return float(np.linalg.norm(np.array(a) - np.array(b)) * 255)


def metrics(style, text, ink_w=None):
    """(ascent, descent, ink-left bearing, ink-top rel. baseline, advance width) for TTF or glyph font."""
    bm = style.get("bm")
    if bm:
        adv = ink_w if ink_w is not None else bm["cap"] * 0.7 * len(text)
        return bm["ascent"], bm["line_h"] - bm["ascent"], 0, -bm["cap"], adv
    f = ts._font(style["path"], style["size"])
    asc, desc = f.getmetrics()
    l, t, r, b = f.getbbox(text, anchor="ls")
    adv = f.getlength(text) * style["sx"] + style["spacing"] * max(0, len(text) - 1)
    return asc, desc, l, t, adv


def label_place(style, lines, align, parent_box, W):
    """Rect (x0,y0,x1,y1) of a top-aligned Label, plus line_spacing override, for a block of 1..n lines."""
    first = lines[0]
    ink0 = first["m"]["ink"]
    asc, desc, l, t, _ = metrics(style, first["text"], ink0[2] - ink0[0])
    y0 = ink0[1] - (asc + t)
    inks = [ln["m"]["ink"] for ln in lines]
    x_left = min(i[0] for i in inks)
    x_right = max(i[2] for i in inks)
    nat_w = max(metrics(style, ln["text"], ln["m"]["ink"][2] - ln["m"]["ink"][0])[4] for ln in lines)
    line_spacing = None
    if len(lines) > 1:
        pitch = _med([lines[i + 1]["m"]["ink"][1] - lines[i]["m"]["ink"][1] for i in range(len(lines) - 1)])
        line_spacing = int(round(pitch - (asc + desc)))
    h = (asc + desc) * len(lines) + (line_spacing or 0) * (len(lines) - 1) + 4
    if align == "center":
        cx = (x_left + x_right) / 2
        half = max(nat_w * 0.6 + 12, (x_right - x_left) / 2 + 12)
        x0, x1 = cx - half, cx + half
    else:
        x0 = x_left - l * style["sx"]
        x1 = x0 + max(nat_w, x_right - x_left) * 1.08 + 6
    return [int(round(x0)), int(round(y0)), int(round(x1)), int(round(y0 + h))], line_spacing


def infer_align(lines, parent_box, role_cfg, siblings=()):
    """Alignment from geometry. Multi-line: shared left edge -> left, shared centre -> center.
    Single line: left if another text block in the same parent starts at the same x; centre if it sits in
    the middle of its parent; else left."""
    if role_cfg.get("align"):
        return role_cfg["align"]
    inks = [ln["m"]["ink"] for ln in lines]
    if len(inks) > 1:
        lefts = [i[0] for i in inks]
        cents = [(i[0] + i[2]) / 2 for i in inks]
        if max(lefts) - min(lefts) <= max(cents) - min(cents):
            return "left"
        return "center"
    x0 = inks[0][0]
    if any(abs(s["lines"][0]["m"]["ink"][0] - x0) <= 5 for s in siblings if s["lines"] and s["lines"] is not lines):
        return "left"
    cx = (min(i[0] for i in inks) + max(i[2] for i in inks)) / 2
    pw = parent_box[2] - parent_box[0]
    pcx = (parent_box[0] + parent_box[2]) / 2
    left_gap = min(i[0] for i in inks) - parent_box[0]
    if abs(cx - pcx) < 0.035 * pw and left_gap > 0.12 * pw:
        return "center"
    return "left"


def button_content_margins(style, ln, box, base=3):
    """Content margins that move Godot's centred button text onto the measured ink position."""
    ink = ln["m"]["ink"]
    asc, desc, l, t, adv = metrics(style, ln["text"], ink[2] - ink[0])
    r = l + (ink[2] - ink[0])
    x0, y0, x1, y1 = box
    # vertical: Godot centres the line box (asc+desc) in the content rect
    base_baseline = (y0 + y1) / 2 - (asc + desc) / 2 + asc
    want_baseline = ink[1] - t
    dy = want_baseline - base_baseline
    # horizontal: Godot centres the advance width; compare ink centre with box centre
    ink_off = (l + (r - l) / 2) - adv / 2  # ink centre relative to advance centre
    dx = ((ink[0] + ink[2]) / 2 - ink_off) - (x0 + x1) / 2
    # never shift by more than the free space: a bigger margin would make Godot grow the button
    free_v = max(0, (y1 - y0) - (asc + desc) - 2 * base) / 2
    free_h = max(0, (x1 - x0) - adv - 2 * base) / 2
    dy = float(np.clip(dy, -free_v, free_v))
    dx = float(np.clip(dx, -min(free_h, 0.15 * (x1 - x0)), min(free_h, 0.15 * (x1 - x0))))
    top, bottom = base + max(0, 2 * dy), base + max(0, -2 * dy)
    left, right = base + max(0, 2 * dx), base + max(0, -2 * dx)
    return [round(left, 1), round(top, 1), round(right, 1), round(bottom, 1)]


def text_mask_full(shape, items, grow=2):
    """Union of all measured glyph masks (+outline) in image coords: used to erase text from textures."""
    full = np.zeros(shape[:2], np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    for it in items:
        for ln in it["lines"]:
            m = ln.get("m")
            if not m:
                continue
            g = grow + 2 + (m["outline"]["size"] if "outline" in m else 0) + (2 if "shadow" in m else 0)
            mk = cv2.dilate(m["_mask"], k, iterations=g)
            x0, y0 = m["_org"]
            h, w = mk.shape
            full[y0:y0 + h, x0:x0 + w] = np.maximum(full[y0:y0 + h, x0:x0 + w], mk * 255)
    return full


def clamp_to_box(style, box, pad=4):
    """Never let a font make its button/plate grow: line height must fit inside the box."""
    h = box[3] - box[1] - 2 * pad
    if style.get("bm"):
        return style
    while style["size"] > 8:
        asc, desc = ts._font(style["path"], style["size"]).getmetrics()
        if asc + desc <= h:
            break
        style["size"] -= 1
    return style


def hexcol(c):
    return "#%02x%02x%02x" % tuple(int(round(v * 255)) for v in c)


def bbcode(lines):
    out = []
    for ln in lines:
        if ln.get("words"):
            out.append(" ".join("[color=%s]%s[/color]" % (hexcol(c), w.replace("[", "[lb]")) for w, c in ln["words"]))
        else:
            out.append(ln["text"].replace("[", "[lb]"))
    return "\n".join(out)
