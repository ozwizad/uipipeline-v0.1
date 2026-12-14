# uipipeline

**Turn a reference UI image into a working Godot 4 screen.**
Give it one mockup PNG (720x1280 or any size). It measures the picture, cuts the static art out of it, rebuilds the live
parts (numbers, labels, bars, medals, buttons) as real nodes, and grades its own render against your reference.

> Built for the dark-gothic mobile roguelite *Merge Fate*, but the engine is game-agnostic: everything game specific lives in
> `games/<game>.json` and one small spec per screen.
>
> TR: Referans bir arayüz görselini (mockup) Godot 4 sahnesine çevirir; sabit sanatı keser, değişen kısımları (sayı, yazı, bar,
> madalyon, buton) gerçek düğüm olarak yeniden kurar ve kendi çıktısını referansla puanlar.

## What it does

```
mockup.png ──► detect (OCR + measure) ──► erase the changing parts ──► cut sprites / bars / icons
                                                  │
                                                  ├─► build a glyph font from the reference's own letters
                                                  ├─► write <screen>.tscn + <screen>.gd skeleton (slots, taps, sprites)
                                                  └─► render in Godot, compare.png = reference | render | diff, score
```

| You write | The engine finds / builds |
|---|---|
| a tiny spec: *what* changes (`slots`, `bars`, `sprites`, `erase`, `taps`, `sentences`, `icons`, `dim`, `select_frames`) | *where* it is (OCR + pixel measurement), the clean background, glyph fonts, cut sprites, tap rects, the Godot scene |

Reference is law: the screen is the picture, minus whatever the game draws live.

## Quick start

```powershell
python -m venv .venv ; .venv\Scripts\activate
python -m pip install -r requirements.txt        # Python 3.12 - 3.14
# optional: python tools/get_fonts.py             # better dialogue fonts (~165 MB, needs git)
setx UIPIPE_GODOT "C:\path\Godot_v4.3-stable_win64_console.exe"   # console build, then reopen the terminal

python -m uipipe.run path\to\screen_ref.png --name myscreen      # builds, renders, grades, prints ~6 lines
python -m uipipe.run --status                                    # every screen: stage, score, what to look at
```

Then follow the stage files in [`skill/uipipe-godot-ui/stages/`](skill/uipipe-godot-ui/stages/):
`1_build` → `2_fix` → `3_deploy` (→ `4_trouble` when something is odd). The agent skill
[`skill/uipipe-godot-ui/SKILL.md`](skill/uipipe-godot-ui/SKILL.md) is written so an AI coding agent can drive the whole loop.

### Spec at a glance

```json
{
  "name": "hamlet", "ref": "hamlet_ref.png", "size": [720, 1280],
  "res_dir": "res://assets/ui/hamlet_ref", "font_dir": "res://assets/fonts/hamlet_ref",
  "slots":   [{"id": "ember", "rects": [[423,40,468,70]], "sample": "111", "align": "center"}],
  "erase":   [{"circle": [182, 330, 45]}, {"rect": [122, 386, 242, 418]}],
  "sprites": [{"id": "medal", "names": ["a","b"], "circles": [[151,1031],[360,1031]], "r": 59, "clear_r": 62}],
  "taps":    [{"id": "forge", "rects": [[0,555,310,900]]}]
}
```

Full field list: the docstring at the top of [`uipipe/refscreen.py`](uipipe/refscreen.py).

## Windows notes (read once, saves an hour)
- OpenCV cannot read non-ASCII paths: map a drive (`subst U: "C:\folder with ö\uipipe"`), keep reference PNGs on an ASCII path, run from `U:\`.
- Copy the reference to `specs/refscreen/<name>_ref.png` as well as passing it on the command line.
- Run **one** `uipipe.run` at a time (parallel builds fight over the grading project).
- Write spec JSON without a BOM.

## Repository layout

| Path | What |
|---|---|
| `uipipe/` | the engine (`run.py`, `refscreen.py`, `detect.py`, `inpaint.py`, `glyphfont.py`, `matting.py`, `fontmatch.py`, ...) |
| `games/` | per-game settings (viewport, font roles) |
| `specs/` | example screen specs and per-screen build state |
| `tools/` | deploy to a game project, batch runs, golden check, font fetch |
| `skill/uipipe-godot-ui/` | the agent skill: staged playbook for building a screen |
| `LESSONS.md` | hard-won rules (Turkish): inpainting, sprites, ribbons, dynamic cards, Windows pitfalls |
| `colab/` | optional model notebook |

Reference/art images are **not** included in this repository (they belong to the game). `uipipe.doctor` and `tools/golden.py`
compare against reference screens and therefore need your own images.

## Status and limits
- Version 0.1 of this repository (engine lineage v0.30). Tested on Godot 4.3, Windows 10/11, Python 3.14.
- Painted, ornate art keeps its ornaments only when you cut it as a sprite or icon; 9-slice flattens them.
- Perspective/rotated cards and node graphs need manual help (`quad`, `circles`).
- Gemini-style watermarks (corner sparkle) must be repaired by hand before the build (see `LESSONS.md`).

## License
Not chosen yet; no license means all rights reserved. Open an issue if you want to reuse parts.
