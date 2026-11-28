"""Talk to the in-game bridge (\\\\.\\pipe\\pikoagent).

usage:
  piko.py ping | stats
  piko.py keys [NAME ...]            hold keys (names below or DIK numbers); no names = release all
  piko.py tap NAME [--ms 120]        press and release
  piko.py step N | pause | run       frame gate
  piko.py rec OUT.mp4 [--fps 60] | recstop
  piko.py shot OUT.png               save the next frame (lets one frame through when parked)
  piko.py press NAME... [--frames 6] [--after 30]   gated: hold keys for N frames, release, run M more
"""
import sys, time, argparse, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG = os.path.join(ROOT, "bin", "ffmpeg.exe")

DIK = {"esc": 0x01, "enter": 0x1C, "space": 0x39, "up": 0xC8, "down": 0xD0, "left": 0xCB, "right": 0xCD,
       "z": 0x2C, "x": 0x2D, "c": 0x2E, "a": 0x1E, "s": 0x1F, "d": 0x20, "w": 0x11, "backspace": 0x0E, "tab": 0x0F}


class Bridge:
    def __init__(self):
        self.f = open(r"\\.\pipe\pikoagent", "r+b", buffering=0)

    def cmd(self, line: str) -> str:
        self.f.write((line + "\n").encode())
        out = bytearray()
        while not out.endswith(b"\n"):
            chunk = self.f.read(65536)   # one ReadFile: returns what the pipe has
            if not chunk:
                raise ConnectionError("bridge closed")
            out += chunk
        return out.decode().rstrip("\n")


def shot(b: "Bridge", out: str) -> str:
    out = os.path.abspath(out)
    bmp = out.rsplit(".", 1)[0] + ".bmp"
    r = b.cmd(f"shot {bmp}")
    if r.startswith("ok") and not out.lower().endswith(".bmp"):
        from PIL import Image
        Image.open(bmp).convert("RGB").save(out)
        os.remove(bmp)
    return r


def code(k: str) -> int:
    return DIK[k.lower()] if k.lower() in DIK else int(k, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("op")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--ms", type=int, default=120)
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("--after", type=int, default=30)
    a = ap.parse_args()
    b = Bridge()
    if a.op in ("ping", "stats", "pause", "run", "recstop", "steamin"):
        print(b.cmd(a.op))
    elif a.op == "step":
        print(b.cmd(f"step {int(a.args[0]) if a.args else 1}"))
    elif a.op == "rec":
        print(b.cmd(f"rec {a.fps} {FFMPEG} | {os.path.abspath(a.args[0])}"))
    elif a.op in ("pads", "pad", "padclear", "vtables", "census", "read", "findptr"):
        print(b.cmd(" ".join([a.op] + a.args)))
    elif a.op == "shot":
        print(shot(b, a.args[0]))
    elif a.op == "press":
        print(b.cmd("keys " + " ".join(str(code(k)) for k in a.args)))
        print(b.cmd(f"step {a.frames}"))
        print(b.cmd("keys"))
        print(b.cmd(f"step {a.after}"))
    elif a.op == "keys":
        print(b.cmd("keys " + " ".join(str(code(k)) for k in a.args)))
    elif a.op == "tap":
        for k in a.args:
            b.cmd(f"keys {code(k)}"); time.sleep(a.ms / 1000); b.cmd("keys"); time.sleep(0.15)
        print("ok")
    else:
        sys.exit("unknown op")


if __name__ == "__main__":
    main()
