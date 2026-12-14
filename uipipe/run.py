"""One command per screen, short output, state on disk (so a new session reads one small file, not history).

python -m uipipe.run REF.png --name tavern [--work specs/refscreen] [--out /tmp/rs_tavern]
    draft spec if missing -> build -> look.png / compare.png -> state.json -> 10-15 line summary
python -m uipipe.run --status [--work specs/refscreen]          all screens, one line each
python -m uipipe.run --status --name tavern                    one screen's state

Full build log goes to OUT/build.log; read it only when the summary says FAILED.
state.json (next to the spec): {"stage", "spec", "out", "score", "look_at", "why", "worst", "warnings", "next", "history"}
Stages: draft -> built -> fixed (look_at empty) -> staged -> deployed.
"""
import contextlib, io, json, os, sys, time, traceback
os.environ.setdefault("LOGURU_LEVEL", "WARNING")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from . import config as _cfg
GODOT = _cfg.godot()
PROJECT = _cfg.project()


def _state_path(work, name):
    return os.path.join(work, "%s.state.json" % name)


def load_state(work, name):
    p = _state_path(work, name)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"stage": "new", "history": []}


def save_state(work, name, st):
    json.dump(st, open(_state_path(work, name), "w", encoding="utf-8"), indent=1)


def normalize_ref(src, dst, W=720, H=1280):
    """Gemini gives 768x1376 (or other sizes): scale to the 720 design width, centre-crop/pad to 1280 high"""
    import cv2
    im = cv2.imread(src)
    h, w = im.shape[:2]
    if (w, h) != (W, H):
        nh = int(round(h * W / float(w)))
        im = cv2.resize(im, (W, nh), interpolation=cv2.INTER_AREA)
        if nh >= H:
            o = (nh - H) // 2
            im = im[o:o + H]
        else:
            p = (H - nh) // 2
            im = cv2.copyMakeBorder(im, p, H - nh - p, 0, 0, cv2.BORDER_REPLICATE)
    cv2.imwrite(dst, im)


def look_crops(out, rep=None):
    """1:1 reference | render crops for flagged look_at items (worst instances first so multi-instance slots show
    the broken one, not the first two)."""
    import cv2, numpy as np
    if rep is None:
        rp = os.path.join(out, "report.json")
        if not os.path.exists(rp):
            return []
        rep = json.load(open(rp, encoding="utf-8"))
    ref = cv2.imread(os.path.join(out, "ref.png"))
    got = cv2.imread(os.path.join(out, "render.png"))
    if ref is None or got is None:
        return []
    H, W = ref.shape[:2]
    g = rep.get("grade", {})
    qmap = g.get("quality", {})
    rows = []
    for sid in g.get("look_at", []):
        if sid.startswith("sentence:"):
            sn = sid.split(":", 1)[1]
            boxes = rep.get("sentences", {}).get(sn, {}).get("inks", [])
        else:
            boxes = [i["ink"] for i in rep.get("slots", {}).get(sid, {}).get("inst", [])]
        qs = [x.get("q", 1.0) for x in qmap.get(sid, [])]
        order = sorted(range(len(boxes)), key=lambda idx: qs[idx] if idx < len(qs) else 1.0)
        bad = [idx for idx in order if (qs[idx] if idx < len(qs) else 0.0) < 0.7]
        pick = (bad or order)[:3 if bad else 2]
        for idx in pick:
            x0, y0, x1, y1 = [int(v) for v in boxes[idx]]
            x0, y0, x1, y1 = max(0, x0 - 6), max(0, y0 - 6), min(W, x1 + 6), min(H, y1 + 6)
            if x1 <= x0 or y1 <= y0:
                continue
            a, b = ref[y0:y1, x0:x1], got[y0:y1, x0:x1]
            pair = np.hstack([a, np.full((a.shape[0], 4, 3), 255, np.uint8), b])
            tag = "%s.%s" % (rep.get("name", ""), sid) + ("[%d]" % idx if len(boxes) > 1 else "")
            if idx < len(qs):
                tag += " %.2f" % qs[idx]
            tw = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.4, 1)[0][0] + 6
            if pair.shape[1] < tw:
                pair = cv2.copyMakeBorder(pair, 0, 0, 0, tw - pair.shape[1], cv2.BORDER_CONSTANT)
            lab = np.zeros((16, pair.shape[1], 3), np.uint8)
            cv2.putText(lab, tag, (2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1)
            rows.append(np.vstack([lab, pair]))
    return rows


def write_look(out, rep=None, png=None):
    import cv2, numpy as np
    rows = look_crops(out, rep=rep)
    dst = png or os.path.join(out, "look.png")
    if not rows:
        if os.path.exists(dst) and png is None:
            os.remove(dst)
        return None
    W = max(r.shape[1] for r in rows)
    sheet = np.vstack([cv2.copyMakeBorder(r, 0, 3, 0, W - r.shape[1], cv2.BORDER_CONSTANT) for r in rows])
    cv2.imwrite(dst, sheet)
    return dst


def diagnose_slot(rep, sid):
    """Turn already-measured grade numbers (read, edge, coverage, dx/dy, synth glyphs) into an actionable 1-liner."""
    g = rep.get("grade", {})
    qs = g.get("quality", {}).get(sid, [])
    warns = " | ".join(rep.get("warnings", []))
    if sid.startswith("sentence:"):
        sn = sid.split(":", 1)[1]
        sd = rep.get("sentences", {}).get(sn, {})
        if not qs:
            return 'no text measured -> check "area"'
        k = min(range(len(qs)), key=lambda i: qs[i].get("q", 1.0))
        qk = qs[k]
        fx = g.get("fix_sentences", {}).get(sn, {"dx": 0, "dy": 0})
        if qk.get("edge", 0) < 0.45:
            return 'low edge %.2f (ttf %.2f) -> check "area" or set "ttf"' % (qk.get("edge", 0), sd.get("score", 0))
        if abs(fx.get("dx", 0)) >= 2 or abs(fx.get("dy", 0)) >= 2:
            return 'residual shift (%+d,%+d), edge %.2f -> check "area" / "ttf"' % (fx["dx"], fx["dy"], qk.get("edge", 0))
        return 'OCR unread, edge %.2f -> check look.png; set "ttf" if font differs' % qk.get("edge", 0)
    sd = rep.get("slots", {}).get(sid, {})
    insts = sd.get("inst", [])
    if not insts or ("slot %s: nothing found" % sid) in warns:
        return 'nothing found -> add "rects" + "sample" (or widen "near")'
    if ("slot %s: no glyph source" % sid) in warns:
        return 'no glyph source cut -> add "sample" or "learn_from"'
    if not qs:
        return 'ungraded -> check compare.png'
    k = min(range(len(qs)), key=lambda i: qs[i].get("q", 1.0))
    qk = qs[k]
    edge, read = qk.get("edge", 0.0), qk.get("read")
    covs = g.get("coverage", {}).get(sid, [])
    cov = covs[k] if k < len(covs) else None
    fxs = g.get("fix", {}).get(sid, [])
    fx = fxs[k] if k < len(fxs) else {"dx": 0, "dy": 0}
    txt = (insts[k].get("text") or "") if k < len(insts) else ""
    gfi = rep.get("glyph_font", {}).get(sid, {})
    synth = sorted(set(txt.replace(" ", "")) & set(gfi.get("synth", [])))
    tag = ("[%d] " % k) if len(insts) > 1 else ""
    if not txt or edge < 0.38:
        return '%smissing/empty (edge %.2f) -> add "sample" (or widen "near")' % (tag, edge)
    if cov is not None and cov < 0.72:
        return '%sthin/pale (cov %.2f, edge %.2f) -> try "bold": 1' % (tag, cov, edge)
    if abs(fx.get("dx", 0)) >= 2 or abs(fx.get("dy", 0)) >= 2:
        return '%soffset (%+d,%+d px, edge %.2f) -> try "dx": %d, "dy": %d' % (tag, fx["dx"], fx["dy"], edge, -fx["dx"], -fx["dy"])
    if read is False and edge >= 0.80:
        return '%sOCR unread but edges match (edge %.2f) -> check look.png (tiny text often ok; else "learn_from")' % (tag, edge)
    if read is False and synth:
        return '%sOCR unread, edge %.2f (synth %s) -> add "learn_from" + "only_learned": true, or "sample"' % (tag, edge, "".join(synth))
    return '%sbad cut/spacing (read=%s, edge %.2f) -> try "learn_from" + "only_learned": true, or "track": -2..2' % (tag, read, edge)


def run(ref, name, work, out):
    from . import draft, refscreen as rs
    os.makedirs(work, exist_ok=True)
    st = load_state(work, name)
    spec_p = os.path.join(work, name + ".json")
    lines = []
    if not os.path.exists(spec_p):
        ref_local = os.path.join(work, name + "_ref.png")
        normalize_ref(ref, ref_local)
        dl = io.StringIO()
        with contextlib.redirect_stdout(dl), contextlib.redirect_stderr(dl):   # OCR model chatter
            s = draft.draft(ref_local, name, work)
        lines.append("draft: %d slots, %d suggested bars, %d taps, %d sentence blocks -> check %s_draft.png"
                     % (len(s["slots"]), len(s.get("_bars_suggested", [])), len(s.get("taps", [])), len(s.get("sentences", [])), name))
        st["stage"] = "draft"
    spec = json.load(open(spec_p, encoding="utf-8"))
    os.makedirs(out, exist_ok=True)
    log = io.StringIO()
    t = time.time()
    cwd = os.getcwd()
    os.chdir(work)
    try:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            rep = rs.build(spec, out, GODOT, PROJECT)
        ok = True
    except Exception as e:
        ok = False
        log.write(traceback.format_exc())
        err = str(e).splitlines()
    finally:
        os.chdir(cwd)
    open(os.path.join(out, "build.log"), "w", encoding="utf-8").write(log.getvalue())
    sec = round(time.time() - t)
    if not ok:
        st.update({"stage": "failed", "next": "fix the spec (see error) and run again"})
        st["history"].append({"t": time.strftime("%m-%d %H:%M"), "event": "failed"})
        save_state(work, name, st)
        print("\n".join(lines + ["FAILED after %ds:" % sec] + ["  " + l for l in err[:8]] + ["log: %s/build.log" % out]))
        return 1
    g = rep.get("grade", {})
    q = g.get("quality", {})
    worst = sorted((min(x["q"] for x in v), k) for k, v in q.items() if v)[:3]
    look = g.get("look_at", [])
    why = {s: diagnose_slot(rep, s) for s in look}
    look_p = write_look(out, rep=rep) if look else None
    pic = look_p or os.path.join(out, "compare.png")
    st.update({"stage": "fixed" if not look else "built", "spec": spec_p, "out": out, "score": g.get("screen"),
               "look_at": look, "why": why, "worst": [[k, round(v, 2)] for v, k in worst], "warnings": rep.get("warnings", [])[:5],
               "next": "stage for the game: python tools/deploy_stage.py %s STAGE" % out if not look
               else "read why above, open %s, fix only: %s" % (pic, ", ".join(look))})
    st["history"].append({"t": time.strftime("%m-%d %H:%M"), "event": st["stage"], "score": g.get("screen"), "sec": sec})
    st["history"] = st["history"][-10:]
    save_state(work, name, st)
    lines += ["%s: %s in %ds, screen %.3f" % (name, st["stage"], sec, g.get("screen") or 0),
              "look at: %s" % (", ".join(look) or "nothing")]
    for s in look:
        qs_ = q.get(s, [])
        qmin = min((x["q"] for x in qs_), default=0.0)
        lines.append("  %s (q %.2f): %s" % (s, qmin, why[s]))
    lines.append("worst: %s" % ", ".join("%s %.2f" % (k, v) for v, k in worst))
    if st["warnings"]:
        lines.append("warnings: %d (first: %s)" % (len(rep.get("warnings", [])), st["warnings"][0][:90]))
    lines += ["picture: %s%s" % (pic, " (full: %s)" % os.path.join(out, "compare.png") if look_p else ""),
              "next: %s" % st["next"]]
    print("\n".join(lines))
    return 0


def status(work, name=None):
    names = [name] if name else sorted(f[:-11] for f in os.listdir(work) if f.endswith(".state.json"))
    if not names:
        print("no screens yet")
    for n in names:
        st = load_state(work, n)
        if name:
            print(json.dumps({k: v for k, v in st.items() if k != "history"}, indent=1))
        else:
            print("%-14s %-8s %-6s look_at: %s" % (n, st.get("stage"), "%.3f" % st["score"] if st.get("score") else "-",
                                                    ",".join(st.get("look_at", [])) or "-"))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ref", nargs="?")
    ap.add_argument("--name")
    ap.add_argument("--work", default=os.path.join(ROOT, "specs", "refscreen"))
    ap.add_argument("--out")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        status(a.work, a.name)
    else:
        sys.exit(run(a.ref, a.name, os.path.abspath(a.work), os.path.abspath(a.out or _cfg.out_dir(a.name))))
