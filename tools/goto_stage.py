"""From the title: N-pad local game -> everyone into the door -> WORLD -> world W -> stage S.
Each phase checks the game's current Seq (from memory) and retries the title phase if the menu did
not open (right after launch the title ignores input for a while)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge
from nav import press
from enter_door import enter_all

SELECT = 1


def seq(b):
    return json.loads(b.cmd("actors"))["seq"]


def goals(b):
    return [a for a in json.loads(b.cmd("actors"))["actors"] if a["c"] == "Goal"]


def pad_select(b, after):
    b.cmd("padbits 1"); b.cmd("step 6"); b.cmd("padbits 0"); return b.cmd(f"step {after}")


def to_door_room(b, n):
    """Title -> menu (pad Start = Action_Menu; the title shows PRESS START BUTTON once pads exist) ->
    LOCAL PLAY MODE -> N PLAYERS GAME -> YES. The title stage has a (closed) Goal all along, so there is
    no cheap check for success here; enter_all() tells (players reach the 'clear' state)."""
    for attempt in range(1):
        b.cmd("padbits 64"); b.cmd("step 6"); b.cmd("padbits 0"); b.cmd("step 60")
        press(b, "space", after=60)
        for _ in range(n - 2):
            press(b, "d", after=20)
        press(b, "space", after=60)
        press(b, "a", after=10)
        press(b, "space", after=150)
    return True


def goto(b, n=8, world=1, stage=1):
    b.cmd("pause")
    if seq(b) == "SeqTitle":
        if not to_door_room(b, n):
            return "could not open the local-play menu"
        print(enter_all(b)); b.cmd("step 120")
    if seq(b) == "SeqMainMenu":
        pad_select(b, 120)                      # WORLD
    # world select: world 1 is selected first; move right (world-1) times
    for _ in range(world - 1):
        b.cmd("padbits 32"); b.cmd("step 6"); b.cmd("padbits 0"); b.cmd("step 20")
    pad_select(b, 120)
    for _ in range(stage - 1):
        b.cmd("padbits 32"); b.cmd("step 6"); b.cmd("padbits 0"); b.cmd("step 20")
    pad_select(b, 300)
    return "seq=%s" % seq(b)


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    w = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    st = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    print(goto(Bridge(), n, w, st))
