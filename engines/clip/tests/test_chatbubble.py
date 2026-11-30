"""chatbubble: the Twitch-style chat pop-up drawn locally (font metrics + one ffmpeg call).

    python -m unittest tests.test_chatbubble -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import chatbubble  # noqa: E402
import common  # noqa: E402
from common import FFPROBE  # noqa: E402

ANTON = common.FONTS / "Anton-Regular.ttf"


def png_size(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,pix_fmt", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    s = json.loads(r.stdout)["streams"][0]
    return s["width"], s["height"], s["pix_fmt"]


class FontReader(unittest.TestCase):
    def setUp(self):
        self.font = chatbubble.Font(ANTON)

    def test_units_per_em_is_read(self):
        self.assertGreater(self.font.units_per_em, 0)

    def test_wide_letters_measure_wider(self):
        self.assertGreater(self.font.width("WWWW", 40), self.font.width("iiii", 40))

    def test_width_scales_with_size(self):
        self.assertAlmostEqual(self.font.width("Chatter", 80), 2 * self.font.width("Chatter", 40), places=6)

    def test_width_adds_up_per_character(self):
        self.assertAlmostEqual(self.font.width("ab", 40), self.font.width("a", 40) + self.font.width("b", 40))

    def test_space_has_a_width_and_empty_is_zero(self):
        self.assertGreater(self.font.width(" ", 40), 0)
        self.assertEqual(self.font.width("", 40), 0)

    def test_missing_glyph_still_counts(self):
        self.assertGreater(self.font.width("\U0001F600", 40), 0)   # emoji -> .notdef width


class FontChoice(unittest.TestCase):
    def test_segoe_bold_from_windir(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Fonts").mkdir()
            (Path(d) / "Fonts" / "segoeuib.ttf").write_bytes(b"x")
            with mock.patch.dict(os.environ, {"WINDIR": d}):
                self.assertEqual(chatbubble.font_path(), Path(d) / "Fonts" / "segoeuib.ttf")

    def test_falls_back_to_anton(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"WINDIR": d}):
                self.assertEqual(chatbubble.font_path(), ANTON)
        env = {k: v for k, v in os.environ.items() if k != "WINDIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(chatbubble.font_path(), ANTON)


class Fit(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(chatbubble, "font_path", return_value=ANTON)
        p.start()
        self.addCleanup(p.stop)

    def test_short_text_is_kept_whole(self):
        f = chatbubble.fit("me vader helpt HAHAHAHAH")
        self.assertEqual(f["text"], "me vader helpt HAHAHAHAH")
        self.assertEqual(f["lines"], ["me vader helpt HAHAHAHAH"])
        self.assertEqual(f["name"], "Chatter")
        self.assertEqual(f["height"], chatbubble.HEIGHT)
        font = chatbubble.Font(ANTON)
        want = (chatbubble.PAD_L + font.width("Chatter: me vader helpt HAHAHAHAH", chatbubble.FONT_SIZE)
                + chatbubble.PAD_R)
        self.assertLessEqual(abs(f["width"] - want), 2)

    def test_long_text_wraps_onto_more_lines_and_keeps_every_word(self):
        text = " ".join(f"woord{i}" for i in range(60))
        f = chatbubble.fit(text)
        self.assertGreater(len(f["lines"]), 1)
        self.assertEqual(" ".join(f["lines"]), text)          # nothing cut off
        self.assertNotIn("…", "".join(f["lines"]))
        self.assertLessEqual(f["width"], chatbubble.MAX_WIDTH)
        self.assertGreater(f["width"], chatbubble.MAX_WIDTH - 120)   # it uses the room
        self.assertEqual(f["height"], 2 * chatbubble.PAD_V + len(f["lines"]) * chatbubble.LINE_H)
        font = chatbubble.Font(ANTON)
        room = chatbubble.MAX_WIDTH - chatbubble.PAD_L - chatbubble.PAD_R
        self.assertLessEqual(font.width("Chatter: " + f["lines"][0], chatbubble.FONT_SIZE), room + 0.5)
        for line in f["lines"][1:]:
            self.assertLessEqual(font.width(line, chatbubble.FONT_SIZE), room + 0.5)

    def test_one_huge_word_is_broken_by_characters(self):
        f = chatbubble.fit("A" * 200)
        self.assertGreater(len(f["lines"]), 1)
        self.assertEqual("".join(f["lines"]), "A" * 200)
        self.assertLessEqual(f["width"], chatbubble.MAX_WIDTH)

    def test_smaller_max_width_wraps_more(self):
        text = "HAHA " * 30
        self.assertGreater(len(chatbubble.fit(text, 400)["lines"]), len(chatbubble.fit(text)["lines"]))
        self.assertLessEqual(chatbubble.fit(text, 400)["width"], 400)

    def test_centred_bubble_stays_left_of_tiktoks_buttons(self):
        self.assertLessEqual(540 + chatbubble.MAX_WIDTH / 2, 930)

    def test_whitespace_is_collapsed(self):
        self.assertEqual(chatbubble.fit("  hoi\n  daar ")["text"], "hoi daar")


class Bubble(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(common, "TEMP", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_png_has_the_measured_size_and_alpha(self):
        b = chatbubble.bubble("me vader helpt HAHAHAHAH")
        self.assertTrue(Path(b["file"]).is_file())
        self.assertEqual(Path(b["file"]).parent, Path(self.tmp.name) / "chat")
        w, h, fmt = png_size(b["file"])
        self.assertEqual((w, h), (b["width"], b["height"]))
        self.assertIn("a", fmt)   # rgba: rounded corners are transparent

    def test_cached_by_text(self):
        a = chatbubble.bubble("hoi")
        with mock.patch.object(chatbubble.subprocess, "run") as run:
            again = chatbubble.bubble("hoi")
        run.assert_not_called()
        self.assertEqual(a["file"], again["file"])
        self.assertNotEqual(chatbubble.bubble("hoi!")["file"], a["file"])

    def test_wrapped_png_is_taller(self):
        b = chatbubble.bubble("HAHA " * 40)
        self.assertGreater(len(b["lines"]), 1)
        self.assertEqual(png_size(b["file"])[:2], (b["width"], b["height"]))
        self.assertGreater(b["height"], chatbubble.HEIGHT)

    def test_awkward_characters_render(self):
        b = chatbubble.bubble("it's 100% \"echt\": C:\\pad; [x] {y} 'z' , =")
        self.assertEqual(png_size(b["file"])[:2], (b["width"], b["height"]))

    def test_name_is_always_chatter(self):
        b = chatbubble.bubble("hallo")
        files = sorted(p.read_text(encoding="utf-8") for p in (Path(self.tmp.name) / "chat").glob("*.txt"))
        self.assertIn("Chatter", files)
        self.assertIn(": hallo", files)


if __name__ == "__main__":
    unittest.main()
