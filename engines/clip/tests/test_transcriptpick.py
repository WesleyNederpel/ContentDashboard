"""transcriptpick: the transcript in pages for Claude, and the extra spans it finds as x candidates."""
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import moments  # noqa: E402
import streams  # noqa: E402
import transcriptpick as tp  # noqa: E402
import vodsignals  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.data, self.work, self.learn, self.notes = d / "data", d / "work", d / "learn", d / "notes"
        for p in (self.data, self.work):
            p.mkdir()
        self.state = {
            "vod": "4001", "title": "t", "date": "2026-11-20", "created_at": "2026-11-20T19:00:00Z",
            "duration": 3600, "status": "candidates", "warnings": [], "curve": [], "processor": streams.this_pc(),
            "candidates": [
                {"id": "c01", "start": 100.0, "end": 160.0, "peaks": [130], "signals": {}, "score": 3.0,
                 "text": "", "silences": []},
                {"id": "c02", "start": 2000.0, "end": 2100.0, "peaks": [2050], "signals": {}, "score": 4.0,
                 "text": "", "silences": []}]}
        streams.save(self.state, self.data)
        segs = [{"start": 100.0, "end": 104.0, "text": " kijk dit ", "words": []},
                {"start": 158.0, "end": 160.0, "text": " einde ", "words": []},
                {"start": 510.0, "end": 515.0, "text": " Wat doe jij nou?! Ëh ", "words": []},
                {"start": 2000.0, "end": 2003.0, "text": " tweede ", "words": []}]
        self.write_transcript(segs)
        rng = np.random.default_rng(1)
        audio = rng.normal(-30, 3, 3600)
        audio[520:530] = -5   # a loud bit inside the extra span 500-540
        words = rng.poisson(2, 3600).astype(float)
        np.savez(self.work / "signals.npz", audio=audio, words=words)
        (self.work / "clips.json").write_text("[]", encoding="utf-8")
        (self.work / "silences.json").write_text(json.dumps([[505.0, 508.0]]), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write_transcript(self, segments):
        (self.work / "transcript").mkdir(exist_ok=True)
        (self.work / "transcript" / "transcript.json").write_text(
            json.dumps({"segments": segments, "duration": 3600}, ensure_ascii=False), encoding="utf-8")

    def transcript(self, page=None):
        return tp.transcript("4001", page, data_dir=self.data, work=self.work, learn_dir=self.learn)

    def add(self, extras):
        path = self.work.parent / "extra.json"
        path.write_text(json.dumps(extras), encoding="utf-8")
        return tp.add("4001", path, data_dir=self.data, work=self.work, learn_dir=self.learn,
                      notes_dir=self.notes, now=lambda: 99.0)


class Pages(Base):
    def test_pages_split_and_mark(self):
        page1, page2 = self.transcript(1), self.transcript(2)
        self.assertTrue(page1.startswith("page 1/2  0:00:00-0:30:00"))
        self.assertLess(page1.index("── c01 starts (0:01:40-0:02:40) ──"), page1.index("[0:01:40] kijk dit"))
        self.assertLess(page1.index("[0:02:38] einde"), page1.index("── c01 ends ──"))
        self.assertIn("── c02 starts (0:33:20-0:35:00) ──", page2)
        self.assertIn("── c02 ends ──", page2)
        self.assertNotIn("c02", page1)

    def test_pages_no_speech_and_out_of_range(self):
        self.write_transcript([{"start": 510.0, "end": 515.0, "text": " Wat doe jij nou?! Ëh ", "words": []}])
        self.assertIn("[0:08:30] Wat doe jij nou?! Ëh", self.transcript(1))
        self.assertIn("(no speech)", self.transcript(2))
        with self.assertRaises(moments.MomentsError) as e:
            self.transcript(3)
        self.assertIn("this stream has 2 pages", str(e.exception))

    def test_default_is_page_one_with_count(self):
        out = self.transcript()
        self.assertTrue(out.startswith("page 1/2"))
        self.assertIn("2 pages: read them all with --page 2..2", out.rstrip().splitlines()[-1])

    def test_transcript_refuses_without_transcript(self):
        (self.work / "transcript" / "transcript.json").unlink()
        self.state["processor"] = "OTHER-PC"
        streams.save(self.state, self.data)
        with self.assertRaises(moments.MomentsError) as e:
            self.transcript(1)
        self.assertIn("OTHER-PC", str(e.exception))

    def test_transcript_archives(self):
        self.transcript(1)
        self.assertTrue((self.learn / "4001-transcript.json.gz").is_file())
        self.assertTrue((self.learn / "4001-signals.npz").is_file())


class Add(Base):
    def test_add_creates_x_candidates(self):
        state = self.add([{"start": 500, "end": 540, "why": "quiet joke"}])
        ids = [c["id"] for c in state["candidates"]]
        self.assertEqual(ids, ["c01", "x01", "c02"])
        x = state["candidates"][1]
        self.assertEqual((x["source"], x["why"], x["near"]), ("transcript", "quiet joke", None))
        series = tp.load_series(self.work, 3600)
        score = vodsignals.combine(series, streams.settings(self.data)["weights"])
        zs = {k: vodsignals.signal_z(k, s) for k, s in series.items() if s is not None}
        self.assertEqual(x["score"], vodsignals.span_fields(500, 540, score, zs, {"segments": []})["score"])
        self.assertEqual(x["text"], "Wat doe jij nou?! Ëh")
        self.assertEqual(x["silences"], [[505.0, 508.0]])
        self.assertIsInstance(x["would_rank"], int)
        self.assertEqual(state["x_last"], 1)
        self.assertEqual(state["transcript_read"], {"at": 99.0, "pages": 2, "added": 1})
        self.assertEqual(streams.load("4001", self.data), state)
        self.assertTrue((self.learn / "4001.jsonl").is_file())
        self.assertTrue((self.notes / "2026-11-20 4001.md").is_file())

    def test_add_empty_list_marks_read(self):
        state = self.add([])
        self.assertEqual(state["transcript_read"]["added"], 0)
        self.assertEqual([c["id"] for c in state["candidates"]], ["c01", "c02"])

    def test_add_all_or_nothing(self):
        before = (self.data / "4001.json").read_bytes()
        bad = [{"start": 600, "end": 600, "why": "a"}, {"start": "zes", "end": 700, "why": "b"},
               {"start": 3500, "end": 4000, "why": "c"}, {"start": 800, "end": 803, "why": "d"},
               {"start": 900, "end": 1300, "why": "e"}, {"start": 105, "end": 150, "why": "f"},
               {"start": 1400, "end": 1460, "why": "g"}, {"start": 1420, "end": 1470, "why": "h"},
               {"start": 1600, "end": 1640}]
        with self.assertRaises(moments.MomentsError) as e:
            self.add(bad)
        self.assertEqual(len([x for x in str(e.exception).splitlines() if x.strip().startswith("- ")]), 8,
                         str(e.exception))
        self.assertEqual((self.data / "4001.json").read_bytes(), before)

    def test_add_not_a_list(self):
        with self.assertRaises(moments.MomentsError):
            self.add({"start": 1})

    def test_add_near_signal(self):
        state = self.add([{"start": 150, "end": 200, "why": "after c01"}])
        self.assertEqual(state["candidates"][1]["near"], "c01")

    def test_second_add_keeps_picked(self):
        state = self.add([{"start": 500, "end": 540, "why": "a"}, {"start": 1000, "end": 1040, "why": "b"}])
        state["picks"] = {"x02": "picked"}
        state["moments"] = [{"id": "x01", "keep": True}, {"id": "x02", "keep": True}, {"id": "c01", "keep": False}]
        streams.save(state, self.data)
        x02 = next(c for c in state["candidates"] if c["id"] == "x02")
        state = self.add([{"start": 2500, "end": 2540, "why": "c"}])
        ids = [c["id"] for c in state["candidates"]]
        self.assertEqual(ids, ["c01", "x02", "c02", "x03"])
        self.assertEqual(next(c for c in state["candidates"] if c["id"] == "x02"), x02)
        self.assertEqual([m["id"] for m in state["moments"]], ["x02", "c01"])
        self.assertEqual(state["x_last"], 3)

    def test_second_add_refuses_overlap_with_kept(self):
        state = self.add([{"start": 500, "end": 540, "why": "a"}])
        state["clips"] = {"x01": {"state": "fetched"}}
        streams.save(state, self.data)
        with self.assertRaises(moments.MomentsError):
            self.add([{"start": 505, "end": 545, "why": "again"}])

    def test_add_refused_when_done(self):
        self.state["status"] = "done"
        streams.save(self.state, self.data)
        before = (self.data / "4001.json").read_bytes()
        with self.assertRaises(moments.MomentsError):
            self.add([{"start": 500, "end": 540, "why": "a"}])
        self.assertEqual((self.data / "4001.json").read_bytes(), before)

    def test_add_refused_without_signals(self):
        (self.work / "signals.npz").unlink()
        with self.assertRaises(moments.MomentsError):
            self.add([{"start": 500, "end": 540, "why": "a"}])

    def test_add_keeps_a_write_made_while_scoring(self):
        """The dashboard or fetch may save the stream while add computes scores: add must not undo that."""
        real = tp.uncapped_scores

        def scores_while_fetch_writes(*a, **k):
            fresh = streams.load("4001", self.data)
            fresh["status"], fresh["clips"] = "picked", {"c02": {"state": "fetched"}}
            streams.save(fresh, self.data)
            return real(*a, **k)

        with mock.patch.object(tp, "uncapped_scores", scores_while_fetch_writes):
            state = self.add([{"start": 500, "end": 540, "why": "a"}])
        saved = streams.load("4001", self.data)
        self.assertEqual(saved, state)
        self.assertEqual((saved["status"], saved["clips"]), ("picked", {"c02": {"state": "fetched"}}))
        self.assertEqual([c["id"] for c in saved["candidates"]], ["c01", "x01", "c02"])

    def test_add_refused_for_skipped_names_status(self):
        self.state["status"] = "skipped: VOD gone"
        streams.save(self.state, self.data)
        with self.assertRaises(moments.MomentsError) as e:
            self.add([])
        self.assertNotIn("intake", str(e.exception))
        self.assertIn("skipped: VOD gone", str(e.exception))


class Helpers(unittest.TestCase):
    def test_overlap_and_too_close(self):
        self.assertEqual(tp.overlap((0, 10), (5, 20)), 5)
        self.assertEqual(tp.overlap((0, 10), (10, 20)), 0)
        self.assertTrue(tp.too_close((0, 10), (4, 100)))     # 6 s > half of 10
        self.assertFalse(tp.too_close((0, 10), (5, 100)))    # exactly half: allowed


if __name__ == "__main__":
    unittest.main()
