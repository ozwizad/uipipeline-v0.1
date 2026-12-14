# Stage 2: fix what the grade flags
Read state: `python -m uipipe.run --status --name tavern` -> `look_at`, `why`, `worst`, `next`.
Read `why` first (measured cause + suggested key); often no picture is needed.
If you need to look, open `OUT/look.png` (1:1 `ref | render` crops of only the flagged items, worst instance first).
Open `OUT/compare.png` only when full-screen context is needed (e.g. un-erased background text).
If `why` says edges match (`edge >= 0.80`) and `look.png` looks clean (tiny-text OCR miss), note it and move on.

Common fixes in the spec (one change, re-run, check):
| symptom / `why` | spec change |
|---|---|
| text missing / empty box (`edge < 0.38`) | slot "sample": "1/2" (what it says), or "near" around it |
| wrong letters / bad cut | slot "learn_from": ["<slot with same style>"], "only_learned": true |
| too thin / pale (`cov < 0.72`) | nothing first (auto-bold runs); else slot "bold": 1 |
| letters too spread / tight | slot "track": -2 .. 2 |
| text sits a few px off | nothing (self-correction); if it persists, slot "dy": n |
| old text still visible under new | "erase": [{"rect": [...]}] |
| dialogue font wrong | sentences entry "ttf": "FontName.ttf" |
| FAILED | read the first error line: it names the spec line |

3 tries max per slot, then note it in state.json "notes" and move on.
