"""What the screen shows, as text. Rule: only what a player sees on the screen right now, described as it
looks, without explaining what it means (a sign with "6" drawn on it, not "needs 6 players").

- Terrain and objects only inside the camera view (the view follows the group of players). Anything cut by
  the screen edge is given only up to the edge, marked as continuing past it.
- Terrain: left to right, walls / ground (top height) / holes / blocks in the air / ceilings.
- Players: position, facing, moving / in the air (going up, falling) / standing (on the ground or on
  another player's head) / pressing a direction without moving / inside the door.
- Objects: the area they are drawn in and what the drawing shows (door open or closed, switch up or pressed,
  the number on a sign, who carries the key, whether it moves).

Stage-specific things go in a per-stage module, pikopark/stagefx/<stage name>.py, with
`def lines(v: View) -> list[str]` (extra lines about that stage's own devices, by the same rule)."""
from __future__ import annotations

import importlib
from dataclasses import dataclass

PLAYER_W, PLAYER_H = 32.0, 46.0
SCREEN_W, SCREEN_H = 1280.0, 720.0
EMPTY = 1   # MC_NON: the only chip that is not terrain

# how an object looks, in words; None = nothing is drawn for it (helpers, triggers, invisible areas)
LOOKS = {
    "Goal": "door", "Key": "key", "Switch": "switch", "LinkBlock": "bridge", "BigBox": "box",
    "WeightedLift": "platform", "UpDownLift": "platform", "Lift": "platform", "MoveWall": "wall",
    "Link": None, "Warp": None, "Rect": None, "ScrollLimitRange": None, "Watch": None, "Text": None,
    "CollisionChangePlayer": None, "CollisionActorCreatorSilent": None, "MapRect": None,
    "SwitchMediator": None,   # links several switches to one device; nothing drawn
    "DistanceConstraint": None, "CollisionConstraintMove": None, "MapRect": None,   # rope (own section), helpers
    "FallBox": "white block", "Thunder": "zigzag line",
}

SHOW_CLASS_NAMES = False     # surveys: name not-yet-described objects by their class ("[Thunder]")

# Drawn area relative to the object's position (x, y): (left, top, right, bottom), world units.
# Measured on 1-1 screenshots (2026-11-28). Classes not listed here are given by their position only.
SHAPE = {
    "Goal": (-32, -63, 32, -1),               # brown door, 64 x 62, standing on y
    "Key": (-12, -24, 12, 24),                # 24 x 48, centred (also while carried)
    "Switch": (-16, -16, 16, -2),             # base 32 x 4 + red button 20 x 10
    "SwitchPressed": (-16, -8, 16, -2),       # button pushed down
    "WeightedLift": (-90, 2, 102, 83),        # board + post + sign
    "LinkBlock": (0, 0, 20, 19),              # one bridge piece; pieces in a row read as one bar
    "UpDownLift": (-58, -8, 58, 8),           # 1-4: a plain board 116 x 16, top surface y-8
    "MoveWall": (-7, -190, 7, -1),            # 1-4: a thin bar 14 x 189 (measured standing still)
    "FallBox": (-22, -45, 22, -1),            # 2-4: white square 44 x 44 with a grey outline, x middle, y bottom
}
LIFT_BOARD = (-90, 67, 102, 83)               # the part players stand on (top surface y+67)
LIFT_SIGN = (-25, 6, 36, 40)                  # the white sign with the number
LIFT_POST = (-1, 40, 11, 67)                  # the post between the sign and the board
LIFT_DIGITS = (-2, 9, 12, 36)                 # where the number is drawn on the sign
BOX_DIGITS = (-8, -14, 8, 15)                 # a push box's number, around the middle of the box (1-2)
# Players: x is the MIDDLE of the body, y the feet. The body that blocks and is stood on is 32 x 46;
# the drawing (ears, outline) is a little wider and covers what is behind it.
PLAYER_BODY = (-16, -46, 16, 0)
PLAYER_DRAWN = (-20.5, -47, 20.5, 0)


@dataclass
class View:
    game: object
    snap: object
    stage: object          # StageDef or None
    prev: object           # the snapshot one frame earlier (motion), or None
    masks: list            # buttons held on the last frame (pressing without moving)
    x0: float = 0.0
    y0: float = 0.0
    w: float = SCREEN_W / 1.5
    h: float = SCREEN_H / 1.5

    @property
    def x1(self): return self.x0 + self.w

    @property
    def y1(self): return self.y0 + self.h

    def on_screen(self, r) -> bool:
        """Is any part of rectangle r = (left, top, right, bottom) on the screen?"""
        return r[2] > self.x0 and r[0] < self.x1 and r[3] > self.y0 and r[1] < self.y1

    def clip(self, r):
        """(left, top, right, bottom) -> the part on the screen and which screen edges cut it, or None."""
        a, b, c, d = max(r[0], self.x0), max(r[1], self.y0), min(r[2], self.x1), min(r[3], self.y1)
        if a >= c or b >= d:
            return None
        cut = [side for side, hit in (("left", r[0] < self.x0), ("right", r[2] > self.x1),
                                      ("top", r[1] < self.y0), ("bottom", r[3] > self.y1)) if hit]
        return (a, b, c, d), cut


def make_view(game, snap, stage, prev=None, masks=None) -> View:
    scale = stage.scale if stage else 1.5
    cam = snap.cam or (0.0, 0.0)
    return View(game, snap, stage, prev, masks or [], cam[0], cam[1], SCREEN_W / scale, SCREEN_H / scale)


def moving_words(dx: float, dy: float, eps: float = 0.2) -> str:
    parts = []
    if dy < -eps: parts.append("moving up")
    elif dy > eps: parts.append("moving down")
    if dx < -eps: parts.append("moving left")
    elif dx > eps: parts.append("moving right")
    return " and ".join(parts) if parts else "still"


def _motion(v: View, a) -> tuple[float, float]:
    if not v.prev:
        return 0.0, 0.0
    for b in v.prev.actors:
        if b.addr == a.addr:
            return a.x - b.x, a.y - b.y
    return 0.0, 0.0


def _rect(a, shape) -> tuple:
    l, t, r, b = shape
    return (a.x + l, a.y + t, a.x + r, a.y + b)


def _overlap(r, s) -> bool:
    return r[0] < s[2] and s[0] < r[2] and r[1] < s[3] and s[1] < r[3]


def _player_drawn(p) -> tuple:
    return _rect(p, PLAYER_DRAWN)


def _covered(r, covers, step: float = 1.0) -> float:
    """Fraction of rectangle r under any of the rectangles in covers (sampled every `step` units)."""
    n = hit = 0
    y = r[1] + step / 2
    while y < r[3]:
        x = r[0] + step / 2
        while x < r[2]:
            n += 1
            hit += any(c[0] <= x < c[2] and c[1] <= y < c[3] for c in covers)
            x += step
        y += step
    return hit / n if n else 0.0


def _cut_words(cut: list[str]) -> str:
    return " and ".join(f"continues past the {c} edge of the screen" for c in cut)


# ---------- terrain ----------
def _column_runs(v: View, c: int) -> tuple:
    """Solid runs (top, bottom) of map column c, clipped to the screen."""
    st, n = v.stage, len(v.snap.players)
    runs, cur = [], None
    for r in range(st.height):
        top, bot = r * st.chip, (r + 1) * st.chip
        if bot <= v.y0 or top >= v.y1:
            continue
        if st.chip_at(c, r, n) != EMPTY:
            top, bot = max(top, v.y0), min(bot, v.y1)
            if cur is not None and abs(cur[1] - top) < 1e-6:
                cur[1] = bot
            else:
                cur = [top, bot]; runs.append(cur)
        else:
            cur = None
    return tuple(tuple(r) for r in runs)


def solid_rects(v: View) -> list[tuple]:
    """Solid blocks that are objects but drawn exactly like the terrain (class Rect): (x0, y0, x1, y1).
    Where one ends less than 16 short of the terrain, the drawing runs on into the terrain without a gap
    (1-3: the block at x 656 is 48 wide, drawn solid up to the terrain at 720)."""
    st, out = v.stage, []
    if not st:
        return out
    n = len(v.snap.players)
    for a in v.snap.objects():
        if a.cls != "Rect":
            continue
        r = v.game.rect_area(v.snap, st, a)
        if not r:
            continue
        x0, y0, x1, y1 = r
        rows = range(int(y0 // st.chip), int((y1 - 1e-6) // st.chip) + 1)
        c = int(x1 // st.chip) + (x1 % st.chip > 1e-6)          # the next chip border at or right of x1
        if 0 < c * st.chip - x1 <= 16 and all(st.chip_at(c, rr, n) != EMPTY for rr in rows):
            x1 = c * st.chip
        c = int(x0 // st.chip) - 1                                # the chip left of x0
        if 0 < x0 - (c + 1) * st.chip <= 16 and all(st.chip_at(c, rr, n) != EMPTY for rr in rows):
            x0 = (c + 1) * st.chip
        out.append((x0, y0, x1, y1))
    return out


def _slice_runs(v: View, c: int, a: float, b: float, rects: list) -> tuple:
    """Solid runs of the slice x a..b (inside map column c): the map's plus the solid blocks', merged."""
    runs = [list(r) for r in _column_runs(v, c)]
    for x0, y0, x1, y1 in rects:
        if x0 <= a + 1e-6 and x1 >= b - 1e-6:
            t, u = max(y0, v.y0), min(y1, v.y1)
            if t < u:
                runs.append([t, u])
    runs.sort()
    out = []
    for t, u in runs:
        if out and t <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], u)
        else:
            out.append([t, u])
    return tuple(tuple(r) for r in out)


def terrain_stretches(v: View) -> list[dict]:
    """The terrain on the screen, left to right: columns with the same solid runs form one stretch.
    Each stretch: x0, x1, cut_left, cut_right, parts = [{kind, top, bottom}] (kind: hole, wall, ground,
    ceiling, block), top to bottom; when nothing reaches the bottom of the screen the last part is
    {kind="hole"} (alone, or under a ceiling / a block). Solid blocks drawn like the terrain count as
    terrain."""
    st = v.stage
    rects = solid_rects(v)
    edges = {v.x0, v.x1}
    edges.update(c * st.chip for c in range(int(v.x0 // st.chip) + 1, int(v.x1 // st.chip) + 1))
    for r in rects:
        edges.update(e for e in (r[0], r[2]) if v.x0 < e < v.x1)
    edges = sorted(e for e in edges if v.x0 <= e <= min(v.x1, st.width * st.chip))
    groups = []
    for a, b in zip(edges, edges[1:]):
        if b - a < 1e-6:
            continue
        c = int(((a + b) / 2) // st.chip)
        sig = _slice_runs(v, c, a, b, rects)
        if groups and groups[-1][2] == sig:
            groups[-1][1] = b
        else:
            groups.append([a, b, sig])
    out = []
    for i, (a, b, sig) in enumerate(groups):
        s = {"x0": a, "x1": b,
             "cut_left": i == 0 and a <= v.x0 + 1e-6 and a > 0,
             "cut_right": i == len(groups) - 1 and b >= v.x1 - 1e-6 and b < st.width * st.chip,
             "parts": []}
        for top, bot in sig:
            if top <= v.y0 + 1e-6 and bot >= v.y1 - 1e-6:
                kind = "wall"
            elif bot >= v.y1 - 1e-6:
                kind = "ground"
            elif top <= v.y0 + 1e-6:
                kind = "ceiling"
            else:
                kind = "block"
            s["parts"].append({"kind": kind, "top": top, "bottom": bot})
        if not s["parts"] or s["parts"][-1]["kind"] not in ("wall", "ground"):
            s["parts"].append({"kind": "hole"})   # nothing reaches the bottom (also under a ceiling or a block)
        out.append(s)
    return out


def terrain_lines(v: View) -> list[str]:
    out, prev_top = [], None
    for s in terrain_stretches(v):
        a, b = s["x0"], s["x1"]
        cut = (["left"] if s["cut_left"] else []) + (["right"] if s["cut_right"] else [])
        span = f"x {a:.0f}..{b:.0f} ({b - a:.0f} wide{', ' + _cut_words(cut) if cut else ''})"
        parts = []
        for p in s["parts"]:
            k = p["kind"]
            if k == "hole":
                parts.append("hole, open down past the bottom of the screen")
                prev_top = None
            elif k == "wall":
                parts.append("wall, solid from the top of the screen to the bottom")
            elif k == "ground":
                t = f"ground, top at y={p['top']:.0f}"
                if prev_top is not None and abs(prev_top - p["top"]) > 1e-6:
                    t += f" ({abs(prev_top - p['top']):.0f} {'higher' if p['top'] < prev_top else 'lower'} than the ground on its left)"
                parts.append(t)
                prev_top = p["top"]
            elif k == "ceiling":
                parts.append(f"ceiling, from the top of the screen down to y={p['bottom']:.0f}")
            else:
                parts.append(f"block in the air, y {p['top']:.0f}..{p['bottom']:.0f}")
        out.append(f"  {span}: " + "; ".join(parts))
    return out


def solid_at(v: View, x: float, y: float):
    """Is the point (x, y) terrain? None when the screen does not show it."""
    st = v.stage
    if not st or not (v.x0 <= x < v.x1 and v.y0 <= y < v.y1):
        return None
    if any(r[0] <= x < r[2] and r[1] <= y < r[3] for r in solid_rects(v)):
        return True
    return st.chip_at(int(x // st.chip), int(y // st.chip), len(v.snap.players)) != EMPTY


def ground_top(v: View, x: float):
    """Top y of the ground (the terrain reaching the bottom of the screen) at x; False over a hole;
    None when x is off the screen."""
    if not (v.x0 <= x < v.x1):
        return None
    for s in terrain_stretches(v):
        if s["x0"] <= x < s["x1"]:
            for p in s["parts"]:
                if p["kind"] == "ground":
                    return p["top"]
                if p["kind"] == "wall":
                    return v.y0
            return False
    return None


# ---------- objects ----------
def _piece_shape(v: View, link_name: str) -> tuple:
    """Size of one piece of a chain of pieces (class Link: bridges, gates), from its script entry
    (count, dx, dy, ...). Measured: a bridge unfolding sideways, pieces 20 apart: 20 x 19 (1-1, 1-3); one
    unfolding upward: 20 wide, the pieces touching (1-3); a gate (pieces 30 apart, upward): 30 wide (1-3).
    Pieces in a row touch and read as one bar."""
    d = v.game.link_def(v.stage, link_name) if v.stage else None
    cls, prm = d if d else ("Bridge", [])
    num = [p if isinstance(p, (int, float)) else 0 for p in prm]
    upright = len(num) >= 3 and num[2] != 0
    if cls == "Gate":
        sp = num[3] if len(num) >= 4 and num[3] > 0 else 30
    else:
        sp = num[4] if len(num) >= 5 and num[4] > 0 else 20
    return (0, 0, sp, sp) if upright else (0, 0, sp, sp - 1)


def _bridge_spans(v: View, snap) -> list[tuple]:
    """Chain pieces (bridges, gates) as drawn: the parts outside the terrain (folded or lowered pieces sit
    inside it), merged into bars: side by side into horizontal bars, stacked into vertical ones."""
    st, n = v.stage, len(snap.players)
    C = st.chip if st else 1e9
    cells, shape = [], SHAPE["LinkBlock"]
    for a in snap.actors:                  # each Link is followed by its pieces in the actor list
        if a.cls == "Link":
            shape = _piece_shape(v, a.name)
            continue
        if a.cls != "LinkBlock":
            continue
        l, t, r, b = _rect(a, shape)
        y = t
        while y < b:                       # cut the piece at chip borders, drop the parts inside terrain
            ny = min(b, (int((y + 1e-6) // C) + 1) * C)
            x = l
            while x < r:
                nx = min(r, (int((x + 1e-6) // C) + 1) * C)
                row = int((y + 1e-6) // C)
                if not st or row < 0 or st.chip_at(int((x + 1e-6) // C), row, n) == EMPTY:
                    cells.append((x, y, nx, ny))
                x = nx
            y = ny
    cells.sort(key=lambda c: (round(c[1], 1), c[0]))
    rows = []                              # side by side
    for p in cells:
        q = rows[-1] if rows else None
        if q and abs(q[1] - p[1]) < 1 and abs(q[3] - p[3]) < 1 and p[0] <= q[2] + 1e-6:
            rows[-1] = (q[0], q[1], max(q[2], p[2]), q[3])
        else:
            rows.append(p)
    rows.sort(key=lambda c: (round(c[0], 1), round(c[2], 1), c[1]))
    spans = []                             # stacked (pieces 1 apart still touch on the screen)
    for p in rows:
        q = spans[-1] if spans else None
        if q and abs(q[0] - p[0]) < 1e-6 and abs(q[2] - p[2]) < 1e-6 and p[1] <= q[3] + 1.5:
            spans[-1] = (q[0], q[1], q[2], max(q[3], p[3]))
        else:
            spans.append(p)
    return spans


def _label(v: View, o: dict, digits: tuple, read):
    """A number drawn on an object, as far as it can be read: players are drawn in front of it, and it
    counts as hidden once more than a third of it is covered (1-1: with its lower half covered a "6" no
    longer reads); a number cut by the screen edge is not given either."""
    over = [(i + 1, _player_drawn(p)) for i, p in enumerate(v.snap.players)
            if p.state not in ("clear", "dead") and _overlap(_player_drawn(p), digits)]
    hiding = [i for i, _ in over] if _covered(digits, [r for _, r in over]) > 0.35 else []
    if hiding:
        o["label_hidden_by"] = hiding
    elif v.clip(digits) and not v.clip(digits)[1]:   # the number is whole on the screen
        num = read()
        if num is not None:
            o["label"] = str(num)
            if over:
                o["label_partly_behind"] = [i for i, _ in over]
    elif v.clip(digits):                              # part of it shows (none of it: nothing to tell)
        o["label_cut"] = True


THUNDER_HALF = 5        # 2-2 / 2-4: the zigzag is 10 thick around its y


def thunder_rect(v: View, a) -> tuple | None:
    """Where a "Thunder" zigzag is drawn: from its position in its direction (script param 0: 0 up, 1 down,
    2 left, 3 right), out of the terrain it starts in, across the open chips, to the next terrain. Measured in
    2-2 / 2-4 (pointing right along a hole's bottom: drawn from the hole's left side to its right side, y 451..461;
    always drawn). Other directions are assumed to work the same way (not seen yet)."""
    st = v.stage
    if not st:
        return None
    row = next((p for p in st.placed_for(len(v.snap.players) or 8)
                if p.cls == "Thunder" and abs(p.x - a.x) < 2 and abs(p.y - a.y) < 2), None)
    if row is None or not row.params or not isinstance(row.params[0], (int, float)):
        return None
    d = int(row.params[0])
    dx, dy = {0: (0, -1), 1: (0, 1), 2: (-1, 0), 3: (1, 0)}.get(d, (0, 0))
    if not (dx or dy):
        return None
    C, n = st.chip, len(v.snap.players) or 8
    col, r = int(a.x // C), int(a.y // C)
    solid = lambda c, rr: st.chip_at(c, rr, n) != EMPTY
    steps = 0
    while 0 <= col < st.width and 0 <= r < st.height and solid(col, r) and steps < 200:
        col, r, steps = col + dx, r + dy, steps + 1          # out of the terrain it starts in
    start = (col, r)
    while 0 <= col < st.width and 0 <= r < st.height and not solid(col, r) and steps < 400:
        col, r, steps = col + dx, r + dy, steps + 1
    end = (col - dx, r - dy)
    if dx:
        x0, x1 = sorted((start[0], end[0]))
        return (x0 * C, a.y - THUNDER_HALF, (x1 + 1) * C, a.y + THUNDER_HALF)
    y0, y1 = sorted((start[1], end[1]))
    return (a.x - THUNDER_HALF, y0 * C, a.x + THUNDER_HALF, (y1 + 1) * C)


def screen_objects(v: View) -> list[dict]:
    """Every object drawn on the screen, as drawn: kind, the area on the screen (x0, y0, x1, y1; cut by the
    screen edges), and what the drawing shows. Sorted left to right."""
    s, out = v.snap, []
    for a in s.objects():
        # a class not described yet: never its internal name to the agents (it would be a hint); the survey
        # tools set SHOW_CLASS_NAMES to see which class it is
        look = LOOKS[a.cls] if a.cls in LOOKS else (f"[{a.cls}]" if SHOW_CLASS_NAMES else "object")
        if look is None or a.cls == "LinkBlock":
            continue
        if a.cls == "Key" and v.game.key_used(a):      # gone into the door: not drawn any more
            continue
        dx, dy = _motion(v, a)
        o = {"kind": look, "moving": moving_words(dx, dy)}
        size = v.game.box_size(s, v.stage, a) if a.cls == "BigBox" else None
        if size:   # a box: x is its middle, y its bottom (sinks ~1 like a cat); size from the stage script
            w, h = size
            c = v.clip((a.x - w / 2, a.y - 1 - h, a.x + w / 2, a.y - 1))
            if not c:
                continue
            (o["x0"], o["y0"], o["x1"], o["y1"]), o["cut"] = c
        elif a.cls == "WeightedLift":   # board + post + sign: the area of the parts that are on the screen
            parts = [v.clip(_rect(a, r)) for r in (LIFT_BOARD, LIFT_POST, LIFT_SIGN)]
            parts = [p for p in parts if p]
            if not parts:
                continue
            o["x0"], o["y0"] = min(p[0][0] for p in parts), min(p[0][1] for p in parts)
            o["x1"], o["y1"] = max(p[0][2] for p in parts), max(p[0][3] for p in parts)
            o["cut"] = sorted({e for p in parts for e in p[1]}, key=["left", "right", "top", "bottom"].index)
        elif a.cls == "Thunder" and thunder_rect(v, a):
            c = v.clip(thunder_rect(v, a))
            if not c:
                continue
            (o["x0"], o["y0"], o["x1"], o["y1"]), o["cut"] = c
        elif a.cls in SHAPE:
            shape = SHAPE["SwitchPressed"] if a.cls == "Switch" and a.on else SHAPE[a.cls]
            c = v.clip(_rect(a, shape))
            if not c:
                continue
            (o["x0"], o["y0"], o["x1"], o["y1"]), o["cut"] = c
        else:   # not measured yet: its position only
            if not (v.x0 <= a.x <= v.x1 and v.y0 <= a.y <= v.y1):
                continue
            o["x"], o["y"], o["cut"] = a.x, a.y, []
        if a.cls == "Goal":
            o["open"] = bool(a.open)
        elif a.cls == "Switch":
            o["pressed"] = bool(a.on)
        elif a.cls == "Key":
            i = v.game.key_carrier(a, s.players)
            if i is not None:
                o["carried_by"] = i + 1
        elif a.cls == "UpDownLift":
            o["top"] = o["y0"] if "top" not in o["cut"] else None
        elif a.cls == "WeightedLift":
            board = v.clip(_rect(a, LIFT_BOARD))
            if board:
                o["top"] = board[0][1] if "top" not in board[1] else None
            sign = v.clip(_rect(a, LIFT_SIGN))
            if sign:
                (o["sign_x0"], o["sign_y0"], o["sign_x1"], o["sign_y1"]), _ = sign
                _label(v, o, _rect(a, LIFT_DIGITS), lambda: v.game.lift_sign(a))
        elif a.cls == "BigBox" and size:   # the number: players still needed to push it (goes down as cats push)
            cx, cy = a.x, a.y - 1 - size[1] / 2      # drawn in the middle of the box
            _label(v, o, (cx + BOX_DIGITS[0], cy + BOX_DIGITS[1], cx + BOX_DIGITS[2], cy + BOX_DIGITS[3]),
                   lambda: v.game.box_sign(a, len(s.players)))
        out.append(o)
    spans = _bridge_spans(v, s)
    prev = _bridge_spans(v, v.prev) if v.prev else spans
    for sp in spans:
        c = v.clip(sp)
        if not c:
            continue
        upright = sp[3] - sp[1] > sp[2] - sp[0]
        o = {"kind": "pillar" if upright else "bridge"}
        (o["x0"], o["y0"], o["x1"], o["y1"]), o["cut"] = c
        grow = []
        if upright:
            old = [p for p in prev if abs(p[0] - sp[0]) < 1 and p[1] < sp[3] + 2 and sp[1] < p[3] + 2]
            if old and sp[1] < min(p[1] for p in old) - 0.2: grow.append("getting longer upward")
            if old and sp[3] > max(p[3] for p in old) + 0.2: grow.append("getting longer downward")
            if old and sp[1] > min(p[1] for p in old) + 0.2: grow.append("getting shorter from the top")
            if old and sp[3] < max(p[3] for p in old) - 0.2: grow.append("getting shorter from the bottom")
        else:
            old = [p for p in prev if abs(p[1] - sp[1]) < 1 and p[0] < sp[2] and sp[0] < p[2]]
            if old and sp[0] < min(p[0] for p in old) - 0.2: grow.append("getting longer to the left")
            if old and sp[2] > max(p[2] for p in old) + 0.2: grow.append("getting longer to the right")
            if old and sp[0] > min(p[0] for p in old) + 0.2: grow.append("getting shorter from the left")
            if old and sp[2] < max(p[2] for p in old) - 0.2: grow.append("getting shorter from the right")
        o["moving"] = " and ".join(grow) if grow else "still"
        out.append(o)
    # a box is drawn in front of a switch: a switch wholly behind a box is not seen (1-3: the box pushed onto
    # the last floor switch)
    boxes = [o for o in out if o["kind"] == "box" and "x0" in o]
    out = [o for o in out if not (o["kind"] == "switch" and "x0" in o and any(
        b["x0"] <= o["x0"] and o["x1"] <= b["x1"] and b["y0"] <= o["y0"] and o["y1"] <= b["y1"] + 1 for b in boxes))]
    out.sort(key=lambda o: o.get("x0", o.get("x", 0)))
    return out


def object_line(o: dict) -> str:
    k = o["kind"]
    if "x0" in o:
        where = f"x {o['x0']:.0f}..{o['x1']:.0f}, y {o['y0']:.0f}..{o['y1']:.0f}"
    else:
        where = f"at x={o['x']:.0f} y={o['y']:.0f}"
    desc = [f"{k}: {where}"]
    if "row" in o:
        n, wid, gap = o["row"]
        desc = [f"{k}s: {n} in a row, x {o['x0']:.0f}..{o['x1']:.0f}, y {o['y0']:.0f}..{o['y1']:.0f} "
                f"(each {wid:.0f} wide, {gap:.0f} apart)"]
    if k == "bridge":
        desc = [f"bridge: x {o['x0']:.0f}..{o['x1']:.0f} ({o['x1'] - o['x0']:.0f} long), top at y={o['y0']:.0f}, "
                f"{o['y1'] - o['y0']:.0f} thick"]
    elif k == "pillar":
        desc = [f"pillar: x {o['x0']:.0f}..{o['x1']:.0f} ({o['x1'] - o['x0']:.0f} wide), "
                f"y {o['y0']:.0f}..{o['y1']:.0f} ({o['y1'] - o['y0']:.0f} tall)"]
    if "open" in o: desc.append("open" if o["open"] else "closed")
    if "pressed" in o: desc.append("pressed down" if o["pressed"] else "up")
    if "carried_by" in o: desc.append(f"carried by {name(o['carried_by'])}")
    if o.get("top") is not None: desc.append(f"top surface at y={o['top']:.0f}")
    if "sign_x0" in o:
        sign = f"a sign on it (x {o['sign_x0']:.0f}..{o['sign_x1']:.0f}, y {o['sign_y0']:.0f}..{o['sign_y1']:.0f})"
        if "label" in o:
            sign += f' with "{o["label"]}" drawn on it'
            if o.get("label_partly_behind"):
                sign += " (partly behind " + ", ".join(name(i) for i in o["label_partly_behind"]) + ")"
        elif "label_hidden_by" in o:
            sign += ", its number hidden behind " + ", ".join(name(i) for i in o["label_hidden_by"])
        elif o.get("label_cut"):
            sign += ", its number cut off by the screen edge"
        desc.append(sign)
    elif "label" in o:
        t = f'"{o["label"]}" drawn on it'
        if o.get("label_partly_behind"):
            t += " (partly behind " + ", ".join(name(i) for i in o["label_partly_behind"]) + ")"
        desc.append(t)
    elif "label_hidden_by" in o:
        desc.append("a number on it hidden behind " + ", ".join(name(i) for i in o["label_hidden_by"]))
    elif o.get("label_cut"):
        desc.append("a number on it cut off by the screen edge")
    if "w" in o: desc.append(f"{o['w']:.0f} wide, {o['h']:.0f} tall")
    if o["moving"] != "still" or k in ("platform", "wall", "box", "bridge", "pillar"):
        desc.append(o["moving"])
    if o.get("cut"): desc.append(_cut_words(o["cut"]))
    return "  " + ", ".join(desc)


# ---------- players ----------
# What the text calls cat i (1-based). None: "P1".."P8". The multi-agent game sets colour names ("노랑이").
NAMES: list[str] | None = None


def name(i: int) -> str:
    return NAMES[i - 1] if NAMES else f"P{i}"


FEET_SINK = 1.0   # a standing player's y is ~1 below the surface it stands on (432.99 on ground at 432)


def feet(p) -> float:
    return p.y - FEET_SINK


def body(p) -> tuple:
    """The player's body (left, top, right, bottom), feet at the surface it stands on."""
    return (p.x + PLAYER_BODY[0], feet(p) + PLAYER_BODY[1], p.x + PLAYER_BODY[2], feet(p))


def _active(v: View, p) -> bool:
    return p.state not in ("clear", "dead") and v.on_screen(body(p))


def heads_under(ps, i: int) -> list[int]:
    """Indexes of the players whose heads player i stands on."""
    p = ps[i]
    if abs(p.vy) > 0.3:
        return []
    return [j for j, q in enumerate(ps) if j != i and q.state not in ("clear", "dead")
            and abs(p.y - (q.y - PLAYER_H)) < 3 and abs(p.x - q.x) < PLAYER_W]


def player_state(v: View, i: int, carrier: int | None) -> str:
    ps = v.snap.players
    p = ps[i]
    if p.state == "clear":
        return "inside the door"
    if p.state == "dead":
        return "dead"
    if not v.on_screen(body(p)):
        return "off the screen"
    bits = []
    side = "right" if p.vx > 0 else "left"
    moving = abs(p.vx) > 0.3
    if p.vy < -0.3 or p.vy > 0.3:
        bits.append("in the air, " + ("going up" if p.vy < 0 else "falling"))
        if moving:
            bits.append(f"moving {side}")
    else:
        under = heads_under(ps, i)
        word = f"walking {side}" if moving else "standing"
        if under:
            word += (f" on {name(under[0] + 1)}'s head" if len(under) == 1 else
                     " on the heads of " + " and ".join(name(j + 1) for j in under))
        bits.append(word)
    above = [j for j in range(len(ps)) if i in heads_under(ps, j) and _active(v, ps[j])]
    if above:
        bits.append(" and ".join(name(j + 1) for j in above) + " on its head")
    held = v.masks[i] if i < len(v.masks) else 0
    from .game import BIT
    if not moving and held & (BIT["left"] | BIT["right"]):
        bits.append("pressing " + ("right" if held & BIT["right"] else "left") + " but not moving")
    if not moving:
        bits.append("facing right" if getattr(p, "face", 1) >= 0 else "facing left")
    if carrier == i + 1:
        bits.append("carrying the key")
    return ", ".join(bits)


def players_lines(v: View, objs: list[dict]) -> list[str]:
    ps = v.snap.players
    carrier = next((o["carried_by"] for o in objs if o.get("carried_by")), None)
    on = [i for i, p in enumerate(ps) if _active(v, p)]
    head = [f"{len(on)} on the screen"]
    for word, test in (("inside the door", lambda p: p.state == "clear"), ("dead", lambda p: p.state == "dead"),
                       ("off the screen", lambda p: p.state not in ("clear", "dead") and not _active(v, p))):
        k = sum(1 for p in ps if test(p))
        if k:
            head.append(f"{k} {word}")
    line = "players: " + ", ".join(head) + (f"; {name(carrier)} carries the key" if carrier else "")
    # left to right, players stacked on each other's heads grouped bottom to top
    parent = {i: i for i in on}
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i in on:
        for j in heads_under(ps, i):
            if j in parent:
                parent[root(i)] = root(j)
    groups: dict[int, list[int]] = {}
    for i in on:
        groups.setdefault(root(i), []).append(i)
    order = []
    for g in sorted(groups.values(), key=lambda g: min(ps[i].x for i in g)):
        if len(g) == 1:
            order.append(name(g[0] + 1))
            continue
        layers: dict[int, list[int]] = {}
        for i in g:
            layers.setdefault(round(feet(ps[i]) / PLAYER_H), []).append(i)
        parts = ["+".join(name(i + 1) for i in sorted(layers[k], key=lambda i: ps[i].x))
                 for k in sorted(layers, reverse=True)]
        order.append("[stacked, bottom to top: " + ", ".join(parts) + "]")
    out = [line]
    if order:
        out.append("  left to right: " + " ".join(order))
    for i, p in enumerate(ps):
        st = player_state(v, i, carrier)
        b = body(p)
        where = f"x {b[0]:.0f}..{b[2]:.0f}  y {b[1]:.0f}..{b[3]:.0f}  " if _active(v, p) or p.state == "dead" else ""
        label = f"{name(i + 1)} (P{i + 1})" if NAMES else f"P{i + 1}"
        out.append(f"  {label}  {where}{st}")
    return out


def rope_lines(v: View) -> list[str]:
    """A rope (class DistanceConstraint, 2-1 / 2-3) ties each cat to the next by number: P1-P2, P2-P3, ... It is
    drawn as a thin line between the two cats. Measured in 2-1: a piece stretches to 140 (body middle to body
    middle) and then pulls the other cat along. Only the pieces whose ends are on the screen are listed."""
    if not any(a.cls == "DistanceConstraint" for a in v.snap.actors):
        return []
    ps = v.snap.players
    parts = []
    for i in range(len(ps) - 1):
        a, b = ps[i], ps[i + 1]
        if a.state == "clear" or b.state == "clear" or not (_active(v, a) or _active(v, b)):
            continue
        ax, ay, bx, by = a.x, feet(a) - PLAYER_H / 2, b.x, feet(b) - PLAYER_H / 2
        parts.append(f"{name(i + 1)}-{name(i + 2)} {((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5:.0f} long")
    if not parts:
        return []
    return ["ropes: a thin line ties each cat to the next one (" + "-".join(name(i + 1) for i in range(len(ps)))
            + "), from body middle to body middle; now: " + ", ".join(parts)]


def group_rows(objs: list[dict]) -> list[dict]:
    """Rows of identical still things side by side (falling blocks over a hole): one line each row."""
    out, row = [], []

    def flush():
        if len(row) >= 3:
            o = dict(row[0])
            o["x1"], o["cut"] = row[-1]["x1"], sorted(set(row[0]["cut"]) | set(row[-1]["cut"]))
            o["row"] = (len(row), row[0]["x1"] - row[0]["x0"], row[1]["x0"] - row[0]["x1"])
            out.append(o)
        else:
            out.extend(row)
        row.clear()
    for o in objs:
        same = (row and o["kind"] in GROUPED and o["kind"] == row[-1]["kind"] and "x0" in o and o["moving"] == "still"
                and row[-1]["moving"] == "still" and abs(o["y0"] - row[-1]["y0"]) < 0.5 and abs(o["y1"] - row[-1]["y1"]) < 0.5
                and -0.5 < o["x0"] - row[-1]["x1"] < 8)
        if same:
            row.append(o)
            continue
        flush()
        if o["kind"] in GROUPED and "x0" in o and o["moving"] == "still":
            row.append(o)
        else:
            out.append(o)
    flush()
    return out


GROUPED = {"white block"}


def render(game, snap, stage, prev=None, masks=None) -> str:
    if snap.seq != "SeqStage":
        return f"Not in a stage (screen: {snap.seq}); frame {snap.frame}"
    v = make_view(game, snap, stage, prev, masks)
    title = game.where(stage) if stage else "unknown stage"
    out = [f"{title}; frame {snap.frame}",
           f"the screen shows x {v.x0:.0f}..{v.x1:.0f}, y {v.y0:.0f}..{v.y1:.0f} "
           f"(world units: x to the right, y DOWNWARD; every x a..b, y a..b is the area a thing takes up; "
           f"a player's body is 32 wide, 46 tall)"]
    if stage:
        out.append("terrain, left to right:")
        out += terrain_lines(v)
    objs = screen_objects(v)
    out += players_lines(v, objs)
    out += rope_lines(v)
    out.append("objects, left to right:" if objs else "objects: none besides the players")
    out += [object_line(o) for o in group_rows(objs)]
    if stage:
        try:
            fx = importlib.import_module(f"pikopark.stagefx.{stage.name}")
            out += fx.lines(v)
        except ModuleNotFoundError:
            pass
    return "\n".join(out)
