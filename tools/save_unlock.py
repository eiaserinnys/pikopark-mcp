"""Open every world stage by marking it cleared in the save file (docs/notes.md, "세이브").

usage: save_unlock.py [--restore BACKUP]

The game must be closed (it reads the save when it starts). A copy of the save is kept in re/save/ first.
Stages already cleared keep their real record; the others get "8 players, cleared, 10:00.000".
Run the game from its exe (tools/restart_game.ps1), not through Steam, so Steam Cloud does not bring the
old save back."""
import argparse
import datetime
import os
import re
import shutil
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDS, SLOTS, SLOT_8P = 8332, 10, 7      # record i of stage s: RECORDS + 20 * (SLOTS * s + i); 8 players: slot 7


def game_dir() -> str:
    return subprocess.run(["powershell", "-NoProfile", "-File", os.path.join(ROOT, "tools", "gamedir.ps1")],
                          capture_output=True, text=True, check=True).stdout.strip()


def world_stage_indexes() -> list[int]:
    src = open(os.path.join(ROOT, "re", "lua", "_worlds.lua"), encoding="utf-8").read()
    worlds = re.finditer(r'^\s*\{\s*"[A-Z][A-Z0-9 !?]+?"\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\{([^}]*)\}', src, re.M)
    return sorted({int(x) for m in worlds for x in re.findall(r"\d+", m.group(1))})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--restore", help="put this backup back as the save")
    a = ap.parse_args()
    if subprocess.run(["tasklist", "/FI", "IMAGENAME eq pico_park.exe"], capture_output=True, text=True).stdout.count("pico_park.exe"):
        sys.exit("close the game first (it reads the save when it starts)")
    save = os.path.join(game_dir(), "save", "userdata.sav")
    os.makedirs(os.path.join(ROOT, "re", "save"), exist_ok=True)
    backup = os.path.join(ROOT, "re", "save", "userdata-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".sav")
    shutil.copyfile(save, backup)
    print("backup:", backup)
    if a.restore:
        shutil.copyfile(a.restore, save)
        print("restored", a.restore)
        return
    d = bytearray(open(save, "rb").read())
    written = 0
    for s in world_stage_indexes():
        o = RECORDS + 20 * (SLOTS * s + SLOT_8P)
        f = struct.unpack_from("<5i", d, o)
        if f[2] == 1:
            continue
        struct.pack_into("<5i", d, o, 0, 8, 1, 600000, 0)
        written += 1
    open(save, "wb").write(d)
    print(f"marked {written} stages cleared")


if __name__ == "__main__":
    main()
