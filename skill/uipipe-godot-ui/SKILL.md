---
name: uipipe-godot-ui
description: Build a Godot 4 game screen from a reference image with the uipipe engine (Merge Fate). Use when turning a reference PNG into a Godot scene, fixing a built screen, or moving a screen into the game.
---
# uipipe: one screen at a time, read only your stage

Find your stage, read ONLY that file. Do not read LESSONS.md or reference/FULL.md whole (grep them when stuck).

```
python -m uipipe.run --status                 # every screen: stage, score, what to look at
python -m uipipe.run --status --name tavern   # one screen's state.json (stage, look_at, next)
```

| stage in state.json | read |
|---|---|
| first run on this machine | stages/0_setup.md |
| new / no state      | stages/1_build.md |
| draft, built, failed| stages/2_fix.md |
| fixed               | stages/3_deploy.md |
| something odd       | stages/4_trouble.md |

Screens are built ONLY with `python -m uipipe.run` (refscreen). `uipipe/legacy/` is the first, retired path
(asset kits, LaMa inpaint, sheet slicing): read-only, never install torch/LaMa for screen work.

Rules that save tokens (the user pays for every step):
- One command per action; trust its short summary. Open compare.png, not render.png + ref.png.
- Look only at slots in `look_at`. Empty `look_at` = done, move on.
- A problem not solved in 3 tries: write it in state.json "notes", tell the user, move on.
- New chat per screen; the state file carries everything needed.
- Engine code changed? `python tools/golden.py` must print no WORSE line.
- Game text is 100% English. Back up before writing into the game. Never package/zip the game without approval.
