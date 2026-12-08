"""Cut a multi-agent run's recording by an edit table into a 1920x1080 video with speech bubbles.

usage: longform.py EDIT.json [--out out.mp4] [--stills 4,5,15 [--stills-dir DIR]]

Writes out.mp4 (no sound) and out.timeline.json, the output time of every segment and line; --stills writes only
DIR/still-<second>.png. The edit table is described in README. Up to three bubbles are always shown; with more,
the oldest are hidden only when there is no clean place left."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coop_video                                                          # noqa: E402
from coop_panel import NICKS                                               # noqa: E402
from coop_video import DARK, FFMPEG, LIGHT, MODEL_NAME, OUTLINE, wrap      # noqa: E402

W, H = 1920, 1080
UPSCALE = W / coop_video.W                          # the recording is scaled up before anything is drawn
PIP_BOX = [1408, 688, 480, 360]                     # x, y, w, h left free for the picture-in-picture
HEAD_H = coop_video.CAT_H * UPSCALE                 # feet to the top of the head, screen px
CAT_HALF_W = coop_video.CAT_HALF_W * UPSCALE

BUBBLE_MAX_W, BUBBLE_MIN_W, BUBBLE_LINES = 420, 96, 3
PAD_X, PAD_Y, LINE_H, RADIUS, BORDER = 20, 13, 40, 20, 4
TAIL_HALF, TAIL_LEN, MIN_TAIL, MAX_TAIL, TIP_GAP = 13, 34, 22, 520, 8
TIDY, READABLE, TIGHT = 2, 1, 0                     # how much a place must respect, see Layout._accept
MARGIN = 8                                          # bubble to screen edge
KEEP_GAP, SEARCH_GAP = 4, 24                        # a bubble moves when closer than KEEP, to a place with SEARCH
GRID = 20                                           # px between the places tried
DEAD_ZONE, EASE = 60, 0.2                           # a bubble ignores small head moves, then eases after it
POP_FRAMES, POP_FROM, FADE_FRAMES = 6, 0.6, 8
CUT_FRAMES = 5                                      # a bigger jump in game frames is a cut
LABEL_GAP, LABEL_H, LABEL_STROKE = 3, 28, 4         # the model name under a cat
CAT_GAP, GRAZE = 8, 4                               # a TIDY place is CAT_GAP off every cat; a stay ignores GRAZE px
PATIENCE, RETRY = 3, 30                             # frames over a cat before looking elsewhere, and again after


# ---------- edit table to timeline ----------
def plan_segments(segments: list, fps: float) -> tuple[list, int]:
    planned, total = [], 0
    for i, s in enumerate(segments):
        if "hold" in s:
            body = {"hold": s["hold"], "sec": s["sec"]}
            count = round(s["sec"] * fps)
        else:
            speed = float(s.get("speed", 1.0))
            if not 0.25 <= speed <= 4 or s["to"] <= s["from"]:
                raise ValueError(f"segment {i}: needs from < to and 0.25 <= speed <= 4")
            body = {"from": s["from"], "to": s["to"], "speed": speed}
            count = round((s["to"] - s["from"]) / speed)
        planned.append({"i": i, "out_start": total / fps, "out_end": (total + count) / fps, **body,
                        "tag": s.get("tag")})
        total += count
    return planned, total


def frame_to_out(segments: list, frame: int, seg: int | None = None) -> float | None:
    """Output second at which a game frame at or after `frame` is first played, or None. `segments` is the
    timeline's list. Holds are never searched. Without `seg`, nor are segments starting after `frame`; with it,
    only that segment is, and a `frame` before its start counts as its start."""
    for i, s in enumerate(segments):
        if "from" not in s or (frame < s["from"] if seg is None else i != seg):
            continue
        count = round((s["to"] - s["from"]) / s["speed"])
        k = max(0, math.ceil((frame - s["from"]) / s["speed"] - 1e-9))
        if k < count:
            return s["out_start"] + k * (s["out_end"] - s["out_start"]) / count
    return None


def shown_frames(timeline: dict) -> list[tuple[int, int]]:
    """(segment index, game frame) of every output frame."""
    shown = []
    for i, s in enumerate(timeline["segments"]):
        for k in range(round((s["out_end"] - s["out_start"]) * timeline["fps"])):
            shown.append((i, s["hold"] if "hold" in s else s["from"] + math.floor(k * s["speed"] + 1e-9)))
    return shown


def line_text(raw: str, who: int) -> str:
    text, prefix = " ".join(raw.split()), NICKS[who - 1] + ":"
    while text.startswith(prefix):
        text = text[len(prefix):].lstrip()
    return text


def plan(edit: dict, said: list) -> dict:
    fps = edit.get("fps", 60)
    segments, total = plan_segments(edit["segments"], fps)
    wanted = edit.get("lines", "all")
    if wanted == "all":
        wanted = [{"said": n} for n in range(len(said))]
    lines, dropped = [], []
    for item in wanted:
        n = item["said"]
        if not 0 <= n < len(said):
            raise ValueError(f"said {n}: the run has {len(said)} lines")
        m, seg = said[n], item.get("seg")
        start = frame_to_out(segments, m["frame"], seg)
        if start is None:
            where = "any play segment" if seg is None else f"segment {seg}"
            dropped.append({"said": n, "reason": f"game frame {m['frame']} is not played in {where}"})
            continue
        text = item["text"] if "text" in item else line_text(m["text"], m["who"])
        sec = item.get("sec", (coop_video.SHOW_MIN + coop_video.SHOW_PER_CHAR * len(text)) / coop_video.FPS)
        lines.append({"said": n, "who": m["who"], "frame": m["frame"], "text": text,
                      "out_start": start, "out_end": start + sec})
    lines.sort(key=lambda line: line["out_start"])
    return {"fps": fps, "frames": total, "duration": total / fps, "segments": segments, "lines": lines,
            "dropped": dropped, "pip_box": list(edit.get("pip_box", PIP_BOX))}


# ---------- what is on the screen ----------
def load_font(env: str, size: int):
    name = "malgunbd.ttf" if env == "PIKOPARK_FONT_BOLD" else "malgun.ttf"
    for path in (os.environ.get(env), "C:\\Windows\\Fonts\\" + name, "/mnt/c/Windows/Fonts/" + name):
        if path and os.path.isfile(path):
            return ImageFont.truetype(path, size)
    if env == "PIKOPARK_FONT_BOLD":
        return load_font("PIKOPARK_FONT", size)
    print(f"warning: no Korean font (set PIKOPARK_FONT_BOLD); {size}px text uses the default font", file=sys.stderr)
    return ImageFont.load_default(size)


class Fonts:
    def __init__(self):
        self.bubble = load_font("PIKOPARK_FONT_BOLD", 30)
        self.label = load_font("PIKOPARK_FONT_BOLD", 22)
        self.tag = load_font("PIKOPARK_FONT_BOLD", 36)


class Cat(NamedTuple):
    x: float
    y: float          # feet
    seen: bool        # drawn by the game (on the screen and not inside the door)
    label: tuple | None = None      # x0, y0, x1, y1 of the name under it

    @property
    def box(self) -> tuple:
        """Body and name together: what a bubble should not cover."""
        name = self.label or (self.x - CAT_HALF_W, self.y + LABEL_GAP,
                              self.x + CAT_HALF_W, self.y + LABEL_GAP + LABEL_H)
        return (min(self.x - CAT_HALF_W, name[0]), self.y - HEAD_H,
                max(self.x + CAT_HALF_W, name[2]), max(self.y, name[3]))

    @property
    def head(self) -> tuple[float, float]:
        return self.x, self.y - HEAD_H


class Bubble:
    def __init__(self, key: int, who: int, text: str, fonts: Fonts):
        self.key, self.who = key, who
        font, room = fonts.bubble, BUBBLE_MAX_W - 2 * PAD_X
        lines = wrap(text, font, room) or [""]
        if len(lines) > BUBBLE_LINES:
            last = lines[BUBBLE_LINES - 1]
            while last and font.getlength(last + "…") > room:
                last = last[:-1]
            lines = lines[:BUBBLE_LINES - 1] + [last.rstrip() + "…"]
        self.w = max(BUBBLE_MIN_W, math.ceil(max(font.getlength(s) for s in lines)) + 2 * PAD_X)
        self.h = LINE_H * len(lines) + 2 * PAD_Y
        self.words = Image.new("RGBA", (self.w, self.h), DARK[who - 1] + (0,))
        draw = ImageDraw.Draw(self.words)
        for k, s in enumerate(lines):
            draw.text((self.w / 2, PAD_Y + LINE_H * k + LINE_H / 2), s, font=font, fill=DARK[who - 1], anchor="mm")


class Placed(NamedTuple):
    bubble: Bubble
    rect: tuple                 # x0, y0, x1, y1
    tip: tuple | None           # end of the tail; None when the speaker is not on the screen


# ---------- placing bubbles ----------
def overlaps(a, b, gap: float = 0) -> bool:
    return a[0] < b[2] + gap and b[0] - gap < a[2] and a[1] < b[3] + gap and b[1] - gap < a[3]


def shrink(r, by: float) -> tuple:
    return r[0] + by, r[1] + by, r[2] - by, r[3] - by


def clamp(v: float, low: float, high: float) -> float:
    return min(max(v, low), high)


def tail_base(rect, tip):
    """The two points on the bubble's edge facing the tip where the tail starts, and the way into the bubble."""
    x0, y0, x1, y1 = rect
    gaps = {"bottom": tip[1] - y1, "top": y0 - tip[1], "left": x0 - tip[0], "right": tip[0] - x1}
    side = max(gaps, key=gaps.get)
    inset = min(RADIUS, (x1 - x0) / 4, (y1 - y0) / 4) + TAIL_HALF
    if side in ("bottom", "top"):
        m = clamp(tip[0], x0 + inset, x1 - inset)
        y, inward = (y1, (0, -1)) if side == "bottom" else (y0, (0, 1))
        return (m - TAIL_HALF, y), (m + TAIL_HALF, y), inward
    m = clamp(tip[1], y0 + inset, y1 - inset) if y1 - y0 > 2 * inset else (y0 + y1) / 2
    x, inward = (x0, (1, 0)) if side == "left" else (x1, (-1, 0))
    return (x, m - TAIL_HALF), (x, m + TAIL_HALF), inward


def tail_line(rect, tip):
    """The tail's middle line, from the bubble's edge to its end."""
    a, b, _ = tail_base(rect, tip)
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), tip


def line_hits_rect(p, q, rect) -> bool:
    return any(overlaps((x, y, x, y), rect) for x, y in zip(np.linspace(p[0], q[0], 40), np.linspace(p[1], q[1], 40)))


def lines_cross(a, b, c, d) -> bool:
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


class Layout:
    """Places the live bubbles frame after frame. A bubble keeps its place beside its speaker until it
    collides with something or stays over a cat; only then it takes the nearest good place."""

    def __init__(self, pip_box: list):
        x, y, w, h = pip_box
        self.pip = (x, y, x + w, y + h)
        self.anchors, self.offsets, self.spots, self.hidden = {}, {}, {}, set()      # spots: centres last frame
        self.over_cat, self.frame, self.boxes = {}, 0, []     # over_cat: key -> frame its stay began to cover one

    def step(self, bubbles: list[Bubble], cats: list[Cat], badge=None, cut: bool = False) -> list[Placed]:
        """bubbles: those alive in this frame, oldest first."""
        self.frame += 1
        self.boxes = [c.box for c in cats if c.seen]
        if cut:                                             # a new scene: place afresh
            self.offsets.clear()
            self.spots.clear()
        for b in bubbles:
            self._follow(b, cats[b.who - 1], cut)
        while True:
            shown = [b for b in bubbles if b.key not in self.hidden]
            few, placed = len(shown) <= 3, []           # up to three go TIGHT rather than be hidden
            heads = [cats[b.who - 1].head for b in shown if cats[b.who - 1].seen]
            for b in shown:
                p = self._place(b, cats, heads, placed, badge, few)
                if p:
                    placed.append(p)
                elif not few:
                    break
            if few or len(placed) == len(shown):
                break
            self.hidden.add(shown[0].key)
        for p in placed:
            anchor = self.anchors[p.bubble.key]
            x, y = self.spots[p.bubble.key] = (p.rect[0] + p.rect[2]) / 2, (p.rect[1] + p.rect[3]) / 2
            self.offsets[p.bubble.key] = (x - anchor[0], y - anchor[1])
        return placed

    def _follow(self, b: Bubble, cat: Cat, cut: bool):
        head = (clamp(cat.head[0], 0, W), clamp(cat.head[1], 0, H))
        old = self.anchors.get(b.key)
        if old is None or cut:
            self.anchors[b.key] = head
            return
        far = math.dist(head, old)
        if far > DEAD_ZONE:
            k = (far - DEAD_ZONE) * EASE / far
            self.anchors[b.key] = (old[0] + (head[0] - old[0]) * k, old[1] + (head[1] - old[1]) * k)

    def _place(self, b, cats, heads, placed, badge, may_tighten) -> Placed | None:
        cat, anchor = cats[b.who - 1], self.anchors[b.key]
        head = cat.head
        tailed = cat.seen and 0 <= head[0] <= W and 0 <= head[1] <= H and not overlaps((*head, *head), self.pip)
        low = np.array([MARGIN + b.w / 2, MARGIN + b.h / 2])
        high = np.array([W - MARGIN - b.w / 2, H - MARGIN - b.h / 2])
        ideal = np.clip([anchor[0], anchor[1] - b.h / 2 - (TAIL_LEN if tailed else 0)], low, high)
        blockers = [self.pip] + ([badge] if badge else [])
        around = (head, tailed, heads, placed, blockers)
        kept = stay = None
        if b.key in self.offsets:
            off = self.offsets[b.key]
            kept = np.clip([anchor[0] + off[0], anchor[1] + off[1]], low, high)
            stay = self._accept(b, kept, *around, READABLE, staying=True)
        if stay:
            cover = self._cover(stay.rect)
            if cover:                                       # stand still rather than follow the speaker onto a cat
                held = self._accept(b, self.spots[b.key], *around, READABLE, staying=True)
                short = held and (not tailed or math.dist(*tail_line(held.rect, held.tip)) <= MAX_TAIL)
                if short and not self._cover(held.rect):
                    stay, cover = held, 0
            if not cover:
                self.over_cat.pop(b.key, None)
                return stay
            if self.frame - self.over_cat.setdefault(b.key, self.frame) < PATIENCE - 1:
                return stay                                 # a cat only brushing past moves nothing
        levels = (TIDY, READABLE, TIGHT) if may_tighten and not stay else (TIDY, READABLE)
        found = self._search(b, *around, anchor, ideal, kept, low, high, levels)
        if not stay or (found and self._cover(found.rect) < cover / 2):
            return found
        self.over_cat[b.key] = self.frame + RETRY           # nowhere clearly better: look again later
        return stay

    def _cover(self, rect) -> float:
        """Area of cats and names under `rect`."""
        return sum(max(0, min(rect[2], c[2]) - max(rect[0], c[0])) * max(0, min(rect[3], c[3]) - max(rect[1], c[1]))
                   for c in (shrink(box, GRAZE) for box in self.boxes))

    def _search(self, b, head, tailed, heads, placed, blockers, anchor, ideal, kept, low, high, levels):
        xs, ys = np.meshgrid(np.arange(low[0], high[0] + 1, GRID), np.arange(low[1], high[1] + 1, GRID))
        spots = np.vstack([ideal, np.column_stack([xs.ravel(), ys.ravel()])])
        cx, cy = spots[:, 0], spots[:, 1]
        cost = np.hypot(cx - ideal[0], cy - ideal[1]) + np.maximum(0, cy - anchor[1]) + 200 * (cy > anchor[1])
        if kept is not None:
            cost += 0.5 * np.hypot(cx - kept[0], cy - kept[1])
        for c in self.boxes:                                # where a cat must be covered, cover as little as can be
            ox = np.minimum(cx + b.w / 2, c[2]) - np.maximum(cx - b.w / 2, c[0])
            oy = np.minimum(cy + b.h / 2, c[3]) - np.maximum(cy - b.h / 2, c[1])
            cost += 600 * np.clip(ox, 0, None) * np.clip(oy, 0, None) / ((c[2] - c[0]) * (c[3] - c[1]))
        order = np.argsort(cost, kind="stable")
        for level in levels:
            gap = KEEP_GAP if level == TIGHT else SEARCH_GAP
            avoid = [(r, gap) for r in blockers + [p.rect for p in placed]]
            if level == TIDY:
                avoid += [(box, CAT_GAP) for box in self.boxes]
            free = np.ones(len(spots), bool)
            for r, by in avoid:
                free &= ~((cx - b.w / 2 < r[2] + by) & (cx + b.w / 2 > r[0] - by)
                          & (cy - b.h / 2 < r[3] + by) & (cy + b.h / 2 > r[1] - by))
            if tailed:
                dx = np.maximum(0, np.abs(cx - head[0]) - b.w / 2)
                dy = np.maximum(0, np.abs(cy - head[1]) - b.h / 2)
                free &= np.hypot(dx, dy) >= MIN_TAIL
            for i in order[free[order]]:
                p = self._accept(b, spots[i], head, tailed, heads, placed, blockers, level)
                if p:
                    return p
        return None

    def _accept(self, b, centre, head, tailed, heads, placed, blockers, level, staying=False) -> Placed | None:
        """The bubble at `centre`, or None. TIGHT: clear of bubbles and boxes. READABLE: also no tail runs into a
        bubble and no other speaker's head is covered. TIDY: also off every cat and name, tails short and apart.
        staying: the place it already has, held to narrower margins so that it does not move for small things."""
        x0, y0 = float(centre[0]) - b.w / 2, float(centre[1]) - b.h / 2
        rect = (x0, y0, x0 + b.w, y0 + b.h)
        gap = KEEP_GAP if staying or level == TIGHT else SEARCH_GAP
        if any(overlaps(rect, r, gap) for r in blockers + [p.rect for p in placed]):
            return None
        tip = None
        if tailed:
            near = math.dist(head, (clamp(head[0], x0, rect[2]), clamp(head[1], y0, rect[3])))
            if near < (MIN_TAIL / 2 if staying else MIN_TAIL):
                return None
            away = math.dist(centre, head)
            tip = (head[0] + (float(centre[0]) - head[0]) * TIP_GAP / away,
                   head[1] + (float(centre[1]) - head[1]) * TIP_GAP / away)
        if level >= READABLE:
            side, up, down = (8, 0, 12) if staying else (40, 40, 40)
            if any(h != head and overlaps(rect, (h[0] - side, h[1] - up, h[0] + side, h[1] + down)) for h in heads):
                return None
            others = [tail_line(p.rect, p.tip) for p in placed if p.tip]
            mine = tail_line(rect, tip) if tip else None
            graze = 16 if staying else 0                # a tail touching a corner is no reason to move
            if any(line_hits_rect(*line, shrink(rect, graze)) for line in others):
                return None
            if mine and any(line_hits_rect(*mine, shrink(p.rect, graze)) for p in placed):
                return None
        if level == TIDY:
            if any(overlaps(rect, box, CAT_GAP) for box in self.boxes):
                return None
            if mine and (math.dist(*mine) > MAX_TAIL or any(lines_cross(*mine, *line) for line in others)):
                return None
        return Placed(b, rect, tip)


# ---------- drawing ----------
def draw_bubble(frame: Image.Image, p: Placed, scale: float, alpha: float):
    b, ss = p.bubble, 2
    mx, my = (p.rect[0] + p.rect[2]) / 2, (p.rect[1] + p.rect[3]) / 2
    rect = (mx - b.w * scale / 2, my - b.h * scale / 2, mx + b.w * scale / 2, my + b.h * scale / 2)
    xs, ys = [rect[0], rect[2]], [rect[1], rect[3]]
    if p.tip:
        xs.append(p.tip[0]); ys.append(p.tip[1])
    left, top = max(0, int(min(xs)) - 6), max(0, int(min(ys)) - 6)
    right, bottom = min(W, math.ceil(max(xs)) + 6), min(H, math.ceil(max(ys)) + 6)
    dark, light = DARK[b.who - 1] + (255,), LIGHT[b.who - 1] + (255,)
    patch = Image.new("RGBA", ((right - left) * ss, (bottom - top) * ss), LIGHT[b.who - 1] + (0,))
    d = ImageDraw.Draw(patch)

    def at(point):
        return (point[0] - left) * ss, (point[1] - top) * ss

    d.rounded_rectangle([at(rect[:2]), at(rect[2:])], radius=RADIUS * scale * ss, fill=light, outline=dark,
                        width=BORDER * ss)
    if p.tip:
        a, c, inward = tail_base(rect, p.tip)
        a_in, c_in = ((q[0] + inward[0] * (BORDER + 1), q[1] + inward[1] * (BORDER + 1)) for q in (a, c))
        d.polygon([at(a_in), at(a), at(p.tip), at(c), at(c_in)], fill=light)
        d.line([at(a), at(p.tip), at(c)], fill=dark, width=BORDER * ss, joint="curve")
    patch = patch.resize((right - left, bottom - top), Image.LANCZOS)
    words = b.words
    if scale != 1:
        words = words.resize((max(1, round(b.w * scale)), max(1, round(b.h * scale))), Image.LANCZOS)
    patch.alpha_composite(words, (max(0, round(rect[0]) - left), max(0, round(rect[1]) - top)))
    if alpha < 1:
        patch.putalpha(patch.getchannel("A").point(lambda v: int(v * alpha)))
    frame.alpha_composite(patch, (left, top))


def label_y(feet: float) -> float:
    return min(feet + LABEL_GAP, H - 32)


def draw_labels(frame: Image.Image, cats: list[Cat], names: list, fonts: Fonts, pip):
    d = ImageDraw.Draw(frame)
    for i, (cat, name) in enumerate(zip(cats, names)):
        if cat.seen and not overlaps(cat.label, pip):       # the PIP would cover it anyway
            d.text((cat.x, label_y(cat.y)), name, font=fonts.label, fill=(255, 255, 255), anchor="ma",
                   stroke_width=LABEL_STROKE, stroke_fill=OUTLINE[i])


def badge_box(tag: str | None, fonts: Fonts):
    return (36, 32, 36 + math.ceil(fonts.tag.getlength(tag)) + 52, 98) if tag else None


def draw_badge(frame: Image.Image, tag: str, fonts: Fonts):
    x0, y0, x1, y1 = badge_box(tag, fonts)
    patch = Image.new("RGBA", (x1 - x0, y1 - y0))
    d = ImageDraw.Draw(patch)
    d.rounded_rectangle([0, 0, x1 - x0 - 1, y1 - y0 - 1], radius=18, fill=(20, 20, 28, 190))
    d.text(((x1 - x0) / 2, (y1 - y0) / 2), tag, font=fonts.tag, fill=(255, 255, 255, 255), anchor="mm")
    frame.alpha_composite(patch, (x0, y0))


# ---------- video ----------
class Source:
    """Frames of the recording by index, scaled to the output size. Reads on; seeks for jumps back or far."""

    def __init__(self, path: str):
        self.path, self.proc, self.index, self.image = path, None, -1, None

    def get(self, index: int) -> np.ndarray:
        if index < 0:
            raise ValueError("a segment starts before the recording does")
        if self.proc is None or index < self.index or index > self.index + 120:
            self.close()
            self.proc = subprocess.Popen(
                [FFMPEG, "-v", "error", "-ss", f"{max(0, index - 0.5) / coop_video.FPS:.6f}", "-i", self.path,
                 "-vf", f"scale={W}:{H}:flags=lanczos", "-fps_mode", "passthrough",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
            self.index, self.image = index - 1, None
        while self.index < index:
            buf = self.proc.stdout.read(W * H * 3)
            if len(buf) < W * H * 3:
                break                                       # past the end: the last frame stays
            self.image = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            self.index += 1
        if self.image is None:
            raise ValueError(f"{self.path} has no frame {index}")
        return self.image

    def close(self):
        if self.proc:
            self.proc.kill()                    # before closing the pipe, or ffmpeg reports a broken pipe
            self.proc.stdout.close()
            self.proc.wait()
            self.proc = None


def cats_on_screen(record: dict, cam, names: list, font) -> list[Cat]:
    cats, k = [], coop_video.SCALE * UPSCALE
    for (x, y, state), name in zip(record["p"], names):
        sx, sy = (x - cam[0]) * k, (y - 1 - cam[1]) * k
        x0, y0, x1, y1 = font.getbbox(name, anchor="ma", stroke_width=LABEL_STROKE)
        label = (sx + x0, label_y(sy) + y0, sx + x1, label_y(sy) + y1)
        cats.append(Cat(sx, sy, state != "clear" and -60 < sx < W + 60 and 0 < sy < H + 120, label))
    return cats


def pictures(timeline: dict, frames: dict, models: list, video: str, first: int, wanted: set | None = None):
    """Yields (output frame number, picture) for the wanted output frames (all when None). The bubbles are
    placed on every frame up to there, so a still is the same picture as in the video."""
    fps, fonts = timeline["fps"], Fonts()
    layout, source = Layout(timeline["pip_box"]), Source(video)
    spans = [(round(m["out_start"] * fps), round(m["out_end"] * fps), Bubble(n, m["who"], m["text"], fonts))
             for n, m in enumerate(timeline["lines"])]
    names = [MODEL_NAME.get(m, m) for m in models]
    record = cam = previous = None
    try:
        for k, (seg, game_frame) in enumerate(shown_frames(timeline)):
            if wanted is not None and k > max(wanted):
                break
            record = frames.get(game_frame, record)
            if record is None or not (record.get("cam") or cam):
                raise ValueError(f"frames.jsonl has no positions and camera for game frame {game_frame}")
            cam = record.get("cam") or cam
            cats = cats_on_screen(record, cam, names, fonts.label)
            tag = timeline["segments"][seg]["tag"]
            live = [(start, end, b) for start, end, b in spans if start <= k < end]
            cut = previous is not None and abs(game_frame - previous) > CUT_FRAMES
            placed = layout.step([b for _, _, b in live], cats, badge_box(tag, fonts), cut)
            previous = game_frame
            if wanted is not None and k not in wanted:
                continue
            picture = Image.fromarray(source.get(game_frame - first)).convert("RGBA")
            draw_labels(picture, cats, names, fonts, layout.pip)
            times = {b.key: (start, end) for start, end, b in live}
            for p in placed:
                start, end = times[p.bubble.key]
                scale = POP_FROM + (1 - POP_FROM) * min(1.0, (k - start) / POP_FRAMES)
                draw_bubble(picture, p, scale, min(1.0, (end - k) / FADE_FRAMES))
            if tag:
                draw_badge(picture, tag, fonts)
            yield k, picture.convert("RGB")
    finally:
        source.close()


def write_stills(ap, a, timeline: dict, folder: str, *inputs):
    wanted = {name.strip(): int(float(name) * timeline["fps"] + 1e-9) for name in a.stills.split(",")}
    late = [name for name, k in wanted.items() if not 0 <= k < timeline["frames"]]
    if late:
        ap.error(f"--stills {','.join(late)}: the video is {timeline['duration']:.2f} s long")
    os.makedirs(folder, exist_ok=True)
    for k, picture in pictures(timeline, *inputs, set(wanted.values())):
        for name in (n for n, at in wanted.items() if at == k):
            picture.save(os.path.join(folder, f"still-{name}.png"))
            print("wrote", os.path.join(folder, f"still-{name}.png"))


def main():
    ap = argparse.ArgumentParser(description="edit table -> 1920x1080 video with speech bubbles")
    ap.add_argument("edit")
    ap.add_argument("--out", help="default: next to the edit table, <name>.mp4")
    ap.add_argument("--stills", help="output seconds, e.g. 4,5,15: write only these pictures")
    ap.add_argument("--stills-dir", help="default: the edit table's folder")
    a = ap.parse_args()
    with open(a.edit, encoding="utf-8-sig") as f:
        edit = json.load(f)
    base = os.path.dirname(os.path.abspath(a.edit))
    run = os.path.join(base, edit["run"])
    cfg, models, frames, said, _ = coop_video.load_run(run)
    timeline = plan(edit, said)
    video = os.path.join(run, "video.mp4")
    first = cfg["rec_frame0"] + 1 if cfg.get("rec_frame0") else min(frames)     # as coop_video does
    if a.stills:
        write_stills(ap, a, timeline, a.stills_dir or base, frames, models, video, first)
        return
    out = a.out or os.path.splitext(os.path.abspath(a.edit))[0] + ".mp4"
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(timeline["fps"]), "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", "18", "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
    for _, picture in pictures(timeline, frames, models, video, first):
        enc.stdin.write(picture.tobytes())
    enc.stdin.close()
    if enc.wait():
        sys.exit(f"ffmpeg failed to write {out}")
    with open(os.path.splitext(out)[0] + ".timeline.json", "w", encoding="utf-8") as f:
        json.dump(timeline, f, ensure_ascii=False, indent=2)
    print(f"wrote {out} ({timeline['duration']:.2f} s, {len(timeline['lines'])} lines, "
          f"{len(timeline['dropped'])} dropped)")


if __name__ == "__main__":
    main()
