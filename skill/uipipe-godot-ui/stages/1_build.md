# Stage 1: build a new screen
```
python -m uipipe.run path/to/tavern_ref.png --name tavern
```
It writes a draft spec (specs/refscreen/tavern.json) + tavern_draft.png, builds, grades, and prints ~6 lines.

Then open ONLY `specs/refscreen/tavern_draft.png`:
green = live text slot, blue = sentence block, grey = static text (stays in background),
yellow = SUGGESTED bar (not active), purple = tap (button).
Edit tavern.json only where the picture is wrong:
- delete slots for text that never changes in the game;
- real progress bars: copy their entries from "_bars_suggested" into "bars" (glows/plates are suggested too);
- a card/panel tap that only covers its title plate: set the rect to the whole card;
- missing: medallions/portraits that change -> "sprites"; same icon as another screen -> "kit" (see 4_trouble.md).
Re-run the same command. Then go to stage 2 if `look at` is not "nothing".
