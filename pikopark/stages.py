"""Stage definitions, read by running the game's own Lua stage scripts (re/lua, from tools/extract_lua.py)
in a sandboxed Lua (lupa): the common chunk defines Stage.New/Map.New and the MC_* chip codes, then
every stage script fills its table (map size, chip size, scale, map.table[N], createTable[N]).

map.table is column-major: index = col * height + row (each source line is one column, top to bottom).
Some stages have per-player-count tables (table4/table6/table8...) instead of / besides `table`."""
from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field

from lupa import LuaRuntime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LUA_DIR = os.path.join(ROOT, "re", "lua")
EMPTY = 1  # MC_NON

# Names of the MC_* chips, for the map legend (filled from the common chunk).
MC_NAMES: dict[int, str] = {}
LOAD_REPORT: dict = {}


def common_file() -> str:
    for f in sorted(glob.glob(os.path.join(LUA_DIR, "chunk_*.lua"))):
        t = open(f, encoding="utf-8").read()
        if "STAGE_COMMON_LUA = 1" in t and "Stage = {" in t:
            return f
    raise FileNotFoundError("stage_common chunk not found (run tools/extract_lua.py)")


@dataclass
class Placed:
    cls: str
    name: str
    x: float
    y: float
    params: list = field(default_factory=list)
    cond: int = 0      # 2nd createTable field: 0 always; -k only with <= k players; +k only with >= k players

    def applies(self, players: int) -> bool:
        return self.cond == 0 or (self.cond < 0 and players <= -self.cond) or (self.cond > 0 and players >= self.cond)


@dataclass
class StageDef:
    name: str
    width: int
    height: int
    chip: float
    scale: float
    tables: dict[int, list[int]]          # player count (0 = default `table`) -> chips
    placed: dict[int, list[Placed]]       # player count (0 = default createTable) -> placements
    stype: int = 1

    def table_for(self, players: int) -> list[int] | None:
        if players in self.tables:
            return self.tables[players]
        if 0 in self.tables:
            return self.tables[0]
        # nearest larger, then smaller
        for k in sorted(self.tables):
            if k >= players:
                return self.tables[k]
        return self.tables[max(self.tables)] if self.tables else None

    def placed_for(self, players: int) -> list[Placed]:
        if players in self.placed:
            return [p for p in self.placed[players] if p.applies(players)]
        return [p for p in self.placed.get(0, []) if p.applies(players)]

    def map_rects(self, players: int) -> list[tuple[int, int, int, int]]:
        """Map edits by "MapRect" rows (col, bottom row, width, height): chips filled with terrain. Seen in
        2-1 with 8 players: MapRect 29 9 4 5 makes x 1392..1584 ground (top y 240) where the table has a hole."""
        out = []
        for p in self.placed_for(players):
            if p.cls == "MapRect" and len(p.params) >= 4:
                c, r, w, h = (int(v) for v in p.params[:4])
                out.append((c, r - h + 1, c + w - 1, r))
        return out

    def chip_at(self, col: int, row: int, players: int = 8) -> int:
        t = self.table_for(players)
        if t is None or not (0 <= col < self.width and 0 <= row < self.height):
            return 0
        key = ("_mr", players)
        rects = self.__dict__.get(key)
        if rects is None:
            rects = self.__dict__[key] = self.map_rects(players)
        for c0, r0, c1, r1 in rects:
            if c0 <= col <= c1 and r0 <= row <= r1:
                return 2                        # filled (any chip but MC_NON)
        i = col * self.height + row
        return t[i] if i < len(t) else 0


_ZERO_PROXY = r"""
local zero = {}
local mt = {}
mt.__index = function() return zero end
mt.__call = function() return zero end
for _, k in ipairs({"__add","__sub","__mul","__div","__mod","__pow","__unm","__idiv","__concat"}) do
  mt[k] = function() return 0 end
end
setmetatable(zero, mt)
setmetatable(_G, {__index = function(_, k) return zero end})
"""


def _lua_list(t) -> list:
    if t is None:
        return []
    out, i = [], 1
    while True:
        v = t[i]
        if v is None:
            break
        out.append(v); i += 1
    return out


def _clean(src: str) -> str:
    """Cut what follows the script's last closing brace: in some copies the next asset of the exe is glued on
    ("OggS..." of a sound file), which made time_limit01, bowwow01 and traffic_light01 fail to load."""
    k = src.find("OggS")
    if k >= 0:
        src = src[:k]
    k = src.rfind("}")
    if k >= 0 and re.search(r"[^\s;]", re.sub(r"--[^\n]*", "", src[k + 1:])):
        return src[:k + 1] + "\n"
    return src


def _new_format(stage) -> bool:
    """createTable rows in the current layout {0, cond, "Class", name, x, y, ...}. Some exe copies are old-engine
    scripts {0, "Class", name, x, y, ...} (2-1 stage_constraint01 @009628a0): their rows misparse."""
    try:
        t = stage["createTable"]
        first = t[1] if t is not None else None
        if first is None:
            return True
        return isinstance(first[2], (int, float)) and isinstance(first[3], str)
    except Exception:
        return True


def load_all() -> dict[str, StageDef]:
    lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False)
    g = lua.globals()
    for name in ("io", "os", "debug", "package", "require", "dofile", "loadfile"):
        g[name] = None
    lua.execute(open(common_file(), encoding="utf-8").read())
    for k, v in g.items():
        if isinstance(k, str) and k.startswith("MC_") and isinstance(v, (int, float)):
            MC_NAMES[int(v)] = k
    lua.execute(_ZERO_PROXY)
    copies: dict[str, list[str]] = {}
    for f in sorted(glob.glob(os.path.join(LUA_DIR, "stage_*@*.lua")), key=lambda f: f.rsplit("@", 1)[1]):
        copies.setdefault(os.path.basename(f).split("@")[0], []).append(f)
    source: dict[str, str] = {}
    pending = sorted(copies)
    for _ in range(4):   # the first copy (by offset) that runs and has the current row layout wins;
        failed = []      # retry: scripts may read other stages
        for name in pending:
            fallback = None
            for f in copies[name]:
                try:
                    src = _clean(open(f, encoding="utf-8", errors="replace").read())
                    lua.execute(src)
                except Exception:
                    continue
                if _new_format(g[name]):
                    source[name] = os.path.basename(f)
                    break
                fallback = fallback or (f, src)
            else:
                if fallback:             # only old-layout copies: keep the first one
                    lua.execute(fallback[1])
                    source[name] = os.path.basename(fallback[0])
                else:
                    failed.append(name)
        if len(failed) == len(pending):
            break
        pending = failed
    LOAD_REPORT.clear()
    LOAD_REPORT.update({"source": source, "failed": pending})
    stages: dict[str, StageDef] = {}
    for k, v in list(g.items()):
        if not (isinstance(k, str) and k.startswith("stage_")):
            continue
        try:
            m = v["map"]
            if m is None or not m["width"]:
                continue
            tables, placed = {}, {}
            for key, val in m.items():
                mm = re.fullmatch(r"table(\d*)", str(key))
                if mm and val is not None and not isinstance(val, (int, float)):
                    tables[int(mm.group(1) or 0)] = [int(x) if isinstance(x, (int, float)) else 0 for x in _lua_list(val)]
            for key, val in v.items():
                mm = re.fullmatch(r"createTable(\d*)", str(key))
                if mm and val is not None and not isinstance(val, (int, float)):
                    rows = []
                    for e in _lua_list(val):
                        f_ = _lua_list(e)
                        if len(f_) >= 6 and isinstance(f_[2], str):
                            def num(x):
                                return float(x) if isinstance(x, (int, float)) else 0.0
                            rows.append(Placed(f_[2], str(f_[3]), num(f_[4]), num(f_[5]), f_[6:],
                                               int(f_[1]) if isinstance(f_[1], (int, float)) else 0))
                    placed[int(mm.group(1) or 0)] = rows
            stages[k] = StageDef(k, int(m["width"]), int(m["height"]), float(m["chipSize"] or 32),
                                 float(v["scale"] or 1.0) if isinstance(v["scale"], (int, float)) else 1.0,
                                 tables, placed, int(v["type"]) if isinstance(v["type"], (int, float)) else 1)
        except Exception:
            continue
    return stages


def world_table() -> list[tuple[str, list[str]]]:
    """[(world title, [stage names...])] in the game's order (from re/lua/_worlds.lua)."""
    src = open(os.path.join(LUA_DIR, "_worlds.lua"), encoding="utf-8").read()
    order = re.findall(r'^\s*\{\s*"(stage_\w+)"', src, re.M)
    worlds = []
    for m in re.finditer(r'^\s*\{\s*"([A-Z][A-Z0-9 !?]+?)"\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\{([^}]*)\}', src, re.M):
        idx = [int(x) for x in re.findall(r"\d+", m.group(2))]
        worlds.append((m.group(1).strip(), [order[i] if i < len(order) else f"#{i}" for i in idx]))
    return worlds


if __name__ == "__main__":
    st = load_all()
    print(len(st), "stages; failed:", LOAD_REPORT.get("failed"))
    for w, names in world_table():
        print(w, [(n, n in st) for n in names])
    s = st["stage_jump01"]
    print(s.name, s.width, s.height, s.chip, s.scale, list(s.tables), [(p.cls, p.x, p.y) for p in s.placed_for(8)][:12])
