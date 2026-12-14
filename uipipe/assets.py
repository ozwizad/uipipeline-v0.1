"""Asset folder -> catalog. The agent reads catalog.md / contact sheets instead of opening hundreds of images.

    python -m uipipe.assets scan  <asset_dir> [--out <asset_dir>/.uipipe]
    python -m uipipe.assets find  <catalog.json> "gold icon"
    python -m uipipe.assets needs <catalog.json> needs.json [--style "..."]   -> missing.md / requests.json / fallbacks

What scan does for every file (incremental: unchanged files come from the cache):
  * type by extension (image / font / audio / other), duplicates by perceptual hash
  * kind: button, panel, bar, icon, background, sprite (animation strip/grid), tileset, sheet (several UI parts in one
    image -> split into pieces), glyph sheet, reference mockup, image. Name tokens first (English + Turkish), shape second.
  * families: Button_Play + Button_Play_Hover + ..._Pressed -> one button with states; hp_bar_bg + hp_bar_fill -> one bar
  * 9-slice margins for panels/buttons, palette, alpha, frame size for sprite strips
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import unicodedata

import cv2
import numpy as np

IMG = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga"}
FONT = {".ttf", ".otf", ".woff", ".woff2", ".fnt"}
AUDIO = {".wav", ".ogg", ".mp3", ".flac"}
SKIP_DIRS = {".uipipe", ".godot", ".import", ".git", "__pycache__"}

STATES = {"hover": {"hover", "over", "highlight", "highlighted", "focus", "focused", "hl", "uzerinde"},
          "pressed": {"pressed", "press", "down", "click", "clicked", "basili", "active"},
          "disabled": {"disabled", "disable", "inactive", "locked", "grey", "gray", "pasif", "kilitli"},
          "normal": {"normal", "idle", "default", "up", "base"}}
BAR_PARTS = {"empty": {"bg", "back", "background", "empty", "under", "trough", "frame", "bos", "arka"},
             "fill": {"fill", "full", "front", "progress", "dolu", "fg", "foreground"}}
KIND_WORDS = [  # order matters: first hit wins
    ("reference", {"ref", "mockup", "reference", "concept", "referans", "taslak"}),
    ("glyph_sheet", {"alphabet", "glyphs", "letters", "alfabe", "harfler"}),
    ("tileset", {"tile", "tiles", "tileset", "terrain", "zemin"}),
    ("sprite", {"char", "character", "characters", "hero", "player", "enemy", "enemies", "npc", "monster", "mob", "unit",
                "anim", "walk", "run", "attack", "sprite", "sprites", "karakter", "dusman"}),
    ("vfx", {"fx", "vfx", "effect", "particle", "spark", "explosion", "efekt"}),
    ("bar", {"bar", "progress", "hp", "health", "mana", "xp", "exp", "slider", "gauge", "meter", "stamina", "energy", "can"}),
    ("button", {"btn", "button", "buton", "dugme"}),
    ("panel", {"panel", "frame", "window", "dialog", "popup", "modal", "card", "kart", "box", "plate", "banner", "ribbon",
               "tooltip", "pencere", "cerceve", "pano", "slot"}),
    ("icon", {"icon", "icons", "ico", "ikon", "item", "items", "skill", "badge", "emblem", "coin", "gem", "currency",
              "symbol", "buff", "relic", "esya", "medallion", "node", "nodes", "crest", "intent", "status"}),
    ("background", {"bg", "background", "backgrounds", "backdrop", "arkaplan", "wallpaper", "scene"}),
    ("sheet", {"sheet", "atlas", "kit", "gemini"}),
]
SYN = {"altin": "gold", "kalp": "heart", "kilic": "sword", "kalkan": "shield", "iksir": "potion", "anahtar": "key",
       "yildiz": "star", "kafatasi": "skull", "yay": "bow", "yuzuk": "ring", "parsomen": "scroll", "ates": "fire",
       "buz": "ice", "yaprak": "leaf", "ay": "moon", "can": "hp", "health": "hp", "oyna": "play", "basla": "play",
       "start": "play", "ayarlar": "settings", "options": "settings", "geri": "back", "kapat": "close", "magaza": "shop",
       "store": "shop", "envanter": "inventory", "bag": "inventory", "elmas": "gem", "diamond": "gem", "coin": "gold",
       "money": "gold", "para": "gold", "buton": "button", "btn": "button", "ikon": "icon", "arkaplan": "background",
       "bg": "background", "kart": "card", "pencere": "window", "dusman": "enemy", "karakter": "character"}


TR_ASCII = str.maketrans("ıİçÇğĞöÖşŞüÜ", "iIcCgGoOsSuU")
STOP = {"ikonu", "butonu", "paneli", "cubugu", "bari", "the", "a", "of", "ui", "png"}


def tokens(path):
    s = path.translate(TR_ASCII)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"\(\d+\)|copy|kopya", " ", s)
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return [t for t in re.split(r"[^a-z0-9]+|(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", s.lower()) if t]


def dhash(gray, n=8):
    g = cv2.resize(gray, (n + 1, n), interpolation=cv2.INTER_AREA)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def palette(bgr, alpha=None, k=5):
    px = bgr.reshape(-1, 3)
    if alpha is not None:
        px = px[alpha.reshape(-1) > 128]
    if len(px) < k:
        return []
    px = px[:: max(1, len(px) // 4000)].astype(np.float32)
    _, lbl, cen = cv2.kmeans(px, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1), 2, cv2.KMEANS_PP_CENTERS)
    share = np.bincount(lbl.flatten(), minlength=k) / len(lbl)
    return [["#%02x%02x%02x" % tuple(int(v) for v in cen[i][::-1]), round(float(share[i]), 3)] for i in np.argsort(-share)]


def load_rgba(path):
    im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if im is None:
        return None
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
    elif im.shape[2] == 3:
        im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
    if im.dtype != np.uint8:
        im = (im / 257).astype(np.uint8)
    return im


def flat_border(bgr):
    """Gemini-style flat background? -> (is_flat, colour)."""
    b = np.vstack([bgr[:4].reshape(-1, 3), bgr[-4:].reshape(-1, 3), bgr[:, :4].reshape(-1, 3), bgr[:, -4:].reshape(-1, 3)]).astype(np.float32)
    med = np.median(b, axis=0)
    return bool(np.mean(np.linalg.norm(b - med, axis=1) < 18) > 0.93), med


def item_mask(rgba):
    """Foreground mask: alpha if the image has real transparency, else 'differs from the flat border colour'."""
    a = rgba[:, :, 3]
    if (a < 250).mean() > 0.01:
        return (a > 40).astype(np.uint8), "alpha"
    flat, med = flat_border(rgba[:, :, :3])
    if not flat:
        return None, "opaque"
    lab = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32)
    medl = cv2.cvtColor(np.uint8([[med]]), cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)
    return (np.linalg.norm(lab - medl, axis=2) > 14).astype(np.uint8), "flat"


def components(mask, min_frac=0.0015):
    m = cv2.morphologyEx(mask * 255, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(m, np.ones((7, 7), np.uint8)), 8)
    tot = mask.size
    return [tuple(int(v) for v in st[i, :4]) for i in range(1, n) if st[i, 4] >= max(30, min_frac * tot)]


def grid_frames(rgba, comps):
    """Animation strip / grid: equal cells that each hold one similar blob. -> (fw, fh, cols, rows) or None."""
    h, w = rgba.shape[:2]
    if len(comps) < 2:
        return None
    ws = np.array([c[2] for c in comps]); hs = np.array([c[3] for c in comps])
    if ws.std() > 0.25 * ws.mean() or hs.std() > 0.25 * hs.mean():
        return None
    for cols in range(2, 33):
        if w % cols:
            continue
        fw = w // cols
        for rows in range(1, 17):
            if h % rows:
                continue
            fh = h // rows
            if 0.5 <= fw / fh <= 2 and abs(cols * rows - len(comps)) <= max(1, len(comps) // 8) and ws.max() <= fw and hs.max() <= fh:
                return fw, fh, cols, rows
    return None


def tile_grid(bgr):
    """Opaque image made of equal square tiles (tileset)?"""
    h, w = bgr.shape[:2]
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    for t in (16, 24, 32, 48, 64, 128):
        if w % t or h % t or w // t < 3 or h // t < 2:
            continue
        cx = np.abs(np.diff(g, axis=1)).mean(0)
        cy = np.abs(np.diff(g, axis=0)).mean(1)
        bx = cx[t - 1::t][: w // t - 1].mean() if w // t > 1 else 0
        by = cy[t - 1::t][: h // t - 1].mean() if h // t > 1 else 0
        if bx > 2.5 * (cx.mean() + 1e-3) and by > 2.5 * (cy.mean() + 1e-3):
            return t
    return None


def centre_plain(rgba):
    g = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
    h, w = g.shape
    c = g[int(h * .3):int(h * .7) + 1, int(w * .3):int(w * .7) + 1]
    return float(np.abs(np.diff(c, axis=1)).mean()) if c.size > 4 else 99.0


def word_kind(tk):
    for kind, words in KIND_WORDS:
        if words & set(tk):
            return kind
    return None


RANK = {"bar": 5, "button": 5, "panel": 4, "icon": 3, "background": 2}


def name_kind(rel):
    """Kind from the file name and from its folders. A UI folder (icons/, hud/...) outranks a game word in the file name
    (intent_icons/intent_attack is an icon, not an attack animation); within UI, bar/button/panel outrank icon."""
    d, f = os.path.split(os.path.splitext(rel)[0])
    fk, dk = word_kind(tokens(f)), word_kind(tokens(d)) if d else None
    if fk and dk and fk != dk:
        if RANK.get(dk, 0) and RANK.get(fk, 0) < RANK.get(dk, 0) and not (fk == "reference"):
            return dk
    return fk or dk


def e_frames_hint(rel):
    return bool(re.search(r"(strip|sheet|frames|anim|_\d+x\d+)", rel.lower()))


def single_item(mask, comps):
    """One object with loose bits (sparks, a detached glow) rather than several separate parts?"""
    if len(comps) < 2:
        return True
    areas = sorted((c[2] * c[3] for c in comps), reverse=True)
    return areas[0] > 0.6 * sum(areas) or areas[1] < 0.15 * areas[0]


def shape_kind(rgba, mask, mode, comps):
    h, w = rgba.shape[:2]
    asp = w / max(1, h)
    if mode == "opaque":
        if tile_grid(rgba[:, :, :3]):
            return "tileset"
        return "background" if (min(w, h) >= 300 and (max(w, h) / min(w, h) >= 1.3 or min(w, h) >= 900)) else "image"
    if len(comps) >= 3 and not single_item(mask, comps):
        return "sprite" if grid_frames(rgba, comps) else "sheet"
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return "image"
    bw, bh = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
    asp = bw / max(1, bh)
    fill = mask.mean()
    if asp >= 4 and bh <= 140:
        return "bar"
    if max(bw, bh) <= 260 and 0.6 <= asp <= 1.6:
        return "icon"
    if 1.6 <= asp < 6 and bh <= 170 and fill > 0.5:
        return "button"
    if fill > 0.5 and centre_plain(rgba) < 6:
        return "panel"
    return "image"


def analyse(path, rel):
    rgba = load_rgba(path)
    if rgba is None:
        return {"file": rel, "type": "image", "kind": "unreadable"}
    h, w = rgba.shape[:2]
    tk = tokens(os.path.splitext(rel)[0])
    mask, mode = item_mask(rgba)
    comps = components(mask) if mask is not None else []
    wk = name_kind(rel)
    sk = shape_kind(rgba, mask, mode, comps)
    kind = wk or sk
    # names lie less than shapes, except: a "kit"/"gemini" file with one item, or a UI word on a multi-part image
    if wk in ("button", "panel", "icon", "bar") and sk in ("sheet",) and len(comps) >= 4 and not single_item(mask, comps):
        kind = "sheet"
    if wk == "sheet" and sk != "sheet":
        kind = sk
    if wk == "background" and sk in ("bar", "button") and mode == "alpha":
        kind = sk  # hp_bar_bg: 'bg' of a bar
    if wk == "sprite" and sk in ("icon",) and not e_frames_hint(rel):
        kind = "icon"
    if wk == "sprite" and mode == "opaque" and sk == "background":
        kind = "background"
    if wk == "glyph_sheet" or (wk == "reference" and mode == "opaque"):
        kind = wk
    e = {"file": rel, "type": "image", "kind": kind, "size": [w, h], "alpha": mode == "alpha", "bg_mode": mode,
         "tokens": tk, "md5": hashlib.md5(rgba.tobytes()).hexdigest()[:16],
         "hash": "%016x" % dhash(cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2GRAY)),
         "palette": palette(rgba[:, :, :3], rgba[:, :, 3] if mode == "alpha" else (mask * 255 if mask is not None else None))}
    if mode == "flat" and kind in ("button", "panel", "icon", "bar", "image"):
        e["needs_cutout"] = True  # flat-background export (Gemini): cut out on use
    if kind in ("sprite",):
        g = grid_frames(rgba, comps)
        if g:
            e["frames"] = {"w": g[0], "h": g[1], "cols": g[2], "rows": g[3]}
    if kind == "tileset":
        e["tile"] = tile_grid(rgba[:, :, :3])
    if kind in ("sheet",):
        e["items"] = len(comps)
    if mode == "alpha" and kind in ("button", "panel", "bar", "icon", "image"):
        sp = gemini_sparkle(rgba)
        if sp:
            e["watermark"] = sp
    if kind in ("button", "panel") and mode != "opaque":
        from .sheet import plain_margins
        try:
            e["margins"] = plain_margins(rgba if mode == "alpha" else cut_flat(rgba))
        except Exception:
            e["margins"] = [w // 4, h // 4, w // 4, h // 4]
    if kind == "bar" and mode != "opaque":
        e["fill_hue"] = bar_hue(rgba)
    return e


def gemini_sparkle(rgba):
    """Gemini's 4-point star watermark (✦), usually in a lower corner: -> list of boxes. Solid grey stars only;
    half-transparent ones over busy art are missed (Merge Fate: found in btn_gold and frame_iron_panel_9patch,
    missed in frame_card_pedestal)."""
    hsv = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 1] < 45) & (hsv[:, :, 2] > 100) & (rgba[:, :, 3] > 200)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, l, st, _ = cv2.connectedComponentsWithStats(m)
    out = []
    H, W = m.shape
    for i in range(1, n):
        x, y, w, h, a = [int(v) for v in st[i]]
        if 150 < a < 6000 and 0.6 < w / h < 1.7 and 0.3 < a / (w * h) < 0.62 and (x + w / 2 > 0.55 * W and y + h / 2 > 0.45 * H):
            c = (l[y:y + h, x:x + w] == i)
            q = max(1, int(0.3 * min(w, h)))
            corners = (c[:q, :q].mean() + c[:q, -q:].mean() + c[-q:, :q].mean() + c[-q:, -q:].mean()) / 4
            cross = (c[h // 2 - 1:h // 2 + 2, :].mean() + c[:, w // 2 - 1:w // 2 + 2].mean()) / 2
            if corners < 0.45 and cross > 0.45:  # a star: full centre cross, empty corners (rules out bars, swooshes)
                out.append([x, y, w, h])
    return out


def remove_sparkles(rgba, boxes):
    import math
    from . import inpaint as _inp
    mask = np.zeros(rgba.shape[:2], np.uint8)
    for x, y, w, h in boxes:
        cx, cy, R = x + w / 2, y + h / 2, max(w, h) * 0.68
        pts = [[cx + (R if k % 2 == 0 else R * 0.32) * math.cos(k * math.pi / 4 - math.pi / 2),
                cy + (R if k % 2 == 0 else R * 0.32) * math.sin(k * math.pi / 4 - math.pi / 2)] for k in range(8)]
        cv2.fillPoly(mask, [np.array(pts, np.int32)], 255)
    mask = cv2.dilate(mask, np.ones((7, 7), np.uint8))
    out = rgba.copy()
    out[:, :, :3] = _inp.inpaint(rgba[:, :, :3].copy(), mask)
    return out


def bar_hue(rgba):
    hsv = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2HSV)
    h, w = rgba.shape[:2]
    mid = hsv[int(h * .35):int(h * .65) + 1, int(w * .15):int(w * .85)]
    sat = mid[:, :, 1] > 90
    return int(np.median(mid[:, :, 0][sat])) if sat.mean() > 0.2 else None


def cut_flat(rgba, box=None):
    """Flat-background image (or a box of it) -> clean RGBA cut-out (sheet.cut)."""
    from .sheet import cut
    bgr = rgba[:, :, :3].copy()
    if box is None:
        m, _ = item_mask(rgba)
        ys, xs = np.nonzero(m)
        box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) if len(xs) else (0, 0, bgr.shape[1], bgr.shape[0])
    return cut(bgr, box)


# ---------------------------------------------------------------- scan

def file_sig(p):
    st = os.stat(p)
    return "%d-%d" % (st.st_size, int(st.st_mtime))


def font_info(path):
    try:
        from fontTools.ttLib import TTFont
        if path.lower().endswith(".fnt"):
            txt = open(path, encoding="utf8", errors="ignore").read()
            have = {int(m) for m in re.findall(r"char id=(\d+)", txt)}
            name = os.path.basename(path)
        else:
            f = TTFont(path, lazy=True)
            have = set(f.getBestCmap() or {})
            name = f["name"].getDebugName(1) or os.path.basename(path)
        tr = all(ord(c) in have for c in "çğıöşüÇĞİÖŞÜ")
        return {"family": name, "turkish": tr, "glyphs": len(have)}
    except Exception as ex:
        return {"error": str(ex)[:80]}


def split_sheet(path, rel, cache_dir, requests):
    """Several UI parts on one image -> one cut-out per part (named if requests.json says what the sheet holds)."""
    from .sheet import silhouettes, cut
    rgba = load_rgba(path)
    bgr = rgba[:, :, :3].copy()
    if (rgba[:, :, 3] < 250).mean() > 0.01:  # transparent sheet: flatten onto a colour far from the art
        a = rgba[:, :, 3:].astype(np.float32) / 255
        bgr = (bgr * a + np.array([255, 0, 255], np.float32) * (1 - a)).astype(np.uint8)
    req = requests.get(os.path.basename(rel).lower()) or requests.get(os.path.splitext(os.path.basename(rel))[0].lower())
    boxes = silhouettes(bgr, min_area=max(400, int(bgr.size / 3 * 0.0015)))
    names = (req or {}).get("items") or []
    stem = re.sub(r"[^a-z0-9]+", "_", os.path.splitext(rel)[0].lower()).strip("_")
    d = os.path.join(cache_dir, "split", stem)
    os.makedirs(d, exist_ok=True)
    out = []
    for i, b in enumerate(boxes):
        nm = names[i] if i < len(names) else "%s_%02d" % (re.sub(r"^.*?(?=[^_]*_?[^_]*$)", "", stem) or stem, i)
        p = os.path.join(d, nm + ".png")
        cv2.imwrite(p, cut(bgr, b))
        out.append((p, "%s#%s" % (rel, nm)))
    return out, req, len(boxes)


def scan(root, out=None, verbose=True):
    root = os.path.abspath(root)
    out = out or os.path.join(root, ".uipipe")
    os.makedirs(out, exist_ok=True)
    cache_p = os.path.join(out, "cache.json")
    cache = json.load(open(cache_p, encoding="utf-8")) if os.path.exists(cache_p) else {}
    req_p = os.path.join(out, "requests.json")
    requests = {k.lower(): v for k, v in (json.load(open(req_p, encoding="utf-8")) if os.path.exists(req_p) else {}).items()}
    entries, fonts, other, warnings = [], [], [], []
    new_cache = {}
    files = []
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(fn):
            if not f.endswith(".orig.png"):
                files.append(os.path.join(dp, f))
    hits = 0
    for p in files:
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        ext = os.path.splitext(p)[1].lower()
        sig = file_sig(p)
        c = cache.get(rel)
        if c and c["sig"] == sig:
            hits += 1
            new_cache[rel] = c
            res = c["res"]
        else:
            if ext in IMG:
                e = analyse(p, rel)
                rq = requests.get(os.path.basename(rel).lower())
                if rq and rq.get("glyph_rows"):
                    e["kind"], e["glyph_rows"] = "glyph_sheet", rq["glyph_rows"]
                elif rq and rq.get("items"):
                    e["kind"] = "sheet"
                res = {"entries": [e]}
                if e["kind"] == "sheet" or (e["kind"] == "glyph_sheet"):
                    if e["kind"] == "sheet":
                        parts, req, n = split_sheet(p, rel, out, requests)
                        res["entries"] = [dict(e, split=n)]
                        named = bool((req or {}).get("items"))
                        for pp, prel in parts:
                            pe = analyse(pp, prel.split("#")[1] if named else "part")
                            pe["file"] = os.path.relpath(pp, root).replace(os.sep, "/")
                            pe["from_sheet"] = rel
                            pe["id_hint"] = prel.split("#")[1]
                            pe["tokens"] = tokens(pe["id_hint"])
                            if pe["kind"] == "sheet":
                                pe["kind"] = "image"  # no nested splitting
                            res["entries"].append(pe)
            elif ext in FONT:
                res = {"font": dict(file=rel, **font_info(p))}
            elif ext in AUDIO:
                res = {"other": {"file": rel, "type": "audio"}}
            else:
                res = {"other": {"file": rel, "type": ext.lstrip(".") or "file"}}
            new_cache[rel] = {"sig": sig, "res": res}
        entries += res.get("entries", [])
        if "font" in res:
            fonts.append(res["font"])
        if "other" in res:
            other.append(res["other"])
    json.dump(new_cache, open(cache_p, "w", encoding="utf-8"))
    cat = build_catalog(root, entries, fonts, other, warnings)
    cat["requests"] = requests
    json.dump(cat, open(os.path.join(out, "catalog.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    open(os.path.join(out, "catalog.md"), "w", encoding="utf-8").write(summary_md(cat))
    contact_sheets(cat, root, out)
    if verbose:
        print("scanned %d files (%d from cache) -> %s" % (len(files), hits, out))
    return cat


# ---------------------------------------------------------------- catalog

def asset_id(e):
    stem = e.get("id_hint") or os.path.splitext(os.path.basename(e["file"]))[0]
    return re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode().lower()).strip("_")


def build_catalog(root, entries, fonts, other, warnings):
    ids = {}
    by_hash = {}
    for e in entries:
        if e.get("type") != "image" or e["kind"] == "unreadable":
            continue
        base = asset_id(e)
        i, k = base, 2
        while i in ids:
            i, k = "%s_%d" % (base, k), k + 1
        e["id"] = i
        ids[i] = e
        if e["kind"] in ("sheet",):
            continue
        hk = e.get("md5") or e["hash"]
        if hk in by_hash:
            e["dup_of"] = by_hash[hk]
        else:
            by_hash[hk] = i
    families = {}
    for e in ids.values():
        if e.get("dup_of") or e["kind"] not in ("button", "bar"):
            continue
        tk = [t for t in tokens(e.get("id_hint") or os.path.splitext(os.path.basename(e["file"]))[0]) if not t.isdigit() or len(t) > 2]
        if e.get("from_sheet") and re.search(r"_\d\d$", e["id"]):
            tk = [e["id"]]  # unnamed sheet part: its own family
        if e["kind"] == "button":
            st = next((s for s, ws in STATES.items() if ws & set(tk)), "normal")
            key = "_".join(t for t in tk if not any(t in ws for ws in STATES.values())) or "button"
            if key in families and families[key]["kind"] != "button":
                key += "_button"
            fam = families.setdefault(key, {"kind": "button", "states": {}})
            fam["states"].setdefault(st, e["id"])
            e["family"], e["state"] = key, st
        else:
            part = next((p for p, ws in BAR_PARTS.items() if ws & set(tk)), None)
            key = "_".join(t for t in tk if not any(t in ws for ws in BAR_PARTS.values())) or "bar"
            if key in families and families[key]["kind"] != "bar":
                key += "_bar"
            fam = families.setdefault(key, {"kind": "bar", "parts": {}})
            fam["parts"].setdefault(part or "fill", e["id"])
            e["family"], e["part"] = key, part or "fill"
    # a lone '..._fill' bar family borrows the frame of a sibling family's 'empty' (mana-bar-fill uses hp_bar_bg's frame)
    empties = [f["parts"]["empty"] for f in families.values() if f["kind"] == "bar" and "empty" in f["parts"]]
    for f in families.values():
        if f["kind"] == "bar" and "empty" not in f["parts"] and empties:
            fill = ids[f["parts"]["fill"]]
            best = min(empties, key=lambda i: abs(ids[i]["size"][1] / ids[i]["size"][0] - fill["size"][1] / fill["size"][0]))
            if abs(ids[best]["size"][1] - fill["size"][1]) <= 0.2 * fill["size"][1]:
                f["parts"]["empty"] = best
                f["empty_shared"] = True
    style = style_palette([e for e in ids.values() if e["kind"] in ("button", "panel", "bar") and not e.get("dup_of")])
    counts = {}
    for e in ids.values():
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    tr_fonts = [f for f in fonts if f.get("turkish")]
    if fonts and not tr_fonts:
        warnings.append("Klasördeki fontlarda Türkçe harfler eksik: %s" % ", ".join(f["file"] for f in fonts))
    wm = [e["file"] for e in ids.values() if e.get("watermark")]
    if wm:
        warnings.append("Gemini filigranı (✦) olan %d dosya: %s — temizlemek için: python -m uipipe.assets clean <katalog>" % (len(wm), ", ".join(wm[:6])))
    dups = [e for e in ids.values() if e.get("dup_of")]
    if dups:
        warnings.append("%d kopya dosya (aynı görüntü): ör. %s = %s" % (len(dups), dups[0]["file"], dups[0]["dup_of"]))
    return {"root": root, "version": 1, "counts": counts, "assets": ids, "families": families, "fonts": fonts,
            "other": other, "style": style, "warnings": warnings}


def style_palette(ui):
    cols = {}
    for e in ui:
        for hx, sh in e.get("palette", [])[:4]:
            cols[hx] = cols.get(hx, 0) + sh
    out = []
    for hx, sh in sorted(cols.items(), key=lambda kv: -kv[1]):
        c = np.array([int(hx[i:i + 2], 16) for i in (1, 3, 5)])
        if all(np.linalg.norm(c - np.array([int(o[i:i + 2], 16) for i in (1, 3, 5)])) > 40 for o in out):
            out.append(hx)
        if len(out) == 6:
            break
    return {"palette": out}


def summary_md(cat):
    L = ["# Asset kataloğu", "", "Kök: `%s`" % cat["root"], "",
         "Tür sayıları: " + ", ".join("%s %d" % kv for kv in sorted(cat["counts"].items(), key=lambda kv: -kv[1])), ""]
    if cat["warnings"]:
        L += ["## Uyarılar"] + ["- " + w for w in cat["warnings"]] + [""]
    L += ["## Butonlar (aile → hâller)"]
    for k, f in sorted(cat["families"].items()):
        if f["kind"] == "button":
            L.append("- `%s`: %s" % (k, ", ".join("%s=`%s`" % kv for kv in f["states"].items())))
    L += ["", "## Çubuklar"]
    for k, f in sorted(cat["families"].items()):
        if f["kind"] == "bar":
            L.append("- `%s`: %s%s" % (k, ", ".join("%s=`%s`" % kv for kv in f["parts"].items()), " (çerçeve ortak)" if f.get("empty_shared") else ""))
    A = cat["assets"]
    for kind, title, lim in (("panel", "Paneller", 60), ("background", "Arka planlar", 40), ("sprite", "Sprite / animasyon", 40),
                             ("tileset", "Tileset", 20), ("reference", "Referans görseller", 20), ("sheet", "Asset sayfaları (bölündü)", 20),
                             ("image", "Diğer görseller", 40)):
        es = [e for e in A.values() if e["kind"] == kind and not e.get("dup_of")]
        if not es:
            continue
        L += ["", "## %s (%d)" % (title, len(es))]
        for e in es[:lim]:
            extra = ""
            if e.get("frames"):
                extra = " — %d kare %dx%d" % (e["frames"]["cols"] * e["frames"]["rows"], e["frames"]["w"], e["frames"]["h"])
            if e.get("split"):
                extra = " — %d parça" % e["split"]
            L.append("- `%s` %dx%d%s" % (e["id"], e["size"][0], e["size"][1], extra))
        if len(es) > lim:
            L.append("- … +%d" % (len(es) - lim))
    icons = [e for e in A.values() if e["kind"] == "icon" and not e.get("dup_of")]
    if icons:
        groups = {}
        for e in icons:
            groups.setdefault(os.path.dirname(e["file"]) or ".", []).append(e["id"])
        L += ["", "## İkonlar (%d) — klasöre göre" % len(icons)]
        for g, ids in sorted(groups.items()):
            L.append("- `%s/` (%d): %s%s" % (g, len(ids), ", ".join(ids[:12]), " …" if len(ids) > 12 else ""))
    if cat["fonts"]:
        L += ["", "## Fontlar"] + ["- `%s` %s" % (f["file"], "Türkçe ✓" if f.get("turkish") else "Türkçe ✗") for f in cat["fonts"]]
    L += ["", "Renk paleti (UI): " + " ".join(cat["style"]["palette"]), "",
          "Görsel kontrol: `.uipipe/contact_<tür>_<n>.png` (numara = katalog sırası, `contact_index.json`)."]
    return "\n".join(L) + "\n"


def contact_sheets(cat, root, out, cell=112, cols=10, per=80):
    """Thumbnails with numbers, per kind: one look instead of hundreds of file opens."""
    for f in os.listdir(out):
        if f.startswith("contact_") and f.endswith(".png"):
            os.remove(os.path.join(out, f))
    index = {}
    kinds = {}
    for e in cat["assets"].values():
        if not e.get("dup_of"):
            kinds.setdefault(e["kind"], []).append(e)
    for kind, es in kinds.items():
        for page in range(0, len(es), per):
            chunk = es[page:page + per]
            rows = (len(chunk) + cols - 1) // cols
            img = np.full((rows * (cell + 18), cols * cell, 3), 40, np.uint8)
            img[:, :, :] = (np.indices(img.shape[:2]).sum(0) // 8 % 2 * 14 + 46)[:, :, None]  # checkerboard: shows alpha
            for i, e in enumerate(chunk):
                rgba = load_rgba(os.path.join(root, e["file"]))
                if rgba is None:
                    continue
                s = (cell - 8) / max(rgba.shape[:2])
                t = cv2.resize(rgba, (max(1, int(rgba.shape[1] * s)), max(1, int(rgba.shape[0] * s))), interpolation=cv2.INTER_AREA)
                y, x = (i // cols) * (cell + 18) + 4, (i % cols) * cell + 4
                a = t[:, :, 3:].astype(np.float32) / 255
                roi = img[y:y + t.shape[0], x:x + t.shape[1]]
                roi[:] = (t[:, :, :3] * a + roi * (1 - a)).astype(np.uint8)
                n = page + i
                cv2.putText(img, str(n), (x, y + cell + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (230, 230, 230), 1, cv2.LINE_AA)
                index["%s_%d" % (kind, n)] = e["id"]
            cv2.imwrite(os.path.join(out, "contact_%s_%d.png" % (kind, page // per)), img)
    json.dump(index, open(os.path.join(out, "contact_index.json"), "w", encoding="utf-8"), indent=0)


# ---------------------------------------------------------------- lookup

class Catalog:
    def __init__(self, path):
        self.path = path
        self.dir = os.path.dirname(os.path.abspath(path))
        self.c = json.load(open(path, encoding="utf-8"))
        self.root = self.c["root"]
        self.A = self.c["assets"]
        self.F = self.c["families"]

    def file(self, aid):
        return os.path.join(self.root, self.A[aid]["file"])

    def rgba(self, aid):
        e = self.A[aid]
        im = load_rgba(self.file(aid))
        if e.get("needs_cutout"):
            im = cut_flat(im)
        return im

    def find(self, query, kind=None, min_score=0.34):
        """Best asset/family for a loose name ('gold icon', 'icon:altin', 'button_play'). -> (id, kind_of_hit) or (None, None)"""
        if not query:
            return None, None
        q = query.strip()
        if ":" in q and not kind:
            kind, q = q.split(":", 1)
        if q in self.F and (not kind or self.F[q]["kind"] == kind):
            return q, "family"
        if q in self.A and (not kind or self.A[q]["kind"] == kind):
            return self.A[q].get("dup_of") or q, "asset"
        qt = {SYN.get(t, t) for t in tokens(q)} - {kind or "", "icon", "button", "panel", "bar"} - STOP
        best, bs = None, 0
        pool = [(k, f["kind"], {SYN.get(t, t) for t in k.split("_")}, "family") for k, f in self.F.items()]
        pool += [(i, e["kind"], {SYN.get(t, t) for t in e["tokens"]}, "asset") for i, e in self.A.items() if not e.get("dup_of")]
        for i, k, tk, what in pool:
            if kind and k != kind:
                continue
            if what == "asset" and self.A[i].get("family"):
                continue
            tk = tk - {"icon", "icons", "button", "btn", "panel", "bar", "ui", "png"}
            if not qt:
                s = 0.5
            else:
                s = len(qt & tk) / len(qt | tk) if tk else 0
                s += 0.25 * len(qt & tk) / len(qt)
            s -= 0.002 * len(tk)
            if s > bs:
                best, bs = (i, what), s
        if best and bs >= min_score:
            return best
        return None, None

    def default(self, kind):
        """Main button family / panel / bar: most complete, then named main/primary/default, then largest."""
        if kind == "button":
            fams = [(k, f) for k, f in self.F.items() if f["kind"] == "button"]
            if not fams:
                return None
            return max(fams, key=lambda kf: (len(kf[1]["states"]), any(w in kf[0] for w in ("main", "primary", "default", "play")),
                                             np.prod(self.A[kf[1]["states"].get("normal", next(iter(kf[1]["states"].values())))]["size"])))[0]
        if kind == "bar":
            fams = [(k, f) for k, f in self.F.items() if f["kind"] == "bar"]
            return max(fams, key=lambda kf: len(kf[1]["parts"]))[0] if fams else None
        es = [e for e in self.A.values() if e["kind"] == kind and not e.get("dup_of")]
        if not es:
            return None
        return max(es, key=lambda e: (any(w in e["tokens"] for w in ("main", "primary", "default", "card", "window")), np.prod(e["size"])))["id"]

    def font(self):
        fs = [f for f in self.c["fonts"] if f.get("turkish")] or self.c["fonts"]
        return os.path.join(self.root, fs[0]["file"]) if fs else None


# ---------------------------------------------------------------- reference mode: which catalog asset is this box?

def match_box(img, box, cat, kind=None, top=3):
    """Is this box of the reference one of the game's own assets? Compares inside the asset's silhouette only:
    edge structure (cosine of blurred edge maps) and colour (Lab distance). ~0.95+ = the same art, <0.85 = different.
    Used when a mockup was drawn with the game's own parts: the clean asset replaces the cut-out."""
    x0, y0, x1, y1 = [int(v) for v in box]
    crop = img[y0:y1, x0:x1]
    if crop.size == 0:
        return []
    w, h = x1 - x0, y1 - y0
    lab_c = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    ec = cv2.GaussianBlur(cv2.Canny(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), 50, 130).astype(np.float32), (9, 9), 0)
    out = []
    for i, e in cat.A.items():
        if e.get("dup_of") or (kind and e["kind"] != kind) or e["kind"] not in ("button", "panel", "bar", "icon", "image"):
            continue
        if e.get("state") not in (None, "normal"):
            continue
        aw, ah = e["size"]
        if abs(np.log((aw / ah) / (w / h))) > (1.4 if e["kind"] in ("panel", "button") else 0.35):
            continue
        rgba = cat.rgba(i)
        if e["kind"] in ("panel", "button") and e.get("margins"):
            t = ninepatch_resize(rgba, e["margins"], w, h)
        else:
            t = cv2.resize(rgba, (w, h), interpolation=cv2.INTER_AREA)
        m = t[:, :, 3] > 128
        if m.mean() < 0.2:
            continue
        lab_t = cv2.cvtColor(t[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32)
        d = float(np.median(np.linalg.norm(lab_t[m] - lab_c[m], axis=1)))
        col = float(np.exp(-d / 18))
        et = cv2.GaussianBlur(cv2.Canny(cv2.cvtColor(t[:, :, :3], cv2.COLOR_BGR2GRAY), 50, 130).astype(np.float32), (9, 9), 0)
        mm = cv2.erode(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        a_, b_ = et[mm], ec[mm]
        edge = float((a_ * b_).sum() / (np.sqrt((a_ ** 2).sum() * (b_ ** 2).sum()) + 1e-6))
        out.append((round(0.5 * edge + 0.5 * col, 3), i))
    out.sort(reverse=True)
    return out[:top]


def ninepatch_resize(rgba, m, w, h):
    l, t, r, b = [int(v) for v in m]
    H, W = rgba.shape[:2]
    l, r = min(l, w // 2, W // 2), min(r, w // 2, W // 2)
    t, b = min(t, h // 2, H // 2), min(b, h // 2, H // 2)
    out = np.zeros((h, w, 4), np.uint8)
    xs = [(0, l, 0, l), (l, W - r, l, w - r), (W - r, W, w - r, w)]
    ys = [(0, t, 0, t), (t, H - b, t, h - b), (H - b, H, h - b, h)]
    for sy0, sy1, dy0, dy1 in ys:
        for sx0, sx1, dx0, dx1 in xs:
            if sx1 > sx0 and sy1 > sy0 and dx1 > dx0 and dy1 > dy0:
                out[dy0:dy1, dx0:dx1] = cv2.resize(rgba[sy0:sy1, sx0:sx1], (dx1 - dx0, dy1 - dy0), interpolation=cv2.INTER_LINEAR)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("dir"); s.add_argument("--out")
    f = sub.add_parser("find"); f.add_argument("catalog"); f.add_argument("query"); f.add_argument("--kind")
    c = sub.add_parser("clean", help="remove Gemini ✦ watermarks (originals kept as *.orig.png)"); c.add_argument("catalog")
    n = sub.add_parser("needs"); n.add_argument("catalog"); n.add_argument("needs"); n.add_argument("--style"); n.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "scan":
        c = scan(a.dir, a.out)
        print(json.dumps({"counts": c["counts"], "families": len(c["families"]), "fonts": len(c["fonts"]), "warnings": c["warnings"]}, ensure_ascii=False))
    elif a.cmd == "find":
        print(Catalog(a.catalog).find(a.query, a.kind))
    elif a.cmd == "clean":
        cat = Catalog(a.catalog)
        for e in cat.A.values():
            if e.get("watermark") and not e.get("from_sheet"):
                f = cat.file(e["id"])
                im = load_rgba(f)
                shutil.copy(f, os.path.splitext(f)[0] + ".orig.png")
                cv2.imwrite(f, remove_sparkles(im, e["watermark"]))
                print("cleaned", e["file"])
    elif a.cmd == "needs":
        from . import fallback
        r = fallback.report(Catalog(a.catalog), json.load(open(a.needs, encoding="utf-8")), a.style, a.out)
        print(json.dumps({"missing": len(r["missing"]), "optional": len(r["optional"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
