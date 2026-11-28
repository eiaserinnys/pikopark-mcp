"""Print a window of fields (as float and int) for every object of a class, side by side.
usage: memfields.py CLASS START END   (hex offsets)"""
import os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, ROOT

cls, start, end = sys.argv[1], int(sys.argv[2], 0), int(sys.argv[3], 0)
b = Bridge()
b.cmd("pause")
census = os.path.join(ROOT, "scratch", f"census_{cls}.txt")
b.cmd(f"census {census} {cls}")
objs = [int(l.split()[0], 16) for l in open(census) if l.split()[1] == cls]
data = {}
for a in objs:
    r = b.cmd(f"read {a:x} {end}")
    data[a] = bytes.fromhex(r[3:]) if r.startswith("ok") else None
print("off   " + " ".join(f"{a & 0xffffff:>14x}" for a in objs))
for o in range(start, end, 4):
    row = []
    for a in objs:
        d = data[a]
        if not d: row.append(" " * 14); continue
        f = struct.unpack_from("<f", d, o)[0]; i = struct.unpack_from("<i", d, o)[0]
        row.append(f"{f:14.2f}" if 1e-3 < abs(f) < 1e6 else f"{i:14d}")
    print(f"{o:#05x} " + " ".join(row))
