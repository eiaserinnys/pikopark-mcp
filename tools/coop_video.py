"""Overlay a multi-agent run's recording: a speech bubble over each cat that speaks, its model under each cat.

usage: coop_video.py RUN_DIR [--video video.mp4] [--first-frame F] [--start S] [--end S] [--out out.mp4] [--stats]
                            [--vertical [--title T]]

Inputs from RUN_DIR (agent/run_coop.py): config.json (models), events.jsonl (who said what on which frame),
frames.jsonl (cat positions every frame). The camera position is taken from frames.jsonl when it is there
("cam"); runs without it get it back from the video: each cat is found by its body colour and compared with
its position in the game.

Bubbles: placed over the speaker's head, kept on the screen, pushed away from other bubbles and other cats
(at most MAX_SHIFT px); past that they may overlap (older ones behind). Their position eases toward the
target every frame so they do not jump. --stats prints how far and how fast bubbles moved.

--vertical writes 1080x1920 for shorts: title, stage and a colour legend of the players on top, the game with
its labels in the middle, and the latest words as a chat below it instead of bubbles."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from coop_panel import NICKS          # noqa: E402


def find_ffmpeg() -> str:
    """PIKOPARK_FFMPEG, else the repository's bin/ffmpeg.exe, else ffmpeg on the PATH."""
    local = os.path.join(ROOT, "bin", "ffmpeg.exe")
    return (os.environ.get("PIKOPARK_FFMPEG") or (local if os.path.isfile(local) else None)
            or shutil.which("ffmpeg") or local)


FFMPEG = find_ffmpeg()
W, H, SCALE = 1280, 720, 1.5
FPS = 60
VERTICAL_W, VERTICAL_H = 1080, 1920
GAME_Y, GAME_H = 656, 608
CHAT_X, CHAT_Y, CHAT_W = 40, GAME_Y + GAME_H + 28, 1000
CHAT_LINE_H, CHAT_GAP = 46, 14
CHAT_SECONDS, CHAT_MAX = 20, 4
LEGEND_Y, LEGEND_ROW_H, LEGEND_MARK = 490, 80, 36
STAGE_TEXT = re.compile(r'(?:stage|now): world (\d+) ".*" stage (\d+)')
FILL = [(127, 191, 255), (255, 140, 140), (255, 255, 140), (168, 255, 168),
        (255, 183, 130), (255, 168, 255), (207, 159, 255), (224, 224, 224)]
OUTLINE = [(70, 120, 190), (200, 80, 80), (190, 180, 60), (90, 170, 90),
           (200, 130, 80), (200, 100, 200), (140, 100, 200), (150, 150, 150)]
# bubble colours per cat: a dark shade for the border and the words, the body colour paled for the inside
DARK = [(35, 95, 170), (170, 45, 45), (135, 115, 0), (40, 125, 40),
        (175, 90, 25), (165, 45, 160), (95, 55, 175), (85, 85, 85)]
LIGHT = [tuple(int(c + (255 - c) * 0.55) for c in col) for col in FILL]
MODEL_NAME = {"fable": "Fable", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "astra": "Astra",
              "sol": "Sol", "terra": "Terra", "carbon": "Carbon", "neon": "Neon"}
CAT_HALF_W, CAT_H = 20.5 * SCALE, 47 * SCALE        # drawn cat, in screen px
SHOW_MIN, SHOW_PER_CHAR = 150, 5                    # frames a bubble stays: 2.5 s + 5 frames per character
FADE = 8
MAX_SHIFT = 140                                     # px a bubble may be pushed from its place
EASE = 0.07                                         # share of the way to the target per frame
MAX_SPEED = 6.0                                     # px a bubble moves per frame at most (readable while it moves)
DETACH_DIST = 160.0                                 # px: a speaker this far from its bubble is not followed any more
                                                    # (the bubble stays where it is; it follows again once close)
BUBBLE_W = 300                                      # max text width (px)
FONT_PATH = r"C:\Windows\Fonts\malgun.ttf"
FONT_BOLD = r"C:\Windows\Fonts\malgunbd.ttf"


# ---------- inputs ----------
def load_run(run: str):
    cfg = json.load(open(os.path.join(run, "config.json"), encoding="utf-8"))
    models = [cfg["models"][f"P{i}"] for i in range(1, 9)]
    frames = {}
    for line in open(os.path.join(run, "frames.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        frames[d["f"]] = d
    said, stages = [], []
    for line in open(os.path.join(run, "events.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        if d.get("kind") == "event" and d.get("said"):
            said.append({"frame": d["frame"], "who": d["speaker"], "text": d["said"]})
        elif d.get("kind") in ("start", "stage"):
            m = STAGE_TEXT.search(d["text"])
            if m:
                stages.append((d["frame"], f"{m[1]}-{m[2]}"))
    return cfg, models, frames, said, stages


def video_frames(path: str, start_s: float = 0.0, end_s: float | None = None):
    args = [FFMPEG, "-v", "error", "-ss", str(start_s), "-i", path]
    if end_s is not None:
        args += ["-t", str(end_s - start_s)]
    args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE)
    n = W * H * 3
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    p.wait()


# ---------- camera from the picture ----------
def find_cats(img: np.ndarray) -> list:
    """Screen centre x and bottom y (px) of each cat's body colour, or None."""
    small = img[::2, ::2].astype(np.int16)
    out = []
    for col in FILL:
        m = (np.abs(small - np.array(col, np.int16)).max(axis=2) <= 14)
        ys, xs = np.nonzero(m)
        if len(xs) < 40:
            out.append(None); continue
        cx = float(np.median(xs)) * 2
        if np.percentile(xs, 95) - np.percentile(xs, 5) > 40:   # spread out: two things of that colour
            out.append(None); continue
        out.append((cx, float(ys.max()) * 2))
    return out


def estimate_cams(video: str, frames: dict, first: int, count: int | None = None):
    """Camera x (and y) for each video frame, from where the cats are drawn. Also checks which game frame
    the first video frame shows (first-1 .. first+1)."""
    seen = []
    for k, img in enumerate(video_frames(video)):
        if count and k >= count:
            break
        seen.append(find_cats(img))
    best = None
    for off in (-1, 0, 1):
        cams, spread = [], []
        for k, cats in enumerate(seen):
            d = frames.get(first + off + k)
            xs = []
            if d:
                for i, c in enumerate(cats):
                    if c and d["p"][i][2] != "clear":
                        xs.append(d["p"][i][0] - c[0] / SCALE)
            if len(xs) >= 2:
                cams.append(float(np.median(xs))); spread.append(float(np.std(xs)))
            else:
                cams.append(None)
        score = float(np.median(spread)) if spread else 1e9
        if best is None or score < best[0]:
            best = (score, off, cams)
    score, off, cams = best
    # fill gaps, smooth single-frame outliers
    known = [i for i, c in enumerate(cams) if c is not None]
    for i in range(len(cams)):
        if cams[i] is None and known:
            j = min(known, key=lambda k: abs(k - i)); cams[i] = cams[j]
    return first + off, cams, score


# ---------- bubbles ----------
def load_font(windows_path: str, size: int):
    for path in (os.environ.get("PIKOPARK_FONT"), windows_path):
        if path and os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


class Fonts:
    def __init__(self):
        self.text = load_font(FONT_PATH, 21)
        self.label = load_font(FONT_BOLD, 15)


def wrap(text: str, font, width: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if font.getlength(cur + ch) > width and cur:
            lines.append(cur); cur = ch.lstrip() if ch == " " else ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


class Bubble:
    def __init__(self, who: int, text: str, frame: int, fonts: Fonts, order: int):
        self.who, self.text, self.frame, self.order = who, text, frame, order
        self.until = frame + SHOW_MIN + SHOW_PER_CHAR * len(text)
        self.lines = wrap(text, fonts.text, BUBBLE_W)
        lh = 26
        self.w = int(max(fonts.text.getlength(l) for l in self.lines)) + 24
        self.h = lh * len(self.lines) + 14
        self.world = None        # the place over the speaker's head it hangs from (world units): starts where the
                                 # speaker spoke, follows it slowly, stays put when the speaker is far away
        self.anchor = None       # that place on the screen this frame
        self.off = None          # how far other bubbles / cats push it (eased)
        self.pos = None          # top-left on the screen
        self.shift_log = []

    def alpha(self, f: int) -> float:
        a = min(1.0, (f - self.frame + 1) / FADE, (self.until - f) / FADE)
        return max(0.0, a)


def overlap(a, b) -> float:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def layout(bubbles: list[Bubble], cats: list):
    """Each bubble stays over the place its speaker was when it spoke (b.anchor, on the screen this frame).
    Only the push from other bubbles and other cats moves it (at most MAX_SHIFT, eased); it is kept inside
    the screen."""
    targets = {}
    home = {}
    for b in bubbles:
        ax, ay = b.anchor
        hx, hy = ax - b.w / 2, ay - 8 - b.h
        home[id(b)] = (hx, hy)
        targets[id(b)] = [hx, hy]
    for _ in range(30):
        moved = False
        for b in bubbles:
            t = targets[id(b)]
            r = (t[0], t[1], t[0] + b.w, t[1] + b.h)
            dx = dy = 0.0
            for o in bubbles:                       # newer bubbles push older ones more than the reverse
                if o is b:
                    continue
                to = targets[id(o)]
                ro = (to[0], to[1], to[0] + o.w, to[1] + o.h)
                if overlap(r, ro) > 0:
                    cx, cy = (r[0] + r[2]) / 2 - (ro[0] + ro[2]) / 2, (r[1] + r[3]) / 2 - (ro[1] + ro[3]) / 2
                    k = 0.35 if o.order > b.order else 0.15
                    ox = (min(r[2], ro[2]) - max(r[0], ro[0])); oy = (min(r[3], ro[3]) - max(r[1], ro[1]))
                    if ox < oy:
                        dx += math.copysign(ox * k + 1, cx or 1)
                    else:
                        dy += math.copysign(oy * k + 1, cy or -1)
            for i, c in enumerate(cats):               # other cats' bodies
                if c is None or i + 1 == b.who:
                    continue
                rc = (c[0] - CAT_HALF_W, c[1] - CAT_H, c[0] + CAT_HALF_W, c[1])
                if overlap(r, rc) > 0:
                    dy -= (r[3] - rc[1]) * 0.3 + 1
            if dx or dy:
                hx, hy = home[id(b)]
                nx, ny = t[0] + dx, t[1] + dy
                d = math.hypot(nx - hx, ny - hy)
                if d > MAX_SHIFT:                       # too far: stay at the limit and let it overlap
                    nx, ny = hx + (nx - hx) * MAX_SHIFT / d, hy + (ny - hy) * MAX_SHIFT / d
                if abs(nx - t[0]) > 0.3 or abs(ny - t[1]) > 0.3:
                    moved = True
                t[0], t[1] = nx, ny
            # inside the screen
            t[0] = min(max(t[0], 4), W - b.w - 4)
            t[1] = min(max(t[1], 4), H - b.h - 4)
        if not moved:
            break
    for b in bubbles:
        tx, ty = targets[id(b)]
        hx, hy = home[id(b)]
        want = (tx - hx, ty - hy)                    # the push it should have
        if b.off is None:
            b.off = list(want)
        else:                                        # pushed slowly; the camera moves it with the scene
            dx, dy = (want[0] - b.off[0]) * EASE, (want[1] - b.off[1]) * EASE
            d = math.hypot(dx, dy)
            if d > MAX_SPEED:
                dx, dy = dx * MAX_SPEED / d, dy * MAX_SPEED / d
            b.off[0] += dx
            b.off[1] += dy
        b.pos = [min(max(hx + b.off[0], 4), W - b.w - 4), min(max(hy + b.off[1], 4), H - b.h - 4)]
        b.shift_log.append((math.hypot(b.pos[0] - hx, b.pos[1] - hy), b.pos[0], b.pos[1]))


def draw_bubble(d: ImageDraw.ImageDraw, b: Bubble, anchor, fonts: Fonts, a: float):
    """No tail: the speaker is told by the colour (the cat's own colour, paled inside, dark border and words)."""
    x, y = b.pos
    dark = DARK[b.who - 1]
    edge = dark + (int(255 * a),)
    fill = LIGHT[b.who - 1] + (int(245 * a),)
    d.rounded_rectangle([x, y, x + b.w, y + b.h], radius=10, fill=fill, outline=edge, width=3)
    for k, line in enumerate(b.lines):
        d.text((x + 12, y + 6 + 26 * k), line, font=fonts.text, fill=dark + (int(255 * a),))


def draw_label(d: ImageDraw.ImageDraw, text: str, cx: float, bottom: float, who: int, fonts: Fonts):
    w = fonts.label.getlength(text)
    x, y = cx - w / 2, bottom + 3
    if y > H - 18:
        y = H - 18
    d.text((x, y), text, font=fonts.label, fill=(255, 255, 255), stroke_width=3, stroke_fill=OUTLINE[who - 1])


class VerticalFonts:
    def __init__(self):
        self.title = load_font(FONT_BOLD, 120)
        self.stage = load_font(FONT_BOLD, 72)
        self.legend = load_font(FONT_BOLD, 40)
        self.chat = load_font(FONT_PATH, 34)


class ChatEntry(NamedTuple):
    who: int
    name: str
    text: str


def stage_at(stages: list, frame: int) -> str:
    return next((label for since, label in reversed(stages) if since <= frame), "")


def chat_entries(said: list, models: list, frame: int) -> list[ChatEntry]:
    recent = sorted((m for m in said if 0 <= frame - m["frame"] <= CHAT_SECONDS * FPS), key=lambda m: m["frame"])
    return [ChatEntry(m["who"], MODEL_NAME.get(models[m["who"] - 1], models[m["who"] - 1]),
                      " ".join(m["text"].split()).removeprefix(NICKS[m["who"] - 1] + ": "))
            for m in recent[-CHAT_MAX:]]


def draw_chat(d: ImageDraw.ImageDraw, chat: list[ChatEntry], font):
    blocks = [(e, wrap(f"{e.name}: {e.text}", font, CHAT_W)) for e in chat]
    while sum(len(lines) * CHAT_LINE_H + CHAT_GAP for _, lines in blocks) > VERTICAL_H - CHAT_Y:
        blocks.pop(0)
    y = CHAT_Y
    for e, lines in blocks:
        for k, line in enumerate(lines):
            x = CHAT_X
            if k == 0:
                d.text((x, y), e.name, font=font, fill=FILL[e.who - 1])
                x += font.getlength(e.name)
                line = line[len(e.name):]
            d.text((x, y), line, font=font, fill=(255, 255, 255))
            y += CHAT_LINE_H
        y += CHAT_GAP


def draw_legend(d: ImageDraw.ImageDraw, models: list, font):
    for i, model in enumerate(models):
        x = i % 4 * VERTICAL_W // 4 + 45
        y = LEGEND_Y + i // 4 * LEGEND_ROW_H
        d.rectangle([x, y - LEGEND_MARK // 2, x + LEGEND_MARK, y + LEGEND_MARK // 2],
                    fill=FILL[i], outline=OUTLINE[i], width=4)
        d.text((x + LEGEND_MARK + 14, y), MODEL_NAME.get(model, model), font=font, fill=FILL[i], anchor="lm")


def compose_vertical(game: Image.Image, stage: str, title: str, models: list, chat: list[ChatEntry],
                     fonts: VerticalFonts) -> Image.Image:
    out = Image.new("RGB", (VERTICAL_W, VERTICAL_H))
    out.paste(game.resize((VERTICAL_W, GAME_H), Image.LANCZOS), (0, GAME_Y))
    d = ImageDraw.Draw(out)
    d.text((VERTICAL_W / 2, 230), title, font=fonts.title, fill=(255, 255, 255), anchor="mm")
    d.text((VERTICAL_W / 2, 360), stage, font=fonts.stage, fill=(200, 200, 200), anchor="mm")
    draw_legend(d, models, fonts.legend)
    draw_chat(d, chat, fonts.chat)
    return out


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--video", default="video.mp4")
    ap.add_argument("--first-frame", type=int, help="game frame shown by the video's first frame")
    ap.add_argument("--start", type=float, default=0.0, help="seconds into the video")
    ap.add_argument("--end", type=float)
    ap.add_argument("--out")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--vertical", action="store_true", help="1080x1920 for shorts")
    ap.add_argument("--title", default="PICO PARK", help="title above the game (with --vertical)")
    a = ap.parse_args()
    run = a.run
    cfg, models, frames, said, stages = load_run(run)
    video = os.path.join(run, a.video)
    # the recording starts with the frame after rec_frame0 (checked on the first coop run)
    first = a.first_frame if a.first_frame is not None else (cfg["rec_frame0"] + 1 if cfg.get("rec_frame0") else min(frames))
    has_cam = any(d.get("cam") for d in frames.values())
    if has_cam:
        cams = None
    else:
        first, cams, score = estimate_cams(video, frames, first)
        print(f"camera from the picture: first video frame = game frame {first} (cat spread {score:.2f} units)")
    fonts = Fonts()
    vertical_fonts = VerticalFonts() if a.vertical else None
    suffix = "-vertical.mp4" if a.vertical else "-overlay.mp4"
    out = a.out or os.path.join(run, os.path.splitext(a.video)[0] + suffix)
    size = f"{VERTICAL_W}x{VERTICAL_H}" if a.vertical else f"{W}x{H}"
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size,
                            "-r", "60", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                            "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)

    def write(im: Image.Image, f: int):
        if a.vertical:
            chat = chat_entries(said, models, f)
            im = compose_vertical(im, stage_at(stages, f), a.title, models, chat, vertical_fonts)
        enc.stdin.write(im.tobytes())

    k0 = int(round(a.start * 60))
    bubbles: list[Bubble] = []
    done: list[Bubble] = []
    pending = [] if a.vertical else sorted(said, key=lambda m: m["frame"])
    order = 0
    last_cam = (0.0, 0.0)
    for k, img in enumerate(video_frames(video, a.start, a.end), start=k0):
        f = first + k
        d = frames.get(f)
        if d is None:
            write(Image.fromarray(img), f); continue
        if cams:
            camx, camy = (cams[k] if k < len(cams) else cams[-1]), 0.0
        elif d.get("cam"):
            camx, camy = d["cam"]
            last_cam = (camx, camy)
        else:
            camx, camy = last_cam
        anchors, cats = {}, []
        for i, (x, y, st) in enumerate(d["p"]):
            sx, sy = (x - camx) * SCALE, (y - 1 - camy) * SCALE
            vis = st != "clear" and -40 < sx < W + 40 and 0 < sy < H + 80
            cats.append((sx, sy) if vis else None)
            anchors[i + 1] = (min(max(sx, 10), W - 10), min(max(sy - CAT_H, 10), H - 10))
        while pending and pending[0]["frame"] <= f:
            m = pending.pop(0)
            for b in bubbles:                         # a new line replaces the speaker's old one
                if b.who == m["who"]:
                    b.until = min(b.until, f + FADE)
            order += 1
            nb = Bubble(m["who"], m["text"], m["frame"], fonts, order)
            wx, wy, _ = d["p"][m["who"] - 1]
            nb.world = (wx, wy - 1 - CAT_H / SCALE)       # over the speaker's head, where it is now
            bubbles.append(nb)
        live = [b for b in bubbles if b.alpha(f) > 0]
        for b in bubbles:
            if b not in live and b.until < f:
                done.append(b)
        bubbles = [b for b in bubbles if b.until >= f]
        for b in live:
            # follow the speaker's head slowly; when it is far away (it fell, ran off), stay where it is
            sx, sy, _ = d["p"][b.who - 1]
            hx, hy = sx, sy - 1 - CAT_H / SCALE
            gap = math.hypot(hx - b.world[0], hy - b.world[1]) * SCALE
            if gap <= DETACH_DIST:
                step_x, step_y = (hx - b.world[0]) * EASE, (hy - b.world[1]) * EASE
                step = math.hypot(step_x, step_y) * SCALE
                if step > MAX_SPEED:
                    step_x, step_y = step_x * MAX_SPEED / step, step_y * MAX_SPEED / step
                b.world = (b.world[0] + step_x, b.world[1] + step_y)
            b.anchor = ((b.world[0] - camx) * SCALE, (b.world[1] - camy) * SCALE)
        if live:
            layout(live, cats)
        im = Image.fromarray(img).convert("RGBA")
        over = Image.new("RGBA", im.size, (0, 0, 0, 0))
        dr = ImageDraw.Draw(over)
        for i, c in enumerate(cats):
            if c:
                draw_label(dr, MODEL_NAME.get(models[i], models[i]), c[0], c[1], i + 1, fonts)
        for b in sorted(live, key=lambda b: b.order):     # older behind newer
            draw_bubble(dr, b, b.anchor, fonts, b.alpha(f))
        im = Image.alpha_composite(im, over).convert("RGB")
        write(im, f)
    enc.stdin.close(); enc.wait()
    print("wrote", out)
    if a.stats:
        allb = done + bubbles
        shifts = [s for b in allb for s, _, _ in b.shift_log]
        speeds = [math.hypot(b.shift_log[i][1] - b.shift_log[i - 1][1], b.shift_log[i][2] - b.shift_log[i - 1][2])
                  for b in allb for i in range(1, len(b.shift_log))]
        if shifts:
            print(f"bubbles: {len(allb)}; shift from home px: median {np.median(shifts):.0f}, "
                  f"90% {np.percentile(shifts, 90):.0f}, max {max(shifts):.0f}; at the limit "
                  f"{100 * sum(s >= MAX_SHIFT - 1 for s in shifts) / len(shifts):.0f}% of bubble-frames")
            print(f"motion px/frame: median {np.median(speeds):.1f}, 90% {np.percentile(speeds, 90):.1f}, "
                  f"max {max(speeds):.1f}")


if __name__ == "__main__":
    main()
