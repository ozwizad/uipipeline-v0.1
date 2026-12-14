"""Render the generated Godot scene headless-with-xvfb and compare to the reference."""
import os
import subprocess

import cv2
import numpy as np


def render(godot, project, scene, out_png, size=(720, 1280)):
    env = dict(os.environ)
    subprocess.run([godot, "--headless", "--path", project, "--import"], capture_output=True, timeout=300, env=env)
    cmd = _xv(size) + [godot, "--path", project, "--rendering-driver",
           "opengl3", "--script", "res://shot.gd", "--", scene, out_png]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
    errs = [l for l in (p.stdout + p.stderr).splitlines() if l.startswith(("ERROR", "SCRIPT ERROR", "Parse Error"))
            and "audio" not in l and "alsa" not in l.lower() and "init_output_device" not in l and "status < 0" not in l]
    return errs


def compare(ref_png, render_png, out_png):
    from skimage.metrics import structural_similarity as ssim
    a = cv2.imread(ref_png)
    b = cv2.imread(render_png)
    b = cv2.resize(b, (a.shape[1], a.shape[0]))
    ga, gb = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    score, diff = ssim(ga, gb, full=True, data_range=255)
    heat = cv2.applyColorMap(((1 - diff) * 255).clip(0, 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    # drop in-game text differences: also report the score on a blurred version (structure/layout only)
    ba, bb = cv2.GaussianBlur(ga, (0, 0), 6), cv2.GaussianBlur(gb, (0, 0), 6)
    layout = ssim(ba, bb, data_range=255)
    sheet = np.hstack([a, b, heat])
    cv2.imwrite(out_png, sheet)
    return {"ssim": round(float(score), 3), "ssim_layout": round(float(layout), 3)}


def text_check(ref_png, render_png, placed):
    """Per text line: where the ink landed in the render vs the reference (px), its height/width ratio,
    colour distance (0-441, RGB) and whether OCR reads the same text back. Summary + per-line table."""
    import difflib
    from . import textstyle as ts
    from .detect import ocr_boxes
    b = cv2.imread(render_png)
    seen = ocr_boxes(b, 0.3)
    big = cv2.resize(b, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    for o in ocr_boxes(big, 0.3):  # second pass for small labels
        o["box"] = [v // 2 for v in o["box"]]
        seen.append(o)
    rows = []
    for p in placed:
        ink = p["ink"]
        h = ink[3] - ink[1]
        px, py = max(6, int(0.5 * h)), max(3, int(0.3 * h))
        box = [max(0, ink[0] - px), max(0, ink[1] - py), ink[2] + px, ink[3] + py]
        m = ts.measure(b, box, text=p["text"])
        if m:
            m, _ = ts.strip_icons(b, m, p["text"])
        want = p["text"].replace(" ", "").lower()
        cands = [o["text"] for o in seen if box[0] - 4 <= (o["box"][0] + o["box"][2]) / 2 <= box[2] + 4
                 and box[1] - 2 <= (o["box"][1] + o["box"][3]) / 2 <= box[3] + 2]
        scored = [(difflib.SequenceMatcher(None, c.replace(" ", "").lower(), want).ratio(), c) for c in cands]
        sim, read = max(scored) if scored else (0.0, "")
        r = {"text": p["text"], "read": read, "text_ok": round(sim, 2)}
        if m:
            ri = m["ink"]
            r.update({"dx": ri[0] - ink[0], "dy": ri[1] - ink[1], "dcx": round((ri[0] + ri[2] - ink[0] - ink[2]) / 2, 1),
                      "h_ratio": round((ri[3] - ri[1]) / max(1, h), 2), "w_ratio": round((ri[2] - ri[0]) / max(1, ink[2] - ink[0]), 2),
                      "dcol": round(float(np.linalg.norm(np.array(m["colour"]) - np.array(p["colour"])) * 255), 1)})
        rows.append(r)
    ok = [r for r in rows if "dy" in r]
    med = lambda k: round(float(np.median([abs(r[k]) for r in ok])), 2) if ok else None
    summ = {"lines": len(rows), "read_ok": sum(r["text_ok"] >= 0.8 for r in rows),
            "pos_err_px_median": round(float(np.median([max(abs(r["dcx"]), abs(r["dy"])) for r in ok])), 1) if ok else None,
            "size_err_median": round(float(np.median([abs(r["h_ratio"] - 1) for r in ok])), 3) if ok else None,
            "width_err_median": round(float(np.median([abs(r["w_ratio"] - 1) for r in ok])), 3) if ok else None,
            "colour_err_median": med("dcol")}
    return {"summary": summ, "lines": rows}


def residuals(ref_png, render_png, out_png, elements=(), min_area=1800):
    """Regions where the render still differs clearly from the reference, largest first. Each one is tagged
    with the spec element it overlaps (or None = something the spec does not describe yet: add it)."""
    a = cv2.imread(ref_png)
    b = cv2.resize(cv2.imread(render_png), (a.shape[1], a.shape[0]))
    la = cv2.cvtColor(a, cv2.COLOR_BGR2LAB).astype(np.float32)
    lb = cv2.cvtColor(b, cv2.COLOR_BGR2LAB).astype(np.float32)
    d = cv2.GaussianBlur(np.linalg.norm(la - lb, axis=2), (0, 0), 4)
    m = (d > 22).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lbl, st, _ = cv2.connectedComponentsWithStats(m, 8)
    out = []
    vis = a.copy()
    for i in range(1, n):
        x, y, w, h, ar = st[i]
        if ar < min_area:
            continue
        box = [int(x), int(y), int(x + w), int(y + h)]
        hit = None
        best = 0
        for eid, eb in elements:
            ix = max(0, min(box[2], eb[2]) - max(box[0], eb[0])) * max(0, min(box[3], eb[3]) - max(box[1], eb[1]))
            if ix > best:
                best, hit = ix, eid
        if best < 0.3 * w * h:
            hit = None
        out.append({"box": box, "area": int(ar), "mean_diff": round(float(d[lbl == i].mean()), 1), "element": hit})
        cv2.rectangle(vis, tuple(box[:2]), tuple(box[2:]), (0, 0, 255) if hit is None else (0, 200, 255), 2)
    out.sort(key=lambda r: -r["area"] * r["mean_diff"])
    cv2.imwrite(out_png, vis)
    return out[:20]


def audit(godot, project, scene, out_prefix):
    """Run the in-engine game-readiness audit (audit.gd) and return its JSON report."""
    import json
    import shutil
    shutil.copy(os.path.join(os.path.dirname(__file__), "audit.gd"), os.path.join(project, "audit.gd"))
    subprocess.run([godot, "--headless", "--path", project, "--import"], capture_output=True, timeout=300)
    cmd = _xv((1200, 2400)) + [godot, "--path", project, "--rendering-driver", "opengl3",
           "--script", "res://audit.gd", "--", scene, os.path.abspath(out_prefix)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    try:
        return json.load(open(out_prefix + ".json", encoding="utf-8"))
    except Exception:
        return {"error": (p.stdout + p.stderr)[-2000:]}


def _xv(size):
    """xvfb-run only on a Linux box without a display (Windows/macOS/desktop Linux: run Godot directly)"""
    import platform, shutil as _sh
    if platform.system() == "Linux" and not os.environ.get("DISPLAY") and _sh.which("xvfb-run"):
        return ["xvfb-run", "-a", "-s", "-screen 0 %dx%dx24" % tuple(size)]
    return []
