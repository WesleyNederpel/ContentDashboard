"""study.py: find popular stream-clip Shorts and measure them (cuts, loudness, first words); keeps only numbers."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import study  # noqa: E402

NOW = 1_800_000_000.0
INFO = {"id": "abc", "title": "Streamer rages", "channel": "Clips NL", "view_count": 1200000, "duration": 24.0,
        "webpage_url": "https://www.youtube.com/shorts/abc"}
LOUD = '[Parsed_loudnorm_0 @ 0x1]\n{\n\t"input_i" : "-9.80",\n\t"input_tp" : "-0.50"\n}\n'
SCENES = ("[Parsed_showinfo_1 @ 0x2] n:   0 pts:  45000 pts_time:1.5     duration_time:0.03\n"
          "[Parsed_showinfo_1 @ 0x2] n:   1 pts: 120000 pts_time:4.0     duration_time:0.03\n")


class FakeRun:
    def __init__(self, fail_download=False):
        self.cmds = []
        self.fail_download = fail_download
        self.downloaded = None

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        text = " ".join(map(str, cmd))
        if "yt_dlp" in text:
            out = Path(cmd[cmd.index("-o") + 1].replace("%(id)s.%(ext)s", "abc.mp4"))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"video")
            self.downloaded = out
            if self.fail_download:
                return subprocess.CompletedProcess(cmd, 1, "", "ERROR: Video unavailable")
            return subprocess.CompletedProcess(cmd, 0, json.dumps({**INFO, "_filename": str(out)}) + "\n", "")
        if "loudnorm" in text:
            return subprocess.CompletedProcess(cmd, 0, "", LOUD)
        if "scene" in text:
            return subprocess.CompletedProcess(cmd, 0, "", SCENES)
        if "tile=" in text:
            Path(cmd[-1]).write_bytes(b"jpg")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(text)


def fake_words(path):
    return [{"start": 0.2, "end": 0.6, "word": "Nee"}, {"start": 0.7, "end": 1.0, "word": "man!"},   # stripped,
            {"start": 6.0, "end": 6.5, "word": "later"}]                                             # as transcribe


class Measure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out, self.data = Path(self.tmp.name) / "study", Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def measure(self, run, url="https://www.youtube.com/shorts/abc"):
        return study.measure(url, run=run, out_dir=self.out, data_dir=self.data, words=fake_words)

    def test_measure_numbers(self):
        row = self.measure(FakeRun())
        self.assertEqual((row["id"], row["title"], row["channel"], row["views"], row["duration"]),
                         ("abc", "Streamer rages", "Clips NL", 1200000, 24.0))
        self.assertEqual(row["cuts"], [1.5, 4.0])
        self.assertEqual(row["first_cut"], 1.5)
        self.assertAlmostEqual(row["cuts_per_10s"], 0.83, places=2)
        self.assertEqual(row["lufs"], -9.8)
        self.assertEqual(row["first_words"], "Nee man!")
        self.assertTrue((self.out / "sheets" / row["sheet"]).is_file())

    def test_measure_uses_scene_threshold(self):
        run = FakeRun()
        self.measure(run)
        self.assertTrue(any("select='gt(scene,0.3)',showinfo" in " ".join(map(str, c)) for c in run.cmds))

    def test_measure_merges_video_and_audio(self):   # Shorts have no combined format, only DASH streams
        run = FakeRun()
        self.measure(run)
        cmd = next(c for c in run.cmds if "yt_dlp" in " ".join(map(str, c)))
        self.assertEqual(cmd[cmd.index("-f") + 1], "bv*[height<=1280]+ba/b")
        self.assertIn("--ffmpeg-location", cmd)

    def test_measure_deletes_download(self):
        run = FakeRun()
        self.measure(run)
        self.assertFalse(run.downloaded.exists())
        self.assertEqual([p.name for p in self.out.iterdir()], ["sheets"])

    def test_measure_download_failure(self):
        run = FakeRun(fail_download=True)
        with self.assertRaises(study.StudyError):
            self.measure(run)
        self.assertFalse(run.downloaded.exists())
        self.assertFalse((self.data / "study.jsonl").exists())

    def test_study_jsonl_append_only_numbers(self):
        self.measure(FakeRun())
        self.measure(FakeRun())
        rows = [json.loads(x) for x in (self.data / "study.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 2)
        for key, value in rows[0].items():   # no local paths in the synced file (two PCs)
            if isinstance(value, str) and ("\\" in value or "/" in value):
                self.assertEqual(key, "url")
        self.assertEqual(rows[0]["sheet"], rows[0]["id"] + ".jpg")
        self.assertIn("measured_at", rows[0])


class FakeYouTube:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        if url.endswith("/search"):
            return {"items": [{"id": {"videoId": v}} for v in ("s1", "s2", "long")]}
        return {"items": [
            {"id": "s1", "snippet": {"title": "small", "channelTitle": "A", "publishedAt": "2026-05-01T00:00:00Z"},
             "statistics": {"viewCount": "1000", "likeCount": "10"}, "contentDetails": {"duration": "PT30S"}},
            {"id": "s2", "snippet": {"title": "big", "channelTitle": "B", "publishedAt": "2026-06-01T00:00:00Z"},
             "statistics": {"viewCount": "900000", "likeCount": "5000"}, "contentDetails": {"duration": "PT45S"}},
            {"id": "long", "snippet": {"title": "vod", "channelTitle": "C", "publishedAt": "2026-06-01T00:00:00Z"},
             "statistics": {"viewCount": "5000000"}, "contentDetails": {"duration": "PT12M"}}]}


class Find(unittest.TestCase):
    def test_find_filters_and_shapes(self):
        g = FakeYouTube()
        got = study.find("twitch streamer rage", {"api_key": "K"}, http=g, now=lambda: NOW, limit=10)
        url, p = g.calls[0]
        self.assertTrue(url.endswith("/search"))
        self.assertEqual((p["q"], p["type"], p["videoDuration"], p["order"], p["maxResults"], p["key"]),
                         ("twitch streamer rage", "video", "short", "viewCount", 10, "K"))
        self.assertEqual(p["publishedAfter"][:4], "2026")      # 12 months before NOW (2027-01-15)
        self.assertEqual(g.calls[1][1]["part"], "statistics,contentDetails,snippet")
        self.assertEqual([v["id"] for v in got], ["s2", "s1"])   # most views first, the 12-minute video left out
        self.assertEqual(got[0], {"id": "s2", "url": "https://www.youtube.com/shorts/s2", "title": "big",
                                  "channel": "B", "views": 900000, "likes": 5000, "duration": 45,
                                  "published": "2026-06-01"})

    def test_find_without_key(self):
        with self.assertRaises(study.StudyError):
            study.find("x", {}, http=FakeYouTube(), now=lambda: NOW)


if __name__ == "__main__":
    unittest.main()
