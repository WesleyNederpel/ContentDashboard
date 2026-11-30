"""longrender: the 16:9 picture, captions, cut plan and preview of long videos (temp dirs only)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import longrender  # noqa: E402
from common import FFMPEG, FFPROBE  # noqa: E402

HD = {"duration": 1000.0, "width": 1280, "height": 720, "fps": 60.0, "has_audio": True}


def item(i=0, start=5.0, end=140.4, base=4980.0, seg=None, info=None, card=None, path="x.mp4"):
    seg = seg if seg is not None else {"vod": "2933467159", "start": base + start, "end": base + end}
    return {"i": i, "src": path, "path": Path(path), "info": info or HD, "seg": seg, "start": start, "end": end,
            "dur": 2.0 if card else end - start, "offset": 0.0, "vod": "2933467159", "base": base, "card": card}


class VideoTest(unittest.TestCase):
    def test_long_video_is_1920x1080(self):
        g = longrender.long_video(0, item(), "v0")
        self.assertIn("crop=1920:1080", g)
        self.assertTrue(g.endswith("[v0]"))
        self.assertIn("fps=30", g)

    def test_nothing_blurred_by_default(self):
        """My call of 2026-11-25: overlays (widgets, chat) stay as they were in the stream."""
        g = longrender.long_video(0, item(), "v0")
        self.assertEqual(g.count("boxblur"), 0)
        self.assertEqual(longrender.hide_boxes(item()), [])

    def test_segment_hide_replaces_default(self):
        seg = {"vod": "2933467159", "start": 4985.0, "end": 5120.4, "hide": [[10, 20, 30, 40]]}
        g = longrender.long_video(0, item(seg=seg), "v0")
        self.assertEqual(g.count("boxblur"), 1)
        self.assertIn("crop=30:40:10:20", g)

    def test_zoom_at_is_local(self):
        seg = {"vod": "2933467159", "start": 4985.0, "end": 5120.4,
               "zoom": [{"at": 5050.0, "dur": 1.5, "amount": 0.15, "target": "full"}]}
        g = longrender.long_video(0, item(seg=seg), "v0")
        self.assertIn("it-65.000", g)
        self.assertIn("s=1920x1080", g)

    def test_end_screen_hides_boxes(self):
        seg = {"vod": "2933467159", "start": 4985.0, "end": 5120.4, "hide": [[10, 20, 30, 40], [0, 0, 8, 8]]}
        g = longrender.end_video(2, 18.0, "v2", longrender.hide_boxes(item(seg=seg)))
        self.assertEqual(g.count("boxblur"), 2)
        self.assertIn("loop=loop=539", g)

    def test_card_is_silent_and_dur(self):
        g = longrender.card_video(1, "GTA VI - dag 1", 2.0, "v1")
        self.assertIn("trim=end_frame=1", g)
        self.assertIn("loop=loop=59", g)
        self.assertIn("gblur=sigma=30", g)
        inputs, graph = longrender.build_graph({}, [item(path="a.mp4"), item(i=1, card="x", path="a.mp4")],
                                               4.0, "c.ass", [], None)
        self.assertIn("anullsrc=r=48000:cl=stereo,atrim=duration=2.000[a1]", graph)


def make_src(path, color):
    res = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=30:d=3",
                          "-f", "lavfi", "-i", "sine=f=440:d=3", "-c:v", "libx264", "-preset", "ultrafast",
                          "-c:a", "aac", "-shortest", str(path)], capture_output=True)
    assert res.returncode == 0, res.stderr[-1000:]


ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


class GraphRunTest(unittest.TestCase):
    def test_graph_runs(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a, b = d / "a.mp4", d / "b.mp4"
            make_src(a, "red")
            make_src(b, "blue")
            ass = d / "c.ass"
            ass.write_text(ASS, encoding="utf-8")
            items = [item(0, 0.0, 3.0, path=str(a)), item(1, card="Dag 2", path=str(b)), item(2, 0.0, 3.0, path=str(b))]
            items[1]["start"] = 0.0
            off = 0.0
            for t in items:
                t["offset"] = off
                off += t["dur"]
            end = {"path": b, "at": 3.0 - 1 / 30, "dur": 2.0}
            inputs, graph = longrender.build_graph({}, items, off + 2.0, ass, [], end)
            gf = d / "g.txt"
            gf.write_text(graph, encoding="utf-8")
            out = d / "o.mp4"
            res = subprocess.run([FFMPEG, "-y", "-v", "error", *map(str, inputs), "-/filter_complex", str(gf),
                                  "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "ultrafast",
                                  "-c:a", "aac", str(out)], capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr.decode(errors="replace")[-2000:])
            s = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=width,height:format=duration",
                                           "-of", "json", str(out)], capture_output=True, text=True).stdout)
            v = [x for x in s["streams"] if x.get("width")][0]
            self.assertEqual((v["width"], v["height"]), (1920, 1080))
            self.assertAlmostEqual(float(s["format"]["duration"]), 10.0, delta=0.2)


def words_at(*specs):
    """[(file start, end, word, line)] -> stream_words-style dicts."""
    return [{"start": a, "end": b, "word": w, "line": n} for a, b, w, n in specs]


class KeyWordsTest(unittest.TestCase):
    def setUp(self):
        seg = {"vod": "2933467159", "start": 4985.0, "end": 5120.4, "captions": [5012.4]}
        self.items = [item(seg=seg)]
        self.items[0]["offset"] = 10.0
        self.words = {"x.mp4": words_at((32.4, 32.8, "ik", 1), (32.9, 33.3, "ga", 1), (40.0, 40.5, "weg", 2))}

    def test_key_words_only_listed_lines(self):
        got = longrender.key_words({}, self.items, self.words, None)
        self.assertEqual([w["word"] for w in got], ["ik", "ga"])
        self.assertAlmostEqual(got[0]["start"], 10.0 + 32.4 - 5.0)

    def test_key_words_whole_segment(self):
        self.items[0]["seg"]["captions"] = True
        got = longrender.key_words({"replace": {"weg": "WEG!"}}, self.items, self.words, None)
        self.assertEqual([w["word"] for w in got], ["ik", "ga", "WEG!"])

    def test_key_words_off_by_default(self):
        del self.items[0]["seg"]["captions"]
        self.assertEqual(longrender.key_words({}, self.items, self.words, None), [])

    def test_ass_playres_1920(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.ass"
            words = [{"start": 1.0, "end": 1.4, "word": "hoi", "seg": 0}]
            longrender.write_long_ass(f, words, [(5.0, 2.0, "GTA VI - dag 1")], 30.0, {})
            text = f.read_text(encoding="utf-8")
        self.assertIn("PlayResX: 1920", text)
        self.assertIn("PlayResY: 1080", text)
        self.assertIn(r"\pos(960,930)", text)
        self.assertIn("GTA VI - DAG 1", text)
        self.assertIn("Style: Caption,Anton,72", text)


SHORT = {"type": "long", "name": "test-long", "sources": [{"vod": "2933467159", "start": 100, "end": 500}],
         "segments": [{"vod": "2933467159", "start": 110, "end": 450, "note": "all"}], "end_screen": {"dur": 18},
         "post": {"title": "t", "description": "d", "game": "GTA VI", "chapters": True}}


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        t = self.d / "work" / "transcript"
        t.mkdir(parents=True)
        (t / "transcript.json").write_text(json.dumps({"segments": [
            {"start": 120, "end": 121, "text": "hoi", "words": [{"start": 120.0, "end": 120.5, "word": "hoi"}]}]}),
            encoding="utf-8")
        self.plan = self.d / "p.json"
        self.plan.write_text(json.dumps(SHORT), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = longrender.main([str(self.plan), *args], long_root=self.d / "long",
                                   work=lambda vod: self.d / "work", previews=self.d / "previews")
        return code, buf.getvalue()

    def test_dry_reports_missing_sources(self):
        code, out = self.run_main("--dry")
        self.assertEqual(code, 0, out)
        self.assertIn("MISSING", out)
        self.assertIn("longform.py fetch", out)

    def test_preview_refuses_missing(self):
        code, out = self.run_main("--preview")
        self.assertEqual(code, 1, out)
        self.assertFalse((self.d / "previews").exists() and any((self.d / "previews").iterdir()))

    def test_length_warning(self):
        code, out = self.run_main("--dry")
        self.assertIn("WARNING: 5:58 is under 8 min", out)   # 340 s + 18 s end screen
        self.assertIn("CHAPTERS", out)
        self.assertIn("0:00 all", out)

    def test_bad_plan_exits_1(self):
        p = dict(SHORT, segments=[{"vod": "2933467159", "start": 90, "end": 450}])
        self.plan.write_text(json.dumps(p), encoding="utf-8")
        code, out = self.run_main("--dry")
        self.assertEqual(code, 1)
        self.assertIn("segment 1", out)


if __name__ == "__main__":
    unittest.main()
