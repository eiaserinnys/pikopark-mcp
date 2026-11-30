"""Live overlay for a multi-agent game: a see-through, click-through window over the game window showing the
game time and the players' panel (tools/coop_panel.py): colour name, model, running / thinking, latest words.

usage: coop_overlay.py [RUN_DIR]     (default: the latest run, agent/logs/coop-latest.txt)

It only reads the run's logs (config.json, events.jsonl, frames.jsonl), so it can be started or closed at any
time while the run goes on. Close it with Ctrl+C in its console or by ending the process."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime
import json
import os
import sys
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coop_panel import Fonts, Row, draw_panel          # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = (255, 0, 254)                     # the see-through colour
KEY_HEX = "#ff00fe"
SAID_SECONDS = 12                       # how long a line stays in its bubble (wall clock; the game often waits)
GAME_TITLE = "PICO PARK"

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)      # pixel coordinates that match the game window
except (AttributeError, OSError):
    pass


def game_rect(own=None):
    """Screen rectangle of the game window's client area, or None (no game window, minimized, or another
    window in front: the overlay is shown only while the game is the active window)."""
    hwnd = user32.FindWindowW(None, GAME_TITLE)
    if not hwnd or user32.IsIconic(hwnd):
        return None
    if user32.GetForegroundWindow() not in (hwnd, own):
        return None
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, r.right - r.left, r.bottom - r.top


class RunState:
    """What the logs say so far, read a bit more each tick."""
    def __init__(self, run: str):
        self.run = run
        cfg = json.load(open(os.path.join(run, "config.json"), encoding="utf-8"))
        self.models = [cfg["models"][f"P{i}"] for i in range(1, 9)]
        self.start_frame = cfg.get("start_frame")
        self.ev_pos = 0
        self.thinking_since: dict[int, datetime.datetime] = {}   # got a result, no new program yet
        self.said: dict[int, tuple[str, float]] = {}             # latest words, wall time (epoch)
        self.frames = 0
        self.stopped = ""

    def update(self):
        path = os.path.join(self.run, "events.jsonl")
        with open(path, encoding="utf-8") as f:
            f.seek(self.ev_pos)
            while True:
                line = f.readline()
                if not line or not line.endswith("\n"):
                    break
                self.ev_pos = f.tell()
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                k, p = e.get("kind"), e.get("player")
                wall = datetime.datetime.fromisoformat(e["wall"])
                if k == "result" and p:
                    self.thinking_since[p] = wall
                elif k in ("submit", "compile", "idle") and p:
                    self.thinking_since.pop(p, None)
                elif k == "event" and e.get("said"):
                    self.said[e["speaker"]] = (e["said"], wall.timestamp())
                elif k == "stop":
                    self.stopped = e.get("reason", "stopped")
        self.frames = self._frames_run()

    def _frames_run(self) -> int:
        path = os.path.join(self.run, "frames.jsonl")
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 4096))
                lines = f.read().splitlines()
            for raw in reversed(lines):
                try:
                    last = json.loads(raw)["f"]
                    return max(0, last - (self.start_frame or last))
                except (ValueError, KeyError):
                    continue
        except OSError:
            pass
        return self.frames

    def rows(self) -> list[Row]:
        now = time.time()
        out = []
        for n in range(1, 9):
            r = Row(n, self.models[n - 1])
            if n in self.thinking_since:
                secs = (datetime.datetime.now() - self.thinking_since[n]).total_seconds()
                r.state, r.thinking = f"생각 중 {secs:.0f}초", True
            else:
                r.state = "실행 중"
            if n in self.said:
                text, t = self.said[n]
                age = now - t
                if age < SAID_SECONDS:
                    r.said, r.alpha = text, min(1.0, (SAID_SECONDS - age) / 1.0)
            out.append(r)
        return out


LATEST = os.path.join(ROOT, "agent", "logs", "coop-latest.txt")


def latest_run() -> str:
    return open(LATEST, encoding="utf-8").read().strip()


def main():
    # one overlay at a time (an old one left running kept showing a finished run's states)
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW(None, False, "pikopark_coop_overlay")
    if kernel32.GetLastError() == 183:                  # ERROR_ALREADY_EXISTS
        print("an overlay is already running")
        return
    follow = len(sys.argv) <= 1                         # no run given: follow the newest run as runs change
    run = sys.argv[1] if not follow else latest_run()
    state = {"st": RunState(run), "run": run, "checked": time.time()}
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.config(bg=KEY_HEX)
    root.attributes("-transparentcolor", KEY_HEX)
    label = tk.Label(root, bg=KEY_HEX, bd=0)
    label.pack()
    root.update_idletasks()
    hwnd = user32.GetParent(root.winfo_id())
    GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = -20, 0x80000, 0x20, 0x80
    WS_EX_NOACTIVATE = 0x08000000           # showing it never takes the focus away from the game
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                          style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
    cache = {"size": None, "fonts": None, "photo": None}

    def tick():
        if follow and time.time() - state["checked"] > 2:
            state["checked"] = time.time()
            try:
                run_now = latest_run()
                if run_now != state["run"] and os.path.exists(os.path.join(run_now, "config.json")):
                    state["st"], state["run"] = RunState(run_now), run_now
            except (OSError, ValueError, KeyError):
                pass
        st = state["st"]
        try:
            st.update()
        except OSError:
            pass
        rect = game_rect(hwnd)
        if rect is None:
            if root.state() != "withdrawn":
                root.withdraw()
        else:
            x, y, w, h = rect
            if root.state() == "withdrawn":
                root.deiconify()
            root.geometry(f"{w}x{h}+{x}+{y}")
            scale = w / 1280
            if cache["size"] != (w, h):
                cache["size"], cache["fonts"] = (w, h), Fonts(scale)
            img = Image.new("RGBA", (w, h), KEY + (255,))
            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw_panel(ImageDraw.Draw(layer), cache["fonts"], st.frames, st.rows(), scale)
            # see-through colour where nothing is drawn; drawn pixels flattened on white so edges stay clean
            flat = Image.alpha_composite(Image.new("RGBA", (w, h), (255, 255, 255, 255)), layer)
            mask = layer.getchannel("A").point(lambda v: 255 if v > 40 else 0)
            img.paste(flat, (0, 0), mask)
            cache["photo"] = ImageTk.PhotoImage(img.convert("RGB"))
            label.config(image=cache["photo"])
        root.after(200, tick)

    tick()
    root.mainloop()


if __name__ == "__main__":
    main()
