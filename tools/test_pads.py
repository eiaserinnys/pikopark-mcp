"""Move each fake pad right for a moment and capture the character row, to see which cat each pad drives."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, ROOT, shot
from PIL import Image, ImageDraw

b = Bridge()
print(b.cmd("pause"))
rows = []
base = os.path.join(ROOT, "scratch", "pad_base.png"); shot(b, base)
rows.append(("base", Image.open(base).crop((0, 570, 1280, 680))))
for i in range(int(sys.argv[1]) if len(sys.argv) > 1 else 8):
    print(i, b.cmd(f"pad {i} Action_Right=1"), b.cmd("step 12"), b.cmd(f"pad {i} Action_Right=0"), b.cmd("step 10"))
    p = os.path.join(ROOT, "scratch", f"pad_{i}.png"); shot(b, p)
    rows.append((f"pad{i}", Image.open(p).crop((0, 570, 1280, 680))))
W = Image.new("RGB", (1280 + 70, 110 * len(rows)), "white")
d = ImageDraw.Draw(W)
for k, (name, im) in enumerate(rows):
    W.paste(im, (70, 110 * k)); d.text((5, 110 * k + 45), name, fill="black")
W.save(os.path.join(ROOT, "scratch", "pads_map.png"))
print("saved")
