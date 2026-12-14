# Stage 0: new machine (once). Windows commands; macOS/Linux the same with / paths.
1. Unzip uipipe.zip, then uipipe_fonts.zip INTO the uipipe folder (creates uipipe\fonts\).
2. `py -3.14 -m venv .venv` (or 3.12/3.13; 3.10 cannot install numpy 2.5) and `.venv\Scripts\activate`.
3. `python -m pip install -r requirements.txt` (pinned: same OCR readings as golden.json).
4. Godot 4.x is found on PATH, in the usual folders and in WinGet packages; otherwise `setx UIPIPE_GODOT "C:\path\Godot_v4.x_win64_console.exe"`
   (console build: its output can be read), then open a new terminal.
5. `python tools/get_fonts.py` (needs git; better dialogue fonts; one time, ~165 MB).
6. `python -m uipipe.doctor` -> must end with `OK: engine ready` (it rebuilds Hamlet and compares with the
   reference machine). Any FAIL line says the fix. Do not start screens before OK.
