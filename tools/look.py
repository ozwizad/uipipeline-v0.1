"""One small picture of only what needs a look: for every flagged slot (grade.look_at) of the given outputs,
reference crop | render crop, labelled (worst instances first). python tools/look.py OUT_DIR... --png look.png"""
import os, sys
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uipipe.run import look_crops as crops


if __name__ == "__main__":
    a = sys.argv[1:]
    png = a[a.index("--png") + 1] if "--png" in a else "look.png"
    outs = [x for x in a if x not in ("--png", png)]
    rows = [r for o in outs for r in crops(o)]
    if not rows:
        print("nothing to look at")
        sys.exit(0)
    W = max(r.shape[1] for r in rows)
    sheet = np.vstack([cv2.copyMakeBorder(r, 0, 3, 0, W - r.shape[1], cv2.BORDER_CONSTANT) for r in rows])
    cv2.imwrite(png, sheet)
    print("%d crops -> %s (%dx%d)" % (len(rows), png, sheet.shape[1], sheet.shape[0]))
