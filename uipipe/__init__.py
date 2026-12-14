"""uipipe: reference UI screenshot -> Godot 4 Theme + scene.

Stages: detect (OCR + vision boxes + edge snap + repeat finder) -> slice
(text removal, 9-slice) -> emit (Theme.tres, .tscn) -> verify (render in Godot, SSIM).
"""
__version__ = "0.1"
