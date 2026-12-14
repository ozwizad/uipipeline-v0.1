"""Missing assets: the game never waits. Every need gets a stand-in now, and one Gemini prompt per missing piece.

needs.json (the agent writes it once from the game design):
  {"art_style": "dark gothic fantasy, hand-painted, rusted iron and worn bronze, muted colours",
   "panels": ["dialog", "card"], "buttons": ["play", "shop"],
   "bars": [{"name": "hp", "color": "red"}, {"name": "mana", "color": "blue"}],
   "icons": ["gold", "gem", "dragon"], "backgrounds": ["main_menu", "battle"]}

Writes next to the catalog:
  fallback/*.png      stand-ins (hover/pressed/disabled from normal, recoloured bars, badge icons, gradient backgrounds)
  fallback.json       need -> file (compose.py uses real assets first, these only while the real one is missing)
  missing.md          the Gemini prompts, one per missing piece, style written into every prompt
  requests.json       what each requested file holds (a 4-state button row, empty+full bar...) so the next scan
                      splits and names it by itself. Drop the Gemini outputs anywhere in the asset folder, re-scan.
"""
import json
import os

import cv2
import numpy as np

HUES = {"red": 0, "kirmizi": 0, "orange": 14, "turuncu": 14, "amber": 20, "yellow": 28, "sari": 28, "gold": 24, "green": 60,
        "yesil": 60, "teal": 85, "cyan": 92, "blue": 112, "mavi": 112, "purple": 138, "mor": 138, "violet": 135, "pink": 165, "pembe": 165}


def brighten(rgba, k=1.15, sat=1.08):
    hsv = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 2] = np.clip(hsv[:, :, 2] * k + 6, 0, 255)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * sat, 0, 255)
    return np.dstack([cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR), rgba[:, :, 3]])


def state_variants(rgba):
    """normal -> hover (brighter), pressed (darker, art 2px lower), disabled (grey, dim)."""
    hover = brighten(rgba)
    p = brighten(rgba, 0.78, 0.95)
    pressed = np.zeros_like(p)
    pressed[2:] = p[:-2]
    g = cv2.cvtColor(cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR).astype(np.float32)
    dis = np.dstack([(g * 0.62 + 20).astype(np.uint8), (rgba[:, :, 3] * 0.9).astype(np.uint8)])
    return {"hover": hover, "pressed": pressed, "disabled": dis}


def recolour_fill(fill, empty, hue):
    """Bar fill in another colour: hue-shift only where the fill differs from the empty frame (the trough)."""
    from .sheet import bar_textures
    prog, _ = bar_textures(empty, fill)
    e = cv2.resize(empty, (prog.shape[1], prog.shape[0]))
    diff = np.linalg.norm(cv2.cvtColor(prog[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32) - cv2.cvtColor(e[:, :, :3], cv2.COLOR_BGR2LAB).astype(np.float32), axis=2) > 20
    hsv = cv2.cvtColor(prog[:, :, :3], cv2.COLOR_BGR2HSV)
    hsv[:, :, 0][diff] = hue
    out = prog.copy()
    out[:, :, :3] = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    return out


def empty_from_fill(fill):
    """Only a full bar exists: darken and desaturate its saturated inside -> the empty trough."""
    hsv = cv2.cvtColor(fill[:, :, :3], cv2.COLOR_BGR2HSV).astype(np.float32)
    sat = hsv[:, :, 1] > 80
    hsv[:, :, 2][sat] *= 0.22
    hsv[:, :, 1][sat] *= 0.3
    return np.dstack([cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR), fill[:, :, 3]])


def hexbgr(h):
    return np.array([int(h[i:i + 2], 16) for i in (5, 3, 1)], np.float32)


def badge_icon(name, pal, size=128, font=None):
    """Stand-in icon: palette badge with the first letters. Obviously temporary, still readable in the UI."""
    from PIL import Image, ImageDraw, ImageFont
    c1 = hexbgr(pal[3] if len(pal) > 3 else "#635342")[::-1]
    c2 = hexbgr(pal[1] if len(pal) > 1 else "#232320")[::-1]
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for r in range(int(size * .46), 0, -1):
        t = r / (size * .46)
        col = tuple(int(c1[i] * (1 - t) * 1.2 + c2[i] * t) for i in range(3))
        d.ellipse([size / 2 - r, size / 2 - r, size / 2 + r, size / 2 + r], fill=col + (255,))
    d.ellipse([size * .04, size * .04, size * .96, size * .96], outline=(225, 200, 150, 255), width=max(2, size // 22))
    txt = (name[:2] if len(name) > 1 else name).upper()
    try:
        f = ImageFont.truetype(font, int(size * .38)) if font else ImageFont.load_default()
    except Exception:
        f = ImageFont.load_default()
    bb = d.textbbox((0, 0), txt, font=f)
    d.text(((size - bb[2] - bb[0]) / 2, (size - bb[3] - bb[1]) / 2), txt, font=f, fill=(240, 228, 205, 255),
           stroke_width=max(1, size // 40), stroke_fill=(20, 16, 12, 255))
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGBA2BGRA)


def gradient_bg(pal, w=720, h=1280):
    top = hexbgr(pal[0] if pal else "#423d36") * 0.8
    bot = hexbgr(pal[2] if len(pal) > 2 else "#090907") * 0.6
    t = np.linspace(0, 1, h)[:, None, None]
    img = top * (1 - t) + bot * t
    yy, xx = np.mgrid[0:h, 0:w]
    v = 1 - 0.45 * (((xx - w / 2) / (w * .75)) ** 2 + ((yy - h / 2) / (h * .75)) ** 2)
    img = np.clip(img * v[:, :, None], 0, 255).astype(np.uint8)
    noise = np.random.default_rng(1).normal(0, 3, img.shape)
    return np.dstack([np.clip(img + noise, 0, 255).astype(np.uint8), np.full((h, w), 255, np.uint8)])


def colour_words(pal):
    names = []
    for h in pal[:4]:
        b, g, r = hexbgr(h)
        hsv = cv2.cvtColor(np.uint8([[[b, g, r]]]), cv2.COLOR_BGR2HSV)[0, 0]
        v, s, hh = hsv[2], hsv[1], hsv[0] * 2
        tone = "very dark " if v < 50 else "dark " if v < 110 else "light " if v > 200 else ""
        if v < 30:
            names.append("near-black (%s)" % h)
            continue
        if s < 45:
            n = "charcoal grey" if v < 110 else "grey"
        else:
            n = ("red" if hh < 15 or hh >= 340 else ("brown" if v < 140 else "orange") if hh < 40 else "gold" if hh < 65 else "green" if hh < 160
                 else "teal" if hh < 200 else "blue" if hh < 255 else "purple" if hh < 300 else "crimson")
        names.append("%s%s (%s)" % (tone, n, h))
    return ", ".join(dict.fromkeys(names))


def style_text(cat, needs, style):
    s = style or needs.get("art_style")
    pal = cat.c["style"]["palette"]
    if s:
        return "%s; colour palette: %s" % (s.rstrip(". "), colour_words(pal)) if pal else s
    return "Mobile game UI art, painted look with soft bevels and worn edges, colour palette: %s" % colour_words(pal)


BG = ("on a perfectly flat pure white (#FFFFFF) background with nothing else in the image, no shadow on the background, "
      "no text, no letters, no watermark")


def prompts_for(kind, name, style, extra=None):
    """-> (prompt, file name, request entry or None)"""
    extra = extra or {}
    if kind == "icon":
        return ("%s. One single game icon of %s, centred, filling about 80%% of a square 1:1 image, clear silhouette readable at "
                "small size, %s." % (style, extra.get("subject", name.replace("_", " ")), BG), "icon_%s.png" % name, None)
    if kind == "button":
        n = "%s_btn" % name
        return ("%s. Four copies of the same empty game UI button (a wide rounded rectangle about 3:1, no text on it) in one "
                "horizontal row, evenly spaced with clear gaps, left to right: 1) normal, 2) hover: slightly brighter with a soft "
                "glowing rim, 3) pressed: darker and looking pushed in, 4) disabled: grey and desaturated. The centre of the button "
                "is plain so text can sit on it, %s." % (style, BG), n + "_states.png",
                {"items": [n + "_normal", n + "_hover", n + "_pressed", n + "_disabled"]})
    if kind == "panel":
        return ("%s. One empty game UI %s panel (a window frame), decorated border and corners, the inner area is plain and "
                "evenly coloured with no pattern because it will be stretched to any size, landscape about 3:2, %s."
                % (style, name.replace("_", " "), BG), "%s_panel.png" % name, None)
    if kind == "bar":
        col = extra.get("color", "red")
        return ("%s. Two copies of the same horizontal game progress bar stacked vertically with a clear gap, very wide and thin "
                "(about 10:1): top one completely empty (dark trough inside the frame), bottom one completely filled with a %s "
                "liquid-like fill. Identical frames, %s." % (style, col, BG), "%s_bar.png" % name,
                {"items": ["%s_bar_empty" % name, "%s_bar_fill" % name]})
    if kind == "background":
        return ("%s. Full-screen portrait 9:16 game background for the %s screen, no UI elements, no text, the middle area calm and "
                "slightly darker so interface panels on top stay readable." % (style, name.replace("_", " ")), "%s_bg.png" % name, None)
    if kind == "alphabet":
        return ("%s. Game title lettering font sheet: capital letters drawn in this style, evenly spaced, each letter separate, "
                "exactly these rows: 'ABCÇDEFGĞHIİJ', 'KLMNOÖPRSŞTUÜ', 'VWXYZQ', '0123456789', %s except the letters themselves."
                % (style, BG.replace(", no text, no letters", "")), "alphabet.png",
                {"items": [], "glyph_rows": ["ABCÇDEFGĞHIİJ", "KLMNOÖPRSŞTUÜ", "VWXYZQ", "0123456789"]})
    raise ValueError(kind)


def report(cat, needs, style=None, out=None):
    out = out or cat.dir
    fb_dir = os.path.join(out, "fallback")
    os.makedirs(fb_dir, exist_ok=True)
    pal = cat.c["style"]["palette"]
    st = style_text(cat, needs, style)
    from . import textstyle
    font = cat.font() or os.path.join(textstyle.FONT_LIB, "Eczar-w600.ttf")
    fb, missing, optional, requests = {}, [], [], dict(cat.c.get("requests") or {})

    def save(key, img):
        p = os.path.join(fb_dir, key + ".png")
        cv2.imwrite(p, img)
        fb[key] = os.path.relpath(p, out)

    def ask(kind, name, required, why, extra=None):
        pr, fname, req = prompts_for(kind, name, st, extra)
        (missing if required else optional).append({"kind": kind, "name": name, "why": why, "file": fname, "prompt": pr})
        if req:
            requests[fname.lower()] = req

    # buttons: the default family and its states
    bfam = cat.default("button")
    if not bfam:
        ask("button", "main", True, "hiç buton yok (geçici: düz StyleBoxFlat)")
        fb["button:main"] = "flat"
    else:
        states = cat.F[bfam]["states"]
        base = cat.rgba(states.get("normal") or next(iter(states.values())))
        for s, img in state_variants(base).items():
            if s not in states:
                save("button_%s_%s" % (bfam, s), img)
        if len(states) < 4:
            ask("button", bfam, False, "eksik hâller (%s) normalden türetildi" % ", ".join(sorted({"hover", "pressed", "disabled"} - set(states))))
    for b in needs.get("buttons", []):
        hit, _ = cat.find(b, "button")
        if not hit:
            optional.append({"kind": "button", "name": b, "why": "ayrı görünüm yok, ana buton kullanılıyor", "file": None, "prompt": None})
    # panels
    pdef = cat.default("panel")
    for p in needs.get("panels", []) or ["main"]:
        hit, _ = cat.find(p, "panel")
        if hit:
            continue
        if pdef:
            fb["panel:" + p] = "asset:" + pdef
            ask("panel", p, False, "yok, `%s` kullanılıyor" % pdef)
        else:
            fb["panel:" + p] = "flat"
            ask("panel", p, True, "hiç panel yok (geçici: düz StyleBoxFlat)")
    # bars
    bdef = cat.default("bar")
    for b in needs.get("bars", []):
        b = b if isinstance(b, dict) else {"name": b}
        hit, what = cat.find(b["name"], "bar")
        if hit:
            parts = cat.F[hit]["parts"] if what == "family" else {"fill": hit}
            if "empty" not in parts:
                save("bar_%s_empty" % b["name"], empty_from_fill(cat.rgba(parts["fill"])))
            continue
        if bdef and "fill" in cat.F[bdef]["parts"] and "empty" in cat.F[bdef]["parts"]:
            hue = HUES.get(str(b.get("color", "")).lower())
            fill = cat.rgba(cat.F[bdef]["parts"]["fill"])
            empty = cat.rgba(cat.F[bdef]["parts"]["empty"])
            save("bar_%s_fill" % b["name"], recolour_fill(fill, empty, hue) if hue is not None else fill)
            fb["bar_%s_empty" % b["name"]] = "asset:" + cat.F[bdef]["parts"]["empty"]
            ask("bar", b["name"], False, "yok, `%s` yeniden renklendirildi" % bdef, b)
        else:
            fb["bar:" + b["name"]] = "flat"
            ask("bar", b["name"], True, "hiç çubuk yok (geçici: düz ProgressBar)", b)
    # icons
    for ic in needs.get("icons", []):
        name = ic if isinstance(ic, str) else ic["name"]
        if cat.find(name, "icon")[0]:
            continue
        save("icon_" + name, badge_icon(name, pal, 128, font))
        ask("icon", name, True, "yok (geçici: harfli rozet)", ic if isinstance(ic, dict) else None)
    # backgrounds
    for bg in needs.get("backgrounds", []):
        if cat.find(bg, "background")[0]:
            continue
        save("bg_" + bg, gradient_bg(pal))
        ask("background", bg, True, "yok (geçici: paletten gradyan)")
    # font
    if not any(f.get("turkish") for f in cat.c["fonts"]):
        optional.append({"kind": "font", "name": "font", "why": "Türkçe harfli font yok, kütüphaneden `%s` kullanılıyor" % os.path.basename(font),
                         "file": None, "prompt": None})
    if needs.get("alphabet"):
        ask("alphabet", "title", False, "başlıklar için çizilmiş harfler")
    res = {"style": st, "missing": missing, "optional": optional, "fallback": fb}
    json.dump(fb, open(os.path.join(out, "fallback.json"), "w", encoding="utf-8"), indent=1)
    json.dump(requests, open(os.path.join(out, "requests.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump(res, open(os.path.join(out, "missing.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    L = ["# Eksik asset'ler", "", "Oyun şu an geçici parçalarla çalışıyor. Gemini çıktısını aşağıdaki dosya adıyla asset klasörüne "
         "(herhangi bir alt klasöre) koy, sonra `python -m uipipe.assets scan <klasör>` ve ekranları yeniden kur: gerçek parça "
         "geçicinin yerine kendiliğinden geçer.", ""]
    for title, items in (("Gerekli", missing), ("İsteğe bağlı (oyun bunlarsız da iyi görünür)", optional)):
        if not items:
            continue
        L += ["## %s (%d)" % (title, len(items)), ""]
        for it in items:
            L.append("### %s: %s — %s" % (it["kind"], it["name"], it["why"]))
            if it["file"]:
                L += ["Dosya adı: `%s`" % it["file"], "", "```", it["prompt"], "```", ""]
            else:
                L.append("")
    open(os.path.join(out, "missing.md"), "w", encoding="utf-8").write("\n".join(L))
    return res
