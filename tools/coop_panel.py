"""The players' panel drawn over a multi-agent game: game time at the top left, then one row per cat down
the left side (colour name, model, running / thinking), and the cat's latest words in a bubble right of its
row. Used by the video tool (tools/coop_video.py) and the live overlay window (tools/coop_overlay.py).

Coordinates are for a 1280 x 720 picture; draw_panel(..., scale) scales them."""
from __future__ import annotations

from dataclasses import dataclass

from PIL import ImageDraw, ImageFont

FILL = [(127, 191, 255), (255, 140, 140), (255, 255, 140), (168, 255, 168),
        (255, 183, 130), (255, 168, 255), (207, 159, 255), (224, 224, 224)]
DARK = [(35, 95, 170), (170, 45, 45), (135, 115, 0), (40, 125, 40),
        (175, 90, 25), (165, 45, 160), (95, 55, 175), (85, 85, 85)]
LIGHT = [tuple(int(c + (255 - c) * 0.55) for c in col) for col in FILL]
NICKS = ["파랑이", "빨강이", "노랑이", "초록이", "주황이", "분홍이", "보라", "하양이"]
MODEL_NAME = {"fable": "Fable", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "astra": "Astra",
              "sol": "Sol", "terra": "Terra", "carbon": "Carbon", "neon": "Neon"}
FONT_PATH = r"C:\Windows\Fonts\malgun.ttf"
FONT_BOLD = r"C:\Windows\Fonts\malgunbd.ttf"

TOP = 44                 # first row
ROW_H = 82               # 8 rows: 44 .. 700
BOX_W, BOX_H = 132, 70
BUBBLE_X = 12 + BOX_W + 8
BUBBLE_W = 430           # max text width
BUBBLE_LINES = 2


@dataclass
class Row:
    n: int                   # 1..8
    model: str               # "opus" ...
    state: str = ""          # e.g. "실행 중", "생각 중 12초", "생각 12초"
    thinking: bool = False   # draw the state as thinking
    said: str | None = None  # the latest words, shown in the bubble
    alpha: float = 1.0       # bubble opacity (fading in / out)


class Fonts:
    def __init__(self, scale: float = 1.0):
        s = scale
        self.time = ImageFont.truetype(FONT_BOLD, int(24 * s))
        self.name = ImageFont.truetype(FONT_BOLD, int(17 * s))
        self.small = ImageFont.truetype(FONT_PATH, int(14 * s))
        self.text = ImageFont.truetype(FONT_PATH, int(19 * s))


def wrap(text: str, font, width: float, max_lines: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if font.getlength(cur + ch) > width and cur:
            lines.append(cur)
            cur = ch.lstrip()
        else:
            cur += ch
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:                     # keep it short: cut with an ellipsis
        lines = lines[:max_lines]
        last = lines[-1]
        while last and font.getlength(last + "…") > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def game_time(frames: int) -> str:
    s = frames / 60
    return f"{int(s // 60)}:{s % 60:04.1f}"


def draw_panel(d: ImageDraw.ImageDraw, fonts: Fonts, frames: int | None, rows: list[Row], scale: float = 1.0):
    s = scale
    if frames is not None:
        d.text((12 * s, 8 * s), game_time(frames), font=fonts.time, fill=(40, 40, 40), stroke_width=int(3 * s),
               stroke_fill=(255, 255, 255))
    for r in rows:
        i = r.n - 1
        x0, y0 = 12 * s, (TOP + ROW_H * i) * s
        d.rounded_rectangle([x0, y0, x0 + BOX_W * s, y0 + BOX_H * s], radius=int(9 * s), fill=LIGHT[i] + (235,),
                            outline=DARK[i] + (255,), width=max(1, int(3 * s)))
        d.text((x0 + 9 * s, y0 + 4 * s), NICKS[i], font=fonts.name, fill=DARK[i] + (255,))
        d.text((x0 + 9 * s, y0 + 26 * s), MODEL_NAME.get(r.model, r.model), font=fonts.small, fill=(60, 60, 60, 255))
        if r.state:
            col = (200, 90, 0, 255) if r.thinking else (40, 130, 60, 255)
            d.text((x0 + 9 * s, y0 + 46 * s), ("… " if r.thinking else "▶ ") + r.state, font=fonts.small, fill=col)
        if r.said and r.alpha > 0:
            a = r.alpha
            lines = wrap(r.said, fonts.text, BUBBLE_W * s, BUBBLE_LINES)
            tw = max(fonts.text.getlength(l) for l in lines)
            bx, by = BUBBLE_X * s, y0 + 4 * s
            bw, bh = tw + 22 * s, (27 * len(lines) + 10) * s
            by = y0 + (BOX_H * s - bh) / 2
            d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=int(9 * s), fill=LIGHT[i] + (int(240 * a),),
                                outline=DARK[i] + (int(255 * a),), width=max(1, int(3 * s)))
            d.polygon([(bx + 1 * s, by + bh / 2 - 7 * s), (bx - 8 * s, by + bh / 2), (bx + 1 * s, by + bh / 2 + 7 * s)],
                      fill=DARK[i] + (int(255 * a),))
            for k, line in enumerate(lines):
                d.text((bx + 11 * s, by + (4 + 27 * k) * s), line, font=fonts.text, fill=DARK[i] + (int(255 * a),))
