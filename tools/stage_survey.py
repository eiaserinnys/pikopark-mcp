"""Survey a stage for checking the screen text: walk the camera from the left end to the right end by moving
the cats (memory writes, small hops inside the visible screen), and at every new view save a screenshot
with the state text the agents get. Writes one self-contained HTML report.

usage: stage_survey.py W S [--here] [--hop 200] [--out DIR]
  --here   survey the stage that is on the screen (do not go through the menus)

Cats are dropped from a little above free ground inside the screen (a cat put far off the screen is pulled
back by the game, and one landing in a hole or inside a box can die, which restarts the stage). The survey
stops early if the stage restarts; the report says how far it got."""
from __future__ import annotations

import argparse
import base64
import datetime
import html
import io
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image                           # noqa: E402
from pikopark.game import Game                  # noqa: E402
from pikopark import screen                     # noqa: E402
screen.SHOW_CLASS_NAMES = True                  # name objects not described yet by their class
import goto_stage                               # noqa: E402

VIEW_W = 853.0


class Mover:
    def __init__(self, g: Game):
        self.g = g
        s = g.snap()
        self.st = g.identify(s)
        st = self.st
        self.rows = int(round(720 / st.scale / st.chip))
        self.boxes = [(p.x - p.params[1] / 2, p.y - p.params[2], p.x + p.params[1] / 2, p.y)
                      for p in st.placed_for(8) if p.cls == "PushBox" and len(p.params) >= 3]
        self.pieces = []
        self.rects = [r for r in (g.rect_area(s, st, a) for a in s.objects() if a.cls == "Rect") if r]

    def _surf_col(self, c):
        st = self.st
        for r in range(1, self.rows):
            if st.chip_at(c, r, 8) != 1 and st.chip_at(c, r - 1, 8) == 1:
                return r * st.chip
        return None

    def surface(self, x):
        st = self.st
        a, b = self._surf_col(int((x - 16) // st.chip)), self._surf_col(int((x + 15) // st.chip))
        if a is None or a != b:
            return None
        if any(x + 16 > bx0 - 8 and x - 16 < bx1 + 8 and a > by0 for bx0, by0, bx1, by1 in self.boxes):
            return None
        if any(x + 16 > lx - 8 and x - 16 < lx + 38 and ly < a - 2 for lx, ly in self.pieces):
            return None                       # under a bridge / gate piece standing out of the terrain
        return a

    def _write(self, p, x, y):
        a, xy = int(p.addr, 16), struct.pack('<ff', x, y).hex()
        self.g.b.cmd(f"write {a + 0x44:x} {xy}")
        self.g.b.cmd(f"write {a + 0x100:x} {xy}")

    def _open(self, c0, c1, r0, r1) -> bool:
        st, C = self.st, self.st.chip
        if any(x0 < (c1 + 1) * C and c0 * C < x1 + 16 and y0 < (r1 + 1) * C and r0 * C < y1
               for x0, y0, x1, y1 in self.rects):
            return False
        return all(st.chip_at(c, r, 8) == 1 for c in range(c0, c1 + 1) for r in range(r0, r1 + 1))

    def put(self, i, x, y):
        """Move cat i to (x, y). The physics treats a jump in position as a move along the way, so a wall in
        between stops the cat (it was left at the wall and fell into a hole next to it). So: straight up
        to a row that is open all the way across, across, then down to (x, y)."""
        st, C = self.st, self.st.chip
        ps = self.g.snap().players
        if i >= len(ps):                       # the stage restarted (a cat died)
            return
        p = ps[i]
        cx, cy = p.x, p.y
        lo, hi = int((min(cx, x) - 17) // C), int((max(cx, x) + 16) // C)
        r_cur = int((cy - 1) // C)
        r_dst = int((y - 1) // C)
        for r in range(min(r_cur, r_dst) - 0, 0, -1):          # the highest it needs to go, lowest first
            col_lo, col_hi = int((cx - 16) // C), int((cx + 15) // C)
            if self._open(lo, hi, r, r) and self._open(col_lo, col_hi, r, max(r, r_cur - 1)):
                hy = (r + 1) * C - 2
                self._write(p, cx, hy); self.g.step(1)
                ps = self.g.snap().players
                if i >= len(ps):
                    return
                self._write(ps[i], x, hy); self.g.step(1)
                break
        ps = self.g.snap().players
        if i < len(ps):
            self._write(ps[i], x, y)

    def leap(self, reach=1600) -> bool:
        """No ground ahead on the screen (a hole bridged by falling blocks, a gap): move all eight at once,
        in the same frames, to ground beyond it (up to a row open all the way, across, down). Moving the whole
        group together keeps the camera with them (one cat alone off the screen is pulled back)."""
        st, C = self.st, self.st.chip
        s = self.g.snap()
        front = max(p.x for p in s.players)
        back = min(p.x for p in s.players)
        xs, x = [], front + 20                      # the nearest ground past the gap
        while x < front + reach and self.surface(x) is not None:
            x += 4                                  # (still this side of the gap)
        while len(xs) < len(s.players) and x < front + reach:
            if self.surface(x) is not None and (not xs or x - xs[-1] >= 36):
                xs.append(x)
            x += 4
        if not xs:
            return False
        lo, hi = int((back - 17) // C), int((max(xs) + 16) // C)
        rows = [r for r in range(1, self.rows) if self._open(lo, hi, r, r)]
        if not rows:
            return False
        hy = (rows[0] + 1) * C - 2
        order = sorted(range(len(s.players)), key=lambda i: -s.players[i].x)
        for i in order:                                     # all up
            p = s.players[i]
            self._write(p, p.x, hy)
        self.g.step(1)
        s = self.g.snap()
        for k, i in enumerate(order):                       # all across (stacked over the spots if few)
            self._write(s.players[i], xs[k % len(xs)], hy)
        self.g.step(1)
        s = self.g.snap()
        target = {}
        for k, i in enumerate(order):                       # all down onto the ground
            x = xs[k % len(xs)]
            target[i] = x
            self._write(s.players[i], x, max(self.surface(x) - 3 - 80 - 50 * (k // len(xs)), 50))
        self.g.step(2)
        for i, x in target.items():                          # one left behind (blocked on the way): again
            ps = self.g.snap().players
            if i < len(ps) and abs(ps[i].x - x) > 40:
                self.put(i, x, max(self.surface(x) - 3 - 80, 50))
                self.g.step(2)
        self.g.step(150)
        return bool(self.g.snap().players)

    def place(self, goal_x) -> bool:
        """Drop the cats on free ground inside the screen, as far toward goal_x as the screen allows."""
        s = self.g.snap()
        cam = s.cam[0]
        front = max(p.x for p in s.players)
        self.pieces = [(a.x, a.y) for a in s.objects() if a.cls == "LinkBlock"]

        def spots(hi):
            xs, x = [], hi
            while len(xs) < len(s.players) and x > cam + 60:
                if self.surface(x) is not None and (not xs or xs[-1] - x >= 36):
                    xs.append(x)
                x -= 4
            return xs
        xs = spots(min(cam + VIEW_W - 60, goal_x))
        if not xs or xs[0] < front + 20:             # nothing ahead within the hop: anything ahead on the screen
            xs = spots(cam + VIEW_W - 24) or xs
        if not xs:
            return False
        # front cats to the front spots; with fewer spots than cats they stack (dropped one above another)
        order = sorted(range(len(s.players)), key=lambda i: -s.players[i].x)
        for k, i in enumerate(order):
            x = xs[k % len(xs)]
            layer = k // len(xs)
            self.put(i, x, max(self.surface(x) - 3 - 80 - 50 * layer, 50))
            if layer:
                self.g.step(25)                  # let the one below land first
        self.g.step(150)
        return bool(self.g.snap().players)


def snapshot(g: Game, tag: str, out: str) -> dict:
    s = g.snap()
    path = os.path.join(out, f"{tag}.png")
    g.shot(path)
    return {"tag": tag, "png": path, "text": g.describe(s), "cam": s.cam}


def img_b64(path, size=None, fmt="JPEG"):
    im = Image.open(path).convert("RGB")
    if size:
        im = im.resize(size)
    buf = io.BytesIO()
    im.save(buf, fmt, quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def stage_map(st, path):
    """The whole stage from its script data (terrain + placements), for orientation."""
    from PIL import ImageDraw
    s, C = 0.5, st.chip
    W, H = int(st.width * C * s), int(st.height * C * s)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for c in range(st.width):
        for r in range(st.height):
            if st.chip_at(c, r, 8) != 1:
                d.rectangle([c * C * s, r * C * s, (c + 1) * C * s - 1, (r + 1) * C * s - 1], fill=(255, 136, 77))
        if c % 5 == 0:
            d.text((c * C * s + 2, 2), str(c), fill="gray")
    for p in st.placed_for(8):
        if p.cls == "Player":
            continue
        x, y = p.x * s, p.y * s
        d.rectangle([x - 3, y - 3, x + 3, y + 3], outline="blue")
        d.text((x + 4, y - 12), p.cls, fill="blue")
    im.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("world", type=int)
    ap.add_argument("stage", type=int)
    ap.add_argument("--here", action="store_true")
    ap.add_argument("--hop", type=float, default=200)
    ap.add_argument("--out")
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
    out = a.out or os.path.join(ROOT, "scratch", "survey", f"{a.world}-{a.stage}")
    os.makedirs(out, exist_ok=True)
    if g.identify(g.snap()) is None:
        sys.exit(f"not in a known stage (screen: {g.snap().seq})")
    mv = Mover(g)
    st = mv.st
    stage_map(st, os.path.join(out, "map.png"))
    shots = [snapshot(g, "00-start", out)]
    end_x = st.width * st.chip
    last_cam = g.snap().cam[0]
    note = "reached the right end"
    k = 1
    for _ in range(200):
        s = g.snap()
        if s.cam[0] + VIEW_W >= end_x - 4:
            break
        before = s.cam[0]
        front = max(p.x for p in s.players)
        moved = mv.place(front + a.hop)
        if moved and g.snap().cam[0] - before < 20:     # hardly any progress: no ground ahead on the screen
            moved = mv.leap()
        if not moved or not g.snap().players:
            note = f"stopped at camera x {s.cam[0]:.0f}: " + ("the stage restarted" if not g.snap().players
                                                           else "no free ground to move the cats to")
            break
        cam = g.snap().cam[0]
        if cam - before < 2:              # the camera did not move: nothing more to see this way
            note = f"stopped at camera x {cam:.0f}: the camera does not follow any further"
            break
        if cam - last_cam >= 400:
            shots.append(snapshot(g, f"{k:02d}-x{int(cam)}", out)); k += 1
            last_cam = cam
    if g.snap().players and g.snap().cam[0] - last_cam >= 50:
        shots.append(snapshot(g, f"{k:02d}-end", out))
    # report
    title = f"{a.world}-{a.stage} {st.name}"
    parts = [f"<html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
             "<style>body{font-family:sans-serif;margin:16px} pre{font-size:12px;white-space:pre-wrap;margin:0}"
             " td{vertical-align:top;padding:6px;border-top:1px solid #ccc} img{max-width:100%}</style></head><body>",
             f"<h2>{html.escape(title)}</h2><p>{datetime.datetime.now():%Y-%m-%d %H:%M} · {html.escape(note)}</p>",
             f"<h3>stage data (whole stage)</h3><img src='data:image/png;base64,{img_b64(os.path.join(out, 'map.png'), fmt='PNG')}'>",
             "<h3>screen and the text the agents get</h3><table>"]
    for sh in shots:
        parts.append(f"<tr><td style='width:660px'><b>{sh['tag']}</b><br>"
                     f"<img width=640 src='data:image/jpeg;base64,{img_b64(sh['png'], (640, 360))}'></td>"
                     f"<td><pre>{html.escape(sh['text'])}</pre></td></tr>")
    parts.append("</table></body></html>")
    report = os.path.join(out, f"survey-{a.world}-{a.stage}.html")
    open(report, "w", encoding="utf-8").write("\n".join(parts))
    print(note)
    print("report:", report)


if __name__ == "__main__":
    main()
