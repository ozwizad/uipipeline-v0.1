"""python -m uipipe.doctor [--quick]
Checks this machine can run the engine and that it produces the same result as the reference machine:
Python packages, Godot 4, fonts, OCR models, then (unless --quick) builds Hamlet and compares with golden.json.
Prints one line per check and a final OK / NOT OK. Exit code 0 only if everything passed."""
import importlib, json, os, sys, time

from . import config

NEED = [("cv2", "opencv-python"), ("numpy", "numpy"), ("PIL", "pillow"), ("skimage", "scikit-image"),
        ("rapidocr_onnxruntime", "rapidocr_onnxruntime==1.2.3"), ("onnxocr", "onnxocr==4.0.0"),
        ("fontTools", "fonttools"), ("onnxruntime", "onnxruntime"), ("wordninja", "wordninja==2.0.0")]


def check():
    bad = []
    def line(ok, what, fix=""):
        print("%s %s%s" % ("ok  " if ok else "FAIL", what, "" if ok else "  -> " + fix))
        if not ok:
            bad.append(what)
    v = sys.version_info
    line(v >= (3, 10), "python %d.%d" % v[:2], "use Python 3.10+")
    miss = []
    for mod, pkg in NEED:
        try:
            importlib.import_module(mod)
        except Exception:
            miss.append(pkg)
    line(not miss, "python packages", "pip install -r requirements.txt")
    try:
        import importlib.metadata as md
        pins = [l.strip() for l in open(os.path.join(config.ROOT, "requirements.txt")) if "==" in l and not l.startswith("#")]
        off = []
        for pin in pins:
            n_, v_ = pin.split("==")
            try:
                if md.version(n_) != v_:
                    off.append("%s %s (want %s)" % (n_, md.version(n_), v_))
            except Exception:
                pass
        print("%s package versions%s" % ("ok  " if not off else "warn", "" if not off else "  -> differ: %s; scores may drift: pip install -r requirements.txt" % "; ".join(off[:4])))
    except Exception:
        pass
    g = config.godot()
    ver = ""
    if g:
        try:
            ver = config.run_godot(["--version", "--headless"], timeout=60, display=False).stdout.decode(errors="ignore").strip()
        except Exception as e:
            ver = "error: %s" % e
    line(bool(g) and ver.startswith("4."), "godot %s (%s)" % (ver or "-", g or "not found"),
         "install Godot 4.x and set UIPIPE_GODOT=<path to Godot executable>")
    fd = config.font_dirs()
    has = lambda n: config.find_font(n) is not None
    line(all(has(n) for n in ("Eczar-w700.ttf", "Grenze-w700.ttf", "GrenzeGotisch-w600.ttf")), "bundled fonts (%d folders)" % len(fd),
         "unzip uipipe_fonts.zip into the uipipe folder (creates fonts/)")
    gf = os.path.isdir(os.path.join(config.USER_FONTS, "gf", "ofl")) or (not os.environ.get("UIPIPE_ISOLATED") and os.path.isdir("/home/claude/work/fonts/gf/ofl"))
    print("%s sentence font pool%s" % ("ok  " if gf else "warn", "" if gf else "  -> python tools/get_fonts.py (better dialogue fonts)"))
    try:
        from . import detect
        import numpy as np
        detect.ocr_boxes(np.full((64, 200, 3), 255, np.uint8), engine="hybrid")
        line(True, "ocr (v3 + PP-OCRv6)")
    except Exception as e:
        line(False, "ocr: %s" % str(e)[:80], "pip install onnxocr==4.0.0 rapidocr_onnxruntime==1.2.3")
    p = config.project()
    line(os.path.exists(os.path.join(p, "project.godot")), "grade project %s" % p, "set UIPIPE_PROJECT to a writable folder")
    return bad


def golden_hamlet():
    from . import refscreen as rs
    specs = os.path.join(config.ROOT, "specs", "refscreen")
    gold = json.load(open(os.path.join(specs, "golden.json"), encoding="utf-8"))["hamlet"]
    cwd = os.getcwd()
    os.chdir(specs)
    t = time.time()
    import contextlib, io
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rep = rs.build(json.load(open("hamlet.json", encoding="utf-8")), os.path.join(config.TMP, "doctor_hamlet"), config.godot(), config.project())
    finally:
        os.chdir(cwd)
    g = rep.get("grade", {})
    if "error" in g or not g.get("slots"):
        print("FAIL end-to-end: Godot render failed  -> see %s/godot_error.log" % os.path.join(config.TMP, "doctor_hamlet"))
        return False
    worse = [s for s, v in gold["slots"].items() if not g["slots"].get(s) or min(g["slots"][s]) < min(v) - 0.03]
    ok = g.get("screen", 0) >= gold["screen"] - 0.01 and not worse
    print("%s end-to-end Hamlet: screen %.3f (reference machine %.3f), %ds%s" % (
        "ok  " if ok else "FAIL", g.get("screen", 0), gold["screen"], time.time() - t,
        "" if ok else "  -> differs on: %s (fonts or Godot version differ?)" % ", ".join(worse[:5])))
    return ok


def main():
    bad = check()
    if not bad and "--quick" not in sys.argv:
        if not golden_hamlet():
            bad.append("end-to-end")
    print("OK: engine ready" if not bad else "NOT OK: fix the FAIL lines above, then run again")
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
