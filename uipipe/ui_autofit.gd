@tool
extends Control
## uipipe: keeps a Label/Button text inside the box the reference gave it.
## Longer text (translations, bigger numbers) first shrinks the font down to min_scale, then is trimmed with "…".
@export_range(0.3, 1.0) var min_scale := 0.6
var _base := -1
var _base_ls := 0
var _last := ""
var _last_size := Vector2.ZERO

func _ready():
	if "clip_text" in self:
		self.clip_text = true
	if "text_overrun_behavior" in self:
		self.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_refit()

func _process(_d):
	if self.text != _last or size != _last_size:
		_refit()

func _refit():
	_last = self.text
	_last_size = size
	var font = get_theme_font("font")
	if font == null:
		return
	if _base < 0:
		_base = get_theme_font_size("font_size")
		if has_theme_constant("line_spacing"):
			_base_ls = get_theme_constant("line_spacing")
	var wrap = ("autowrap_mode" in self) and self.autowrap_mode != TextServer.AUTOWRAP_OFF
	var avail = size
	if is_class("Button"):
		avail -= get_theme_stylebox("normal").get_minimum_size()
	var s = _base
	var lo = int(_base * min_scale)
	while s > lo:
		var fits
		var ls = int(round(_base_ls * float(s) / _base))  # tight reference line spacing scales with the font
		if wrap:
			var hh = font.get_multiline_string_size(self.text, HORIZONTAL_ALIGNMENT_LEFT, avail.x, s).y
			var n = max(1, int(round(hh / font.get_height(s))))
			fits = hh + (n - 1) * ls <= avail.y + 1
		else:
			fits = font.get_string_size(self.text, HORIZONTAL_ALIGNMENT_LEFT, -1, s).x <= avail.x
		if fits:
			break
		s -= 1
	add_theme_font_size_override("font_size", s)
	if _base_ls != 0 and "autowrap_mode" in self:
		add_theme_constant_override("line_spacing", int(round(_base_ls * float(s) / _base)))
