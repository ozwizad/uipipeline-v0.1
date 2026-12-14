"""Stage an engine output for the game (roadmap 11), ready to commit to the PC in one step.

python tools/deploy_stage.py OUT_DIR STAGE_DIR [--scene scenes/Tavern.tscn] [--game GAME_DIR] [--script SCRIPT.gd]

Writes STAGE_DIR/<res path>/... for every texture, font, the _ref.tscn and the helper _ref.gd, exactly where the
spec's res_dir / font_dir say, plus STAGE_DIR/manifest.json:
  {"files": [res paths], "backup": [res paths that already exist in the game and must be backed up first],
   "scene": optional game scene to (re)generate with tools/refscreen_to_game.py,
   "binding_warnings": mismatches between the game script's slot/bar/tap/sentence calls and the built spec}
"backup" (and automatic game script check) are filled when --game PATH is given (or pass --script PATH directly).
Nothing here writes into the game: the agent backs up the listed files, then commits STAGE_DIR as is.
"""
import json, os, re, shutil, sys


def _find_script(scene, game, script):
    if script:
        if os.path.exists(script):
            return script
        if game and os.path.exists(os.path.join(game, script.replace("res://", ""))):
            return os.path.join(game, script.replace("res://", ""))
        return script
    if not (game and scene):
        return None
    scn_p = os.path.join(game, scene.replace("res://", ""))
    if os.path.exists(scn_p):
        m = re.search(r'\[ext_resource [^\]]*type="Script"[^\]]*path="res://([^"]+)"', open(scn_p, encoding="utf-8").read())
        if m and not m.group(1).endswith("_ref.gd"):
            gp = os.path.join(game, m.group(1))
            if os.path.exists(gp):
                return gp
    cand = os.path.splitext(scn_p)[0] + ".gd"
    return cand if os.path.exists(cand) else None


def check_bindings(out, rep, script_path, game_scene_path=None):
    """Verify every slot/bar/tap/selected/sentence id (and $Stage/<node>) used by a game .gd script exists in OUT."""
    if not script_path or not os.path.exists(script_path):
        return []
    name = rep["name"]
    tscn_p = os.path.join(out, "%s_ref.tscn" % name)
    tscn = open(tscn_p, encoding="utf-8").read() if os.path.exists(tscn_p) else ""
    stage_nodes = set(re.findall(r'\[node name="([^"]+)"[^\]]*parent="Stage"\]', tscn))
    extra_nodes = set()
    if game_scene_path and os.path.exists(game_scene_path):
        extra_nodes = set(re.findall(r'\[node name="([^"]+)"[^\]]*parent="Stage"\]', open(game_scene_path, encoding="utf-8").read()))
    have = {
        "slot": {k for k, v in rep.get("slots", {}).items() if v.get("inst")},
        "empty_slot": {k for k, v in rep.get("slots", {}).items() if not v.get("inst")},
        "bar": {k for k, v in rep.get("bars", {}).items() if v},
        "tap": {m.group(1) for m in (re.match(r"^(.+)_tap_\d+$", n) for n in stage_nodes) if m},
        "selected": set(rep.get("select_frames", {}).keys()) | {
            m.group(1) for m in (re.match(r"^(.+?)(?:_\d+_sel|_sel_\d+)$", n) for n in stage_nodes) if m
        },
        "sentence": set(rep.get("sentences", {}).keys()),
    }
    raw = open(script_path, encoding="utf-8").read()
    code = "\n".join(l.split("#", 1)[0] for l in raw.splitlines())
    calls = [
        ("slot", r'(?<!\w)(?:slot|set_slot)\(\s*["\']([^"\']+)["\']'),
        ("bar", r'(?<!\w)set_bar\(\s*["\']([^"\']+)["\']'),
        ("tap", r'(?<!\w)(?:tap|set_tap_state)\(\s*["\']([^"\']+)["\']'),
        ("selected", r'(?<!\w)set_selected\(\s*["\']([^"\']+)["\']'),
        ("sentence", r'(?<!\w)(?:sentence|set_sentence)\(\s*["\']([^"\']+)["\']'),
    ]
    # also catch `for id in ["relic", "fang"]: ... slot(id)` style loops
    loop_vars = {m.group(1): re.findall(r'["\']([^"\']+)["\']', m.group(2))
                 for m in re.finditer(r'\bfor\s+(\w+)\s+in\s+\[([^\]]+)\]', code)}
    warns = []
    label = os.path.basename(script_path)
    for kind, pat in calls:
        used = list(dict.fromkeys(re.findall(pat, code)))
        if kind == "slot":
            for lv, vals in loop_vars.items():
                if re.search(r'(?<!\w)(?:slot|set_slot)\(\s*%s\b' % re.escape(lv), code):
                    used.extend(v for v in vals if v not in used)
        for uid in used:
            if kind == "slot" and uid in have["empty_slot"]:
                warns.append("%s: slot '%s' is in spec but matched 0 instances on reference" % (label, uid))
            elif uid not in have[kind]:
                opts = ", ".join(sorted(have[kind])) or "none"
                warns.append("%s: %s '%s' not in spec (have: %s)" % (label, kind, uid, opts))
    all_nodes = stage_nodes | extra_nodes
    lower_map = {n.lower(): n for n in stage_nodes}
    for nd in dict.fromkeys(re.findall(r'\$(?:Ref/)?Stage/([A-Za-z0-9_]+)', code)):
        if nd in all_nodes:
            continue
        if nd.lower() in lower_map:
            warns.append("%s: $Stage/%s case mismatch (scene has $Stage/%s)" % (label, nd, lower_map[nd.lower()]))
        elif not game_scene_path or re.search(r'_(?:tap|art|sel)_\d+$|_\d+$', nd):
            warns.append("%s: $Stage/%s not found in %s_ref.tscn" % (label, nd, name))
    return warns


def stage(out, dst, scene=None, game=None, script=None):
    rep = json.load(open(os.path.join(out, "report.json"), encoding="utf-8"))
    sp = rep.get("spec_paths") or {}
    name = rep["name"]
    rd = sp.get("res_dir") or rep.get("res_dir") or "res://assets/ui/%s_ref" % name
    fd = sp.get("font_dir") or rep.get("font_dir") or "res://assets/fonts/%s_ref" % name
    files = []
    def put(src, res):
        rel = res.replace("res://", "")
        p = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        shutil.copy(src, p)
        files.append(res)
    for f in sorted(os.listdir(os.path.join(out, "ui"))):
        put(os.path.join(out, "ui", f), "%s/%s" % (rd, f))
    for f in sorted(os.listdir(os.path.join(out, "fonts"))):
        put(os.path.join(out, "fonts", f), "%s/%s" % (fd, f))
    for f in ("%s_ref.tscn" % name, "%s_ref.gd" % name):
        if os.path.exists(os.path.join(out, f)):
            put(os.path.join(out, f), "%s/%s" % (rd, f))
    backup = [r for r in files if game and os.path.exists(os.path.join(game, r.replace("res://", "")))]
    scn_p = os.path.join(game, scene.replace("res://", "")) if (scene and game) else None
    if scn_p and os.path.exists(scn_p):
        backup.append("res://" + scene.replace("res://", ""))
    scr_p = _find_script(scene, game, script)
    bwarns = check_bindings(out, rep, scr_p, game_scene_path=scn_p) if scr_p else None
    man = {"screen": name, "files": files, "backup": backup if game else None, "scene": scene,
           "script_checked": scr_p if (scr_p and os.path.exists(scr_p)) else None, "binding_warnings": bwarns,
           "note": "back up every 'backup' path (or all of 'files' if backup is null) before committing"}
    json.dump(man, open(os.path.join(dst, "manifest.json"), "w", encoding="utf-8"), indent=1)
    print("%d files staged, %s to back up" % (len(files), len(backup) if game else "unknown (no --game)"))
    if scr_p and not os.path.exists(scr_p):
        print("WARN script not found: %s" % scr_p)
    elif bwarns:
        for w in bwarns:
            print("WARN " + w)
    elif scr_p:
        print("bindings ok: %s" % os.path.basename(scr_p))
    return man


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    stage(a[0], a[1], scene=opt("--scene"), game=opt("--game"), script=opt("--script"))
