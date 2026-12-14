"""Text/element removal. Uses LaMa (big-lama, 200 MB, runs on CPU too) when torch and the weights are present,
otherwise OpenCV Telea. LaMa rebuilds texture (metal, stone, parchment) instead of smearing it.

Weights: set UIPIPE_LAMA=/path/big-lama.pt, or put big-lama.pt in ~/.cache/uipipe/ (downloaded once from
https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt).
"""
import os

import cv2
import numpy as np

_MODEL = None
_TRIED = False
URL = "https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt"


def _weights():
    p = os.environ.get("UIPIPE_LAMA") or os.path.expanduser("~/.cache/uipipe/big-lama.pt")
    if os.path.exists(p):
        return p
    if os.environ.get("UIPIPE_LAMA_DOWNLOAD", "1") == "1":
        try:
            import urllib.request
            os.makedirs(os.path.dirname(p), exist_ok=True)
            urllib.request.urlretrieve(URL, p + ".part")
            os.replace(p + ".part", p)
            return p
        except Exception:
            return None
    return None


def _model():
    global _MODEL, _TRIED
    if _TRIED:
        return _MODEL
    _TRIED = True
    if os.environ.get("UIPIPE_INPAINT", "lama") != "lama":
        return None
    try:
        import torch
        w = _weights()
        if not w:
            return None
        dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        m = torch.jit.load(w, map_location=dev)
        m.eval()
        _MODEL = (m, dev)
    except Exception:
        _MODEL = None
    return _MODEL


def backend():
    return "lama" if _model() else "telea"


def inpaint(img_bgr, mask, margin=48):
    """img_bgr uint8 HxWx3, mask uint8 (non-zero = fill). Works on the masked area plus some context only."""
    if not mask.any():
        return img_bgr
    mdl = _model()
    if mdl is None:
        return cv2.inpaint(img_bgr, (mask > 0).astype(np.uint8) * 255, 5, cv2.INPAINT_TELEA)
    import torch
    m, dev = mdl
    ys, xs = np.nonzero(mask)
    H, W = mask.shape
    x0, x1 = max(0, xs.min() - margin), min(W, xs.max() + 1 + margin)
    y0, y1 = max(0, ys.min() - margin), min(H, ys.max() + 1 + margin)
    crop = img_bgr[y0:y1, x0:x1]
    mk = (mask[y0:y1, x0:x1] > 0).astype(np.float32)
    h, w = mk.shape
    ph, pw = (8 - h % 8) % 8, (8 - w % 8) % 8
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    rgb = np.pad(rgb, ((0, ph), (0, pw), (0, 0)), mode="symmetric")
    mkp = np.pad(mk, ((0, ph), (0, pw)), mode="symmetric")
    t_img = torch.from_numpy(rgb).permute(2, 0, 1)[None].float().div(255).to(dev)
    t_msk = torch.from_numpy((mkp > 0).astype(np.float32))[None, None].to(dev)
    with torch.inference_mode():
        out = m(t_img, t_msk)[0].permute(1, 2, 0).clamp(0, 1).mul(255).byte().cpu().numpy()
    out = cv2.cvtColor(out[:h, :w], cv2.COLOR_RGB2BGR)
    res = img_bgr.copy()
    sel = mk > 0
    res[y0:y1, x0:x1][sel] = out[sel]
    return res
