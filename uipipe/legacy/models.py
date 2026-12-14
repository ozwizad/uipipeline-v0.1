"""Use the Colab model outputs (colab/uipipe_models_colab.ipynb -> uipipe_models.zip) in the pipeline.

  detections/<screen>.json   SAM 3 boxes per text prompt -> spec boxes snap to them; autospec drafts a spec
  layers/<screen>/layer_00.png   LayerD background without the UI -> pixel-aligned background for the scene
"""
import json
import os
import zipfile

PROMPT_TYPE = {"button": "button", "panel": "panel", "card": "panel", "banner": "plate", "title plate": "plate",
               "stat bar": "image", "progress bar": "bar", "icon": "icon", "circular map node": "circle", "frame": "panel"}


def open_models(path):
    """Accepts the zip or an unzipped folder; returns the folder."""
    if path and path.endswith(".zip"):
        d = path[:-4]
        if not os.path.isdir(d):
            zipfile.ZipFile(path).extractall(d)
        return d
    return path


def detections(models_dir, ref_path):
    name = os.path.splitext(os.path.basename(ref_path))[0]
    p = os.path.join(models_dir, "detections", name + ".json")
    return json.load(open(p, encoding="utf-8"))["detections"] if os.path.exists(p) else []


def background(models_dir, ref_path):
    name = os.path.splitext(os.path.basename(ref_path))[0]
    p = os.path.join(models_dir, "layers", name, "layer_00.png")
    return p if os.path.exists(p) else None


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix
    return ix / u if u else 0


def snap(box, dets, min_iou=0.55):
    """Replace a rough (vision-model) box by the SAM 3 box that overlaps it best, if they clearly agree."""
    best = max(dets, key=lambda d: iou(box, d["box"]), default=None)
    if best and iou(box, best["box"]) >= min_iou:
        return list(best["box"]), round(iou(box, best["box"]), 2)
    return list(box), None


def autospec(dets, screen, ref, bg=None, min_score=0.4, nms=0.6):
    """Draft spec from SAM 3 detections (types from the prompt words). Review it (or let a language model
    name the texts/roles), then build as usual."""
    ds = sorted([d for d in dets if d["score"] >= min_score], key=lambda d: -d["score"])
    keep = []
    for d in ds:
        if all(iou(d["box"], k["box"]) < nms for k in keep):
            keep.append(d)
    keep.sort(key=lambda d: (d["box"][1], d["box"][0]))
    els = []
    counts = {}
    for d in keep:
        t = PROMPT_TYPE.get(d["prompt"], "panel")
        counts[t] = counts.get(t, 0) + 1
        el = {"id": "%s%d" % (t, counts[t]), "type": t, "box": d["box"], "score": d["score"]}
        if t == "circle":
            el = {"id": el["id"], "type": "icon", "box": d["box"], "layout": "abs"}
        els.append(el)
    # nest: an element fully inside a panel/plate becomes its child
    def inside(a, b):
        return a["box"][0] >= b["box"][0] - 2 and a["box"][1] >= b["box"][1] - 2 and a["box"][2] <= b["box"][2] + 2 and a["box"][3] <= b["box"][3] + 2
    top = []
    for e in els:
        parents = [p for p in els if p is not e and p["type"] in ("panel", "plate", "image") and inside(e, p)]
        if parents:
            par = min(parents, key=lambda p: (p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]))
            par.setdefault("children", []).append(e)
        else:
            top.append(e)
    return {"screen": screen, "ref": ref, "bg": bg, "elements": top}
