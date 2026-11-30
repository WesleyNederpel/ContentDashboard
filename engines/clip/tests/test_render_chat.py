"""The plan's "chat" key in render.py: a chat pop-up becomes an overlay (the PNG from chatbubble) + a pop SFX.

    python -m unittest tests.test_render_chat -v
"""
import contextlib
import io
import json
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
import render  # noqa: E402
import speakers  # noqa: E402
import variants  # noqa: E402
import voice  # noqa: E402
from common import FFMPEG  # noqa: E402


def word(start, end, w):
    return {"start": start, "end": end, "word": w}


def segment(*words):
    return {"start": words[0]["start"], "end": words[-1]["end"], "text": " ".join(x["word"] for x in words),
            "words": list(words)}


TRANSCRIPT = {"segments": [
    segment(word(1.0, 1.3, "Holy"), word(1.35, 1.7, "shit")),
    segment(word(4.0, 4.4, "wacht"), word(4.45, 4.9, "even.")),
    segment(word(6.0, 6.2, "Ja")),
    segment(word(7.0, 7.4, "echt")),
]}


def fake_bubble(text, max_width=chatbubble.MAX_WIDTH):
    lines = [text[i:i + 20] for i in range(0, len(text), 20)] or [""]
    return {"name": "Chatter", "text": text, "lines": lines,
            "width": min(10 * len(lines[0]) + 74, max_width), "height": 54 + 46 * len(lines),
            "file": Path(f"C:/t/{len(text)}.png")}


class Events(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(render.chatbubble, "bubble", side_effect=fake_bubble)
        self.bubble = p.start()
        self.addCleanup(p.stop)

    def timeline(self, **seg):
        return [{"i": 0, "offset": 0.0, "start": 2.0, "end": 9.0, "dur": 7.0, "seg": {"start": 2.0, "end": 9.0, **seg}},
                {"i": 1, "offset": 7.0, "start": 20.0, "end": 25.0, "dur": 5.0, "seg": {"start": 20.0, "end": 25.0}}]

    def test_segment_chat_becomes_an_overlay_and_a_pop(self):
        sfx, _, overlays = render.collect_events({}, self.timeline(chat=[{"text": "hoi", "at": 4.0, "dur": 2.5}]))
        self.assertEqual(len(overlays), 1)
        o = overlays[0]
        self.assertAlmostEqual(o["out"], 2.0)
        self.assertEqual((o["x"], o["y"], o["width"], o["dur"]),
                         ("(main_w-overlay_w)/2", "1370-overlay_h", 104, 2.5))
        self.assertEqual(o["file"], str(Path("C:/t/3.png")))
        self.assertEqual(o["chat"], "hoi")
        self.assertEqual(o["seg"], 0)
        self.assertEqual(sfx, [{"file": "sfx/pop.mp3", "at": 4.0, "skip": 0.25, "gain_db": -8, "out": 2.0,
                                "seg": 0, "auto": "chat pop"}])

    def test_top_level_chat_is_in_output_time(self):
        sfx, _, overlays = render.collect_events({"chat": [{"text": "hoi", "at": 8.5}]}, self.timeline())
        self.assertAlmostEqual(overlays[0]["out"], 8.5)
        self.assertEqual(overlays[0]["dur"], render.CHAT_DUR)
        self.assertAlmostEqual(sfx[0]["out"], 8.5)

    def test_sound_false_and_own_place(self):
        plan = {"chat": [{"text": "hoi", "at": 1.0, "sound": False, "x": 100, "y": 900, "width": 600}]}
        sfx, _, overlays = render.collect_events(plan, self.timeline())
        self.assertEqual(sfx, [])
        self.assertEqual((overlays[0]["x"], overlays[0]["y"]), (100, 900))
        self.bubble.assert_called_with("hoi", 600)

    def test_segment_chat_box_of_the_stacked_layout_is_not_a_pop_up(self):
        """A segment's "chat": [x, y, w, h] is the in-game chat box (layout.py), not a list of pop-ups."""
        sfx, _, overlays = render.collect_events({}, self.timeline(chat=[0, 700, 600, 300]))
        self.assertEqual((sfx, overlays), ([], []))
        self.bubble.assert_not_called()

    def test_pop_ups_do_not_make_a_chat_box_in_the_layout(self):
        import layout
        info = {"width": 1920, "height": 1080, "fps": 60.0, "vertical": False}
        seg = {"start": 0, "end": 1, "layout": "stacked", "chat": [{"text": "hoi", "at": 0.5}]}
        graph = layout.segment_video(0, info, seg, "v")   # the measured 1920x1080 layout in notes/stream-layout.md
        self.assertNotIn("split=3", graph)

    def test_very_long_chat_warns_about_its_lines_but_is_not_cut(self):
        long = "a" * 100
        sfx, zooms, overlays = render.collect_events({"chat": [{"text": long, "at": 1.0}]}, self.timeline())
        self.assertEqual(overlays[0]["chat"], long)
        with mock.patch.object(render, "resolve", return_value=Path(__file__)):
            warn = render.warnings_for({}, self.timeline(), 12.0, sfx, zooms, overlays)
        self.assertIn(f'chat: "{long}" takes 5 lines: check it does not cover the action', warn)
        self.assertFalse(any("shortened" in w for w in warn))

    def test_chat_outside_the_video_names_the_text(self):
        sfx, zooms, overlays = render.collect_events({"chat": [{"text": "hoi", "at": 30.0}]}, self.timeline())
        with mock.patch.object(render, "resolve", return_value=Path(__file__)):
            warn = render.warnings_for({}, self.timeline(), 12.0, [], zooms, overlays)
        self.assertIn('chat "hoi" at 30.00s is outside the video.', warn)


class DryRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name)
        cls.clip = cls.dir / "clip.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=9:r=30",
                        "-f", "lavfi", "-i", "sine=d=9", "-shortest", "-pix_fmt", "yuv420p", str(cls.clip)],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def plan(self, *segs, **extra):
        return {"name": "t", "hook": "Hoi", "outro": False, "segments": [
            {"src": str(self.clip), "layout": "full", **s} for s in segs], **extra}

    def dry(self, plan):
        path = self.dir / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(common, "TEMP", self.dir / "temp"))
            stack.enter_context(mock.patch.object(render, "transcribe", return_value=TRANSCRIPT))
            stack.enter_context(mock.patch.object(speakers, "load_friends", return_value={}))
            stack.enter_context(mock.patch.object(speakers, "voices", return_value={}))
            stack.enter_context(mock.patch.object(voice, "available", return_value=False))
            pp = stack.enter_context(mock.patch.object(render, "print_plan", wraps=render.print_plan))
            stack.enter_context(mock.patch.object(sys, "argv", ["render.py", str(path), "--dry"]))
            stack.enter_context(contextlib.redirect_stdout(out))
            render.main()
        a = pp.call_args.args
        return out.getvalue(), a[4], a[6]

    def test_dry_prints_a_chat_line_and_makes_the_bubble(self):
        text, sfx, overlays = self.dry(self.plan({"start": 0.5, "end": 7.8, "snap": False,
                                                  "chat": [{"text": "me vader helpt", "at": 2.5, "dur": 3}]}))
        self.assertIn('CHAT  00:02.00  "me vader helpt" for 3s', text)
        self.assertIn("SFX   00:02.00  sfx/pop.mp3 (-8 dB)", text)
        self.assertNotIn("OVER ", text)
        self.assertNotIn("WARNING: chat", text)
        self.assertNotIn("outside", text)
        self.assertTrue(Path(overlays[0]["file"]).is_file())

    def test_dry_wraps_a_long_chat_instead_of_cutting(self):
        long = "HAHA " * 30
        text, _, overlays = self.dry(self.plan({"start": 0.5, "end": 7.8, "snap": False}, chat=[
            {"text": long, "at": 1.0}]))
        self.assertNotIn("shortened", text)
        self.assertIn(f'"{long.strip()}"', text)
        self.assertGreater(len(overlays[0]["lines"]), 1)

    def test_top_level_chat_on_the_cut_stays_on_it_after_snapping(self):
        plan = self.plan({"start": 3.7, "end": 5.8}, {"start": 6.7, "end": 8.0}, chat=[{"text": "hoi", "at": 2.1}])
        text, sfx, overlays = self.dry(plan)
        self.assertIn("seg 2 start 6.70 -> 6.95", text)
        self.assertAlmostEqual(overlays[0]["out"], 2.0, places=3)
        self.assertAlmostEqual(sfx[0]["out"], 2.0, places=3)

    def test_segment_chat_pushed_outside_its_segment_warns(self):
        plan = self.plan({"start": 3.7, "end": 5.8},
                         {"start": 6.7, "end": 8.0, "chat": [{"text": "hoi", "at": 6.8}]})
        text, _, _ = self.dry(plan)
        self.assertIn('WARNING: seg 2 chat "hoi" at 6.80s is outside the segment after snapping', text)


class Variants(unittest.TestCase):
    def plan(self, **kw):
        return {"name": "x", "hook": "h", "segments": [{"src": "a.mp4", "start": 1.0, "end": 5.0}], **kw}

    def test_chat_text_differs_but_time_does_not(self):
        a = self.plan(chat=[{"text": "hoi", "at": 1.0}])
        self.assertEqual(variants.differs(a, self.plan(chat=[{"text": "hoi", "at": 2.0}]))["also"], [])
        self.assertEqual(variants.differs(a, self.plan(chat=[{"text": "doei", "at": 1.0}]))["also"], ["chat"])
        self.assertEqual(variants.differs(a, self.plan())["also"], ["chat"])


if __name__ == "__main__":
    unittest.main()
