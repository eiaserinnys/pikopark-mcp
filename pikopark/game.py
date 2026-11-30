"""Game access for the agent tools: state (memory via the bridge), stage identification (Lua stage
definitions), the text map, inputs (fake Steam Input pads), frame stepping, menus, screenshots."""
from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import dataclass, field

from .bridge import Bridge
from .stages import StageDef, load_all, world_table

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG = os.path.join(ROOT, "bin", "ffmpeg.exe")

# Digital actions in the order the game registers them (bit k = handle k+1, see the bridge `steamin`).
ACTIONS = ["select", "cancel", "up", "down", "left", "right", "menu", "submenu", "pageleft", "pageright", "skill"]
BIT = {a: 1 << i for i, a in enumerate(ACTIONS)}
BIT["jump"] = BIT["select"]
BIT["start"] = BIT["menu"]

PLAYER_W, PLAYER_H = 32.0, 46.0
VIEW_W, VIEW_H = 1280.0, 720.0   # screen pixels; world view = screen / stage scale

# live class -> class names used in the stage scripts' createTable
LIVE_TO_PLACED = {"Link": "Bridge"}


@dataclass
class Actor:
    cls: str
    name: str
    x: float
    y: float
    group: int = 0
    addr: str = ""
    vx: float = 0.0
    vy: float = 0.0
    state: str = ""
    face: int = 1      # players: 1 right, -1 left
    open: int = 0      # doors: 1 open
    on: int = 0        # switches: 1 pressed


@dataclass
class Snap:
    frame: int
    seq: str
    cam: tuple | None
    actors: list[Actor] = field(default_factory=list)

    @property
    def players(self) -> list[Actor]:
        ps = [a for a in self.actors if a.cls == "Player"]
        return sorted(ps, key=lambda a: int(a.name[6:]) if a.name[6:].isdigit() else 99)

    def objects(self) -> list[Actor]:
        return [a for a in self.actors if a.cls != "Player"]


class Game:
    def __init__(self, bridge: Bridge | None = None):
        self.b = bridge or Bridge()
        self.stages = load_all()
        self.worlds = world_table()
        self._id_cache: dict = {}
        self.expected: StageDef | None = None     # the stage the menus started (set_stage)
        self.n_pads = 8
        self.masks = [0] * self.n_pads
        self.prev_snap: Snap | None = None    # the frame before the last one seen (object motion)
        self.last_masks: list[int] = []       # buttons held on the last frame of the last run

    # ---------- state ----------
    def snap(self) -> Snap:
        j = json.loads(self.b.ok("actors"))
        acts = [Actor(a["c"], a.get("n", ""), a["x"], a["y"], a.get("g", 0), a.get("a", ""),
                      a.get("vx", 0.0), a.get("vy", 0.0), (a.get("st") or "").lower(),
                      a.get("face", 1), a.get("open", 0), a.get("on", 0)) for a in j.get("actors", [])]
        cam = tuple(j["cam"]) if j.get("cam") else None
        return Snap(j.get("frame", 0), j.get("seq", ""), cam, acts)

    def set_stage(self, world: int, stage: int) -> StageDef | None:
        """The stage the menus were just used to start (goto_stage, next_stage): identify() prefers it while the
        live objects agree. Many stages cannot be told apart by their objects (worlds 3, 8, 9: a lone door at
        the same place; 8-2 and 8-4 have identical objects)."""
        try:
            name = self.worlds[world - 1][1][stage - 1]
        except IndexError:
            return None
        self.expected = self.stages.get(name)
        return self.expected

    def _score(self, st: StageDef, fixed: list, n: int, in_worlds: set) -> tuple[int, float]:
        placed = [p for p in st.placed_for(n) if p.cls in ("Goal", "Warp", "Switch", "Bridge")]
        hit = sum(1 for a in fixed if any(p.cls == LIVE_TO_PLACED.get(a.cls, a.cls) and abs(p.x - a.x) < 2
                                          and abs(p.y - a.y) < 3 for p in placed))
        return hit, hit - 0.5 * max(0, len(placed) - hit) + (0.25 if st.name in in_worlds else 0)

    def identify(self, s: Snap) -> StageDef | None:
        """Which stage script this is: the stage the menus started (set_stage) as long as the live objects do
        not contradict it (a restart makes new objects), else the one whose placements match the live fixed
        objects best. Decided once per stage instance (keyed by the fixed objects' addresses)."""
        if s.seq != "SeqStage":
            return None
        # Only objects that never move are compared (a key or a box that was moved made the match jump).
        key = tuple(sorted(a.addr for a in s.objects() if a.cls in ("Goal", "Warp")))
        if key and key in self._id_cache:
            return self._id_cache[key]
        fixed = [a for a in s.objects() if a.cls in ("Goal", "Warp", "Switch", "Link")]
        in_worlds = {n for _, names in self.worlds for n in names}
        n = len(s.players)
        scores = {st.name: self._score(st, fixed, n, in_worlds) for st in self.stages.values()}
        best_score = max((sc for hit, sc in scores.values() if hit), default=None)
        best = next((self.stages[k] for k, (hit, sc) in scores.items() if hit and sc == best_score), None)
        exp = getattr(self, "expected", None)
        if exp is not None and exp.name in scores:
            hit, sc = scores[exp.name]
            if best_score is None or (hit and sc >= best_score - 1e-9):
                best = exp                       # what the menus started, and the objects agree (or say nothing)
        if key:
            self._id_cache[key] = best
        return best

    def where(self, st: StageDef | None) -> str:
        if not st:
            return ""
        for wi, (title, names) in enumerate(self.worlds):
            if st.name in names:
                return f'world {wi + 1} "{title}" stage {names.index(st.name) + 1}'
        return "not in the world list"

    # ---------- inputs / time ----------
    def set_inputs(self, masks: list[int]):
        self.masks = list(masks) + [0] * (self.n_pads - len(masks))
        self.b.ok("padbits " + " ".join(str(m) for m in self.masks[: self.n_pads]))

    def release(self):
        self.set_inputs([0] * self.n_pads)

    def step(self, n: int = 1) -> int:
        for attempt in range(3):          # the game sometimes stalls for a moment: ask again
            try:
                r = self.b.ok(f"step {n}")
                return int(r.split("frame=")[1])
            except Exception as e:
                if "timed out" not in str(e) or attempt == 2:
                    raise
        raise RuntimeError("unreachable")

    def pause(self):
        self.b.ok("pause")

    def press_pad(self, pad: int, action: str, hold: int = 6, after: int = 20):
        m = [0] * self.n_pads
        m[pad] = BIT[action]
        self.set_inputs(m); self.step(hold); self.release(); self.step(after)

    def retry(self) -> str:
        """Pause menu (Start) -> RETRY. The stage restarts from its beginning."""
        self.pause(); self.release()
        self.press_pad(0, "start", after=40)
        self.press_pad(0, "down", after=15)
        self.press_pad(0, "select", after=180)
        return "retried"

    def wait_seq(self, want, max_frames: int, chunk: int = 10) -> str:
        """Let the game run until the current screen (Seq) is `want` (a name or a predicate)."""
        ok = want if callable(want) else (lambda s: s == want)
        seq = self.snap().seq
        for _ in range(0, max_frames, chunk):
            if ok(seq):
                return seq
            self.step(chunk)
            seq = self.snap().seq
        return seq

    def next_of(self, st: StageDef | None) -> tuple[int, int] | None:
        """(world, stage), 1-based, of the stage after st in the world list; None if unknown or the last."""
        if not st:
            return None
        for wi, (_, names) in enumerate(self.worlds):
            if st.name in names:
                k = names.index(st.name)
                if k + 1 < len(names):
                    return wi + 1, k + 2
                return (wi + 2, 1) if wi + 1 < len(self.worlds) else None
        return None

    def world_of(self, st: StageDef | None) -> int | None:
        """1-based world number of a stage, or None."""
        for wi, (_, names) in enumerate(self.worlds):
            if st and st.name in names:
                return wi + 1
        return None

    def _start_from_map(self, gs, cur_world: int, world: int, stage: int) -> bool:
        """On the stage-select screen a clear returns to (the cleared world's row of stage boxes): move the cursor
        to the stage and start it; for another world, back out one level, step right to it and go in. The cursor
        is read from the screen (it stays on the stage just cleared when the next one is already cleared, so it
        is not assumed). False when the screen is not as expected; the main-menu route can still be taken then."""
        def cursor():
            for _ in range(15):          # the screen fades in / scrolls: two equal readings 10 frames apart
                a = gs.stage_cursor(self)
                self.step(10)
                if a and a == gs.stage_cursor(self):
                    return a
                self.step(10)
            return None

        if self.snap().seq != "SeqWorldSelect" or cursor() is None:
            return False
        if world != cur_world:
            if world < cur_world:
                return False
            self.press_pad(0, "cancel", after=90)                  # stage boxes -> the row of worlds
            for _ in range(world - cur_world):
                self.press_pad(0, "right", after=60)
            self.press_pad(0, "select", after=120)
        c = cursor()
        if c is None:
            return False
        for _ in range(abs(stage - c)):
            self.press_pad(0, "right" if stage > c else "left", after=20)
        if cursor() != stage:
            return False
        for _ in range(3):   # a press during the screen's own transition is ignored: try again
            self.press_pad(0, "select", after=30)
            if self.wait_seq("SeqStage", 300) == "SeqStage":
                self.set_stage(world, stage)                       # identify() trusts this (many stages look alike)
                return True
        return False

    def next_stage(self) -> str:
        """After a clear: let the clear animation play out, then start the stage after the cleared one straight
        from the stage-select screen the clear returns to (cursor moved to it, read from the screen), and check
        it is the one that started. If that does not work, it goes the long way: back to the main menu and
        choose world and stage by number (goto_stage). On a stage-select screen with nothing known: start the
        highlighted one."""
        self.pause(); self.release()
        s = self.snap()
        target = None
        if s.seq == "SeqStage":
            if not s.players or not all(p.state == "clear" for p in s.players):
                return "The stage is not cleared yet (every player must be in the goal)."
            cleared = self.identify(s)
            target = self.next_of(cleared)
            n = len(s.players)
            seq = self.wait_seq(lambda q: q != "SeqStage", 1200)
            if seq == "SeqStage":
                return "The clear animation did not end within 20 s."
            if target:
                sys.path.insert(0, os.path.join(ROOT, "tools"))
                import goto_stage
                want = self.worlds[target[0] - 1][1][target[1] - 1]
                self.wait_seq(lambda q: q in ("SeqWorldSelect", "SeqStageSelect", "SeqMainMenu"), 600)
                self.step(30)
                got, s2 = None, None
                for how in ("map", "menus"):
                    if how == "map":
                        if not self._start_from_map(goto_stage, self.world_of(cleared), *target):
                            continue
                    else:
                        goto_stage.goto(self, n, *target)
                    for _ in range(40):     # the stage fades in; its actors appear a little later
                        if self.snap().players:
                            break
                        self.step(10)
                    self.step(30)
                    s2 = self.snap()
                    got = self.identify(s2)
                    if s2.seq == "SeqStage" and got and got.name == want:
                        return "Started the next stage."
                return (f"Could not start world {target[0]} stage {target[1]} "
                        f"(screen {s2.seq if s2 else '?'}, stage {got.name if got else '-'}).")
        seq = self.wait_seq(lambda q: q in ("SeqWorldSelect", "SeqStageSelect"), 300)
        if seq not in ("SeqWorldSelect", "SeqStageSelect"):
            return f"Not on a stage-select screen (screen: {seq})."
        self.step(30)
        for _ in range(3):   # a press during the screen's own transition is ignored: try again
            self.press_pad(0, "select", after=30)
            seq = self.wait_seq("SeqStage", 300)
            if seq == "SeqStage":
                break
        if seq != "SeqStage":
            return f"The next stage did not start (screen: {seq})."
        for _ in range(40):  # the stage fades in; its actors appear a little later
            if self.snap().players:
                break
            self.step(10)
        self.step(30)
        return "Started the next stage."

    def shot(self, path: str) -> str:
        path = os.path.abspath(path)   # the DLL writes relative to the game folder
        bmp = os.path.splitext(path)[0] + ".bmp"
        r = self.b.ok(f"shot {bmp}")
        if not path.lower().endswith(".bmp"):
            from PIL import Image
            Image.open(bmp).convert("RGB").save(path)
            os.remove(bmp)
        return r

    def rec_start(self, path: str, fps: int = 60) -> str:
        return self.b.ok(f"rec {fps} {FFMPEG} | {os.path.abspath(path)}")

    def rec_stop(self) -> str:
        return self.b.cmd("recstop")

    # ---------- text (what the screen shows: see screen.py) ----------
    def describe(self, s: Snap | None = None) -> str:
        from . import screen
        s = s or self.snap()
        return screen.render(self, s, self.identify(s), self.prev_snap, self.last_masks)

    def read_i32(self, addr: str, *offsets: int) -> list[int]:
        """int32 fields of a live object (addr as in the actor list, hex)."""
        base = int(addr, 16)
        lo, hi = min(offsets), max(offsets) + 4
        r = self.b.cmd(f"read {base + lo:x} {hi - lo}")
        if not r.startswith("ok"):
            return []
        data = bytes.fromhex(r.split()[1])
        return [int.from_bytes(data[o - lo:o - lo + 4], "little", signed=True) for o in offsets]

    def key_carrier(self, key: Actor, players: list[Actor]) -> int | None:
        """Index of the player carrying the key (the key's +0x408 points at it), or None. The key does not
        sit at a fixed place on the carrier: it eases toward a spot by the carrier's head."""
        r = self.b.cmd(f"read {int(key.addr, 16) + 0x408:x} 8")
        if not r.startswith("ok"):
            return None
        ptr = int.from_bytes(bytes.fromhex(r.split()[1]), "little")
        if not ptr:
            return None
        for i, p in enumerate(players):
            if p.addr and int(p.addr, 16) == ptr:
                return i
        return None

    def key_used(self, key: Actor) -> bool:
        """The key has gone into the door (no longer drawn): +0x3FC = 3 and +0x400 = 0 (lying or carried:
        0 and 1). Seen in 1-2."""
        v = self.read_i32(key.addr, 0x3FC, 0x400)
        return len(v) == 2 and v[1] == 0

    def box_sign(self, a: Actor, players: int) -> int | None:
        """The number on a push box: players still needed = needed (from its weight, +0x404) - pushing now
        (+0x40C). Seen in 1-2: a "4" box showed 3, 2, 1 with one, two, three cats pushing."""
        v = self.read_i32(a.addr, 0x404, 0x40C)
        return max(0, self._needed(v[0], players) - v[1]) if len(v) == 2 else None

    def lift_sign(self, a: Actor) -> int | None:
        """The number on a WeightedLift's sign: players still needed = needed (+0x40C) - riders (+0x410).
        Seen in 1-1: 8 when empty, 7 with one rider, 3 with five."""
        v = self.read_i32(a.addr, 0x40C, 0x410)
        return max(0, v[0] - v[1]) if len(v) == 2 else None

    # live class -> class in the stage scripts, for objects whose script parameters are used
    _WEIGHTED = {"BigBox": "PushBox", "WeightedLift": "WeightedLift", "Rect": "Rect"}

    @staticmethod
    def _needed(weight: float, n: int) -> int:
        """The number drawn on a weighted box/platform: a percentage of the players (30 -> 3 of 8), or,
        when negative, all but k (-2 -> 6 of 8). Matches what the screen showed in 1-1, 1-2 and 1-4."""
        if weight < 0:
            return max(1, n + int(weight))
        return max(1, math.ceil(weight * n / 100 - 1e-9))

    def _placed_params(self, st: StageDef | None, s: Snap, a: Actor) -> list[float]:
        """The stage script's parameters of a live object (paired in x order within its class)."""
        if not st or a.cls not in self._WEIGHTED:
            return []
        same = [x for x in s.objects() if x.cls == a.cls]
        placed = sorted((p for p in st.placed_for(len(s.players)) if p.cls == self._WEIGHTED[a.cls]
                         or (a.cls == "BigBox" and p.cls == "BigBox")), key=lambda p: p.x)
        live = sorted(same, key=lambda x: x.x)
        if len(placed) != len(live) or a not in live:
            return []
        return [v for v in placed[live.index(a)].params if isinstance(v, (int, float))]

    def number_on(self, s: Snap, st: StageDef | None, a: Actor) -> int | None:
        prm = self._placed_params(st, s, a)
        if not prm:
            return None
        weight = prm[0] if a.cls == "BigBox" else (prm[1] if len(prm) >= 2 else 100)
        return self._needed(weight, len(s.players))

    def box_size(self, s: Snap, st: StageDef | None, a: Actor) -> tuple[float, float] | None:
        prm = self._placed_params(st, s, a)
        return (prm[1], prm[2]) if a.cls == "BigBox" and len(prm) >= 3 else None

    def link_def(self, st: StageDef | None, link_name: str) -> tuple[str, list] | None:
        """The script entry of a chain of pieces (live Link "Gate8" = script class "Gate" + name "8"):
        (class, parameters). Parameters: count, dx, dy, then per class (Bridge: ?, spacing; Gate: spacing)."""
        if not st:
            return None
        for p in st.placed_for(self.n_pads):
            if p.cls + (p.name or "") == link_name:
                return p.cls, list(p.params)
        return None

    def rect_area(self, s: Snap, st: StageDef | None, a: Actor) -> tuple | None:
        """A "Rect": a solid block drawn like the terrain. The live x is its left edge, y its bottom; width
        and height are the script's first two parameters (the width may be written negative).
        Measured in 1-3: (608, 96) with 48 x 48 drawn at x 608..656, y 48..96."""
        prm = self._placed_params(st, s, a)
        if len(prm) < 2:
            return None
        w, h = abs(prm[0]), abs(prm[1])
        return (a.x, a.y - h, a.x + w, a.y)
