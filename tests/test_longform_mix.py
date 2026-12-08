import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from test_longform import TOOLS, load_tool

mix = load_tool("longform_mix")

FFMPEG = mix.FFMPEG
FFPROBE = os.path.join(os.path.dirname(FFMPEG), os.path.basename(FFMPEG).replace("ffmpeg", "ffprobe"))
PIP_BOX = [1408, 688, 480, 360]


def ffmpeg(*args) -> subprocess.CompletedProcess:
    return subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-y", *args], check=True, capture_output=True)


def colour_video(path: str, colour: str, seconds: float, size: str = "1920x1080"):
    ffmpeg("-f", "lavfi", "-i", f"color={colour}:size={size}:rate=30:duration={seconds}", "-pix_fmt", "yuv420p", path)


def pink_noise(path: str, seconds: float):
    ffmpeg("-f", "lavfi", "-i", f"anoisesrc=color=pink:duration={seconds}:amplitude=0.3:seed=1", "-ar", "48000", path)


def write_json(path: str, value: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f)


def run_tool(folder: str, seconds: float, lines: list, config: dict, *options) -> str:
    colour_video(os.path.join(folder, "video.mp4"), "black", seconds)
    write_json(os.path.join(folder, "timeline.json"), {
        "fps": 30, "frames": round(seconds * 30), "duration": seconds,
        "segments": [{"i": 0, "out_start": 0.0, "out_end": seconds}], "lines": lines, "dropped": [],
        "pip_box": PIP_BOX})
    write_json(os.path.join(folder, "mix.json"), {"video": "video.mp4", "timeline": "timeline.json", **config})
    out = os.path.join(folder, "out.mp4")
    subprocess.run([sys.executable, os.path.join(TOOLS, "longform_mix.py"), os.path.join(folder, "mix.json"),
                    "--out", out, *options], check=True)
    return out


def rms_db(path: str, start: float, end: float) -> float:
    log = ffmpeg("-i", path, "-af", f"atrim=start={start}:end={end},astats", "-f", "null", "-").stderr.decode()
    return float(re.findall(r"RMS level dB: (\S+)", log)[-1])


def frame_at(path: str, second: float) -> np.ndarray:
    raw = ffmpeg("-ss", str(second), "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-").stdout
    return np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3).astype(int)


class TimeTest(unittest.TestCase):
    TIMELINE = {"segments": [{"i": 0, "out_start": 0.0, "out_end": 2.0}, {"i": 1, "out_start": 2.0, "out_end": 4.0}],
                "lines": [{"said": 3, "out_start": 0.8}, {"said": 5, "out_start": 2.4}],
                "dropped": [{"said": 4, "reason": "not played"}]}

    def test_three_ways_to_name_a_time(self):
        self.assertAlmostEqual(mix.start_time({"at": 1.5}, self.TIMELINE), 1.5)
        self.assertAlmostEqual(mix.start_time({"seg": 1, "offset": 0.5}, self.TIMELINE), 2.5)
        self.assertAlmostEqual(mix.start_time({"said": 5, "offset": -0.2}, self.TIMELINE), 2.2)

    def test_unknown_line_and_two_ways_at_once_are_errors(self):
        with self.assertRaisesRegex(ValueError, "said 4.*dropped"):
            mix.start_time({"said": 4}, self.TIMELINE)
        with self.assertRaisesRegex(ValueError, "said 9.*not dropped"):
            mix.start_time({"said": 9}, self.TIMELINE)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            mix.start_time({"at": 1.0, "seg": 0}, self.TIMELINE)


class SoundTest(unittest.TestCase):
    def test_loudness_order_and_ducking(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, seconds in (("voice.wav", 2), ("dub.wav", 1.5), ("bgm.wav", 2)):
                pink_noise(os.path.join(tmp, name), seconds)
            stems = os.path.join(tmp, "stems")
            out = run_tool(tmp, 6, [{"said": 0, "out_start": 3.5, "out_end": 5.0}], {
                "voice": [{"file": "voice.wav", "at": 1.0}], "dub": [{"said": 0, "file": "dub.wav"}],
                "bgm": [{"file": "bgm.wav", "loop": True}]}, "--stems", stems, "--report")

            log = ffmpeg("-i", out, "-af", "ebur128=peak=true", "-f", "null", "-").stderr.decode()
            summary = log[log.rindex("Summary:"):]
            self.assertAlmostEqual(float(re.search(r"I:\s+(\S+) LUFS", summary)[1]), -14, delta=1)
            self.assertLessEqual(float(re.search(r"Peak:\s+(\S+) dBFS", summary)[1]), -1.0)

            voice = rms_db(os.path.join(stems, "voice.wav"), 1.3, 2.7)
            dub = rms_db(os.path.join(stems, "dub.wav"), 3.7, 4.8)
            bgm = rms_db(os.path.join(stems, "bgm.wav"), 5.2, 5.9)
            self.assertGreaterEqual(voice, dub + 4)
            self.assertGreaterEqual(dub, bgm + 4)
            self.assertLessEqual(rms_db(os.path.join(stems, "bgm.wav"), 1.3, 2.7), bgm - 6)

            probe = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                                    "stream=codec_type,codec_name,sample_rate,channels,duration", "-of", "json", out],
                                   check=True, capture_output=True, text=True)
            streams = json.loads(probe.stdout)["streams"]
            audio = [s for s in streams if s["codec_type"] == "audio"]
            self.assertEqual([(s["codec_name"], s["sample_rate"], s["channels"]) for s in audio], [("aac", "48000", 2)])
            self.assertAlmostEqual(float(audio[0]["duration"]), 6.0, delta=0.05)

            with open(os.path.join(tmp, "out.mix.json"), encoding="utf-8") as f:
                report = json.load(f)
            self.assertLessEqual(report["final"]["true_peak"], -1.0)
            self.assertEqual([(c["layer"], c["start"], c["end"]) for c in report["clips"]],
                             [("bgm", 0.0, 6.0), ("dub", 3.5, 5.0), ("voice", 1.0, 3.0)])


class PipTest(unittest.TestCase):
    def test_idle_clip_and_rounded_bordered_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            colour_video(os.path.join(tmp, "idle.mp4"), "red", 1, "640x360")
            colour_video(os.path.join(tmp, "talk.mp4"), "blue", 1, "360x360")
            out = run_tool(tmp, 3, [], {"pip": {"idle": "idle.mp4", "clips": [{"file": "talk.mp4", "at": 1.0}]}})
            x0, y0, w, h = PIP_BOX
            for second, colour in ((0.5, (255, 0, 0)), (1.5, (0, 0, 255)), (2.5, (255, 0, 0))):
                frame = frame_at(out, second)
                self.assertLess(np.abs(frame[y0 + h // 2, x0 + w // 2] - colour).max(), 40, second)
                self.assertLess(frame[100, 100].max(), 20)
                corner = frame[y0 + 3, x0 + 3]
                for pip_colour in ((255, 0, 0), (0, 0, 255)):
                    self.assertGreater(np.abs(corner - pip_colour).max(), 100, corner)
                self.assertGreater(frame[y0 + h // 2, x0 + 3].min(), 215)


if __name__ == "__main__":
    unittest.main()
