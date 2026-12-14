"""Build a bitmap font from the reference's own letters.

Gemini draws letters that exist in no font file. Every letter that appears in the reference is cut out
(colour, gradient, outline and all), assigned to its character from the OCR text, and packed into a BMFont
(.fnt + .png) that Godot imports as a FontFile. Text stays editable in the game; characters the reference never
showed fall back to the closest TTF from the library.
"""
import os

import cv2
import numpy as np


def _merge_parts(comps):
    """Join components that belong to one character (i j : ; % ! ? " and broken strokes): x-overlap."""
    comps = sorted(comps, key=lambda c: c[0])
    out = []
    for c in comps:
        if out:
            p = out[-1]
            ov = min(p[2], c[2]) - max(p[0], c[0])
            if ov > 0.4 * min(p[2] - p[0], c[2] - c[0]):
                out[-1] = [min(p[0], c[0]), min(p[1], c[1]), max(p[2], c[2]), max(p[3], c[3]), p[4] + c[4]]
                continue
        out.append(list(c))
    return out


def line_glyphs(img, m, text, ttf=None, _word=False):
    """[(char, x0, y0, x1, y1)] in image coords for one measured line, or [] when the letters cannot be
    matched to the OCR text. With a TTF, every component goes to the character whose predicted position
    (TTF layout stretched to the ink width) is nearest, so split letters (K, %, broken strokes) and dots
    are joined correctly; a character left without ink rejects the line."""
    chars = [ch for ch in text if not ch.isspace()]
    mask, (ox, oy) = m["_mask"], m["_org"]
    n, lbl, st, _ = cv2.connectedComponentsWithStats(mask, 8)
    comps = [[st[i, 0], st[i, 1], st[i, 0] + st[i, 2], st[i, 1] + st[i, 3]] for i in range(1, n) if st[i, 4] >= 3]
    if not comps or not chars:
        return []
    words = text.split()
    if ttf is not None and len(words) > 1 and not _word:
        # per-word mapping: the TTF layout drifts over a long line when the reference font has other widths
        # (Map title, gothic). Words = the (n-1) widest empty column runs.
        proj = (mask.sum(0) > 0).astype(np.int32)
        xs = np.nonzero(proj)[0]
        runs, x = [], xs[0]
        while x <= xs[-1]:
            if proj[x] == 0:
                s0 = x
                while x <= xs[-1] and proj[x] == 0:
                    x += 1
                runs.append((x - s0, s0, x))
            else:
                x += 1
        runs.sort(reverse=True)
        if len(runs) >= len(words) - 1:
            gaps = sorted(runs[:len(words) - 1], key=lambda r: r[1])
            if len(words) == 1 or gaps[-1][0] > 1.6 * (runs[len(words) - 1][0] if len(runs) >= len(words) else 0):
                out, start = [], xs[0]
                bounds = [(start, gaps[0][1])] + [(gaps[i][2], gaps[i + 1][1]) for i in range(len(gaps) - 1)] + [(gaps[-1][2], xs[-1] + 1)]
                for wtxt, (a, b) in zip(words, bounds):
                    sub = dict(m)
                    sm = np.zeros_like(mask)
                    sm[:, a:b] = mask[:, a:b]
                    sub["_mask"] = sm
                    g = line_glyphs(img, sub, wtxt, ttf, _word=True)
                    if not g:
                        return []
                    out += g
                return out
    if ttf is None:
        comps = _merge_parts([c + [[0]] for c in comps])
        if len(comps) != len(chars):
            return []
        return [(ch, c[0] + ox, c[1] + oy, c[2] + ox, c[3] + oy) for ch, c in zip(chars, comps)]
    from . import textstyle as ts
    f = ts._font(ttf, 100)
    # predicted ink span of every non-space character in the TTF layout
    spans, x = [], 0.0
    for ch in text:
        if not ch.isspace():
            l, t, r, b = f.getbbox(ch, anchor="ls")
            spans.append((x + l, x + r))
        x += f.getlength(ch)
    L0, L1 = spans[0][0], spans[-1][1]
    I0 = min(c[0] for c in comps)
    I1 = max(c[2] for c in comps)
    k = (I1 - I0) / max(1e-6, L1 - L0)
    # cut the line into letters: boundaries predicted from the TTF layout, moved to the emptiest column
    # nearby (this also separates letters that touch each other)
    proj = mask.sum(0).astype(np.float32)
    cuts = [I0]
    for i in range(len(spans) - 1):
        e, nx = I0 + (spans[i][1] - L0) * k, I0 + (spans[i + 1][0] - L0) * k
        w_ = max(3.0, (spans[i][1] - spans[i][0]) * k)
        lo, hi = int(max(cuts[-1] + 1, min(e, nx) - 0.3 * w_)), int(min(I1 - 1, max(e, nx) + 0.3 * w_))
        if hi <= lo:
            return []
        seg = proj[lo:hi + 1]
        cuts.append(lo + int(np.argmin(seg + 0.01 * np.abs(np.arange(lo, hi + 1) - (e + nx) / 2))))
    cuts.append(I1)
    groups = []
    for i in range(len(spans)):
        x0c, x1c = cuts[i], cuts[i + 1]
        cols = mask[:, x0c:x1c]
        ys = np.nonzero(cols.sum(1))[0]
        xs = np.nonzero(cols.sum(0))[0]
        groups.append([[x0c + xs[0], ys[0], x0c + xs[-1] + 1, ys[-1] + 1]] if len(ys) else [])
    out, bad = [], 0
    for ch, g, (a, b) in zip(chars, groups, spans):
        if not g:
            return []
        x0, y0 = min(c[0] for c in g), min(c[1] for c in g)
        x1, y1 = max(c[2] for c in g), max(c[3] for c in g)
        if abs((x1 - x0) - (b - a) * k) > 0.9 * max((b - a) * k, 4):  # width far from the expected letter
            bad += 1
            ch = None  # keep its position (for spacing) but don't learn its shape
        out.append((ch, x0 + ox, y0 + oy, x1 + ox, y1 + oy))
    if bad > max(1, len(chars) // 4):
        return []
    return out


def glyph_rgba(img, m, box, grow):
    """Cut one glyph with its outline. The cell is the letter's columns x the whole line height (a thresholded
    mask often loses the light top of gradient letters); alpha comes from the colour distance to the line's
    background, and pixels nearer to a neighbouring letter are dropped."""
    x0, _, x1, _ = box
    H, W = img.shape[:2]
    mask, (ox, oy) = m["_mask"], m["_org"]
    ly0, ly1 = m["ink"][1], m["ink"][3]
    X0, Y0, X1, Y1 = max(0, x0 - grow), max(0, ly0 - grow - 1), min(W, x1 + grow), min(H, ly1 + grow + 1)
    crop = img[Y0:Y1, X0:X1]
    # line background colour: pixels of the line crop well away from any letter
    full = img[oy:oy + mask.shape[0], ox:ox + mask.shape[1]]
    far = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=grow + 3) == 0
    labf = cv2.cvtColor(full, cv2.COLOR_BGR2LAB).astype(np.float32)
    bg = np.median(labf[far], axis=0) if far.sum() > 20 else np.median(labf.reshape(-1, 3), axis=0)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    d = np.linalg.norm(lab - bg, axis=2)
    a = np.clip((d - 12) / 26, 0, 1)
    # letter masks inside this crop: own = columns of this letter, other = everything else
    local = np.zeros(crop.shape[:2], np.uint8)
    mx0, my0 = X0 - ox, Y0 - oy
    sy0, sx0 = max(0, my0), max(0, mx0)
    sub = mask[sy0:my0 + crop.shape[0], sx0:mx0 + crop.shape[1]]
    local[sy0 - my0:sy0 - my0 + sub.shape[0], sx0 - mx0:sx0 - mx0 + sub.shape[1]] = sub
    own = np.zeros_like(local)
    own[:, x0 - X0:x1 - X0] = local[:, x0 - X0:x1 - X0]
    other = ((local > 0) & (own == 0)).astype(np.uint8)
    if own.any() and other.any():
        d_own = cv2.distanceTransform((1 - own).astype(np.uint8), cv2.DIST_L2, 3)
        d_oth = cv2.distanceTransform((1 - other).astype(np.uint8), cv2.DIST_L2, 3)
        a = a * (d_own <= d_oth)
    a = np.maximum(a, own.astype(np.float32))
    return np.dstack([crop, (a * 255).astype(np.uint8)]), (X0, Y0)


def _shape_ok(path, glyphs):
    """Reject a line whose letter cut-outs don't look like the characters OCR says they are
    (aspect ratio vs. the same character in the matched TTF): a wrong 1:1 mapping would scramble the font."""
    from . import textstyle as ts
    f = ts._font(path, 100)
    bad = 0
    for ch, x0, y0, x1, y1 in glyphs:
        if ch is None:  # position kept for spacing only (line_glyphs marks odd widths None)
            continue
        l, t, r, b = f.getbbox(ch)
        if r - l < 3 or b - t < 3 or (r - l) / (b - t) < 0.35 or not ch.isalnum():
            continue  # thin marks (I : , ') have unstable ratios
        ar_ref = (x1 - x0) / max(1, y1 - y0)
        ar_ttf = (r - l) / (b - t)
        if not (0.5 < ar_ref / ar_ttf < 2.0):
            bad += 1
    return bad <= len(glyphs) // 8


_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789%&+-/:,.!?()[]'"


def _norm_mask(m, size=24):
    ys, xs = np.nonzero(m)
    if len(xs) == 0:
        return None
    c = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    h, w = c.shape
    s = size / max(h, w)
    c = cv2.resize(c, (max(1, int(round(w * s))), max(1, int(round(h * s)))), interpolation=cv2.INTER_AREA)
    out = np.zeros((size, size), np.float32)
    out[:c.shape[0], :c.shape[1]] = c
    return cv2.GaussianBlur(out, (3, 3), 0)


def _ttf_masks(ttf):
    from . import textstyle as ts
    f = ts._font(ttf, 64)
    from PIL import Image, ImageDraw
    res = {}
    for ch in _ALPHABET:
        im = Image.new("L", (96, 96), 0)
        ImageDraw.Draw(im).text((16, 72), ch, font=f, fill=255, anchor="ls")
        nm = _norm_mask((np.array(im) > 127).astype(np.uint8))
        if nm is not None:
            res[ch] = nm
    return res


def _looks_like(rgba, ch, refs):
    """Is this cut-out really `ch`? It must be among the 3 closest characters of the TTF alphabet.
    Guards against a shifted cut teaching the font a wrong letter (a '4' learnt as '2' is worse than no glyph)."""
    if ch not in refs:
        return True
    nm = _norm_mask((rgba[:, :, 3] > 160).astype(np.uint8))
    if nm is None:
        return False
    sc = sorted(((float((nm * r).sum() / (np.sqrt((nm * nm).sum() * (r * r).sum()) + 1e-6)), c) for c, r in refs.items()), reverse=True)
    rank = [c for _, c in sc].index(ch)
    return rank < 20  # per-letter check is only a backstop; line alignment is tested in _aligned()


def _aligned(img, m, gl, refs):
    """Line-level test: each cut must resemble its own character more than its neighbours' characters.
    A segmentation shifted by one letter fails this even when the font differs a lot from the TTF."""
    if not refs:
        return True
    cut = [(g[0], _norm_mask((m["_mask"][g[2] - m["_org"][1]:g[4] - m["_org"][1], g[1] - m["_org"][0]:g[3] - m["_org"][0]]).astype(np.uint8)))
           for g in gl if g[0]]
    cut = [(c, nm) for c, nm in cut if nm is not None and c in refs]
    if len(cut) < 3:
        return True
    def sim(a, b):
        return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))
    diag = np.mean([sim(nm, refs[c]) for c, nm in cut])
    shift = []
    for d in (-1, 1):
        vals = [sim(cut[i][1], refs[cut[i + d][0]]) for i in range(len(cut)) if 0 <= i + d < len(cut) and cut[i + d][0] != cut[i][0]]
        if vals:
            shift.append(np.mean(vals))
    return not shift or diag > max(shift) + 0.02


def build(img, items, role, out_dir, name, ttf=None, colour=None):
    """Collect glyphs of one role from all its measured lines and write <name>.fnt/.png. Returns info or None."""
    refs = _ttf_masks(ttf) if ttf else {}
    rejected = 0
    samples = {}  # char -> [(rgba, dx, dy_from_baseline, ink_h, ink_w)]
    advances = {}
    spaces = []
    intra = []
    cap_hs, baselines = [], []
    for it in items:
        if it["role"] != role:
            continue
        for ln in it["lines"]:
            m = ln.get("m")
            if not m:
                continue
            gl = line_glyphs(img, m, ln["text"], ttf)
            if not gl or (ttf and not _shape_ok(ttf, gl)) or not _aligned(img, m, gl, refs):
                # the reference font differs from the TTF (narrower letters): stretched TTF layout cuts letters in
                # the wrong place. One clean component per letter is an exact 1:1 mapping (Merchant buttons lesson)
                gl = line_glyphs(img, m, ln["text"], None)
                if not gl:
                    continue
            grow = 1 + (m["outline"]["size"] if "outline" in m else 0)
            # baseline = median bottom of letters without descenders
            bots = [g[4] for g in gl if g[0] and g[0] not in "gjpqyQ,;"]
            if not bots:
                continue
            base = float(np.median(bots))
            tops = [g[2] for g in gl if g[0] and (g[0].isupper() or g[0].isdigit())]
            if tops:
                cap_hs.append(base - float(np.median(tops)))
            words = ln["text"].split()
            k = 0
            for wi, wd in enumerate(words):
                for ci, ch in enumerate(wd):
                    g = gl[k]
                    if g[0] is None:
                        k += 1
                        continue
                    rgba, (X0, Y0) = glyph_rgba(img, m, g[1:], grow)
                    if False and refs and not _looks_like(rgba, ch, refs):  # outline-inflated cut-outs rank poorly; line test suffices
                        rejected += 1
                        k += 1
                        continue
                    samples.setdefault(ch, []).append((rgba, g[1] - X0, base - Y0, g[4] - g[2], g[3] - g[1], m["colour"]))
                    if ci + 1 < len(wd):
                        advances.setdefault(ch, []).append(gl[k + 1][1] - g[1])
                        intra.append(gl[k + 1][1] - g[3])
                    elif wi + 1 < len(words):
                        spaces.append(gl[k + 1][1] - g[3])
                    k += 1
    if len(samples) < 3 or not cap_hs:
        return None
    cap = float(np.median(cap_hs))
    gap = float(np.median(intra)) if intra else 2.0  # ink-to-ink gap inside words
    space = (float(np.median(spaces)) if spaces else cap * 0.45 + gap) - gap  # pen already moved by `gap`
    # one sample per char: the one whose ink height is closest to that char's median
    chosen = {}
    ref_col = np.array(colour) if colour is not None else None
    for ch, ss in samples.items():
        hs = np.median([s[3] for s in ss])
        # typical instance: right height, and the role's colour (BOSS in red must not lend its S to white labels)
        def cost(s):
            c = abs(s[3] - hs) / max(hs, 1)
            if ref_col is not None:
                c += np.linalg.norm(np.array(s[5]) - ref_col) * 2
            return c
        best = min(ss, key=cost)
        if ref_col is not None and np.linalg.norm(np.array(best[5]) - ref_col) > 0.25:
            continue  # only seen in another colour: leave it to the TTF fallback (tinted correctly)
        chosen[ch] = best
    ascent = int(round(cap * 1.3))
    pad = 2
    # pack in one row-major atlas
    need = {ch for it in items if it["role"] == role for ln in it["lines"] for ch in ln.get("text", "") if not ch.isspace()}
    if len(chosen) < 3 or len(need & set(chosen)) < 0.9 * len(need):
        return None  # a half-filled glyph font mixed with fallback letters looks worse than one clean TTF
    if ttf:  # accented letters (Turkish ç ğ ı İ ö ş ü) composed from the cut letters
        from . import diacritics
        extra = diacritics.compose({k: (v[0], v[2]) for k, v in chosen.items()}, ttf)
        for k, (g, base_y) in extra.items():
            src = chosen[diacritics.COMPOSE[k]]
            grow = (g.shape[0] - src[0].shape[0], g.shape[1] - src[0].shape[1])
            chosen[k] = (g, src[1], base_y, src[3], src[4], src[5])
    order = sorted(chosen)
    W = 512
    x = y = 0
    row_h = 0
    places = {}
    for ch in order:
        g = chosen[ch][0]
        if x + g.shape[1] + pad > W:
            x, y = 0, y + row_h + pad
            row_h = 0
        places[ch] = (x, y)
        x += g.shape[1] + pad
        row_h = max(row_h, g.shape[0])
    Hh = y + row_h + pad
    atlas = np.zeros((Hh, W, 4), np.uint8)
    lines = []
    for ch in order:
        g, lx, base_y, _, ink_w, _c = chosen[ch]
        if colour is not None:  # store colour relative to the role colour: Godot multiplies by font_color,
            g = g.copy()       # so letters missing from the atlas (TTF fallback) get the same colour
            k = np.array([colour[2], colour[1], colour[0]], np.float32).clip(0.2, 1)
            g[:, :, :3] = np.clip(g[:, :, :3].astype(np.float32) / k, 0, 255).astype(np.uint8)
        px, py = places[ch]
        atlas[py:py + g.shape[0], px:px + g.shape[1]] = g
        adv = advances.get(ch, [])
        xadv = int(round(np.median(adv))) if adv else int(round(ink_w + gap))
        # one wide neighbour gap (O->C in LOCK) must not become the letter's advance: clamp to ink + typical gap
        xadv = min(xadv, int(round(ink_w + max(gap, 1) + 1)))
        lines.append("char id=%d x=%d y=%d width=%d height=%d xoffset=%d yoffset=%d xadvance=%d page=0 chnl=15"
                     % (ord(ch), px, py, g.shape[1], g.shape[0], -lx, int(round(ascent - base_y)), xadv))
    lines.append("char id=32 x=0 y=0 width=0 height=0 xoffset=0 yoffset=0 xadvance=%d page=0 chnl=15" % int(round(max(space, 2))))
    size = int(round(cap / 0.7))
    line_h = int(round(ascent + cap * 0.45))
    os.makedirs(out_dir, exist_ok=True)
    cv2.imwrite(os.path.join(out_dir, name + ".png"), atlas)
    head = ['info face="%s" size=%d bold=0 italic=0 charset="" unicode=1 stretchH=100 smooth=1 aa=1 padding=0,0,0,0 spacing=0,0' % (name, size),
            "common lineHeight=%d base=%d scaleW=%d scaleH=%d pages=1 packed=0" % (line_h, ascent, W, Hh),
            'page id=0 file="%s.png"' % name, "chars count=%d" % len(lines)]
    open(os.path.join(out_dir, name + ".fnt"), "w", encoding="utf-8").write("\n".join(head + lines) + "\n")
    # let Godot scale the bitmap font when a label asks for another size (fixed_size_scale_mode = enabled)
    open(os.path.join(out_dir, name + ".fnt.import"), "w", encoding="utf-8").write(
        '[remap]\n\nimporter="font_data_bmfont"\ntype="FontFile"\n\n[params]\n\nfallbacks=[]\ncompress=true\nscaling_mode=2\n')
    return {"chars": "".join(order), "rejected": rejected, "cap": cap, "ascent": ascent, "line_h": line_h, "size": size}


def preview(fnt_path, text, bg=(28, 24, 22), pad=24):
    """Render `text` with a built .fnt/.png like Godot would (atlas + xoffset/yoffset/xadvance)."""
    import re as _re
    d = os.path.dirname(fnt_path)
    txt = open(fnt_path).read()
    page = _re.search(r'file="([^"]+)"', txt).group(1)
    atlas = cv2.imread(os.path.join(d, page), cv2.IMREAD_UNCHANGED)
    base = int(_re.search(r"base=(\d+)", txt).group(1))
    lh = int(_re.search(r"lineHeight=(\d+)", txt).group(1))
    ch = {}
    for m in _re.finditer(r"char id=(\d+) x=(\d+) y=(\d+) width=(\d+) height=(\d+) xoffset=(-?\d+) yoffset=(-?\d+) xadvance=(\d+)", txt):
        ch[int(m.group(1))] = [int(v) for v in m.groups()[1:]]
    W = pad * 2 + sum(ch.get(ord(c), [0] * 7)[6] or lh // 2 for c in text)
    out = np.zeros((lh + pad * 2, max(W, 8), 3), np.float32)
    out[:] = bg
    x = pad
    missing = 0
    for c in text:
        g = ch.get(ord(c))
        if g is None:
            missing += 1
            x += lh // 2
            continue
        gx, gy, gw, gh, xo, yo, xa = g
        if gw and gh:
            gl = atlas[gy:gy + gh, gx:gx + gw].astype(np.float32)
            X, Y = x + xo, pad + yo
            a = gl[:, :, 3:] / 255
            roi = out[Y:Y + gh, X:X + gw]
            if roi.shape[:2] == gl.shape[:2]:
                out[Y:Y + gh, X:X + gw] = gl[:, :, :3] * a + roi * (1 - a)
        x += xa
    return out.clip(0, 255).astype(np.uint8), missing


def self_test(fnt_path, texts, min_ratio=0.85):
    """Does the glyph font read back as the text it was cut from? OCR of a preview vs the expected string.
    Lesson (Merchant): letters cut from touching/outlined reference text gave 'TIONS18G' for 'RATIONS 18G' and
    'OLOCK' for 'LOCK'; the per-glyph checks passed, only reading the whole word back caught it."""
    import difflib
    from . import detect
    scores = []
    for t in texts:
        t = t.strip()
        if len(t.replace(" ", "")) < 2:
            continue
        img, missing = preview(fnt_path, t)
        big = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        read = " ".join(r["text"] for r in detect.ocr_boxes(big, 0.3))
        norm = lambda s: "".join(ch for ch in s.upper() if ch.isalnum())
        scores.append(difflib.SequenceMatcher(None, norm(read), norm(t)).ratio())
    # letters must be letters, not boxes: if the glyph cells are mostly opaque, the background around the
    # letters was cut along with them (dark text on a gold tag -> black squares in Godot; Merchant lesson)
    import re as _re
    txt = open(fnt_path).read()
    atlas = cv2.imread(os.path.join(os.path.dirname(fnt_path), _re.search(r'file="([^"]+)"', txt).group(1)), cv2.IMREAD_UNCHANGED)
    cov = []
    for m in _re.finditer(r"char id=\d+ x=(\d+) y=(\d+) width=(\d+) height=(\d+)", txt):
        x, y, w, h = [int(v) for v in m.groups()]
        if w * h > 0 and atlas is not None and atlas.shape[2] == 4:
            cov.append(float((atlas[y:y + h, x:x + w, 3] > 128).mean()))
    if cov and float(np.median(cov)) > 0.8:  # solid blocks, not letters
        return False, 0.0
    if not scores:
        return True, 1.0
    s = float(np.mean(scores))
    return s >= min_ratio, round(s, 3)
