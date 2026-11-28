"""Recorder smoke test: record while stepping with long pauses between steps; the video must have no gaps."""
import os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from piko import Bridge, FFMPEG, ROOT, code

out = os.path.join(ROOT, "scratch", "rec_test.mp4")
b = Bridge()
print(b.cmd("pause"))
print(b.cmd(f"rec 60 {FFMPEG} | {out}"))
print(b.cmd("step 60"))
time.sleep(2)                       # "thinking": the game waits, the video must not show it
print(b.cmd(f"keys {code('enter')}"))
print(b.cmd("step 6"))
print(b.cmd("keys"))
print(b.cmd("step 120"))
time.sleep(2)
print(b.cmd("step 60"))
print(b.cmd("recstop"))
print(b.cmd("stats"))
