"""What the screen shows, as text. Rule: only what a player sees on the screen right now, described as it
looks, without explaining what it means (a platform with "6" drawn on it, not "needs 6 players").

- Terrain and objects only inside the camera view (the view follows the group of players).
- Players: position, facing, moving / in the air (going up, falling) / standing (on the ground or on
  another player's head) / pressing a direction without moving / inside the door.
- Objects: what is drawn and how it moves (door open or closed, switch pressed, the number drawn on a box
  or platform, moving up/down/left/right).

Stage-specific things go in a per-stage module, pikopark/stagefx/<stage name>.py, with
`def lines(v: View) -> list[str]` (extra lines about that stage's own devices, by the same rule)."""
from __future__ import annotations

import importlib
import math
from dataclasses import dataclass

PLAYER_W, PLAYER_H = 32.0, 46.0
SCREEN_W, SCREEN_H = 1280.0, 720.0
MARGIN = 24.0   # an object this close to the screen edge counts as on screen (part of it shows)

# how an object looks, in words; None = nothing is drawn for it (helpers, triggers, invisible areas)
LOOKS = {
    "Goal": "door", "Key": "key", "Switch": "switch", "LinkBlock": "bridge block", "BigBox": "box",
    "WeightedLift": "platform", "UpDownLift": "platform", "Lift": "platform", "MoveWall": "wall",
    "Link": None, "Warp": None, "Rect": None, "ScrollLimitRange": None, "Watch": None, "Text": None,
    "CollisionChangePlayer": None, "CollisionActorCreatorSilent": None, "MapRect": None,
}
MAP_CHARS = {"Goal": "D", "Key": "K", "Switch": "S", "LinkBlock": "=", "BigBox": "b",
             "WeightedLift": "p", "UpDownLift": "p", "Lift": "p", "MoveWall": "w"}
# objects whose drawing carries a number (players needed, see Game.number_on)
NUMBERED = {"BigBox": "PushBox", "WeightedLift": "WeightedLift"}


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

    def on_screen(self, x, y, w=0.0, h=0.0):
        """(x, y) = left/bottom of a w x h thing, like actors."""
        return (x + w >= self.x0 - MARGIN and x <= self.x0 + self.w + MARGIN
                and y >= self.y0 - MARGIN and y - h <= self.y0 + self.h + MARGIN)


def make_view(game, snap, stage, prev=None, masks=None) -> View:
    scale = stage.scale if stage else 1.5
    cam = snap.cam or (0.0, 0.0)
    return View(game, snap, stage, prev, masks or [], cam[0], cam[1], SCREEN_W / scale, SCREEN_H / scale)


def motion(v: View, a) -> tuple[float, float]:
    if not v.prev:
        return 0.0, 0.0
    for b in v.prev.actors:
        if b.addr == a.addr:
            return a.x - b.x, a.y - b.y
    return 0.0, 0.0


def moving_words(dx: float, dy: float, eps: float = 0.2) -> str:
    parts = []
    if dy < -eps: parts.append("moving up")
    elif dy > eps: parts.append("moving down")
    if dx < -eps: parts.append("moving left")
    elif dx > eps: parts.append("moving right")
    return " and ".join(parts) if parts else "still"


def visible_objects(v: View) -> list:
    out = []
    for a in v.snap.objects():
        if LOOKS.get(a.cls, a.cls) is None:
            continue
        if v.on_screen(a.x, a.y):
            out.append(a)
    return out


def object_facts(v: View, a) -> dict:
    """What the drawing of object `a` shows (for the text and for run_ticks' A list)."""
    f = {}
    if a.cls == "Goal":
        f["open"] = bool(getattr(a, "open", 0))
    if a.cls == "Switch":
        f["pressed"] = bool(getattr(a, "on", 0))
    num = v.game.number_on(v.snap, v.stage, a) if a.cls in NUMBERED else None
    if num is not None:
        f["label"] = str(num)
    size = v.game.box_size(v.snap, v.stage, a) if a.cls == "BigBox" else None
    if size:
        f["w"], f["h"] = size
    dx, dy = motion(v, a)
    f["moving"] = moving_words(dx, dy)
    return f


def player_line(v: View, i: int, p) -> str:
    ps = v.snap.players
    if p.state == "clear":
        return f"  P{i + 1}: inside the door"
    if p.state == "dead":
        return f"  P{i + 1}: dead (x={p.x:.0f} y={p.y:.0f})"
    where = f"x={p.x:.1f} y={p.y:.1f}"
    if not v.on_screen(p.x, p.y, PLAYER_W, PLAYER_H):
        return f"  P{i + 1} {where}: off the screen"
    face = "facing right" if getattr(p, "face", 1) >= 0 else "facing left"
    bits = []
    if p.vy < -0.3:
        bits.append("in the air, going up")
    elif p.vy > 0.3:
        bits.append("in the air, falling")
    else:
        under = [j for j, q in enumerate(ps) if j != i and q.state not in ("clear", "dead")
                 and abs(p.y - (q.y - PLAYER_H)) < 3 and abs(p.x - q.x) < PLAYER_W]
        bits.append("standing on " + " and ".join(f"P{j + 1}" for j in under) + "'s head" if under else "standing")
    if abs(p.vx) > 0.3:
        bits.append("moving right" if p.vx > 0 else "moving left")
    held = v.masks[i] if i < len(v.masks) else 0
    from .game import BIT
    if abs(p.vx) <= 0.3 and held & (BIT["left"] | BIT["right"]):
        bits.append("pressing " + ("right" if held & BIT["right"] else "left") + " but not moving")
    return f"  P{i + 1} {where}: {', '.join(bits)}, {face}"


def object_line(v: View, a) -> str:
    f = object_facts(v, a)
    look = LOOKS.get(a.cls, a.cls)
    desc = [f"{look} at x={a.x:.1f} y={a.y:.1f}"]
    if "open" in f: desc.append("open" if f["open"] else "closed")
    if "pressed" in f: desc.append("pressed down" if f["pressed"] else "up")
    if "label" in f: desc.append(f'"{f["label"]}" drawn on it')
    if "w" in f: desc.append(f"{f['w']:.0f} wide, {f['h']:.0f} tall")
    if f["moving"] != "still" or a.cls in ("WeightedLift", "UpDownLift", "Lift", "MoveWall", "BigBox"):
        desc.append(f["moving"])
    return "  " + ", ".join(desc)


def map_text(v: View) -> str:
    st, s = v.stage, v.snap
    n = len(s.players)
    c0 = max(0, int(v.x0 // st.chip)); c1 = min(st.width - 1, int((v.x0 + v.w - 1) // st.chip))
    r0 = max(0, int(v.y0 // st.chip)); r1 = min(st.height - 1, int((v.y0 + v.h - 1) // st.chip))
    grid = {(c, r): ("#" if st.chip_at(c, r, n) != 1 else ".") for c in range(c0, c1 + 1) for r in range(r0, r1 + 1)}
    legend = {}
    for a in visible_objects(v):
        ch = MAP_CHARS.get(a.cls, a.cls[:1].lower())
        cells = [(int(a.x // st.chip), int((a.y - 4) // st.chip))]
        size = v.game.box_size(s, st, a) if a.cls == "BigBox" else None
        if size:
            cells = [(c, r) for c in range(int(a.x // st.chip), int((a.x + size[0] - 1) // st.chip) + 1)
                     for r in range(int((a.y - size[1]) // st.chip), int((a.y - 4) // st.chip) + 1)]
        for cell in cells:
            if cell in grid:
                grid[cell] = ch; legend[ch] = LOOKS.get(a.cls, a.cls)
    for i, p in enumerate(s.players):
        cell = (int((p.x + PLAYER_W / 2) // st.chip), int((p.y - 4) // st.chip))
        if cell in grid and p.state not in ("clear", "dead"):
            grid[cell] = str(i + 1)
    head = "".join(str((c // 10) % 10) if c % 10 == 0 else " " for c in range(c0, c1 + 1))
    out = [f"map of the screen: columns {c0}-{c1}, rows {r0}-{r1}, one chip = {st.chip:g} units "
           f"(# terrain, . open, 1-8 players; " + ", ".join(f"{k} {w}" for k, w in sorted(legend.items())) + ")",
           "    " + head]
    out += [f"{r:3} " + "".join(grid[(c, r)] for c in range(c0, c1 + 1)) for r in range(r0, r1 + 1)]
    return "\n".join(out)


def render(game, snap, stage, prev=None, masks=None, with_map=True) -> str:
    if snap.seq != "SeqStage":
        return f"Not in a stage (screen: {snap.seq}); frame {snap.frame}"
    v = make_view(game, snap, stage, prev, masks)
    title = game.where(stage) if stage else "unknown stage"
    out = [f"{title}; frame {snap.frame}",
           f"the screen shows x {v.x0:.0f}..{v.x0 + v.w:.0f}, y {v.y0:.0f}..{v.y0 + v.h:.0f} "
           f"(world units: x to the right, y DOWNWARD; a player's x, y = left edge and feet; body 32 x 46)",
           "players:"]
    out += [player_line(v, i, p) for i, p in enumerate(snap.players)]
    objs = visible_objects(v)
    out.append("on the screen:" if objs else "on the screen: no objects besides the players")
    # many identical blocks (a bridge): one line
    blocks = [a for a in objs if a.cls == "LinkBlock"]
    for a in objs:
        if a.cls != "LinkBlock":
            out.append(object_line(v, a))
    if blocks:
        xs = [a.x for a in blocks]; ys = [a.y for a in blocks]
        out.append(f"  {len(blocks)} bridge blocks from x={min(xs):.0f} to x={max(xs):.0f}, y {min(ys):.0f}..{max(ys):.0f}")
    if stage:
        try:
            fx = importlib.import_module(f"pikopark.stagefx.{stage.name}")
            out += fx.lines(v)
        except ModuleNotFoundError:
            pass
        if with_map:
            out.append(map_text(v))
    return "\n".join(out)
