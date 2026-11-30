"""Carve the embedded Lua scripts out of pico_park.exe (plain text in the image; comments are UTF-8 Japanese).

The exe holds several copies of the stage scripts (an archive area around 0x48xxxx, a block of files glued
together around 0x4cxxxx, another area around 0x96xxxx); some copies are cut short. Every text run is split
at each `name = Stage.New` line, and each piece is saved as re/lua/<name>@<offset>.lua; the loader
(pikopark/stages.py) uses the first copy, by offset, that runs. Other scripts keep chunk_<offset>.lua.
The stage list / world table script (`stageList = {...}`, `world = {...}`) is saved as _worlds.lua,
unless one is already there (files in `keep` survive a re-extraction)."""
import os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "re", "bin", "pico_park.exe")
out = os.path.join(ROOT, "re", "lua")
keep = {"_worlds.lua", "_stagelist.lua"}
if os.path.isdir(out):
    for f in os.listdir(out):
        if f not in keep:
            os.remove(os.path.join(out, f))
os.makedirs(out, exist_ok=True)
data = open(exe, "rb").read()
n = 0
worlds = os.path.join(out, "_worlds.lua")
for m in re.finditer(rb"[^\x00-\x08\x0b\x0c\x0e-\x1f]{200,}", data):   # text incl. UTF-8
    txt = m.group()
    if not os.path.exists(worlds) and re.search(rb"^stageList\s*=", txt, re.M) and re.search(rb"^world\s*=", txt, re.M):
        with open(worlds, "w", encoding="utf-8", newline="") as f:
            f.write(txt.decode("utf-8", "replace"))
        print(f"_worlds.lua <- offset {m.start():08x}")
        n += 1
    if not any(k in txt for k in (b"Stage.New", b"function", b"MC_NON", b".map.table")):
        continue
    t = txt.decode("utf-8", "replace")
    starts = [mm.start() for mm in re.finditer(r"^(\w+)\s*=\s*Stage\.New", t, re.M)]
    if not starts:
        with open(os.path.join(out, f"chunk_{m.start():08x}.lua"), "w", encoding="utf-8", newline="") as f:
            f.write(t)
        n += 1
        continue
    if starts[0] > 0:
        with open(os.path.join(out, f"chunk_{m.start():08x}.lua"), "w", encoding="utf-8", newline="") as f:
            f.write(t[:starts[0]])
        n += 1
    for a, b in zip(starts, starts[1:] + [len(t)]):
        piece = t[a:b]
        name = re.match(r"(\w+)", piece).group(1)
        off = m.start() + len(t[:a].encode("utf-8"))
        with open(os.path.join(out, f"{name}@{off:08x}.lua"), "w", encoding="utf-8", newline="") as f:
            f.write(piece)
        n += 1
print(n, "files ->", out)
