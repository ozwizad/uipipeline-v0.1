"""Fetch the Google Fonts families fontmatch searches (dialogue / quote fonts) into ~/.uipipe/fonts/gf.
python tools/get_fonts.py        (needs git; ~165 MB; one time)
Without them the engine still works, but sentence fonts are picked from the bundled set only."""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uipipe import config

DIRS = "apache/robotocondensed ofl/acme ofl/alegreya ofl/alegreyasans ofl/alegreyasanssc ofl/aleo ofl/amaranth ofl/andika ofl/archivonarrow ofl/arvo ofl/asap ofl/asapcondensed ofl/barlow ofl/barlowsemicondensed ofl/bitter ofl/cabin ofl/cabincondensed ofl/catamaran ofl/convergence ofl/cormorant ofl/crimsonpro ofl/crimsontext ofl/domine ofl/ebgaramond ofl/encodesans ofl/encodesanscondensed ofl/encodesanssemicondensed ofl/firasanscondensed ofl/firasansextracondensed ofl/fjallaone ofl/gentiumbookplus ofl/hind ofl/ibmplexsans ofl/ibmplexsanscondensed ofl/josefinsans ofl/josefinslab ofl/kanit ofl/karla ofl/khand ofl/lato ofl/librebaskerville ofl/librecaslontext ofl/lora ofl/mada ofl/magra ofl/marcellus ofl/mavenpro ofl/merriweather ofl/merriweathersans ofl/nobile ofl/notosans ofl/nunitosans ofl/oldstandardtt ofl/opensans ofl/overpass ofl/pathwaygothicone ofl/philosopher ofl/prompt ofl/ptsans ofl/ptsansnarrow ofl/ptserif ofl/robotocondensed ofl/robotoslab ofl/rokkitt ofl/rosario ofl/rubik ofl/ruluko ofl/sairacondensed ofl/sairasemicondensed ofl/sarabun ofl/scada ofl/signika ofl/sintony ofl/sourcesans3 ofl/sourceserif4 ofl/spectral ofl/tauri ofl/ubuntu ofl/vollkorn ofl/worksans ofl/yanonekaffeesatz ofl/zillaslab ufl/ubuntu ufl/ubuntucondensed".split()


def main():
    dst = os.path.join(config.USER_FONTS, "gf")
    if os.path.isdir(os.path.join(dst, "ofl")):
        print("already there:", dst)
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    run = lambda *a, **k: subprocess.run(list(a), check=True, **k)
    run("git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", "https://github.com/google/fonts.git", dst)
    run("git", "-C", dst, "sparse-checkout", "set", *DIRS)          # cone mode: whole family folders
    n = sum(len([x for x in fs if x.endswith(".ttf")]) for _, _, fs in os.walk(dst))
    print("%d fonts in %s" % (n, dst))


if __name__ == "__main__":
    main()
