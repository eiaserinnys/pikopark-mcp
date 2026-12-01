"""Coordinator for several agents playing together (docs/multiagent.md).

Eight slots, one per cat. Each agent hands in a Lua program for its own cat (through its relay MCP server,
pikopark/coop_relay.py, over a localhost socket). The game advances only while all eight slots hold a
program. When one program ends, the game stops on that frame and only that agent gets its result; the
other programs stay as they are (their Lua state too) and do not notice the stop.

A program ends when it returned DONE and ran at least MIN_FRAMES, at MAX_FRAMES, or on a Lua error.
Whole-screen events end all eight: retry votes reaching VOTES_NEEDED (restart), every cat inside the door
(the next stage starts), the time limit.

Inside a program: say(text), retry(true/false), state() and the screen data (see LUA_DOC in coop_relay)."""
from __future__ import annotations

import collections
import datetime
import json
import os
import socket
import socketserver
import threading
import time
import traceback

from lupa import LuaError, LuaRuntime

from . import screen
from .game import BIT, Game
from .ticks import SANDBOX

COLORS = ["blue", "red", "yellow", "green", "orange", "pink", "purple", "white"]
MIN_FRAMES, MAX_FRAMES = 60, 300
PATH_POINTS = 5          # points per cat in the "paths during your program" part of a result
VOTES_NEEDED = 5
SAY_PER_PROGRAM, SAY_MAX_LEN = 5, 200
INSTRUCTIONS_PER_FRAME = 2_000_000
LOG_LINES = 60
STAND_STILL = "function tick(t) return DONE end"

PRELUDE = r"""
DONE = "DONE"
local _log = {}
function log(...)
  local parts = {}
  for i = 1, select("#", ...) do parts[#parts + 1] = tostring(select(i, ...)) end
  _log[#_log + 1] = "[" .. tostring(T) .. "] " .. table.concat(parts, " ")
end
function __take_log() local l = _log; _log = {}; return l end
-- button to walk my cat until the middle of its body is at x (nil when within tol, or my cat is off the screen)
function toward(x, tol)
  tol = tol or 2
  local p = P[ME]
  if not p.x then return nil end
  if p.x < x - tol then return "right" elseif p.x > x + tol then return "left" end
  return nil
end
function all(kind)
  local out = {}
  for _, a in ipairs(A) do if a.kind == kind then out[#out + 1] = a end end
  return out
end
function find(kind) return all(kind)[1] end
function solid(col, row) return __solid(col, row) end
function solid_at(x, y) return __solid_at(x, y) end
function ground_top(x) return __ground_top(x) end
function terrain() return __terrain() end
function state() return __state() end
function say(text) return __say(text) end
function retry(yes) return __retry(yes) end
function col_of(x) return math.floor(x / CHIP) end
function row_of(y) return math.floor((y - 1) / CHIP) end
"""


# What the players call each other: the cat's colour as a name (the drawing's colour, P1..P8 in order).
NICKS = ["파랑이", "빨강이", "노랑이", "초록이", "주황이", "분홍이", "보라", "하양이"]


def who(i: int) -> str:
    """Cat i (1-based) by its colour name, as the players are told to call each other."""
    return NICKS[i - 1]


def who_n(i: int) -> str:
    """Name with the number Lua uses (P[i], ME)."""
    return f"{NICKS[i - 1]} (P{i})"


def to_lua(lua, v):
    if isinstance(v, dict):
        t = lua.table()
        for k, x in v.items():
            if x is not None:
                t[k] = to_lua(lua, x)
        return t
    if isinstance(v, (list, tuple)):
        t = lua.table()
        for k, x in enumerate(v, 1):
            t[k] = to_lua(lua, x)
        return t
    return v


class Waiter:
    """The relay call waiting for a program's result."""
    def __init__(self):
        self.event = threading.Event()
        self.text = ""
        self.dead = False


class Program:
    def __init__(self, coord: "Coordinator", player: int, code: str, waiter: Waiter | None, notice: str = ""):
        self.c, self.n, self.code, self.waiter, self.notice = coord, player, code, waiter, notice
        self.id = coord.next_id(); self.t = 0; self.done_at = None; self.error = ""
        self.start_frame = None; self.events: list[str] = []; self.says = 0; self.last_said = None
        self.lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False, register_builtins=False)
        self.lua.execute(SANDBOX)
        self.lua.execute(PRELUDE)
        g = self.lua.globals()
        g.ME, g.N = player, 8
        g["__say"], g["__retry"] = self._say, self._retry
        g["__state"] = lambda: coord.lua_state(player)
        g["__terrain"] = lambda: to_lua(self.lua, coord.terrain_data())
        g["__ground_top"] = lambda x: coord.view_call(screen.ground_top, x)
        g["__solid_at"] = lambda x, y: coord.view_call(screen.solid_at, x, y)
        g["__solid"] = lambda c, r: coord.solid(c, r)
        self.arm, self.disarm = g["__arm"], g["__disarm"]
        self.arm(INSTRUCTIONS_PER_FRAME)
        try:
            self.lua.execute(code)      # may raise LuaError (compile error): the caller substitutes
        finally:
            self.disarm()
        self.tick = g.tick
        if self.tick is None:
            raise LuaError("define function tick(t) ... end")

    def _say(self, text):
        text = str(text if text is not None else "").strip().replace("\n", " ")[:SAY_MAX_LEN]
        c = self.c
        if not text:
            return False
        if text == self.last_said:
            return False                                # the same words again: once is enough
        if self.says >= SAY_PER_PROGRAM:
            self.lua.globals().log(f"say ignored (at most {SAY_PER_PROGRAM} per program): {text}")
            return False
        if any(m["from"] == self.n for m in c.pending_says):
            self.lua.globals().log(f"say ignored (one per frame): {text}")
            return False
        self.says += 1; self.last_said = text
        c.pending_says.append({"from": self.n, "text": text})
        return True

    def _retry(self, yes):
        self.c.pending_votes[self.n] = bool(yes)
        return True


class Coordinator:
    def __init__(self, game: Game, run_dir: str, time_limit_frames: int, until_clears: int = 0):
        self.g = game
        screen.NAMES = NICKS                             # the screen text calls the cats by these names
        self.dir = run_dir
        self.limit = time_limit_frames
        self.until_clears = until_clears
        self.cv = threading.Condition()
        self.progs: list[Program | None] = [None] * 8
        self.pending: list[str | None] = [None] * 8      # results nobody waits for (the harness picks them up)
        self.chat: list[dict] = []
        self.votes: set[int] = set()
        self.pending_says: list[dict] = []
        self.pending_votes: dict[int, bool] = {}
        self.frames_run = 0
        self.clears = 0
        self.stop_reason = ""
        self.masks = [0] * 8
        self.prev = None
        self.cur = None
        self.view = None
        self.objs: list[dict] = []
        self._terrain = None
        self._lua_state_cache: dict = {}
        self._id = 0
        self.watch = {}                                  # last seen object states (events)
        self.history = collections.deque(maxlen=MAX_FRAMES + 120)   # every frame: where each cat was drawn
        self.warped: dict[int, int] = {}                 # cat -> frame it was put back above the screen
        self.f_events = open(os.path.join(run_dir, "events.jsonl"), "a", encoding="utf-8")
        self.f_timeline = open(os.path.join(run_dir, "timeline.txt"), "a", encoding="utf-8")
        self.f_frames = open(os.path.join(run_dir, "frames.jsonl"), "a", encoding="utf-8")
        self.f_lock = threading.Lock()

    # ---------- logging ----------
    def next_id(self) -> int:
        self._id += 1
        return self._id

    def log(self, kind: str, text: str = "", **data):
        now = datetime.datetime.now()
        frame = self.cur.frame if self.cur else None
        rec = {"wall": now.isoformat(timespec="milliseconds"), "frame": frame, "kind": kind, **data}
        if text:
            rec["text"] = text
        with self.f_lock:
            self.f_events.write(json.dumps(rec, ensure_ascii=False) + "\n"); self.f_events.flush()
            if text:
                body = text.replace("\n", "\n" + " " * 34)
                self.f_timeline.write(f"{now:%H:%M:%S.%f}"[:12] + f" f{frame if frame is not None else '-':>7} {kind:<10} {body}\n")
                self.f_timeline.flush()

    # ---------- screen data shared by the eight programs ----------
    def _refresh_view(self):
        s = self.cur
        st = self.g.identify(s)
        self.stage = st
        self.view = screen.make_view(self.g, s, st, self.prev, self.masks)
        self.objs = screen.screen_objects(self.view) if s.seq == "SeqStage" else []
        self._terrain = None
        self._lua_state_cache = {}

    def terrain_data(self) -> list[dict]:
        if self._terrain is None:
            self._terrain = screen.terrain_stretches(self.view) if self.stage else []
        return self._terrain

    def view_call(self, fn, *args):
        try:
            return fn(self.view, *(float(a) for a in args))
        except (TypeError, ValueError):
            return None

    def solid(self, c, r):
        v, st = self.view, self.stage
        if not st:
            return None
        c, r = int(c), int(r)
        c0, c1 = int(v.x0 // st.chip), int((v.x1 - 1) // st.chip)
        r0, r1 = int(v.y0 // st.chip), int((v.y1 - 1) // st.chip)
        if not (c0 <= c <= c1 and r0 <= r <= r1):
            return None
        return st.chip_at(c, r, len(self.cur.players)) != screen.EMPTY

    def players_data(self) -> list[dict]:
        v, ps = self.view, self.cur.players
        carrier = next((o["carried_by"] for o in self.objs if o.get("carried_by")), None)
        out = []
        for i, p in enumerate(ps):
            d = {"n": i + 1, "state": p.state or "default", "on_screen": screen._active(v, p)}
            if d["on_screen"]:
                y = screen.feet(p)
                under = screen.heads_under(ps, i)
                d.update({"x": p.x, "y": y, "left": p.x - 16, "right": p.x + 16, "top": y - 46,
                          "vx": p.vx, "vy": p.vy, "face": "right" if p.face >= 0 else "left",
                          "in_air": abs(p.vy) > 0.3, "on_head_of": under[0] + 1 if under else None,
                          "heads": [j + 1 for j in range(len(ps)) if i in screen.heads_under(ps, j)],
                          "carrying_key": carrier == i + 1})
            out.append(d)
        return out

    def state_text(self, player: int, with_chat: bool = False) -> str:
        """What one player is told: who it is, the retry votes, the screen (screen.py)."""
        lines = [f"you are {who_n(player)}. The other cats are played by other players: "
                 + ", ".join(who_n(i) for i in range(1, 9) if i != player) + "."]
        lines.append("retry votes: " + (" ".join(who(i) for i in sorted(self.votes)) if self.votes else "none")
                     + f" ({VOTES_NEEDED} needed to restart)")
        if with_chat:
            recent = self.chat[-10:]
            lines.append("chat (latest last):" if recent else "chat: nothing said yet")
            lines += [f"  [frame {m['frame']}] {who(m['from'])}: {m['text']}" for m in recent]
        lines.append(screen.render(self.g, self.cur, self.stage, self.prev, self.masks))
        return "\n".join(lines)

    # ---------- paths ----------
    def _record_positions(self):
        """Where each cat is on this frame: (x, feet y) when drawn on the screen, else why not."""
        v, s = self.view, self.cur
        row = []
        for p in s.players:
            x, y = p.x, screen.feet(p)
            if p.state == "clear":
                row.append((x, y, "inside the door"))
            elif p.state == "dead":
                row.append((x, y, "dead"))
            elif v.on_screen(screen.body(p)):
                row.append((x, y, None))
            else:
                b = screen.body(p)
                side = "below" if b[1] >= v.y1 else "above" if b[3] <= v.y0 else "left" if b[2] <= v.x0 else "right"
                row.append((x, y, f"off the screen ({side})"))
        self.history.append({"f": s.frame, "p": row})

    @staticmethod
    def _simplify(pts: list, k: int) -> list[int]:
        """Indexes of at most k points of pts = [(f, x, y)] that keep the path: start and end, then each time
        the frame farthest from the path so far (positions interpolated in time, so a change of speed counts)."""
        keep = [0, len(pts) - 1] if len(pts) > 1 else [0]
        while len(keep) < k:
            best, best_i = 0.0, None
            for a, b in zip(keep, keep[1:]):
                fa, xa, ya = pts[a]; fb, xb, yb = pts[b]
                for i in range(a + 1, b):
                    f, x, y = pts[i]
                    u = (f - fa) / (fb - fa) if fb != fa else 0.0
                    d = ((x - (xa + (xb - xa) * u)) ** 2 + (y - (ya + (yb - ya) * u)) ** 2) ** 0.5
                    if d > best:
                        best, best_i = d, i
            if best_i is None or best < 2.0:
                break
            keep = sorted(keep + [best_i])
        return keep

    def path_lines(self, start_frame: int, end_frame: int, me: int) -> list[str]:
        rows = [h for h in self.history if start_frame <= h["f"] <= end_frame]
        if len(rows) < 2:
            return []
        out = [f"paths during your program (frame: x, y; x = middle of the body, y = feet; at most {PATH_POINTS} points each):"]
        for i in range(len(rows[0]["p"])):
            pts = [(h["f"], h["p"][i][0], h["p"][i][1]) for h in rows]
            marks = []
            for k in self._simplify(pts, PATH_POINTS):
                f, x, y = pts[k]
                why = rows[k]["p"][i][2]
                marks.append(f"{f}: {why}" if why else f"{f}: {x:.0f}, {y:.0f}")
            out.append(f"  {who(i + 1)}{' (you)' if i + 1 == me else ''}: " + " -> ".join(marks))
        return out

    def lua_state(self, player: int) -> str:
        if player not in self._lua_state_cache:
            self._lua_state_cache[player] = self.state_text(player, with_chat=True)
        return self._lua_state_cache[player]

    # ---------- programs in and out ----------
    def submit(self, player: int, code: str, waiter: Waiter | None, notice: str = "") -> str:
        """Returns "" when accepted, else a message for the caller (nothing was started)."""
        with self.cv:
            if self.stop_reason:
                return f"The game is over ({self.stop_reason})."
            if self.progs[player - 1] is not None:
                return "You already have a program running; wait for its result."
            try:
                p = Program(self, player, code, waiter, notice)
                self.log("submit", f"{who(player)} handed in program #{p.id}:\n{code}", player=player, id=p.id, code=code)
            except LuaError as e:
                msg = f"your last program did not run: compile error: {e}"
                self.log("compile", f"{who(player)} compile error: {e}\n{code}", player=player, error=str(e), code=code)
                p = Program(self, player, STAND_STILL, waiter, msg + f"\nyour cat stood still for {MIN_FRAMES} frames.")
            self.progs[player - 1] = p
            self.cv.notify_all()
            return ""

    def agent_idle(self, player: int):
        """The agent's turn ended. Without a program its cat stands still for MIN_FRAMES."""
        with self.cv:
            if self.stop_reason or self.progs[player - 1] is not None or self.pending[player - 1] is not None:
                return
            p = Program(self, player, STAND_STILL, None,
                        "your last turn ended without handing in a program\n"
                        f"your cat stood still for {MIN_FRAMES} frames.")
            self.log("idle", f"{who(player)} ended its turn without a program: standing still", player=player, id=p.id)
            self.progs[player - 1] = p
            self.cv.notify_all()

    def waiter_lost(self, player: int, w: Waiter):
        with self.cv:
            w.dead = True
            if w.event.is_set():                         # finished but not sent: keep it for the harness
                self.pending[player - 1] = w.text
            self.log("relay", f"{who(player)}'s relay call went away", player=player)
            self.cv.notify_all()

    def wait_pending(self, player: int) -> str | None:
        with self.cv:
            while self.pending[player - 1] is None and not self.stop_reason:
                self.cv.wait(1.0)
            text, self.pending[player - 1] = self.pending[player - 1], None
            return text

    def _finish(self, p: Program, reason: str, frame_reached: int):
        """End program p and hand its result over (under self.cv)."""
        lines = []
        if p.notice:
            lines.append(p.notice)
        lines.append(f"your program #{p.id} ran {p.t} frames (frame {p.start_frame}..{frame_reached}); ended: {reason}")
        lines.append("during your program:" if p.events else "during your program: nothing said, nothing happened")
        lines += ["  " + e for e in p.events]
        if p.start_frame is not None:
            lines += self.path_lines(p.start_frame, frame_reached, p.n)
        try:
            log = list(p.lua.globals()["__take_log"]().values())[-LOG_LINES:]
        except Exception:
            log = []
        if log:
            lines.append("your log:")
            lines += ["  " + l for l in log]
        lines.append("")
        lines.append(self.state_text(p.n))
        text = "\n".join(lines)
        self.progs[p.n - 1] = None
        self.warped.pop(p.n, None)
        self.log("result", f"{who(p.n)} program #{p.id} ended ({reason}) after {p.t} frames; result sent:\n{text}",
                 player=p.n, id=p.id, frames=p.t, reason=reason, result=text)
        if p.waiter and not p.waiter.dead:
            p.waiter.text = text
            p.waiter.event.set()
        else:
            self.pending[p.n - 1] = text
        self.cv.notify_all()

    def _finish_all(self, reason: str):
        frame = self.cur.frame if self.cur else 0
        for p in list(self.progs):
            if p:
                self._finish(p, reason, frame)

    def close(self):
        with self.f_lock:
            for f in (self.f_events, self.f_timeline, self.f_frames):
                try:
                    f.flush(); f.close()
                except (OSError, ValueError):
                    pass

    def stop(self, reason: str):
        with self.cv:
            if not self.stop_reason:
                self.log("stop", f"run stopped: {reason}", reason=reason)
                self._finish_all(reason)
                self.stop_reason = reason
                self.cv.notify_all()

    # ---------- the game loop ----------
    def start(self):
        self.g.pause(); self.g.release()
        self.cur = self.g.snap()
        if self.cur.seq != "SeqStage" or not self.cur.players:
            raise RuntimeError(f"not in a stage with players (screen: {self.cur.seq})")
        self._refresh_view()
        self._watch_events(record=False)
        self._record_positions()
        self.log("start", f"stage: {self.g.where(self.stage)}; frame {self.cur.frame}", stage=self.stage.name if self.stage else None)
        threading.Thread(target=self._loop, name="coop-game", daemon=True).start()

    def _loop(self):
        try:
            while True:
                with self.cv:
                    while not self.stop_reason and not all(self.progs):
                        self.cv.wait(0.5)
                    if self.stop_reason:
                        return
                    self._frame()
        except Exception as e:
            self.log("crash", f"coordinator crashed: {e}\n{traceback.format_exc()}")
            self.stop(f"coordinator error: {e}")

    def _event(self, text: str, **data):
        """Something everyone could see or hear: goes to every running program's result."""
        line = f"[frame {self.cur.frame}] {text}"
        for p in self.progs:
            if p:
                p.events.append(line)
        self.log("event", text, **data)

    def _visible_rect(self, a):
        """The drawn area of a measured object on the screen, or None (off the screen / not measured)."""
        shape = screen.SHAPE.get(a.cls)
        c = self.view.clip(screen._rect(a, shape)) if shape else None
        return c[0] if c else None

    def _watch_events(self, record: bool = True):
        """Compare what is drawn now with the last frame and report changes as events (only things on
        the screen; objects are followed by their address, not by where they are drawn)."""
        s, objs = self.cur, self.objs
        flags = {}
        for a in s.objects():
            if a.cls in ("Switch", "Goal"):
                r = self._visible_rect(a)
                if r:
                    flags[a.addr] = (a.cls, bool(a.on if a.cls == "Switch" else a.open), r)
        now = {"carrier": next((o["carried_by"] for o in objs if o.get("carried_by")), None),
               "key_seen": any(o["kind"] == "key" for o in objs),
               "flags": flags, "states": [p.state for p in s.players]}
        old = self.watch
        if record and old:
            if now["carrier"] != old["carrier"]:
                if now["carrier"]:
                    self._event(f"{who(now['carrier'])} is carrying the key now", carrier=now["carrier"])
                elif now["key_seen"]:
                    self._event(f"{who(old['carrier'])} is no longer carrying the key", carrier=None)
            for addr, (cls, on, r) in flags.items():
                was = old["flags"].get(addr)
                if not was or was[1] == on:
                    continue
                where = f"x {r[0]:.0f}..{r[2]:.0f}"
                if cls == "Switch":
                    self._event(f"the switch at {where} went down" if on else f"the switch at {where} came back up")
                else:
                    self._event(f"the door at {where} opened" if on else f"the door at {where} closed")
            for i, (a, b) in enumerate(zip(old["states"], now["states"])):
                if a != b and b == "clear":
                    self._event(f"{who(i + 1)} went inside the door", player=i + 1)
                elif a != b and b == "dead":
                    self._event(f"{who(i + 1)} died", player=i + 1)
                elif a == "clear" and b != "clear":
                    self._event(f"{who(i + 1)} came out of the door", player=i + 1)
        self.watch = now

    def _frame(self):
        """One game frame for all eight programs (called with self.cv held)."""
        s = self.cur
        progs = list(self.progs)
        pdata = self.players_data()
        votes = sorted(self.votes)
        view = self.view
        for p in progs:
            if p.start_frame is None:
                p.start_frame = s.frame
            g = p.lua.globals()
            g.P, g.A = to_lua(p.lua, pdata), to_lua(p.lua, self.objs)
            g.VOTES = to_lua(p.lua, votes)
            g.T, g.FRAME = p.t, s.frame
            g.VIEW_X, g.VIEW_Y, g.VIEW_W, g.VIEW_H = view.x0, view.y0, view.w, view.h
            g.CHIP = self.stage.chip if self.stage else 48
            mask = 0
            if p.done_at is None and not p.error:
                p.arm(INSTRUCTIONS_PER_FRAME)
                try:
                    ret = p.tick(p.t)
                    if isinstance(ret, str) and ret.upper() == "DONE":
                        p.done_at = p.t
                    else:
                        mask = self._buttons(ret)
                except (LuaError, ValueError) as e:
                    p.error = f"Lua error at t={p.t}: {e}"
                finally:
                    p.disarm()
            self.masks[p.n - 1] = mask
        # what was said / voted on this frame counts from the next one (fair to every program)
        for m in self.pending_says:
            m["frame"] = s.frame
            self.chat.append(m)
            self._event(f"{who(m['from'])} said: {m['text']}", speaker=m["from"], said=m["text"])
        self.pending_says = []
        for n, yes in self.pending_votes.items():
            if yes and n not in self.votes:
                self.votes.add(n); self._event(f"{who(n)} voted to retry", player=n, vote=True)
            elif not yes and n in self.votes:
                self.votes.discard(n); self._event(f"{who(n)} took back its retry vote", player=n, vote=False)
        self.pending_votes = {}
        # advance one frame
        self.g.set_inputs(self.masks)
        self.g.step(1)
        self.frames_run += 1
        for p in progs:
            p.t += 1
        self.prev, self.cur = s, self.g.snap()
        self._refresh_view()
        if self.cur.seq == "SeqStage" and self.cur.players:
            self._record_positions()
            # a cat that fell out of the bottom is put back above the top of the screen in one frame
            if len(self.prev.players) == len(self.cur.players):
                for i, (a, b) in enumerate(zip(self.prev.players, self.cur.players)):
                    if abs(b.x - a.x) > 60 or a.y - b.y > 100:
                        self.warped[i + 1] = self.cur.frame
                        self.log("warp", f"{who(i + 1)} was put back above the screen at x {b.x:.0f}", player=i + 1)
        self.g.prev_snap, self.g.last_masks = self.prev, list(self.masks)
        self.f_frames.write(json.dumps({"f": self.cur.frame, "in": self.masks,
                                        "cam": [round(c, 2) for c in self.cur.cam] if self.cur.cam else None,
                                        "p": [[round(q.x, 1), round(q.y, 1), q.state] for q in self.cur.players]}) + "\n")
        if self.frames_run % 60 == 0:
            self.f_frames.flush()
        # the stage restarted by itself (2-x: a cat fell through the bottom of a hole; everything stops for
        # about 150 frames, then the players are gone for a moment and the stage starts over)
        if self.cur.seq == "SeqStage" and not self.cur.players and self.prev is not None and self.prev.players:
            v = self.view
            below = [who(i + 1) for i, q in enumerate(self.prev.players)
                     if q.state not in ("clear",) and v is not None and screen.feet(q) > v.y1]
            self._event("the stage restarted" + (f" ({', '.join(below)} had fallen out of the bottom of the screen)"
                                                  if below else ""))
            self.g.release()
            self._settle()
            self.votes.clear()
            self._finish_all("the stage restarted" + (f": {', '.join(below)} had fallen out of the bottom of the screen"
                                                      if below else ""))
            return
        if self.cur.seq == "SeqStage" and self.cur.players:
            self._watch_events()
        # whole-screen events: end all eight
        if len(self.votes) >= VOTES_NEEDED:
            self._event(f"{VOTES_NEEDED} retry votes: the stage restarts")
            self.g.release(); self.g.retry()
            self._settle()
            self.votes.clear()
            self._finish_all(f"{VOTES_NEEDED} cats voted to retry; the stage restarted")
            return
        if self.cur.players and all(q.state == "clear" for q in self.cur.players):
            self._event("all 8 cats are inside the door: stage cleared")
            self.clears += 1
            self.g.release()
            msg = self.g.next_stage()
            self._settle()
            self.votes.clear()
            self.log("stage", f"{msg} now: {self.g.where(self.stage)}", stage=self.stage.name if self.stage else None)
            if self.until_clears and self.clears >= self.until_clears:
                self._finish_all("the stage was cleared; that was the last stage of this run")
                self.stop_reason = f"{self.clears} stage(s) cleared"
                self.log("stop", f"run stopped: {self.stop_reason}")
                self.cv.notify_all()
            else:
                self._finish_all("the stage was cleared; the next stage started")
            return
        if self.cur.seq != "SeqStage":
            self._finish_all(f"the screen changed ({self.cur.seq})")
            return
        if self.frames_run >= self.limit:
            self.stop(f"time limit reached ({self.limit // 3600} min of game time)")
            return
        # this agent's own end
        for p in progs:
            w = self.warped.get(p.n)
            back = None
            if w is not None:
                q = self.cur.players[p.n - 1]
                if screen._active(self.view, q):
                    back = (f"your cat dropped out of the bottom of the screen and has just come back in at the top "
                            f"(x {q.x:.0f}, y {screen.feet(q):.0f}); it can be moved again")
                elif self.cur.frame - w >= 60:
                    back = "your cat dropped out of the bottom of the screen and has not come back on the screen"
            if p.error:
                self._finish(p, p.error + "; your cat let go of the buttons", self.cur.frame)
            elif back:
                self._finish(p, back, self.cur.frame)
            elif p.t >= MAX_FRAMES:
                self._finish(p, f"reached {MAX_FRAMES} frames (the longest a program runs)", self.cur.frame)
            elif p.done_at is not None and p.t >= MIN_FRAMES:
                why = "returned DONE" if p.done_at >= MIN_FRAMES - 1 else \
                    f"returned DONE at t={p.done_at}; your cat stood still until {MIN_FRAMES} frames"
                self._finish(p, why, self.cur.frame)

    def _settle(self):
        """After a restart or a new stage: wait for the players, then take the screen as it is."""
        for _ in range(60):
            s = self.g.snap()
            if s.seq == "SeqStage" and s.players:
                break
            self.g.step(10)
        self.g.step(2)
        self.prev, self.cur = None, self.g.snap()
        self.masks = [0] * 8
        self._refresh_view()
        self.watch = {}
        self._watch_events(record=False)
        self.history.clear()                       # a new screen: paths start again
        self.warped.clear()
        self._record_positions()

    @staticmethod
    def _buttons(ret) -> int:
        if ret is None:
            return 0
        if isinstance(ret, str):
            names = ret.split()
        elif hasattr(ret, "values"):
            names = [str(x) for x in ret.values()]
        else:
            raise ValueError(f"tick must return a string of buttons, a list of them, nil or DONE; got {ret!r}")
        mask = 0
        for nm in names:
            for part in str(nm).lower().replace("+", " ").split():
                if part not in ("left", "right", "up", "down", "jump"):
                    raise ValueError(f"unknown button {part!r} (use left right up down jump)")
                mask |= BIT[part]
        return mask


# ---------- the socket the relays talk to ----------
class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        coord: Coordinator = self.server.coord
        try:
            req = json.loads(self.rfile.readline().decode("utf-8"))
        except ValueError:
            return
        if req.get("op") != "submit":
            return
        player = int(req["player"])
        w = Waiter()
        err = coord.submit(player, req.get("code", ""), w)
        if err:
            self._send(err)
            return
        while not w.event.wait(1.0):
            if self._gone():
                coord.waiter_lost(player, w)
                return
        if not self._send(w.text):
            coord.waiter_lost(player, w)

    def _send(self, text: str) -> bool:
        try:
            self.wfile.write((json.dumps({"text": text}, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
            return True
        except OSError:
            return False

    def _gone(self) -> bool:
        sock = self.request
        sock.setblocking(False)
        try:
            return sock.recv(1, socket.MSG_PEEK) == b""
        except BlockingIOError:
            return False
        except OSError:
            return True
        finally:
            sock.setblocking(True)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(coord: Coordinator) -> tuple[str, int]:
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.coord = coord
    threading.Thread(target=srv.serve_forever, name="coop-socket", daemon=True).start()
    return srv.server_address
