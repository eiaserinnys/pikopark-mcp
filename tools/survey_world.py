"""Put the stage surveys of one world (scratch/survey/W-S/survey-W-S.html, made by stage_survey.py) into
one page for review: scratch/survey/world-W.html.

usage: survey_world.py W"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    w = int(sys.argv[1])
    base = os.path.join(ROOT, "scratch", "survey")
    files = sorted(glob.glob(os.path.join(base, f"{w}-*", f"survey-{w}-*.html")),
                   key=lambda p: int(re.search(rf"survey-{w}-(\d+)", p).group(1)))
    style = ""
    bodies = []
    for f in files:
        t = open(f, encoding="utf-8").read()
        style = style or re.search(r"<style>.*?</style>", t, re.S).group(0)
        body = re.search(r"<body>(.*)</body>", t, re.S).group(1)
        name = os.path.basename(f)[len("survey-"):-len(".html")]
        bodies.append(f"<section id='s{name}'>{body}</section><hr>")
    nav = " · ".join(f"<a href='#s{os.path.basename(f)[7:-5]}'>{os.path.basename(f)[7:-5]}</a>" for f in files)
    out = os.path.join(base, f"world-{w}.html")
    open(out, "w", encoding="utf-8").write(
        f"<html><head><meta charset='utf-8'><title>world {w}</title>{style}</head><body>"
        f"<h1>world {w}: screen vs. text</h1><p>{nav}</p>" + "\n".join(bodies) + "</body></html>")
    print(out, f"({len(files)} stages)")


if __name__ == "__main__":
    main()
