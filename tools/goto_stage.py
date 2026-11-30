"""From the title: N-pad local game -> everyone into the door -> WORLD -> world W -> stage S.

The title menu is worked with pad 1 (the menu belongs to the pad that opened it; the keyboard is ignored
then). Which menu item is showing is told from the width of its text in a screenshot (LOCAL PLAY MODE,
ONLINE PLAY MODE, OPTION and EXIT GAME all differ), so the script never picks EXIT GAME by mistake.
From inside a stage it goes back through the pause menu (MAIN MENU) first.
stage_cursor() reads which stage box a world's stage-select screen has chosen (Game.next_stage uses it to go
straight to the next stage after a clear).

usage: goto_stage.py [N=8] [W=1] [S=1]"""
import json
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
from pikopark.game import Game          # noqa: E402
from enter_door import enter_all        # noqa: E402

MENU_ITEMS = {498: "local", 528: "online", 197: "option", 290: "exit"}   # text width (px) -> item


def seq(g: Game) -> str:
    return json.loads(g.b.ok("actors"))["seq"]


def menu_item(g: Game) -> str:
    """Which title menu item is showing (by its text width), or "?"."""
    import numpy as np
    from PIL import Image
    path = os.path.join(tempfile.gettempdir(), "pikopark_menu.png")
    g.shot(path)
    a = np.asarray(Image.open(path).convert("L"))[500:550, 330:950]
    cols = np.where((a < 60).any(axis=0))[0]
    if not len(cols):
        return "?"
    w = int(cols.max() - cols.min())
    best = min(MENU_ITEMS, key=lambda k: abs(k - w))
    return MENU_ITEMS[best] if abs(best - w) < 15 else "?"


def _orange(img):
    """Mask of the menu's orange (lines, numbers, boxes); a fading screen is paler and does not count."""
    r, g_, b = (img[..., k].astype(int) for k in range(3))
    return (r > 220) & (g_ > 100) & (g_ < 170) & (b < 120)


def _runs(row) -> list[tuple[int, int]]:
    """(start, end) of each run of True in a 1-D mask."""
    d = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def stage_cursor_in(img) -> int | None:
    """On a world's stage-select screen (a row of numbered boxes, the chosen one inside a thick frame): which box
    (1-based) the cursor is on, or None (another screen, or still moving / fading). Measured on 1280x720 frames:
    inner boxes y 338..502, the thick frame's bottom edge y 535..550."""
    h, w = img.shape[:2]
    sy = lambda y: int(round(y * h / 720))
    m = _orange(img)
    boxes = [(a + b) / 2 for a, b in _runs(m[sy(498)]) if b - a > 0.09 * w]      # inner boxes' bottom edges
    frame = [(a, b) for a, b in _runs(m[sy(541)]) if b - a > 0.15 * w]          # the thick frame's bottom edge
    if not 2 <= len(boxes) <= 8 or len(frame) != 1:
        return None
    cx = sum(frame[0]) / 2
    k = min(range(len(boxes)), key=lambda i: abs(boxes[i] - cx))
    return k + 1 if abs(boxes[k] - cx) < 0.03 * w else None


def stage_cursor(g: Game) -> int | None:
    from PIL import Image
    path = os.path.join(tempfile.gettempdir(), "pikopark_stagesel.png")
    g.shot(path)
    return stage_cursor_in(np.asarray(Image.open(path).convert("RGB")))


def title_to_game(g: Game, n: int) -> str:
    """Title -> LOCAL PLAY MODE -> N PLAYERS GAME -> YES -> everyone into the door."""
    if menu_item(g) == "?":                              # not open yet (pressing Start on an open menu closes it)
        g.press_pad(0, "start", after=60)
    for _ in range(6):
        item = menu_item(g)
        if item == "local":
            break
        g.press_pad(0, "right", after=20)
    else:
        return f"could not find LOCAL PLAY MODE in the title menu (last: {item})"
    g.press_pad(0, "select", after=60)                  # player count, starts at 2
    for _ in range(n - 2):
        g.press_pad(0, "right", after=15)
    g.press_pad(0, "select", after=60)                  # "N PLAYERS GAME ?"  YES / [NO]
    g.press_pad(0, "left", after=15)
    g.press_pad(0, "select", after=150)
    return enter_all(g.b)


def stage_to_main_menu(g: Game):
    """Pause menu: RETURN GAME / RETRY / LEVEL SELECT / MAIN MENU / TITLE -> MAIN MENU."""
    g.press_pad(0, "start", after=40)
    for _ in range(3):
        g.press_pad(0, "down", after=15)
    g.press_pad(0, "select", after=180)


def goto(g: Game, n=8, world=1, stage=1) -> str:
    g.pause(); g.release()
    if seq(g) == "SeqStage":
        stage_to_main_menu(g)
        g.wait_seq("SeqMainMenu", 600)
    for _ in range(4):                                  # world / stage select: back out to the main menu
        if seq(g) != "SeqWorldSelect":
            break
        g.press_pad(0, "cancel", after=90)
    if seq(g) == "SeqTitle":
        msg = title_to_game(g, n)
        print(msg)
        g.step(120)
    if seq(g) != "SeqMainMenu":
        return f"not at the main menu (screen: {seq(g)})"
    g.press_pad(0, "select", after=120)                 # WORLD
    for _ in range(world - 1):                          # world 1 is selected first
        g.press_pad(0, "right", after=20)
    g.press_pad(0, "select", after=120)
    for _ in range(stage - 1):
        g.press_pad(0, "right", after=20)
    g.press_pad(0, "select", after=300)
    g.set_stage(world, stage)                           # identify() trusts this (many stages look alike)
    for _ in range(40):                                 # the stage fades in; its players appear a little later
        if g.snap().players:
            break
        g.step(10)
    s = g.snap()
    return f"screen={s.seq} players={len(s.players)} stage={g.where(g.identify(s))}"


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    w = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    st = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    print(goto(Game(), n, w, st))
