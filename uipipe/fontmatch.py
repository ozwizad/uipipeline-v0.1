"""Pick the TTF (and size, weight, colour, line pitch) that best matches running text on a reference.

Used for "sentence" slots (speech bubbles, descriptions): text the game writes freely, so the reference's own
letters cannot be used - but the font must still look like the reference. Before this the TTF was chosen by hand
and went wrong (Barracks bubble: right family, wrong weight, theme outline). Barracks lesson, 2026-12-09.

Score per candidate = shape overlap (IoU of the rendered line vs the reference line, both cropped to ink and set to
the same height) x width agreement x stroke-weight agreement. Every line of the box votes.
"""
import glob, os, json, numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont

from . import config
DIRS = config.font_dirs()


def candidates(dirs=DIRS, skip=("Italic", "Mono", "PressStart", "Silkscreen", "VT323", "Bangers", "Creepster",
                                "Orbitron", "Bungee", "Comic", "Anonymous", "Cherry", "Titan", "Lilita", "Sniglet",
                                "Fredoka", "Baloo", "Chakra")):
    out = []
    for d in dirs:
        for f in glob.glob(os.path.join(d, "**", "*.ttf"), recursive=True) + glob.glob(os.path.join(d, "**", "*.otf"), recursive=True):
            if any(s in os.path.basename(f) for s in skip):
                continue
            if "[" in os.path.basename(f):          # variable font: a few weights of it
                try:
                    ft = ImageFont.truetype(f, 20)
                    axes = ft.get_variation_axes()
                    wa = [a for a in axes if a.get("name") in (b"Weight", "Weight")]
                    if wa:
                        lo, hi = wa[0]["minimum"], wa[0]["maximum"]
                        for w in (400, 500, 600, 700, 800):
                            if lo <= w <= hi:
                                out.append("%s@%d" % (f, w))
                        continue
                except Exception:
                    pass
            out.append(f)
    return sorted(set(out))


def load_font(spec, size):
    """'path.ttf' or 'path[wght].ttf@600' -> ImageFont"""
    path, _, w = spec.partition("@")
    f = ImageFont.truetype(path, size)
    if w:
        axes = f.get_variation_axes()
        vals = [int(w) if a.get("name") in (b"Weight", "Weight") else a.get("default", a["minimum"]) for a in axes]
        f.set_variation_by_axes(vals)
    return f


def ref_mask(img, box, colour_rgb, dark):
    x0, y0, x1, y1 = box
    c = img[y0:y1, x0:x1].astype(np.float32)
    col = np.array(colour_rgb[::-1], np.float32) * 255
    d = np.linalg.norm(c - col, axis=2)
    bg = np.median(np.concatenate([c[:2].reshape(-1, 3), c[-2:].reshape(-1, 3)]), 0)
    dbg = np.linalg.norm(c - bg, axis=2)
    m = (d < dbg).astype(np.uint8)          # closer to the text colour than to the panel
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    # tight line spacing: the OCR box also holds the descenders of the line above / ascenders of the line below.
    # Keep only ink components whose vertical centre lies inside the box's middle band.
    n, l, st, _ = cv2.connectedComponentsWithStats(m, 8)
    H = m.shape[0]
    keep = np.zeros(n, bool)
    for k in range(1, n):
        cy = st[k][1] + st[k][3] / 2.0
        keep[k] = 0.2 * H <= cy <= 0.8 * H
    m = keep[l].astype(np.uint8)
    ys, xs = np.nonzero(m)
    if len(ys) == 0:
        return None, None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32), [x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1]


def render_mask(ttf, text, size=100):
    try:
        f = load_font(ttf, size)
    except Exception:
        return None
    l, t, r, b = f.getbbox(text)
    if r - l <= 0 or b - t <= 0:
        return None
    im = Image.new("L", (r - l + 20, b - t + 20), 0)
    ImageDraw.Draw(im).text((10 - l, 10 - t), text, font=f, fill=255)
    a = (np.array(im) > 110).astype(np.uint8)
    ys, xs = np.nonzero(a)
    if len(ys) == 0:
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)


def _stroke(m):
    """mean stroke width ~ 2*area / perimeter"""
    m8 = (m > 0.5).astype(np.uint8)
    per = cv2.Canny(m8 * 255, 50, 150).sum() / 255.0
    return 2.0 * m8.sum() / max(1.0, per)


def _words(m, n):
    """split a line mask into n words at the n-1 widest empty column runs"""
    if n <= 1:
        return [m]
    proj = (m.sum(0) > 0)
    runs, x = [], 0
    while x < len(proj):
        if not proj[x]:
            s0 = x
            while x < len(proj) and not proj[x]:
                x += 1
            runs.append((x - s0, s0, x))
        else:
            x += 1
    runs = sorted(sorted(runs, reverse=True)[:n - 1], key=lambda r: r[1])
    if len(runs) < n - 1:
        return None
    cuts = [0] + [r[1] for r in runs], [r[2] for r in runs] + [m.shape[1]]
    out = []
    for a_, b_ in zip(cuts[0], cuts[1]):
        w = m[:, a_:b_] if a_ == 0 else m[:, runs[len(out) - 1][2]:b_] if False else m[:, a_:b_]
        ys, xs = np.nonzero(w)
        if len(xs) == 0:
            return None
        out.append(w[:, xs.min():xs.max() + 1])
    return out


def _ncc(a, b):
    a = cv2.GaussianBlur(a, (0, 0), 0.8)
    b = cv2.GaussianBlur(b, (0, 0), 0.8)
    a = a - a.mean()
    b = b - b.mean()
    return float((a * b).sum() / max(1e-6, np.sqrt((a * a).sum() * (b * b).sum())))


def _hog(a):
    """gradient orientation histogram in 4x2 cells - catches serifs, flares and blackletter shapes that
    blurred overlap misses"""
    nx = max(2, min(12, int(round(2 * a.shape[1] / float(max(1, a.shape[0]))))))
    a = cv2.resize(a.astype(np.float32), (16 * nx, 32), interpolation=cv2.INTER_AREA)
    gx, gy = cv2.Sobel(a, cv2.CV_32F, 1, 0), cv2.Sobel(a, cv2.CV_32F, 0, 1)
    mag, ang = cv2.cartToPolar(gx, gy)
    b = (ang % np.pi) / np.pi * 8
    out = []
    for cy in range(2):
        for cx in range(nx):
            sl = (slice(cy * 16, cy * 16 + 16), slice(cx * 16, cx * 16 + 16))
            out.append(np.bincount(np.minimum(7, b[sl].astype(int)).ravel(), mag[sl].ravel(), 8))
    v = np.concatenate(out)
    return v / (np.linalg.norm(v) + 1e-6)


def score(ref, cand, text):
    """word by word: each candidate word is stretched onto the reference word (shape only), widths and stroke
    weight are compared separately - a whole-line overlap is dominated by small width drifts."""
    h = ref.shape[0]
    k = h / float(cand.shape[0])
    words = text.split()
    rw, cw = _words(ref, len(words)), _words(cand, len(words))
    if not rw or not cw or len(rw) != len(cw):
        rw, cw = [ref], [cand]
    sims, wrs = [], []
    for r_, c_ in zip(rw, cw):
        if r_.shape[1] < 3 or c_.shape[1] < 3:
            continue
        c2 = cv2.resize(c_, (r_.shape[1], r_.shape[0]), interpolation=cv2.INTER_AREA)
        sims.append(_ncc(r_, c2) * float(np.dot(_hog(r_), _hog(c2))) ** 2)
        wrs.append(c_.shape[1] * k / float(r_.shape[1]))
    if not sims:
        return 0.0, k, 1.0, 1.0
    c_full = cv2.resize(cand, (max(1, int(round(cand.shape[1] * k))), h), interpolation=cv2.INTER_AREA)
    sr = _stroke(c_full) / max(0.5, _stroke(ref))
    wr = float(np.exp(np.mean(np.log(wrs))))
    sim = max(0.0, float(np.mean(sims)))
    return sim * np.exp(-2.0 * abs(np.log(wr))) * np.exp(-1.5 * abs(np.log(sr))), k, wr, sr


_MEMO = {}


def _score_one(args):
    ttf, refs = args
    tot, ks = 0.0, []
    for m, t in refs:
        cm = render_mask(ttf, t)
        if cm is None:
            return None
        s, k, wr, sr = score(m, cm, t)
        tot += s
        ks.append(k)
    return {"ttf": ttf, "score": round(float(tot / len(refs)), 4), "size": int(round(100 * float(np.median(ks))))}


def match(img, lines, colour_rgb, dark=False, pool=None, top=5, refine=True):
    import hashlib
    key = (hashlib.md5(img.tobytes()).hexdigest(), json.dumps(lines, sort_keys=True, default=str), tuple(colour_rgb), dark,
           tuple(pool or ()), top, refine)
    if key not in _MEMO:                      # build() runs again for the auto-bold pass: same answer
        _MEMO[key] = _match(img, lines, colour_rgb, dark, pool, top, refine)
    return _MEMO[key]


def _match(img, lines, colour_rgb, dark=False, pool=None, top=5, refine=True):
    """lines: [{"box": [x0,y0,x1,y1], "text": str}] of one text block. -> ranked list of dicts."""
    refs = []
    for ln in lines:
        m, ink = ref_mask(img, ln["box"], colour_rgb, dark)
        if m is not None and len(ln["text"].strip()) >= 3:
            refs.append((m, ink, ln["text"].strip()))
    if not refs:
        return []
    jobs = [(ttf, [(m, t) for m, ink, t in refs]) for ttf in (pool or candidates())]
    if len(jobs) > 8:
        import multiprocessing as mp
        nw = min(8, os.cpu_count() or 2)
        if "fork" in mp.get_all_start_methods():
            with mp.get_context("fork").Pool(nw) as P:
                res = [r for r in P.map(_score_one, jobs, chunksize=8) if r]
        else:
            import concurrent.futures as cf
            with cf.ThreadPoolExecutor(nw) as P:
                res = [r for r in P.map(_score_one, jobs) if r]
    else:
        res = [r for r in map(_score_one, jobs) if r]
    res.sort(key=lambda r: -r["score"])
    seen, uniq = set(), []
    for r in res:                                   # same file found in two dirs
        key = os.path.basename(r["ttf"])
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    res = uniq
    if refine and res and "@" in res[0]["ttf"]:     # variable winner: fine weight search
        path, _, w0 = res[0]["ttf"].partition("@")
        best = res[0]
        for w in range(int(w0) - 75, int(w0) + 76, 25):
            if w == int(w0):
                continue
            r = _match(img, lines, colour_rgb, dark, pool=["%s@%d" % (path, w)], top=1, refine=False)
            if r and r[0]["score"] > best["score"]:
                best = r[0]
        res[0] = best
    return res[:top]

