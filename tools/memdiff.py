"""Find fields that track a player's movement: dump every SideActionPlayer, move one pad, dump again, diff.
usage: memdiff.py [pad=0] [size=0x600]"""
import os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, ROOT

pad = int(sys.argv[1]) if len(sys.argv) > 1 else 0
size = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x600
b = Bridge()
b.cmd("pause")
census = os.path.join(ROOT, "scratch", "census_players.txt")
print(b.cmd(f"census {census} SideActionPlayer"))
objs = [int(l.split()[0], 16) for l in open(census) if l.split()[1] == "SideActionPlayer"]


def dump(a):
    r = b.cmd(f"read {a:x} {size}")
    return bytes.fromhex(r[3:]) if r.startswith("ok") else None


before = {a: dump(a) for a in objs}
b.cmd(f"pad {pad} Action_Right=1"); b.cmd("step 20"); b.cmd(f"pad {pad} Action_Right=0"); b.cmd("step 2")
mid = {a: dump(a) for a in objs}
b.cmd(f"pad {pad} Action_Left=1"); b.cmd("step 10"); b.cmd(f"pad {pad} Action_Left=0"); b.cmd("step 2")
after = {a: dump(a) for a in objs}

for a in objs:
    x, y, z = before[a], mid[a], after[a]
    if not x or not y or not z:
        print(f"{a:x} unreadable"); continue
    hits = []
    for o in range(0, size - 3, 4):
        f0, f1, f2 = (struct.unpack_from("<f", d, o)[0] for d in (x, y, z))
        if f0 != f1 and all(abs(v) < 1e6 for v in (f0, f1, f2)) and (f1 - f0) * (f2 - f1) < 0:
            hits.append(f"+{o:#x}: {f0:.2f} -> {f1:.2f} -> {f2:.2f}")
    if hits:
        print(f"{a:x} moved:", "; ".join(hits[:12]))
print(f"{len(objs)} players checked")
