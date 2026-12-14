"""Many screens in one go: python tools/batch.py REF_DIR OUT_DIR
For every <name>.png in REF_DIR: uses REF_DIR/<name>.json if it exists, otherwise writes a draft spec first
(uipipe.draft). Builds each screen and prints one table + the 3 worst slots, so attention goes only there."""
import json, os, sys, time, traceback
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from uipipe import refscreen as rs, draft

from uipipe import config as _cfg
GODOT = _cfg.godot()
PROJECT = _cfg.project()


def main(ref_dir, out_dir):
    rows, worst = [], []
    for f in sorted(os.listdir(ref_dir)):
        if not f.endswith(".png") or f.endswith("_draft.png"):
            continue
        name = os.path.splitext(f)[0].replace("_ref", "")
        os.chdir(ref_dir)
        sp_path = os.path.join(ref_dir, name + ".json")
        made = not os.path.exists(sp_path)
        if made:
            draft.draft(f, name, ref_dir)
        t = time.time()
        try:
            rep = rs.build(json.load(open(sp_path, encoding="utf-8")), os.path.join(out_dir, name), GODOT, PROJECT)
            g = rep.get("grade", {})
            rows.append((name, "draft" if made else "spec", g.get("screen"), ",".join(g.get("look_at", [])), round(time.time() - t)))
            for sid, qs in g.get("quality", {}).items():
                worst.append((min(q["q"] for q in qs), name, sid))
        except Exception as e:
            rows.append((name, "draft" if made else "spec", None, "FAILED: %s" % str(e).splitlines()[0], round(time.time() - t)))
            traceback.print_exc()
    print("\n%-12s %-6s %-7s %-5s %s" % ("screen", "spec", "score", "sec", "look at"))
    for n, k, sc, la, sec in rows:
        print("%-12s %-6s %-7s %-5s %s" % (n, k, "%.3f" % sc if sc else "-", sec, la))
    print("\nworst slots:", ", ".join("%s.%s %.2f" % (n, s, q) for q, n, s in sorted(worst)[:3]))


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
