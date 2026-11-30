"""Scripted play: all eight cats driven at once, frame by frame, each cat running its own task (a Python
generator that yields the buttons for the next frame). At chosen moments the screen and the state text the
agents would get are saved side by side, for checking the text against the screen.

usage: autoplay.py W S [--here] [--no-rec]
  writes scratch/autoplay/W-S/: shots, autoplay-W-S.html (screen + text), play.mp4"""
from __future__ import annotations

import argparse
import base64
import datetime
import html
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image                      # noqa: E402
from pikopark.game import Game, BIT        # noqa: E402
from pikopark import screen                # noqa: E402
import goto_stage                          # noqa: E402

L, R, U, J = BIT["left"], BIT["right"], BIT["up"], BIT["jump"]
N = 8


class Died(Exception):
    pass


class Stuck(Exception):
    pass


class Pilot:
    def __init__(self, g: Game, out: str):
        self.g, self.out = g, out
        self.s = g.snap()
        self.hist = [self.s]
        self.caps = []
        self.masks = [0] * N
        self.log = []

    # ---------- looking ----------
    def ps(self):
        return self.s.players

    def p(self, i):
        return self.s.players[i]

    def objs(self, cls):
        return sorted((a for a in self.s.objects() if a.cls == cls), key=lambda a: a.x)

    def obj(self, cls, k=0):
        o = self.objs(cls)
        return o[k] if len(o) > k else None

    def standing(self, i, frames=3) -> bool:
        """On something: no vertical speed, or a steady one (riding a moving board); in the air the speed
        changes every frame (gravity)."""
        if len(self.hist) < frames + 1:
            return False
        vs = [h.players[i].vy for h in self.hist[-(frames + 1):]]
        return all(abs(v) < 1.5 for v in vs) and all(abs(a - b) < 0.15 for a, b in zip(vs, vs[1:]))

    def on_head(self, i, j) -> bool:
        return j in screen.heads_under(self.ps(), i)

    def carrier(self):
        k = self.obj("Key")
        return self.g.key_carrier(k, self.ps()) if k else None

    # ---------- running ----------
    def run(self, tasks: dict, until=None, max_frames=3000, what="", log_every=0):
        """Run the tasks (cat index -> generator) together until all are done (or until(pilot) is true)."""
        gens = dict(tasks)
        for f in range(max_frames):
            if log_every and f % log_every == 0:
                print(f"    [{what} +{f}] " + " ".join(f"P{i + 1}({q.x:.0f},{q.y:.0f})" for i, q in enumerate(self.ps())))
            if until is not None and until(self):
                return
            masks = [0] * N
            for i, gen in list(gens.items()):
                try:
                    masks[i] = next(gen) or 0
                except StopIteration:
                    del gens[i]
            if not gens and until is None:
                self.release()
                return
            self.frame(masks)
        self.release()
        raise Stuck(f"{what}: not done in {max_frames} frames")

    def frame(self, masks):
        self.masks = masks
        self.g.set_inputs(masks)
        self.g.step(1)
        s = self.g.snap()
        if s.seq == "SeqStage" and (not s.players or any(p.state == "dead" for p in s.players)):
            raise Died(f"frame {s.frame}: a cat died / the stage restarted")
        self.s = s
        self.hist = (self.hist + [s])[-6:]

    def release(self):
        self.g.set_inputs([0] * N)

    def idle(self, n):
        for _ in range(n):
            self.frame([0] * N)

    # ---------- capture ----------
    def cap(self, tag, note=""):
        """Screenshot + the state text for this very frame."""
        self.g.prev_snap = self.hist[-2] if len(self.hist) > 1 else None
        self.g.last_masks = self.masks
        text = self.g.describe(self.s)
        path = os.path.join(self.out, f"{len(self.caps):02d}-{tag}.png")
        self.g.shot(path)
        self.caps.append({"tag": tag, "note": note, "png": path, "text": text, "frame": self.s.frame})
        print(f"  [cap] {tag} (frame {self.s.frame})")

    def report(self, title, result):
        def b64(path):
            buf = io.BytesIO()
            Image.open(path).convert("RGB").resize((640, 360)).save(buf, "JPEG", quality=85)
            return base64.b64encode(buf.getvalue()).decode()
        parts = [f"<html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
                 "<style>body{font-family:sans-serif;margin:16px} pre{font-size:12px;white-space:pre-wrap;margin:0}"
                 " td{vertical-align:top;padding:6px;border-top:1px solid #ccc} img{max-width:100%}</style></head><body>",
                 f"<h2>{html.escape(title)}</h2><p>{datetime.datetime.now():%Y-%m-%d %H:%M} 쨌 {html.escape(result)}</p><table>"]
        for c in self.caps:
            parts.append(f"<tr><td style='width:660px'><b>{html.escape(c['tag'])}</b> (frame {c['frame']})<br>"
                         f"{html.escape(c['note'])}<br><img width=640 src='data:image/jpeg;base64,{b64(c['png'])}'></td>"
                         f"<td><pre>{html.escape(c['text'])}</pre></td></tr>")
        parts.append("</table></body></html>")
        path = os.path.join(self.out, f"autoplay-{os.path.basename(self.out)}.html")
        open(path, "w", encoding="utf-8").write("\n".join(parts))
        return path

    # ---------- tasks (generators: yield the buttons of cat i for the next frame) ----------
    def toward(self, i, x, tol=2):
        dx = x - self.p(i).x
        return 0 if abs(dx) <= tol else (R if dx > 0 else L)

    def jump(self, i, steer=None, hold=20):
        """Release one frame, hold jump `hold` frames, then keep steering until landed.
        steer: None, a target x, or a function giving one."""
        tx = (lambda: steer()) if callable(steer) else (lambda: steer)
        yield 0
        for _ in range(hold):
            yield J | (self.toward(i, tx()) if tx() is not None else 0)
        k = 0
        while not self.standing(i):
            k += 1
            if k > 240:
                raise Stuck(f"P{i + 1} did not land")
            yield self.toward(i, tx()) if tx() is not None else 0

    def go(self, i, x, tol=2, hop=True, timeout=1500):
        """Walk to x; when blocked while standing (a step, a pillar top), hop toward x."""
        still = 0
        for _ in range(timeout):
            p = self.p(i)
            if abs(x - p.x) <= tol and self.standing(i, 2):
                return
            m = self.toward(i, x, tol)
            if m and len(self.hist) > 1 and abs(self.hist[-2].players[i].x - p.x) < 0.3 and self.standing(i):
                still += 1
            else:
                still = 0
            if not hop and still >= 10 and abs(x - p.x) <= 8:
                return                        # blocked just short of it: close enough
            if hop and still >= 3:
                still = 0
                yield from self.jump(i, x)
                continue
            yield m
        raise Stuck(f"P{i + 1} could not get to x={x} (at {self.p(i).x:.0f})")

    def push(self, i, direction, done, timeout=1500):
        """Hold a direction until done(pilot)."""
        for _ in range(timeout):
            if done(self):
                return
            yield direction
        raise Stuck(f"P{i + 1} pushing: not done")

    def climb_onto(self, i, j, timeout=900):
        """Get onto cat j's head: walk next to it, jump steering onto it, retry until standing there."""
        still = 0
        for _ in range(timeout):
            if self.on_head(i, j) and self.standing(i, 2):
                return
            a, b = self.p(i), self.p(j)
            dx = b.x - a.x
            blocked = len(self.hist) > 1 and abs(self.hist[-2].players[i].x - a.x) < 0.3 and self.standing(i)
            still = still + 1 if blocked else 0
            if (abs(dx) <= 38 or still >= 3) and self.standing(i):
                still = 0
                yield from self.jump(i, lambda: self.p(j).x)
                continue
            yield self.toward(i, b.x - (34 if dx > 0 else -34))
        raise Stuck(f"P{i + 1} could not get onto P{j + 1}")

    def wait(self, cond, timeout=3000):
        for _ in range(timeout):
            if cond(self):
                return
            yield 0
        raise Stuck("waited too long")

    def enter_door(self, order=None, timeout=4000):
        """Everyone into the door, nearest first (as tools/enter_door.py)."""
        target = self.obj("Goal").x + 6
        tries = {}
        for _ in range(6 * N):
            left = [i for i, p in enumerate(self.ps()) if p.state != "clear"]
            if not left:
                return
            ps = self.ps()
            ridden = {j for k in left for j in screen.heads_under(ps, k)}
            on_heads = {k for k in left if screen.heads_under(ps, k)}
            # on the ground (a cat with others on its head goes in fine; one standing on a head cannot)
            free = [k for k in left if k not in on_heads]
            if not free:
                # only stacks left: the cats on top step down, away from the door, and try again
                tops = [k for k in left if k in on_heads and k not in ridden]
                away = target - 120 if target - 120 > 0 else target + 120
                try:
                    self.run({k: self.go(k, away - 34 * n, tol=6) for n, k in enumerate(tops)},
                             until=lambda q: all(not screen.heads_under(q.ps(), k) and q.standing(k) for k in tops),
                             max_frames=400, what="down from the stack")
                except Stuck:
                    pass
                continue
            # nearest first; one with a cat on its head (it cannot jump) or one that already failed waits
            i = min(free, key=lambda k: (tries.get(k, 0), k in ridden, abs(self.p(k).x - target)))
            tries[i] = tries.get(i, 0) + 1
            try:      # in front of the door is enough (the door is 64 wide)
                self.run({i: self.go(i, target, tol=16 if tries[i] == 1 else 2, timeout=400)}, max_frames=450,
                         what=f"P{i + 1} to the door")
            except Stuck:
                # could not get there (a step it cannot jump with cats on its head): they get off first
                riders = [k for k in left if i in screen.heads_under(self.ps(), k)]
                away = target - 160 if target - 160 > 0 else target + 160
                try:
                    self.run({k: self.go(k, away - 34 * n, tol=6) for n, k in enumerate(riders)},
                             max_frames=400, what="off its head")
                except Stuck:
                    pass
                continue
            m = [0] * N
            m[i] = U
            for _ in range(4):
                self.frame(m)
            self.idle(8)
        raise Stuck("not everyone got in: " + ", ".join(f"P{i + 1}" for i, p in enumerate(self.ps())
                                                         if p.state != "clear"))


# ======================================================================================
def stall(get, frames=40, eps=0.05, moved_first=True):
    """A test that turns true once get() has not changed for `frames` game frames in a row (counted once
    per frame however often it is asked); with moved_first, only after it has moved at all."""
    st = {"v": None, "n": 0, "f": None, "moved": False, "v0": None}

    def test(q=None):
        v = get()
        f = q.s.frame if q is not None else None
        if st["v0"] is None:
            st["v0"] = v
        if abs(v - st["v0"]) > 1:
            st["moved"] = True
        if f is None or f != st["f"]:
            st["n"] = st["n"] + 1 if st["v"] is not None and abs(v - st["v"]) < eps else 0
            st["v"], st["f"] = v, f
        return st["n"] >= frames and (st["moved"] or not moved_first)
    return test


CARRIER = 3   # 1-2: P4 takes the key


def play_1_2(p: Pilot):
    """push02: 3 cats push the "3" pillar to the wall, a 3-cat tower takes the key; all 8 push the "8" pillar
    into the 1-chip shaft (it sticks up 48: a step); cross; over the "4" box with a cat as the step; that cat
    goes back to the low step, the others push the box left against it; the step cat crosses on the box."""
    p.cap("start", "the stage as it starts")
    pil3 = lambda: p.objs("BigBox")[0]
    still3 = stall(lambda: pil3().x)
    p.run({i: p.push(i, L, lambda q: pil3().x < 73 or still3(q)) for i in (0, 1, 2)}, what="push the 3 pillar")
    p.idle(10)
    key = p.obj("Key")
    # a 3-high tower under the key: P1 base, P2 on P1; P3 (next in the row) is a step for P4 to get up
    bx = max(key.x, pil3().x + 24 + 17)                  # against the pushed pillar if the key is closer
    p.run({0: p.go(0, bx, tol=2, hop=False)}, what="base under the key")
    p.run({1: p.climb_onto(1, 0)}, what="P2 onto P1")
    p.run({2: p.go(2, p.p(0).x + 34, tol=2, hop=False)}, what="P3 next to P1")
    p.run({3: p.climb_onto(3, 2)}, what="P4 onto P3")
    p.run({3: p.climb_onto(3, 1)}, what="P4 onto P2")
    p.cap("tower", "P1-P2-P4 tower under the key (P3 was the step), before the top cat jumps")
    p.run({3: p.jump(3, None)}, what="P4 jumps for the key")
    if p.carrier() != CARRIER:
        raise Stuck(f"key not taken (carrier {p.carrier()})")
    # down: top cat off to the right (over P3), then the middle one
    p.run({3: p.go(3, 300, hop=False)}, what="P4 down")
    p.run({1: p.go(1, 260, hop=False)}, what="P2 down")
    # everyone to the left side of the 8 pillar, in a row, and push it right
    pil8 = lambda: p.objs("BigBox")[1]
    order = sorted(range(N), key=lambda k: -p.p(k).x)
    left_edge = pil8().x - 24
    p.run({k: p.go(k, left_edge - 17 - 33 * n, tol=3, hop=False) for n, k in enumerate(order)}, what="line up at 8")
    front = order[0]
    p.run({k: p.push(k, R, lambda q: pil8().y > 436 or q.p(front).x > 946) for k in range(N)}, what="push 8 into the shaft")
    p.idle(60)
    p.cap("pillar-in-shaft", f"the 8 pillar dropped into the shaft (pillar y {pil8().y:.0f})")
    # cross one by one, front first: the shaft pillar top (384), the 336 ledge, down the steps to the floor.
    # The front cat (not the key carrier) becomes the step next to the 4 box.
    order = sorted(range(N), key=lambda k: -p.p(k).x)
    base = order[0] if order[0] != CARRIER else order[1]
    rest = [k for k in order if k != base]
    p.run({base: p.go(base, 1375, tol=2)}, what="base across")
    spots = {k: 1340 - 36 * n for n, k in enumerate(rest)}
    for k in rest:
        p.run({k: p.go(k, spots[k], tol=3)}, what=f"P{k + 1} across")
    p.cap("before-box", "everyone past the shaft; the step cat next to the 4 box")
    # over the box: one at a time onto the base's head, onto the box, down on the far side
    # (the first over goes farthest, up the step by the door)
    far = [1800 - 34 * n for n in range(len(rest))]
    for n, k in enumerate(rest):
        p.run({k: p.climb_onto(k, base)}, what=f"P{k + 1} onto the base")
        p.run({k: p.jump(k, 1440)}, what=f"P{k + 1} onto the box")
        p.run({k: p.go(k, far[n], tol=3)}, what=f"P{k + 1} off the box")
    # the base goes back to the low step; the others push the box left against it
    p.run({base: p.go(base, 1080, tol=3)}, what="base to the low step")
    box = lambda: p.objs("BigBox")[-1]
    still = stall(lambda: box().x)
    p.run({k: p.push(k, L, lambda q: box().x < 1153 or still(q)) for k in rest}, what="push the box left")
    p.idle(20)
    p.cap("box-pushed-left", f"the 4 box pushed left (box x {box().x:.0f}); the step cat on the low step")
    p.run({k: p.go(k, 1800 - 34 * n, tol=3) for n, k in enumerate(sorted(rest, key=lambda k: -p.p(k).x))},
          until=lambda q: all(q.p(k).x > 1500 for k in rest) and all(q.standing(k) for k in rest),
          what="pushers back right")
    p.run({base: p.jump(base, 1150)}, what="base onto the box")
    p.run({base: p.go(base, 1500, tol=3)}, what="base across the box")
    # the key carrier to the door, then everyone in
    goal = p.obj("Goal")
    p.run({CARRIER: p.go(CARRIER, goal.x + 6, tol=2)}, what="key to the door")
    p.idle(30)
    p.cap("door", f"the key carrier at the door (door open: {bool(p.obj('Goal').open)})")
    p.enter_door()
    p.idle(10)


def play_1_3(p: Pilot):
    """jump02: the 8-high tower leans right (each cat walks right a little, carrying the ones above) until
    the top cat can jump onto the high block; it presses the shelf switch (the floor bridge unfolds); the
    others come down over the bridge, one pushes the "1" box onto the last floor switch, the rest stand on
    the other seven; the gates sink; the top cat takes the key over the gates and down to the door."""
    p.cap("start", "the 8-high tower on the narrow pillar")
    for k in range(1, 7):                        # P2..P7: each 27 right of the one below
        p.run({k: p.go(k, 408 + 27 * k, tol=1, hop=False)}, what=f"lean P{k + 1}")
        p.idle(4)
    p.run({7: p.go(7, 590, tol=1, hop=False)}, what="lean P8")
    p.idle(10)
    p.cap("leaning-tower", "the tower leans right; P8 on top, left of the high block")
    p.run({7: p.jump(7, 632)}, what="P8 onto the high block")
    sw = p.objs("Switch")[0]
    p.run({7: p.go(7, sw.x, tol=2)}, what="P8 to the shelf switch")
    p.idle(240)                                  # the floor bridge unfolds 2 per frame
    p.cap("bridge-out", "P8 on the shelf switch: the floor bridge is out, a pillar rose behind P8")
    # down from the top of the tower: P7 pushes the box onto the last floor switch, the rest take one each
    # (the camera keeps every cat on the screen: they move as a group)
    floor_sw = [s.x for s in p.objs("Switch") if s.y > 300]
    box = lambda: p.objs("BigBox")[0]
    for n, k in enumerate(range(6, -1, -1)):     # top first, the first down goes farthest
        p.run({k: p.go(k, 920 - 34 * n, tol=3, hop=False)}, what=f"P{k + 1} down")
    tasks = {6: p.push(6, R, lambda q: box().x >= floor_sw[-1])}
    for k, x in zip(range(5, -1, -1), reversed(floor_sw[:-2])):
        tasks[k] = p.go(k, x, tol=3)
    p.run(tasks, what="to the floor switches")
    p.idle(120)
    p.cap("gates-down", "seven cats and the box on the eight floor switches")
    key = p.obj("Key")
    p.run({7: p.go(7, key.x, tol=4)}, what="P8 to the key")
    p.run({7: p.go(7, 1800, tol=4)}, what="P8 over the sunk gates and down")
    p.run({7: p.go(7, p.obj("Goal").x + 6, tol=2)}, what="P8 to the door")
    p.idle(30)
    p.cap("door", f"P8 at the door with the key (door open: {bool(p.obj('Goal').open)})")
    p.enter_door()
    p.idle(10)


def jump_loop(p: Pilot, i, phase=0, steer=None):
    """Keep jumping (straight up, or steering toward x) after waiting `phase` frames; stops only when the
    run around it stops."""
    for _ in range(phase):
        yield 0
    while True:
        yield from p.jump(i, steer)


def play_1_4(p: Pilot):
    """weight01: seven cats ride the up-down board onto block 1 and head for lift A ("6": six or more take it
    down to the floor); the moving wall on the upper level pushes back whoever is in its way, and those try
    again. P1 fetches the key along the floor and joins them; the wall passes over the lowered lift.
    Cats in the air do not count, so everyone keeps jumping: the lift rises, all get off to the right of the
    wall, down the steps, up lift B ("2": two or more take it up) two at a time, and into the door."""
    CAR = 0                                           # P1: anchor and key carrier
    up = p.obj("UpDownLift")
    liftA = lambda: sorted(p.objs("WeightedLift"), key=lambda a: a.x)[0]
    liftB = lambda: sorted(p.objs("WeightedLift"), key=lambda a: a.x)[-1]
    wall = lambda: p.obj("MoveWall")
    ud = lambda: p.obj("UpDownLift").y
    p.cap("start", "the stage as it starts")
    board = [7, 6, 5, 4]                              # P8..P5 on the up-down board
    tops = [3, 2]                                     # P4, P3 on their heads (P1 is the step)
    walkers = [1]                                     # P2 (and P1) walk onto lift A once it is down
    riders = board + tops
    slots = [955, 923, 891, 862]                      # on the board (859..975)
    spotsA = [1424 - 32 * n for n in range(6)] + [1300]

    def on_ud(k):
        q = p.p(k)
        return abs(q.y - (ud() - 8 + 1)) < 4 and 843 < q.x < 991

    def on_liftA(k):                                  # on lift A's board or on a rider's head
        q = p.p(k)
        return 1232 < q.x < 1456 and q.y > liftA().y + 67 - 100 and q.y < liftA().y + 67 + 3

    # 1. the four board cats queue left of the up-down board and jump on when it is at its lowest
    p.run({**{k: p.go(k, 836 - 34 * n, tol=2, hop=False) for n, k in enumerate(riders)},
           1: p.go(1, 620, tol=2, hop=False), CAR: p.go(CAR, 560, tol=2, hop=False)}, what="line up")

    def on_ud_any(k):                                 # on the board, or on the head of a cat on it
        return on_ud(k) or any(on_ud(j) and p.on_head(k, j) for j in range(N) if j != k)

    def board_on(k, slot, queue_x):
        """the front of the queue (x 836) jumps on when the board is low (wherever it lands on it)."""
        while not on_ud_any(k):
            q = p.p(k)
            if q.x > 845 and q.y > 420:                # missed and under/next to the board: back out left
                yield p.toward(k, 830, 2) if ud() < 340 else 0
                continue
            if q.x >= 826 and ud() > 390 and p.standing(k):
                n_on = sum(1 for j in range(N) if j != k and on_ud(j))
                yield from p.jump(k, 967 - 32 * n_on)     # the next free place on the board
                yield from p.wait(lambda q_: q_.standing(k), timeout=200)
                continue
            yield p.toward(k, 836, 2)
        for _ in range(45):                            # on the board itself: pack to the right (not off it)
            if not on_ud(k):
                break
            right = sum(1 for j in range(N) if j != k and on_ud(j) and p.p(j).x > p.p(k).x)
            m = p.toward(k, 967 - 32 * right, 2)
            if m != R:
                break
            yield m
    p.run({k: board_on(k, slots[n], 836 - 34 * n) for n, k in enumerate(board)}, max_frames=3000,
          what="onto the up-down board")
    # 2. P1 next to the board as a step; P4..P2 one by one onto P1, then onto a board cat's head when low
    p.run({CAR: p.go(CAR, 836, tol=2)}, what="P1 to the step spot (over the others' heads)")
    p.run({k: p.go(k, 790 - 34 * n, tol=3, hop=False) for n, k in enumerate(tops)}, what="climbers queue")
    for n, k in enumerate(tops):
        for _ in range(6):
            if on_ud_any(k):
                break
            # the leftmost cat on the board with nobody on its head
            free = [j for j in range(N) if on_ud(j) and not any(p.on_head(m, j) for m in range(N) if m != j)]
            if not free:
                raise Stuck("no free head on the up-down board")
            base = min(free, key=lambda j: p.p(j).x)
            p.run({k: p.climb_onto(k, CAR)}, what=f"P{k + 1} onto P1")
            p.run({k: p.wait(lambda q: ud() > 396, timeout=400)}, what="board low")
            p.run({k: p.jump(k, lambda: p.p(base).x)}, what=f"P{k + 1} onto P{base + 1}")
            p.idle(5)
            if not on_ud_any(k):
                p.run({k: p.go(k, 790 - 34 * n, tol=4, hop=False)}, max_frames=600, what="back to the queue")
        if not on_ud_any(k):
            raise Stuck(f"P{k + 1} could not get onto the up-down board")
    p.cap("on-updown", "six cats on the up-down board (four on it, two on their heads); P1 the step")
    # 3. P2 to the floor right of the board (the camera moves right enough for the wall to run: it stays still
    #    while it is far off the screen); wait for the board's top while the wall moves right through the
    #    middle, then all jump to block 1
    def rising_past(y):
        prev_y = ud()
        while True:
            yield 0
            now = ud()
            if now < y and now < prev_y:
                return
            prev_y = now
    p.run({1: rising_past(340)}, what="wait for the up-down board")
    p.run({1: p.go(1, 1100, tol=4)}, max_frames=800, what="P2 right of the board")
    # the wall stands still until a cat gets onto the upper level: the rightmost board cat goes first and
    # waits at the left end of block 1 (the wall stops short of x 1029 there)
    trig = max((j for j in riders if on_ud(j)), key=lambda j: p.p(j).x)
    p.run({}, until=lambda q: ud() < 285, max_frames=400, what="board high")
    p.run({trig: p.jump(trig, 1110)}, what=f"P{trig + 1} up first")
    p.run({trig: p.go(trig, 1010, tol=3, hop=False)}, max_frames=400, what=f"P{trig + 1} to the left end")
    p.idle(20)
    print(f"  wall after P{trig + 1} went up: x {wall().x:.0f}")
    prev = {"w": wall().x}

    def wall_right():
        w = wall().x
        moving = w > prev["w"] + 0.5
        prev["w"] = w
        return moving and 1180 <= w <= 1300

    prev_ud = {"y": ud()}

    def ud_rising_past(y):                             # the board on its way up, passing y
        now, before = ud(), prev_ud["y"]
        prev_ud["y"] = now
        return now < y <= before

    # start as the board rises past 300: the cats on heads jump first, the board cats near its top
    p.run({}, until=lambda q: wall_right() and ud_rising_past(350), max_frames=8000, what="wait for the moment")

    def pack_A(k):
        """on the upper level / lift A: close up toward the right end of lift A (x 1424), whoever is ahead."""
        while True:
            if liftA().y > 175 and on_liftA(k):      # going down: keep still (a jump would lift it again)
                yield 0
                continue
            ahead = [j for j in riders if j != k and p.p(j).y < 300 and p.p(j).x > p.p(k).x]
            if len(ahead) < 5:          # five side by side, well inside the board (a cat at its very edge
                yield p.toward(k, 1408 - 32 * len(ahead), 2)     # was not counted)
                continue
            last = min(ahead, key=lambda j: p.p(j).x)   # the sixth onto the head of the rearmost
            if p.on_head(k, last):
                yield 0
                continue
            yield from p.climb_onto(k, last)

    def leave(k, delay):
        if k == trig:                                  # already on block 1
            yield from pack_A(k)
            return
        if on_ud(k):                                   # board cats: right away, close up to the right end
            for _ in range(14):
                right = sum(1 for j in range(N) if j != k and on_ud(j) and p.p(j).x > p.p(k).x)
                m = p.toward(k, 967 - 32 * right, 2)
                if m != R:
                    break
                yield m
        for _ in range(delay):
            yield 0
        while any(p.on_head(m, k) for m in range(N) if m != k):   # a cat on my head: it goes first
            yield 0
        mine = order.index(k)
        while on_ud(k) and (any(p.p(j).x < 1012 for j in order[:mine] if j != trig) or ud() > 300):
            yield 0                                    # the ones before me past the edge, the board high
        for _ in range(30):                            # board cats walk to the right part if free
            if not on_ud(k) or p.p(k).x >= 925:
                break
            yield R
        yield from p.jump(k, 1110)
        yield from p.wait(lambda q: q.standing(k), timeout=200)
        yield from pack_A(k)
    order = sorted(riders, key=lambda k: (on_ud(k), -p.p(k).x))     # the ones on heads first, then right first
    dbg = {"n": 0}

    def done_A(q):
        on = sum(1 for k in riders if on_liftA(k))
        if on >= 5 and dbg["n"] < 6 and q.s.frame % 15 == 0:
            dbg["n"] += 1
            la = liftA()
            print(f"    lift A y {la.y:.1f} fields {q.g.read_i32(la.addr, 0x40C, 0x410)} on {on} wall {wall().x:.0f}")
        return liftA().y > 330 and on == len(riders)
    p.run({k: leave(k, 4 * n) for n, k in enumerate(order)},
          until=done_A,
          max_frames=1500, what="to lift A", log_every=int(os.environ.get("AP_LOG", "200")))
    p.idle(30)
    p.cap("liftA-down", f"six on lift A, which went down (lift y {liftA().y:.0f}); wall x {wall().x:.0f}")
    # P1: under the up-down board while it is high, along the floor, over the riders' heads, to the key
    p.run({CAR: rising_past(340)}, what="wait for the up-down board")
    key = p.obj("Key")
    p.run({CAR: p.go(CAR, key.x, tol=4)}, max_frames=2000, what="P1 to the key")
    p.run({1: p.go(1, 1300, tol=10)}, max_frames=1500, what="P2 onto lift A (over the heads)")
    if p.carrier() != CAR:
        p.run({CAR: p.jump(CAR, key.x)}, what="P1 jumps for the key")
    if p.carrier() != CAR:
        raise Stuck(f"key not taken (carrier {p.carrier()})")
    p.run({CAR: p.go(CAR, 1330, tol=6)}, max_frames=2000, what="P1 back onto the lift")
    p.idle(20)
    p.cap("all-on-liftA", f"all eight on the lowered lift A, P1 with the key; wall x {wall().x:.0f}")
    # the wall passes over to the left; then everyone keeps jumping and the lift comes up
    p.run({}, until=lambda q: wall().x < 1220, max_frames=1500, what="wall passes")
    top = 173.5
    order = sorted(range(N), key=lambda k: p.p(k).x)
    p.run({k: jump_loop(p, k, phase=(n % 2) * 17) for n, k in enumerate(order)},
          until=lambda q: liftA().y <= top, max_frames=1500, what="jump the lift up")
    p.cap("liftA-up", f"lift A back up with everyone (wall x {wall().x:.0f})")
    def hop_right(k, x_min):
        while p.p(k).x < x_min or not p.standing(k):
            yield from p.jump(k, x_min + 120)
    p.run({k: hop_right(k, 1480) for k in range(N)}, max_frames=1500, what="off to the right")
    # down the steps, then up lift B two at a time ("2"). The key passes to whichever cat touches it, so each
    # round looks again at who has it: the holder rides in the next pair and, once on the ledge, walks to the
    # door (its front kept clear: the others wait left of it).
    car = p.carrier() if p.carrier() is not None else CAR
    order_b = [car] + sorted((k for k in range(N) if k != car), key=lambda k: -p.p(k).x)
    p.run({k: p.go(k, 2210 - 34 * n, tol=3) for n, k in enumerate(order_b)}, max_frames=2500, what="to lift B")
    goal = p.obj("Goal")
    on_ledge = lambda k: p.p(k).y < 260 and p.p(k).x > 2436
    spots = [2560, 2528, 2496, 2464]                  # left of the door (2584..2648)

    def holder_to_door():
        for _ in range(4):
            h = p.carrier()
            if h is None or not on_ledge(h) or p.obj("Goal").open:
                return
            rest = [k for k in range(N) if k != h and on_ledge(k)]
            try:                                       # the others off the door's front (onto heads if need be)
                p.run({k: p.go(k, 2480, tol=4) for k in rest},
                      until=lambda q: all(q.p(k).x < 2566 for k in rest) and all(q.standing(k) for k in rest),
                      max_frames=600, what="clear the door's front")
            except Stuck:
                pass
            try:
                p.run({h: p.go(h, goal.x + 6, tol=3)}, max_frames=500, what="key to the door")
            except Stuck:
                pass
            p.idle(20)

    first = True
    for _ in range(12):
        floor = [k for k in range(N) if not on_ledge(k)]
        if not floor:
            break
        if len(floor) == 1:                           # a partner comes back down off the ledge's left end
            mate = min((k for k in range(N) if on_ledge(k) and k != p.carrier()), key=lambda k: p.p(k).x)
            p.run({mate: p.go(mate, 2200, tol=6)}, max_frames=800, what=f"P{mate + 1} back down")
            floor = [k for k in range(N) if not on_ledge(k)]
        h = p.carrier()
        floor.sort(key=lambda k: -p.p(k).x)
        pair = [h, next(k for k in floor if k != h)] if h in floor else floor[:2]
        a, b = sorted(pair, key=lambda k: p.p(k).x)   # a: the one behind
        p.run({a: p.go(a, 2290, tol=4), b: p.go(b, 2340, tol=4)}, until=lambda q: liftB().y <= 145,
              max_frames=1500, what=f"P{a + 1} P{b + 1} up lift B")
        p.run({a: p.go(a, 2378, tol=3, hop=False), b: p.go(b, 2410, tol=3, hop=False)}, what="to the edge")
        if first:
            p.cap("liftB", "a pair at the top of lift B, about to jump to the door ledge")
            first = False
        p.run({a: p.jump(a, 2490), b: p.jump(b, 2530)}, what="jump to the ledge")
        if not p.obj("Goal").open:
            holder_to_door()
        for m, k in enumerate((b, a)):                # the pair: left of the door, unless it holds the key
            if on_ledge(k) and k != p.carrier() or p.obj("Goal").open:
                try:
                    p.run({k: p.go(k, spots[m], tol=4, hop=False)}, max_frames=300, what="along the ledge")
                except Stuck:
                    pass
        p.run({}, until=lambda q: liftB().y >= 335, max_frames=600, what="lift B back down")
    holder_to_door()
    h = p.carrier()
    p.cap("door", f"everyone on the ledge; door open: {bool(p.obj('Goal').open)} (key with "
                  f"{'P%d' % (h + 1) if h is not None else 'nobody'})")
    p.enter_door()
    p.idle(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("world", type=int)
    ap.add_argument("stage", type=int)
    ap.add_argument("--here", action="store_true")
    ap.add_argument("--no-rec", action="store_true")
    a = ap.parse_args()
    g = Game()
    if not a.here:
        print(goto_stage.goto(g, 8, a.world, a.stage))
    g.pause(); g.release()
    for _ in range(60):
        if g.snap().players:
            break
        g.step(10)
    g.step(60)
    out = os.path.join(ROOT, "scratch", "autoplay", f"{a.world}-{a.stage}")
    os.makedirs(out, exist_ok=True)
    play = globals()[f"play_{a.world}_{a.stage}"]
    pilot = Pilot(g, out)
    if not a.no_rec:
        g.rec_start(os.path.join(out, "play.mp4"))
    result = "cleared"
    try:
        play(pilot)
        s = g.snap()
        if not all(q.state == "clear" for q in s.players):
            result = "not cleared: " + ", ".join(f"P{i + 1} {q.state}" for i, q in enumerate(s.players))
    except (Died, Stuck) as e:
        result = f"stopped: {e}"
        try:
            pilot.cap("stopped", result)
        except Exception:
            pass
    finally:
        g.release()
        if not a.no_rec:
            try:
                g.step(30); g.rec_stop()
            except Exception as e:
                print("rec stop:", e)
    print(result)
    print("report:", pilot.report(f"{a.world}-{a.stage} scripted play", result))


if __name__ == "__main__":
    main()
