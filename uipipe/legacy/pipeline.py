"""spec (vision boxes) + reference image -> Godot project. See README for the flow."""
import argparse
import json
import os
import re
import shutil
import statistics

import cv2
import numpy as np
from PIL import ImageFont

from .. import detect
from .. import emit
from .. import glyphfont
from . import models
from . import slice as sl
from . import typeset
from .. import verify

NINE = ("panel", "plate", "button")
SPRITE = ("icon", "image", "sprite", "quad", "circle")


def norm(s):
    return re.sub(r"[\W_]+", "", s).lower()


def inside(box, outer, pad=0):
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return outer[0] - pad <= cx <= outer[2] + pad and outer[1] - pad <= cy <= outer[3] + pad


def _finish(blocks):
    for bl in blocks:
        bs = [l["box"] for l in bl["lines"]]
        bl["box"] = [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]
        bl["raw"] = " ".join(l["text"] for l in bl["lines"])
    return sorted(blocks, key=lambda b: (b["box"][1], b["box"][0]))


def group_blocks(lines, n_expected=None):
    """Group OCR lines into text blocks (name / category / description ...).
    Without a target count: merge lines that are close and similar in height.
    With a target count (the spec lists the roles): start from single lines and keep merging the closest
    vertically-adjacent pair (smallest gap/height) until the count matches."""
    blocks = [{"lines": [ln]} for ln in sorted(lines, key=lambda l: (l["box"][1], l["box"][0]))]

    def pair_cost(a, b):
        la, lb = a["lines"][-1]["box"], b["lines"][0]["box"]
        ha, hb = la[3] - la[1], lb[3] - lb[1]
        if abs(la[0] - lb[0]) > 10 or lb[1] < la[3] - 2:
            return None
        return (lb[1] - la[3]) / max(ha, hb) + abs(ha - hb) / max(ha, hb)

    def best_pair():
        best = None
        for i, a in enumerate(blocks):
            for j, b in enumerate(blocks):
                if i != j:
                    c = pair_cost(a, b)
                    if c is not None and (best is None or c < best[0]):
                        best = (c, i, j)
        return best

    while True:
        bp = best_pair()
        if bp is None:
            break
        c, i, j = bp
        if n_expected is None:
            if c > 0.45:
                break
        elif len(blocks) <= n_expected:
            break
        blocks[i]["lines"] += blocks[j]["lines"]
        del blocks[j]
    return _finish(blocks)


def synth_background(img, nodes, path):
    """Reference minus its UI: inpaint the boxes of the top-level elements. Panels cover most of it again, so the
    fill only has to be plausible in the gaps and around chamfered corners."""
    from .. import inpaint as _inp
    H, W = img.shape[:2]
    mask = np.zeros((H, W), np.uint8)
    for n in nodes:
        x0, y0, x1, y1 = [int(v) for v in n.box]
        mask[max(0, y0 - 3):min(H, y1 + 3), max(0, x0 - 3):min(W, x1 + 3)] = 255
    if mask.mean() > 0.97 * 255:
        return None
    small = cv2.resize(img, (W // 2, H // 2), interpolation=cv2.INTER_AREA)
    ms = cv2.resize(mask, (W // 2, H // 2), interpolation=cv2.INTER_NEAREST)
    fill = cv2.resize(_inp.inpaint(small, ms), (W, H), interpolation=cv2.INTER_CUBIC)
    out = img.copy()
    out[mask > 0] = fill[mask > 0]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imwrite(path, out)
    return path


class Node:
    def __init__(self, el, box, k, dx, dy):
        self.el, self.id, self.type, self.box, self.k = el, el["id"], el["type"], list(box), k
        self.children = []
        self.blocks = []  # text blocks (labels)
        self.text = None  # button text
        self.dx, self.dy = dx, dy
        self.quad, self.ang, self.text_lines = None, 0.0, []


def make_node(el, dx, dy, k=0, box=None):
    quad = None
    if el["type"] == "quad":  # rotated card given as 4 corner points (TL, TR, BR, BL)
        pts = np.array(el["points"], np.float32)
        w = float(np.linalg.norm(pts[1] - pts[0]))
        h = float(np.linalg.norm(pts[3] - pts[0]))
        cx, cy = pts.mean(0)
        box = [int(round(cx - w / 2)), int(round(cy - h / 2)), int(round(cx + w / 2)), int(round(cy + h / 2))]
        quad = pts
    b = box or [el["box"][0] + dx, el["box"][1] + dy, el["box"][2] + dx, el["box"][3] + dy]
    n = Node(el, b, k, dx, dy)
    if quad is not None:
        n.quad = quad
        n.ang = float(np.arctan2(quad[1][1] - quad[0][1], quad[1][0] - quad[0][0]))
    for ch in el.get("children", []):
        if ch.get("repeat") == "find" and _CTX.get("img") is not None and k == 0:
            # repeated children (cards in a shop panel, slots in a grid): search inside this parent only
            for c2 in expand(ch, _CTX["img"], _CTX.get("ocr", ()), region=b):
                n.children.append(c2)
        elif ch.get("repeat") == "find" and k > 0:
            continue
        else:
            n.children.append(make_node(ch, dx, dy, k))
    return n


_CTX = {}


def expand(el, img, ocr=(), region=None):
    _CTX["img"], _CTX["ocr"] = img, ocr
    if el["type"] == "circles":  # medallions found by Hough transform (map nodes, badges)
        found = detect.find_circles(img, el["region"], tuple(el.get("radius", (30, 48))), p2=el.get("p2", 35))
        R = int(round(float(np.median([r for _, _, r in found])) * el.get("scale", 1.2))) if found else 0
        if el.get("paths", True):  # drawn connections between the nodes -> Line2D
            el["_paths"] = [(found[i][:2], found[j][:2], w) for i, j, w, _ in detect.find_paths(img, found)]
            el["_found"] = found
        nodes = []
        for k, (cx, cy, r) in enumerate(found):
            n = Node(el, [cx - R, cy - R, cx + R, cy + R], k, 0, 0)
            n.type = "circle"
            reg = [cx - R - 30, int(cy + 0.3 * R), cx + R + 30, cy + R + 34]
            n.text_lines = [l for l in detect.ocr_region(img, reg) if abs((l["box"][0] + l["box"][2]) / 2 - cx) < R + 12]
            if not n.text_lines:
                n.text_lines = [l for l in ocr if abs((l["box"][0] + l["box"][2]) / 2 - cx) < R + 12
                                and cy + 0.35 * R <= (l["box"][1] + l["box"][3]) / 2 <= cy + R + 40]
            nodes.append(n)
        return nodes
    if el["type"] == "quad":
        return [make_node(el, 0, 0)]
    ex = el["box"]
    if el.get("repeat") == "find":
        found = detect.find_repeats(img, ex, ring=el.get("ring", 18), max_dist=el.get("max_dist", 0.12), region=region)
        boxes = [f[:4] for f in found] or [ex]
    else:
        boxes = [ex]
    nodes = []
    for k, b in enumerate(boxes):
        nodes.append(make_node(el, b[0] - ex[0], b[1] - ex[1], k, b))
    return nodes


def walk(nodes):
    for n in nodes:
        yield n
        yield from walk(n.children)


def build(spec_path, game_path, pack_root, out, godot=None, do_verify=True, base_dir=None, models_dir=None, assets=None):
    spec = json.load(open(spec_path, encoding="utf-8"))
    acat = None
    if assets:  # the game's own asset catalog: drawn parts that exist as clean files replace the cut-outs
        from .. import assets as assets_mod
        acat = assets_mod.Catalog(assets)
    asset_used = {}
    game = json.load(open(game_path, encoding="utf-8"))
    W, H = game["viewport"]
    ref_path = os.path.join(pack_root, spec["ref"])
    img = cv2.imread(ref_path)
    assert img.shape[1] == W and img.shape[0] == H, "reference size %s != game viewport %s" % (img.shape[:2], (W, H))
    fixes = {norm(k): v for k, v in spec.get("text_fix", {}).items()}

    for d in ("assets/ui/ninepatch", "assets/ui/icons", "assets/ui/screens", "assets/fonts", "themes", "scenes"):
        os.makedirs(os.path.join(out, d), exist_ok=True)

    # ---- 1. detect
    ocr = detect.ocr_boxes(img)

    dets = models.detections(models_dir, ref_path) if models_dir else []

    def refine(el):  # rough vision boxes -> SAM 3 box (if available) -> drawn frame edges
        if el.get("box") and dets:
            el["box"], el["sam3_iou"] = models.snap(el["box"], dets)
        if el.get("box") and el["type"] in ("button", "plate", "panel") and el.get("refine", spec.get("refine", True)):
            el["rough_box"] = list(el["box"])
            el["box"] = detect.refine_frame(img, el["box"])
        for ch in el.get("children", []):
            refine(ch)
    for el in spec["elements"]:
        refine(el)
    top = []
    for el in spec["elements"]:
        top.append(expand(el, img, ocr))
    all_nodes = [n for group in top for n in group]

    # ---- 2. text items: one per button / text block
    def own_lines(n):
        kids = [c.box for c in walk(n.children) if c.type != "bar"]  # a bar's value text stays the parent's label
        return [l for l in ocr if inside(l["box"], n.box) and not any(inside(l["box"], kb) for kb in kids)]

    items = []
    for n in walk(all_nodes):
        if n.type == "button" and n.el.get("text_box") and len((n.el.get("text") or "").strip()) == 1 \
                and not n.el["text"].strip().isalnum():
            n.symbol = True  # "+", "-", ">" ... -> Button.icon cut from the reference, not a font glyph
            n.text = ""
            continue
        if n.type == "button":
            lines = [dict(l) for l in own_lines(n)]
            for l in lines:
                il = l.get("icon_left")
                if il and not any(c.type in SPRITE and c.box[0] <= il[0] + 4 and c.box[2] >= il[2] - 4 for c in n.children):
                    # an icon the OCR had read as a letter (lock icon in "QLOCK"): keep it as a picture on the
                    # button instead of painting it out with the text (Merchant lesson)
                    pad = 3
                    ib = [il[0] - pad, l["box"][1] - pad, il[2] + pad, l["box"][3] + pad]
                    ic = Node({"id": n.id + "_icon", "type": "icon", "box": ib, "matte": True}, ib, n.k, 0, 0)
                    n.children.append(ic)
            if n.el.get("text_box"):
                tb = n.el["text_box"]
                lines = [{"box": [tb[0] + n.dx, tb[1] + n.dy, tb[2] + n.dx, tb[3] + n.dy], "text": n.el.get("text", "")}]
            raw = " ".join(l["text"] for l in lines)
            if lines and not n.el.get("text") and not n.el.get("text_box"):
                # read the button again, upscaled and alone: full-screen OCR invents letters between words
                # ("TORCH 1 15G" for "TORCH   15G" next to a flame icon) - Merchant lesson
                ib = [c.box for c in n.children if c.type in ("icon", "image", "sprite")]
                reg = detect.ocr_region(img, n.box)
                reg = [r for r in reg if not any(inside(r["box"], b) for b in ib)]
                if reg:
                    raw2 = " ".join(r["text"] for r in sorted(reg, key=lambda r: (r["box"][1] // 20, r["box"][0])))
                    if raw2.replace(" ", "") and len(raw2.replace(" ", "")) >= 0.6 * len(raw.replace(" ", "")):
                        raw = raw2
                        for l in lines:
                            l["text"] = raw if len(lines) == 1 else l["text"]
            n.text = n.el.get("text") or fixes.get(norm(raw), raw)
            role = n.el.get("role", "button")
            if len(lines) == 1 and n.el.get("text"):  # measure the glyphs that will be drawn ("CHOOSE >")
                lines[0]["text"] = n.el["text"]
            if lines and not n.el.get("text_box"):  # one button label, measured over the whole content area: OCR boxes often miss ">" "+" etc.
                w_, h_ = n.box[2] - n.box[0], n.box[3] - n.box[1]
                ob = [min(l["box"][0] for l in lines), min(l["box"][1] for l in lines), max(l["box"][2] for l in lines), max(l["box"][3] for l in lines)]
                # the text area starts after an icon on the left (a child icon, or an icon the OCR had read as a
                # letter): centring over the whole button put "RATIONS" under its own icon (Merchant lesson)
                left = n.box[0] + int(0.1 * w_)
                for c in n.children:
                    if c.type in ("icon", "image", "sprite") and c.box[1] < ob[3] and c.box[3] > ob[1] and c.box[2] <= ob[0] + 6:
                        left = max(left, c.box[2] + 4)
                for l in lines:
                    if l.get("icon_left"):
                        left = max(left, l["icon_left"][2] + 2)
                bx = [min(max(ob[0], left), left) if left <= ob[0] else ob[0], max(n.box[1] + int(0.14 * h_), ob[1] - 2),
                      max(ob[2], n.box[2] - int(0.1 * w_)), min(n.box[3] - int(0.14 * h_), ob[3] + 2)]
                lines = [{"box": bx, "text": n.el.get("text") or raw, "core": ob}]
            it = {"key": (role, n.id), "role": role, "lines": lines, "node": n, "kind": "button"}
            n.item = it
            items.append(it)
        elif n.type in ("panel", "plate", "image", "sprite", "circle") and (n.el.get("texts") or n.el.get("label_role")):
            roles = n.el.get("texts") or n.el["label_role"]
            lines = [dict(l) for l in (n.text_lines if n.type == "circle" else own_lines(n))]
            if n.el.get("merge") is False:
                blocks = _finish([{"lines": [l]} for l in lines])
            else:
                blocks = group_blocks(lines, None if isinstance(roles, str) else len(roles))
            for i, bl in enumerate(blocks):
                role = roles if isinstance(roles, str) else roles[min(i, len(roles) - 1)]
                bl["role"] = role
                it = {"key": (role, None), "role": role, "lines": bl["lines"], "node": n, "kind": "label", "block": bl}
                n.blocks.append(it)
                items.append(it)

    typeset.measure_items(img, items)
    # one role can hold two text sizes (stat labels 16 px, stat values 23 px): split it so each size gets its
    # own style and glyph font
    by_role = {}
    for it in items:
        if it["kind"] == "label":
            by_role.setdefault(it["role"], []).append(it)
    for role, its in by_role.items():
        hs = sorted({ln["m"]["ink"][3] - ln["m"]["ink"][1] for it in its for ln in it["lines"] if "m" in ln})
        if len(hs) < 2 or hs[-1] / max(1, hs[0]) < 1.3:
            continue
        gaps = [(hs[i + 1] / max(1, hs[i]), i) for i in range(len(hs) - 1)]
        g, i = max(gaps)
        if g < 1.15:
            continue
        cut = hs[i]
        for it in its:
            h0 = it["lines"][0]["m"]["ink"][3] - it["lines"][0]["m"]["ink"][1] if it["lines"] and "m" in it["lines"][0] else 0
            if h0 > cut:
                it["key"] = (role + "_lg", None)
    # ... and two colours (gold labels, white values): split by colour too
    by_key = {}
    for it in items:
        if it["kind"] == "label" and it["lines"] and "m" in it["lines"][0]:
            by_key.setdefault(it["key"], []).append(it)
    for key, its in by_key.items():
        cols = [np.array(it["lines"][0]["m"]["colour"]) for it in its]
        if len(cols) < 2:
            continue
        d = [[np.linalg.norm(a - b) for b in cols] for a in cols]
        i, j = np.unravel_index(int(np.argmax(d)), (len(cols), len(cols)))
        if d[i][j] < 0.3:
            continue
        for it, c in zip(its, cols):
            if np.linalg.norm(c - cols[j]) < np.linalg.norm(c - cols[i]):
                it["key"] = (key[0] + "_c2", None)
    for it in items:  # display text after icon stripping / fixes
        if it["kind"] == "label":
            joined = " ".join(l["text"] for l in it["lines"])
            fx = fixes.get(norm(joined))
            it["text"] = fx if fx else "\n".join(l["text"] for l in it["lines"])
        elif it["node"].el.get("text") is None and it["lines"]:
            it["node"].text = fixes.get(norm(it["lines"][0]["text"]), it["lines"][0]["text"])
    items = [it for it in items if it["lines"]]
    for n in walk(all_nodes):
        n.blocks = [it for it in n.blocks if it["lines"]]
    fonts = typeset.choose_fonts([items], game)
    styles = typeset.role_styles(items, game, fonts)
    glyphs = typeset.text_mask_full(img.shape, items)
    for it in items:
        if it["kind"] == "button" and it["key"] in styles:
            typeset.clamp_to_box(styles[it["key"]], it["node"].box)
    rich_roles = {it["role"] for it in items if it["kind"] == "label" and any(ln.get("words") for ln in it["lines"])}
    # letters cut from the reference itself -> bitmap font per text style (TTF stays as fallback)
    glyph_log = []
    if game.get("glyph_fonts", True):
        for key, st in styles.items():
            sname, nid = key
            role = sname.replace("_lg", "").replace("_c2", "")
            if game["roles"][role].get("glyph", True) is False or role in rich_roles:
                continue
            sel = [it for it in items if it["key"] == key]
            caps = [ln["m"]["ink"][3] - ln["m"]["ink"][1] for it in sel for ln in it["lines"] if "m" in ln]
            if not caps or np.median(caps) < game.get("glyph_min_px", 16):
                continue  # tiny outlined labels cut unreliably: keep the TTF
            c_ = st.get("colour") or [1, 1, 1]
            if 0.2126 * c_[0] + 0.7152 * c_[1] + 0.0722 * c_[2] < 0.3:
                # dark letters on a light plate (price tag): the cut takes the plate along and Godot multiplies it
                # by the dark font colour -> black boxes. Dark text stays TTF (Merchant lesson)
                glyph_log.append({"style": "glyph_%s%s" % (sname, "_" + nid if nid else ""), "read_back": None, "used": False, "why": "dark text"})
                continue
            name = "glyph_%s%s" % (sname, "_" + nid if nid else "")
            info = glyphfont.build(img, sel, role, os.path.join(out, "assets/fonts"), name, st["path"], st["colour"])
            if info and len(info["chars"]) >= 3:
                texts = [ln.get("text", "") for it in sel for ln in it["lines"]] or [it.get("text", "") for it in sel]
                ok, score = glyphfont.self_test(os.path.join(out, "assets/fonts", name + ".fnt"), texts)
                glyph_log.append({"style": name, "read_back": score, "used": ok})
                if not ok:
                    continue  # the TTF match draws this role instead
                info["res"] = "assets/fonts/%s.fnt" % name
                st["bm"] = info
    for st in styles.values():
        if "outline" in st:
            st["outline"]["px"] = int(game.get("outline_scale", 4) * min(3, st["outline"]["size"]))  # Godot: ~size/4 px visible per side

    # ---- 3. textures
    theme = emit.Theme()
    exemplar = {}
    for group in top:
        for n in group:
            exemplar.setdefault(n.id, n) if n.k == 0 else None
    # exemplar instance = the one whose box equals the spec box
    ex_by_id = {}
    for n in walk(all_nodes):
        if "box" in n.el and list(n.el["box"]) == n.box:
            ex_by_id.setdefault(n.id, n)

    styles_tex = {}

    def catalog_asset(n):
        """-> catalog asset id for this element: explicit "asset", or "auto" (shape+colour match against the catalog)."""
        if acat is None:
            return None
        q = n.el.get("asset", spec.get("assets"))
        kind = "button" if n.type == "button" else "panel"
        if not q:
            return None
        if q == "auto":
            best = assets_mod.match_box(img, n.box, acat, kind, top=2)
            # same art: high score and clearly ahead of the runner-up (wrong art scores <0.47 in tests)
            gap = best[0][0] - best[1][0] if len(best) > 1 else 1
            if best and ((best[0][0] >= n.el.get("asset_min", 0.52) and gap >= 0.1) or (best[0][0] >= 0.45 and gap >= 0.18)):
                return best[0][1]
            return None
        hit, what = acat.find(q, kind)
        if what == "family":
            st = acat.F[hit].get("states") or {}
            return st.get("normal") or next(iter(st.values()), None)
        return hit

    for nid, n in ex_by_id.items():
        aid = catalog_asset(n) if n.type in NINE else None
        if aid:
            rgba = acat.rgba(aid)
            p = "assets/ui/ninepatch/%s.png" % nid
            cv2.imwrite(os.path.join(out, p), rgba)
            m = acat.A[aid].get("margins") or list(sl.auto_margins(rgba.shape[1], rgba.shape[0]))
            styles_tex[nid] = {"tex": p, "margins": tuple(int(v) for v in m)}
            fam = acat.A[aid].get("family")
            if n.type == "button" and fam:
                from .. import fallback as fb_mod
                states = acat.F[fam]["states"]
                synth = fb_mod.state_variants(rgba)
                styles_tex[nid]["states"] = {}
                for stn in ("hover", "pressed", "disabled"):
                    s_rgba = acat.rgba(states[stn]) if stn in states else synth[stn]
                    if s_rgba.shape[:2] != rgba.shape[:2]:
                        s_rgba = cv2.resize(s_rgba, (rgba.shape[1], rgba.shape[0]), interpolation=cv2.INTER_AREA)
                    sp = "assets/ui/ninepatch/%s_%s.png" % (nid, stn)
                    cv2.imwrite(os.path.join(out, sp), s_rgba)
                    styles_tex[nid]["states"][stn] = sp
            asset_used[nid] = aid
            continue
        if n.type in NINE:
            kids = [c.box for c in walk(n.children)]
            lines = [l["box"] for l in ocr if inside(l["box"], n.box) and not any(inside(l["box"], kb) for kb in kids)]
            if n.el.get("text_box"):
                lines.append(n.el["text_box"])  # glyph the OCR cannot read (-, +)
            w, h = n.box[2] - n.box[0], n.box[3] - n.box[1]
            margins = tuple(n.el.get("margins") or sl.auto_margins(w, h))
            if n.type == "plate" and n.el.get("ornate", True) and not n.el.get("repeat"):
                # ornate plate: real silhouette (alpha) + crests/chains as separate sprites
                tmask = np.zeros(img.shape[:2], np.uint8)
                x0_, y0_, x1_, y1_ = n.box
                tmask[y0_:y1_, x0_:x1_] = glyphs[y0_:y1_, x0_:x1_]
                tex, M, R, orns = sl.ornate_plate(img, n.box, tmask, margins)
                p = "assets/ui/ninepatch/%s.png" % nid
                cv2.imwrite(os.path.join(out, p), tex)
                styles_tex[nid] = {"tex": p, "margins": tuple(int(v) for v in M)}
                n.body = list(n.box)
                n.box = [int(v) for v in R]
                n.ornaments = []
                for i, (o, rect) in enumerate(orns):
                    op = "assets/ui/icons/%s_orn%d.png" % (nid, i)
                    cv2.imwrite(os.path.join(out, op), o)
                    n.ornaments.append((op, [int(v) for v in rect]))
                # the same plate inside the other copies of a repeated parent (price tag on card 2 and 3) must get
                # the same grown box and ornaments, shifted; only the exemplar was fixed before (Merchant lesson)
                for m in walk(all_nodes):
                    if m is not n and m.id == nid and not hasattr(m, "body"):
                        ddx, ddy = m.box[0] - n.body[0], m.box[1] - n.body[1]
                        m.body = list(m.box)
                        m.box = [n.box[0] + ddx, n.box[1] + ddy, n.box[2] + ddx, n.box[3] + ddy]
                        m.ornaments = [(op, [r[0] + ddx, r[1] + ddy, r[2] + ddx, r[3] + ddy]) for op, r in n.ornaments]
                continue
            clean, mask = sl.clean_crop(img, n.box, kids, lines, "pixels" if n.type in ("button", "plate") else "rect", glyphs)
            # full-size clean crop too: a game screen that keeps the reference layout uses it 1:1 (no 9-slice
            # squeeze, so inner dividers such as an icon box inside a button survive) - Merchant v3 lesson
            fp = "assets/ui/full/%s.png" % nid
            os.makedirs(os.path.join(out, "assets/ui/full"), exist_ok=True)
            if not os.path.exists(os.path.join(out, fp)):
                full = clean if clean.shape[2] == 4 else cv2.cvtColor(clean, cv2.COLOR_BGR2BGRA)
                cv2.imwrite(os.path.join(out, fp), full)
            tex = sl.make_ninepatch(clean, margins, mask, src_dx=n.el.get("src_dx", 0))
            p = "assets/ui/ninepatch/%s.png" % nid
            cv2.imwrite(os.path.join(out, p), tex)
            styles_tex[nid] = {"tex": p, "margins": margins}
    for n in walk(all_nodes):
        if n.type == "bar":  # drawn progress bar -> TextureProgressBar
            r = sl.progress_bar(img, n.box, glyphs, n.el.get("border", 4))
            if r:
                under, prog, n.value, n.border = r
                cv2.imwrite(os.path.join(out, "assets/ui/icons/%s_%d_under.png" % (n.id, n.k)), under)
                cv2.imwrite(os.path.join(out, "assets/ui/icons/%s_%d_progress.png" % (n.id, n.k)), prog)
            continue
        if getattr(n, "symbol", False):
            tb = n.el["text_box"]
            cv2.imwrite(os.path.join(out, "assets/ui/icons/%s_%d.png" % (n.id, n.k)),
                        sl.symbol_icon(img, n.box, [tb[0] + n.dx, tb[1] + n.dy, tb[2] + n.dx, tb[3] + n.dy]))
        if n.type in SPRITE:
            path = os.path.join(out, "assets/ui/icons/%s_%d.png" % (n.id, n.k))
            if n.type == "quad":
                warped, _, _ = sl.warp_quad(img, n.quad)
                cv2.imwrite(path, warped)
                continue
            if n.type == "circle":
                lines = [l["box"] for l in n.text_lines]
            elif n.type in ("image", "sprite"):
                lines = [l["box"] for l in ocr if inside(l["box"], n.box)]
            else:
                lines = []
            clean, _ = sl.clean_crop(img, n.box, (), lines, "pixels", glyphs)
            if n.type == "circle":
                h, w = clean.shape[:2]
                clean = sl.to_bgra(clean, sl.circle_alpha(h, w, w / 2))
            elif n.type == "sprite":
                clean = sl.to_bgra(clean, sl.grabcut_alpha(clean, **n.el.get("grabcut", {})))
            elif n.type == "icon" and n.el.get("matte", True):
                mt = sl.icon_matte(clean)
                if mt is None:
                    mt = sl.icon_matte_ctx(img, n.box, clean)
                if mt is not None:
                    clean = mt
            cv2.imwrite(path, clean)

    # ---- 4. theme
    for nid, st_ in styles_tex.items():
        n = ex_by_id[nid]
        if n.type in ("panel", "plate"):
            theme.stylebox("sb_" + nid, st_["tex"], st_["margins"])
            theme.res += ['Style_%s/base_type = &"Panel"' % nid, 'Style_%s/styles/panel = SubResource("sb_%s")' % (nid, nid)]
        else:
            ms = game["button_states"]
            role = n.el.get("role", "button")
            key = (role, nid)
            st = styles.get(key)
            content = None
            it = getattr(n, "item", None)
            if st and it and it["lines"]:
                content = typeset.button_content_margins(st, it["lines"][0], n.box)
            stx = styles_tex[nid].get("states")
            theme.stylebox("sb_%s_n" % nid, styles_tex[nid]["tex"], styles_tex[nid]["margins"], None, content)
            if stx:  # real state art from the game's assets
                for stn, sfx in (("hover", "h"), ("pressed", "p"), ("disabled", "d")):
                    theme.stylebox("sb_%s_%s" % (nid, sfx), stx[stn], styles_tex[nid]["margins"], None, content)
            else:
                theme.stylebox("sb_%s_h" % nid, styles_tex[nid]["tex"], styles_tex[nid]["margins"], "Color(%s, %s, %s, 1)" % tuple(ms["hover"]), content)
                theme.stylebox("sb_%s_p" % nid, styles_tex[nid]["tex"], styles_tex[nid]["margins"], "Color(%s, %s, %s, 1)" % ((ms["pressed"],) * 3), content)
                theme.stylebox("sb_%s_d" % nid, styles_tex[nid]["tex"], styles_tex[nid]["margins"], "Color(%s, %s, %s, 0.85)" % ((ms["disabled"],) * 3), content)
            theme.sub.append('[sub_resource type="StyleBoxEmpty" id="sb_empty_%s"]\n' % nid)
            v = "Btn_" + nid
            theme.res.append('%s/base_type = &"Button"' % v)
            if st:
                fv = theme.font_variation("fv_btn_" + nid, "assets/fonts/" + os.path.basename(st["path"]), st)
                theme.text_style(v, fv, st, states=True)
            for stn, sfx in (("normal", "n"), ("hover", "h"), ("pressed", "p"), ("disabled", "d")):
                theme.res.append('%s/styles/%s = SubResource("sb_%s_%s")' % (v, stn, nid, sfx))
            theme.res.append('%s/styles/focus = SubResource("sb_empty_%s")' % (v, nid))
    for key, st in sorted(styles.items(), key=lambda kv: str(kv[0])):
        if key[1] is not None:
            continue
        role = key[0]  # style name (role, or role_lg for the larger size of a split role)
        v = "Role_" + role
        fv = theme.font_variation("fv_" + role, "assets/fonts/" + os.path.basename(st["path"]), st)
        theme.res.append('%s/base_type = &"Label"' % v)
        theme.text_style(v, fv, st)
        if role in rich_roles or role.replace("_lg", "").replace("_c2", "") in rich_roles:
            theme.rich_style("Rich_" + role, fv, st)
    for path in {st["path"] for st in styles.values()}:
        shutil.copy(path, os.path.join(out, "assets/fonts", os.path.basename(path)))

    # ---- 5. scene
    name = os.path.splitext(os.path.basename(spec_path))[0]
    sc = emit.Scene()
    th = sc.ext_res("Theme", "themes/theme.tres")
    os.makedirs(os.path.join(out, "scripts"), exist_ok=True)
    shutil.copy(os.path.join(os.path.dirname(__file__), "ui_autofit.gd"), os.path.join(out, "scripts/ui_autofit.gd"))
    autofit = sc.ext_res("Script", "scripts/ui_autofit.gd")
    sc.node(spec["screen"], "Control", None, ["layout_mode = 3", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0",
                                              "grow_horizontal = 2", "grow_vertical = 2", 'theme = ExtResource("%s")' % th])
    bg_src = os.path.join(pack_root, spec["bg"]) if spec.get("bg") else None
    lbg = models.background(models_dir, ref_path) if models_dir else None
    if lbg:  # LayerD background: the reference itself with the UI peeled off, so it is pixel-aligned
        bg_src = lbg
    if not bg_src and spec.get("auto_bg", True):
        # no UI-free background was supplied: paint the UI out of the reference ourselves (LaMa), otherwise
        # every gap between panels shows the clear colour. Lesson (Merchant): the 4 tuned screens all had a
        # hand-made bg_clean; the first unseen screen had none and rendered grey.
        bg_src = synth_background(img, all_nodes, os.path.join(out, "assets/ui/screens", "bg_" + name + "_auto.png"))
        lbg = bg_src
    if bg_src:
        bname = "bg_" + name + ".png" if lbg else os.path.basename(bg_src)
        shutil.copy(bg_src, os.path.join(out, "assets/ui/screens", bname))
        t = sc.ext_res("Texture2D", "assets/ui/screens/" + bname)
        sc.node("Background", "TextureRect", ".", ["layout_mode = 1", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0",
                                                   "grow_horizontal = 2", "grow_vertical = 2", 'texture = ExtResource("%s")' % t, "expand_mode = 1", "stretch_mode = 6"])

    placed = []  # for the text check in verify

    def label(n_parent, path, it, parent_box):
        role = it["role"]
        st = styles.get(it["key"])
        if not st:
            return
        rc = game["roles"][role]
        align = typeset.infer_align(it["lines"], parent_box, rc, n_parent.blocks)
        rect, ls = typeset.label_place(st, it["lines"], align, parent_box, W)
        # give the label the free space around it (not just the reference text's width), so longer game text
        # has room; ui_autofit.gd shrinks/trims what still does not fit
        pw = parent_box[2] - parent_box[0]
        mx = max(8, int(0.04 * pw))
        lim_r = parent_box[2] - mx
        for c in n_parent.children:  # stop before a sibling (button, icon) on the same row
            if c.box[1] < rect[3] and c.box[3] > rect[1] and c.box[0] >= rect[0] + 10:
                lim_r = min(lim_r, c.box[0] - 6)
        if align == "center":
            cx = (rect[0] + rect[2]) / 2
            half = max((rect[2] - rect[0]) / 2, min(cx - (parent_box[0] + mx), lim_r - cx))
            rect = [int(cx - half), rect[1], int(cx + half), rect[3]]
        else:
            rect = [rect[0], rect[1], max(rect[2], int(lim_r)), rect[3]]
        if rc.get("wrap") and len(it["lines"]) > 1:  # wrapped text may use the height down to the next block
            below = [o["lines"][0]["m"]["ink"][1] for o in n_parent.blocks if o is not it and o["lines"]
                     and o["lines"][0]["m"]["ink"][1] > rect[1] + 4]
            lim_b = min(below + [parent_box[3] - mx]) - 2
            rect = [rect[0], rect[1], rect[2], max(rect[3], int(lim_b))]
        rich = any(ln.get("words") for ln in it["lines"])
        esc = lambda t: t.replace('"', '\\"').replace("\n", "\\n")
        if rich:  # multi-coloured words -> RichTextLabel with [color] runs
            code = typeset.bbcode(it["lines"])
            if align == "center":
                code = "[center]%s[/center]" % code
            props = emit.abs_props(rect, parent_box) + ['theme_type_variation = &"Rich_%s"' % it["key"][0], "bbcode_enabled = true",
                                                        'text = "%s"' % esc(code), "fit_content = true", "scroll_active = false",
                                                        "autowrap_mode = %d" % (3 if rc.get("wrap") and len(it["lines"]) > 1 else 0),
                                                        "theme_override_constants/line_separation = %d" % (ls if ls is not None else 0)]
            typ = "RichTextLabel"
        else:
            typ = "Label"
            props = emit.abs_props(rect, parent_box) + ['theme_type_variation = &"Role_%s"' % it["key"][0],
                                                        'text = "%s"' % esc(it["text"]), "vertical_alignment = 0"]
            if align == "center":
                props.append("horizontal_alignment = 1")
            if rc.get("wrap") and len(it["lines"]) > 1:
                props.append("autowrap_mode = 3")
            props.append("theme_override_constants/line_spacing = %d" % (ls if ls is not None else 0))
        ln0 = it["lines"][0]
        if abs(ln0["style"]["size"] - st["size"]) > max(1.5, 0.08 * st["size"]):
            if not st.get("bm"):
                props.append("theme_override_font_sizes/%s = %d" % ("normal_font_size" if rich else "font_size", ln0["style"]["size"]))
        if not rich and not st.get("bm") and typeset.colour_dist(ln0["m"]["colour"], st["colour"]) > 45:
            props.append("theme_override_colors/font_color = %s" % emit.col(ln0["m"]["colour"]))
        if st.get("bm"):  # glyph font: scale only if this line's letters are clearly bigger/smaller
            capl = ln0["m"]["ink"][3] - ln0["m"]["ink"][1]
            if capl and abs(capl / st["bm"]["cap"] - 1) > 0.12 and ln0["text"].isupper():
                props.append("theme_override_font_sizes/font_size = %d" % round(st["bm"]["size"] * capl / st["bm"]["cap"]))
        nname = "L_%s_%d_%d" % (role, ln0["box"][1], ln0["box"][0])
        if typ == "Label":
            props.append('script = ExtResource("%s")' % autofit)
        sc.node(nname, typ, path, props)
        for li, ln in enumerate(it["lines"]):
            placed.append({"text": ln["text"], "ink": ln["m"]["ink"], "colour": ln["m"]["colour"], "box": ln["box"],
                           "node": nname if li == 0 else None, "align": align})

    def emit_node(n, path, parent_box, mode, top_level=False):
        name = "%s%d" % (n.id, n.k) if n.k or n.el.get("repeat") else n.id
        if mode == "container":
            lay = ["layout_mode = 2", "custom_minimum_size = Vector2(%d, %d)" % (n.box[2] - n.box[0], n.box[3] - n.box[1])]
        elif mode == "anchored" and (n.el.get("layout") == "abs" or n.type in ("quad", "circle")):
            lay = emit.abs_props(n.box, [0, 0, W, H])
        elif mode == "anchored":
            lay = emit_anchor(n)
        else:
            lay = emit.abs_props(n.box, parent_box)
        if n.type == "bar":
            if getattr(n, "value", None) is None:
                return
            tu = sc.ext_res("Texture2D", "assets/ui/icons/%s_%d_under.png" % (n.id, n.k))
            tp = sc.ext_res("Texture2D", "assets/ui/icons/%s_%d_progress.png" % (n.id, n.k))
            bm = n.border + 2
            sc.node(name, "TextureProgressBar", path, lay + [
                "value = %.1f" % (100 * n.value), "nine_patch_stretch = true",
                "stretch_margin_left = %d" % bm, "stretch_margin_top = %d" % bm, "stretch_margin_right = %d" % bm,
                "stretch_margin_bottom = %d" % bm, 'texture_under = ExtResource("%s")' % tu,
                'texture_progress = ExtResource("%s")' % tp, "mouse_filter = 2"])
            return
        if n.type in ("panel", "plate"):
            sc.node(name, "Panel", path, lay + ['theme_type_variation = &"Style_%s"' % n.id])
            me_ = name if path == "." else path + "/" + name
            pw = n.box[2] - n.box[0]
            for i, (op, rect) in enumerate(getattr(n, "ornaments", [])):
                t = sc.ext_res("Texture2D", op)
                # centred ornaments stay centred when the plate is resized
                cx = (rect[0] + rect[2]) / 2 - n.box[0]
                lay_o = ["layout_mode = 1", "anchors_preset = -1", "anchor_left = 0.5", "anchor_right = 0.5",
                         "offset_left = %.1f" % (rect[0] - n.box[0] - pw / 2), "offset_right = %.1f" % (rect[2] - n.box[0] - pw / 2),
                         "offset_top = %.1f" % (rect[1] - n.box[1]), "offset_bottom = %.1f" % (rect[3] - n.box[1]),
                         "mouse_filter = 2"]
                sc.node("Ornament%d" % i, "TextureRect", me_, lay_o + ['texture = ExtResource("%s")' % t, "expand_mode = 1", "stretch_mode = 0"])
        elif n.type == "button":
            extra = []
            if getattr(n, "symbol", False):
                ic = sc.ext_res("Texture2D", "assets/ui/icons/%s_%d.png" % (n.id, n.k))
                extra = ['icon = ExtResource("%s")' % ic, "icon_alignment = 1", "vertical_icon_alignment = 1"]
            if not getattr(n, "symbol", False):
                extra.append('script = ExtResource("%s")' % autofit)
            sc.node(name, "Button", path, lay + ["custom_minimum_size = Vector2(%d, %d)" % (n.box[2] - n.box[0], n.box[3] - n.box[1]),
                                                 'theme_type_variation = &"Btn_%s"' % n.id, 'text = "%s"' % (n.text or "").replace('"', '\\"')] + extra)
        else:
            t = sc.ext_res("Texture2D", "assets/ui/icons/%s_%d.png" % (n.id, n.k))
            extra = []
            if n.type == "quad":
                extra = ["rotation = %.5f" % n.ang, "pivot_offset = Vector2(%.1f, %.1f)" % ((n.box[2] - n.box[0]) / 2, (n.box[3] - n.box[1]) / 2)]
            sc.node(name, "TextureRect", path, lay + ['texture = ExtResource("%s")' % t, "expand_mode = 1", "stretch_mode = 5"] + extra)
        me = name if path == "." else path + "/" + name
        for c in n.children:
            emit_node(c, me, n.box, "abs")
        for it in n.blocks:
            label(n, me, it, n.box)
        if n.type == "button" and getattr(n, "item", None) and n.item["lines"] and n.item["key"] in styles:
            for ln in n.item["lines"]:
                placed.append({"text": ln["text"], "ink": ln["m"]["ink"], "colour": ln["m"]["colour"], "box": ln["box"]})

    def emit_anchor(n):
        return emit.anchored_props(n.box, W, H)

    for group in top:
        first = group[0]
        if first.type == "circle" and first.el.get("_paths"):
            ps = first.el["_paths"]
            a, b, w = max(ps, key=lambda p: np.hypot(p[1][0] - p[0][0], p[1][1] - p[0][1]))
            wpx = max(8.0, 0.9 * float(np.median([p[2] for p in ps])))
            strip = detect.path_texture(img, a, b, wpx)
            tp = "assets/ui/icons/%s_path.png" % first.id
            cv2.imwrite(os.path.join(out, tp), strip)
            t = sc.ext_res("Texture2D", tp)
            sc.node(first.id + "_paths", "Control", ".", ["layout_mode = 1", "anchors_preset = 15", "anchor_right = 1.0",
                                                          "anchor_bottom = 1.0", "mouse_filter = 2"])
            for pi, (a, b, w) in enumerate(ps):
                sc.node("Path%d" % pi, "Line2D", first.id + "_paths",
                        ["points = PackedVector2Array(%.1f, %.1f, %.1f, %.1f)" % (a[0], a[1], b[0], b[1]),
                         "width = %.1f" % (strip.shape[0]), 'texture = ExtResource("%s")' % t,
                         "texture_mode = 1", "texture_repeat = 2", "default_color = Color(1, 1, 1, 1)"])
        if len(group) > 1 and group[0].el.get("repeat") == "find":
            xs0 = {n.box[0] for n in group}
            ys0 = {n.box[1] for n in group}
            vertical = max(xs0) - min(xs0) <= 4
            horizontal = max(ys0) - min(ys0) <= 4
            gb = [min(n.box[0] for n in group), min(n.box[1] for n in group), max(n.box[2] for n in group), max(n.box[3] for n in group)]
            if vertical or horizontal:
                sep = (group[1].box[1] - group[0].box[3]) if vertical else (group[1].box[0] - group[0].box[2])
                gname = first.id + "_list"
                sc.node(gname, "VBoxContainer" if vertical else "HBoxContainer", ".",
                        emit.anchored_props(gb, W, H) + ["theme_override_constants/separation = %d" % sep])
                for n in group:
                    emit_node(n, gname, gb, "container")
                continue
        for n in group:
            emit_node(n, ".", [0, 0, W, H], "anchored", True)

    name = os.path.splitext(os.path.basename(spec_path))[0]
    open(os.path.join(out, "themes/theme.tres"), "w", encoding="utf-8").write(theme.text())
    scene_txt = sc.text()
    if spec.get("layout", game.get("layout", "letterbox")) == "letterbox":
        scene_txt = emit.letterbox(scene_txt, W, H, spec["screen"])
    open(os.path.join(out, "scenes/%s.tscn" % name), "w", encoding="utf-8").write(scene_txt)
    emit.write_project(out, "uipipe " + name, name, W, H)
    json.dump({"ocr": ocr, "fonts": {g: {"font": os.path.basename(v[0]), "ranking": v[1]} for g, v in fonts.items()},
               "styles": {"%s/%s" % k: {kk: vv for kk, vv in v.items()} for k, v in styles.items()}, "texts": placed,
               "instances": {n.id + "#%d" % n.k: n.box for n in walk(all_nodes)}}, open(os.path.join(out, "resolved.json"), "w", encoding="utf-8"), indent=1)
    report = {"screen": name, "instances": len(list(walk(all_nodes))), "ocr_lines": len(ocr)}
    report["glyph_fonts"] = glyph_log
    report["catalog_assets"] = asset_used
    if do_verify and godot:
        shot = os.path.join(out, "render.png")
        errs = verify.render(godot, out, "res://scenes/%s.tscn" % name, shot, (W, H))
        report["godot_errors"] = errs
        report.update(verify.compare(ref_path, shot, os.path.join(out, "compare.png")))
        report["text"] = verify.text_check(ref_path, shot, placed)
        # closed loop: move every label by the error measured in the real Godot render, then render again
        for it_ in range(game.get("refine_passes", 1)):
            moves = {}
            for p_, r_ in zip(placed, report["text"]["lines"]):
                if p_.get("node") and "dy" in r_ and r_["text_ok"] >= 0.8 and 0.85 < r_.get("h_ratio", 0) < 1.15:
                    dx = -(r_["dcx"] if p_["align"] == "center" else r_["dx"])
                    dy = -r_["dy"]
                    if 0 < max(abs(dx), abs(dy)) <= 12:
                        moves[p_["node"]] = (dx, dy)
            if not moves:
                break
            scene_path = os.path.join(out, "scenes/%s.tscn" % name)
            txt = open(scene_path).read()
            open(scene_path, "w", encoding="utf-8").write(emit.shift_nodes(txt, moves))
            errs = verify.render(godot, out, "res://scenes/%s.tscn" % name, shot, (W, H))
            report["godot_errors"] = errs
            report.update(verify.compare(ref_path, shot, os.path.join(out, "compare.png")))
            report["text"] = verify.text_check(ref_path, shot, placed)
            report["refined_labels"] = len(moves)
        report["residuals"] = verify.residuals(ref_path, shot, os.path.join(out, "residuals.png"),
                                               [(n.id, n.box) for n in walk(all_nodes)])
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1)
    return report


def main():
    ap = argparse.ArgumentParser(description="reference UI image + spec -> Godot project")
    ap.add_argument("spec")
    ap.add_argument("--game", required=True)
    ap.add_argument("--pack", required=True, help="folder that the spec's ref/bg paths are relative to")
    ap.add_argument("--out", required=True)
    ap.add_argument("--godot", help="path to Godot binary; enables render + SSIM check")
    ap.add_argument("--models", help="uipipe_models.zip (or its folder) from colab/uipipe_models_colab.ipynb")
    ap.add_argument("--assets", help="catalog.json from `python -m uipipe.assets scan`: elements with \"asset\" (or spec \"assets\": \"auto\") use the clean game asset")
    a = ap.parse_args()
    mdir = a.models
    if mdir == "remote":  # Colab service (notebook cell 8): send the reference, get boxes + layers back
        from . import remote
        spec = json.load(open(a.spec, encoding="utf-8"))
        mdir, _ = remote.fetch([os.path.join(a.pack, spec["ref"])])
    print(json.dumps(build(a.spec, a.game, a.pack, a.out, a.godot, models_dir=models.open_models(mdir), assets=a.assets), indent=1))


if __name__ == "__main__":
    main()
