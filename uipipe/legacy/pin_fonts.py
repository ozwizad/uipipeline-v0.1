"""Pick ONE font per font group for the whole game from several already-built screens and pin it in the game
config, so every screen uses the same fonts (a real game has 1-2 fonts, not one per screen).

    python -m uipipe.pin_fonts games/merge_fate.json out_blessing out_campfire out_map out_tarot
"""
import json
import os
import sys

from .. import textstyle as ts


def main():
    game_path, outs = sys.argv[1], sys.argv[2:]
    game = json.load(open(game_path, encoding="utf-8"))
    votes = {}
    for o in outs:
        r = json.load(open(os.path.join(o, "resolved.json"), encoding="utf-8"))
        for g, v in r.get("fonts", {}).items():
            for rank, (score, name) in enumerate(v.get("ranking") or []):
                f = name.split(":", 1)[1]
                votes.setdefault(g, {}).setdefault(f, 0.0)
                votes[g][f] += score  # summed shape score over screens (absent = 0)
    for g, vs in votes.items():
        best = max(vs.items(), key=lambda kv: kv[1])[0]
        path = os.path.join(ts.FONT_LIB, best)
        cfg = game["fonts"][g]
        if isinstance(cfg, dict):
            cfg["font"] = best  # resolved against the font library
        else:
            game["fonts"][g] = best
        print(g, "->", best, sorted(vs.items(), key=lambda kv: -kv[1])[:4])
    json.dump(game, open(game_path, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
