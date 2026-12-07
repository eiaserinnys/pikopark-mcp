import importlib.util
import os
import sys
import unittest

from PIL import Image, ImageDraw

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")


def load_tool(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


video = load_tool("coop_video")
panel = load_tool("coop_panel")

NAMES = {"fable": "Fable", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "astra": "Astra",
         "sol": "Sol", "terra": "Terra", "carbon": "Carbon", "neon": "Neon"}
MODELS = ["fable", "opus", "sonnet", "astra", "sol", "terra", "carbon", "neon"]
GAME_BOX = (0, 656, 1080, 1264)
CHAT_BOX = (0, 1264, 1080, 1920)
BACKGROUND = (0, 0, 0)


def colors_in(image: Image.Image, box) -> set:
    return {color for _, color in image.crop(box).getcolors(maxcolors=1 << 20)}


def said(seconds: float, who: int, text: str) -> dict:
    return {"frame": int(seconds * 60), "who": who, "text": text}


class VideoLayoutTest(unittest.TestCase):
    def test_model_names(self):
        for tool in (video, panel):
            for key, name in NAMES.items():
                with self.subTest(tool=tool.__name__, key=key):
                    self.assertEqual(tool.MODEL_NAME.get(key), name)

    def test_vertical_places_game_in_the_middle(self):
        color = (200, 30, 90)
        game = Image.new("RGB", (1280, 720), color)
        out = video.compose_vertical(game, "1-2", "PICO PARK", MODELS, [], video.VerticalFonts())
        self.assertEqual(out.size, (1080, 1920))
        self.assertEqual(colors_in(out, GAME_BOX), {color})
        self.assertEqual(colors_in(out, CHAT_BOX), {BACKGROUND})

    def test_chat_keeps_the_latest_four_of_twenty_seconds(self):
        records = [said(95, 5, "e"), said(70, 1, "a"), said(99, 6, "f"),
                   said(81, 2, "b"), said(90, 4, "d"), said(85, 3, "c")]
        entries = video.chat_entries(records, MODELS, 100 * 60)
        self.assertEqual([e.text for e in entries], ["c", "d", "e", "f"])
        self.assertEqual([e.name for e in entries], ["Sonnet", "Astra", "Sol", "Terra"])
        self.assertEqual([e.text for e in video.chat_entries(records, MODELS, 112 * 60)], ["e", "f"])
        game = Image.new("RGB", (1280, 720))
        out = video.compose_vertical(game, "1-2", "PICO PARK", MODELS, entries, video.VerticalFonts())
        self.assertGreater(len(colors_in(out, CHAT_BOX) - {BACKGROUND}), 0)

    def test_chat_drops_only_the_speakers_own_nick(self):
        records = [said(1, 1, "파랑이: 오른쪽으로 가자"), said(2, 7, "보라 건넜어요"), said(3, 2, "노랑이: 기다려")]
        entries = video.chat_entries(records, MODELS, 5 * 60)
        self.assertEqual([e.text for e in entries], ["오른쪽으로 가자", "보라 건넜어요", "노랑이: 기다려"])

    @unittest.skipUnless(os.environ.get("PIKOPARK_SAMPLE_OUT"), "PIKOPARK_SAMPLE_OUT is not set")
    def test_write_sample(self):
        path = os.environ["PIKOPARK_SAMPLE_OUT"]
        game = Image.new("RGB", (1280, 720), (246, 242, 232))
        draw = ImageDraw.Draw(game)
        draw.rectangle([0, 650, 1280, 720], fill=(110, 90, 80))
        fonts = video.Fonts()
        for i, model in enumerate(MODELS):
            x = 150 + 140 * i
            draw.rectangle([x - 30, 580, x + 30, 650], fill=video.FILL[i], outline=video.OUTLINE[i], width=4)
            video.draw_label(draw, video.MODEL_NAME[model], x, 650, i + 1, fonts)
        records = [said(1, 1, "파랑이: 열쇠는 내가 가져갈게. 문 앞에서 기다려 줘!"),
                   said(4, 4, "좋아, 나는 오른쪽 발판을 누르고 있을게."),
                   said(7, 6, "잠깐, 다리가 짧아서 한 명이 더 올라타야 건널 수 있어. 보라랑 하양이는 내 위로 올라와."),
                   said(9, 8, "올라갈게. 셋 세고 같이 뛰자!")]
        entries = video.chat_entries(records, MODELS, 10 * 60)
        out = video.compose_vertical(game, "1-2", "PICO PARK", MODELS, entries, video.VerticalFonts())
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        out.save(path)


if __name__ == "__main__":
    unittest.main()
