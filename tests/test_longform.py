import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")


def load_tool(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


longform = load_tool("longform")

SEGMENTS = [{"from": 100, "to": 160}, {"from": 120, "to": 150, "speed": 0.5}, {"hold": 130, "sec": 1.0}]


def said(frame: int, who: int, text: str) -> dict:
    return {"frame": frame, "who": who, "text": text}


def overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def cat_box(cat) -> tuple:
    """The cat's body and the name draw_labels writes under it (3 px below the feet, 28 px high)."""
    return (cat.x - longform.CAT_HALF_W, cat.y - longform.HEAD_H, cat.x + longform.CAT_HALF_W, cat.y + 3 + 28)


class TimelineTest(unittest.TestCase):
    def test_segments_and_line_times(self):
        records = [said(130, 1, "가자"), said(50, 2, "먼저")]
        timeline = longform.plan({"fps": 60, "segments": SEGMENTS,
                                  "lines": [{"said": 0}, {"said": 0, "seg": 1}, {"said": 1}]}, records)
        self.assertEqual(timeline["frames"], 180)
        self.assertAlmostEqual(timeline["duration"], 3.0)
        self.assertEqual(longform.shown_frames(timeline)[70], (1, 125))
        self.assertAlmostEqual(timeline["lines"][0]["out_start"], 0.5)
        self.assertAlmostEqual(timeline["lines"][1]["out_start"], 1.0 + 20 / 60)
        self.assertEqual([d["said"] for d in timeline["dropped"]], [1])
        self.assertAlmostEqual(longform.frame_to_out(timeline["segments"], 130, seg=1), 1.0 + 20 / 60)
        # a line from before the segment it names shows at that segment's start
        pulled = longform.plan({"fps": 60, "segments": SEGMENTS, "lines": [{"said": 1, "seg": 0}]}, records)
        self.assertEqual([m["out_start"] for m in pulled["lines"]], [0.0])
        self.assertEqual(longform.frame_to_out(timeline["segments"], 50, seg=0), 0.0)

    def test_line_length_and_text(self):
        records = [said(100, 1, "하나"), said(100, 5, "주황이: 주황이: 가자")]
        timeline = longform.plan({"segments": SEGMENTS, "lines": [{"said": 0, "sec": 1.5}, {"said": 1}]}, records)
        first, second = timeline["lines"]
        self.assertAlmostEqual(first["out_end"] - first["out_start"], 1.5)
        self.assertEqual(second["text"], "가자")
        self.assertAlmostEqual(second["out_end"] - second["out_start"], 2.5 + 2 * 5 / 60)


class LayoutTest(unittest.TestCase):
    def test_three_close_speakers(self):
        pip = [1408, 688, 480, 360]
        fonts = longform.Fonts()
        bubbles = [longform.Bubble(n, n + 1, "다리가 생기면 다 같이 오른쪽으로 건너가요! 저는 여기서 고정할게요.", fonts)
                   for n in range(3)]
        cats = [longform.Cat(1260 + 65 * i, 880, True) for i in range(3)]
        cats += [longform.Cat(200 + 80 * i, 880, True) for i in range(5)]
        placed = longform.Layout(pip).step(bubbles, cats)
        self.assertEqual([p.bubble.key for p in placed], [0, 1, 2])
        pip_rect = (pip[0], pip[1], pip[0] + pip[2], pip[1] + pip[3])
        for i, p in enumerate(placed):
            x0, y0, x1, y1 = p.rect
            self.assertTrue(x0 >= 0 and y0 >= 0 and x1 <= 1920 and y1 <= 1080, p.rect)
            self.assertFalse(overlaps(p.rect, pip_rect), p.rect)
            for other in placed[i + 1:]:
                self.assertFalse(overlaps(p.rect, other.rect), (p.rect, other.rect))
            self.assertIsNotNone(p.tip)
            self.assertLessEqual(math.dist(p.tip, cats[p.bubble.who - 1].head), 16)
            for cat in cats:
                self.assertFalse(overlaps(p.rect, cat_box(cat)), (p.rect, cat_box(cat)))

    def test_moves_off_a_cat_that_comes_under_it(self):
        layout = longform.Layout([1408, 688, 480, 360])
        bubble = longform.Bubble(0, 1, "여기서 고정할게요.", longform.Fonts())
        cats = [longform.Cat(700, 880, True)] + [longform.Cat(100 + 70 * i, 880, True) for i in range(7)]
        (first,) = layout.step([bubble], cats)
        x0, y0, x1, y1 = first.rect
        cats[7] = longform.Cat((x0 + x1) / 2, (y0 + y1) / 2 + longform.HEAD_H / 2, True)
        for _ in range(5):
            (placed,) = layout.step([bubble], cats)
        self.assertFalse(overlaps(placed.rect, cat_box(cats[7])), (placed.rect, cat_box(cats[7])))
        self.assertLessEqual(math.dist(placed.tip, cats[0].head), 16)


class EndToEndTest(unittest.TestCase):
    def test_tool_writes_video_and_timeline(self):
        ffmpeg = longform.FFMPEG
        ffprobe = os.path.join(os.path.dirname(ffmpeg), os.path.basename(ffmpeg).replace("ffmpeg", "ffprobe"))
        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.join(tmp, "run")
            os.makedirs(run)
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=60:duration=2",
                            "-pix_fmt", "yuv420p", os.path.join(run, "video.mp4")], check=True)
            with open(os.path.join(run, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"models": {f"P{i}": "haiku" for i in range(1, 9)}, "rec_frame0": 99}, f)
            with open(os.path.join(run, "frames.jsonl"), "w", encoding="utf-8") as f:
                for n in range(100, 220):
                    cats = [[100 + 60 * i, 400, ""] for i in range(8)]
                    f.write(json.dumps({"f": n, "cam": [0, 0], "p": cats}) + "\n")
            with open(os.path.join(run, "events.jsonl"), "w", encoding="utf-8") as f:
                for frame, who, text in ((105, 1, "가자"), (120, 2, "빨강이: 좋아"), (150, 3, "기다려")):
                    f.write(json.dumps({"kind": "event", "frame": frame, "speaker": who, "said": text}) + "\n")
            edit = os.path.join(tmp, "edit.json")
            with open(edit, "w", encoding="utf-8") as f:
                json.dump({"run": "run", "lines": "all",
                           "segments": [{"from": 100, "to": 160, "tag": "처음"},
                                        {"from": 140, "to": 170, "speed": 0.5}, {"hold": 200, "sec": 0.5}]}, f)
            subprocess.run([sys.executable, os.path.join(TOOLS, "longform.py"), edit], check=True)
            with open(os.path.join(tmp, "edit.timeline.json"), encoding="utf-8") as f:
                timeline = json.load(f)
            probe = subprocess.run([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
                                    "-show_entries", "stream=width,height,nb_read_frames", "-of", "json",
                                    os.path.join(tmp, "edit.mp4")], check=True, capture_output=True, text=True)
            stream = json.loads(probe.stdout)["streams"][0]
            self.assertEqual((stream["width"], stream["height"]), (1920, 1080))
            self.assertLessEqual(abs(int(stream["nb_read_frames"]) - timeline["frames"]), 1)
            self.assertEqual(len(timeline["lines"]), 3)


if __name__ == "__main__":
    unittest.main()
