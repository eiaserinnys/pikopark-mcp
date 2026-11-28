"""Discovery helper: snapshot actors' memory, do something, diff.
Usage as a module: snap = Snapper(b); A = snap.take(addrs, size); ...; snap.diff(A, B)"""
import json, os, struct, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge


def actors(b):
    return json.loads(b.cmd("actors"))


def raw(b, addr, n):
    out = bytearray()
    for off in range(0, n, 4096):
        r = b.cmd(f"read {addr + off:x} {min(4096, n - off)}")
        if not r.startswith("ok"):
            break
        out += bytes.fromhex(r[3:])
    return bytes(out)


def diff(A, B, label="", show=60, floats=True):
    n = 0
    for o in range(0, min(len(A), len(B)) - 3, 4):
        if A[o:o + 4] != B[o:o + 4]:
            i0, i1 = struct.unpack_from("<i", A, o)[0], struct.unpack_from("<i", B, o)[0]
            f0, f1 = struct.unpack_from("<f", A, o)[0], struct.unpack_from("<f", B, o)[0]
            fs = f" | {f0:.3f} -> {f1:.3f}" if floats and all(1e-4 < abs(v) < 1e6 or v == 0 for v in (f0, f1)) else ""
            print(f"  {label}+{o:#05x}: {i0} -> {i1}{fs}")
            n += 1
            if n >= show:
                print("  ..."); break
    return n


def teleport(b, addr, x, y):
    """Discovery only: move an actor by writing every copy of its position (+0x44 and the copies that
    hold the same x in the first 0x400 bytes)."""
    d = raw(b, addr, 0x400)
    x0 = struct.unpack_from("<f", d, 0x44)[0]
    offs = [o for o in range(0, 0x400, 4) if abs(struct.unpack_from("<f", d, o)[0] - x0) < 0.01 and o + 8 <= 0x400]
    for o in offs:
        b.cmd(f"write {addr + o:x} {struct.pack('<ff', x, y).hex()}")
    return offs
