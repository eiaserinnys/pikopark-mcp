"""Send every player into the door, nearest first (cats collide, so the way must be clear).
Works in any room with a Goal (the title's player-count room, stage exits)."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge
from gamestate import State

RIGHT, LEFT, UP = 1 << 5, 1 << 4, 1 << 2   # padbits: bit k = digital action handle k+1


def enter_all(b, max_frames=4000):
    s = State(b); s.read_actors()
    goals = s.by_class("Goal")
    if not goals:
        return "no Goal here (seq=%s)" % s.seq
    target = goals[0].x + 6
    n = len(s.players())
    masks = [0] * n
    used = 0
    while used < max_frames:
        s.read_actors()
        ps = s.players()
        left = [i for i, p in enumerate(ps) if p.state == "default"]
        if not left:
            return "all in (frame %d)" % s.frame
        i = min(left, key=lambda k: abs(ps[k].x - target))
        dx = target - ps[i].x
        masks = [0] * n
        if abs(dx) >= 3:
            masks[i] = RIGHT if dx > 0 else LEFT
            b.cmd("padbits " + " ".join(map(str, masks))); b.cmd("step 1"); used += 1
            continue
        masks[i] = UP
        b.cmd("padbits " + " ".join(map(str, masks))); b.cmd("step 4")
        b.cmd("padbits " + " ".join(["0"] * n)); b.cmd("step 8"); used += 12
    b.cmd("padbits " + " ".join(["0"] * n))
    return "gave up"


if __name__ == "__main__":
    b = Bridge(); b.cmd("pause")
    print(enter_all(b))
    print(b.cmd("step 180"))
