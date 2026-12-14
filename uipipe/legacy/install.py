"""Install a generated screen into a real Godot game project.

    python -m uipipe.install out_blessing --game /path/to/game [--name blessing] [--patch-project]

What it does (the parts that break when generated UI is simply copied):
  * everything goes to res://ui/<name>/ (no clashes between screens: every screen has its own fonts/theme)
  * readable node names: "L_name_438_248" -> "Name", "L_desc_514_249" -> "Desc"
  * repeated elements (cards, option rows) become a component scene (ui/<name>/components/card.tscn) with a
    script whose exported properties set the texts/icons: card.name_text = "Iron Resolve"; the screen instances it
  * a screen script: one signal `action(id, index)` for every button ("choose", 1 = second card), plus
    `get_item(id, index)` to reach components from game code
  * stale .import / uid files are not copied (Godot re-imports; bitmap-font import options are kept)
  * --patch-project sets the viewport/stretch settings the screen was designed for
"""
import argparse
import os
import re
import shutil


# ---------------------------------------------------------------- tiny .tscn model
class Node:
    def __init__(self, header, props):
        self.header, self.props = header, props
        m = re.match(r'\[node name="([^"]+)"(?: type="([^"]+)")?(?: parent="([^"]*)")?(?: instance=ExtResource\("([^"]+)"\))?', header)
        self.name, self.type, self.parent, self.instance = m.group(1), m.group(2), m.group(3), m.group(4)

    def path(self):
        if self.parent is None:
            return ""
        return self.name if self.parent == "." else self.parent + "/" + self.name

    def text(self):
        h = '[node name="%s"' % self.name
        if self.type:
            h += ' type="%s"' % self.type
        if self.parent is not None:
            h += ' parent="%s"' % self.parent
        if self.instance:
            h += ' instance=ExtResource("%s")' % self.instance
        return h + "]\n" + "".join(p + "\n" for p in self.props)


def parse(tscn):
    ext, nodes = [], []
    blocks = re.split(r"\n(?=\[)", tscn.strip())
    for b in blocks:
        lines = b.split("\n")
        if lines[0].startswith("[ext_resource"):
            ext.append(lines[0])
        elif lines[0].startswith("[node"):
            nodes.append(Node(lines[0], [l for l in lines[1:] if l.strip()]))
    return ext, nodes


def write(ext, nodes):
    return "[gd_scene load_steps=%d format=3]\n\n" % (len(ext) + 1) + "\n".join(ext) + "\n\n" + "\n".join(n.text() for n in nodes)


def pascal(s):
    return "".join(p.capitalize() for p in re.split(r"[_\W]+", s) if p)


def prop(n, key):
    for p in n.props:
        if p.startswith(key + " = "):
            return p.split(" = ", 1)[1]
    return None


# ---------------------------------------------------------------- steps
def rename_labels(nodes):
    """L_<role>_<y>_<x> -> <Role>, <Role>2 … (per parent); returns old path -> new path."""
    moved = {}
    by_parent = {}
    for n in nodes:
        m = re.match(r"L_(.+)_\d+_\d+$", n.name)
        if m:
            by_parent.setdefault(n.parent, []).append((n, pascal(m.group(1))))
    for parent, lst in by_parent.items():
        seen = {}
        for n, base in lst:
            seen[base] = seen.get(base, 0) + 1
            new = base if seen[base] == 1 else "%s%d" % (base, seen[base])
            old = n.path()
            n.name = new
            moved[old] = n.path()
    for n in nodes:  # children of renamed nodes (none today, but keep paths right)
        for old, new in moved.items():
            if n.parent and (n.parent == old or n.parent.startswith(old + "/")):
                n.parent = new + n.parent[len(old):]
    return moved


def find_repeats(nodes):
    """BoxContainers named <id>_list whose children are <id>0, <id>1 …"""
    out = []
    for n in nodes:
        if n.type in ("VBoxContainer", "HBoxContainer") and n.name.endswith("_list"):
            base = n.name[:-5]
            kids = [k for k in nodes if k.parent == n.path() and re.fullmatch(re.escape(base) + r"\d*", k.name)]
            if len(kids) >= 2:
                out.append((n, base, kids))
    return out


def make_component(ext, nodes, box, base, kids, out_dir, res_root):
    """Turn the first instance's subtree into components/<base>.tscn with a script exposing its texts/textures."""
    first = kids[0]
    fp = first.path()
    sub = [n for n in nodes if n is first or (n.parent and (n.parent == fp or n.parent.startswith(fp + "/")))]
    ext_ids = {re.search(r'id="([^"]+)"', e).group(1): e for e in ext}
    # exported fields: every Label/Button text and every TextureRect texture inside the component
    fields = []
    for n in sub:
        if n is first:
            continue
        rel = n.path()[len(fp) + 1:]
        key = re.sub(r"\d+$", "", n.name)
        key = re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()
        if n.type in ("Label", "Button", "RichTextLabel") and prop(n, "text") is not None:
            fields.append((key + "_text", "String", rel, "text"))
        elif n.type == "TextureRect" and prop(n, "texture"):
            fields.append((key + "_icon", "Texture2D", rel, "texture"))
    seen = {}
    uniq = []
    for f in fields:
        seen[f[0]] = seen.get(f[0], 0) + 1
        uniq.append((f[0] if seen[f[0]] == 1 else "%s_%d" % (f[0], seen[f[0]]),) + f[1:])
    fields = uniq
    comp_name = pascal(base)
    script_rel = "components/%s.gd" % base
    lines = ["@tool", "extends %s" % (first.type or "Control"),
             "## uipipe component (%s). Set these from game code; the nodes update immediately." % comp_name, ""]
    for key, typ, rel, p in fields:
        lines += ['@export var %s: %s:' % (key, typ),
                  "\tset(v):", "\t\t%s = v" % key,
                  '\t\tif is_node_ready(): get_node("%s").%s = v' % (rel, p), ""]
    lines += ["func _ready():"]
    for key, typ, rel, p in fields:
        lines.append('\tif %s != null%s: get_node("%s").%s = %s' % (key, ' and %s != ""' % key if typ == "String" else "", rel, p, key))
    if not fields:
        lines.append("\tpass")
    os.makedirs(os.path.join(out_dir, "components"), exist_ok=True)
    open(os.path.join(out_dir, script_rel), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    # component scene: same nodes, re-rooted
    used = set()
    comp_nodes = []
    for n in sub:
        import copy
        c = copy.copy(n)
        c.props = list(n.props)
        if n is first:
            c.name, c.parent = comp_name, None
            c.props = [p for p in c.props if not p.startswith(("layout_mode", "custom_minimum_size"))] + \
                      [p for p in n.props if p.startswith("custom_minimum_size")]
            c.props.append('script = ExtResource("cs")')
        else:
            rp = n.parent[len(fp):].lstrip("/")
            c.parent = "." if rp == "" else rp
        for p in c.props:
            for rid in re.findall(r'ExtResource\("([^"]+)"\)', p):
                used.add(rid)
        comp_nodes.append(c)
    comp_ext = [ext_ids[r] for r in sorted(used) if r in ext_ids]
    comp_ext.append('[ext_resource type="Script" path="%s%s" id="cs"]' % (res_root, script_rel))
    open(os.path.join(out_dir, "components/%s.tscn" % base), "w", encoding="utf-8").write(write(comp_ext, comp_nodes))
    # screen: each instance -> instance of the component + its own values
    ext.append('[ext_resource type="PackedScene" path="%scomponents/%s.tscn" id="comp_%s"]' % (res_root, base, base))
    new_nodes = []
    kid_paths = {k.path(): k for k in kids}
    for n in nodes:
        owner = next((kp for kp in kid_paths if n.path() == kp or (n.parent and (n.parent == kp or n.parent.startswith(kp + "/")))), None)
        if owner is None:
            new_nodes.append(n)
            continue
        k = kid_paths[owner]
        if n is not k:
            continue
        inst = Node('[node name="%s" parent="%s" instance=ExtResource("comp_%s")]' % (k.name, k.parent, base),
                    [p for p in k.props if p.startswith(("layout_mode", "custom_minimum_size"))])
        kp = k.path()
        for key, typ, rel, p in fields:
            src = next((m for m in nodes if m.path() == kp + "/" + rel), None)
            if src is None:
                # same relative node in this instance may carry a different trailing number (choose1, choose2)
                head, _, leaf = rel.rpartition("/")
                cand = [m for m in nodes if m.parent == (kp + ("/" + head if head else "")) and re.sub(r"\d+$", "", m.name) == re.sub(r"\d+$", "", leaf)]
                src = cand[0] if cand else None
            if src is not None and prop(src, p) is not None:
                inst.props.append("%s = %s" % (key, prop(src, p)))
        new_nodes.append(inst)
    nodes[:] = new_nodes
    return fields


SCREEN_GD = '''extends Control
## uipipe screen script. Every button reports through one signal:
##   action(id, index)  e.g. ("choose", 1) = CHOOSE on the second card, ("reroll", -1)
## get_item("card", 1) returns that component, so game code can set item.name_text, item.icon_icon …
signal action(id: String, index: int)

func _ready():
	for b in find_children("*", "BaseButton", true, false):
		b.pressed.connect(_on_pressed.bind(b))

func _on_pressed(b: BaseButton):
	var id := String(b.name).rstrip("0123456789")
	var index := -1
	var n: Node = b
	while n and n != self:
		if n.get_parent() is BoxContainer:
			index = n.get_index()
			break
		n = n.get_parent()
	action.emit(id, index)

func get_item(id: String, index: int) -> Node:
	var box := find_child(id + "_list", true, false)
	return box.get_child(index) if box and index < box.get_child_count() else null
'''


def install(src, game, name, patch_project=False):
    scene_files = [f for f in os.listdir(os.path.join(src, "scenes")) if f.endswith(".tscn")]
    dst = os.path.join(game, "ui", name)
    if os.path.exists(dst):
        shutil.rmtree(dst)
    res_root = "res://ui/%s/" % name
    # copy assets/themes/scripts without stale import metadata
    for d in ("assets", "themes", "scripts"):
        sd = os.path.join(src, d)
        if not os.path.isdir(sd):
            continue
        for root, _, files in os.walk(sd):
            rel = os.path.relpath(root, src)
            os.makedirs(os.path.join(dst, rel), exist_ok=True)
            for f in files:
                if f.endswith((".import", ".uid")) and not f.endswith(".fnt.import"):
                    continue
                s = os.path.join(root, f)
                t = os.path.join(dst, rel, f)
                if f.endswith(".fnt.import"):  # keep our import options, drop the old uid/paths
                    txt = open(s).read()
                    params = txt[txt.index("[params]"):] if "[params]" in txt else ""
                    open(t, "w", encoding="utf-8").write('[remap]\n\nimporter="font_data_bmfont"\ntype="FontFile"\n\n' + params)
                elif f.endswith((".tres", ".tscn", ".gd")):
                    open(t, "w", encoding="utf-8").write(open(s).read().replace('path="res://', 'path="' + res_root))
                else:
                    shutil.copy(s, t)
    os.makedirs(os.path.join(dst, "scenes"), exist_ok=True)
    report = {}
    for sf in scene_files:
        txt = open(os.path.join(src, "scenes", sf)).read().replace('path="res://', 'path="' + res_root)
        ext, nodes = parse(txt)
        rename_labels(nodes)
        comps = {}
        for box, base, kids in find_repeats(nodes):
            comps[base] = [f[0] for f in make_component(ext, nodes, box, base, kids, dst, res_root)]
        open(os.path.join(dst, "scenes", os.path.splitext(sf)[0] + ".gd"), "w", encoding="utf-8").write(SCREEN_GD)
        ext.append('[ext_resource type="Script" path="%sscenes/%s.gd" id="screen_script"]' % (res_root, os.path.splitext(sf)[0]))
        nodes[0].props.append('script = ExtResource("screen_script")')
        open(os.path.join(dst, "scenes", sf), "w", encoding="utf-8").write(write(ext, nodes))
        report[sf] = {"components": comps, "buttons": [n.name for n in nodes if n.type == "Button" or n.instance]}
    if patch_project:
        pp = os.path.join(game, "project.godot")
        txt = open(pp).read() if os.path.exists(pp) else "config_version=5\n"
        src_proj = open(os.path.join(src, "project.godot")).read()
        w = re.search(r"viewport_width=(\d+)", src_proj).group(1)
        h = re.search(r"viewport_height=(\d+)", src_proj).group(1)
        want = {"window/size/viewport_width": w, "window/size/viewport_height": h,
                "window/stretch/mode": '"canvas_items"', "window/stretch/aspect": '"expand"'}
        if "[display]" not in txt:
            txt += "\n[display]\n"
        for k, v in want.items():
            if re.search(r"^%s=" % re.escape(k), txt, re.M):
                txt = re.sub(r"^%s=.*$" % re.escape(k), "%s=%s" % (k, v), txt, flags=re.M)
            else:
                txt = txt.replace("[display]\n", "[display]\n%s=%s\n" % (k, v), 1)
        open(pp, "w", encoding="utf-8").write(txt)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="output folder of uipipe (out_blessing …)")
    ap.add_argument("--game", required=True, help="Godot game project folder")
    ap.add_argument("--name", help="folder name under res://ui/ (default: src folder name)")
    ap.add_argument("--patch-project", action="store_true")
    a = ap.parse_args()
    name = a.name or os.path.basename(os.path.normpath(a.src)).replace("out_", "")
    import json
    print(json.dumps(install(a.src, a.game, name, a.patch_project), indent=1))


if __name__ == "__main__":
    main()
