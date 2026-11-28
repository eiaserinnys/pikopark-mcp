"""Follow the +0x60 (next) links from an actor and print every node: class (RTTI), name, x, y.
usage: walk_list.py [ActorName=Key]"""
import os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge
from gamestate import State

b = Bridge(); b.cmd("pause")
s = State(b); s.census()
vt = {}
for tok in b.cmd("vtables")[3:].split():
    name, rest = tok.rsplit("@", 1); addr, off = rest.split("+"); vt[int(addr, 16)] = name
start = next(a for a in s.actors if a.name == (sys.argv[1] if len(sys.argv) > 1 else "Key"))
node, seen = start.addr, set()
while node and node not in seen and len(seen) < 500:
    seen.add(node)
    d = s.raw(node, 0x70)
    if not d:
        print(f"{node:x} unreadable"); break
    cls = vt.get(struct.unpack_from("<Q", d, 0)[0], "?")
    nm = d[0x14:0x30].split(b"\0")[0]
    nm = nm.decode("ascii", "replace") if nm and all(32 <= c < 127 for c in nm) else ""
    x, y = struct.unpack_from("<ff", d, 0x44)
    owner, nxt, prv = struct.unpack_from("<QQQ", d, 0x58)
    print(f"{node:x} {cls:40} {nm:16} x={x:9.1f} y={y:9.1f} owner={owner:x}")
    node = nxt
print(len(seen), "nodes; back at start" if node == start.addr else f"ended at {node:x}")
