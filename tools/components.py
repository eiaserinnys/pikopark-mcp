"""Dump an actor's component list (+0x3d0 array, count +0x3c4): class of each component and a raw copy,
so two moments can be compared. usage: components.py CLASS [tag]   (saves scratch/comp_<CLASS>_<tag>.json)"""
import json, os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, ROOT
from re_diff import actors, raw


def vtables(b):
    vt = {}
    for tok in b.cmd("vtables")[3:].split():
        name, rest = tok.rsplit("@", 1); vt[int(rest.split("+")[0], 16)] = name
    return vt


def components(b, addr, vt, size=0x400):
    d = raw(b, addr, 0x3e0)
    n = struct.unpack_from("<i", d, 0x3c4)[0]
    arr = struct.unpack_from("<Q", d, 0x3d0)[0]
    out = []
    if 0 < n < 64 and arr:
        ptrs = struct.unpack_from(f"<{n}Q", raw(b, arr, 8 * n))
        for p in ptrs:
            cd = raw(b, p, size)
            out.append({"addr": hex(p), "cls": vt.get(struct.unpack_from("<Q", cd, 0)[0], "?"), "hex": cd.hex()})
    return out


if __name__ == "__main__":
    cls, tag = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "a"
    b = Bridge(); b.cmd("pause"); vt = vtables(b)
    j = actors(b)
    res = []
    for a in j["actors"]:
        if a["c"] == cls:
            comps = components(b, int(a["a"], 16), vt)
            res.append({"actor": a, "obj": raw(b, int(a["a"], 16), 0x1000).hex(), "components": comps})
            print(a["n"], a["a"], [c["cls"] for c in comps])
    json.dump(res, open(os.path.join(ROOT, "scratch", f"comp_{cls}_{tag}.json"), "w"))
