"""Everything machine-specific in one place, so the engine runs the same on Linux, macOS and Windows.

Override with environment variables (or a uipipe.local.json next to this package's parent folder):
  UIPIPE_GODOT   path to the Godot 4 executable
  UIPIPE_PROJECT scratch Godot project used for grading (created if missing)
  UIPIPE_FONTS   extra font folders, separated by os.pathsep
  UIPIPE_TMP     where outputs go by default
"""
import glob, json, os, platform, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCAL = os.path.join(ROOT, "uipipe.local.json")
_CFG = json.load(open(_LOCAL, encoding="utf-8")) if os.path.exists(_LOCAL) else {}


def _get(key, default=None):
    return os.environ.get(key) or _CFG.get(key) or default


TMP = _get("UIPIPE_TMP", os.path.join(tempfile.gettempdir(), "uipipe"))
os.makedirs(TMP, exist_ok=True)
USER_FONTS = os.path.join(os.path.expanduser("~"), ".uipipe", "fonts")


def font_dirs():
    """bundled fonts first, then the Google Fonts pool fetched by tools/get_fonts.py, then extras"""
    d = [os.path.join(ROOT, "fonts", "lib"), os.path.join(ROOT, "fonts", "extra"), os.path.join(ROOT, "fonts", "sys"),
         os.path.join(USER_FONTS, "gf")]
    if not _get("UIPIPE_ISOLATED"):            # the original cloud machine's folders (absent elsewhere)
        d += ["/usr/share/fonts/truetype/google-fonts", "/home/claude/work/fonts/gf"]
    d += [p for p in (_get("UIPIPE_FONTS") or "").split(os.pathsep) if p]
    seen, out = set(), []
    for p in d:
        if os.path.isdir(p) and os.path.realpath(p) not in seen:
            seen.add(os.path.realpath(p))
            out.append(p)
    return out


def find_font(name):
    """'Eczar-w700.ttf' -> first match in the font folders (None if missing)"""
    for d in font_dirs():
        for p in glob.glob(os.path.join(d, "**", name), recursive=True):
            return p
    return None


def godot():
    """UIPIPE_GODOT / GODOT, then PATH, then the usual install places (Windows, macOS, Linux)"""
    p = _get("UIPIPE_GODOT") or _get("GODOT")
    if p and os.path.exists(p):
        return p
    for n in ("godot", "godot4", "Godot", "godot.exe", "Godot.exe"):
        w = shutil.which(n)
        if w:
            return w
    pats = [os.path.join(ROOT, "godot", "Godot_v4*"), "/tmp/gd/Godot_v4*", os.path.expanduser("~/Godot*/Godot_v4*"), os.path.expanduser("~/Downloads/Godot_v4*"),
            "/Applications/Godot.app/Contents/MacOS/Godot", "C:/Godot*/Godot_v4*.exe", "C:/Program Files/Godot*/Godot_v4*.exe",
            os.path.expanduser("~/Desktop/Godot*/Godot_v4*.exe"), os.path.expanduser("~/Downloads/Godot*/Godot_v4*.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Godot*", "Godot_v4*.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages", "GodotEngine*", "Godot_v4*.exe")]
    for pat in pats:
        hits = sorted(h for h in glob.glob(pat) if "console" not in h.lower() or os.name == "nt")
        hits = [h for h in hits if os.path.isfile(h)]
        if hits:
            return hits[-1]
    return None


def project():
    """scratch Godot project for grading; written fresh if missing (same settings as the game: 720x1280,
    canvas_items + expand, compatibility renderer)"""
    p = _get("UIPIPE_PROJECT") or _get("RS_PROJECT") or os.path.join(TMP, "gradeproj")
    os.makedirs(p, exist_ok=True)
    pg = os.path.join(p, "project.godot")
    if not os.path.exists(pg):
        open(pg, "w", encoding="utf-8").write('config_version=5\n\n[application]\nconfig/name="uipipe_grade"\n\n[rendering]\n'
                            'renderer/rendering_method="gl_compatibility"\n\n[display]\nwindow/size/viewport_width=720\n'
                            'window/size/viewport_height=1280\nwindow/stretch/mode="canvas_items"\nwindow/stretch/aspect="expand"\n')
    return p


def godot_cmd(args, display=True):
    """[godot, *args], wrapped in xvfb-run on a Linux box without a display (servers, CI, the cloud)"""
    g = godot()
    if not g:
        raise RuntimeError("Godot 4 not found: set UIPIPE_GODOT to the Godot executable (python -m uipipe.doctor)")
    cmd = [g] + list(args)
    if display and platform.system() == "Linux" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
    return cmd


def run_godot(args, timeout=300, display=True):
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW: no console flashing on Windows
    return subprocess.run(godot_cmd(args, display), capture_output=True, timeout=timeout, **kw)


def out_dir(name):
    return os.path.join(TMP, "rs_%s" % name)


def profiles():
    k = os.path.join(ROOT, "kits")
    return sorted(d for d in os.listdir(k) if os.path.exists(os.path.join(k, d, "profile.json"))) if os.path.isdir(k) else []


def default_profile():
    """UIPIPE_PROFILE, else the only profile there is (Merge Fate today), else none"""
    p = _get("UIPIPE_PROFILE")
    if p:
        return p
    ps = profiles()
    return ps[0] if len(ps) == 1 else None


def load_profile(name):
    """profile.json with its paths made absolute (relative to the profile folder)"""
    d = os.path.join(ROOT, "kits", name)
    pr = json.load(open(os.path.join(d, "profile.json"), encoding="utf-8"))
    for k in ("kit", "lexicon"):
        if pr.get(k) and not os.path.isabs(pr[k]):
            pr[k] = os.path.join(d, pr[k])
    if pr.get("glyph_extra"):
        pr["glyph_extra"] = [g if os.path.isabs(g) else os.path.join(d, g) for g in pr["glyph_extra"]]
    return pr
