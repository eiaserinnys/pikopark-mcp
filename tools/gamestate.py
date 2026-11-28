"""Game state from memory (PICO PARK build 26070852), read by the bridge's `actors` command.

How the DLL finds the live actors (native/proxy/state.cpp):
  [image+0xb9a038] SeqManager ->+0x08 current Seq -> (pointer to a SideActionStage inside the Seq object:
  SeqStage +0x90, SeqTitle +0x1328, ...) -> SideActionStage +0x130 -> list heads (group 0 objects, 1 players)
  every actor: circular list, +0x60 next, +0x68 prev, +0x58 group owner, +0x78 stage
  actor: +0x00 vtable (RTTI class), +0x14 name, +0x44 x, +0x48 y (float; y = bottom, grows downward)
  SideActionPlayer: +0x110 vx, +0x114 vy, +0x408 state object (Default/Clear/Dead/Plane/Null), +0x410 state id
  stage: +0xa0 camera x, +0xa4 camera y (left/top of the view, world units; view = 1280x720 / stage scale)

census() is kept for discovery: an RTTI scan of all memory (slow; also finds freed objects)."""
import json, os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, ROOT


class Actor:
    def __init__(self, d):
        self.addr = int(d["a"], 16) if isinstance(d.get("a"), str) else d.get("a", 0)
        self.cls = d.get("c", "")
        self.name = d.get("n", "")
        self.x, self.y = d.get("x", 0.0), d.get("y", 0.0)
        self.group = d.get("g", -1)
        self.state = (d.get("st") or "").lower()
        self.vx, self.vy = d.get("vx", 0.0), d.get("vy", 0.0)

    def __repr__(self):
        st = f" [{self.state}]" if self.state else ""
        return f"{self.cls}:{self.name}@{self.x:.1f},{self.y:.1f}{st}"


class State:
    def __init__(self, b: Bridge):
        self.b = b
        self.actors: list[Actor] = []
        self.seq = ""
        self.cam = None
        self.frame = 0

    def raw(self, addr, n):
        r = self.b.cmd(f"read {addr:x} {n}")
        return bytes.fromhex(r[3:]) if r.startswith("ok") else None

    def read_actors(self):
        j = json.loads(self.b.cmd("actors"))
        self.seq, self.cam, self.frame = j.get("seq", ""), j.get("cam"), j.get("frame", 0)
        self.actors = [Actor(a) for a in j.get("actors", [])]
        return self.actors

    refresh_players = read_actors

    def players(self):
        ps = [a for a in self.actors if a.cls == "Player"]
        return sorted(ps, key=lambda a: int(a.name[6:]) if a.name[6:].isdigit() else 99)

    def by_class(self, cls):
        return [a for a in self.actors if a.cls == cls]

    def census(self, filt="SideAction"):
        """Discovery only: RTTI scan of all memory -> [(addr, class)] (includes freed objects)."""
        path = os.path.join(ROOT, "scratch", "census_state.txt")
        r = self.b.cmd(f"census {path} {filt}")
        if not r.startswith("ok"):
            raise RuntimeError(r)
        return [(int(l.split()[0], 16), l.split()[1]) for l in open(path)]


if __name__ == "__main__":
    import time
    b = Bridge(); b.cmd("pause")
    s = State(b)
    t = time.perf_counter(); s.read_actors(); dt = time.perf_counter() - t
    print(f"seq={s.seq} cam={s.cam} actors={len(s.actors)} read in {dt * 1000:.1f} ms")
    for a in s.actors:
        print(f"  g{a.group} {a}")
