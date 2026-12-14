"""Write the Godot 4 Theme (.tres), scene (.tscn), project.godot from a resolved element tree."""
import os

PROJECT = """config_version=5

[application]

config/name="{name}"
run/main_scene="res://scenes/{scene}.tscn"
config/features=PackedStringArray("4.7")

[display]

window/size/viewport_width={w}
window/size/viewport_height={h}
window/stretch/mode="canvas_items"
window/stretch/aspect="keep_width"

[rendering]

renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
"""

SHOT_GD = """extends SceneTree
# godot --path . --script res://shot.gd -- res://scenes/x.tscn out.png
func _initialize():
	var args = OS.get_cmdline_user_args()
	var ps = load(args[0]) as PackedScene
	if ps == null:
		quit(1)
		return
	var inst = ps.instantiate()
	root.add_child(inst)
	for i in 8:
		await process_frame
	root.get_texture().get_image().save_png(args[1])
	quit()
"""


def col(c, a=1):
    return "Color(%.3f, %.3f, %.3f, %s)" % (c[0], c[1], c[2], a)


def mul(c, k):
    return [min(1.0, v * k) for v in c]


class Theme:
    def __init__(self):
        self.ext, self.sub, self.res = [], [], []
        self._ids = {}

    def ext_res(self, typ, path):
        key = (typ, path)
        if key not in self._ids:
            self._ids[key] = "e%d" % (len(self._ids) + 1)
            self.ext.append('[ext_resource type="%s" path="res://%s" id="%s"]' % (typ, path, self._ids[key]))
        return self._ids[key]

    def stylebox(self, idn, tex_path, margins, modulate=None, content=None):
        t = self.ext_res("Texture2D", tex_path)
        lines = ['[sub_resource type="StyleBoxTexture" id="%s"]' % idn, 'texture = ExtResource("%s")' % t]
        for side, m in zip(("left", "top", "right", "bottom"), margins):
            lines.append("texture_margin_%s = %d.0" % (side, m))
        if content:
            for side, m in zip(("left", "top", "right", "bottom"), content):
                lines.append("content_margin_%s = %.1f" % (side, m))
        if modulate:
            lines.append("modulate_color = " + modulate)
        self.sub.append("\n".join(lines) + "\n")

    def font_variation(self, idn, font_res_path, st):
        """FontVariation = base font + the measured width scale, glyph spacing and stroke weight.
        With a glyph font (letters cut from the reference) the TTF becomes its fallback."""
        f = self.ext_res("FontFile", font_res_path)
        if st.get("bm"):
            g = self.ext_res("FontFile", st["bm"]["res"])
            self.sub.append('[sub_resource type="FontVariation" id="%s"]\nbase_font = ExtResource("%s")\nfallbacks = Array[Font]([ExtResource("%s")])\n' % (idn, g, f))
            return idn
        lines = ['[sub_resource type="FontVariation" id="%s"]' % idn, 'base_font = ExtResource("%s")' % f]
        if st.get("embolden"):
            lines.append("variation_embolden = %.2f" % st["embolden"])
        if st.get("sx", 1) != 1:
            lines.append("variation_transform = Transform2D(%.3f, 0, 0, 1, 0, 0)" % st["sx"])
        if st.get("spacing"):
            lines.append("spacing_glyph = %d" % st["spacing"])
        self.sub.append("\n".join(lines) + "\n")
        return idn

    def text_style(self, v, fv_id, st, states=None):
        """Theme entries for one text style (Label or Button type variation)."""
        c = st["colour"]
        r = ['%s/fonts/font = SubResource("%s")' % (v, fv_id), "%s/font_sizes/font_size = %d" % (v, st["bm"]["size"] if st.get("bm") else st["size"]),
             "%s/colors/font_color = %s" % (v, col(c))]
        if states:
            r += ["%s/colors/font_hover_color = %s" % (v, col(mul(c, 1.15))),
                  "%s/colors/font_pressed_color = %s" % (v, col(mul(c, 0.8))),
                  "%s/colors/font_focus_color = %s" % (v, col(c)),
                  "%s/colors/font_hover_pressed_color = %s" % (v, col(mul(c, 0.9))),
                  "%s/colors/font_disabled_color = %s" % (v, col(mul(c, 0.5), 0.8))]
        if "outline" in st and not st.get("bm"):  # glyph fonts carry their own outline / gradient
            r += ["%s/colors/font_outline_color = %s" % (v, col(st["outline"]["colour"])),
                  "%s/constants/outline_size = %d" % (v, st["outline"]["px"])]
        if "shadow" in st and not st.get("bm"):
            r += ["%s/colors/font_shadow_color = Color(0, 0, 0, %.2f)" % (v, st["shadow"]["alpha"]),
                  "%s/constants/shadow_offset_x = %d" % (v, st["shadow"]["offset"][0]),
                  "%s/constants/shadow_offset_y = %d" % (v, st["shadow"]["offset"][1])]
        self.res += r

    def rich_style(self, v, fv_id, st):
        """Same text style for a RichTextLabel (multi-coloured lines use [color] runs)."""
        r = ['%s/base_type = &"RichTextLabel"' % v, '%s/fonts/normal_font = SubResource("%s")' % (v, fv_id),
             "%s/font_sizes/normal_font_size = %d" % (v, st["size"]), "%s/colors/default_color = %s" % (v, col(st["colour"]))]
        if "outline" in st:
            r += ["%s/colors/font_outline_color = %s" % (v, col(st["outline"]["colour"])),
                  "%s/constants/outline_size = %d" % (v, st["outline"]["px"])]
        if "shadow" in st:
            r += ["%s/colors/font_shadow_color = Color(0, 0, 0, %.2f)" % (v, st["shadow"]["alpha"]),
                  "%s/constants/shadow_offset_x = %d" % (v, st["shadow"]["offset"][0]),
                  "%s/constants/shadow_offset_y = %d" % (v, st["shadow"]["offset"][1])]
        self.res += r

    def text(self):
        n = len(self.ext) + len(self.sub) + 1
        head = '[gd_resource type="Theme" load_steps=%d format=3]\n' % n
        return head + "\n".join(self.ext) + "\n\n" + "\n".join(self.sub) + "\n[resource]\n" + "\n".join(self.res) + "\n"


class Scene:
    def __init__(self):
        self.ext, self.nodes, self._ids = [], [], {}

    def ext_res(self, typ, path):
        key = (typ, path)
        if key not in self._ids:
            self._ids[key] = "s%d" % (len(self._ids) + 1)
            self.ext.append('[ext_resource type="%s" path="res://%s" id="%s"]' % (typ, path, self._ids[key]))
        return self._ids[key]

    def node(self, name, typ, parent, props):
        head = '[node name="%s" type="%s"' % (name, typ) + (' parent="%s"]' % parent if parent is not None else "]")
        self.nodes.append(head + "\n" + "\n".join(props) + "\n")

    def text(self):
        n = len(self.ext) + 1
        return '[gd_scene load_steps=%d format=3]\n\n' % n + "\n".join(self.ext) + "\n\n" + "\n".join(self.nodes)


def abs_props(box, parent_box):
    x0, y0, x1, y1 = box
    px, py = parent_box[0], parent_box[1]
    return ["layout_mode = 0", "offset_left = %.1f" % (x0 - px), "offset_top = %.1f" % (y0 - py),
            "offset_right = %.1f" % (x1 - px), "offset_bottom = %.1f" % (y1 - py)]


def anchored_props(box, W, H):
    x0, y0, x1, y1 = box
    p = ["layout_mode = 1", "anchors_preset = -1"]
    cx = (x0 + x1) / 2
    if abs(cx - W / 2) < 0.03 * W:
        p += ["anchor_left = 0.5", "anchor_right = 0.5", "offset_left = %.1f" % (x0 - W / 2), "offset_right = %.1f" % (x1 - W / 2), "grow_horizontal = 2"]
    elif x0 > 0.55 * W:
        p += ["anchor_left = 1.0", "anchor_right = 1.0", "offset_left = %.1f" % (x0 - W), "offset_right = %.1f" % (x1 - W), "grow_horizontal = 0"]
    else:
        p += ["offset_left = %.1f" % x0, "offset_right = %.1f" % x1]
    if y0 > 0.8 * H:
        p += ["anchor_top = 1.0", "anchor_bottom = 1.0", "offset_top = %.1f" % (y0 - H), "offset_bottom = %.1f" % (y1 - H), "grow_vertical = 0"]
    else:
        p += ["offset_top = %.1f" % y0, "offset_bottom = %.1f" % y1]
    return p


def write_project(out, name, scene, W, H):
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "project.godot"), "w", encoding="utf-8").write(PROJECT.format(name=name, scene=scene, w=W, h=H))
    open(os.path.join(out, "shot.gd"), "w", encoding="utf-8").write(SHOT_GD)


def shift_nodes(tscn, moves):
    """Move named nodes by (dx, dy) px in a .tscn text (offset_* lines of their block)."""
    import re
    out, cur = [], None
    for line in tscn.split("\n"):
        m = re.match(r'\[node name="([^"]+)"', line)
        if m:
            cur = moves.get(m.group(1))
        elif cur and line.startswith(("offset_left", "offset_right", "offset_top", "offset_bottom")):
            k, v = line.split(" = ")
            d = cur[0] if k in ("offset_left", "offset_right") else cur[1]
            line = "%s = %.1f" % (k, float(v) + d)
        out.append(line)
    return "\n".join(out)


def letterbox(tscn, W, H, root_name):
    """Wrap the screen in a fixed WxH 'Design' control centred on the real screen. Background art and UI then
    stay aligned on any phone shape (taller, wider); a blurred, darkened copy of the background fills the rest."""
    import re
    out = []
    bg_tex = None
    for line in tscn.split("\n"):
        m = re.match(r'(\[node name="[^"]+" type="[^"]+" parent=")([^"]*)("\]|" .*)', line)
        if m:
            parent = m.group(2)
            line = m.group(1) + ("Design" if parent == "." else "Design/" + parent) + m.group(3)
        out.append(line)
    txt = "\n".join(out)
    m = re.search(r'\[node name="Background" type="TextureRect"[^\n]*\n(?:[^\[]*?)texture = (ExtResource\("[^"]+"\))', txt)
    if m:
        bg_tex = m.group(1)
    head, sep, rest = txt.partition("\n[node name=")  # root node block ends before the first child
    root_end = rest.find("\n[node name=")
    root_block, children = (rest[:root_end], rest[root_end:]) if root_end >= 0 else (rest, "")
    fill = ""
    if bg_tex:
        fill = ('\n[node name="BackgroundFill" type="TextureRect" parent="."]\nlayout_mode = 1\nanchors_preset = 15\nanchor_right = 1.0\n'
                'anchor_bottom = 1.0\ngrow_horizontal = 2\ngrow_vertical = 2\nmodulate = Color(0.45, 0.45, 0.45, 1)\n'
                'texture = %s\nexpand_mode = 1\nstretch_mode = 6\n' % bg_tex)
    design = ('\n[node name="Design" type="Control" parent="."]\nlayout_mode = 1\nanchors_preset = 8\nanchor_left = 0.5\n'
              'anchor_top = 0.5\nanchor_right = 0.5\nanchor_bottom = 0.5\noffset_left = %.1f\noffset_top = %.1f\n'
              'offset_right = %.1f\noffset_bottom = %.1f\ngrow_horizontal = 2\ngrow_vertical = 2\nmouse_filter = 2\n'
              % (-W / 2, -H / 2, W / 2, H / 2))
    return head + sep + root_block + fill + design + children
