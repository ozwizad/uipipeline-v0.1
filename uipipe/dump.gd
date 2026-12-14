extends SceneTree
# godot --path <project> --script res://uipipe_dump.gd -- <scene> <out.json> [setup.gd]
# Writes every visible Control: path, class, global rect, theme variation, text. A setup script (static func
# setup(root: Node)) can put autoloads into the state the screen needs (e.g. GameManager.current_room_type).
func _initialize():
	var a = OS.get_cmdline_user_args()
	if a.size() > 2 and a[2] != "":
		var st = load(a[2])
		if st and st.has_method("setup"):
			st.setup(root)
	var ps = load(a[0])
	if ps == null:
		quit(1)
		return
	var inst = ps.instantiate()
	root.add_child(inst)
	for i in 20:
		await process_frame
	var out = []
	_walk(inst, inst, out)
	var f = FileAccess.open(a[1], FileAccess.WRITE)
	f.store_string(JSON.stringify(out))
	f.close()
	quit()

func _walk(inst, n, out):
	if n is Control and n.is_visible_in_tree():
		var r = n.get_global_rect()
		var d = {"path": str(inst.get_path_to(n)), "class": n.get_class(), "rect": [r.position.x, r.position.y, r.end.x, r.end.y],
			"variation": str(n.theme_type_variation), "owned": n.owner == inst or n == inst,
			"min": [n.get_combined_minimum_size().x, n.get_combined_minimum_size().y]}
		if "text" in n:
			d["text"] = str(n.text)
		out.append(d)
	for c in n.get_children():
		_walk(inst, c, out)
