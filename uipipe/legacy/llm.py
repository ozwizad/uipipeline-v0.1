"""Spec drafting with an OpenAI-compatible API (EVREN, or any other). No paid model needed.

  export EVREN_BASE_URL=https://.../v1   EVREN_API_KEY=...   (EVREN_MODEL optional)
  python -m uipipe.llm assets/ui/screens/blessing_ref.png --models uipipe_models.zip --out specs/blessing.json

Model choice: /v1/models is listed; a vision model (name contains vl / vision / gemma-3 / llama-4 / pixtral /
internvl / qwen3-vl ...) gets the image itself; otherwise a text model gets what local tools measured (OCR
lines with boxes + the SAM 3 draft) and only has to name things: element ids, text roles, button labels,
repeated rows. Its answer is validated; anything invalid falls back to the SAM 3 draft.
"""
import argparse
import base64
import json
import os
import re
import urllib.request

VISION_HINTS = ("vl", "vision", "gemma-3", "gemma3", "llama-4", "llama4", "pixtral", "internvl", "llava", "minicpm-v", "molmo", "omni")
TYPES = {"panel", "plate", "button", "image", "sprite", "icon", "bar", "circles", "quad"}

TEXT_PROMPT = """You are a game UI engineer. Below are measurements of a game UI screenshot ({w}x{h} px):
OCR text lines with boxes, and a draft list of UI elements found by a segmentation model.
Return ONLY a JSON object (no prose) for the screen, in this exact schema:
{{"screen": "{screen}", "elements": [ {{"id": "snake_case_name", "type": "panel|plate|button|image|icon|bar",
  "box": [x0,y0,x1,y1], "texts": ["role", ...] (roles of the text blocks inside, top to bottom, e.g. "title","name","category","desc"),
  "text": "BUTTON LABEL" (buttons only), "repeat": "find" (only on the FIRST of identical repeated panels/rows),
  "children": [ ...same schema... ] }} ]}}
Rules: keep the draft boxes (you may merge duplicates or drop junk); a button inside a panel is its child;
for repeated cards/rows keep ONLY the first one and give it "repeat": "find"; ids must be unique.
OCR lines: {ocr}
Draft elements: {draft}"""

VISION_PROMPT = """You are a game UI engineer. Describe the UI of this game screenshot ({w}x{h} px) as JSON only, schema:
{{"screen": "{screen}", "elements": [ {{"id": "snake_case", "type": "panel|plate|button|image|icon|bar", "box": [x0,y0,x1,y1],
 "texts": ["role", ...], "text": "BUTTON LABEL", "repeat": "find", "children": [...] }} ]}}
Pixel boxes in the original image size. Repeated identical cards/rows: only the first, with "repeat": "find".
Hints from local tools (trust their boxes; they are measured): OCR {ocr}; segmentation {draft}"""


def _cfg():
    base = os.environ.get("EVREN_BASE_URL") or os.environ.get("UIPIPE_LLM_BASE_URL")
    key = os.environ.get("EVREN_API_KEY") or os.environ.get("UIPIPE_LLM_API_KEY", "")
    if not base:
        raise SystemExit("EVREN_BASE_URL (OpenAI uyumlu .../v1 adresi) ayarlı değil")
    return base.rstrip("/"), key


def _req(path, payload=None, timeout=180):
    base, key = _cfg()
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(base + path, data=data, method="POST" if data else "GET",
                               headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def list_models():
    try:
        return [m["id"] for m in _req("/models").get("data", [])]
    except Exception:
        return []


def pick(models, want_vision):
    forced = os.environ.get("EVREN_MODEL") or os.environ.get("UIPIPE_LLM_MODEL")
    if forced:
        return forced, any(h in forced.lower() for h in VISION_HINTS)
    vis = [m for m in models if any(h in m.lower() for h in VISION_HINTS)]
    if want_vision and vis:
        return vis[0], True
    text = [m for m in models if m not in vis] or models
    big = sorted(text, key=lambda m: -max([int(x) for x in re.findall(r"(\d+)b", m.lower())] or [0]))
    return (big[0] if big else None), False


def extract_json(s):
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S)
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    cand = m.group(1) if m else s[s.find("{"): s.rfind("}") + 1]
    cand = re.sub(r",\s*([}\]])", r"\1", cand)  # trailing commas
    return json.loads(cand)


def validate(spec, w, h):
    """Keep only well-formed elements; returns (spec, problems)."""
    probs = []

    def fix(els, path):
        out = []
        for e in els if isinstance(els, list) else []:
            if not isinstance(e, dict) or e.get("type") not in TYPES or "box" not in e:
                probs.append("%s: dropped %r" % (path, e.get("id") if isinstance(e, dict) else e))
                continue
            b = [int(round(float(v))) for v in e["box"]][:4]
            b = [max(0, min(w, b[0])), max(0, min(h, b[1])), max(0, min(w, b[2])), max(0, min(h, b[3]))]
            if b[2] - b[0] < 8 or b[3] - b[1] < 8:
                probs.append("%s: tiny box %s" % (path, e.get("id")))
                continue
            e["box"] = b
            e["id"] = re.sub(r"\W+", "_", str(e.get("id") or e["type"])).lower()
            if "children" in e:
                e["children"] = fix(e["children"], path + "/" + e["id"])
            if e.get("texts") is not None and not isinstance(e["texts"], (list, str)):
                e.pop("texts")
            out.append(e)
        return out
    spec["elements"] = fix(spec.get("elements", []), "")
    ids = set()

    def uniq(els):
        for e in els:
            base, k = e["id"], 2
            while e["id"] in ids:
                e["id"] = "%s_%d" % (base, k)
                k += 1
            ids.add(e["id"])
            uniq(e.get("children", []))
    uniq(spec["elements"])
    return spec, probs


def make_spec(ref_path, screen, rel_ref, ocr, draft, w, h, want_vision=True):
    models = list_models()
    model, vision = pick(models, want_vision)
    if not model:
        raise SystemExit("modeller listelenemedi; EVREN_MODEL ile model adını ver")
    ocr_s = json.dumps([{"text": o["text"], "box": o["box"]} for o in ocr], ensure_ascii=False)
    draft_s = json.dumps(draft.get("elements", []), ensure_ascii=False)
    if vision:
        b64 = base64.b64encode(open(ref_path, "rb").read()).decode()
        content = [{"type": "text", "text": VISION_PROMPT.format(w=w, h=h, screen=screen, ocr=ocr_s, draft=draft_s)},
                   {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}}]
    else:
        content = TEXT_PROMPT.format(w=w, h=h, screen=screen, ocr=ocr_s, draft=draft_s)
    resp = _req("/chat/completions", {"model": model, "temperature": 0.1, "messages": [{"role": "user", "content": content}]})
    txt = resp["choices"][0]["message"]["content"]
    try:
        spec = extract_json(txt)
    except Exception:
        return dict(draft, screen=screen, ref=rel_ref), {"model": model, "vision": vision, "fallback": "unparseable answer"}
    spec, probs = validate(spec, w, h)
    if not spec["elements"]:
        return dict(draft, screen=screen, ref=rel_ref), {"model": model, "vision": vision, "fallback": "no valid elements", "problems": probs}
    spec["screen"], spec["ref"] = screen, rel_ref
    return spec, {"model": model, "vision": vision, "problems": probs}


def main():
    import cv2
    from .. import detect
    from . import models as mdl
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("--pack", default=".", help="folder the spec's ref path is relative to")
    ap.add_argument("--models", help="uipipe_models.zip from Colab (SAM 3 draft)")
    ap.add_argument("--screen")
    ap.add_argument("--text-only", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    img = cv2.imread(a.ref)
    h, w = img.shape[:2]
    ocr = detect.ocr_boxes(img)
    md = mdl.open_models(a.models) if a.models else None
    rel = os.path.relpath(a.ref, a.pack)
    screen = a.screen or "".join(p.capitalize() for p in re.split(r"[_\W]+", os.path.splitext(os.path.basename(a.ref))[0]) if p)
    draft = mdl.autospec(mdl.detections(md, a.ref), screen, rel) if md else {"elements": []}
    spec, info = make_spec(a.ref, screen, rel, ocr, draft, w, h, not a.text_only)
    json.dump(spec, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(json.dumps(info, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
