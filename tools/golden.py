"""Golden screens: rebuild every finished screen and compare its grade with the frozen one.
python tools/golden.py [--update] [names...]   (exit 1 when any slot or the screen drops more than TOL)"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from uipipe import refscreen as rs

SPECS = os.path.join(ROOT, "specs", "refscreen")
GOLD = os.path.join(SPECS, "golden.json")
from uipipe import config as _cfg
GODOT = _cfg.godot()
PROJECT = _cfg.project()
TOL = 0.01


def run(name):
    os.chdir(SPECS)
    sp = json.load(open(name + ".json", encoding="utf-8"))
    t = time.time()
    rep = rs.build(sp, os.path.join(_cfg.TMP, "golden_" + name), GODOT, PROJECT)
    g = rep.get("grade", {})
    q = {k: [x["q"] for x in v] for k, v in g.get("quality", {}).items()}
    return {"screen": g.get("screen"), "slots": g.get("slots", {}), "quality": q, "look_at": g.get("look_at", []),
            "sec": round(time.time() - t, 1)}


def main():
    upd = "--update" in sys.argv
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or ["barracks", "hamlet", "map", "barracks_draft"]
    gold = json.load(open(GOLD, encoding="utf-8")) if os.path.exists(GOLD) else {}
    bad = []
    for n in names:
        r = run(n)
        old = gold.get(n)
        line = "%-9s screen %.3f  %5.1fs" % (n, r["screen"] or 0, r["sec"])
        if old and not upd:
            if (r["screen"] or 0) < old["screen"] - TOL:
                bad.append("%s screen %.3f < %.3f" % (n, r["screen"], old["screen"]))
            for sid, vals in old["slots"].items():
                new = r["slots"].get(sid)
                if not new or min(new) < min(vals) - TOL:
                    bad.append("%s.%s %s < %s" % (n, sid, new, vals))
            for sid, vals in old.get("quality", {}).items():
                new = r["quality"].get(sid)
                if not new or min(new) < min(vals) - 0.03:
                    bad.append("%s.%s quality %s < %s" % (n, sid, new, vals))
            better = [s for s, v in r["slots"].items() if s in old["slots"] and v and min(v) > min(old["slots"][s]) + TOL]
            line += ("  better: " + ",".join(better)) if better else ""
        print(line + ("  look_at: " + ",".join(r["look_at"]) if r["look_at"] else ""))
        if upd or not old:
            gold[n] = r
    if upd or any(n not in gold for n in names) or not os.path.exists(GOLD):
        json.dump(gold, open(GOLD, "w", encoding="utf-8"), indent=1)
    for b in bad:
        print("WORSE", b)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
