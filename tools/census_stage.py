"""Census of stages: open each one with 8 players and record what is live, next to the stage script.

usage: census_stage.py W-S [W-S ...] [--frames 60]
writes scratch/census/W-S/: actors.json (the bridge's actor list), shot.png, text.txt (the screen text with
not-yet-described classes named), pairing.txt (live objects vs. script rows: class map, positions), and
scratch/census/census-<W>.html (screenshot + text + pairing for every stage given).

It takes the snapshot shortly after the stage fades in (stages with a timer or enemies may kill idle cats)."""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image                      # noqa: E402
from pikopark.game import Game             # noqa: E402
from pikopark import screen                # noqa: E402
import goto_stage                          # noqa: E402

screen.SHOW_CLASS_NAMES = True


def pairing(g: Game, s, st) -> list[str]:
    """Live objects grouped by class, and the script rows of the stage (8 players), side by side."""
    out = []
    live = defaultdict(list)
    for a in s.objects():
        live[a.cls].append(a)
    placed = defaultdict(list)
    for p in st.placed_for(len(s.players) or 8):
        placed[p.cls].append(p)
    out.append("live classes: " + ", ".join(f"{c} x{len(v)}" for c, v in sorted(live.items())))
    out.append("script classes: " + ", ".join(f"{c} x{len(v)}" for c, v in sorted(placed.items())))
    out.append("")
    for c, v in sorted(live.items()):
        if c == "LinkBlock":
            continue
        out.append(f"[live {c}] " + "; ".join(f"{a.name or '-'} ({a.x:.1f},{a.y:.1f})" for a in sorted(v, key=lambda a: a.x)[:30])
                   + (" ..." if len(v) > 30 else ""))
    out.append("")
    for c, v in sorted(placed.items()):
        out.append(f"[script {c}] " + "; ".join(f"{p.name or '-'} ({p.x:.1f},{p.y:.1f}) {[x for x in p.params][:8]}"
                                                for p in sorted(v, key=lambda p: p.x)[:30])
                   + (" ..." if len(v) > 30 else ""))
    out.append("")
    out.append("players: " + "; ".join(f"{a.cls}/{a.name} ({a.x:.0f},{a.y:.0f}) {a.state}" for a in s.players))
    other = [a for a in s.actors if a.cls != "Player" and a.group == 1]
    if other:
        out.append("other actors in the player group: " + "; ".join(f"{a.cls}/{a.name}" for a in other))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stages", nargs="+")
    ap.add_argument("--frames", type=int, default=60)
    a = ap.parse_args()
    g = Game()
    rows = []
    for ws in a.stages:
        w, s_ = (int(x) for x in ws.split("-"))
        out = os.path.join(ROOT, "scratch", "census", ws)
        os.makedirs(out, exist_ok=True)
        print(ws, goto_stage.goto(g, 8, w, s_), flush=True)
        g.pause(); g.release()
        g.step(a.frames)
        raw = g.b.ok("actors")
        open(os.path.join(out, "actors.json"), "w", encoding="utf-8").write(raw)
        s = g.snap()
        st = g.identify(s)
        g.prev_snap = None
        text = g.describe(s) if st else f"(not identified; seq {s.seq})"
        shot = os.path.join(out, "shot.png")
        g.shot(shot)
        pair = pairing(g, s, st) if st else ["(no stage)"]
        open(os.path.join(out, "text.txt"), "w", encoding="utf-8").write(text)
        open(os.path.join(out, "pairing.txt"), "w", encoding="utf-8").write("\n".join(pair))
        rows.append((ws, st.name if st else "?", shot, text, pair))
        print(f"  {st.name if st else '?'}: {Counter(x.cls for x in s.actors).most_common()}", flush=True)
    # report
    parts = ["<html><head><meta charset='utf-8'><style>body{font-family:sans-serif;margin:16px} pre{font-size:11px;"
             "white-space:pre-wrap} td{vertical-align:top;padding:6px;border-top:1px solid #ccc}</style></head><body>"]
    for ws, name, shot, text, pair in rows:
        buf = io.BytesIO()
        Image.open(shot).convert("RGB").resize((640, 360)).save(buf, "JPEG", quality=85)
        parts.append(f"<h3>{ws} {html.escape(name)}</h3><table><tr><td><img width=640 src='data:image/jpeg;base64,"
                     f"{base64.b64encode(buf.getvalue()).decode()}'></td><td><pre>{html.escape(text)}</pre></td></tr>"
                     f"<tr><td colspan=2><pre>{html.escape(chr(10).join(pair))}</pre></td></tr></table>")
    parts.append("</body></html>")
    world = a.stages[0].split("-")[0]
    path = os.path.join(ROOT, "scratch", "census", f"census-{world}.html")
    open(path, "w", encoding="utf-8").write("\n".join(parts))
    print("report:", path)


if __name__ == "__main__":
    main()
