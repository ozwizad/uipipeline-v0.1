"""refscreen: "the reference is law" screens, end to end.

One small spec per screen says WHAT changes (slots, bars, state sprites, taps); the engine finds WHERE (OCR + measure),
erases the changing parts from the reference, builds the glyph font from the reference's own letters, cuts sprites,
writes a Godot scene skeleton and grades its own render against the reference. Built from the Merchant v3 / Ashen
Hamlet hand work (2026-12-09) so that a new screen costs a spec, not a day of eyeballing.

Spec (JSON):
{
  "name": "hamlet", "ref": "ref.png", "size": [720, 1280],
  "res_dir": "res://assets/ui/hamlet_ref", "font_dir": "res://assets/fonts/hamlet_ref",
  "slots": [                                   # live text drawn by the game
    {"id": "ember", "find": "^\\d+$", "near": [400, 20, 720, 110], "align": "right", "pad": [6, 2, 2, 2]},
    {"id": "lv", "find": "^LV\\.\\d$"},          # regex over OCR lines; every match = one instance
    {"id": "cost", "rects": [[80,792,116,813]], "sample": "240"}      # explicit when OCR misses it
  ],
  "bars": [{"id": "bar", "rects": [[71,692,181,703]], "fill_px": [85, 130]}],   # track rect(s); fill sampled from x-range
  "sprites": [{"id": "medal", "names": ["a","b"], "circles": [[151,1031],[360,1031]], "r": 59, "clear_r": 62,
               "normalise_to": 1}],
  "erase": [{"rect": [..]}, {"circle": [cx, cy, r]}],                    # anything else that must go
  "taps": [{"id": "card", "rects": [[50,562,196,845]]}],
  "sentences": [{"id": "quote", "area": [360,255,650,365], "align": "left"}],   # dialogue / flavour text: the engine
                                               # OCRs the lines, erases them, picks the closest TTF + weight + size
                                               # (fontmatch) and emits one multi-line Label. "ttf" forces a font.
  "glyph_extra": ["/path/other_screen_font"],  # optional BMFont bases that may lend characters (same art style)
  "charset": "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.:/+-%()"
}
CLI: python -m uipipe.refscreen spec.json --out DIR [--godot BIN --project DIR]
"""
import json, os, re, sys, shutil, subprocess
import numpy as np, cv2

from . import detect, textstyle as ts, glyphfont as gf, glyphbank as gb, fontmatch as fmatch

from . import config
LIB_SYNTH = os.environ.get("UIPIPE_SYNTH_TTF") or config.find_font("Eczar-w700.ttf")
LAYOUT_TTFS = [p for p in (config.find_font(f) for f in ("GrenzeGotisch-w600.ttf", "Grenze-w700.ttf")) if p]


# ------------------------------------------------------------------ fill
def hfill(img, mask, iters=600, noise=2.5, blend_to=None, blend=0.0, seed=3):
    """Harmonic (Laplace) fill of mask from its border, coarse-to-fine so big holes converge fast; light grain on top.
    blend_to/blend: pull the hole toward a colour (parchment median) so dark borders do not leave a smudge."""
    F = img.astype(np.float32).copy()
    m = (mask > 0)
    if not m.any():
        return img
    levels = []
    f, mm = F, m.astype(np.uint8)
    while min(mm.shape) > 40 and len(levels) < 4:
        levels.append((f, mm))
        f = cv2.pyrDown(f)
        mm = (cv2.resize(mm, (f.shape[1], f.shape[0]), interpolation=cv2.INTER_NEAREST) > 0).astype(np.uint8)
    levels.append((f, mm))
    prev = None
    for f, mm in reversed(levels):
        hm = mm > 0
        f = f.copy()
        if prev is None:
            ring = (cv2.dilate(mm, np.ones((3, 3), np.uint8)) > 0) & ~hm
            f[hm] = f[ring].mean(0) if ring.any() else f.mean((0, 1))
        else:
            up = cv2.resize(prev, (f.shape[1], f.shape[0]), interpolation=cv2.INTER_LINEAR)
            f[hm] = up[hm]
        for _ in range(iters if prev is None else max(60, iters // 4)):
            A = cv2.blur(f, (3, 3))
            f[hm] = A[hm]
        prev = f
    F[m] = prev[m]
    if blend_to is not None and blend > 0:
        F[m] = F[m] * (1 - blend) + np.array(blend_to, np.float32) * blend
    if noise:
        rng = np.random.default_rng(seed)
        n = cv2.GaussianBlur(rng.normal(0, 1, m.shape).astype(np.float32), (0, 0), 1.0) * noise
        F[m] += n[m][:, None]
    return np.clip(F, 0, 255).astype(np.uint8)


def star_mask(shape, cx, cy, R):
    """Gemini's 4-point star (concave diamond) as a soft mask."""
    import math
    pts = []
    for k in range(64):
        t = 2 * math.pi * k / 64
        c, s_ = math.cos(t), math.sin(t)
        # astroid-like: |x|^(2/3)+|y|^(2/3)=R^(2/3) bulged a little
        x = R * np.sign(c) * abs(c) ** 2.2
        y = R * np.sign(s_) * abs(s_) ** 2.2
        pts.append([cx + x, cy + y])
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.array(pts, np.int32)], 255)
    return m


def unsparkle(img, cx, cy, R):
    """Remove a half-transparent white Gemini star by un-blending: pix = (1-a)*orig + a*white.
    The star's own pixels are found by how much lighter they are than a smooth estimate of what is under them,
    so the art under it (a border, wood grain) stays instead of being smeared."""
    H, W = img.shape[:2]
    rough = np.zeros((H, W), np.uint8)
    cv2.circle(rough, (cx, cy), int(R * 1.15), 255, -1)
    under = hfill(img, rough, noise=0).astype(np.float32)
    F = img.astype(np.float32)
    ap = ((F - under) / np.maximum(8.0, 255.0 - under)).mean(2)
    ap[rough == 0] = 0
    core = ap > np.percentile(ap[rough > 0], 70)
    a = float(np.clip(np.percentile(ap[core], 75), 0.05, 0.85))
    w = np.clip(ap / a * 1.25, 0, 1)
    w = cv2.GaussianBlur(w, (3, 3), 0.6)
    w[rough == 0] = 0
    orig = (F - a * 255.0) / (1 - a)
    out = F * (1 - w[..., None]) + orig * w[..., None]
    return np.clip(out, 0, 255).astype(np.uint8), a


# ------------------------------------------------------------------ find
def _in(b, area):
    return area is None or (b[0] >= area[0] - 4 and b[1] >= area[1] - 4 and b[2] <= area[2] + 4 and b[3] <= area[3] + 4)


def find_slot(img, ocr, slot):
    """-> list of {'rect','text'} for a slot: explicit rects, or regex over OCR lines (+ region OCR inside 'near')."""
    if slot.get("rects"):
        smp = slot.get("samples") or [slot.get("sample", "")] * len(slot["rects"])
        return [{"rect": list(r), "text": t} for r, t in zip(slot["rects"], smp)]
    pat = re.compile(slot["find"])
    area = slot.get("near")
    hits = [o for o in ocr if pat.search(o["text"]) and _in(o["box"], area)]
    if area is not None:
        # small labels full-screen OCR misses: re-read the area upscaled, keep new boxes
        for eng in (None, "hybrid"):      # v3 first; PP-OCRv6 when v3 cannot read it ("1/2" read as "LI.2")
            for o in detect.ocr_region(img, area, scale=3.0, min_conf=0.35, engine=eng):
                if pat.search(o["text"]) and not any(detect.iou(o["box"], h["box"]) > 0.3 for h in hits):
                    if eng:      # v6 boxes are looser: use the ink inside the near area, as the v3 path would
                        m = ts.measure(img, area)
                        if m:
                            o = dict(o, box=list(m["ink"]))
                    hits.append(o)
            if hits:
                break
    if not hits and area is not None and not slot.get("all"):
        # OCR cannot read it (single digit, odd glyph): take the ink inside the area
        m = ts.measure(img, area)
        if m:
            hits.append({"box": list(m["ink"]), "text": slot.get("sample", slot.get("_ref_text", ""))})
    hits.sort(key=lambda o: (o["box"][1] // 12, o["box"][0]))
    return [{"rect": list(o["box"]), "text": o["text"]} for o in hits]


def text_style(img, ink, pad=3):
    """Fill / outline / dark-text of one text box by colour clustering (glyph masks pick the outline on light panels).
    Border pixels = panel. A cluster much brighter than the panel = light text fill (a much darker one next to it =
    outline); otherwise the darkest cluster is dark text. Colours are 0..1 RGB."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, ink[0] - pad), max(0, ink[1] - pad), min(W, ink[2] + pad), min(H, ink[3] + pad)
    c = img[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
    border = np.concatenate([img[y0:y0 + 2, x0:x1].reshape(-1, 3), img[y1 - 2:y1, x0:x1].reshape(-1, 3)]).astype(np.float32)
    bg = np.median(border, 0)
    lum = lambda v: float(0.114 * v[0] + 0.587 * v[1] + 0.299 * v[2])
    _, lab, cen = cv2.kmeans(c, 4, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5), 3, cv2.KMEANS_PP_CENTERS)
    cnt = np.bincount(lab.ravel(), minlength=4)
    rgb = lambda v: [round(float(v[2]) / 255, 3), round(float(v[1]) / 255, 3), round(float(v[0]) / 255, 3)]
    order = sorted(range(4), key=lambda k: -lum(cen[k]))
    bright = [k for k in order if lum(cen[k]) > lum(bg) + 40 and cnt[k] > 0.06 * cnt.sum()]
    lab2 = lab.reshape(y1 - y0, x1 - x0)
    def bbox(ks):
        m = np.isin(lab2, ks).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        ys, xs = np.nonzero(m)
        if len(ys) == 0:
            return list(ink)
        return [x0 + int(xs.min()), y0 + int(ys.min()), x0 + int(xs.max()) + 1, y0 + int(ys.max()) + 1]
    if bright:
        bright.sort(key=lambda k: -cnt[k])   # the letter body, not its top highlight (Map title came out pale)
        fill = cen[bright[0]]
        darker = [k for k in order if lum(cen[k]) < lum(bg) - 10 and cnt[k] > 0.05 * cnt.sum()]
        ol = {"size": 3, "colour": rgb(cen[darker[-1]])} if darker else None
        if ol:   # ink box incl. the outline, but only where it touches the fill
            fb = bbox(bright)
            ob = bbox(bright + [darker[-1]])
            full = [max(ob[0], fb[0] - 1), max(ob[1], fb[1] - 1), min(ob[2], fb[2] + 1), min(ob[3], fb[3] + 1)]
        else:
            full = bbox(bright)   # all light clusters: one line can hold two shades (Map "58 / 100")
        return rgb(fill), ol, False, full
    darkest = order[-1]
    return rgb(cen[darkest]), None, True, bbox([darkest])


def find_bar(img, near):
    """Progress bar inside a rough box: saturated fill (any hue) + the dark track it runs in.
    -> ([x0,y0,x1,y1] inner track, fill fraction)."""
    x0, y0, x1, y1 = near
    c = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV).astype(np.int32)
    # any saturated fill (ember orange, HP red, sanity purple); the biggest piece decides the hue, then pieces of
    # that hue on the same rows are joined (white digits over the fill cut it in two: Campfire "84/120")
    sat = ((hsv[..., 1] > 70) & (hsv[..., 2] > 70)).astype(np.uint8)
    sat = cv2.morphologyEx(sat, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, l, st, _ = cv2.connectedComponentsWithStats(sat, 8)
    if n < 2:
        return None, 0.0
    k = 1 + np.argmax(st[1:, 4])
    hk = np.median(hsv[..., 0][l == k])
    fx, fy, fw, fh = st[k, :4]
    for j in range(1, n):
        x_, y_, w_, h_, a_ = st[j]
        if j == k or a_ < 6:
            continue
        hj = np.median(hsv[..., 0][l == j])
        vo = min(fy + fh, y_ + h_) - max(fy, y_)
        if vo >= 0.6 * min(fh, h_) and min(abs(hj - hk), 180 - abs(hj - hk)) <= 15:
            nx0, nx1 = min(fx, x_), max(fx + fw, x_ + w_)
            fx, fw = nx0, nx1 - nx0
    mid = fy + fh // 2
    L = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).astype(np.float32)
    row = L[mid]
    track = np.median(L[fy:fy + fh, :][:, max(0, fx + fw + 3):max(0, fx + fw + 3) + 6]) if fx + fw + 9 < L.shape[1] else row.min()
    x = fx + fw
    while x < L.shape[1] - 1 and row[x] < track + 30:
        x += 1
    tx1 = x
    rect = [x0 + fx, y0 + fy, x0 + tx1 - 1, y0 + fy + fh - 1]
    frac = fw / float(max(1, tx1 - fx))
    return rect, round(frac, 3)


def _silhouette(c, thr=38):
    L = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    m = cv2.morphologyEx((L > thr).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, l, st, _ = cv2.connectedComponentsWithStats(m, 8)
    m = (l == 1 + np.argmax(st[1:, 4])).astype(np.uint8)
    ff = np.pad(m * 255, 1)
    inv = ff.copy()
    cv2.floodFill(inv, np.zeros((ff.shape[0] + 2, ff.shape[1] + 2), np.uint8), (0, 0), 255)
    return ((ff | (255 - inv)) > 0).astype(np.uint8)[1:-1, 1:-1]


def select_frames(img, sf, ui_dir):
    """sf: {"id", "cards": [[x0,y0,x1,y1] rough], "selected": i, "donor": j, "ring": 9, "thr": 38}"""
    ring_w = sf.get("ring", 9)
    crops, sils, boxes = [], [], []
    for (x0, y0, x1, y1) in sf["cards"]:
        c = img[y0:y1, x0:x1].copy()
        m = _silhouette(c, sf.get("thr", 38))
        ys, xs = np.nonzero(m)
        bx = [x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1]
        crops.append(img[bx[1]:bx[3], bx[0]:bx[2]].copy())
        sils.append(m[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
        boxes.append(bx)
    si, di = sf["selected"], sf["donor"]
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * ring_w + 1, 2 * ring_w + 1))
    # the selected card's glow is outside its frame: frame box = silhouette of its non-glow part (brightness cut)
    sel_c, sel_m = crops[si], sils[si]
    hsv = cv2.cvtColor(sel_c, cv2.COLOR_BGR2HSV)
    d_m = sils[di]
    dh, dw = d_m.shape
    sh, sw = sel_m.shape
    ring_d = (d_m - cv2.erode(d_m, k)) > 0
    out = []
    for i in range(len(crops)):
        c, m, bx = crops[i], sils[i], boxes[i]
        h, w = m.shape
        if i == si:
            # unselected look for the exemplar: donor frame ring + silhouette, resized onto it
            # inner frame box of the exemplar ~ donor size, centred
            oy, ox = (h - dh) // 2, (w - dw) // 2
            base = c[oy:oy + dh, ox:ox + dw].copy()
            dc = crops[di]
            base[ring_d] = dc[ring_d]
            alpha = d_m.astype(np.float32)
            rect = [bx[0] + ox, bx[1] + oy, bx[0] + ox + dw, bx[1] + oy + dh]
            un = np.dstack([base, (cv2.GaussianBlur(alpha, (3, 3), 0.7) * 255).astype(np.uint8)])
        else:
            rect = bx
            un = np.dstack([c, (cv2.GaussianBlur(m.astype(np.float32), (3, 3), 0.7) * 255).astype(np.uint8)])
        fn = "%s_%d.png" % (sf["id"], i)
        cv2.imwrite(os.path.join(ui_dir, fn), un)
        # selected look for card i = ONLY the exemplar's gold ring + glow (transparent middle), drawn over the
        # unselected card; sized like the exemplar relative to the donor, centred on card i
        uh, uw = un.shape[:2]
        th, tw = int(round(uh * sh / float(dh))), int(round(uw * sw / float(dw)))
        cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
        srect = [int(round(cx - tw / 2)), int(round(cy - th / 2)), int(round(cx - tw / 2)) + tw, int(round(cy - th / 2)) + th]
        sel_rs = cv2.resize(sel_c, (tw, th), interpolation=cv2.INTER_LINEAR)
        selm_rs = cv2.resize(sel_m.astype(np.uint8), (tw, th), interpolation=cv2.INTER_NEAREST)
        inner = cv2.erode(selm_rs, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * ring_w + 9, 2 * ring_w + 9)))
        ringg = ((selm_rs > 0) & (inner == 0)).astype(np.float32)
        sel_img = np.dstack([sel_rs, (cv2.GaussianBlur(ringg, (3, 3), 0.7) * 255).astype(np.uint8)])
        sfn = "%s_%d_sel.png" % (sf["id"], i)
        cv2.imwrite(os.path.join(ui_dir, sfn), sel_img)
        out.append({"file": fn, "rect": rect, "sel_file": sfn, "sel_rect": srect})
    return {"cards": out, "selected": si}


# ------------------------------------------------------------------ sprites
def cut_circle(img, cx, cy, r, half=None):
    """Round sprite on a light/flat panel: Lab distance from the panel colour + dark ring -> alpha."""
    half = half or r + 5
    x0, y0 = cx - half, cy - half
    c = img[y0:y0 + 2 * half, x0:x0 + 2 * half].copy()
    L = cv2.cvtColor(c, cv2.COLOR_BGR2LAB).astype(np.float32)
    k = 6
    par = np.median(np.concatenate([L[:k, :k].reshape(-1, 3), L[-k:, :k].reshape(-1, 3), L[:k, -k:].reshape(-1, 3), L[-k:, -k:].reshape(-1, 3)]), 0)
    dark = (L[..., 0] < par[0] - 35).astype(np.uint8)
    fg = np.zeros(dark.shape, np.uint8)
    cv2.circle(fg, (half, half), r - 5, 1, -1)
    ann = np.zeros_like(fg)
    cv2.circle(ann, (half, half), r, 1, -1)
    fg |= (ann & (1 - fg) & dark)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    a = cv2.GaussianBlur(fg.astype(np.float32), (3, 3), 0.8)
    return c, a


# ------------------------------------------------------------------ main
EXT_PX = 220    # covers 9:21 (720x1680) at the 720 px design width

def _ttf(p):
    """a font given as a bare name or a path from another machine -> the file in this machine's font folders"""
    if p and os.path.exists(p):
        return p
    hit = config.find_font(os.path.basename(p or "")) if p else None
    if not hit:
        raise ValueError("font not found: %s (run python -m uipipe.doctor)" % p)
    return hit


def _check_tscn(txt, warnings):
    """every ExtResource("id") used must be declared: a missing one makes Godot fail to parse the scene and the
    render hangs. Drop the offending property line (the label falls back to the default font) and warn."""
    have = set(re.findall(r'\[ext_resource [^\]]*id="([^"]+)"', txt))
    out = []
    for line in txt.split("\n"):
        ids = re.findall(r'ExtResource\("([^"]+)"\)', line)
        miss = [i for i in ids if i not in have]
        if miss:
            warnings.append("scene: dropped '%s' (resource %s was not built)" % (line.split(" =")[0], ",".join(miss)))
            continue
        out.append(line)
    return "\n".join(out)


KEYS = {"name", "ref", "size", "res_dir", "font_dir", "slots", "bars", "sprites", "erase", "taps", "glyph_extra", "charset",
        "sentences", "select_frames", "strips", "icons", "patch", "dim", "synth_ttf", "bg", "kit", "subpixel", "profile"}


def validate(spec):
    """-> list of plain-language problems (empty = ok). Keys starting with '_' are notes and ignored."""
    err = []
    for k in spec:
        if not k.startswith("_") and k not in KEYS:
            err.append("unknown key '%s' (known: %s)" % (k, ", ".join(sorted(KEYS))))
    for k in ("name", "ref"):
        if k not in spec:
            err.append("missing '%s'" % k)
    if "ref" in spec and not os.path.exists(spec["ref"]):
        err.append("ref image not found: %s (paths are relative to where you run the command)" % spec["ref"])
    W, H = spec.get("size", [720, 1280])
    ids = []
    def rect_ok(r, where):
        if not (isinstance(r, (list, tuple)) and len(r) == 4 and r[0] < r[2] and r[1] < r[3]):
            err.append("%s: rect must be [x0, y0, x1, y1] with x0<x1, y0<y1, got %s" % (where, r))
        elif r[0] < 0 or r[1] < 0 or r[2] > W or r[3] > H:
            err.append("%s: rect %s is outside the %dx%d screen" % (where, r, W, H))
    for group in ("slots", "bars", "sprites", "taps", "sentences", "icons", "select_frames", "strips", "dim"):
        for i, it in enumerate(spec.get(group, [])):
            where = "%s[%d]" % (group, i)
            if "id" not in it:
                err.append("%s: needs an 'id'" % where)
                continue
            ids.append((group, it["id"]))
            for rk in ("near", "area", "rect"):
                if rk in it and isinstance(it[rk][0], (int, float)):
                    rect_ok(it[rk], where + "." + rk)
            for r in it.get("rects", []):
                rect_ok(r, where + ".rects")
    for i, sl in enumerate(spec.get("slots", [])):
        if "find" not in sl and "rects" not in sl:
            err.append("slots[%d] '%s': give 'find' (regex over OCR text) or 'rects'" % (i, sl.get("id")))
        if "find" in sl:
            try:
                re.compile(sl["find"])
            except re.error as e:
                err.append("slots[%d] '%s': bad regex %s (%s)" % (i, sl.get("id"), sl["find"], e))
    for i, se in enumerate(spec.get("sentences", [])):
        if "area" not in se:
            err.append("sentences[%d]: needs 'area'" % i)
    dup = {x for x in ids if ids.count(x) > 1}
    for g, d in dup:
        err.append("%s: id '%s' used twice" % (g, d))
    return err


def apply_profile(spec):
    """spec "profile": "merge_fate" -> game defaults (size, kit, glyph_extra, lexicon); the spec's own keys win"""
    if not spec.get("profile"):
        detect.set_profile_lexicon(None)
        return spec
    pr = config.load_profile(spec["profile"])
    out = dict(spec)
    for k in ("size", "kit", "glyph_extra", "charset", "synth_ttf"):
        if k in pr and k not in out:
            out[k] = pr[k]
    detect.set_profile_lexicon(pr.get("lexicon"))
    return out


def build(spec, out, godot=None, project=None, _bold=None):
    spec = apply_profile(spec)
    if _bold is None:
        problems = validate(spec)
        if problems:
            raise ValueError("spec problems:\n  - " + "\n  - ".join(problems))
    W, H = spec.get("size", [720, 1280])
    ref = cv2.imread(spec["ref"])
    img = cv2.resize(ref, (W, H), interpolation=cv2.INTER_AREA) if ref.shape[1] != W or ref.shape[0] != H else ref
    name = spec["name"]
    os.makedirs(out, exist_ok=True)
    ui_dir = os.path.join(out, "ui")
    font_dir = os.path.join(out, "fonts")
    for d_ in (ui_dir, font_dir):   # no stale files from an older run
        shutil.rmtree(d_, ignore_errors=True)
        os.makedirs(d_, exist_ok=True)
    cv2.imwrite(os.path.join(out, "ref.png"), img)
    ocr = detect.ocr_boxes(img)
    report = {"name": name, "spec_paths": {"res_dir": spec.get("res_dir", "res://ui"), "font_dir": spec.get("font_dir", "res://fonts")}, "ocr": ocr, "slots": {}, "bars": {}, "sprites": {}, "warnings": []}

    # 1 slots: where, style
    erase = np.zeros((H, W), np.uint8)
    slot_lines = []
    for s in spec.get("slots", []):
        inst = []
        hits = find_slot(img, ocr, s)
        if not hits and not s.get("rects"):      # v3 missed it: the hybrid (PP-OCRv6) reading finds small digits
            if "_ocr6" not in report:
                report["_ocr6"] = detect.ocr_boxes(img, engine="hybrid")
            hits = find_slot(img, report["_ocr6"], s)
            if hits:
                report["warnings"].append("slot %s found by the v6 OCR fallback" % s["id"])
        for hit in hits:
            r = hit["rect"]
            m = ts.measure(img, r, text=hit["text"] or None)
            ink = m["ink"] if m else r
            p = s.get("pad", [3, 3, 3, 3])
            er = [max(0, ink[0] - p[0]), max(0, ink[1] - p[1]), min(W, ink[2] + p[2]), min(H, ink[3] + p[3])]
            cv2.rectangle(erase, (er[0], er[1]), (er[2], er[3]), 255, -1)
            col, ol, dark, ink = text_style(img, ink)
            disp = _brightest_colour(img, ink, col) if not dark else col   # light digits over a bar (84/120)
            inst.append({"rect": r, "ink": ink, "erase": er, "text": hit["text"], "colour": col, "display_colour": disp, "ol": ol,
                         "outline": ol is not None, "dark": dark})
            if m and hit["text"]:
                slot_lines.append({"text": hit["text"], "m": m})
        if not inst:
            report["warnings"].append("slot %s: nothing found (give 'rects')" % s["id"])
        report["slots"][s["id"]] = {"spec": s, "inst": inst}
    for e in spec.get("erase", []):
        if "rect" in e:
            x0, y0, x1, y1 = e["rect"]
            cv2.rectangle(erase, (x0, y0), (x1, y1), 255, -1)
        if "circle" in e:
            cv2.circle(erase, tuple(e["circle"][:2]), e["circle"][2], 255, -1)

    report["sentences"] = {}
    for se in spec.get("sentences", []):
        lines = [l for l in detect.ocr_region(img, se["area"], scale=2.0, min_conf=0.3) if len(l["text"].strip()) >= 2]
        lines.sort(key=lambda l: l["box"][1])
        merged = []                       # OCR may split one line into pieces: join pieces on the same row
        for l in sorted(lines, key=lambda l: ((l["box"][1] + l["box"][3]) // 2, l["box"][0])):
            m = next((q for q in merged if min(q["box"][3], l["box"][3]) - max(q["box"][1], l["box"][1]) > 0.5 * (l["box"][3] - l["box"][1])), None)
            if m:
                a, b = (m, l) if m["box"][0] <= l["box"][0] else (l, m)
                ov_ = min(a["box"][2], b["box"][2]) - max(a["box"][0], b["box"][0])
                if ov_ > 0.3 * min(a["box"][2] - a["box"][0], b["box"][2] - b["box"][0]):
                    keep_ = a if len(a["text"]) >= len(b["text"]) else b     # two readings of the same piece
                    m["text"] = keep_["text"]
                else:
                    m["text"] = a["text"].strip() + " " + b["text"].strip()
                m["box"] = [min(m["box"][0], l["box"][0]), min(m["box"][1], l["box"][1]), max(m["box"][2], l["box"][2]), max(m["box"][3], l["box"][3])]
            else:
                merged.append({"box": list(l["box"]), "text": l["text"]})
        lines = sorted(merged, key=lambda l: l["box"][1])
        if se.get("_ref_text"):              # draft knows the block's lines: drop headings caught by the area pad
            import difflib
            want = [w.strip() for w in se["_ref_text"].split(" / ")]
            kept = [l for l in lines if max(difflib.SequenceMatcher(None, l["text"], w).ratio() for w in want) >= 0.5]   # case counts: "RATIONS" heading != "x4 Rations"
            lines = kept or lines
            for l in lines:                  # the draft's reading (PP-OCRv6 hybrid) wins when it is the same line
                b_ = max(want, key=lambda w: difflib.SequenceMatcher(None, l["text"].lower(), w.lower()).ratio())
                if difflib.SequenceMatcher(None, l["text"].lower(), b_.lower()).ratio() >= 0.8:
                    l["text"] = b_
        if not lines:
            report["warnings"].append("sentences %s: no text found in area" % se["id"])
            continue
        col, ol, dark, _ = text_style(img, lines[0]["box"])
        if not dark:
            col = _brightest_colour(img, lines[0]["box"], col)
        inks = []
        for l in lines:
            _, ink = fmatch.ref_mask(img, l["box"], col, dark)
            ink = ink or l["box"]
            inks.append(ink)
            cv2.rectangle(erase, (ink[0] - 3, ink[1] - 3), (ink[2] + 3, ink[3] + 3), 255, -1)
        lns = [{"box": l["box"], "text": l["text"].strip()} for l in lines]
        if se.get("ttf"):
            best = fmatch.match(img, lns, col, dark, pool=[se["ttf"]], top=1, refine=False)[0]
        else:
            best = fmatch.match(img, lns, col, dark, top=3)[0]
        report["sentences"][se["id"]] = {"spec": se, "lines": [l["text"] for l in lns], "inks": inks, "colour": col,
                                         "dark": dark, "ttf": best["ttf"], "score": best["score"], "size": best["size"]}
        _sentence_font(report["sentences"][se["id"]], font_dir, name, se["id"])
        report["sentences"][se["id"]]["runs"] = [_colour_runs(img, ink, t, report["sentences"][se["id"]])
                                                 for ink, t in zip(inks, report["sentences"][se["id"]]["lines"])]

    for e in spec.get("erase", []):
        if "sparkle" in e:
            img, a_ = unsparkle(img, *e["sparkle"])
            report["warnings"].append("sparkle un-blended at %s (alpha %.2f)" % (e["sparkle"], a_))
    # Gemini watermark
    try:
        from . import assets as _as
        rgba = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        for x, y, w, h in _as.gemini_sparkle(rgba):
            if x < 0.7 * img.shape[1] or y < 0.8 * img.shape[0]:
                continue        # Gemini's mark is only ever bottom-right; a sparkle elsewhere is art (Defeat torch)
            cv2.circle(erase, (x + w // 2, y + h // 2), int(max(w, h) * 0.75), 255, -1)
            report["warnings"].append("watermark erased at %d,%d" % (x, y))
    except Exception as ex:  # noqa
        report["warnings"].append("sparkle check failed: %s" % ex)

    # 2 glyph sources: every OCR line big enough to cut cleanly (+ the slots' own lines), grouped by style:
    #    outlined text learns from outlined lines first (Hamlet: numbers have a dark outline, the title has none)
    srcs = []
    seen = set()
    # glyph donors: v3 lines only (hybrid OCR adds v6 lines for finding slots; feeding them to the glyph bank
    # changed the Map title font and cost 0.60 -> 0.32)
    for o in [o for o in ocr if o.get("src", "v3") == "v3"] + [{"box": i["rect"], "text": i["text"]} for d in report["slots"].values() for i in d["inst"] if i["text"]]:
        key = (tuple(o["box"]), o["text"])
        if key in seen:
            continue
        seen.add(key)
        m = ts.measure(img, o["box"], text=o["text"])
        if m and (m["ink"][3] - m["ink"][1]) >= 12 and m["fill_lum"] >= 0.3:
            srcs.append({"h": m["ink"][3] - m["ink"][1], "text": o["text"], "m": m, "box": list(o["box"]), "outline": bool(m.get("outline"))})
    built = []
    if os.environ.get("UIPIPE_DEBUG_SRC"):
        print("SRCS", [(sd["text"], sd["box"], sd["h"]) for sd in sorted(srcs, key=lambda t: -t["h"])])
    for i, sdat in enumerate(sorted(srcs, key=lambda t: -t["h"])):
        base = "src_%02d" % i
        info = None
        # glyph cutting is touchy (a stray pixel row changes the ink box): retry with other layout TTFs and a
        # tighter box before giving up on a line
        for ttf_ in [_ttf(spec.get("synth_ttf", LIB_SYNTH))] + LAYOUT_TTFS:
            for shrink in (0, 2):
                b_ = sdat["box"]
                mm_ = sdat["m"] if shrink == 0 else ts.measure(img, [b_[0] + shrink, b_[1] + shrink, b_[2] - shrink, b_[3] - shrink], text=sdat["text"])
                if not mm_:
                    continue
                info = gf.build(img, [{"role": "x", "kind": "label", "lines": [{"text": sdat["text"], "m": mm_}]}], "x", font_dir, base, ttf_, mm_["colour"])
                if info:
                    break
            if info:
                break
        if info:
            built.append((os.path.join(font_dir, base), sdat))
    charset = spec.get("charset", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.:/+-%()")
    fonts = {}
    # one font per slot: its own reference lines first (exact weight/shape), then same-style lines, extras, the rest
    for sid, d in report["slots"].items():
        if not d["inst"]:
            continue
        want = d["inst"][0]["outline"]
        own_txt = {i["text"] for i in d["inst"] if i["text"]}
        if d["spec"].get("learn_from"):
            # letters too small/busy to cut well: learn them from other slots in the same art style (map labels
            # learn from the map title)
            own_txt = {i["text"] for s2 in d["spec"]["learn_from"] for i in report["slots"].get(s2, {}).get("inst", []) if i["text"]}
        own = [b for b, sd in built if sd["text"] in own_txt] if d["spec"].get("own_first", True) or d["spec"].get("learn_from") else []
        same = [b for b, sd in built if sd["outline"] == want and b not in own and sd["h"] >= 15]
        other = [b for b, sd in built if b not in own and b not in same]
        bases = own + same + spec.get("glyph_extra", []) + other
        if d["spec"].get("only_learned"):
            bases = own   # missing letters come from the TTF below, not from badly cut small lines
        if not bases:
            report["warnings"].append("slot %s: no glyph source could be cut (letters of its reference line not "
                                      "found) - label uses the default font" % sid)
            continue
        fill = d["inst"][0]["dark"]
        olw = d["spec"].get("outline_px", 1 if d["inst"][0]["ol"] else 0)
        bold = (_bold or {}).get(sid, d["spec"].get("bold", 0))
        sttf = _ttf(d["spec"].get("synth_ttf", spec.get("synth_ttf", LIB_SYNTH)))
        rep = gb.build(font_dir, "%s_%s" % (name, sid), bases, charset, sttf, fill_only=fill, outline=olw, bold=bold)
        # letter/word spacing from the reference: predicted width of the reference text with this font vs the ink
        # width on the reference -> tracking and space advance (Map stats "74 / 90" came out too airy)
        inst0 = max(d["inst"], key=lambda i: len(i["text"] or ""))
        txt0 = inst0["text"] or ""
        if len(txt0) >= 2 and not d["spec"].get("keep_spacing"):
            fnt_p = os.path.join(font_dir, "%s_%s.fnt" % (name, sid))
            adv, ink_w0 = _fnt_metrics(fnt_p)
            fs0 = _slot_font_size(inst0, {"cap": rep["cap"], "size": rep["size"]})
            sc0 = fs0 / float(rep["size"])
            want = (inst0["ink"][2] - inst0["ink"][0]) / sc0
            gaps = _word_gaps(img, inst0, txt0)
            sp = int(round(np.median(gaps) / sc0)) if gaps else None
            pred = sum(adv.get(ch, 0) for ch in txt0[:-1] if ch != " ") + ink_w0.get(txt0[-1], 0) + (sp or adv.get(" ", 8)) * txt0.count(" ")
            n_ = max(1, len(txt0.replace(" ", "")) - 1)
            tr = int(round((want - pred) / n_))
            tr = max(-6, min(6, tr))
            if "track" in d["spec"]:                 # agent override (stages/2_fix.md)
                tr = int(d["spec"]["track"])
            if tr != 0 or sp is not None:
                # glyph advance floor: two variants, the one whose Python layout matches the reference ink wins
                # ('+/30' needs the post-track floor, the dense Map title must not have it)
                tgt = _ref_ink_mask(img, inst0)
                best_v = None
                for fl in ("squeeze", "none", "post"):     # squeeze = default; others must win clearly
                    rep_v = gb.build(font_dir, "%s_%s" % (name, sid), bases, charset, sttf, fill_only=fill, outline=olw,
                                     bold=bold, track=tr, space=sp, floor=fl)
                    v = _layout_sim(tgt, gb.render_text(os.path.join(font_dir, "%s_%s" % (name, sid)), txt0))
                    if best_v is None or v > best_v[0] + 0.03:
                        best_v = (v, fl, rep_v)
                if best_v[1] != "post":
                    best_v = (best_v[0], best_v[1], gb.build(font_dir, "%s_%s" % (name, sid), bases, charset, sttf, fill_only=fill,
                                                             outline=olw, bold=bold, track=tr, space=sp, floor=best_v[1]))
                rep = best_v[2]
                report.setdefault("spacing", {})[sid] = {"track": tr, "space": sp, "floor": best_v[1], "layout_sim": round(best_v[0], 3)}
        fonts[sid] = {"cap": rep["cap"], "size": rep["size"], "synth": rep["synth"], "own": sorted(c for c, o in rep["origin"].items() if any(o == os.path.basename(b) for b in own))}
        # kit font: forced by "kit_font", or offered when this screen had to synthesise letters of its own text
        # (layout similarity is too weak on small text to swap a font that was cut from the reference itself)
        synth_in_txt = set(txt0) & set(rep["synth"])
        if spec.get("kit") and txt0 and (d["spec"].get("kit_font") or synth_in_txt):
            k = _kit_font(spec["kit"], name, sid, d["inst"][0] if d["inst"] else None, inst0, txt0, img, font_dir,
                          force=d["spec"].get("kit_font"))
            if k:
                fonts[sid].update({"cap": k["cap"], "size": k["size"], "kit": k["key"]})
                report.setdefault("kit_used", {})[sid] = k["key"]
    report["glyph_font"] = fonts
    for f in os.listdir(font_dir):
        if f.startswith("src_"):
            os.remove(os.path.join(font_dir, f))

    # 3 bars: empty track from the column profile of the empty part, fill texture from the full part
    for b in spec.get("bars", []):
        if b.get("near") and not b.get("rects"):
            b["rects"], b["ref_frac"] = [], []
            for nb in b["near"]:
                r_, f_ = find_bar(img, nb)
                if r_:
                    b["rects"].append(r_)
                    b["ref_frac"].append(f_)
                else:
                    report["warnings"].append("bar %s: nothing in %s" % (b["id"], nb))
            if b["rects"]:
                r0 = b["rects"][0]
                fe = r0[0] + int(round(b["ref_frac"][0] * (r0[2] - r0[0])))
                b.setdefault("fill_px", [r0[0] + 3, max(r0[0] + 5, fe - 4)])
                b.setdefault("empty_px", [min(r0[2] - 6, fe + 4), r0[2] - 2])
        out_b = []
        for j, (x0, y0, x1, y1) in enumerate(b["rects"]):
            if j == 0:
                fx = b.get("fill_px")
                if fx:
                    prof = np.median(img[y0:y1 + 1, fx[0]:fx[1]], axis=1)
                    cap = img[y0:y1 + 1, fx[1] + 9:fx[1] + 16] if b.get("cap") else None
                    body = np.repeat(prof[:, None, :], 40, axis=1)
                    tex = body if cap is None else np.concatenate([body, cap], 1)
                    cv2.imwrite(os.path.join(ui_dir, "%s_fill.png" % b["id"]), tex.astype(np.uint8))
            ex = b.get("empty_px")
            src = img[y0:y1 + 1, ex[0]:ex[1]] if ex else img[y0:y1 + 1, x1 - 30:x1 - 4]
            col = np.median(src, axis=1)
            img[y0:y1 + 1, x0:x1 + 1] = col[:, None, :]
            out_b.append([x0, y0, x1, y1])
        report["bars"][b["id"]] = out_b

    # 4 sprites (cut before the panel under them is filled). Labels drawn over a sprite (map node names) are
    #   slots: they are erased from the source first, the game draws them again on top.
    src_nt = hfill(img, erase, noise=0) if any(sp.get("clean_text") for sp in spec.get("sprites", [])) else img
    for sp in spec.get("sprites", []):
        cuts = []
        for nm, (cx, cy) in zip(sp["names"], sp["circles"]):
            c, a = cut_circle(src_nt if sp.get("clean_text") else img, cx, cy, sp["r"])
            cuts.append([nm, c.astype(np.float32), a, (cx, cy)])
        ni = sp.get("normalise_to")
        if ni is not None:
            rc, ra = cuts[ni][1], cuts[ni][2]
            refm = (rc * ra[..., None]).sum((0, 1)) / ra.sum()
            for cdat in cuts:
                m = (cdat[1] * cdat[2][..., None]).sum((0, 1)) / cdat[2].sum()
                cdat[1] = np.clip(cdat[1] * (refm / m), 0, 255)
        # overlays baked into one sprite (a padlock on ALPHA HOWL): the frames are identical, so the difference to
        # a donor sprite inside the given rect IS the overlay. Cut it out as its own sprite, patch from the donor.
        for ov in sp.get("overlays", []):
            tgt = next(cd for cd in cuts if cd[0] == ov["on"])
            don = cuts[ov.get("donor", sp.get("normalise_to", 0))]
            cx, cy = tgt[3]
            half = tgt[1].shape[0] // 2
            x0, y0, x1, y1 = [v - o for v, o in zip(ov["rect"], (cx - half, cy - half, cx - half, cy - half))]
            diff = np.abs(tgt[1][y0:y1, x0:x1] - don[1][y0:y1, x0:x1]).mean(2)
            om = (diff > ov.get("thr", 38)).astype(np.uint8)
            if ov.get("grey"):   # metal overlays (padlock): also low saturation
                hs = cv2.cvtColor(np.clip(tgt[1][y0:y1, x0:x1], 0, 255).astype(np.uint8), cv2.COLOR_BGR2HSV)
                om &= (hs[..., 1] < 70).astype(np.uint8)
            om = cv2.morphologyEx(om, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            n_, lbl, st, _ = cv2.connectedComponentsWithStats(om, 8)
            if n_ > 1:
                om = (lbl == 1 + np.argmax(st[1:, 4])).astype(np.uint8)
                ff = np.pad(om * 255, 1)
                inv = ff.copy()
                cv2.floodFill(inv, np.zeros((ff.shape[0] + 2, ff.shape[1] + 2), np.uint8), (0, 0), 255)
                om = ((ff | (255 - inv)) > 0).astype(np.uint8)[1:-1, 1:-1]
            oa = cv2.GaussianBlur(om.astype(np.float32), (3, 3), 0.7)
            src = cv2.resize(ref, (W, H), interpolation=cv2.INTER_AREA) if ref.shape[:2] != (H, W) else ref
            orig = src[cy - half + y0:cy - half + y1, cx - half + x0:cx - half + x1]
            cv2.imwrite(os.path.join(ui_dir, "%s_%s.png" % (sp["id"], ov["name"])), np.dstack([orig, (oa * 255).astype(np.uint8)]))
            grow = cv2.dilate(om, np.ones((5, 5), np.uint8)) > 0
            tgt[1][y0:y1, x0:x1][grow] = don[1][y0:y1, x0:x1][grow]
            tgt[2][y0:y1, x0:x1][grow] = np.maximum(tgt[2][y0:y1, x0:x1][grow], don[2][y0:y1, x0:x1][grow])
            report.setdefault("overlays", []).append({"sprite": sp["id"], "on": ov["on"], "name": ov["name"],
                                                       "rect": [cx - half + x0, cy - half + y0, cx - half + x1, cy - half + y1]})
        out_s = []
        for nm, c, a, (cx, cy) in cuts:
            fn = "%s_%s.png" % (sp["id"], nm)
            cv2.imwrite(os.path.join(ui_dir, fn), np.dstack([c.astype(np.uint8), (a * 255).astype(np.uint8)]))
            half = c.shape[0] // 2
            out_s.append({"name": nm, "file": fn, "rect": [cx - half, cy - half, cx + half, cy + half]})
            mm = np.zeros((H, W), np.uint8)
            cv2.circle(mm, (cx, cy), sp.get("clear_r", sp["r"] + 3), 255, -1)
            ring = (cv2.dilate(mm, np.ones((15, 15), np.uint8)) > 0) & (mm == 0)
            px = img[ring].astype(np.float32)
            lum = px.mean(1)
            par = np.median(px[lum > np.percentile(lum, 40)], 0)
            img = hfill(img, mm, blend_to=par, blend=0.65)
        report["sprites"][sp["id"]] = out_s

    # 4a strips: a straight piece of path art -> horizontal tile texture (game draws Line2D with it)
    for st_ in spec.get("strips", []):
        x0, y0, x1, y1 = st_["rect"]
        c = (src_nt if st_.get("clean_text") else img)[y0:y1, x0:x1].copy()
        L = cv2.cvtColor(c, cv2.COLOR_BGR2LAB).astype(np.float32)
        par = np.median(np.concatenate([L[:2].reshape(-1, 3), L[-2:].reshape(-1, 3)]), 0)
        d = np.linalg.norm(L - par, axis=2)
        a = np.clip((d - 10) / 25, 0, 1)
        prof = a.mean(1)
        a = a * (prof[:, None] > 0.15)
        # make it tile: cut a whole number of pattern periods (autocorrelation of the column profile)
        w = c.shape[1]
        prof = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).astype(np.float32).mean(0)
        prof -= prof.mean()
        best, per = -1e9, w
        for pp in range(10, max(11, w // 2)):
            v = float((prof[:-pp] * prof[pp:]).mean())
            if v > best:
                best, per = v, pp
        n_ = max(1, (w - 4) // per)
        c, a = c[:, 2:2 + n_ * per], a[:, 2:2 + n_ * per]
        cv2.imwrite(os.path.join(ui_dir, "strip_%s.png" % st_["id"]), np.dstack([c, (a * 255).astype(np.uint8)]))

    # 4b icons: small art on a flat panel (a flame on wood) -> alpha by brightness/saturation above the panel
    kit_paste = []
    for ic in spec.get("icons", []):
        x0, y0, x1, y1 = ic["rect"]
        if ic.get("kit") and spec.get("kit"):
            # canonical art: the kit's icon wins over this reference's redraw (Gemini draws the same icon differently
            # on each screen); it is pasted over the background after the fill, and used as the game icon
            kimg = cv2.imread(os.path.join(spec["kit"], "icons", ic["kit"] + ".png"), cv2.IMREAD_UNCHANGED)
            if kimg is not None:
                cv2.imwrite(os.path.join(ui_dir, "ic_%s.png" % ic["id"]), kimg)
                cv2.rectangle(erase, (x0, y0), (x1, y1), 255, -1)
                kit_paste.append((ic["rect"], kimg))
                report.setdefault("kit_used", {})["icon:" + ic["id"]] = ic["kit"]
                continue
        c = img[y0:y1, x0:x1].copy()
        hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV).astype(np.float32)
        bgv = np.median(np.concatenate([hsv[:3].reshape(-1, 3), hsv[-3:].reshape(-1, 3), hsv[:, :3].reshape(-1, 3), hsv[:, -3:].reshape(-1, 3)]), 0)
        a = np.clip((np.abs(hsv[..., 2] - bgv[2]) - 20) / 40, 0, 1) * np.clip((np.abs(hsv[..., 1] - bgv[1]) + 10) / 50, 0, 1)
        a = cv2.GaussianBlur(a, (3, 3), 0.8)
        n_, lbl, st, _ = cv2.connectedComponentsWithStats((a > 0.25).astype(np.uint8))
        if n_ > 1:
            a = np.clip(a * 1.4, 0, 1) * cv2.dilate((lbl == 1 + np.argmax(st[1:, 4])).astype(np.uint8), np.ones((7, 7), np.uint8))
        cv2.imwrite(os.path.join(ui_dir, "ic_%s.png" % ic["id"]), np.dstack([c, (a * 255).astype(np.uint8)]))

    # 5 erase slots + extra
    img = hfill(img, erase)
    for (x0, y0, x1, y1), kimg in kit_paste:
        k = cv2.resize(kimg, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
        al = (k[:, :, 3:4].astype(np.float32) / 255.0) if k.shape[2] == 4 else np.ones(k.shape[:2] + (1,), np.float32)
        img[y0:y1, x0:x1] = (img[y0:y1, x0:x1] * (1 - al) + k[:, :, :3] * al).astype(np.uint8)
    for pt in spec.get("patch", []):
        # replace a big busy region (a map full of nodes) with the same region of a clean plate of the same art
        other = cv2.imread(pt["from"] if os.path.isabs(pt["from"]) else os.path.join(os.path.dirname(spec["ref"]), pt["from"]))
        other = cv2.resize(other, (W, H), interpolation=cv2.INTER_AREA)
        x0, y0, x1, y1 = pt["rect"]
        fm = np.zeros((H, W), np.float32)
        fm[y0:y1, x0:x1] = 1
        fe = pt.get("feather", 10)
        fm = cv2.GaussianBlur(fm, (0, 0), fe / 2.0)
        img = (img.astype(np.float32) * (1 - fm[..., None]) + other.astype(np.float32) * fm[..., None]).astype(np.uint8)
    # 5a select frames: a row of cards where the reference shows ONE selected (gold frame + glow, a bit bigger).
    #     Every card gets an unselected sprite (donor's frame ring transplanted onto the selected one) and a
    #     selected overlay (the exemplar's gold ring + glow). The cards are cleared from the background.
    for sf in spec.get("select_frames", []):
        report.setdefault("select_frames", {})[sf["id"]] = select_frames(img, sf, ui_dir)
        clear = np.zeros((H, W), np.uint8)
        for c in report["select_frames"][sf["id"]]["cards"]:
            x0, y0 = c["sel_rect"][:2]
            sil = cv2.imread(os.path.join(ui_dir, c["sel_file"]), cv2.IMREAD_UNCHANGED)[:, :, 3]
            clear[y0:y0 + sil.shape[0], x0:x0 + sil.shape[1]] |= (sil > 10).astype(np.uint8) * 255
            x0, y0 = c["rect"][:2]
            sil = cv2.imread(os.path.join(ui_dir, c["file"]), cv2.IMREAD_UNCHANGED)[:, :, 3]
            clear[y0:y0 + sil.shape[0], x0:x0 + sil.shape[1]] |= (sil > 10).astype(np.uint8) * 255
        img = hfill(img, cv2.dilate(clear, np.ones((5, 5), np.uint8)), noise=1.5)

    cv2.imwrite(os.path.join(ui_dir, "bg_%s.png" % name), img)
    # taller phones (9:19.5 ... 9:21 with canvas_items "expand"): the stage stays 720x1280 in the middle, the extra
    # height shows these extensions instead of flat bars - the edge colour smeared out, fading into the fill colour
    E = EXT_PX
    fill = np.array([9, 10, 11], np.float32)            # BGR of the Fill ColorRect (0.043, 0.039, 0.035)
    for side in ("top", "bottom"):
        # the outermost rows, averaged and smeared sideways (a mirror showed the title and EMBARK upside down)
        edge = (img[:12] if side == "top" else img[-12:]).astype(np.float32).mean(0, keepdims=True)
        edge = cv2.GaussianBlur(edge, (0, 0), sigmaX=18, sigmaY=0.1)
        ext_ = np.repeat(edge, E, 0)
        t = np.linspace(0, 1, E, dtype=np.float32)[:, None, None]   # 0 at the stage edge -> 1 far away
        if side == "top":
            t = t[::-1]
        t = t ** 0.6
        ext_ = ext_ * (1 - t) * 0.8 + fill * t
        cv2.imwrite(os.path.join(ui_dir, "bg_%s_%s.png" % (name, side)), np.clip(ext_, 0, 255).astype(np.uint8))
    for t in spec.get("taps", []):
        if t.get("art") or t.get("states"):
            t["art"] = True
            for i, (x0, y0, x1, y1) in enumerate(t["rects"]):
                art = img[y0:y1, x0:x1].copy()
                cv2.imwrite(os.path.join(ui_dir, "%s_art_%d.png" % (t["id"], i)), art)
                if t.get("states"):
                    st_ = _tap_states(art)
                    cv2.imwrite(os.path.join(ui_dir, "%s_art_%d_locked.png" % (t["id"], i)), st_["locked"])
                    cv2.imwrite(os.path.join(ui_dir, "%s_art_%d_sel.png" % (t["id"], i)), st_["sel"])

    # 5b "dim" variants of lit art (a glowing chain = path unlocked): same shapes, cold iron, parchment under it
    for dm in spec.get("dim", []):
        x0, y0, x1, y1 = dm["rect"]
        c = img[y0:y1, x0:x1].copy()
        m = np.full(c.shape[:2], 255, np.uint8)
        m[:2, :] = 0; m[-2:, :] = 0; m[:, :2] = 0; m[:, -2:] = 0
        plate = hfill(c, m, 800, 2.0).astype(np.float32)
        cf = c.astype(np.float32)
        link = np.clip((plate.mean(2) - cf.mean(2) - 25) / 40, 0, 1)
        g = cf.mean(2, keepdims=True)
        dim = plate * (1 - link[..., None]) + np.concatenate([g * 0.62, g * 0.6, g * 0.58], 2) * link[..., None]
        al = np.ones(c.shape[:2], np.float32)
        al[:2, :] = 0; al[-2:, :] = 0; al[:, :2] = 0; al[:, -2:] = 0
        al = cv2.GaussianBlur(al, (5, 5), 1.5)
        cv2.imwrite(os.path.join(ui_dir, "%s_dim.png" % dm["id"]), np.dstack([np.clip(dim, 0, 255).astype(np.uint8), (al * 255).astype(np.uint8)]))

    # 6 Godot scene skeleton: measure safe inner plate spans on the cleaned background first so runtime text can grow
    #   to the real plate/icon walls and auto-shrink instead of spilling or needing hand offset patches in game code
    _measure_safe_boxes(img, spec, report)
    tscn = emit_tscn(spec, report, fonts)
    tscn = _check_tscn(tscn, report["warnings"])
    open(os.path.join(out, "%s_ref.tscn" % name), "w", encoding="utf-8").write(tscn)
    open(os.path.join(out, "%s_ref.gd" % name), "w", encoding="utf-8").write(SCRIPT)
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1, default=str)

    # 7 self-grade: render with the reference's own texts, compare per slot
    if godot and project:
        report["grade"] = grade(spec, report, out, godot, project)
        # self-correction: move each label by the offset of its best match and scale its colour by the measured
        # fill ratio, then render and grade once more (Map title sat 3 px low and too pale)
        fx = report["grade"].get("fix", {})
        changed = False
        for sid, lst in fx.items():
            for inst, f in zip(report["slots"][sid]["inst"], lst):
                # sub-pixel nudges only when the game turns gui/common/snap_controls_to_pixels off (spec "subpixel":
                # true); with snapping on, fractions are rounded by Godot and Map title fell 0.68 -> 0.39
                fdx, fdy = f["sub"] if spec.get("subpixel") and "sub" in f else (f["dx"], f["dy"])
                if fdx or fdy:
                    inst["nudge"] = [inst.get("nudge", [0, 0])[0] - fdx, inst.get("nudge", [0, 0])[1] - fdy]
                    changed = True
                rr = [min(1.35, max(0.7, v)) for v in f["colour_ratio"]]
                if max(abs(v - 1) for v in rr) > 0.05:
                    inst["colour"] = [round(min(1.0, c * v), 3) for c, v in zip(inst["colour"], rr)]
                    changed = True
        for sid, f in report["grade"].get("fix_sentences", {}).items():
            if f["dx"] or f["dy"]:
                d = report["sentences"][sid]
                d["nudge"] = [d.get("nudge", [0, 0])[0] - f["dx"], d.get("nudge", [0, 0])[1] - f["dy"]]
                changed = True
        if changed:
            first = report["grade"]
            open(os.path.join(out, "%s_ref.tscn" % name), "w", encoding="utf-8").write(_check_tscn(emit_tscn(spec, report, report.get("glyph_font", {})), report["warnings"]))
            report["grade"] = grade(spec, report, out, godot, project, reimport=False)
            report["grade"]["before_fix"] = {"slots": first["slots"], "screen": first["screen"]}
        # one self-correction pass: slots whose letters came out thinner than the reference get a bolder font
        thin = {s: 1 for s, v in report["grade"].get("coverage", {}).items() if v and min(v) < 0.85}
        if thin and _bold is None:
            tmp = out.rstrip("/") + "_bold"
            report2 = build(spec, tmp, godot, project, _bold=thin)   # side dir: the first result stays if bold loses
            def qe(rep, s_):
                return min(x["edge"] for x in rep["grade"]["quality"][s_])
            def qs(rep, s_):
                return min(rep["grade"]["slots"][s_])
            # SSIM decides weight (edges cannot see stroke width), letter edges veto
            better = {s: qs(report2, s) > qs(report, s) and qe(report2, s) >= qe(report, s) - 0.01 for s in thin}
            keep = {s: 1 for s, b in better.items() if b}
            report["bold_eval"] = {s: [qs(report, s), qs(report2, s), qe(report, s), qe(report2, s)] for s in thin}
            if keep == thin:
                shutil.rmtree(out)
                shutil.move(tmp, out)
                report2["auto_bold"] = thin
                report2["bold_eval"] = report["bold_eval"]
                json.dump(report2, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1, default=str)
                return report2
            shutil.rmtree(tmp, ignore_errors=True)
            if keep:          # helped some slots only: build that mix
                rep3 = build(spec, out, godot, project, _bold=keep)
                rep3["auto_bold"] = keep
                rep3["bold_eval"] = report["bold_eval"]
                json.dump(rep3, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1, default=str)
                return rep3
            report["auto_bold"] = {}
            # bold helped nowhere: the first result is still in out/ (the Godot project got the bold files: re-copy)
            report["grade"]["note"] = "auto-bold tried, kept plain"
        json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1, default=str)
    return report


def _brightest_colour(img, box, fallback):
    """light text over a coloured fill (white "42%" on an orange bar): the largest bright cluster is the fill;
    the letters are the brightest cluster that still covers a fair share of the box"""
    x0, y0, x1, y1 = [int(v) for v in box]
    c = img[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
    if len(c) < 30:
        return fallback
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, lab, cen = cv2.kmeans(c, 4, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    share = np.bincount(lab.ravel(), minlength=4) / float(len(c))
    ok = [i for i in range(4) if share[i] >= 0.08]
    i = max(ok, key=lambda i: cen[i].mean())
    fb = np.array(fallback[::-1], np.float32) * 255
    sat_fb = (fb.max() - fb.min()) / max(1.0, fb.max())
    if sat_fb > 0.45 and cen[i].mean() > fb.mean() + 40:     # only a strongly coloured "text" (= a fill) is replaced             # clearly brighter than what text_style chose: the bar was taken
        return [float(v) / 255 for v in cen[i][::-1]]
    return fallback


def _colour_runs(img, ink, text, d):
    """one line in two colours ("+35 HP, +20 Sanity": green then gold) -> [(text, rgb), ...] split at the word
    boundary nearest to where the ink colour changes. One colour -> [(text, None)]."""
    x0, y0, x1, y1 = [int(v) for v in ink]
    c = img[y0:y1, x0:x1].astype(np.float32)
    if c.size == 0 or len(text.split()) < 2:
        return [(text, None)]
    bg = np.median(np.concatenate([c[:1].reshape(-1, 3), c[-1:].reshape(-1, 3)]), 0)
    lum = c.mean(2)
    m = (np.linalg.norm(c - bg, axis=2) > 60) & (lum > bg.mean() + 45)     # the letter fill, not its dark outline
    cols = [(x, np.median(c[:, x][m[:, x]], 0)) for x in range(c.shape[1]) if m[:, x].sum() >= 2]
    if len(cols) < 10:
        return [(text, None)]
    xs = np.array([x for x, _ in cols], np.float32)
    X = np.array([v for _, v in cols], np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, lab, cen = cv2.kmeans(X, 2, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    lab = lab.ravel()
    if np.linalg.norm(cen[0] - cen[1]) < 70:
        return [(text, None)]
    # one change point: the x that best splits left label / right label
    best, bx = -1, None
    for i in range(3, len(xs) - 3):
        sc_ = (lab[:i] == lab[0]).mean() + (lab[i:] != lab[0]).mean()
        if sc_ > best:
            best, bx = sc_, xs[i]
    if best < 1.7:                 # colours interleave (gradient, glow): not two runs
        return [(text, None)]
    try:
        f = fmatch.load_font(d["ttf"], 100)
        full = f.getlength(text)
        frac = bx / float(c.shape[1])
        cuts = [i for i, ch in enumerate(text) if ch == " "]
        i = min(cuts, key=lambda j: abs(f.getlength(text[:j]) / full - frac))
    except Exception:
        return [(text, None)]
    left_rgb = tuple(float(v) / 255 for v in cen[lab[0]][::-1])
    right_rgb = tuple(float(v) / 255 for v in cen[1 - lab[0]][::-1])
    return [(text[:i + 1], left_rgb), (text[i + 1:], right_rgb)]


def _sentence_font(d, font_dir, name, sid):
    """Copy (or instance, for variable fonts) the matched TTF into the font dir and work out the Label geometry:
    font size from the matched cap height, line pitch from the reference line tops, label top from the first cap."""
    from fontTools.ttLib import TTFont
    path, _, w = d["ttf"].partition("@")
    fn = "%s_%s.ttf" % (name, sid)
    dst = os.path.join(font_dir, fn)
    f = TTFont(path)
    if w and "fvar" in f:
        from fontTools.varLib import instancer
        f = instancer.instantiateVariableFont(f, {"wght": int(w)})
    f.save(dst)
    f = TTFont(dst)
    upm = f["head"].unitsPerEm
    asc, desc = f["hhea"].ascent, -f["hhea"].descent
    os2 = f["OS/2"]
    cap = getattr(os2, "sCapHeight", 0) or int(0.7 * upm)
    xh = getattr(os2, "sxHeight", 0) or int(0.5 * upm)
    # size: fontmatch gives it from the ink match; check against the first line's cap / x height
    size = d["size"]
    i0 = d["inks"][0]
    t0 = d["lines"][0]
    top_h = cap if t0[:1].isupper() or t0[:1].isdigit() else xh
    pitch = (d["inks"][-1][1] - d["inks"][0][1]) / float(max(1, len(d["inks"]) - 1)) if len(d["inks"]) > 1 else size * 1.2
    nat = (asc + desc) * size / float(upm)
    d.update({"file": fn, "size": int(size), "line_spacing": int(round(pitch - nat)),
              "top": int(round(i0[1] - (asc - top_h) * size / float(upm))),
              "left": min(i[0] for i in d["inks"]) - 1, "right": max(i[2] for i in d["inks"]) + 2,
              "bottom": d["inks"][-1][3] + int(size * 0.4)})


SEL_PAD = 10


def _tap_states(art):
    """states the reference does not show, made by rule (Darkest Dungeon look, no glossy glow):
    locked = desaturated, darker, cold; selected = thin warm-gold rim with a soft outer glow, as an overlay
    (SEL_PAD px larger on each side, transparent centre); pressed is done live (darken + 3 % shrink)."""
    f = art.astype(np.float32)
    g = f.mean(2, keepdims=True)
    locked = (f * 0.15 + g * 0.85) * 0.5
    locked[..., 0] *= 1.06      # a little cold
    h, w = art.shape[:2]
    P = SEL_PAD
    rim = np.zeros((h + 2 * P, w + 2 * P), np.float32)
    # follow the button's own outline (chamfered corners): pixels unlike the crop's corners = the button
    cs_ = 4
    corners = np.concatenate([art[:cs_, :cs_], art[:cs_, -cs_:], art[-cs_:, :cs_], art[-cs_:, -cs_:]]).reshape(-1, 3).astype(np.float32)
    bgc = np.median(corners, 0)
    m = (np.linalg.norm(art.astype(np.float32) - bgc, axis=2) > 28).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    big = max(cs, key=cv2.contourArea) if cs else None
    if big is not None and cv2.contourArea(big) > 0.6 * w * h:
        hull = cv2.convexHull(big) + P
        cv2.polylines(rim, [hull], True, 1.0, 2)
    else:
        cv2.rectangle(rim, (P - 1, P - 1), (P + w, P + h), 1.0, 2)
    glow = cv2.GaussianBlur(rim, (0, 0), 4.0) * 1.6
    a = np.clip(np.maximum(rim, glow), 0, 1)
    gold = np.array([70, 175, 228], np.float32)          # BGR warm gold
    core = np.clip(rim[..., None] * 1.0, 0, 1)
    col = gold * (1 - core) + np.array([150, 225, 250], np.float32) * core
    sel = np.dstack([np.broadcast_to(col, (h + 2 * P, w + 2 * P, 3)), a * 255]).astype(np.uint8)
    return {"locked": np.clip(locked, 0, 255).astype(np.uint8), "sel": sel}


def _kit_font(kit, name, sid, inst, inst0, txt, img, font_dir, force=None):
    """Shared kit font that lays out the reference text at least as well as the freshly built one -> copy it in
    under this slot's name (same letters on every screen; no re-cutting). Same-screen kit fonts are skipped."""
    idx_p = os.path.join(kit, "kit.json")
    if not inst or not os.path.exists(idx_p):
        return None
    idx = json.load(open(idx_p, encoding="utf-8"))
    tgt = _ref_ink_mask(img, inst0)
    own_base = os.path.join(font_dir, "%s_%s" % (name, sid))
    own = _layout_sim(tgt, gb.render_text(own_base, txt))
    need = {str(ord(c)) for c in txt if c != " "}
    best = None
    for key, kf in idx["fonts"].items():
        if force:
            if key == force:
                best = (1.0, key, kf)
            continue
        if key.startswith(name + "_") or kf["dark"] != bool(inst["dark"]) or not need <= set(kf["chars"]):
            continue
        if kf.get("colour") and max(abs(a - b) for a, b in zip(kf["colour"], inst["colour"])) > 0.2:
            continue
        v = _layout_sim(tgt, gb.render_text(os.path.join(kit, "fonts", key), txt))
        if v >= own + 0.02 and (best is None or v > best[0]):
            best = (v, key, kf)
    if not best:
        return None
    v, key, kf = best
    shutil.copy(os.path.join(kit, "fonts", key + ".png"), own_base + ".png")
    fnt = open(os.path.join(kit, "fonts", key + ".fnt")).read()
    open(own_base + ".fnt", "w", encoding="utf-8").write(re.sub(r'file="[^"]+"', 'file="%s.png"' % os.path.basename(own_base), fnt))
    return {"key": key, "cap": kf["cap"], "size": kf["size"], "sim": round(v, 3), "own_sim": round(own, 3)}


def _shift_adv(fnt, d):
    if not d:
        return fnt
    def f(m):
        if m.group(1) == "32":
            return m.group(0)
        return m.group(0)[:m.start(2) - m.start(0)] + str(max(1, int(m.group(2)) + d))
    return re.sub(r"char id=(\d+) [^\n]*?xadvance=(-?\d+)", f, fnt)


def _ref_ink_mask(img, inst):
    x0, y0, x1, y1 = inst["ink"]
    c = img[y0:y1, x0:x1].astype(np.float32)
    if inst["dark"]:
        L = c.mean(2)
        m = (L < np.percentile(L, 35)).astype(np.float32)
    else:
        col = np.array(inst["colour"][::-1], np.float32) * 255
        m = (np.linalg.norm(c - col, axis=2) < 70).astype(np.float32)
    return m


def _layout_sim(ref, got):
    """shape similarity of a Python-laid-out line vs the reference ink: per-column profile and 2D overlap after
    scaling to the reference box (gaps and overlaps between letters show up in both)."""
    if got is None or ref is None or ref.size == 0:
        return -1.0
    g = cv2.resize(got, (ref.shape[1], ref.shape[0]), interpolation=cv2.INTER_AREA)
    a, b = cv2.GaussianBlur(ref, (0, 0), 1.0), cv2.GaussianBlur(g, (0, 0), 1.0)
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def _fnt_metrics(fnt):
    """{char: xadvance}, {char: width} of a BMFont"""
    adv, wid = {}, {}
    for m in re.finditer(r"char id=(\d+) x=\d+ y=\d+ width=(\d+) height=\d+ xoffset=-?\d+ yoffset=-?\d+ xadvance=(\d+)", open(fnt).read()):
        adv[chr(int(m.group(1)))] = int(m.group(3))
        wid[chr(int(m.group(1)))] = int(m.group(2))
    return adv, wid


def _word_gaps(img, inst, text):
    """pixel widths of the gaps between words of a reference line (empty column runs, the widest ones)."""
    n = text.count(" ")
    if n == 0:
        return []
    x0, y0, x1, y1 = inst["ink"]
    c = img[y0:y1, x0:x1]
    col = np.array(inst["colour"][::-1], np.float32) * 255
    d = np.linalg.norm(c.astype(np.float32) - col, axis=2)
    ink = (d < 60).any(0) if not inst["dark"] else (c.mean(2) < np.percentile(c.mean(2), 30)).any(0)
    runs, x = [], 0
    while x < len(ink):
        if not ink[x]:
            s0 = x
            while x < len(ink) and not ink[x]:
                x += 1
            if s0 > 0 and x < len(ink):
                runs.append(x - s0)
        else:
            x += 1
    runs.sort(reverse=True)
    return runs[:n]


def _slot_font_size(inst, fonts):
    h = inst["ink"][3] - inst["ink"][1]
    t = inst.get("text") or ""
    if any(ch in "gjpqy" for ch in t):
        h = h / 1.24   # ink box reaches below the baseline; the bank's cap height does not
    return max(8, int(round(fonts.get("size", 40) * h / max(1, fonts.get("cap", 28)))))


def _measure_safe_boxes(bg_img, spec, report):
    """Find the clean plate/bubble interior [wl, wr] (and bottom wb for sentences) around each text on bg_<name>.png.
    Stops at static icons, plate rims/borders, enclosing card/button taps, and neighbour slots/sprites."""
    H, W = bg_img.shape[:2]
    bgl = cv2.cvtColor(bg_img, cv2.COLOR_BGR2LAB).astype(np.float32)
    enc = [r for t in spec.get("taps", []) for r in t.get("rects", [])] + [
        c["rect"] for sf in report.get("select_frames", {}).values() for c in sf.get("cards", [])
    ]
    obs = []
    for sid, sd in report.get("slots", {}).items():
        for i, inst in enumerate(sd.get("inst", [])):
            obs.append((("slot", sid, i), inst["ink"]))
    for sid, sd in report.get("sentences", {}).items():
        obs.append((("sent", sid, 0), [sd["left"], sd["top"], sd["right"], sd["bottom"]]))
    for sid, lst in report.get("sprites", {}).items():
        for i, s_ in enumerate(lst):
            obs.append((("sp", sid, i), s_["rect"]))
    for i, ic in enumerate(spec.get("icons", [])):
        obs.append((("ic", ic["id"], i), ic["rect"]))

    def scan_x(rect, self_tag, max_grow):
        x0, y0, x1, y1 = [int(v) for v in rect]
        yy0, yy1 = max(0, y0 + 2), min(H, max(y0 + 3, y1 - 2))
        core = bgl[yy0:yy1, max(0, x0):min(W, x1)]
        if core.size == 0:
            return [x0, x1]
        med = np.median(core.reshape(-1, 3), axis=0)
        spread = float(np.percentile(np.linalg.norm(core - med, axis=2), 90))
        step_thr = max(14.0, min(28.0, spread * 1.8 + 8.0))
        drift_thr = max(24.0, min(44.0, spread * 2.5 + 16.0))
        lo, hi = max(4, x0 - max_grow), min(W - 4, x1 + max_grow)
        for tb in enc:
            if tb[0] - 4 <= x0 and x1 <= tb[2] + 4 and tb[1] - 4 <= y0 and y1 <= tb[3] + 4:
                lo, hi = max(lo, tb[0] + 6), min(hi, tb[2] - 6)
        for tag, ob in obs:
            if tag != self_tag and min(y1, ob[3]) - max(y0, ob[1]) > 2:
                if ob[2] <= x0 + 2:
                    lo = max(lo, ob[2] + 4)
                if ob[0] >= x1 - 2:
                    hi = min(hi, ob[0] - 4)
        lx, prev = x0, np.median(bgl[yy0:yy1, max(0, x0):min(W, x0 + 3)].reshape(-1, 3), axis=0)
        while lx > lo:
            col = bgl[yy0:yy1, lx - 1]
            if np.percentile(np.linalg.norm(col - prev, axis=1), 85) > step_thr or np.percentile(np.linalg.norm(col - med, axis=1), 85) > drift_thr:
                break
            prev = 0.75 * prev + 0.25 * np.median(col, axis=0)
            lx -= 1
        rx, prev = x1, np.median(bgl[yy0:yy1, max(0, x1 - 3):min(W, x1)].reshape(-1, 3), axis=0)
        while rx < hi:
            col = bgl[yy0:yy1, rx]
            if np.percentile(np.linalg.norm(col - prev, axis=1), 85) > step_thr or np.percentile(np.linalg.norm(col - med, axis=1), 85) > drift_thr:
                break
            prev = 0.75 * prev + 0.25 * np.median(col, axis=0)
            rx += 1
        return [min(x0, lx + 3), max(x1, rx - 3)]

    for sid, sd in report.get("slots", {}).items():
        for i, inst in enumerate(sd.get("inst", [])):
            ink = inst["ink"]
            mg = min(140, max(56, int((ink[2] - ink[0]) * 0.9 + 32)))
            inst["safe_span"] = scan_x(ink, ("slot", sid, i), mg)

    for sid, sd in report.get("sentences", {}).items():
        r0 = [sd["left"], sd["top"], sd["right"], sd["bottom"]]
        area = sd["spec"].get("area", r0)
        wl, wr = scan_x(r0, ("sent", sid, 0), 220)
        wl, wr = max(wl, min(r0[0], int(area[0]) + 2)), min(wr, max(r0[2], int(area[2]) - 2))
        # downward room inside the sentence area (e.g. 2-line reference quote inside a 3-line speech bubble)
        xx0, xx1 = max(0, r0[0] + 2), min(W, max(r0[0] + 3, r0[2] - 2))
        core = bgl[max(0, r0[1]):min(H, r0[3]), xx0:xx1]
        by_lim = min(H - 4, max(r0[3], int(area[3]) - 2))
        for tag, ob in obs:
            if tag != ("sent", sid, 0) and min(wr, ob[2]) - max(wl, ob[0]) > 4 and ob[1] >= r0[3] - 2:
                by_lim = min(by_lim, ob[1] - 4)
        by = r0[3]
        if core.size > 0:
            med = np.median(core.reshape(-1, 3), axis=0)
            spread = float(np.percentile(np.linalg.norm(core - med, axis=2), 90))
            dthr = max(24.0, min(44.0, spread * 2.5 + 16.0))
            while by < by_lim:
                row = bgl[by, xx0:xx1]
                if np.percentile(np.linalg.norm(row - med, axis=1), 85) > dthr:
                    break
                by += 1
        wb = max(r0[3], by - 2)
        al = sd["spec"].get("align", "left")
        if al == "left":
            sl, sr = r0[0], max(r0[2], wr)
        elif al == "right":
            sl, sr = min(r0[0], wl), r0[2]
        else:
            half = max(0, min(r0[0] - wl, wr - r0[2]))
            sl, sr = r0[0] - half, r0[2] + half
        sd["safe_box"] = [int(sl), int(r0[1]), int(sr), int(wb)]


def emit_tscn(spec, report, fonts):
    W, H = spec.get("size", [720, 1280])
    name = spec["name"]
    rd, fd = spec.get("res_dir", "res://ui"), spec.get("font_dir", "res://fonts")
    ext, nodes = [], []
    ext.append('[ext_resource type="Script" path="%s/%s_ref.gd" id="s"]' % (rd, name))
    ext.append('[ext_resource type="Texture2D" path="%s/bg_%s.png" id="bg"]' % (rd, name))
    ext.append('[ext_resource type="Texture2D" path="%s/bg_%s_top.png" id="bgt"]' % (rd, name))
    ext.append('[ext_resource type="Texture2D" path="%s/bg_%s_bottom.png" id="bgb"]' % (rd, name))
    for st in report.get("glyph_font", {}):
        ext.append('[ext_resource type="FontFile" path="%s/%s_%s.fnt" id="f_%s"]' % (fd, name, st, st))
    def off(r):
        if spec.get("subpixel"):
            return "layout_mode = 0\noffset_left = %g\noffset_top = %g\noffset_right = %g\noffset_bottom = %g\n" % tuple(float(v) for v in r)
        return "layout_mode = 0\noffset_left = %d.0\noffset_top = %d.0\noffset_right = %d.0\noffset_bottom = %d.0\n" % tuple(r)
    nodes.append('[node name="%s" type="Control"]\nlayout_mode = 3\nanchors_preset = 15\nanchor_right = 1.0\nanchor_bottom = 1.0\nscript = ExtResource("s")\n' % name.capitalize())
    nodes.append('[node name="Fill" type="ColorRect" parent="."]\nlayout_mode = 1\nanchors_preset = 15\nanchor_right = 1.0\nanchor_bottom = 1.0\nmouse_filter = 2\ncolor = Color(0.043, 0.039, 0.035, 1)\n')
    nodes.append('[node name="Stage" type="Control" parent="."]\nlayout_mode = 1\nanchors_preset = 8\nanchor_left = 0.5\nanchor_top = 0.5\nanchor_right = 0.5\nanchor_bottom = 0.5\noffset_left = %.1f\noffset_top = %.1f\noffset_right = %.1f\noffset_bottom = %.1f\nmouse_filter = 2\n' % (-W / 2, -H / 2, W / 2, H / 2))
    nodes.append('[node name="BgTop" type="TextureRect" parent="Stage"]\n' + off([0, -EXT_PX, W, 0]) + 'mouse_filter = 2\ntexture = ExtResource("bgt")\n')
    nodes.append('[node name="BgBottom" type="TextureRect" parent="Stage"]\n' + off([0, H, W, H + EXT_PX]) + 'mouse_filter = 2\ntexture = ExtResource("bgb")\n')
    nodes.append('[node name="Bg" type="TextureRect" parent="Stage"]\n' + off([0, 0, W, H]) + 'mouse_filter = 2\ntexture = ExtResource("bg")\n')
    for fid, sfd in report.get("select_frames", {}).items():
        for i, c in enumerate(sfd["cards"]):
            ext.append('[ext_resource type="Texture2D" path="%s/%s" id="sf_%s_%d"]' % (rd, c["file"], fid, i))
            ext.append('[ext_resource type="Texture2D" path="%s/%s" id="sfs_%s_%d"]' % (rd, c["sel_file"], fid, i))
            nodes.append('[node name="%s_%d" type="TextureRect" parent="Stage"]\n' % (fid, i) + off(c["rect"]) +
                         'mouse_filter = 2\ntexture = ExtResource("sf_%s_%d")\nexpand_mode = 1\n' % (fid, i))
            nodes.append('[node name="%s_%d_sel" type="TextureRect" parent="Stage"]\n' % (fid, i) + off(c["sel_rect"]) +
                         'mouse_filter = 2\ntexture = ExtResource("sfs_%s_%d")\nexpand_mode = 1\nvisible = %s\n' % (fid, i, "true" if i == sfd["selected"] else "false"))
    k = 0
    for bid, rects in report["bars"].items():
        ext.append('[ext_resource type="Texture2D" path="%s/%s_fill.png" id="b%d"]' % (rd, bid, k))
        for i, r in enumerate(rects):
            nodes.append('[node name="%s_%d" type="NinePatchRect" parent="Stage"]\n' % (bid, i) + off([r[0], r[1], r[2] + 1, r[3] + 1]) +
                         'mouse_filter = 2\ntexture = ExtResource("b%d")\npatch_margin_right = 7\nmetadata/full_width = %d\n' % (k, r[2] + 1 - r[0]))
        k += 1
    for sid, lst in report["sprites"].items():
        for i, s in enumerate(lst):
            ext.append('[ext_resource type="Texture2D" path="%s/%s" id="sp_%s_%d"]' % (rd, s["file"], sid, i))
            nodes.append('[node name="%s_%s" type="TextureRect" parent="Stage"]\n' % (sid, s["name"]) + off(s["rect"]) +
                         'mouse_filter = 2\ntexture = ExtResource("sp_%s_%d")\nexpand_mode = 1\n' % (sid, i))
    for sid, d in report["slots"].items():
        al = {"left": 0, "center": 1, "right": 2}[d["spec"].get("align", "center")]
        for i, inst in enumerate(d["inst"]):
            gfs0 = report.get("glyph_font", {}).get(sid, {})
            fs = _slot_font_size(inst, gfs0)
            sc = fs / max(1, gfs0.get("size", fs))
            ink = inst["ink"]
            top = ink[1] - 2 * sc            # caps sit 2 px under the line top in glyphbank fonts
            bot = int(round(top + (gfs0.get("cap", 30) + 8) * sc))
            if d["spec"].get("box"):
                box = list(d["spec"]["box"])
            elif "grow" in d["spec"] or "safe_span" not in inst:
                pad = d["spec"].get("grow", [24, 0, 24, 0])
                box = [ink[0] - pad[0], int(round(top)), ink[2] + pad[2], bot]
                if al == 0:
                    box[0] = ink[0]
                elif al == 2:
                    box[2] = ink[2] + 2
            else:
                wl, wr = inst["safe_span"]
                if al == 0:
                    bx0, bx1 = ink[0], max(ink[2] + 4, wr)
                elif al == 2:
                    bx0, bx1 = min(ink[0] - 2, wl), ink[2] + 2
                else:
                    half = max(2, min(ink[0] - wl, wr - ink[2]))
                    bx0, bx1 = ink[0] - half, ink[2] + half   # keeps (bx0+bx1) == (ink[0]+ink[2]): 0 px parity drift
                box = [bx0, int(round(top)), bx1, bot]
            nd = inst.get("nudge", [0, 0])
            nd = [nd[0] + d["spec"].get("dx", 0), nd[1] + d["spec"].get("dy", 0)]   # agent override
            box = [box[0] + nd[0], box[1] + nd[1], box[2] + nd[0], box[3] + nd[1]]
            c = inst["colour"]
            dc = inst.get("display_colour")
            if dc and max(abs(a - b) for a, b in zip(dc, c)) > 0.25:
                c = dc          # glyphs are cut with the style colour; the label shows the letters' own colour
            gfs = report.get("glyph_font", {})
            st = sid
            fid = "f_" + st
            nodes.append('[node name="%s_%d" type="Label" parent="Stage"]\n' % (sid, i) + off(box) +
                         'theme_override_colors/font_color = Color(%.3f, %.3f, %.3f, 1)\ntheme_override_colors/font_shadow_color = Color(0, 0, 0, 0)\n'
                         'theme_override_constants/outline_size = %d\ntheme_override_colors/font_outline_color = Color(%.3f, %.3f, %.3f, 1)\ntheme_override_fonts/font = ExtResource("%s")\ntheme_override_font_sizes/font_size = %d\n'
                         'text = "%s"\nhorizontal_alignment = %d\nvertical_alignment = 0\nmouse_filter = 2\n'
                         % ((c[0], c[1], c[2], 0) + tuple((inst["ol"] or {}).get("colour", [0, 0, 0])) + (fid, fs, inst["text"], al)))
    for sid, d in report.get("sentences", {}).items():
        ext.append('[ext_resource type="FontFile" path="%s/%s" id="ft_%s"]' % (fd, d["file"], sid))
        al = {"left": 0, "center": 1, "right": 2}[d["spec"].get("align", "left")]
        nd = d.get("nudge", [0, 0])
        sb = d.get("safe_box") or [d["left"], d["top"], d["right"], d["bottom"]]
        box = [sb[0] + nd[0], sb[1] + nd[1], sb[2] + nd[0], sb[3] + nd[1]]
        c = d["colour"]
        if any(len(r) > 1 for r in d.get("runs", [])):
            # several colours in a line: RichTextLabel with [color] runs (same font, size, spacing)
            def bb(runs):
                return "".join("[color=#%02x%02x%02x]%s[/color]" % (int(rc[0] * 255), int(rc[1] * 255), int(rc[2] * 255), t_)
                               if rc else t_ for t_, rc in runs)
            txt_ = "\\n".join(bb(r).replace('"', '\\"') for r in d["runs"])
            nodes.append('[node name="%s" type="RichTextLabel" parent="Stage"]\n' % sid + off(box) +
                         'theme_override_colors/default_color = Color(%.3f, %.3f, %.3f, 1)\ntheme_override_colors/font_shadow_color = Color(0, 0, 0, 0)\n'
                         'theme_override_constants/outline_size = 0\ntheme_override_constants/line_separation = %d\n'
                         'theme_override_fonts/normal_font = ExtResource("ft_%s")\ntheme_override_font_sizes/normal_font_size = %d\n'
                         'bbcode_enabled = true\ntext = "%s"\nscroll_active = false\nautowrap_mode = 0\nmouse_filter = 2\n'
                         % (c[0], c[1], c[2], d["line_spacing"], sid, d["size"], txt_))
            continue
        nodes.append('[node name="%s" type="Label" parent="Stage"]\n' % sid + off(box) +
                     'theme_override_colors/font_color = Color(%.3f, %.3f, %.3f, 1)\ntheme_override_colors/font_shadow_color = Color(0, 0, 0, 0)\n'
                     'theme_override_constants/outline_size = 0\ntheme_override_constants/line_spacing = %d\n'
                     'theme_override_fonts/font = ExtResource("ft_%s")\ntheme_override_font_sizes/font_size = %d\n'
                     'text = "%s"\nhorizontal_alignment = %d\nvertical_alignment = 0\nmouse_filter = 2\n'
                     % (c[0], c[1], c[2], d["line_spacing"], sid, d["size"], "\\n".join(x.replace('"', '\\"') for x in d["lines"]), al))
    for t in spec.get("taps", []):
        for i, r in enumerate(t["rects"]):
            if t.get("art"):
                ext.append('[ext_resource type="Texture2D" path="%s/%s_art_%d.png" id="art_%s_%d"]' % (rd, t["id"], i, t["id"], i))
                meta = ""
                if t.get("states"):
                    meta = 'metadata/locked = "%s/%s_art_%d_locked.png"\n' % (rd, t["id"], i)
                nodes.append('[node name="%s_art_%d" type="TextureRect" parent="Stage"]\n' % (t["id"], i) + off(r) +
                             'mouse_filter = 2\ntexture = ExtResource("art_%s_%d")\n' % (t["id"], i) + meta)
                if t.get("states"):
                    ext.append('[ext_resource type="Texture2D" path="%s/%s_art_%d_sel.png" id="sel_%s_%d"]' % (rd, t["id"], i, t["id"], i))
                    P = SEL_PAD
                    nodes.append('[node name="%s_sel_%d" type="TextureRect" parent="Stage"]\n' % (t["id"], i) +
                                 off([r[0] - P, r[1] - P, r[2] + P, r[3] + P]) +
                                 'visible = false\nmouse_filter = 2\ntexture = ExtResource("sel_%s_%d")\n' % (t["id"], i))
            nodes.append('[node name="%s_tap_%d" type="Button" parent="Stage"]\n' % (t["id"], i) + off(r) + 'focus_mode = 0\nflat = true\n')
    return "[gd_scene format=3]\n\n" + "\n".join(ext) + "\n\n" + "\n".join(nodes)


SCRIPT = '''extends Control
## Generated by uipipe.refscreen. Helpers for the game script (extend this file or call these on the node).

func stage() -> Control:
	return $Stage

func _box_size(c: Control) -> Vector2:
	var w := c.size.x if c.size.x > 1.0 else (c.offset_right - c.offset_left)
	var h := c.size.y if c.size.y > 1.0 else (c.offset_bottom - c.offset_top)
	return Vector2(maxf(4.0, w), maxf(4.0, h))

func slot(id: String, i: int = 0) -> Label:
	return get_node_or_null("Stage/%s_%d" % [id, i])

func set_slot(id: String, i: int, text: String) -> void:
	var l := slot(id, i)
	if not l:
		return
	var f := l.get_theme_font("font")
	if not l.has_meta("_uip_fs"):
		var bfs := l.get_theme_font_size("font_size")
		l.set_meta("_uip_fs", bfs)
		l.set_meta("_uip_top", l.offset_top)
		var rw := f.get_multiline_string_size(l.text, HORIZONTAL_ALIGNMENT_LEFT, -1, bfs).x if f else 0.0
		l.set_meta("_uip_rw", rw * 1.02)
	l.text = text
	var base_fs: int = l.get_meta("_uip_fs")
	var base_top: float = l.get_meta("_uip_top")
	var lim: float = maxf(float(l.get_meta("_uip_rw")), _box_size(l).x - 1.0)
	var fs := base_fs
	if f and text.length() > 0:
		var min_fs := maxi(9, int(round(base_fs * 0.55)))
		while fs > min_fs and f.get_multiline_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x > lim:
			fs -= 1
	l.add_theme_font_size_override("font_size", fs)
	var dy: float = roundf((base_fs - fs) * 0.42)
	var h: float = l.offset_bottom - l.offset_top
	l.offset_top = base_top + dy
	l.offset_bottom = l.offset_top + h

func sentence(id: String) -> Control:
	return get_node_or_null("Stage/%s" % id)

func set_sentence(id: String, text: String) -> void:
	var n := sentence(id)
	if not n:
		return
	var sz := _box_size(n)
	if n is Label:
		var l := n as Label
		var f := l.get_theme_font("font")
		if not l.has_meta("_uip_fs"):
			l.set_meta("_uip_fs", l.get_theme_font_size("font_size"))
			l.set_meta("_uip_ls", l.get_theme_constant("line_spacing"))
		l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		l.text = text
		var base_fs: int = l.get_meta("_uip_fs")
		var base_ls: int = l.get_meta("_uip_ls")
		var fs := base_fs
		var min_fs := maxi(11, int(round(base_fs * 0.58)))
		while f and fs > min_fs:
			var ls: int = int(roundf(base_ls * float(fs) / float(base_fs)))
			var ms: Vector2 = f.get_multiline_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, sz.x, fs)
			var lc: int = maxi(1, int(roundf(ms.y / maxf(1.0, f.get_height(fs)))))
			if ms.x <= sz.x + 1.0 and ms.y + float(lc - 1) * float(ls) <= sz.y + 2.0:
				break
			fs -= 1
		l.add_theme_font_size_override("font_size", fs)
		l.add_theme_constant_override("line_spacing", int(roundf(base_ls * float(fs) / float(base_fs))))
	elif n is RichTextLabel:
		var r := n as RichTextLabel
		var f := r.get_theme_font("normal_font")
		if not r.has_meta("_uip_fs"):
			r.set_meta("_uip_fs", r.get_theme_font_size("normal_font_size"))
			r.set_meta("_uip_ls", r.get_theme_constant("line_separation"))
		r.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		r.text = text
		var plain: String = r.get_parsed_text()
		var base_fs: int = r.get_meta("_uip_fs")
		var base_ls: int = r.get_meta("_uip_ls")
		var fs: int = base_fs
		var min_fs: int = maxi(11, int(roundf(base_fs * 0.58)))
		while f and fs > min_fs:
			var ls: int = int(roundf(base_ls * float(fs) / float(base_fs)))
			var ms: Vector2 = f.get_multiline_string_size(plain, HORIZONTAL_ALIGNMENT_LEFT, sz.x, fs)
			var lc: int = maxi(1, int(roundf(ms.y / maxf(1.0, f.get_height(fs)))))
			if ms.x <= sz.x + 1.0 and ms.y + float(lc - 1) * float(ls) <= sz.y + 2.0:
				break
			fs -= 1
		r.add_theme_font_size_override("normal_font_size", fs)
		r.add_theme_constant_override("line_separation", int(roundf(base_ls * float(fs) / float(base_fs))))

func set_bar(id: String, i: int, frac: float) -> void:
	var b: NinePatchRect = get_node_or_null("Stage/%s_%d" % [id, i])
	if b:
		b.size.x = max(8.0, float(b.get_meta("full_width", b.size.x)) * clampf(frac, 0.0, 1.0))

func set_selected(id: String, index: int, count: int) -> void:
	for i in count:
		var a = get_node_or_null("Stage/%s_%d" % [id, i])
		var b = get_node_or_null("Stage/%s_%d_sel" % [id, i])
		if b: b.visible = i == index

func wire_press_feedback() -> void:
	## taps that have an "_art_" node darken it while held
	for n in $Stage.get_children():
		if n is Button and "_tap_" in n.name:
			var art = get_node_or_null("Stage/" + String(n.name).replace("_tap_", "_art_"))
			if art:
				art.pivot_offset = art.size / 2
				n.button_down.connect(func(): art.modulate = Color(0.78, 0.74, 0.7); art.scale = Vector2(0.97, 0.97))
				n.button_up.connect(func(): art.modulate = Color.WHITE; art.scale = Vector2.ONE)

func set_tap_state(id: String, i: int, state: String) -> void:
	## "normal" | "locked" | "selected" (taps with "states": true in the spec)
	var art = get_node_or_null("Stage/%s_art_%d" % [id, i])
	var sel = get_node_or_null("Stage/%s_sel_%d" % [id, i])
	var b = tap(id, i)
	if art:
		if not art.has_meta("normal_tex"):
			art.set_meta("normal_tex", art.texture)
		art.texture = load(art.get_meta("locked")) if state == "locked" and art.has_meta("locked") else art.get_meta("normal_tex")
	if sel:
		sel.visible = state == "selected"
	if b:
		b.disabled = state == "locked"

func tap(id: String, i: int = 0) -> Button:
	return get_node_or_null("Stage/%s_tap_%d" % [id, i])
'''

GRADE_GD = '''extends SceneTree
func _initialize():
	var a = OS.get_cmdline_user_args()
	var sc = load(a[0])
	if not sc:
		quit(1); return
	var inst = (sc as PackedScene).instantiate()
	root.add_child(inst)
	var bars = JSON.parse_string(a[2])
	for k in bars.keys():
		for i in bars[k].size():
			inst.set_bar(k, i, bars[k][i])
	for i in 8: await process_frame
	root.get_viewport().get_texture().get_image().save_png(a[1])
	quit()
'''


_REF_READ = {}


def _norm_txt(t):
    return re.sub(r"[^A-Z0-9/+%.]", "", (t or "").upper().replace("O", "0").replace("I", "1").replace("L", "1"))


def _slot_quality(refc, gotc, inst, dx, dy):
    """-> {"read": OCR of the render == reference text, "edge": F1 of letter edges (2 px tolerance), "q": both}"""
    x0, y0, x1, y1 = [int(v) for v in inst["ink"]]
    H, W = refc.shape[:2]
    p = 3
    x0, y0, x1, y1 = max(0, x0 - p), max(0, y0 - p), min(W, x1 + p), min(H, y1 + p)
    A = cv2.cvtColor(refc[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    yy0, xx0 = max(0, y0 + dy), max(0, x0 + dx)
    B = cv2.cvtColor(gotc[yy0:yy0 + (y1 - y0), xx0:xx0 + (x1 - x0)], cv2.COLOR_BGR2GRAY)
    if A.shape != B.shape or A.size == 0:
        return {"read": False, "edge": 0.0, "q": 0.0}
    ea, eb = cv2.Canny(A, 60, 160) > 0, cv2.Canny(B, 60, 160) > 0
    k = np.ones((3, 3), np.uint8)
    da, db = cv2.dilate(ea.astype(np.uint8), k) > 0, cv2.dilate(eb.astype(np.uint8), k) > 0
    prec = (eb & da).sum() / max(1, eb.sum())
    rec = (ea & db).sum() / max(1, ea.sum())
    f1 = 2 * prec * rec / max(1e-6, prec + rec)
    read = None
    if f1 < 0.9:      # doubtful only (OCR is slow): does the render read the same as the reference does?
        import difflib
        def rd(img, yy, xx):
            c = img[max(0, yy - 4):yy + (y1 - y0) + 4, max(0, xx - 6):xx + (x1 - x0) + 6]
            return _norm_txt("".join(l["text"] for l in detect.ocr_region(c, [0, 0, c.shape[1], c.shape[0]], scale=2.0, min_conf=0.2, engine="v6t")))
        key = (refc.shape, x0, y0, x1, y1, int(refc[y0:y1, x0:x1].sum()))
        if key not in _REF_READ:
            _REF_READ[key] = rd(refc, y0, x0)
        want = _REF_READ[key]
        if want:
            read = difflib.SequenceMatcher(None, want, rd(gotc, yy0, xx0)).ratio() >= 0.85
    q = f1 if read is None else (0.5 + 0.5 * f1 if read else 0.5 * f1)
    return {"read": read, "edge": round(float(f1), 3), "q": round(float(q), 3)}


def grade(spec, report, out, godot, project, reimport=True):
    """Render the generated scene (texts = what OCR read on the reference) and score it: whole screen and per slot.
    A slot under 0.75 needs a look; the rest does not. This is what keeps the eyeballing (and tokens) down."""
    rd = spec.get("res_dir", "res://ui").replace("res://", "")
    fd = spec.get("font_dir", "res://fonts").replace("res://", "")
    pr = project
    os.makedirs(os.path.join(pr, rd), exist_ok=True)
    os.makedirs(os.path.join(pr, fd), exist_ok=True)
    changed_files = []
    for sub, dst in (("ui", rd), ("fonts", fd)):
        for f in os.listdir(os.path.join(out, sub)) if reimport else []:   # unchanged files keep their import
            a_, b_ = os.path.join(out, sub, f), os.path.join(pr, dst, f)
            if os.path.exists(b_) and os.path.getsize(a_) == os.path.getsize(b_) and open(a_, "rb").read() == open(b_, "rb").read():
                continue          # same bytes: no copy, so Godot does not re-import it (import is most of grade time)
            shutil.copy(a_, b_)
            changed_files.append(f)
    name = spec["name"]
    shutil.copy(os.path.join(out, "%s_ref.gd" % name), os.path.join(pr, rd, "%s_ref.gd" % name))
    scn = os.path.join(pr, rd, "%s_ref.tscn" % name)
    shutil.copy(os.path.join(out, "%s_ref.tscn" % name), scn)
    open(os.path.join(pr, "_refgrade.gd"), "w", encoding="utf-8").write(GRADE_GD)
    env = dict(os.environ)
    if reimport and changed_files:   # only the scene changed on the self-correction pass: no new textures or fonts to import
        config.run_godot(["--path", pr, "--import", "--headless"], timeout=300, display=False)
    png = os.path.join(out, "render.png")
    # bars at the reference's own fill are unknown here: full = worst case visible difference is in the bar only
    bars = {b["id"]: [b.get("ref_frac", [0.6])[min(i, len(b.get("ref_frac", [0.6])) - 1)] for i in range(len(b["rects"]))] for b in spec.get("bars", [])}
    if os.path.exists(png):
        os.remove(png)                       # never grade a stale render from an earlier build
    r_ = config.run_godot(["--path", pr, "--rendering-driver", "opengl3", "--resolution", "%dx%d" % tuple(spec.get("size", [720, 1280])),
                           "--script", "res://_refgrade.gd", "--", "res://%s/%s_ref.tscn" % (rd, name), png, json.dumps(bars)], timeout=180)
    if not os.path.exists(png):
        open(os.path.join(out, "godot_error.log"), "wb").write((r_.stdout or b"") + b"\n" + (r_.stderr or b""))
    os.remove(os.path.join(pr, "_refgrade.gd"))
    if not os.path.exists(png):
        return {"error": "render failed"}
    from skimage.metrics import structural_similarity as ssim
    ref = cv2.imread(os.path.join(out, "ref.png"), cv2.IMREAD_GRAYSCALE)
    got = cv2.imread(png, cv2.IMREAD_GRAYSCALE)
    res = {"screen": round(float(ssim(ref, got)), 3), "slots": {}}
    refc = cv2.imread(os.path.join(out, "ref.png"))
    gotc = cv2.imread(png)
    def best_ssim(a, b, r, shift=4):
        x0, y0, x1, y1 = r
        A = a[y0:y1, x0:x1]
        best, bd, grid = -1, (0, 0), {}
        for dy in range(-shift, shift + 1):
            for dx in range(-shift, shift + 1):
                B = b[y0 + dy:y1 + dy, x0 + dx:x1 + dx]
                if B.shape == A.shape and min(A.shape) >= 7:
                    v = float(ssim(A, B, win_size=7))
                    grid[(dx, dy)] = v
                    if v > best:
                        best, bd = v, (dx, dy)
        # sub-pixel: parabola through the best shift and its neighbours, per axis (quarter-pixel steps)
        def para(m, c, p):
            den = m - 2 * c + p
            return 0.0 if den >= 0 else max(-0.5, min(0.5, 0.5 * (m - p) / den))
        sx = para(grid.get((bd[0] - 1, bd[1]), best), best, grid.get((bd[0] + 1, bd[1]), best))
        sy = para(grid.get((bd[0], bd[1] - 1), best), best, grid.get((bd[0], bd[1] + 1), best))
        best_ssim.sub = (round((bd[0] + sx) * 4) / 4.0, round((bd[1] + sy) * 4) / 4.0)
        return round(best, 3), bd
    Hh, Ww = ref.shape
    for sid, d in report["slots"].items():
        sc, cv = [], []
        for inst in d["inst"]:
            x0, y0, x1, y1 = inst["erase"]
            r = [max(4, x0 - 6), max(4, y0 - 6), min(Ww - 4, x1 + 6), min(Hh - 4, y1 + 6)]
            v_, (dx_, dy_) = best_ssim(ref, got, r)
            sc.append(v_)
            # where and in what colour the render differs: offset of the best match, fill colour ratio
            x0i, y0i, x1i, y1i = inst["ink"]
            A3 = refc[y0i:y1i, x0i:x1i].astype(np.float32)
            B3 = gotc[y0i + dy_:y1i + dy_, x0i + dx_:x1i + dx_].astype(np.float32)
            ratio = [1.0, 1.0, 1.0]
            if A3.shape == B3.shape and A3.size:
                la, lb = A3.mean(2), B3.mean(2)
                if inst["dark"]:
                    ma, mb = la < np.percentile(la, 30), lb < np.percentile(lb, 30)
                else:
                    ma, mb = la > np.percentile(la, 70), lb > np.percentile(lb, 70)
                if ma.any() and mb.any():
                    ca, cb = A3[ma].mean(0), B3[mb].mean(0)
                    ratio = [round(float(ca[2] / max(1, cb[2])), 3), round(float(ca[1] / max(1, cb[1])), 3), round(float(ca[0] / max(1, cb[0])), 3)]
            res.setdefault("fix", {}).setdefault(sid, []).append({"dx": dx_, "dy": dy_, "sub": best_ssim.sub, "colour_ratio": ratio})
            # letter weight: bright (fill) pixel count, reference vs render
            A, B = ref[y0:y1, x0:x1].astype(np.float32), got[y0:y1, x0:x1].astype(np.float32)
            if not inst["dark"]:
                thr = np.percentile(A, 70)
                cv.append(round(float((B > thr).sum()) / max(1.0, float((A > thr).sum())), 2))
        res["slots"][sid] = sc
        res.setdefault("coverage", {})[sid] = cv
        res.setdefault("quality", {})[sid] = [_slot_quality(refc, gotc, inst, f["dx"], f["dy"])
                                             for inst, f in zip(d["inst"], res["fix"][sid])]
    for sid, d in report.get("sentences", {}).items():
        sc, dd = [], []
        for ink in d["inks"]:
            r = [max(4, ink[0] - 8), max(4, ink[1] - 8), min(Ww - 4, ink[2] + 8), min(Hh - 4, ink[3] + 8)]
            v_, (dx_, dy_) = best_ssim(ref, got, r)
            sc.append(v_)
            dd.append((dx_, dy_))
        res["slots"]["sentence:" + sid] = sc
        res.setdefault("fix_sentences", {})[sid] = {"dx": int(round(np.median([a for a, b in dd]))), "dy": int(round(np.median([b for a, b in dd])))}
    for sid, d in report.get("sentences", {}).items():
        f = res["fix_sentences"][sid]
        res.setdefault("quality", {})["sentence:" + sid] = [_slot_quality(refc, gotc, {"ink": ink, "text": t}, f["dx"], f["dy"])
                                                           for ink, t in zip(d["inks"], d["lines"])]
    # what needs a human look: quality (text reads back + letter edges line up), not raw SSIM, which punishes small
    # dark text on textured panels ("Mastery Lv." looked right at SSIM 0.52)
    res.setdefault("quality", {})          # a screen with no live text (victory, title) has none
    res["look_at"] = [s for s, v in res["quality"].items() if v and min(q["q"] for q in v) < 0.7]
    # one picture to check (agents and phones): reference | render, look_at slots boxed red, half size
    try:
        A, B = refc.copy(), gotc.copy()
        for sid in res["look_at"]:
            boxes = [i["ink"] for i in report["slots"].get(sid, {}).get("inst", [])] if not sid.startswith("sentence:") \
                else report["sentences"][sid.split(":", 1)[1]]["inks"]
            for b in boxes:
                for im_ in (A, B):
                    cv2.rectangle(im_, (int(b[0]) - 4, int(b[1]) - 4), (int(b[2]) + 4, int(b[3]) + 4), (40, 40, 230), 2)
        cmp_ = np.hstack([A, np.full((A.shape[0], 8, 3), 255, np.uint8), B])
        cv2.imwrite(os.path.join(out, "compare.png"), cv2.resize(cmp_, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
    except Exception as e:
        res["compare_error"] = str(e)
    return res


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--out", required=True)
    ap.add_argument("--godot")
    ap.add_argument("--project")
    a = ap.parse_args()
    sp = json.load(open(a.spec, encoding="utf-8"))
    sp["ref"] = os.path.join(os.path.dirname(os.path.abspath(a.spec)), sp["ref"]) if not os.path.isabs(sp["ref"]) else sp["ref"]
    rep = build(sp, a.out, a.godot, a.project)
    print(json.dumps({k: rep.get(k) for k in ("glyph_font", "warnings", "grade")}, indent=1))
    for s, d in rep["slots"].items():
        print(s, [(i["text"], i["rect"]) for i in d["inst"]])
