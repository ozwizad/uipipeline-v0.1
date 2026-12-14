"""Glyph bank: one BMFont from glyphs cut out of several reference lines (glyphfont.build outputs).

Why: a dynamic number/label needs characters the reference line itself does not contain (a price needs 0-9, the
reference shows "24G"). Other lines of the same screen (or another screen of the same game) drawn in the same Gemini
style usually have them. The bank:
  * takes glyphs from the sources in priority order,
  * rescales every glyph so capitals/digits share one height (sources were cut at different sizes),
  * stores them grey (fill ~255, outline dark) so the Label's font_color gives the colour,
  * synthesises characters no source has from the closest TTF (narrowed, same outline), and reports them,
  * can write a fill-only variant (dark text on a light plate: only the letter body is alpha).
Merchant v3 lesson (2026-12-09).
"""
import re, os, numpy as np, cv2
from PIL import Image, ImageFont, ImageDraw

CAPS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def load_fnt(base):
    s = open(base + ".fnt").read()
    A = np.array(Image.open(base + ".png").convert("RGBA"))
    g = {}
    mb = re.search(r"base=(\d+)", s)
    base = int(mb.group(1)) if mb else 0
    for m in re.finditer(r"char id=(\d+) x=(\d+) y=(\d+) width=(\d+) height=(\d+) xoffset=(-?\d+) yoffset=(-?\d+) xadvance=(\d+)", s):
        i, x, y, w, h, xo, yo, xa = map(int, m.groups())
        if w and h:
            im = A[y:y + h, x:x + w].copy()
            rows = np.nonzero(im[:, :, 3].max(1) > 100)[0]
            # how far the ink goes below the baseline (descenders: g j p q y, comma)
            desc = (yo + (rows.max() + 1 if len(rows) else h)) - base
            g[chr(i)] = dict(img=im, xo=xo, yo=yo, xa=xa, desc=int(desc))
    return g


def _trim(g):
    ys, xs = np.nonzero(g[:, :, 3] > 100)
    if len(ys) == 0:
        return g
    return g[ys.min():ys.max() + 1, max(0, xs.min() - 1):xs.max() + 2]


def _grey(rgba):
    a = rgba[:, :, 3].astype(np.float32)
    l = rgba[:, :, :3].astype(np.float32).max(2)
    hi = np.percentile(l[a > 200], 90) if (a > 200).any() else 255.0
    g = np.clip(l / max(hi, 1) * 255, 0, 255)
    return np.dstack([g, g, g, a]).astype(np.uint8)


def _cap_height(glyphs):
    hs = [_trim(v["img"]).shape[0] for k, v in glyphs.items() if k in CAPS]
    return float(np.median(hs)) if hs else None


_SYNTH = {}


def _synth(ch, H, ttf, xscale, stroke):
    k = (ch, H, ttf, xscale, stroke)
    if k not in _SYNTH:                 # same letters are synthesised for every slot and every build pass
        _SYNTH[k] = _synth_make(ch, H, ttf, xscale, stroke)
    return _SYNTH[k].copy()


def _synth_make(ch, H, ttf, xscale, stroke):
    F = ImageFont.truetype(ttf, 100)
    l, t, r, b = F.getbbox("H")
    F = ImageFont.truetype(ttf, max(8, int(round(100 * (H - 2 * stroke) / (b - t)))))
    im = Image.new("RGBA", (H * 4, H * 3), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((H, H // 2), ch, font=F, fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=(30, 30, 30, 255))
    a = _trim(np.array(im))
    return cv2.resize(a, (max(1, int(a.shape[1] * xscale)), a.shape[0]), interpolation=cv2.INTER_AREA)


def _adv(w, a, track=0):
    """a cut glyph that kept a squeezed advance from its source ('/' of '1/2': width 18, advance 8) would swallow the
    next letter. Such a glyph gets 0.72 of its width and no tracking (a negative track would squeeze it again); the
    rest keep source spacing + track (the Map title needs strong negative tracking)."""
    return int(w * 0.72) if a < w * 0.55 else max(1, a + track)


def build(out_dir, name, sources, chars, synth_ttf, xscale=0.86, stroke=1, fill_only=False, space=None, track=0, outline=0, bold=0, floor="squeeze"):
    """sources: list of BMFont bases (path without .fnt), first = style/size master. Returns report dict."""
    srcs = [load_fnt(s) for s in sources]
    H = int(round(_cap_height(srcs[0]) or 24))
    got, origin, extra, below = {}, {}, {}, {}
    for ch in chars:
        if ch == " ":
            continue
        for si, g in enumerate(srcs):
            if ch in g and ch in CAPS:
                # sanity gate: a cut that is far wider than the letter should be (it swallowed an icon or a
                # neighbour - Map stats "58 /100" next to the brain icon) is not used
                gi = _trim(g[ch]["img"])
                ref_ = _synth(ch, 40, synth_ttf, xscale, stroke)
                r_src = gi.shape[1] / max(1.0, gi.shape[0])
                r_ttf = ref_.shape[1] / max(1.0, ref_.shape[0])
                if r_src > 1.35 * r_ttf + 0.1 or r_src < 0.45 * r_ttf - 0.05:
                    continue
                cap_src = _cap_height(g) or gi.shape[0]
                if gi.shape[0] > 1.3 * cap_src or gi.shape[0] < 0.6 * cap_src:   # taller than its own line's caps
                    continue
            if ch in g:
                src_cap = _cap_height(g) or H
                img = _grey(_trim(g[ch]["img"]))
                k = H / src_cap
                if abs(k - 1) > 0.02:
                    img = cv2.resize(img, (max(1, int(round(img.shape[1] * k))), max(1, int(round(img.shape[0] * k)))), interpolation=cv2.INTER_AREA)
                if ch in CAPS and abs(img.shape[0] - H) > 1:
                    # capitals/digits share one height in a lining font: per-glyph fix for cuts from small/odd lines
                    img = cv2.resize(img, (max(1, int(round(img.shape[1] * H / img.shape[0]))), H), interpolation=cv2.INTER_AREA)
                got[ch], origin[ch] = img, os.path.basename(sources[si])
                # keep the source's own letter spacing (advance minus ink width), scaled
                sw = g[ch]["img"].shape[1]
                if ch not in CAPS and g[ch].get("desc", 0) > 1:
                    below[ch] = int(round(g[ch]["desc"] * img.shape[0] / max(1, _trim(g[ch]["img"]).shape[0])))
                extra[ch] = int(round((g[ch]["xa"] - sw) * img.shape[0] / max(1, g[ch]["img"].shape[0])))
                break
        else:
            got[ch], origin[ch] = _synth(ch, H, synth_ttf, xscale, stroke), "synth:" + os.path.basename(synth_ttf)
    if bold:
        # cut glyphs lose their anti-aliased rim to the outline/panel: thicken the body (Hamlet LV was too thin)
        kb = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * bold + 1, 2 * bold + 1))
        for ch, g in list(got.items()):
            g = np.pad(g, ((bold, bold), (bold, bold), (0, 0)))
            a = g[:, :, 3]
            body = (a > 128) & (g[:, :, :3].mean(2) > 140)
            grow = (cv2.dilate(body.astype(np.uint8), kb) > 0) & ~body
            g[grow, :3] = np.maximum(g[grow, :3], 225)
            g[grow, 3] = 255
            got[ch] = g
    if outline:
        # BMFonts get no outline from Godot: bake one (cut glyphs only hold the fill when the outline is the panel colour)
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * outline + 1, 2 * outline + 1))
        for ch, g in list(got.items()):
            g = np.pad(g, ((outline, outline), (outline, outline), (0, 0)))
            a = g[:, :, 3]
            ring = (cv2.dilate(a, k) > 0) & (a < 128)
            g[ring, :3] = 24
            g[ring, 3] = np.maximum(g[ring, 3], 235)
            got[ch] = g
        H += 2 * outline
    base = H + 2
    W = 1024
    rowh = max(g.shape[0] for g in got.values()) + 2
    rows = 1 + sum(g.shape[1] + 2 for g in got.values()) // (W - 40)
    atlas = np.zeros((rowh * (rows + 1), W, 4), np.uint8)
    lines, x, y, xmax = [], 0, 0, 0
    for ch in sorted(got):
        g = got[ch].copy()
        if fill_only:
            a = g[:, :, 3] / 255.0
            l = g[:, :, :3].mean(2) / 255.0
            al = (a * np.clip((l - 0.55) / 0.3, 0, 1) * 255).astype(np.uint8)
            g = np.dstack([np.full(al.shape, 255, np.uint8)] * 3 + [al])
        h, w = g.shape[:2]
        if x + w > W:
            x, y = 0, y + rowh
        atlas[y:y + h, x:x + w] = g
        lines.append("char id=%d x=%d y=%d width=%d height=%d xoffset=0 yoffset=%d xadvance=%d page=0 chnl=15"
                     % (ord(ch), x, y, w, h, base - h + below.get(ch, 0), (max(int(w * 0.72), w + extra.get(ch, 0) + track) if floor == "post" else max(1, w + extra.get(ch, 0) + track) if floor == "none" else _adv(w, w + extra.get(ch, 0), track))))   # never swallow the next letter ('+/30')
        x += w + 2
        xmax = max(xmax, x)
    atlas = atlas[:y + rowh]
    x = xmax
    sp = space if space is not None else max(4, H // 3)
    lines.append("char id=32 x=0 y=0 width=0 height=0 xoffset=0 yoffset=0 xadvance=%d page=0 chnl=15" % sp)
    os.makedirs(out_dir, exist_ok=True)
    Image.fromarray(atlas[:, :max(x, 4)].copy()).save(os.path.join(out_dir, name + ".png"))
    size = int(round(H / 0.7))
    head = ['info face="%s" size=%d bold=0 italic=0 charset="" unicode=1 stretchH=100 smooth=1 aa=1 padding=0,0,0,0 spacing=0,0' % (name, size),
            "common lineHeight=%d base=%d scaleW=%d scaleH=%d pages=1 packed=0" % (base + max(2, H // 8), base, max(x, 4), atlas.shape[0]),
            'page id=0 file="%s.png"' % name, "chars count=%d" % len(lines)]
    open(os.path.join(out_dir, name + ".fnt"), "w", encoding="utf-8").write("\n".join(head + lines) + "\n")
    open(os.path.join(out_dir, name + ".fnt.import"), "w", encoding="utf-8").write(
        '[remap]\n\nimporter="font_data_bmfont"\ntype="FontFile"\n\n[params]\n\nfallbacks=[]\ncompress=true\nscaling_mode=2\n')
    synth = sorted(c for c, o in origin.items() if o.startswith("synth"))
    return {"name": name, "cap": H, "size": size, "origin": origin, "synth": synth}


def render_text(base, text):
    """Lay out text with a built BMFont in Python (no Godot): -> alpha mask of the ink, float 0..1, cropped.
    Used to choose between font variants per slot before the slow Godot grade."""
    s = open(base + ".fnt").read()
    A = np.array(Image.open(base + ".png").convert("RGBA"))
    lh = int(re.search(r"lineHeight=(\d+)", s).group(1))
    gl = {}
    for m in re.finditer(r"char id=(\d+) x=(\d+) y=(\d+) width=(\d+) height=(\d+) xoffset=(-?\d+) yoffset=(-?\d+) xadvance=(\d+)", s):
        i, x, y, w, h, xo, yo, xa = map(int, m.groups())
        gl[chr(i)] = (A[y:y + h, x:x + w, 3].astype(np.float32) / 255.0, xo, yo, xa)
    W = sum(gl.get(c, (None, 0, 0, lh // 3))[3] for c in text) + 4 * lh
    out = np.zeros((lh * 2, W), np.float32)
    x = lh
    for c in text:
        if c not in gl:
            x += lh // 3
            continue
        im, xo, yo, xa = gl[c]
        h, w = im.shape
        if w and h:
            y0, x0 = yo + lh // 2, x + xo
            out[y0:y0 + h, x0:x0 + w] = np.maximum(out[y0:y0 + h, x0:x0 + w], im)
        x += xa
    ys, xs = np.nonzero(out > 0.5)
    return out[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(ys) else None
