"""Build a Godot screen from a short layout spec and the asset catalog (no reference image needed).

    python -m uipipe.compose screens/main_menu.json --catalog <assets>/.uipipe/catalog.json --game <godot project> [--godot G]

Layout spec (containers, so it fits any phone and any text length):
  {"screen": "MainMenu", "background": "main_menu", "pad": 40,
   "layout": {"type": "vbox", "gap": 24, "align": "center", "children": [
      {"type": "label", "text": "Merge Fate", "style": "title"},
      {"type": "panel", "asset": "card", "pad": 28, "children": [
          {"type": "hbox", "gap": 12, "children": [{"type": "icon", "asset": "gold", "size": 48},
                                                  {"type": "label", "id": "gold", "text": "120", "style": "heading"}]},
          {"type": "bar", "id": "hp", "asset": "hp", "value": 70}]},
      {"type": "button", "id": "play", "text": "Oyna", "size": [360, 84]},
      {"type": "grid", "columns": 4, "children": [{"type": "icon", "asset": "sword", "size": 96}, ...]}]}}

Node types: vbox hbox grid margin panel scroll label button icon image bar spacer.
Common keys: id (script access + button action), size [w,h] (minimum), expand, align (start|center|end|fill).
Assets are looked up loosely in the catalog ("gold", "altın", "icon:heart"); a missing one gets a stand-in from
fallback.py and a Gemini prompt in missing.md. Re-running after the real file arrives swaps it in.

Writes into the game: res://ui/kit/ (theme, textures, fonts, scripts, shared by all screens) and
res://ui/screens/<Screen>.tscn + .gd (signal action(id, index); set_text / set_value / set_icon / node helpers).
"""
import argparse
import json
import os
import re
import shutil

import cv2
import numpy as np

from .. import assets as A
from .. import emit
from .. import fallback as FB

STYLES = {"title": (58, 4), "heading": (36, 2), "body": (26, 0), "small": (20, 0), "button": (30, 2)}

SCREEN_GD = '''extends Control
## uipipe screen. Buttons report through one signal: action(id, index)  (index = position in a list/grid, else -1)
## node("gold").text = "250"  ·  set_text("gold", "250")  ·  set_value("hp", 40)  ·  set_icon("slot", tex)
signal action(id: String, index: int)

func _ready():
	for b in find_children("*", "BaseButton", true, false):
		if b.has_meta("uip_id"):
			b.pressed.connect(_on_pressed.bind(b))

func _on_pressed(b: BaseButton):
	var index := -1
	var p := b.get_parent()
	if p is BoxContainer or p is GridContainer:
		if p.has_meta("uip_list"):
			index = b.get_index()
	action.emit(String(b.get_meta("uip_id")), index)

func node(id: String) -> Node:
	for n in find_children("*", "", true, false):
		if n.has_meta("uip_id") and n.get_meta("uip_id") == id:
			return n
	return null

func set_text(id: String, t: String):
	var n = node(id)
	if n: n.text = t

func set_value(id: String, v: float):
	var n = node(id)
	if n: n.value = v

func set_icon(id: String, tex: Texture2D):
	var n = node(id)
	if n is TextureRect: n.texture = tex
	elif n is Button: n.icon = tex
'''


def lum(hexc):
    b, g, r = FB.hexbgr(hexc) / 255
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def colour_of(rgba, centre=True):
    h, w = rgba.shape[:2]
    c = rgba[int(h * .35):int(h * .65) + 1, int(w * .3):int(w * .7) + 1] if centre else rgba
    m = c[:, :, 3] > 128
    px = c[:, :, :3][m] if m.any() else c[:, :, :3].reshape(-1, 3)
    b, g, r = np.median(px, axis=0)
    return "#%02x%02x%02x" % (int(r), int(g), int(b))


def text_on(bg_hex):
    """Readable text colour for a surface: warm off-white on dark, near-black on light."""
    return [0.95, 0.91, 0.82] if lum(bg_hex) < 0.45 else [0.1, 0.08, 0.06]


def pascal(s):
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", s) if p) or "Node"


class Kit:
    """Shared res://ui/kit: textures copied once, one theme for every screen."""

    def __init__(self, cat, game, needs):
        self.cat, self.game = cat, game
        self.dir = os.path.join(game, "ui", "kit")
        for d in ("tex", "fonts", "scripts"):
            os.makedirs(os.path.join(self.dir, d), exist_ok=True)
        self.fb = FB.report(cat, needs)  # stand-ins + missing.md for everything this screen needs
        self.fbmap = self.fb["fallback"]
        self.theme = emit.Theme()
        self.variations = {}
        self.copied = {}
        self.pal = cat.c["style"]["palette"] or ["#423d36", "#232320", "#090907", "#635342"]

    # -------- files
    def put(self, key, rgba):
        """Write an RGBA texture into the kit, return its res:// path."""
        name = re.sub(r"[^a-z0-9_]+", "_", key.lower())
        p = os.path.join(self.dir, "tex", name + ".png")
        if key not in self.copied:
            cv2.imwrite(p, rgba)
            self.copied[key] = "res://ui/kit/tex/%s.png" % name
        return self.copied[key]

    def asset_rgba(self, aid):
        return self.cat.rgba(aid)

    def fb_rgba(self, key):
        v = self.fbmap.get(key)
        if not v or v == "flat":
            return None
        if v.startswith("asset:"):
            return self.asset_rgba(v[6:])
        return A.load_rgba(os.path.join(self.cat.dir, v))

    def tex(self, kind, name):
        """-> (res path, rgba, is_fallback) for icon/image/background."""
        hit, what = self.cat.find(name, kind if kind != "image" else None)
        if hit and what == "asset":
            rgba = self.asset_rgba(hit)
            return self.put(hit, rgba), rgba, False
        key = {"icon": "icon_", "background": "bg_"}.get(kind, "icon_") + name
        rgba = self.fb_rgba(key)
        if rgba is None:
            rgba = FB.badge_icon(name, self.pal, 128, self.cat.font()) if kind != "background" else FB.gradient_bg(self.pal)
        return self.put("fb_" + key, rgba), rgba, True

    # -------- theme pieces
    def font(self):
        if not hasattr(self, "_font"):
            from .. import textstyle
            src = self.cat.font() or os.path.join(textstyle.FONT_LIB, "Eczar-w600.ttf")
            shutil.copy(src, os.path.join(self.dir, "fonts", os.path.basename(src)))
            self._font = self.theme.ext_res("FontFile", "ui/kit/fonts/" + os.path.basename(src))
        return self._font

    def title_font(self):
        """Drawn alphabet in the asset folder (glyph sheet, e.g. Gemini 'alphabet.png') -> bitmap font for titles,
        TTF as fallback for missing characters. None if there is no alphabet."""
        if hasattr(self, "_tfont"):
            return self._tfont
        self._tfont = None
        gs = [e for e in self.cat.A.values() if e["kind"] == "glyph_sheet" and (e.get("glyph_rows") or (self.cat.c.get("requests") or {}).get(os.path.basename(e["file"]).lower(), {}).get("glyph_rows"))]
        if gs:
            from .. import sheet
            e = gs[0]
            rows = e.get("glyph_rows") or self.cat.c["requests"][os.path.basename(e["file"]).lower()]["glyph_rows"]
            rgba = A.load_rgba(self.cat.file(e["id"]))
            bgr = rgba[:, :, :3].copy()
            if (rgba[:, :, 3] < 250).mean() > 0.01:
                a = rgba[:, :, 3:].astype(np.float32) / 255
                bgr = (bgr * a + np.array([255, 0, 255], np.float32) * (1 - a)).astype(np.uint8)
            glyphs = sheet.glyphs_from_rows(bgr, rows)
            src = self.cat.font()
            if not src:
                from .. import textstyle
                src = os.path.join(textstyle.FONT_LIB, "Eczar-w600.ttf")
            info = sheet.build_font([glyphs], os.path.join(self.dir, "fonts"), "title_font", 48, src)
            if info and len(info["chars"]) >= 10:
                g = self.theme.ext_res("FontFile", "ui/kit/fonts/title_font.fnt")
                self.theme.sub.append('[sub_resource type="FontVariation" id="fv_title"]\nbase_font = ExtResource("%s")\n'
                                      'fallbacks = Array[Font]([ExtResource("%s")])\n' % (g, self.font()))
                self._tfont = ("fv_title", info["size"], info["chars"])
        return self._tfont

    def stylebox_tex(self, sid, path, margins, content=None, modulate=None):
        self.theme.stylebox(sid, path.replace("res://", ""), margins, modulate, content)

    def button_variation(self, fam_query=None, compact=False):
        fam = None
        if fam_query:
            hit, what = self.cat.find(fam_query, "button")
            fam = hit if what == "family" else None
        fam = fam or self.cat.default("button")
        key = (fam or "flat") + ("_icon" if compact else "")
        if key in self.variations:
            return self.variations[key]
        v = "Btn_" + pascal(key)
        self.theme.res.append('%s/base_type = &"Button"' % v)
        if fam:
            states = self.cat.F[fam]["states"]
            base = self.asset_rgba(states.get("normal") or next(iter(states.values())))
            m = self.cat.A[states.get("normal") or next(iter(states.values()))].get("margins") or [20, 16, 20, 16]
            synth = FB.state_variants(base)
            h, w = base.shape[:2]
            cm = [max(14, m[0] * .7), max(6, m[1] * .45), max(14, m[2] * .7), max(6, m[3] * .45)] if not compact else [8, 8, 8, 8]
            for st in ("normal", "hover", "pressed", "disabled"):
                if st in states:
                    rgba = self.asset_rgba(states[st])
                    if rgba.shape[:2] != (h, w):  # hover art drawn bigger (glow): keep the button's own box
                        rgba = cv2.resize(rgba, (w, h), interpolation=cv2.INTER_AREA)
                    path = self.put(states[st], rgba)
                else:
                    path = self.put("fb_%s_%s" % (fam, st), synth[st])
                self.stylebox_tex("sb_%s_%s" % (v, st), path, m, cm)
                self.theme.res.append('%s/styles/%s = SubResource("sb_%s_%s")' % (v, st, v, st))
            face = colour_of(base)
        else:
            face = self.pal[3] if len(self.pal) > 3 else "#635342"
            for st, k in (("normal", 1), ("hover", 1.2), ("pressed", .8), ("disabled", .55)):
                c = np.clip(FB.hexbgr(face)[::-1] / 255 * k, 0, 1)
                self.theme.sub.append('[sub_resource type="StyleBoxFlat" id="sb_%s_%s"]\nbg_color = %s\nborder_width_left = 3\n'
                                      'border_width_top = 3\nborder_width_right = 3\nborder_width_bottom = 3\nborder_color = Color(0.85, 0.72, 0.45, 1)\n'
                                      'corner_radius_top_left = 12\ncorner_radius_top_right = 12\ncorner_radius_bottom_right = 12\n'
                                      'corner_radius_bottom_left = 12\ncontent_margin_left = 20.0\ncontent_margin_right = 20.0\n'
                                      'content_margin_top = 8.0\ncontent_margin_bottom = 8.0\n' % (v, st, emit.col(c)))
                self.theme.res.append('%s/styles/%s = SubResource("sb_%s_%s")' % (v, st, v, st))
        self.theme.sub.append('[sub_resource type="StyleBoxEmpty" id="sb_%s_focus"]\n' % v)
        self.theme.res.append('%s/styles/focus = SubResource("sb_%s_focus")' % (v, v))
        c = text_on(face)
        size, outline = STYLES["button"]
        self.theme.res += ['%s/fonts/font = ExtResource("%s")' % (v, self.font()), "%s/font_sizes/font_size = %d" % (v, size),
                           "%s/colors/font_color = %s" % (v, emit.col(c)), "%s/colors/font_hover_color = %s" % (v, emit.col(emit.mul(c, 1.1))),
                           "%s/colors/font_pressed_color = %s" % (v, emit.col(emit.mul(c, .82))),
                           "%s/colors/font_focus_color = %s" % (v, emit.col(c)),
                           "%s/colors/font_hover_pressed_color = %s" % (v, emit.col(emit.mul(c, .9))),
                           "%s/colors/font_disabled_color = %s" % (v, emit.col(emit.mul(c, .55), .8)),
                           "%s/colors/font_outline_color = Color(0.05, 0.04, 0.03, 0.85)" % v, "%s/constants/outline_size = %d" % (v, outline * 2),
                           "%s/constants/h_separation = 10" % v]
        self.variations[key] = v
        return v

    def panel_variation(self, query, pad):
        hit, what = self.cat.find(query, "panel") if query else (None, None)
        aid = hit if what == "asset" else None
        if not aid:
            fbv = self.fbmap.get("panel:" + (query or "main"), "")
            aid = fbv[6:] if fbv.startswith("asset:") else self.cat.default("panel")
        key = "%s_%s" % (aid or "flat", pad)
        if key in self.variations:
            return self.variations[key]
        v = "Panel_" + pascal(key)
        self.theme.res.append('%s/base_type = &"PanelContainer"' % v)
        if aid:
            rgba = self.asset_rgba(aid)
            m = self.cat.A[aid].get("margins") or [24] * 4
            cm = [min(mm * .45, 34) + pad for mm in m]
            self.stylebox_tex("sb_" + v, self.put(aid, rgba), m, cm)
            face = colour_of(rgba)
        else:
            face = self.pal[1] if len(self.pal) > 1 else "#232320"
            c = FB.hexbgr(face)[::-1] / 255
            self.theme.sub.append('[sub_resource type="StyleBoxFlat" id="sb_%s"]\nbg_color = %s\nborder_width_left = 3\nborder_width_top = 3\n'
                                  'border_width_right = 3\nborder_width_bottom = 3\nborder_color = Color(0.6, 0.48, 0.3, 1)\n'
                                  'corner_radius_top_left = 10\ncorner_radius_top_right = 10\ncorner_radius_bottom_right = 10\n'
                                  'corner_radius_bottom_left = 10\ncontent_margin_left = %d.0\ncontent_margin_top = %d.0\n'
                                  'content_margin_right = %d.0\ncontent_margin_bottom = %d.0\n' % ((v, emit.col(c)) + (pad + 12,) * 4))
        self.theme.res.append('%s/styles/panel = SubResource("sb_%s")' % (v, v))
        self.variations[key] = v
        self.variations["face_" + v] = face
        return v

    def label_variation(self, style, surface):
        c = text_on(surface)
        key = "lbl_%s_%s" % (style, "d" if c[0] > .5 else "l")
        if key in self.variations:
            return self.variations[key]
        size, outline = STYLES.get(style, STYLES["body"])
        v = "Lbl_" + pascal(style) + ("" if c[0] > .5 else "Dark")
        tf = self.title_font() if style == "title" else None
        if tf:  # drawn letters carry their own colour and edge: white modulate, no outline
            self.theme.res += ['%s/base_type = &"Label"' % v, '%s/fonts/font = SubResource("%s")' % (v, tf[0]),
                               "%s/font_sizes/font_size = %d" % (v, int(tf[1] * size / 58)), "%s/colors/font_color = Color(1, 1, 1, 1)" % v]
            self.variations[key] = v
            return v
        self.theme.res += ['%s/base_type = &"Label"' % v, '%s/fonts/font = ExtResource("%s")' % (v, self.font()),
                           "%s/font_sizes/font_size = %d" % (v, size), "%s/colors/font_color = %s" % (v, emit.col(c))]
        if outline:
            self.theme.res += ["%s/colors/font_outline_color = Color(0.04, 0.03, 0.02, 0.9)" % v, "%s/constants/outline_size = %d" % (v, outline * 2)]
        if style == "body":
            self.theme.res.append("%s/constants/line_spacing = 2" % v)
        self.variations[key] = v
        return v

    def bar(self, query):
        hit, what = self.cat.find(query, "bar")
        empty = fill = None
        if hit:
            parts = self.cat.F[hit]["parts"] if what == "family" else {"fill": hit}
            fill = self.asset_rgba(parts["fill"]) if "fill" in parts else None
            empty = self.asset_rgba(parts["empty"]) if "empty" in parts else self.fb_rgba("bar_%s_empty" % query)
            if fill is None and empty is not None:
                fill = empty
            if empty is None and fill is not None:
                empty = FB.empty_from_fill(fill)
        else:
            fill, empty = self.fb_rgba("bar_%s_fill" % query), self.fb_rgba("bar_%s_empty" % query)
        if fill is None or empty is None:
            return None
        from ..sheet import bar_textures
        prog, (ml, mr) = bar_textures(empty, fill)
        e = cv2.resize(empty, (prog.shape[1], prog.shape[0]))
        return self.put("bar_%s_under" % query, e), self.put("bar_%s_progress" % query, prog), (ml, mr), prog.shape

    def write(self):
        open(os.path.join(self.dir, "theme.tres"), "w", encoding="utf-8").write(self.theme.text().replace('path="res://ui/', 'path="res://ui/'))
        shutil.copy(os.path.join(os.path.dirname(__file__), "ui_autofit.gd"), os.path.join(self.dir, "scripts", "ui_autofit.gd"))


def collect_needs(spec, base_needs):
    n = json.loads(json.dumps(base_needs or {}))
    for k in ("icons", "panels", "buttons", "bars", "backgrounds"):
        n.setdefault(k, [])

    def add(k, v):
        if v and v not in n[k] and not (k == "bars" and any((b if isinstance(b, str) else b.get("name")) == v for b in n[k])):
            n[k].append(v)

    if spec.get("background"):
        add("backgrounds", spec["background"])

    def walk(nd):
        t = nd.get("type")
        if t == "icon" or (t == "image" and nd.get("asset")):
            add("icons", nd.get("asset"))
        elif t == "panel":
            add("panels", nd.get("asset") or "main")
        elif t == "button":
            add("buttons", nd.get("asset") or nd.get("id"))
            if nd.get("icon"):
                add("icons", nd["icon"])
        elif t == "bar":
            add("bars", {"name": nd.get("asset") or nd.get("id"), "color": nd.get("color", "red")} if nd.get("color") else (nd.get("asset") or nd.get("id")))
        for c in nd.get("children", []):
            walk(c)

    walk(spec["layout"])
    return n


ALIGN = {"start": 0, "fill": 1, "center": 4, "end": 8}


def build(spec_path, cat_path, game, godot=None, render=True):
    spec = json.load(open(spec_path, encoding="utf-8"))
    cat = A.Catalog(cat_path)
    needs_p = os.path.join(cat.dir, "needs.json")
    base = json.load(open(needs_p, encoding="utf-8")) if os.path.exists(needs_p) else {}
    needs = collect_needs(spec, base)
    json.dump(needs, open(needs_p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)  # every screen adds its needs: one missing list for the game
    kit = Kit(cat, game, needs)
    name = pascal(spec["screen"])
    sc = emit.Scene()
    th = sc.ext_res("Theme", "ui/kit/theme.tres")
    scr = sc.ext_res("Script", "ui/screens/%s.gd" % name)
    fit = sc.ext_res("Script", "ui/kit/scripts/ui_autofit.gd")
    full = ["layout_mode = 3", "anchors_preset = 15", "anchor_right = 1.0", "anchor_bottom = 1.0", "grow_horizontal = 2", "grow_vertical = 2"]
    sc.node(name, "Control", None, full + ['theme = ExtResource("%s")' % th, 'script = ExtResource("%s")' % scr])
    surface = kit.pal[1] if len(kit.pal) > 1 else "#232320"
    if spec.get("background"):
        path, rgba, _ = kit.tex("background", spec["background"])
        t = sc.ext_res("Texture2D", path.replace("res://", ""))
        sc.node("Background", "TextureRect", ".", full[:1] + ["layout_mode = 1"] + full[1:] + ['texture = ExtResource("%s")' % t, "expand_mode = 1", "stretch_mode = 6"])
        surface = colour_of(rgba)
    pad = spec.get("pad", 40)
    sc.node("Safe", "MarginContainer", ".", ["layout_mode = 1"] + full[1:] + ["theme_override_constants/margin_left = %d" % pad,
            "theme_override_constants/margin_top = %d" % (pad + spec.get("top_inset", 24)), "theme_override_constants/margin_right = %d" % pad,
            "theme_override_constants/margin_bottom = %d" % pad])
    names = {}
    report = {"screen": name, "fallbacks": [], "ids": []}

    def uniq(n):
        n = pascal(n)
        k = names.get(n, 0)
        names[n] = k + 1
        return n if not k else "%s%d" % (n, k + 1)

    def common(nd, parent_is_container=True):
        p = ["layout_mode = 2"]
        if nd.get("size"):
            w, h = nd["size"] if isinstance(nd["size"], list) else (nd["size"], nd["size"])
            p.append("custom_minimum_size = Vector2(%d, %d)" % (w, h))
        hf = ALIGN.get(nd.get("align", "fill"), 1) + (2 if nd.get("expand") else 0)
        p.append("size_flags_horizontal = %d" % hf)
        if nd.get("expand_v"):
            p.append("size_flags_vertical = 3")
        if nd.get("id"):
            p.append('metadata/uip_id = "%s"' % nd["id"])
            report["ids"].append(nd["id"])
        return p

    def emit_node(nd, parent, surface, ptype="vbox"):
        t = nd["type"]
        nm = uniq(nd.get("id") or nd.get("name") or t)
        path = nm if parent == "." else parent + "/" + nm
        p = common(nd)
        kids = nd.get("children", [])
        if t in ("vbox", "hbox"):
            typ = "VBoxContainer" if t == "vbox" else "HBoxContainer"
            p.append("theme_override_constants/separation = %d" % nd.get("gap", 16))
            if nd.get("justify"):
                p.append("alignment = %d" % {"start": 0, "center": 1, "end": 2}[nd["justify"]])
            if nd.get("list"):
                p.append("metadata/uip_list = true")
            sc.node(nm, typ, parent, p)
        elif t == "grid":
            p += ["columns = %d" % nd.get("columns", 3), "theme_override_constants/h_separation = %d" % nd.get("gap", 12),
                  "theme_override_constants/v_separation = %d" % nd.get("gap", 12), "metadata/uip_list = true"]
            sc.node(nm, "GridContainer", parent, p)
        elif t == "margin":
            pd = nd.get("pad", 16)
            pd = pd if isinstance(pd, list) else [pd] * 4
            p += ["theme_override_constants/margin_%s = %d" % (s, v) for s, v in zip(("left", "top", "right", "bottom"), pd)]
            sc.node(nm, "MarginContainer", parent, p)
        elif t == "scroll":
            p += ["size_flags_vertical = 3", "horizontal_scroll_mode = 0"]
            sc.node(nm, "ScrollContainer", parent, p)
            if len(kids) != 1 or kids[0]["type"] not in ("vbox", "grid"):
                kids = [{"type": "vbox", "gap": nd.get("gap", 12), "expand": True, "children": kids}]
        elif t == "panel":
            v = kit.panel_variation(nd.get("asset"), nd.get("pad", 12))
            surface = kit.variations.get("face_" + v, surface)
            sc.node(nm, "PanelContainer", parent, p + ['theme_type_variation = &"%s"' % v])
            if len(kids) > 1:
                kids = [{"type": "vbox", "gap": nd.get("gap", 14), "children": kids}]
        elif t == "label":
            v = kit.label_variation(nd.get("style", "body"), surface)
            al = {"left": 0, "center": 1, "right": 2}.get(nd.get("text_align", "center" if nd.get("style") in ("title", "heading") else "left"), 0)
            p += ['theme_type_variation = &"%s"' % v, 'text = "%s"' % nd.get("text", "").replace('"', '\\"').replace("\n", "\\n"),
                  "horizontal_alignment = %d" % al, "vertical_alignment = 1"]
            if nd.get("wrap") or (nd.get("style", "body") in ("body", "small") and ptype in ("vbox", "panel", "margin", "scroll")):
                p.append("autowrap_mode = 3")  # full-width text: wraps, the container grows
            elif nd.get("size") or ptype == "button" or (nd.get("style") in ("title", "heading") and ptype in ("vbox", "panel", "margin")):
                p += ['script = ExtResource("%s")' % fit]  # fixed box: shrink, then "…"
            sc.node(nm, "Label", parent, p)
        elif t == "button":
            v = kit.button_variation(nd.get("asset") or (nd.get("id") if kit.cat.find(nd.get("id") or "", "button")[1] == "family" else None), compact=bool(nd.get("icon") and not nd.get("text")))
            if not nd.get("size"):
                p.insert(1, "custom_minimum_size = Vector2(0, %d)" % nd.get("height", 80))
            p += ['theme_type_variation = &"%s"' % v, 'text = "%s"' % nd.get("text", "").replace('"', '\\"'),
                  'script = ExtResource("%s")' % fit]
            if nd.get("icon"):
                ip, _, isfb = kit.tex("icon", nd["icon"])
                p += ['icon = ExtResource("%s")' % sc.ext_res("Texture2D", ip.replace("res://", "")), "icon_alignment = 1"]
                bw, bh = (nd["size"] if isinstance(nd.get("size"), list) else [nd.get("size") or 80] * 2)
                p.append("theme_override_constants/icon_max_width = %d" % int(min(bw, bh) * (0.42 if nd.get("text") else 0.62)))
                if not nd.get("text"):  # icon-only (inventory slot): thin padding so the icon gets the room
                    p += ["theme_override_constants/h_separation = 0"]
                if isfb:
                    report["fallbacks"].append("icon:" + nd["icon"])
            if nd.get("disabled"):
                p.append("disabled = true")
            if not nd.get("text"):
                p = [x for x in p if not x.startswith("script =")]
            if "metadata/uip_id" not in "".join(p):
                p.append('metadata/uip_id = "%s"' % nm.lower())
            sc.node(nm, "Button", parent, p)
        elif t in ("icon", "image"):
            ip, rgba, isfb = kit.tex("icon" if t == "icon" else "image", nd.get("asset", nm))
            if isfb:
                report["fallbacks"].append("%s:%s" % (t, nd.get("asset")))
            s = nd.get("size", 64 if t == "icon" else None)
            if s and not any(x.startswith("custom_minimum_size") for x in p):
                w, h = s if isinstance(s, list) else (s, s)
                p.insert(1, "custom_minimum_size = Vector2(%d, %d)" % (w, h))
            p += ['texture = ExtResource("%s")' % sc.ext_res("Texture2D", ip.replace("res://", "")), "expand_mode = 1", "stretch_mode = 5"]
            sc.node(nm, "TextureRect", parent, p)
        elif t == "bar":
            q = nd.get("asset") or nd.get("id") or "bar"
            r = kit.bar(q)
            h = nd.get("height", 40)
            p.insert(1, "custom_minimum_size = Vector2(%d, %d)" % (nd.get("width", 120), h)) if not nd.get("size") else None
            if r:
                under, prog, (ml, mr), shp = r
                k = h / shp[0]
                p += ["nine_patch_stretch = true", "stretch_margin_left = %d" % ml, "stretch_margin_right = %d" % mr,
                      "stretch_margin_top = 4", "stretch_margin_bottom = 4",
                      'texture_under = ExtResource("%s")' % sc.ext_res("Texture2D", under.replace("res://", "")),
                      'texture_progress = ExtResource("%s")' % sc.ext_res("Texture2D", prog.replace("res://", "")),
                      "value = %s" % nd.get("value", 100), "max_value = %s" % nd.get("max", 100)]
                if not cat_has_bar(cat, q):
                    report["fallbacks"].append("bar:" + q)
                sc.node(nm, "TextureProgressBar", parent, p)
            else:
                report["fallbacks"].append("bar:" + q)
                p += ["value = %s" % nd.get("value", 100), "max_value = %s" % nd.get("max", 100), "show_percentage = false"]
                sc.node(nm, "ProgressBar", parent, p)
        elif t == "spacer":
            p.append("size_flags_vertical = 3")
            sc.node(nm, "Control", parent, p)
        else:
            raise ValueError("unknown node type: %s" % t)
        for c in kids:
            emit_node(c, path, surface, t)

    root = dict(spec["layout"])
    if root.get("type") in ("vbox", "hbox", "grid", "scroll") and "expand_v" not in root:
        root["expand_v"] = True
    emit_node(root, "Safe", surface)
    kit.write()
    sdir = os.path.join(game, "ui", "screens")
    os.makedirs(sdir, exist_ok=True)
    open(os.path.join(sdir, name + ".tscn"), "w", encoding="utf-8").write(sc.text())
    open(os.path.join(sdir, name + ".gd"), "w", encoding="utf-8").write(SCREEN_GD)
    report["missing"] = [m["file"] for m in kit.fb["missing"]]
    report["missing_md"] = os.path.join(cat.dir, "missing.md")
    report["scene"] = "res://ui/screens/%s.tscn" % name
    if godot and render:
        from .. import verify
        if not os.path.exists(os.path.join(game, "project.godot")):
            emit.write_project(game, name, name, 720, 1280)
            pg = open(os.path.join(game, "project.godot")).read().replace('res://scenes/%s.tscn' % name, report["scene"])
            open(os.path.join(game, "project.godot"), "w", encoding="utf-8").write(pg)
        if not os.path.exists(os.path.join(game, "shot.gd")):
            open(os.path.join(game, "shot.gd"), "w", encoding="utf-8").write(emit.SHOT_GD)
        png = os.path.join(game, "ui", "screens", name + "_render.png")
        report["errors"] = verify.render(godot, game, report["scene"], png)
        report["render"] = png
        aud = verify.audit(godot, game, report["scene"], os.path.join(game, "ui", "screens", name + "_audit"))
        report["audit"] = {k: v for k, v in aud.items() if k != "sizes"} if isinstance(aud, dict) else aud
    return report


def cat_has_bar(cat, q):
    return bool(cat.find(q, "bar")[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", nargs="+")
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--game", required=True)
    ap.add_argument("--godot")
    a = ap.parse_args()
    for s in a.spec:
        r = build(s, a.catalog, a.game, a.godot)
        print(json.dumps(r, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
