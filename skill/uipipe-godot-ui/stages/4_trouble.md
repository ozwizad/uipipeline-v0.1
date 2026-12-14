# Stage 4: when something is odd
Search, don't read: `grep -n -i "<word>" LESSONS.md` and `grep -n -i "<word>" skill/uipipe-godot-ui/reference/FULL.md`.
Known traps:
- Godot theme adds outlines: every Label needs outline_size 0 + transparent shadow.
- OCR misreads digits: detect.fix_numeric; small digits: the engine falls back to PP-OCRv6 itself.
- Same icon differs between screens (Gemini): spec "kit": "<uipipe>/kits/merge_fate/refkit", icon {"kit": "barracks_fang"}.
- Button states not in the reference: tap "states": true; game calls set_tap_state(id, i, "locked"|"selected").
- Tall phones: bg_<name>_top/bottom.png are made automatically (game needs stretch aspect "expand").
- Golden test fails after an engine change: revert it or fix; `--update` only for deliberate improvements.
- New game: copy kits/merge_fate to kits/<game>, edit profile.json (size, language) and rebuild lexicon.txt from
  the game's scripts (every English string); specs then say "profile": "<game>".
- A line in two colours becomes a RichTextLabel automatically; set its text with bbcode [color=#..].
- Dynamic cards (Blessing/Tarot): patch static cards out of bg_<name>.png first (no ghost double frames); cut card templates as RGBA with rounded corners + matching snug glow (`uipipe/card_template.py`: `rounded_rect_mask`, `make_rounded_sel_glow`, `erase_ink_only`, `clean_art_sparkles`, `RIBBON_TITLE_GD` for arched ribbon titles); punch art window transparent and render art BEHIND frame so ribbon folds overlap; strip gold glow/bg rim from unselected card frames.
