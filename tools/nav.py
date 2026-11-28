"""Menu navigation from the title screen (keyboard player 1: A/D move, Space confirm).
usage: nav.py local N      -> title -> LOCAL PLAY MODE -> N PLAYERS GAME -> YES  (fake pads must be >= N-?)"""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, code


def press(b, key, frames=6, after=30):
    b.cmd(f"keys {code(key)}"); b.cmd(f"step {frames}"); b.cmd("keys"); return b.cmd(f"step {after}")


def local(b, n):
    b.cmd("pause")
    b.cmd("step 300")                    # right after launch the title ignores input for a while
    press(b, "enter", after=60)          # title -> menu (LOCAL PLAY MODE is first)
    press(b, "space", after=60)          # -> player-count selector, starts at 2
    for _ in range(n - 2):
        press(b, "d", after=20)
    press(b, "space", after=60)          # -> "N PLAYERS GAME ?"  (NO selected)
    press(b, "a", after=10)              # -> YES
    return press(b, "space", after=150)  # -> door room "00/N"


if __name__ == "__main__":
    b = Bridge()
    if sys.argv[1] == "local":
        print(local(b, int(sys.argv[2])))
