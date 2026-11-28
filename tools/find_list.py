"""Look for the live actor list: places that hold pointers to several known live actors close together."""
import os, sys, struct
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge
from gamestate import State

b = Bridge(); b.cmd("pause")
s = State(b); s.census()
live = {a.addr: a for a in s.actors if a.name in ("Key", "Goal", "SwitchBridge", "Bridge", "WeightedLift") or a.name.startswith("Player")}
print("live:", {hex(k): v.name for k, v in live.items()})
refs = {}
for addr, a in live.items():
    r = b.cmd(f"findptr {addr:x} 50")
    refs[addr] = [int(x, 16) for x in r.split()[1:]]
    print(f"{a.name:14} {addr:x}: {len(refs[addr])} refs  {' '.join(hex(x) for x in refs[addr][:8])}")

# cluster: reference locations within 4 KB of each other, from different actors
allrefs = sorted((loc, addr) for addr, locs in refs.items() for loc in locs)
best = {}
for loc, addr in allrefs:
    key = loc & ~0xFFF
    best.setdefault(key, set()).add(addr)
for page, addrs in sorted(best.items(), key=lambda kv: -len(kv[1]))[:8]:
    print(f"page {page:x}: {len(addrs)} distinct actors -> {[live[a].name for a in addrs]}")
