"""draft: first spec for a reference screen, so an agent edits a few lines instead of writing a spec.

python -m uipipe.draft ref.png --name tavern [--out specs/refscreen]
-> tavern.json (draft spec) + tavern_draft.png (reference with numbered boxes: green = slot, blue = sentences,
   grey = static text left in the background). Check the picture, delete wrong entries, run refscreen.

Rules (from the finished screens):
- a line with a digit (numbers, "1/2", "+/30", "LV. 2", "1,320") is live -> slot. Text around the number that
  never changes stays in the background unless the whole line changes.
- mixed-case lines with 3+ words, close together -> one sentences block (dialogue, quotes, flavour).
- ALL CAPS words without digits (titles, button labels) -> static, left in the background.
"""
import json, os, re, sys
import cv2

from . import detect

NUM = re.compile(r"\d")


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    return i / float((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i + 1e-6)


def _inside(a, b, m=4):
    return a[0] >= b[0] - m and a[1] >= b[1] - m and a[2] <= b[2] + m and a[3] <= b[3] + m


def _kind(t):
    t = t.strip()
    # a number inside running text ("+35 HP, +20 Sanity", "while below 50% Health") is a sentence: glyph fonts
    # are cut from capitals/digits only and would show empty boxes for the lowercase letters
    if NUM.search(t) and re.search(r"[a-z]{2}", t):
        return "sentence"
    if NUM.search(t):
        return "slot"
    words = t.split()
    if any(c.islower() for c in t) and (len(words) >= 3 or (len(words) >= 2 and t[-1] in ".!?" and len(t) >= 12)):
        return "sentence"
    return "static"


def _regex(t):
    """'LV. 2' -> '^LV\\.\\s?\\d+$'; '1,320' -> '^[\\d,]+$'"""
    t = t.strip()
    out, i = "", 0
    while i < len(t):
        if t[i].isdigit():
            while i < len(t) and (t[i].isdigit() or (t[i] in ",." and i + 1 < len(t) and t[i + 1].isdigit())):
                i += 1
            out += r"[\d,.]+"
            continue
        out += r"\s?" if t[i] == " " else re.escape(t[i])
        i += 1
    return "^" + out + "$"


KIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kits", "merge_fate", "refkit")


def kit_icons(img, kit=KIT, thr=0.8):
    """find shared-kit icons on a new reference (template match, 85-115 % scale) -> [{"id", "rect", "score"}]"""
    idx_p = os.path.join(kit, "kit.json")
    if not os.path.exists(idx_p):
        return []
    import numpy as np
    hits = []
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for key in json.load(open(idx_p, encoding="utf-8")).get("icons", {}):
        t = cv2.imread(os.path.join(kit, "icons", key + ".png"), cv2.IMREAD_UNCHANGED)
        if t is None:
            continue
        a = t[:, :, 3] if t.shape[2] == 4 else None
        tg = cv2.cvtColor(t[:, :, :3], cv2.COLOR_BGR2GRAY)
        best = None
        for sc in (0.85, 0.92, 1.0, 1.08, 1.15):
            ts = cv2.resize(tg, None, fx=sc, fy=sc)
            ms = cv2.resize(a, None, fx=sc, fy=sc) if a is not None else None
            if ts.shape[0] >= g.shape[0] or ts.shape[1] >= g.shape[1]:
                continue
            r = cv2.matchTemplate(g, ts, cv2.TM_CCOEFF_NORMED, mask=ms) if ms is not None else cv2.matchTemplate(g, ts, cv2.TM_CCOEFF_NORMED)
            r = np.nan_to_num(r, nan=0, posinf=0, neginf=0)
            _, v, _, p = cv2.minMaxLoc(r)
            if best is None or v > best[0]:
                best = (v, p, ts.shape)
        if best and best[0] >= thr:
            v, (x, y), (h, w) = best
            hits.append({"id": key.split("_", 1)[1], "rect": [x, y, x + w, y + h], "score": round(float(v), 3), "_kit": key})
    return hits


def find_bars(img):
    """progress bars: a saturated, evenly coloured, rectangular fill (any hue: HP red, sanity purple, ember orange)
    lying in a darker track -> near boxes widened over the empty part of the track"""
    import numpy as np
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H_, S_, V_ = [hsv[..., i].astype(np.int32) for i in range(3)]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = []
    # hue bands so touching fills of different colours stay apart
    for lo, hi in ((0, 20), (8, 35), (25, 90), (90, 130), (125, 172), (160, 181)):   # overlapping: a hue can sit on an edge
        m = ((H_ >= lo) & (H_ < hi) & (S_ > 65) & (V_ > 70)).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        n, l, st, _ = cv2.connectedComponentsWithStats(m, 8)
        for k in range(1, n):
            x, y, w, h, a = st[k]
            if not (5 <= h <= 22 and w >= 20 and w >= 3 * h and a >= 0.8 * w * h):
                continue
            hue = H_[y:y + h, x:x + w][l[y:y + h, x:x + w] == k]
            if hue.std() > 12 or not _in_track(img, x, y, w, h):
                continue
            row = g[y + h // 2]
            base_ = float(np.median(row[x + w + 2:x + w + 10])) if x + w + 10 < img.shape[1] else 0.0
            x1 = x + w
            while x1 + 1 < img.shape[1] and row[x1 + 1] < 70 and abs(float(row[x1 + 1]) - base_) < 14 and x1 - x < 0.6 * img.shape[1]:
                x1 += 1                            # the empty dark track after the fill
            nb = [int(x - 6), int(y - 8), int(max(x1, x + w) + 6), int(y + h + 8)]
            if not any(_iou(nb, o) > 0.3 for o in out):
                out.append(nb)
    return out


def _in_track(img, x, y, w, h):
    """a real bar fill sits in a dark track: the bands just above and below it are much darker than the fill and
    even along its length (torches, coins, glowing swords are not)"""
    import numpy as np
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    fill = g[y:y + h, x:x + w].mean()
    up = g[max(0, y - 5):max(1, y - 1), x:x + w]
    dn = g[y + h + 1:y + h + 5, x:x + w]
    if up.size == 0 or dn.size == 0:
        return False
    cols_up, cols_dn = up.mean(0), dn.mean(0)
    dark = max(cols_up.mean(), cols_dn.mean()) < 0.75 * fill
    even = cols_up.std() < 18 and cols_dn.std() < 18
    return bool(even)        # darkness is unreliable: tracks often have a bright rim (Blacksmith, Battle HP)


def _enclosing(img, box, max_h, max_w):
    import numpy as np
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    e = cv2.dilate(cv2.Canny(g, 30, 100), np.ones((3, 3), np.uint8))
    cs, _ = cv2.findContours(e, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in cs:
        x, y, w, h = cv2.boundingRect(c)
        if x <= box[0] + 2 and y <= box[1] + 2 and x + w >= box[2] - 2 and y + h >= box[3] - 2 and h <= max_h and w <= max_w:
            if best is None or w * h > best[2] * best[3]:
                best = (x, y, w, h)
    return [best[0], best[1], best[0] + best[2], best[1] + best[3]] if best else None


def find_button(img, box):
    """smallest framed rectangle around a label (contour that encloses it, < 15 % of the screen)"""
    import numpy as np
    H, W = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    e = cv2.dilate(cv2.Canny(g, 50, 140), np.ones((3, 3), np.uint8))
    cs, _ = cv2.findContours(e, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    best = None
    for c in cs:
        x, y, w, h = cv2.boundingRect(c)
        if x <= box[0] - 4 and y <= box[1] - 4 and x + w >= box[2] + 4 and y + h >= box[3] + 4 and w * h < 0.15 * W * H \
                and h < 4 * (box[3] - box[1]) and w < 2.2 * (box[2] - box[0]) + 60:
            if best is None or w * h < best[2] * best[3]:
                best = (x, y, w, h)
    return [best[0], best[1], best[0] + best[2], best[1] + best[3]] if best else None


def draft(ref, name, out_dir, profile=None):
    from . import config
    profile = profile or config.default_profile()
    if profile:
        detect.set_profile_lexicon(config.load_profile(profile).get("lexicon"))
    img = cv2.imread(ref)
    H, W = img.shape[:2]
    ocr = detect.ocr_boxes(img, engine="hybrid")     # 30/30 known lines vs 26/30 for v3 alone
    # small text (counters, ranks) is missed at full size: OCR overlapping bands at 2x and add what is new
    band = H // 6
    for y in range(0, H - band // 2, band):
        for o in detect.ocr_region(img, [0, max(0, y - band // 4), W, min(H, y + band + band // 4)], scale=2.0, min_conf=0.5, engine="hybrid"):
            b = o["box"]
            if not any(_iou(b, q["box"]) > 0.3 or _inside(b, q["box"]) for q in ocr):
                ocr.append(o)
    slots, sent, static = [], [], []
    for o in ocr:
        k = _kind(o["text"])
        hgt = o["box"][3] - o["box"][1]
        words = re.findall(r"[A-Za-z]{2,}", o["text"])
        if k == "slot" and len(o["text"].strip()) >= 3 and (hgt <= 18 or (hgt <= 24 and len(words) >= 2)):
            k = "sentence"    # tiny live text (bar labels "42%", "+20% DMG BONUS"): too few pixels to cut glyphs;
                              # a matched TTF reads better (Campfire 42%: cut font needed +6 px tracking;
                              # Tavern "+20% DMG BONUS" 23 px: glyphs too small and spaced, TTF edge 0.96)
        (slots if k == "slot" else sent if k == "sentence" else static).append(o)
    # sentence lines -> blocks (vertical gap < 1 line height, overlapping x)
    blocks = []
    for o in sorted(sent, key=lambda o: o["box"][1]):
        b = o["box"]
        for bl in blocks:
            a = bl["area"]
            lh = b[3] - b[1]
            if b[1] - a[3] < lh and min(a[2], b[2]) > max(a[0], b[0]):
                bl["area"] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                bl["lines"].append(o["text"])
                break
        else:
            blocks.append({"area": list(b), "lines": [o["text"]]})
    spec = {"name": name, "ref": os.path.basename(ref), "size": [W, H], **({"profile": profile} if profile else {}),
            "res_dir": "res://assets/ui/%s_ref" % name, "font_dir": "res://assets/fonts/%s_ref" % name, "slots": []}
    groups = {}
    for o in slots:                      # same pattern in several places = one slot with several instances
        groups.setdefault(_regex(o["text"]), []).append(o)
    seen = {}
    for rx, os_ in groups.items():
        t = os_[0]["text"]
        sid = re.sub(r"[^a-z]", "", t.lower())[:8] or "num"
        seen[sid] = seen.get(sid, 0) + 1
        if seen[sid] > 1:
            sid += str(seen[sid])
        sl = {"id": sid, "find": rx, "align": "left", "_ref_text": t}
        if len(os_) == 1:
            b = os_[0]["box"]
            pad = max(6, (b[3] - b[1]) // 2)
            sl["near"] = [b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad]
        else:
            sl["_count"] = len(os_)
        sl["_boxes"] = [o["box"] for o in os_]
        spec["slots"].append(sl)
    if blocks:
        spec["sentences"] = [{"id": "text%d" % i if i else "quote", "area": [a - 14 if j < 2 else a + 14 for j, a in enumerate(bl["area"])],
                              "align": "left", "_ref_text": " / ".join(bl["lines"])} for i, bl in enumerate(blocks)]
    bars = find_bars(img)
    if bars:
        groups_b = []                    # same row + same length = one bar id with several instances
        for b in sorted(bars, key=lambda b: (b[1], b[0])):
            g_ = next((g for g in groups_b if abs(g[0][1] - b[1]) <= 4 and abs((g[0][2] - g[0][0]) - (b[2] - b[0])) <= 12), None)
            (g_.append(b) if g_ is not None else groups_b.append([b]))
        # suggestions only: bar finding by look alone confuses glows and plates with bars on new screens, and a
        # false bar becomes a live node in the game. The agent moves the real ones into "bars".
        spec["_bars_suggested"] = [{"id": "bar%d" % i, "near": g} for i, g in enumerate(groups_b)]
    taps = []
    for o in static:          # a short all-caps label inside a frame = a button
        t = o["text"].strip()
        if t.isupper() and len(t.split()) <= 3 and o["box"][3] - o["box"][1] >= 14:
            r = find_button(img, o["box"])
            if r:
                taps.append({"id": re.sub(r"[^a-z]", "", t.lower())[:10] or "btn", "rects": [r], "_label": t})
    if taps:
        used = {}
        for t in taps:                       # unique ids ("choose", "choose2", ...)
            used[t["id"]] = used.get(t["id"], 0) + 1
            if used[t["id"]] > 1:
                t["id"] += str(used[t["id"]])
        spec["taps"] = taps
    ic = kit_icons(img)
    if ic:
        spec["icons"] = [{k: v for k, v in h.items() if k != "score"} for h in ic]
    spec["_static_text"] = [o["text"] for o in static]
    spec["_todo"] = ["check %s_draft.png; delete slots that never change" % name,
                     "add bars / sprites / taps / select_frames by hand (see hamlet.json, barracks.json)",
                     "same live value in several places -> merge into one slot id"]
    os.makedirs(out_dir, exist_ok=True)
    json.dump(spec, open(os.path.join(out_dir, name + ".json"), "w", encoding="utf-8"), indent=1)
    vis = img.copy()
    n = 0
    for col, items in (((80, 200, 80), [b for s in spec["slots"] for b in s["_boxes"]]), ((230, 140, 40), [s["area"] for s in spec.get("sentences", [])]),
                       ((140, 140, 140), [o["box"] for o in static]), ((40, 180, 230), [b for b in spec.get("_bars_suggested", []) for b in b["near"]]),
                       ((200, 80, 200), [r for t in spec.get("taps", []) for r in t["rects"]])):
        for r in items:
            n += 1
            cv2.rectangle(vis, (r[0], r[1]), (r[2], r[3]), col, 2)
            cv2.putText(vis, str(n), (r[0], max(12, r[1] - 3)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2)
    cv2.imwrite(os.path.join(out_dir, name + "_draft.png"), vis)
    return spec


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", default=".")
    a = ap.parse_args()
    s = draft(a.ref, a.name, a.out)
    print("%d slots, %d sentence blocks, %d static" % (len(s["slots"]), len(s.get("sentences", [])), len(s["_static_text"])))
