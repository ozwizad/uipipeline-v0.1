"""Coordinate finding.

Sources, in order of trust:
  1. OCR (RapidOCR, offline)           -> text boxes + text
  2. Vision-model boxes (rough, +-15px) -> semantic elements (panel/button/icon...), from a JSON file
  3. snap_box()                         -> moves each side of a rough box onto the real edge
  4. find_repeats()                     -> finds every instance of a repeated element by template matching
"""
import os, sys, re, cv2
import numpy as np

_OCR = None


def restore_spaces(text):
    """RapidOCR often drops spaces in display fonts ('EMBERWARD'). Split long letter runs with a word-frequency model."""
    try:
        import wordninja
    except ImportError:
        return text
    import re

    def fix(m):
        run = m.group(0)
        parts = wordninja.split(run.lower())
        if len(parts) < 2 or any(len(p) < 2 and p not in "ai" for p in parts):
            return run
        out, i = [], 0
        for p in parts:  # re-apply the original casing
            out.append(run[i:i + len(p)])
            i += len(p)
        return " ".join(out)
    text = re.sub(r"[A-Za-z]{8,}", fix, text)
    text = re.sub(r"(?<=\w)&(?=\w)", " & ", text)
    text = re.sub(r"(?<=[:,])(?=[A-Za-z])", " ", text)
    text = re.sub(r"(?<=\d)(?=[A-Z][a-z])", " ", text)  # "x4Rations" -> "x4 Rations"
    text = re.sub(r"(?<=[A-Za-z]{3})(?=\d+[A-Za-z]{0,2}\b)", " ", text)  # "RATIONS18G" -> "RATIONS 18G" (Merchant)
    return re.sub(r"(?<=%)(?=[A-Za-z])", " ", text)


def _is_word(w):
    try:
        import wordninja
        return w.lower() in wordninja.DEFAULT_LANGUAGE_MODEL._wordcost
    except Exception:
        return False


def strip_icon_letter(r):
    """An icon right before a word is often read as a letter: lock icon + LOCK -> 'QLOCK'/'OLOCK'. If dropping the
    first character turns a non-word into a real word, drop it and move the box past the icon (Merchant lesson)."""
    t = r["text"]
    first = t.split(" ")[0]
    if len(first) >= 4 and first[0] in "QO0@&8D" and first.isupper() and not _is_word(first) and _is_word(first[1:]):
        x0, y0, x1, y1 = r["box"]
        cut = int(round((x1 - x0) * 1.0 / max(1, len(t))))
        r = dict(r, text=t[1:], box=[x0 + cut, y0, x1, y1], icon_left=[x0, y0, x0 + cut, y1])
    return r


OCR_BACKEND = os.environ.get("UIPIPE_OCR", "v3")   # build default: glyph cutting is tuned on v3
_ENGINES = {}


def _engine(kind=None):
    global OCR_BACKEND
    kind = kind or OCR_BACKEND
    if kind in _ENGINES:
        return _ENGINES[kind]
    keep, OCR_BACKEND = OCR_BACKEND, kind
    try:
        _ENGINES[kind] = _engine_make()
    finally:
        OCR_BACKEND = keep
    return _ENGINES[kind]


def _engine_make():
    """PP-OCRv6 small (onnxocr wheel ships the models; 29/30 known lines on Barracks+Map vs 26/30 for the old
    rapidocr PP-OCRv3 default). Falls back to rapidocr when onnxocr is missing. UIPIPE_OCR=v6t|v6s|v3."""
    if OCR_BACKEND in ("v6s", "v6t"):   # pure v6
        try:
            import logging
            import onnxruntime as _ort
            _ort.set_default_logger_severity(3)          # no CUDA warnings in agent output
            try:
                from loguru import logger as _lg
                _lg.remove()
                _lg.add(sys.stderr, level="WARNING")
            except Exception:
                pass
            from onnxocr.onnx_paddleocr import ONNXPaddleOcr
            e = ONNXPaddleOcr(use_angle_cls=False, ocr_model_size="small" if OCR_BACKEND == "v6s" else "tiny")
            def run(img):
                r = e.ocr(img, cls=False)
                return [(pts, t, c) for pts, (t, c) in (r[0] or [])]
            return run
        except ImportError:
            pass
    from rapidocr_onnxruntime import RapidOCR
    e = RapidOCR()
    v3 = lambda img: e(img)[0]
    if OCR_BACKEND != "hybrid":
        return v3
    _engine("v6s" if False else "v6t")                 # same quiet-logging setup
    import onnxocr.onnx_paddleocr as _op
    e6 = _op.ONNXPaddleOcr(use_angle_cls=False, ocr_model_size="small")
    def box(pts):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]
    def ov(a, b):
        ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
        return ix * iy / float(max(1, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))))
    def run(img):
        """hybrid: v3 boxes (downstream glyph cutting is tuned on them) + v6 reading where both see the line,
        and v6-only lines added (v6 finds small digits like the Barracks '8')"""
        a = list(v3(img) or [])
        b = [(pts, t, c) for pts, (t, c) in ((e6.ocr(img, cls=False) or [[]])[0] or [])]
        out = []
        for pts, t, c in a:
            m = max(b, key=lambda q: ov(box(pts), box(q[0])), default=None)
            # v6 reading replaces v3 only when v3 is unsure (< 0.8): swapping confident v3 texts changed which
            # glyphs were cut for other slots and cost the Map title 0.60 -> 0.32
            src = "v3"
            if m is not None and ov(box(pts), box(m[0])) > 0.6 and float(c) < 0.8 and float(m[2]) > float(c):
                t, c, src = m[1], float(m[2]), "v6"
            out.append((pts, t, c, src))
        for q in b:
            if all(ov(box(q[0]), box(p_[0])) < 0.3 for p_ in a):
                out.append(q + ("v6",))
        return out
    return run


LEXICON = []          # the game's own strings (profile "lexicon"): OCR readings snap to them


def snap_lexicon(t):
    """'EMBERWARD' / 'Ember Ward' / 'EMBER WAPD' -> the game's spelling, in the case the screen shows.
    Only close matches (>= 0.85) of 4+ letters; numbers are left to fix_numeric."""
    if not LEXICON or len(re.sub(r"[^A-Za-z]", "", t)) < 4:
        return t
    import difflib
    key = re.sub(r"\s+", " ", t.strip().lower())
    best, bv = None, 0.0
    for w in LEXICON:
        if abs(len(w) - len(key)) > 2:     # misreads change letters, not words ("IRON RESOLVE" is not "IRONCLAD...")
            continue
        v = difflib.SequenceMatcher(None, key, w.lower()).ratio()
        if v > bv:
            best, bv = w, v
    if bv < 0.85 or best.lower() == key or re.findall(r"\d+", best) != re.findall(r"\d+", t):
        return t          # no match, only case differs, or the numbers differ (numbers are live values: keep)
    letters = [c for c in t if c.isalpha()]
    upper = letters and sum(c.isupper() for c in letters) > 0.8 * len(letters)
    return best.upper() if upper else best


def set_profile_lexicon(path):
    global LEXICON
    LEXICON = [l.strip() for l in open(path, encoding="utf-8") if l.strip()] if path and os.path.exists(path) else []


_NUMFIX = {"L": "1", "I": "1", "l": "1", "|": "1", "O": "0", "o": "0", "S": "5", "B": "8", "Z": "2"}


def fix_numeric(t):
    """inside a number token, letters OCR mistakes for digits become digits: 'L/.2' -> '1/2', '1O0' -> '100'.
    Only tokens with a digit and no two letters in a row ('LV.2' stays)."""
    out = []
    for tok in t.split(" "):
        if re.search(r"\d", tok) and not re.search(r"[A-Za-z]{2}", tok):
            tok = "".join(_NUMFIX.get(c, c) for c in tok)
            tok = re.sub(r"/\.|\./", "/", tok)
        out.append(tok)
    return " ".join(out)


_OCR_CACHE = {}


def ocr_boxes(img_bgr, min_conf=0.5, engine=None):
    """cached per image content + engine (the auto-bold pass and the grade re-read the same pixels)"""
    import hashlib, copy
    key = (hashlib.md5(img_bgr.tobytes()).hexdigest(), img_bgr.shape, min_conf, engine or OCR_BACKEND, len(LEXICON))
    if key not in _OCR_CACHE:
        _OCR_CACHE[key] = _ocr_boxes(img_bgr, min_conf, engine)
    return copy.deepcopy(_OCR_CACHE[key])


def _ocr_boxes(img_bgr, min_conf=0.5, engine=None):
    """Returns [{'box':[x0,y0,x1,y1],'text':str,'conf':float}] sorted top->bottom."""
    out = _engine(engine)(img_bgr)
    res = []
    for item in out or []:
        pts, text, conf = item[:3]
        src = item[3] if len(item) > 3 else OCR_BACKEND
        if float(conf) < min_conf:
            continue
        xs = [int(p[0]) for p in pts]
        ys = [int(p[1]) for p in pts]
        if os.environ.get('UIPIPE_KEEP_CJK') is None and any(ord(ch) > 127 for ch in text):      # the game is English only: CJK hits are art, not text
            continue
        res.append(strip_icon_letter({"box": [min(xs), min(ys), max(xs), max(ys)], "text": snap_lexicon(restore_spaces(text) if os.environ.get("UIPIPE_NO_NUMFIX") else fix_numeric(restore_spaces(text))), "conf": round(float(conf), 2), "src": src}))
    return sorted(res, key=lambda r: (r["box"][1], r["box"][0]))


def ocr_region(img_bgr, box, scale=2.5, min_conf=0.4, engine=None):
    """OCR a small region upscaled: small outlined labels (map nodes, badges) that full-screen OCR misses."""
    H, W = img_bgr.shape[:2]
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(W, box[2]), min(H, box[3])
    crop = cv2.resize(img_bgr[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    res = ocr_boxes(crop, min_conf, engine)
    for r in res:
        b = r["box"]
        r["box"] = [int(x0 + b[0] / scale), int(y0 + b[1] / scale), int(round(x0 + b[2] / scale)), int(round(y0 + b[3] / scale))]
    return res


def _edge_maps(img_bgr):
    g = cv2.GaussianBlur(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    return gx, gy


def snap_box(img_bgr, box, radius=14, _maps=None):
    """Move each side of a rough box to the strongest straight edge within +-radius px.
    A side is only moved when its edge is clearly stronger than its neighbours."""
    gx, gy = _maps or _edge_maps(img_bgr)
    H, W = gx.shape
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0

    def best(profile_fn, centre, lo, hi):
        cands = list(range(max(lo, centre - radius), min(hi, centre + radius + 1)))
        sc = np.array([profile_fn(c) for c in cands], np.float32)
        sc = sc * (1 - 0.012 * np.abs(np.array(cands) - centre))  # slight bias to the original
        k = int(sc.argmax())
        if sc[k] < 1.35 * np.median(sc):
            return centre
        return cands[k]

    ya, yb = y0 + int(0.15 * h), y1 - int(0.15 * h)
    xa, xb = x0 + int(0.15 * w), x1 - int(0.15 * w)

    def col(c):  # vertical edge response at column c
        return gx[ya:yb, max(0, c - 1):c + 2].max(1).mean()

    def row(r):
        return gy[max(0, r - 1):r + 2, xa:xb].max(0).mean()

    nx0 = best(col, x0, 0, W - 1)
    nx1 = best(col, x1, 0, W - 1)
    ny0 = best(row, y0, 0, H - 1)
    ny1 = best(row, y1, 0, H - 1)
    return [nx0, ny0, nx1, ny1]


def find_repeats(img_bgr, box, ring=18, max_dist=0.12, min_sep=0.6, region=None):
    """Find all instances of the element in `box`. Matching uses only the frame ring of the exemplar, on edge
    magnitude (not colours), so different contents (an axe vs a potion), glows and lighting do not matter.
    The cut-off is the biggest drop in match score (instances score ~0.97+, look-alikes ~0.75-0.9).
    Returns boxes (with 1-score as distance) including the exemplar, inside `region` if given.
    Lesson (Merchant screen): colour SQDIFF matching found 1 of 12 merge slots; edge-ring matching finds 12/12."""
    x0, y0, x1, y1 = [int(v) for v in box]
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mag = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    mag = cv2.GaussianBlur(np.minimum(mag, 255), (5, 5), 0)
    tpl = mag[y0:y1, x0:x1]
    h, w = tpl.shape[:2]
    rg = max(4, min(ring, h // 4, w // 4, 10))
    m = np.zeros((h, w), np.float32)
    m[:rg] = 1
    m[-rg:] = 1
    m[:, :rg] = 1
    m[:, -rg:] = 1
    res = np.nan_to_num(cv2.matchTemplate(mag, tpl, cv2.TM_CCORR_NORMED, mask=m), nan=0.0, posinf=0.0)
    if region is not None:
        rx0, ry0, rx1, ry1 = [int(v) for v in region]
        keep = np.zeros_like(res)
        keep[max(0, ry0):max(0, ry1 - h + 1), max(0, rx0):max(0, rx1 - w + 1)] = 1
        res = res * keep
    cand = []
    r = res.copy()
    for _ in range(60):
        _, mx, _, loc = cv2.minMaxLoc(r)
        if mx < 0.6:
            break
        px, py = loc
        cand.append((float(mx), px, py))
        sx, sy = int(w * min_sep), int(h * min_sep)
        r[max(0, py - sy):py + sy, max(0, px - sx):px + sx] = 0
    if not cand:
        return [[x0, y0, x1, y1, 0.0]]
    sc = [c[0] for c in cand]
    cut = 0.94
    gaps = [(sc[i] - sc[i + 1], i) for i in range(len(sc) - 1) if sc[i] >= 0.85]
    if gaps:
        gmax, gi = max(gaps)
        if gmax >= 0.03:
            cut = min(cut, sc[gi] - 1e-6)
    cut = max(cut, 1.0 - max_dist * 4) if max_dist < 0.12 else cut  # a strict caller stays strict
    out = [[px, py, px + w, py + h, round(1 - v, 3)] for v, px, py in cand if v >= cut]
    out.sort(key=lambda b: (b[1] // max(1, h // 2), b[0]))
    return out


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    ia = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ia
    return ia / ua if ua else 0.0


VLM_PROMPT = """You are a game-UI analyst. The image is a 9:16 mobile game screen mockup.
Return ONLY JSON (no prose) listing every UI element that must be rebuilt in the engine:
{"elements":[{"id":"snake_case","type":"panel|plate|button|icon|image|bar",
 "box":[x0,y0,x1,y1],            // pixels in THIS image, outer edge of the element including its border
 "role":"title|name|desc|button|stat|...", "text":"exact text if any",
 "repeat":"find"|null,            // "find" if the same frame appears several times (cards, rows)
 "children":[...]}]}              // elements fully inside a panel (icons, buttons)
Rules: boxes must hug the visible border (+-5px). Do not list the background art.
List ONE exemplar of repeated elements and set "repeat":"find"."""


def find_circles(img_bgr, region, radius=(30, 48), min_dist=None, p2=35):
    """Round medallions (map nodes, badges) by Hough transform inside `region`. Returns [(cx, cy, r)] top->bottom."""
    x0, y0, x1, y1 = region
    g = cv2.GaussianBlur(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (0, 0), 2)[y0:y1, x0:x1]
    c = cv2.HoughCircles(g, cv2.HOUGH_GRADIENT, dp=1.2, minDist=min_dist or int(radius[0] * 2.2),
                         param1=100, param2=p2, minRadius=radius[0], maxRadius=radius[1])
    if c is None:
        return []
    out = [(int(x) + x0, int(y) + y0, float(r)) for x, y, r in c[0]]
    return sorted(out, key=lambda t: (t[1] // 40, t[0]))


def refine_frame(img_bgr, box, radius=8, keep=0.45):
    """Tighten a rough button/plate box onto its drawn frame. For each side, look at the edge response along
    that side within +-radius px and take the OUTERMOST strong edge (frames have an outer bevel line; the rough
    box from a vision model usually sits a few px inside it). Sides with no clear edge are left alone."""
    g = cv2.GaussianBlur(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    H, W = g.shape
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    ya, yb = y0 + int(0.25 * h), y1 - int(0.25 * h)
    xa, xb = x0 + int(0.2 * w), x1 - int(0.2 * w)
    out = list(box)
    for side, c, direction in (("l", x0, -1), ("r", x1, 1), ("t", y0, -1), ("b", y1, 1)):
        cands = [c + d for d in range(-radius, radius + 1) if 0 < c + d < (W if side in "lr" else H) - 1]
        if side in "lr":
            prof = np.array([gx[ya:yb, v].mean() for v in cands])
        else:
            prof = np.array([gy[v, xa:xb].mean() for v in cands])
        if prof.max() < 1.6 * np.median(prof):
            continue
        strong = [v for v, p in zip(cands, prof) if p >= keep * prof.max()]
        # outermost strong edge = the frame's outer line
        out[{"l": 0, "t": 1, "r": 2, "b": 3}[side]] = min(strong) if direction < 0 else max(strong) + 1
    return out


def find_paths(img_bgr, nodes, max_link=2.1, min_frac=0.55):
    """Connections drawn between map nodes. nodes = [(cx, cy, R)]. Drawn paths (rope, planks, dotted trails)
    are more textured than the paper around them, so a texture map (local std-dev) is sampled along each
    candidate segment and at both sides of it; the centre must beat both sides along most of the length.
    Returns [(i, j, width_px, fraction)]."""
    if len(nodes) < 2:
        return []
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mu = cv2.blur(g, (7, 7))
    T = np.sqrt(np.maximum(cv2.blur(g * g, (7, 7)) - mu * mu, 0))
    T = cv2.GaussianBlur(T, (0, 0), 2)
    H, W = T.shape
    P = np.array([(x, y) for x, y, _ in nodes], np.float32)
    D = np.linalg.norm(P[:, None] - P[None], axis=2)
    nn = np.sort(D, axis=1)[:, 1]
    lim = max_link * float(np.median(nn))

    def at(p):
        x, y = int(round(p[0])), int(round(p[1]))
        return T[min(max(y, 0), H - 1), min(max(x, 0), W - 1)]

    def inside_node(p):
        return any(np.hypot(p[0] - x, p[1] - y) < r * 1.1 for x, y, r in nodes)

    out = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if D[i, j] > lim:
                continue
            a, b = P[i], P[j]
            d = (b - a) / D[i, j]
            nrm = np.array([-d[1], d[0]])
            # a link never runs through a third node (A-B-C in a row is A-B + B-C)
            through = False
            for k_, (x, y, r) in enumerate(nodes):
                if k_ in (i, j):
                    continue
                v = np.array([x, y]) - a
                t_ = float(v @ d)
                if 0 < t_ < D[i, j] and abs(float(v @ nrm)) < r:
                    through = True
            if through:
                continue
            ts = np.linspace(nodes[i][2] * 1.15, D[i, j] - nodes[j][2] * 1.15, 30)
            if ts[-1] <= ts[0]:
                continue
            hits = n = 0
            widths = []
            for t in ts:
                c = a + d * t
                if inside_node(c):
                    continue
                n += 1
                ctr = at(c)
                sides = [at(c + nrm * o) for o in (22, -22) if not inside_node(c + nrm * o)]
                if sides and ctr > 1.22 * max(sides) and ctr > 6:
                    hits += 1
                    prof = [at(c + nrm * o) for o in range(-14, 15, 2)]
                    widths.append(2 * sum(1 for v in prof if v > 0.6 * ctr))
            if n >= 8 and hits / n >= min_frac:
                out.append((i, j, float(np.median(widths)) if widths else 16.0, round(hits / n, 2)))
    return out


def path_texture(img_bgr, a, b, width, length=96):
    """Straighten a piece of a drawn path into a horizontal strip (for a tiled Line2D texture)."""
    a, b = np.array(a, np.float32), np.array(b, np.float32)
    L = float(np.linalg.norm(b - a))
    d = (b - a) / L
    nrm = np.array([-d[1], d[0]], np.float32)
    mid = (a + b) / 2
    length = int(min(length, L * 0.5))
    w = int(round(width + 6))
    src = np.float32([mid - d * length / 2 - nrm * w / 2, mid + d * length / 2 - nrm * w / 2, mid - d * length / 2 + nrm * w / 2])
    dst = np.float32([[0, 0], [length, 0], [0, w]])
    M = cv2.getAffineTransform(src, dst)
    strip = cv2.warpAffine(img_bgr, M, (length, w), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    # seamless tiling: cross-fade the ends
    f = max(4, length // 6)
    s = strip.astype(np.float32)
    for k in range(f):
        t = k / f
        s[:, k] = s[:, k] * t + s[:, length - f + k] * (1 - t)
    s = s[:, :length - f]
    # soft alpha across the width (the paper beside the path should not be painted)
    yy = np.abs(np.arange(w) - (w - 1) / 2)[:, None]
    alpha = np.clip((w / 2 - yy) / 3.0, 0, 1) * np.ones((1, s.shape[1]))
    return np.dstack([s.astype(np.uint8), (alpha * 255).astype(np.uint8)])
