"""Turn a refscreen scene into the game's scene: point the script at the game script, drop grading-only nodes
(sprites/labels the game draws itself), insert extra node blocks after a given node.
usage: python refscreen_to_game.py ENGINE.tscn OUT.tscn --script res://scenes/X.gd --drop node_,nlabel_
       [--root DungeonMap] [--after Bg EXTRA.tscnpart]"""
import re, sys, argparse
ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("out")
ap.add_argument("--script", required=True)
ap.add_argument("--drop", default="")
ap.add_argument("--root")
ap.add_argument("--after", nargs=2, metavar=("NODE", "FILE"))
ap.add_argument("--subres", default="")
a = ap.parse_args()
s = open(a.src).read()
head, body = s.split("\n\n[node", 1)
body = "[node" + body
blocks = re.split(r"\n(?=\[node )", body)
drops = [d for d in a.drop.split(",") if d]
keep = [b for b in blocks if not any(re.match(r'\[node name="%s' % re.escape(d), b) for d in drops)]
head = re.sub(r'path="[^"]*_ref\.gd" id="s"', 'path="%s" id="s"' % a.script, head)
head = "\n".join(l for l in head.split("\n") if not any(('id="sp_%s' % d.rstrip("_")) in l for d in drops))
out = []
for b in keep:
    b = b.rstrip("\n")
    if a.root and b.startswith("[node name=") and 'parent=' not in b.split("\n")[0]:
        b = re.sub(r'\[node name="[^"]+"', '[node name="%s"' % a.root, b, count=1)
    out.append(b)
    if a.after and b.startswith('[node name="%s"' % a.after[0]):
        out.append(open(a.after[1]).read().strip("\n"))
extra = ("\n\n" + open(a.subres).read().strip("\n")) if a.subres else ""
open(a.out, "w", encoding="utf-8").write(head + extra + "\n\n" + "\n\n".join(out) + "\n")
