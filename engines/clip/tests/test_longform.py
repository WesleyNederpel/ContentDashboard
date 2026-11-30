"""longform: long (16:9) plans, their VOD sources, timeline, transcript words and chapters (temp dirs only)."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import longform  # noqa: E402

Usage = namedtuple("Usage", "total used free")
GB = 1024 ** 3

PLAN = {
    "type": "long", "name": "2026-11-25-gta-vi-eerste-dag", "language": "nl",
    "sources": [{"vod": "2933467159", "start": 4980, "end": 5400}, {"vod": "2937578216", "start": 600, "end": 900}],
    "segments": [
        {"vod": "2933467159", "start": 5310.2, "end": 5332.0, "note": "cold open: the bus", "captions": True},
        {"card": "GTA VI - dag 1", "dur": 2.0},
        {"vod": "2933467159", "start": 4985.0, "end": 5120.4, "note": "Chapter: Eerste missie",
         "captions": [5012.4, 5090.1]},
        {"vod": "2937578216", "start": 610.0, "end": 700.0, "note": "Chapter: Dag 3"},
    ],
    "end_screen": {"dur": 18},
}


def plan(**changes):
    p = copy.deepcopy(PLAN)
    p.update(changes)
    return p


class FakeRun:
    """yt-dlp stand-in: writes the -o file holding its duration (fake_probe reads it)."""

    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(list(cmd))
        dest = Path(cmd[cmd.index("-o") + 1])
        a, b = cmd[cmd.index("--download-sections") + 1][1:].split("-")
        dest.write_text(str(float(b) - float(a)), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


def fake_probe(path):
    return {"duration": float(Path(path).read_text(encoding="utf-8"))}


class ValidateTest(unittest.TestCase):
    def test_validate_ok(self):
        self.assertEqual(longform.validate(plan()), [])

    def test_segment_outside_sources(self):
        p = plan()
        p["segments"][2]["end"] = 5410
        problems = longform.validate(p)
        self.assertEqual(len(problems), 1)
        self.assertIn("segment 3", problems[0])

    def test_overlapping_sources(self):
        p = plan(sources=[{"vod": "2933467159", "start": 0, "end": 100}, {"vod": "2933467159", "start": 90, "end": 200}],
                 segments=[{"vod": "2933467159", "start": 10, "end": 20}])
        problems = longform.validate(p)
        self.assertEqual(len(problems), 1)
        self.assertIn("overlap", problems[0])

    def test_card_dur_range(self):
        p = plan()
        p["segments"][1]["dur"] = 3.0
        self.assertEqual(len(longform.validate(p)), 1)

    def test_wrong_type_and_no_name(self):
        problems = longform.validate(plan(type="clip", name=""))
        self.assertEqual(len(problems), 2)

    def test_segment_without_vod(self):
        p = plan()
        del p["segments"][0]["vod"]
        self.assertIn("segment 1", longform.validate(p)[0])


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "long"
        self.plan_path = Path(self.tmp.name) / "p.json"
        self.plan_path.write_text(json.dumps(PLAN), encoding="utf-8")
        self.src = self.root / PLAN["name"] / "src"
        patcher = mock.patch("fetch.probe", fake_probe)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_source_file_name(self):
        f = longform.source_file(PLAN, PLAN["sources"][0], self.root)
        self.assertEqual(f, self.root / PLAN["name"] / "src" / "2933467159-4980.mp4")

    def test_fetch_refuses_low_disk(self):
        run = FakeRun()
        with self.assertRaises(longform.LongError) as e:
            longform.fetch(self.plan_path, self.root, run=run, disk_usage=lambda p: Usage(500 * GB, 499 * GB, GB))
        need = 2 * 12 * longform.MB_PER_MIN / 1024
        self.assertIn(f"{need:.1f} GB", str(e.exception))
        self.assertIn("1.0 GB", str(e.exception))
        self.assertEqual(run.calls, [])

    def test_fetch_downloads_missing_only(self):
        self.src.mkdir(parents=True)
        (self.src / "2933467159-4980.mp4").write_text("420", encoding="utf-8")
        run = FakeRun()
        got = longform.fetch(self.plan_path, self.root, run=run, disk_usage=lambda p: Usage(500 * GB, 0, 100 * GB))
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(got, [self.src / "2937578216-600.mp4"])
        self.assertTrue((self.src / "2937578216-600.mp4").is_file())
        self.assertFalse(any((self.src / ".part").glob("*.mp4")))

    def test_fetch_replaces_changed_source(self):
        self.src.mkdir(parents=True)
        (self.src / "2933467159-1.mp4").write_text("5", encoding="utf-8")
        longform.fetch(self.plan_path, self.root, run=FakeRun(), disk_usage=lambda p: Usage(500 * GB, 0, 100 * GB))
        self.assertFalse((self.src / "2933467159-1.mp4").exists())
        self.assertEqual(sorted(p.name for p in self.src.glob("*.mp4")), ["2933467159-4980.mp4", "2937578216-600.mp4"])

    def test_fetch_redownloads_widened_source(self):
        # same start, later end: the file keeps its name but is too short now (360 s for a 420 s stretch)
        self.src.mkdir(parents=True)
        (self.src / "2933467159-4980.mp4").write_text("360", encoding="utf-8")
        (self.src / "2937578216-600.mp4").write_text("300", encoding="utf-8")
        self.assertEqual(longform.missing(PLAN, self.root), [PLAN["sources"][0]])
        run = FakeRun()
        got = longform.fetch(self.plan_path, self.root, run=run, disk_usage=lambda p: Usage(500 * GB, 0, 100 * GB))
        self.assertEqual(got, [self.src / "2933467159-4980.mp4"])
        self.assertEqual(len(run.calls), 1)

    def test_fetch_invalid_plan(self):
        p = plan()
        p["segments"][2]["end"] = 5410
        self.plan_path.write_text(json.dumps(p), encoding="utf-8")
        run = FakeRun()
        with self.assertRaises(longform.LongError):
            longform.fetch(self.plan_path, self.root, run=run, disk_usage=lambda p: Usage(500 * GB, 0, 100 * GB))
        self.assertEqual(run.calls, [])


def probe_info(path):
    return {"duration": 1000.0, "width": 1920, "height": 1080, "fps": 60.0, "has_audio": True}


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "long"
        src = self.root / PLAN["name"] / "src"
        src.mkdir(parents=True)
        for s in PLAN["sources"]:
            (src / f"{s['vod']}-{s['start']}.mp4").write_text("x", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_timeline_file_times(self):
        items, total = longform.timeline(plan(), self.root, probe=probe_info)
        seg = items[2]
        self.assertAlmostEqual(seg["start"], 5.0)
        self.assertAlmostEqual(seg["end"], 140.4)
        self.assertAlmostEqual(seg["offset"], 21.8 + 2.0)
        self.assertEqual(seg["base"], 4980)
        self.assertEqual(seg["vod"], "2933467159")
        self.assertIsNone(seg["card"])
        self.assertAlmostEqual(total, 21.8 + 2.0 + 135.4 + 90.0)

    def test_card_uses_next_segment_frame(self):
        items, _ = longform.timeline(plan(), self.root, probe=probe_info)
        card = items[1]
        self.assertEqual(card["card"], "GTA VI - dag 1")
        self.assertEqual(card["path"], items[2]["path"])
        self.assertAlmostEqual(card["start"], 5.0)
        self.assertAlmostEqual(card["dur"], 2.0)

    def test_missing_source_still_gives_timeline(self):
        (self.root / PLAN["name"] / "src" / "2937578216-600.mp4").unlink()
        items, _ = longform.timeline(plan(), self.root, probe=probe_info)
        self.assertTrue(items[3]["info"].get("missing"))
        self.assertFalse(items[2]["info"].get("missing"))

    def test_snap_moves_edges_and_retimes(self):
        items, _ = longform.timeline(plan(), self.root, probe=probe_info)
        src = items[2]["src"]
        words = {src: [{"start": 4.0, "end": 4.9, "word": "a"}, {"start": 5.2, "end": 5.6, "word": "b"}]}
        lines = longform.snap(plan(), items, words)
        self.assertTrue(any("seg 3 start" in line for line in lines))
        self.assertAlmostEqual(items[2]["start"], 5.15, places=2)
        self.assertAlmostEqual(items[1]["start"], items[2]["start"])   # the card's freeze follows
        self.assertAlmostEqual(items[3]["offset"], items[2]["offset"] + items[2]["dur"])


class WordsTest(unittest.TestCase):
    def test_stream_words_shift(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "transcript"
            t.mkdir()
            words = [{"start": 4970.0, "end": 4970.5, "word": "voor"}, {"start": 5000.0, "end": 5000.4, "word": "nu"}]
            (t / "transcript.json").write_text(json.dumps({"segments": [{"start": 4970, "end": 5001, "text": "",
                                                                          "words": words}]}), encoding="utf-8")
            got = longform.stream_words("2933467159", 4980, 5400, work=lambda vod: Path(d))
        self.assertEqual([w["word"] for w in got], ["nu"])
        self.assertAlmostEqual(got[0]["start"], 20.0)
        self.assertAlmostEqual(got[0]["end"], 20.4)

    def test_stream_words_missing_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(longform.LongError):
                longform.stream_words("2933467159", 0, 10, work=lambda vod: Path(d))


class ChaptersTest(unittest.TestCase):
    def test_chapters(self):
        items = [{"offset": 0.0, "card": None, "seg": {"note": "cold open"}},
                 {"offset": 21.8, "card": "x", "seg": {"card": "x"}},
                 {"offset": 23.8, "card": None, "seg": {"note": "Chapter: Eerste missie"}},
                 {"offset": 159.2, "card": None, "seg": {"note": "more"}}]
        self.assertEqual(longform.chapters(items), [(0.0, "cold open"), (23.8, "Eerste missie")])

    def test_chapters_default_intro(self):
        self.assertEqual(longform.chapters([{"offset": 0.0, "card": None, "seg": {}}]), [(0.0, "Intro")])

    def test_chapter_text_hours(self):
        self.assertEqual(longform.chapter_text([(0, "Intro"), (134, "Eerste missie"), (3725, "Laat")]),
                         "0:00 Intro\n2:14 Eerste missie\n1:02:05 Laat")


if __name__ == "__main__":
    unittest.main()
