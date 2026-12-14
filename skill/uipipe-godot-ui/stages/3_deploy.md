# Stage 3: into the game (needs the user's PC connection)
```
python tools/deploy_stage.py /tmp/rs_tavern /tmp/stage_tavern --scene scenes/Tavern.tscn --game <game folder if reachable>
```
1. Back up every path in /tmp/stage_tavern/manifest.json "backup" (if null: back up all "files" that exist).
2. Commit the stage folder to the game as is (res:// paths are already right).
3. The game scene script extends `res://assets/ui/tavern_ref/tavern_ref.gd`; use set_slot / set_sentence / set_bar /
   set_selected / set_tap_state / tap() from it (set_slot and set_sentence auto-shrink long text to the plate). Labels you add: outline_size 0, transparent shadow.
4. Set state.json "stage": "deployed".
Then: `python tools/kit_export.py /tmp/rs_tavern` (adds its fonts/icons to the shared kit).
