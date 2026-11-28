"""Game access for the agent tools: state (memory via the bridge), stage identification (Lua stage
definitions), the text map, inputs (fake Steam Input pads), frame stepping, menus, screenshots."""
from __future__ import annotations

import json
import math
import os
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

    def identify(self, s: Snap) -> StageDef | None:
        """Which stage script this is: the one whose placements match the live fixed objects."""
        if s.seq != "SeqStage":
            return None
        # One answer per stage instance: keyed by the live objects' addresses (they live as long as the
        # stage does), decided once. Only objects that never move are compared (a key or a box that was
        # moved made the match jump to another stage).
        key = tuple(sorted(a.addr for a in s.objects() if a.cls in ("Goal", "Warp")))
        if key and key in self._id_cache:
            return self._id_cache[key]
        static = ("Goal", "Warp", "Switch", "Link")
        fixed = [a for a in s.objects() if a.cls in static]
        in_worlds = {n for _, names in self.worlds for n in names}
        n = len(s.players)
        best, best_score = None, 0.0
        for st in self.stages.values():
            placed = [p for p in st.placed_for(n) if p.cls in ("Goal", "Warp", "Switch", "Bridge")]
            hit = sum(1 for a in fixed if any(p.cls == LIVE_TO_PLACED.get(a.cls, a.cls) and abs(p.x - a.x) < 2
                                              and abs(p.y - a.y) < 3 for p in placed))
            score = hit - 0.5 * max(0, len(placed) - hit) + (0.25 if st.name in in_worlds else 0)
            if hit and score > best_score:
                best, best_score = st, score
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
        r = self.b.ok(f"step {n}")
        return int(r.split("frame=")[1])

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

    def next_stage(self) -> str:
        """After a clear: let the clear animation play out (back to the stage select, the next stage is
        highlighted), then start the highlighted stage. On a stage-select screen: start the highlighted one."""
        self.pause(); self.release()
        s = self.snap()
        if s.seq == "SeqStage":
            if not s.players or not all(p.state == "clear" for p in s.players):
                return "The stage is not cleared yet (every player must be in the goal)."
            seq = self.wait_seq(lambda q: q != "SeqStage", 1200)
            if seq == "SeqStage":
                return "The clear animation did not end within 20 s."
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
    def describe(self, s: Snap | None = None, with_map: bool = True) -> str:
        from . import screen
        s = s or self.snap()
        return screen.render(self, s, self.identify(s), self.prev_snap, self.last_masks, with_map)

    # objects whose drawing carries a number; live class -> class in the stage scripts
    _WEIGHTED = {"BigBox": "PushBox", "WeightedLift": "WeightedLift"}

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
