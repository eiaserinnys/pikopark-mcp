"""MCP server for one player of a multi-agent game: hands its Lua programs to the coordinator
(pikopark/coop.py) and waits for the result. Environment: PIKOPARK_COOP_ADDR=host:port, PIKOPARK_PLAYER=1..8."""
from __future__ import annotations

import json
import os
import socket

import anyio
from mcp.server.fastmcp import FastMCP

PLAYER = int(os.environ.get("PIKOPARK_PLAYER", "0"))
HOST, PORT = os.environ.get("PIKOPARK_COOP_ADDR", "127.0.0.1:0").rsplit(":", 1)

RUN_TICKS_DOC = """Play your cat: hand in a Lua program that decides your cat's buttons for each game frame
(60 frames = 1 s). The eight players' programs run together: the game moves only while every player has a
program running, and is stopped while anyone is thinking. This call returns when YOUR program ends, with
what was said and what happened meanwhile, the path every cat took (at most 5 points each: frame, x, y,
or which edge of the screen it was beyond), and the screen as it is now.

Define tick(t) (t = frame number in this program, from 0). Return your buttons for this frame:
  return "right jump"        -- or {"right", "jump"}; nil = press nothing
Buttons: left, right, up (enter a door), down, jump. Return DONE to let go of the buttons and end.
A program runs at least 60 frames (after an early DONE your cat stands still until then) and at most 300.
If your cat drops out of the bottom of the screen, it comes back in at the top; your program ends at the
moment it is back on the screen, so you can decide what to do from there.

Actions inside the program (they do not stop it):
  say(text)      say something to everyone (once per frame, at most 5 per program, 200 characters)
  retry(true)    vote to restart the stage; retry(false) takes the vote back. 5 cats voting restarts it.

The text calls the cats by their colour names (파랑이 ...); "you are 노랑이 (P3)" at the top of every
result gives each name's number, which is what the program uses (P[3], ME).

What you can read inside tick (updated every frame; only what the screen shows):
  ME     your cat's number;  N  number of cats
  P[i]   cat i: x (middle of its body), y (feet), left, right (= x -/+ 16), top (= y - 46), vx, vy,
         face ("left"/"right"), in_air (moving up or down; false for a frame or two at the top of a
         jump, where it hangs still), on_head_of (the cat it stands on), heads (cats on its head),
         carrying_key, state ("default", "clear" = inside the door, "dead"), on_screen.
         A cat off the screen has no position (x is nil).
  A      objects on the screen: {kind, x0, y0, x1, y1, moving, ...}; x0..x1, y0..y1 = the area it is drawn
         in. kind: "door" (open), "key" (carried_by), "switch" (pressed), "bridge", "platform" (top = its
         top surface y, label = the number on its sign, label_hidden_by), "box" (label, label_hidden_by),
         "wall", "pillar", "white block", "zigzag line", "object" (not described yet). Ropes between
         cats (some stages) are in the screen text only (the "ropes:" line)
  find(kind), all(kind)   the first / every object of that kind on the screen
  terrain()      the terrain on the screen, left to right: {x0, x1, cut_left, cut_right,
                 parts = {{kind = "ground"/"hole"/"wall"/"block"/"ceiling", top, bottom}, ...}}
  ground_top(x)  top y of the ground at x (false over a hole, nil off the screen)
  solid_at(x, y) is that point terrain (nil off the screen);  solid(col, row) the same by map chip
  col_of(x), row_of(y), CHIP;  VIEW_X, VIEW_Y, VIEW_W, VIEW_H  the screen area
  VOTES          the cats voting to restart
  state()        the screen as text, like the result of this tool
  toward(x [, tol])  "left"/"right"/nil to walk your cat until the middle of its body is at x
  T, FRAME;  log(...) lines come back in your result
Your Lua state (variables) lives for this one program only.

Physics (measured): walking 3 units/frame; body 32 wide, 46 tall; cats are solid: they block each other
and can stand on each other's heads. A cat with another cat on its head cannot jump.

Jumping: the height comes from how long jump STAYS PRESSED while the cat rises: 1 frame ~23 high,
10 frames ~74, 20 frames or more ~79 (the most); a full jump is ~34 frames in the air. Pressing jump only
while standing ("jump when not in_air") lets go of it on the very next frame, so the cat only hops ~23,
less than another cat's height (46). Keep returning "jump" for every frame of the rise. A new jump also
needs the button released for at least one frame first, also at the start of a program when the last
one ended with jump pressed.

Examples (checked in the game):
  -- walk until the middle of my body is at x = 600, then stop
  function tick(t)
    local d = toward(600)
    if d then return d end
    return DONE
  end

  -- the highest jump, straight up
  local k = -1
  function tick(t)
    k = k + 1
    if k == 0 then return nil end           -- let go first: a new jump needs the button released
    if k <= 20 then return "jump" end       -- keep it pressed while rising: ~79 high
    return DONE                             -- let go; the cat falls back by itself
  end

  -- get onto the head of cat 3 standing next to me
  local k, target = -1, 3
  function tick(t)
    k = k + 1
    local me, them = P[ME], P[target]
    if me.on_head_of == target and not me.in_air then return DONE end
    local side = toward(them.x, 3)          -- keep the middle of my body over the middle of theirs
    if k == 0 then return nil end           -- let go first
    if k <= 20 then return side and ("jump " .. side) or "jump" end   -- jump held 20 frames
    return side                             -- steer while falling onto its head
  end

If the program does not compile, or you end your turn without handing one in, your cat stands still for
60 frames and the next result tells you so."""

mcp = FastMCP("pikopark")


def _submit(code: str) -> str:
    with socket.create_connection((HOST, int(PORT))) as s:
        s.sendall((json.dumps({"op": "submit", "player": PLAYER, "code": code}) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                return "The game coordinator closed the connection."
            buf += chunk
    return json.loads(buf.decode("utf-8"))["text"]


@mcp.tool(name="run_ticks", description=RUN_TICKS_DOC)
async def run_ticks(code: str) -> str:
    return await anyio.to_thread.run_sync(_submit, code)


if __name__ == "__main__":
    mcp.run()
