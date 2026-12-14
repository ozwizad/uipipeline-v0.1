"""Talk to the Colab service (notebook cell 8): send reference images, get SAM 3 boxes + LayerD layers back into a
local models folder that the pipeline reads (`--models <folder>`). No manual upload/download.

    set UIPIPE_REMOTE=https://xxxx.trycloudflare.com   set UIPIPE_REMOTE_KEY=...   (printed by cell 8)
    python -m uipipe.remote ref1.png ref2.png --out models   [--prompts "button, panel"] [--iters 3]
    python -m uipipe spec.json ... --models remote             (pipeline calls this for its reference by itself)
"""
import argparse
import io
import json
import os
import zipfile

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "uipipe", "remote_models")


def cfg():
    url, key = os.environ.get("UIPIPE_REMOTE", "").rstrip("/"), os.environ.get("UIPIPE_REMOTE_KEY", "")
    if not url:
        raise SystemExit("UIPIPE_REMOTE ayarlı değil: Colab not defterinin 8. hücresi ADRES ve ANAHTAR yazdırır.")
    return url, key


def health():
    import requests
    url, _ = cfg()
    return requests.get(url + "/health", timeout=30).json()


def fetch(paths, out=CACHE, prompts=None, iters=3, score_min=0.35, timeout=900):
    """Send each image, unpack the answer under out/ (detections/<name>.json, layers/<name>/layer_XX.png)."""
    import requests
    url, key = cfg()
    os.makedirs(out, exist_ok=True)
    done = []
    for p in paths:
        data = {"iters": str(iters), "score_min": str(score_min)}
        if prompts:
            data["prompts"] = prompts
        with open(p, "rb") as f:
            r = requests.post(url + "/run", headers={"X-Key": key}, files={"image": (os.path.basename(p), f)}, data=data, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError("Colab servisi %s: %s" % (r.status_code, r.text[:200]))
        zipfile.ZipFile(io.BytesIO(r.content)).extractall(out)
        done.append(os.path.splitext(os.path.basename(p))[0])
    return out, done


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="*")
    ap.add_argument("--out", default=CACHE)
    ap.add_argument("--prompts")
    ap.add_argument("--iters", type=int, default=3)
    ap.add_argument("--health", action="store_true")
    a = ap.parse_args()
    if a.health or not a.images:
        print(json.dumps(health()))
        return
    out, done = fetch(a.images, a.out, a.prompts, a.iters)
    print(json.dumps({"out": out, "screens": done}))


if __name__ == "__main__":
    main()
