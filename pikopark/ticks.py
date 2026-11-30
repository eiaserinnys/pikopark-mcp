"""run_ticks: the agent's Lua `tick(t)` decides every player's buttons for each game frame.

The game is paused between tool calls and runs only while a program runs (one call = one stretch of
game time, stepped frame by frame through the bridge). Every frame: the state is read from memory,
tick(t) is called, its answer goes to the pads, the game advances one frame.

Sandbox: no io/os/debug/package/require/load*, an instruction budget per frame, a frame limit per run."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from lupa import LuaError, LuaRuntime

from .game import BIT, PLAYER_H, PLAYER_W, Game, Snap

MAX_FRAMES = 3600            # one call: at most a minute of game time
INSTRUCTIONS_PER_FRAME = 2_000_000
LOG_LINES = 60

PRELUDE = r"""
DONE = "DONE"
local _log = {}
function log(...)
  local parts = {}
  for i = 1, select("#", ...) do parts[#parts + 1] = tostring(select(i, ...)) end
  _log[#_log + 1] = "[" .. tostring(T) .. "] " .. table.concat(parts, " ")
end
function __take_log() local l = _log; _log = {}; return l end

-- helpers ------------------------------------------------------------------
-- button to walk player i toward world x (nil when within tol)
function toward(i, x, tol)
  tol = tol or 2
  local p = P[i]
  if p.x < x - tol then return "right" elseif p.x > x + tol then return "left" end
  return nil
end
-- objects on the screen of one kind (e.g. "key", "door", "platform", "switch", "bridge", "box", "wall")
function all(kind)
  local out = {}
  for _, a in ipairs(A) do if a.kind == kind then out[#out + 1] = a end end
  return out
end
function find(kind) return all(kind)[1] end
-- is the chip at (col,row) terrain? true/false on the screen, nil where the screen does not show it
function solid(col, row) return __solid(col, row) end
function col_of(x) return math.floor(x / CHIP) end
function row_of(y) return math.floor((y - 4) / CHIP) end   -- y = feet (they sit ~1 unit into the floor)
"""

SANDBOX = r"""
local sethook = debug.sethook
function __arm(n) sethook(function() error("instruction budget for one frame used up (endless loop?)", 2) end, "", n) end
function __disarm() sethook() end
io, os, debug, package, require, dofile, loadfile, load, loadstring, collectgarbage = nil
string.dump = nil
"""


@dataclass
class RunResult:
    frames: int = 0
    reason: str = ""
    log: list[str] = field(default_factory=list)
    error: str = ""
    events: list[str] = field(default_factory=list)


class TickRunner:
    def __init__(self, game: Game):
        self.g = game

    def _new_lua(self):
        lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False, register_builtins=False)
        lua.execute(SANDBOX)
        lua.execute(PRELUDE)
        return lua

    def _publish(self, lua, s: Snap, t: int, st, prev: Snap | None):
        """What tick(t) may read: every player, and only the objects on the screen, described as drawn
        (screen.py): kind ("door", "key", "platform", ...), drawn area, open/pressed, the number drawn, motion."""
        from . import screen
        g = lua.globals()
        v = screen.make_view(self.g, s, st, prev)
        ps = s.players
        P = lua.table()
        for i, p in enumerate(ps):
            on = [j + 1 for j, q in enumerate(ps) if j != i and q.state not in ("clear", "dead")
                  and abs(p.y - (q.y - PLAYER_H)) < 3 and abs(p.x - q.x) < PLAYER_W]
            y = screen.feet(p)   # the same feet height as the state text (= the surface stood on)
            P[i + 1] = lua.table_from({"x": p.x, "y": y, "vx": p.vx, "vy": p.vy, "state": p.state,
                                       "face": "right" if p.face >= 0 else "left", "in_air": abs(p.vy) > 0.3,
                                       "on_head_of": on[0] if on else None,
                                       "left": p.x - PLAYER_W / 2, "right": p.x + PLAYER_W / 2,
                                       "cx": p.x, "top": y - PLAYER_H, "n": i + 1})
        A = lua.table()
        for k, o in enumerate(screen.screen_objects(v)):
            d = {key: val for key, val in o.items() if val is not None and not isinstance(val, list)}
            for key in ("label_hidden_by", "label_partly_behind"):
                if o.get(key):
                    d[key] = lua.table_from(o[key])
            A[k + 1] = lua.table_from(d)
        g.P, g.A, g.T, g.FRAME = P, A, t, s.frame
        g.N = len(ps)
        g.VIEW_X, g.VIEW_Y, g.VIEW_W, g.VIEW_H = v.x0, v.y0, v.w, v.h
        g.CHIP = st.chip if st else 48
        n = len(ps)
        c0, c1 = int(v.x0 // g.CHIP), int((v.x0 + v.w - 1) // g.CHIP)
        r0, r1 = int(v.y0 // g.CHIP), int((v.y0 + v.h - 1) // g.CHIP)
        # terrain only where the screen shows it; nil elsewhere (unknown)
        g["__solid"] = lambda c, r: ((st.chip_at(int(c), int(r), n) != 1) if (st and c0 <= c <= c1 and r0 <= r <= r1) else None)

    @staticmethod
    def _parse(ret, n: int) -> list[int] | str:
        """tick's answer -> per-pad masks. Accepts {[i]="right jump", ...} or {[i]={"right","jump"}}."""
        masks = [0] * n
        if ret is None:
            return masks
        if not hasattr(ret, "items"):
            raise ValueError(f"tick must return a table (or DONE), got {ret!r}")
        for k, v in ret.items():
            if not isinstance(k, (int, float)) or not 1 <= int(k) <= n:
                raise ValueError(f"player index {k!r} (players are 1..{n})")
            if v is None or v is False:
                continue
            names = v.split() if isinstance(v, str) else [x for x in v.values()]
            for nm in names:
                nm = str(nm).lower().replace("+", " ").strip()
                for part in nm.split():
                    if part not in BIT:
                        raise ValueError(f"unknown button {part!r} (use left right up down jump)")
                    masks[int(k) - 1] |= BIT[part]
        return masks

    def run(self, code: str, max_frames: int = 600) -> RunResult:
        max_frames = max(1, min(int(max_frames), MAX_FRAMES))
        res = RunResult()
        lua = self._new_lua()
        try:
            lua.execute(code)
        except LuaError as e:
            res.error = f"compile/load error: {e}"
            return res
        tick = lua.globals().tick
        if tick is None:
            res.error = "define function tick(t) ... end"
            return res
        g = self.g
        g.pause()
        s = g.snap()
        st = g.identify(s)
        start_stage = st.name if st else s.seq
        n = len(s.players)
        if n == 0 and s.seq == "SeqStage":   # the stage is still fading in: let it, then play
            for _ in range(60):
                g.step(10)
                s = g.snap()
                if s.players:
                    break
            st = g.identify(s)
            start_stage = st.name if st else s.seq
            n = len(s.players)
        if n == 0:
            res.error = f"no players on this screen ({s.seq})"
            return res
        cleared_before = {i for i, p in enumerate(s.players) if p.state == "clear"}
        prev = g.prev_snap
        gl = lua.globals()
        arm, disarm = gl["__arm"], gl["__disarm"]
        try:
            for t in range(max_frames):
                self._publish(lua, s, t, st, prev)
                arm(INSTRUCTIONS_PER_FRAME)
                try:
                    ret = tick(t)
                finally:
                    disarm()
                if isinstance(ret, str) and ret.upper() == "DONE":
                    res.reason = "DONE"
                    break
                masks = self._parse(ret, n)
                g.set_inputs(masks)
                g.step(1)
                res.frames = t + 1
                prev = s
                s = g.snap()
                g.prev_snap, g.last_masks = prev, masks
                # events worth stopping for
                if s.seq != "SeqStage":
                    res.reason = f"left the stage (screen: {s.seq})"; break
                st_now = g.identify(s)
                if st_now and st and st_now.name != start_stage:
                    res.reason = f"stage changed to {st_now.name}"; break
                if len(s.players) != n:
                    res.reason = "the players were reset (stage restarted?)"; break
                dead = [i + 1 for i, p in enumerate(s.players) if p.state == "dead"]
                if dead:
                    res.reason = "player(s) " + ", ".join(f"P{i}" for i in dead) + " died"; break
                newly = [i + 1 for i, p in enumerate(s.players) if p.state == "clear" and i not in cleared_before
                         and prev.players[i].state != "clear"]
                for i in newly:
                    res.events.append(f"frame {t + 1}: P{i} entered the goal")
                if all(p.state == "clear" for p in s.players):
                    res.reason = "all players are in the goal"; break
            else:
                res.reason = f"max_frames ({max_frames}) reached"
        except LuaError as e:
            res.error = f"Lua error at t={res.frames}: {e}"
        except ValueError as e:
            res.error = f"bad tick answer at t={res.frames}: {e}"
        finally:
            g.release()
            try:
                res.log = list(lua.globals()["__take_log"]().values())[-LOG_LINES:]
            except Exception:
                pass
        return res
