"""Put the look uipipe cut from a reference onto the game's EXISTING screen, without touching its logic.

The game's Merchant scene has its own node paths, signals and code-built cards; a new scene from the pipeline
cannot replace it. Restyle keeps the game's nodes and only changes how they look:

    python -m uipipe.restyle suggest <pipeline_out> <game> <scene.tscn> [--setup res://setup.gd] > bind.json
    python -m uipipe.restyle apply   <pipeline_out> <game> <scene.tscn> bind.json --name merchant

suggest: renders both scenes, pairs every styled pipeline node (panel, button, label) with the game node that sits
         at the same place (IoU of rects, same kind, text similarity for labels). Edit bind.json if a pair is wrong.
apply:   copies textures/fonts/theme into res://ui/<name>/, sets the theme on the scene root, gives each bound node
         its theme_type_variation and removes the old per-node style/font overrides that would hide it.
         Old files go to <game>/_backup/<time>/. Code-built nodes (cards made in GDScript) cannot be bound in the
         .tscn: they are listed in the result with the variation the script should set
         (node.theme_type_variation = &"Style_card").
"""
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import time

CONTAINERS = {"HBoxContainer", "VBoxContainer", "GridContainer", "MarginContainer", "PanelContainer", "CenterContainer",
              "ScrollContainer", "BoxContainer", "FlowContainer", "HFlowContainer", "VFlowContainer", "AspectRatioContainer"}
KIND = {"Panel": "panel", "PanelContainer": "panel", "NinePatchRect": "panel", "Button": "button", "TextureButton": "button",
        "Label": "label", "RichTextLabel": "label"}


def dump(godot, project, scene, setup=None):
    gd = os.path.join(project, "uipipe_dump.gd")
    shutil.copy(os.path.join(os.path.dirname(__file__), "dump.gd"), gd)
    out = os.path.join(project, ".uipipe_dump.json")
    try:
        subprocess.run([godot, "--headless", "--path", project, "--import"], capture_output=True, timeout=300)
        subprocess.run(_xv((720, 1280)) + [godot, "--path", project, "--rendering-driver", "opengl3", "--resolution", "720x1280",
                        "--script", "res://uipipe_dump.gd", "--", scene, out, setup or ""], capture_output=True, timeout=300)
        return json.load(open(out, encoding="utf-8"))
    finally:
        for p in (gd, out):
            if os.path.exists(p):
                os.remove(p)


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def suggest(src_nodes, game_nodes, min_iou=0.35):
    """Greedy best pairs. Labels: text similarity counts as much as place (game labels are often wider boxes)."""
    pairs = []
    for s in src_nodes:
        k = KIND.get(s["class"])
        if not k or (not s.get("variation") and k != "image"):
            continue
        for g in game_nodes:
            if KIND.get(g["class"]) != k or g["path"] in ("", "."):
                continue
            sc = iou(s["rect"], g["rect"])
            if k == "label":
                t = difflib.SequenceMatcher(None, s.get("text", "").upper(), g.get("text", "").upper()).ratio()
                sc = 0.5 * sc + 0.5 * t
            if sc >= min_iou * (0.8 if k == "label" else 1):
                pairs.append((sc, s, g))
    pairs.sort(key=lambda p: -p[0])
    game_by = {g["path"]: g for g in game_nodes}
    used_s, used_g, out = set(), set(), []
    for sc, s, g in pairs:
        if s["path"] in used_s or g["path"] in used_g:
            continue
        used_s.add(s["path"])
        used_g.add(g["path"])
        par = g["path"].rsplit("/", 1)[0] if "/" in g["path"] else "."
        pg = game_by.get(par)
        out.append({"node": g["path"], "variation": s["variation"], "kind": KIND[g["class"]], "score": round(sc, 2),
                    "code_built": not g.get("owned", True), "from": s["path"], "src_rect": s["rect"], "game_rect": g["rect"],
                    "parent": par, "parent_class": pg["class"] if pg else "Control", "parent_rect": pg["rect"] if pg else [0, 0, 720, 1280]})
    # pipeline styles that found no scene node: probably drawn by code (cards in a loop)
    unbound = sorted({s["variation"] for s in src_nodes if s.get("variation") and s["path"] not in used_s and KIND.get(s["class"])})
    out = [o for o in out if o["variation"] or o["kind"] == "image"]
    # containers that hold bound nodes but are not bound themselves (BottomRow holding REROLL and LEAVE): their
    # place comes from the union of their children's reference rects
    holders = {}
    for b in out:
        if b["parent_class"] in CONTAINERS and not b["code_built"]:
            par = b["parent"]
            while True:  # BannerRow > QuoteBox > QuoteLabel: the row is what sits in the free layout
                gp = par.rsplit("/", 1)[0] if "/" in par else "."
                if game_by.get(gp, {"class": "Control"})["class"] in CONTAINERS:
                    par = gp
                else:
                    break
            holders.setdefault(par, []).append((b["src_rect"], b["game_rect"]))
    moves = []
    for par, rects in holders.items():
        pg = game_by.get(par)
        if not pg or any(o["node"] == par for o in out):
            continue
        gp = par.rsplit("/", 1)[0] if "/" in par else "."
        gpg = game_by.get(gp)
        # move the row as a whole so its bound children land where the reference has them; keep its size
        # (the row also holds things the pipeline did not style, e.g. the merchant portrait)
        dy = sorted(sr[1] - gr[1] for sr, gr in rects)[len(rects) // 2]
        dx = sorted(sr[0] - gr[0] for sr, gr in rects)[len(rects) // 2] if pg["rect"][2] - pg["rect"][0] < 0.8 * 720 else 0
        r = pg["rect"]
        moves.append({"node": par, "src_rect": [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy], "parent_rect": gpg["rect"] if gpg else [0, 0, 720, 1280]})
    return {"bind": out, "unbound_variations": unbound, "move": moves}


OVERRIDE = re.compile(r"^theme_override_(styles|fonts|font_sizes|colors|constants)/[^=]+= .*$")


POS = re.compile(r"^(layout_mode|anchors_preset|anchor_(left|top|right|bottom)|offset_(left|top|right|bottom)|grow_(horizontal|vertical)) = ")


def _place(lines, rect, prect):
    """Absolute place inside a non-container parent: top-left anchors, offsets = reference rect - parent origin."""
    lines = [l for l in lines if not POS.match(l)]
    x0, y0 = rect[0] - prect[0], rect[1] - prect[1]
    ins = ["layout_mode = 1", "anchors_preset = 0", "offset_left = %.1f" % x0, "offset_top = %.1f" % y0,
           "offset_right = %.1f" % (x0 + rect[2] - rect[0]), "offset_bottom = %.1f" % (y0 + rect[3] - rect[1])]
    return lines[:1] + ins + lines[1:]


def apply(src, game, scene, bind, name, layout=False):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bdir = os.path.join(game, "_backup", stamp)
    dst = os.path.join(game, "ui", name)
    os.makedirs(bdir, exist_ok=True)
    # 1. assets + theme, paths moved under res://ui/<name>/
    for sub in ("assets/ui/ninepatch", "assets/ui/icons", "assets/fonts"):
        sd = os.path.join(src, sub)
        if os.path.isdir(sd):
            os.makedirs(os.path.join(dst, sub), exist_ok=True)
            for f in os.listdir(sd):
                if not f.endswith(".import"):
                    shutil.copy(os.path.join(sd, f), os.path.join(dst, sub, f))
    th = open(os.path.join(src, "themes/theme.tres")).read().replace('path="res://assets/', 'path="res://ui/%s/assets/' % name)
    # Panels drawn as containers need content margins (a Panel has none): use ~60% of the texture margin
    def add_content(m):
        block = m.group(0)
        if "content_margin_left" in block:
            return block
        tm = {k: float(v) for k, v in re.findall(r"texture_margin_(\w+) = ([\d.]+)", block)}
        extra = "".join("content_margin_%s = %.1f\n" % (k, max(6.0, 0.6 * v)) for k, v in tm.items())
        return block.rstrip("\n") + "\n" + extra + "\n"
    th = re.sub(r'\[sub_resource type="StyleBoxTexture" id="sb_[^"\n]+"\]\n(?:[^\[]*\n)', add_content, th)
    # a variation that does not set outline/shadow inherits the GAME theme's (Merge Fate: black outline on every
    # Label) and dark quote text turned into a smudge: state them explicitly (restyle lesson)
    for v in sorted(set(re.findall(r"^(Role_\w+|Btn_\w+)/base_type", th, flags=re.M))):
        if "%s/constants/outline_size" % v not in th:
            th += "%s/constants/outline_size = 0\n" % v
        if v.startswith("Role_") and "%s/constants/shadow_outline_size" % v not in th:
            th += "%s/colors/font_shadow_color = Color(0, 0, 0, 0)\n" % v
    os.makedirs(os.path.join(dst, "themes"), exist_ok=True)
    open(os.path.join(dst, "themes", "theme.tres"), "w", encoding="utf-8").write(th)
    # 2. scene: theme on the root, variations on bound nodes, old overrides off
    sp = os.path.join(game, scene.replace("res://", ""))
    shutil.copy(sp, os.path.join(bdir, os.path.basename(sp)))
    txt = open(sp).read()
    blocks = re.split(r"(?=^\[)", txt, flags=re.M)
    ext_id = "uipipe_theme_%s" % name
    root_name = None
    by_path = {b["node"]: b for b in bind["bind"] if not b.get("code_built")}
    moves = {m["node"]: m for m in bind.get("move", [])} if layout else {}
    out = []
    for b in blocks:
        m = re.match(r'\[node name="([^"]+)" type="[^"]+"(?: parent="([^"]*)")?', b)
        if m:
            nm, parent = m.group(1), m.group(2)
            path = nm if parent in (None,) else (nm if parent == "." else parent + "/" + nm)
            if parent is None:
                root_name = nm
                lines = b.rstrip("\n").split("\n")
                lines = [l for l in lines if not l.startswith("theme = ")]
                lines.insert(1, 'theme = ExtResource("%s")' % ext_id)
                b = "\n".join(lines) + "\n\n"
            elif path in by_path and by_path[path]["variation"]:
                bd = by_path[path]
                keep = []
                for l in b.rstrip("\n").split("\n"):
                    if l.startswith("theme_type_variation") or OVERRIDE.match(l) and not l.startswith("theme_override_constants/separation") \
                            and not l.startswith("theme_override_constants/margin_") and not l.startswith("theme_override_constants/icon_max_width"):
                        continue
                    keep.append(l)
                keep.insert(1, 'theme_type_variation = &"%s"' % bd["variation"])
                if layout and bd.get("parent_class") not in CONTAINERS:
                    keep = _place(keep, bd["src_rect"], bd["parent_rect"])
                b = "\n".join(keep) + "\n\n"
            elif path in moves:
                b = "\n".join(_place(b.rstrip("\n").split("\n"), moves[path]["src_rect"], moves[path]["parent_rect"])) + "\n\n"
        out.append(b)
    txt = "".join(out)
    head_end = txt.index("\n[", txt.index("[gd_scene")) + 1
    txt = txt[:head_end] + '[ext_resource type="Theme" path="res://ui/%s/themes/theme.tres" id="%s"]\n' % (name, ext_id) + txt[head_end:]
    txt = re.sub(r"load_steps=\d+ ", "", txt)
    open(sp, "w", encoding="utf-8").write(txt)
    code = [b for b in bind["bind"] if b.get("code_built")]
    return {"scene": sp, "backup": bdir, "bound": len(by_path), "code_built": code, "unbound_variations": bind.get("unbound_variations", [])}


def _apply_layout_only(sp, bind):
    txt = open(sp).read()
    by_path = {b["node"]: b for b in bind["bind"] if not b.get("code_built")}
    moves = {m["node"]: m for m in bind.get("move", [])}
    out = []
    for b in re.split(r"(?=^\[)", txt, flags=re.M):
        m = re.match(r'\[node name="([^"]+)" type="[^"]+" parent="([^"]*)"', b)
        if m:
            path = m.group(1) if m.group(2) == "." else m.group(2) + "/" + m.group(1)
            bd = by_path.get(path)
            if bd and bd.get("parent_class") not in CONTAINERS:
                b = "\n".join(_place(b.rstrip("\n").split("\n"), bd["src_rect"], bd["parent_rect"])) + "\n\n"
            elif path in moves:
                b = "\n".join(_place(b.rstrip("\n").split("\n"), moves[path]["src_rect"], moves[path]["parent_rect"])) + "\n\n"
        out.append(b)
    open(sp, "w", encoding="utf-8").write("".join(out))


def reflow(godot, game, scene, setup, gap=4, H=1280, margin=8):
    """After placing nodes at the reference's rects: the game's content is not the reference's (24 merge slots, not 12;
    cards with names and stats), so a node can need more room than its reference box. Grow each placed top-level
    node to its minimum size and push the ones below it down; if the column no longer fits the screen, take the
    space back from the gaps. Lesson (Merchant restyle): blind placement hid the RATIONS row and overlapped the
    merge grid with REROLL/LEAVE."""
    nodes = dump(godot, game, scene, setup)
    by = {n["path"]: n for n in nodes}
    sp = os.path.join(game, scene.replace("res://", ""))
    txt = open(sp).read()
    placed = re.findall(r'\[node name="([^"]+)" type="[^"]+" parent="([^"]+)"\]\n(?:[^\[]*?)anchors_preset = 0\n', txt)
    groups = {}
    for nm, parent in placed:
        path = nm if parent == "." else parent + "/" + nm
        if path in by and by.get(parent, {"class": "Control"})["class"] not in CONTAINERS:
            groups.setdefault(parent, []).append(path)
    changes = {}
    conflicts = []
    for parent, paths in groups.items():
        sib = [n for n in nodes if n["path"].rsplit("/", 1)[0] == parent and n["owned"]
               and (n["rect"][3] - n["rect"][1]) < 0.7 * H and n["class"] not in ("Polygon2D", "Line2D")]
        sib.sort(key=lambda n: n["rect"][1])
        prect = by.get(parent, {"rect": [0, 0, 720, H]})["rect"]
        # a header drawn on top of its panel in the reference (SHOP on the shop panel) rides with that panel
        attached = {}
        for a in sib:
            for b in sib:
                if a is not b and (b["rect"][2] - b["rect"][0]) * (b["rect"][3] - b["rect"][1]) > 3 * (a["rect"][2] - a["rect"][0]) * (a["rect"][3] - a["rect"][1]) \
                        and a["rect"][0] >= b["rect"][0] - 4 and a["rect"][2] <= b["rect"][2] + 4 and a["rect"][1] >= b["rect"][1] - 4 and a["rect"][3] <= b["rect"][3] + 4:
                    attached[a["path"]] = b["path"]
                    break
        sib = [n for n in sib if n["path"] not in attached]
        rows = []  # (x0, x1, bottom)
        new = {}
        for n in sib:
            x0, y0, x1, y1 = n["rect"]
            h = max(y1 - y0, n["min"][1])
            top = y0
            for rx0, rx1, rb in rows:
                if rx0 < x1 - 4 and rx1 > x0 + 4:
                    top = max(top, rb + gap)
            new[n["path"]] = [x0, top, x1, top + h]
            rows.append((x0, x1, top + h))
        for a, host in attached.items():
            if host in new:
                d = new[host][1] - by[host]["rect"][1]
                r = by[a]["rect"]
                new[a] = [r[0], r[1] + d, r[2], r[3] + d]
        bottom = max(r[3] for r in new.values()) if new else 0
        if bottom > H - margin:  # take it back from the gaps between rows, top to bottom
            excess = bottom - (H - margin)
            order = sorted(new, key=lambda p: new[p][1])
            gaps = []
            for i in range(1, len(order)):
                g_ = new[order[i]][1] - max(new[o][3] for o in order[:i])
                gaps.append(max(0, g_ - 2))
            free = sum(gaps)
            k = min(1.0, excess / free) if free else 0
            shift = 0
            for i, p in enumerate(order):
                if i:
                    shift += gaps[i - 1] * k
                r = new[p]
                new[p] = [r[0], r[1] - shift, r[2], r[3] - shift]
            if excess > free:
                need = [(p, round(max(by[p]["min"][1], by[p]["rect"][3] - by[p]["rect"][1])), round(by[p]["rect"][3] - by[p]["rect"][1]))
                        for p in order if by[p]["min"][1] > by[p]["rect"][3] - by[p]["rect"][1] + 1]
                conflicts.append({"parent": parent, "over_by_px": round(excess - free),
                                  "needs_more_than_reference": [{"node": p, "needs": n_, "reference_gives": g_} for p, n_, g_ in need]})
                continue
        for p, r in new.items():
            if r != by[p]["rect"]:
                changes[p] = (r, prect)
    if conflicts:
        return {"conflicts": conflicts}
    blocks = re.split(r"(?=^\[)", txt, flags=re.M)
    out = []
    for b in blocks:
        m = re.match(r'\[node name="([^"]+)" type="[^"]+" parent="([^"]*)"', b)
        if m:
            path = m.group(1) if m.group(2) == "." else m.group(2) + "/" + m.group(1)
            if path in changes:
                r, pr = changes[path]
                b = "\n".join(_place(b.rstrip("\n").split("\n"), r, pr)) + "\n\n"
        out.append(b)
    open(sp, "w", encoding="utf-8").write("".join(out))
    return {"moved": {p: [round(v) for v in r] for p, (r, _) in changes.items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("suggest", "apply"):
        p = sub.add_parser(c)
        p.add_argument("src")
        p.add_argument("game")
        p.add_argument("scene")
        if c == "apply":
            p.add_argument("bind")
            p.add_argument("--name", required=True)
            p.add_argument("--layout", action="store_true", help="also move bound nodes (and their holder rows) to the reference's places, then reflow so the game's content fits")
        p.add_argument("--godot", default=os.environ.get("GODOT", "godot"))
        p.add_argument("--setup")
    a = ap.parse_args()
    if a.cmd == "suggest":
        src_nodes = dump(a.godot, a.src, open(os.path.join(a.src, "project.godot")).read().split('run/main_scene="')[1].split('"')[0])
        game_nodes = dump(a.godot, a.game, a.scene, a.setup)
        print(json.dumps(suggest(src_nodes, game_nodes), indent=1))
    else:
        bind = json.load(open(a.bind, encoding="utf-8"))
        r = apply(a.src, a.game, a.scene, bind, a.name, False)
        if a.layout:
            sp = os.path.join(a.game, a.scene.replace("res://", ""))
            styled = open(sp).read()
            shutil.copy(sp + "", sp + ".uipipe_styled")
            apply(a.src, a.game, a.scene, bind, a.name, True) if False else None
            # place on top of the styled scene (no second backup)
            txt = styled
            open(sp, "w", encoding="utf-8").write(txt)
            _apply_layout_only(sp, bind)
            rf = reflow(a.godot, a.game, a.scene, a.setup)
            if "conflicts" in rf:  # the game's content does not fit the reference's boxes: keep the game's layout
                open(sp, "w", encoding="utf-8").write(styled)
                rf["kept_game_layout"] = True
            os.remove(sp + ".uipipe_styled")
            r["layout"] = rf
        print(json.dumps(r, indent=1))


if __name__ == "__main__":
    main()


def _xv(size):
    """xvfb-run only on a Linux box without a display (Windows/macOS/desktop Linux: run Godot directly)"""
    import platform, shutil as _sh
    if platform.system() == "Linux" and not os.environ.get("DISPLAY") and _sh.which("xvfb-run"):
        return ["xvfb-run", "-a", "-s", "-screen 0 %dx%dx24" % tuple(size)]
    return []
