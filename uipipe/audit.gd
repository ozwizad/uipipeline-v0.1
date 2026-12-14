extends SceneTree
# godot --path P --script res://audit.gd -- res://scenes/x.tscn out_prefix
# Game-readiness checks inside the real engine; writes <out_prefix>.json and screenshots.
var report = {}

func controls(n, acc):
	if n is Control:
		acc.append(n)
	for c in n.get_children():
		controls(c, acc)
	return acc

func vis_rect():
	return root.get_visible_rect()

func shot(path):
	root.get_texture().get_image().save_png(path)

func btn_mean(b):
	var img = root.get_texture().get_image()
	var r = b.get_global_rect()
	var s = 0.0
	var n = 0
	var vs = root.get_visible_rect().size
	var sx = img.get_width() / vs.x
	var sy = img.get_height() / vs.y
	for y in range(int(r.position.y * sy) + 4, int(r.end.y * sy) - 4, 3):
		for x in range(int(r.position.x * sx) + 4, int(r.end.x * sx) - 4, 3):
			if x >= 0 and y >= 0 and x < img.get_width() and y < img.get_height():
				var c = img.get_pixel(x, y)
				s += c.r + c.g + c.b
				n += 1
	return s / max(n, 1)

func _initialize():
	var args = OS.get_cmdline_user_args()
	var ps = load(args[0]) as PackedScene
	if ps == null:
		report["error"] = "scene failed to load"
		finish(args[1])
		return
	var inst = ps.instantiate()
	root.add_child(inst)
	await wait(6)
	var sizes = [Vector2i(720, 1280), Vector2i(720, 1560), Vector2i(1080, 2400), Vector2i(900, 1200)]
	report["sizes"] = {}
	for sz in sizes:
		DisplayServer.window_set_size(sz)
		root.size = sz
		await wait(6)
		var vr = vis_rect()
		var outside = []
		for c in controls(inst, []):
			if not c.is_visible_in_tree():
				continue
			var r = c.get_global_rect()
			if r.position.x < vr.position.x - 4 or r.position.y < vr.position.y - 4 or r.end.x > vr.end.x + 4 or r.end.y > vr.end.y + 4:
				outside.append(str(inst.get_path_to(c)))
		var key = "%dx%d" % [sz.x, sz.y]
		report["sizes"][key] = {"visible_rect": [vr.position.x, vr.position.y, vr.size.x, vr.size.y], "outside": outside}
		shot("%s_%s.png" % [args[1], key])
	DisplayServer.window_set_size(sizes[0])
	root.size = sizes[0]
	await wait(4)
	# touch targets, fonts (Turkish), long text
	var small = []
	var missing = {}
	var overflow = []
	var tr_chars = "ğüşıöçĞÜŞİÖÇ"
	# layout already wider/taller than the screen (before any text change): name the outermost culprits
	var base_rect = _content_rect(inst)
	var out_now = []
	if not vis_rect().grow(2).encloses(base_rect):
		# deepest controls whose own minimum size no longer fits the screen (that is where to cut)
		var vs = vis_rect().size
		var big = []
		for c in controls(inst, []):
			if c != inst and c.is_visible_in_tree() and not _in_scroll(c) and c.name != "Safe":
				var m = c.get_combined_minimum_size()
				if m.x > vs.x * 0.92 or m.y > vs.y * 0.97:
					big.append(c)
		for c in big:
			var deeper = false
			for d in big:
				if d != c and c.is_ancestor_of(d):
					deeper = true
			if not deeper:
				out_now.append("%s (min %dx%d, ekran %dx%d)" % [str(inst.get_path_to(c)), c.get_combined_minimum_size().x, c.get_combined_minimum_size().y, vs.x, vs.y])
		if out_now.is_empty():
			out_now.append("içerik ekrandan taşıyor: %s" % str(base_rect))
	report["layout_overflow"] = out_now
	for c in controls(inst, []):
		var p = str(inst.get_path_to(c))
		if c is BaseButton:
			var s = c.get_global_rect().size
			if min(s.x, s.y) < 44:
				small.append(p)
		if c is Label or c is Button or c is RichTextLabel:
			var f = c.get_theme_font("normal_font" if c is RichTextLabel else "font")
			if f:
				var miss = ""
				for ch in tr_chars:
					if not f.has_char(ch.unicode_at(0)):
						miss += ch
				if miss != "":
					missing[p] = miss
		if c is Label and c.text.length() > 0:
			var before = c.get_global_rect()
			var t = c.text
			c.text = t + " " + t + " İŞÇĞÜÖ"
			await wait(2)
			var after = c.get_global_rect()
			var parent_r = (c.get_parent() as Control).get_global_rect() if c.get_parent() is Control else vis_rect()
			# the box must not grow with longer text (it would push or cover its neighbours)
			if c.get_parent() is Container:
				# container layouts are meant to grow; a problem only if the screen no longer holds it
				var cr = _content_rect(inst)
				if not _in_scroll(c) and not vis_rect().grow(2).encloses(cr) and (cr.size.x > base_rect.size.x + 2 or cr.size.y > base_rect.size.y + 2):
					overflow.append(p)
			elif after.size.x > before.size.x + 2 or after.size.y > before.size.y + 2 or after.position.distance_to(before.position) > 2:
				overflow.append(p)
			c.text = t
	# text drawn on top of other text, and text too small to read on a phone. Lesson (Merchant): the live game had
	# "RATIONS 18G" under the "MERGE GEAR" header and 16 px card names; nothing flagged either.
	var texts = []
	var tiny = []
	for c in controls(inst, []):
		if not c.is_visible_in_tree():
			continue
		if (c is Label or c is Button) and String(c.text).strip_edges() != "":
			var fs = c.get_theme_font_size("font_size")
			var r = c.get_global_rect()
			var rr = r
			if c is Label:  # the drawn text, not the (often wide) label box
				var f = c.get_theme_font("font")
				if f:
					var tw = min(r.size.x, f.get_string_size(c.text, c.horizontal_alignment, -1, fs).x)
					var x0 = r.position.x + (0.0 if c.horizontal_alignment == 0 else ((r.size.x - tw) * (0.5 if c.horizontal_alignment == 1 else 1.0)))
					var th = min(r.size.y, f.get_height(fs) * max(1, c.get_line_count()))
					var y0 = r.position.y + (0.0 if c.vertical_alignment == 0 else ((r.size.y - th) * (0.5 if c.vertical_alignment == 1 else 1.0)))
					rr = Rect2(x0, y0, tw, th)
			texts.append([c, rr])
			if fs < 16:
				tiny.append("%s (%d px)" % [str(inst.get_path_to(c)), fs])
	var overlaps = []
	for i in texts.size():
		for j in range(i + 1, texts.size()):
			var a = texts[i]
			var b = texts[j]
			if a[0].is_ancestor_of(b[0]) or b[0].is_ancestor_of(a[0]):
				continue
			var ix = a[1].intersection(b[1])
			if ix.get_area() > 0.15 * min(a[1].get_area(), b[1].get_area()):
				overlaps.append("%s <> %s" % [str(inst.get_path_to(a[0])), str(inst.get_path_to(b[0]))])
	report["text_overlap"] = overlaps
	report["tiny_text"] = tiny
	report["small_touch_targets"] = small
	report["fonts_missing_turkish"] = missing
	report["long_text_overflow"] = overflow
	# hover / press on every button: does the look change?
	var states = {}
	await wait(2)
	for c in controls(inst, []):
		if c is BaseButton and not c.disabled:
			var p = str(inst.get_path_to(c))
			var r = c.get_global_rect()
			# look at the button's states without running the game's handlers: a LEAVE press changed the scene and
			# the audit hung on the real Merge Fate Merchant (lesson). Disconnect, test, reconnect.
			var saved = []
			for sig in ["pressed", "button_down", "button_up", "toggled"]:
				for con in c.get_signal_connection_list(sig):
					saved.append([sig, con["callable"], con["flags"]])
					c.disconnect(sig, con["callable"])
			var base = btn_mean(c)
			var mm = InputEventMouseMotion.new()
			mm.position = r.get_center()
			mm.global_position = r.get_center()
			Input.parse_input_event(mm)
			root.push_input(mm)
			await wait(3)
			var hov = btn_mean(c)
			var down = InputEventMouseButton.new()
			down.button_index = MOUSE_BUTTON_LEFT
			down.pressed = true
			down.position = r.get_center()
			down.global_position = r.get_center()
			root.push_input(down)
			await wait(3)
			var prs = btn_mean(c)
			var up = down.duplicate()
			up.pressed = false
			root.push_input(up)
			await wait(2)
			states[p] = {"normal": snapped(base, 0.01), "hover": snapped(hov, 0.01), "pressed": snapped(prs, 0.01),
				"hover_changes": abs(hov - base) > 0.02, "pressed_changes": abs(prs - base) > 0.02}
			for sv in saved:
				if not c.is_connected(sv[0], sv[1]):
					c.connect(sv[0], sv[1], sv[2])
			var away = InputEventMouseMotion.new()
			away.position = Vector2(2, 2)
			away.global_position = Vector2(2, 2)
			root.push_input(away)
			await wait(2)
	report["button_states"] = states
	finish(args[1])

func wait(n):
	for i in n:
		await process_frame

func finish(prefix):
	var f = FileAccess.open(prefix + ".json", FileAccess.WRITE)
	f.store_string(JSON.stringify(report, "  "))
	f.close()
	quit()


func _in_scroll(c: Node) -> bool:
	var n = c.get_parent()
	while n:
		if n is ScrollContainer:
			return true
		n = n.get_parent()
	return false

func _content_rect(inst: Control) -> Rect2:
	var r := Rect2()
	var first := true
	for c in controls(inst, []):
		if not c.is_visible_in_tree() or c is TextureRect and c.name == "Background":
			continue
		if _in_scroll(c):
			continue
		var g = c.get_global_rect()
		r = g if first else r.merge(g)
		first = false
	return r
