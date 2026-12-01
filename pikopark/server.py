"""MCP server: one agent plays PICO PARK with all players.

Tools: state, run_ticks, look, retry, record. The tool descriptions are the agent's manual."""
from __future__ import annotations

import os
import sys
import tempfile
import time

import anyio
from mcp.server.fastmcp import FastMCP, Image

from .game import Game
from .ticks import TickRunner

mcp = FastMCP("pikopark")
_game: Game | None = None


def game() -> Game:
    global _game
    if _game is None:
        _game = Game()
    return _game


STATE_DOC = """What the game screen shows right now, as text (read from the game's memory).
The game is paused whenever no run_ticks is running, so this is exactly what the next run starts from.
Only what is on the screen: the camera follows the group of players, terrain and objects outside the
screen are not listed, and anything cut by the screen edge is given up to the edge ("continues past the
right edge of the screen").
Terrain, left to right: walls, ground (its top height), holes, blocks in the air, ceilings, with their x range.
Every player (P1..P8): position, facing, standing / standing on another player's head / in the air going
up / falling / moving / inside the door.
Objects as they look, with the area they are drawn in: door (open or closed), key (who carries it),
switch (up or pressed down), bridge, platforms (top surface, a sign with a number drawn on it), boxes,
walls, and whether they are moving.
Coordinates are world units: x grows to the right, y grows DOWNWARD; "x a..b, y c..d" is the area a thing
takes up (for a player: its 32 x 46 body, feet at d)."""


@mcp.tool(name="state", description=STATE_DOC)
async def state() -> str:
    return await anyio.to_thread.run_sync(lambda: game().describe())


RUN_TICKS_DOC = """Play: run a Lua program that decides every player's buttons for each game frame (60 frames = 1 s).
The game advances only while this runs and is paused again when it ends.

Define tick(t) (t = frame number in this run, from 0). Return a table: player number -> buttons, e.g.
  return { [1] = "right", [2] = "right jump", [3] = {"left"} }      -- players not listed press nothing
Buttons: left, right, up (enter a door), down, jump.
Return DONE to end the run (that frame's buttons are not pressed).

Inside tick you can read (updated every frame, before tick is called; only what the screen shows):
  P[i]   player i: x (middle of the body), y (feet), left, right (= x -/+ 16), top (= y - 46), vx, vy, face ("left"/"right"),
         in_air, on_head_of (the player it stands on, or nil), state ("default", "clear" = inside the door, "dead")
  N      number of players
  A      objects on the screen: {kind, x0, y0, x1, y1, moving, ...}; x0..x1, y0..y1 = the area it is drawn
         in on the screen. kind is how it looks: "door" (open = true/false), "key" (carried_by = player
         number), "switch" (pressed), "bridge", "platform" (top = its top surface y, label = the number on
         its sign, label_hidden_by = players covering that number), "box" (label = the number on it,
         label_hidden_by), "wall", "pillar", "white block", "zigzag line", "object" (not described yet); moving like "still", "moving up", "getting longer to the left".
         (things not measured yet give x, y instead of x0..y1)
  find(kind) first object of that kind on the screen, all(kind) every one. Objects leave A when they
         leave the screen: find returns nil then, so check before using it (local w = find("wall"); if w then ...)
  solid(col, row) terrain at map chip col,row: true/false on the screen, nil off the screen
  col_of(x), row_of(y), CHIP (chip size); VIEW_X, VIEW_Y, VIEW_W, VIEW_H the screen area
  toward(i, x [, tol]) "left"/"right"/nil to walk player i until the middle of its body is at x
  T, FRAME;  log(...) lines come back in the result
Your Lua state (local variables, upvalues) lives for this one run only.

Physics (measured): walking 3 units/frame; body 32 wide, 46 tall; players are solid: they block each other
and can stand on each other's heads. Jump height depends on how long jump is held: 1 frame ~23, 10 frames
~74, 20+ frames ~79 (max); a full jump stays ~34 frames in the air. A new jump needs the button released
for at least one frame.

Ends when: DONE, max_frames (default 600, at most 3600), a player dies, every player is in the door,
the stage restarts or changes, or a Lua error. Result: frames run, why it ended, events, your log, and
the screen at the end (same as the state tool)."""


@mcp.tool(name="run_ticks", description=RUN_TICKS_DOC)
async def run_ticks(code: str, max_frames: int = 600) -> str:
    def go():
        g = game()
        r = TickRunner(g).run(code, max_frames)
        lines = []
        if r.error:
            lines.append("ERROR: " + r.error)
        lines.append(f"ran {r.frames} frames; ended: {r.reason or 'error'}")
        lines += r.events
        if r.log:
            lines.append("log:")
            lines += ["  " + l for l in r.log]
        lines.append("")
        lines.append(g.describe())
        return "\n".join(lines)
    return await anyio.to_thread.run_sync(go)


@mcp.tool(name="look", description="A screenshot of the game screen as it is now (1280x720). Use it when the "
          "text state leaves something unclear; the text is the precise source for positions.")
async def look() -> Image:
    def go():
        path = os.path.join(tempfile.gettempdir(), "pikopark_look.png")
        game().pause()
        game().shot(path)
        data = open(path, "rb").read()
        return Image(data=data, format="png")
    return await anyio.to_thread.run_sync(go)


@mcp.tool(name="retry", description="Restart the current stage from its beginning (pause menu -> RETRY). "
          "Use it when the players are stuck, fell, or the attempt went wrong.")
async def retry() -> str:
    def go():
        g = game()
        g.retry()
        return g.describe()
    return await anyio.to_thread.run_sync(go)


@mcp.tool(name="next_stage", description="After a clear (every player in the goal): plays the clear "
          "animation, goes back to the stage select (the next stage is highlighted there) and starts that "
          "stage. Returns the new stage's state.")
async def next_stage() -> str:
    def go():
        g = game()
        msg = g.next_stage()
        return msg + "\n\n" + g.describe()
    return await anyio.to_thread.run_sync(go)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
