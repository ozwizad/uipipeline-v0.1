"""Collect the glyph fonts and icons of finished screens into the shared kit, so new screens reuse them instead
of cutting them again. python tools/kit_export.py OUT_DIR... [--kit kits/merge_fate/refkit]
OUT_DIR = a refscreen output (has report.json, fonts/, ui/)."""
import json, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def export(outs, kit):
    os.makedirs(os.path.join(kit, "fonts"), exist_ok=True)
    os.makedirs(os.path.join(kit, "icons"), exist_ok=True)
    idx_p = os.path.join(kit, "kit.json")
    idx = json.load(open(idx_p, encoding="utf-8")) if os.path.exists(idx_p) else {"fonts": {}, "icons": {}}
    for out in outs:
        rep = json.load(open(os.path.join(out, "report.json"), encoding="utf-8"))
        name = rep["name"]
        for sid, gf in rep.get("glyph_font", {}).items():
            src = os.path.join(out, "fonts", "%s_%s" % (name, sid))
            if not os.path.exists(src + ".fnt"):
                continue
            key = "%s_%s" % (name, sid)
            shutil.copy(src + ".png", os.path.join(kit, "fonts", key + ".png"))
            shutil.copy(src + ".fnt", os.path.join(kit, "fonts", key + ".fnt"))
            inst = rep["slots"][sid]["inst"]
            idx["fonts"][key] = {"cap": gf["cap"], "size": gf["size"], "dark": bool(inst and inst[0]["dark"]),
                                 "colour": inst[0]["colour"] if inst else None,
                                 "chars": sorted(set(re.findall(r"char id=(\d+)", open(src + ".fnt").read()))),
                                 "spacing": rep.get("spacing", {}).get(sid)}
        for f in os.listdir(os.path.join(out, "ui")):
            if f.startswith("ic_"):
                key = "%s_%s" % (name, f[3:-4])
                shutil.copy(os.path.join(out, "ui", f), os.path.join(kit, "icons", key + ".png"))
                idx["icons"][key] = {"from": name}
    json.dump(idx, open(idx_p, "w", encoding="utf-8"), indent=1)
    print("kit: %d fonts, %d icons" % (len(idx["fonts"]), len(idx["icons"])))


if __name__ == "__main__":
    a = sys.argv[1:]
    kit = os.path.join(ROOT, "kits", "merge_fate", "refkit")
    if "--kit" in a:
        kit = a[a.index("--kit") + 1]
        a = [x for x in a if x not in ("--kit", kit)]
    export(a, kit)
