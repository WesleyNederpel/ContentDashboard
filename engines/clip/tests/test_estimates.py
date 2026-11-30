"""estimates: Claude's view estimates for stream moments checked against the real views at 48 h and 7 d."""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import estimates  # noqa: E402
import statsstore  # noqa: E402
import streams  # noqa: E402

POSTED = "2026-11-01T00:00:00Z"
POSTED_TS = datetime.datetime(2026, 11, 1, tzinfo=datetime.timezone.utc).timestamp()


def at(hours):
    """ISO time `hours` after the post went up."""
    return (datetime.datetime.fromtimestamp(POSTED_TS + hours * 3600, datetime.timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ"))


def row(hours, views, post_id="p1", platform="tiktok", posted=POSTED):
    return {"platform": platform, "post_id": post_id, "url": "", "caption": "", "posted_at": posted,
            "views": views, "likes": 0, "comments": 0, "shares": 0, "saves": 0, "fetched_at": at(hours),
            "source": "test"}


def band(low, high, **over):
    return {"low": low, "high": high, "vs_median": 1.0, "confidence": "low", "why": "test", **over}


class ViewsAt(unittest.TestCase):
    def views(self, rows, hours=48, tol=6, post_id="p1", platform="tiktok", posted=POSTED):
        return estimates.views_at(rows, platform, post_id, posted, hours, tol)

    def test_views_at_nearest_within_tolerance(self):
        rows = [row(30, 10), row(44, 100), row(49, 150), row(53, 170), row(60, 999)]
        self.assertEqual(self.views(rows), 150)   # 1 h from the checkpoint beats 4 h and 5 h
        self.assertEqual(self.views([row(54, 170)]), 170)   # exactly on the tolerance counts
        self.assertEqual(self.views([row(150, 800), row(190, 900)], hours=168, tol=24), 800)   # 7 d: +-24 h

    def test_views_at_ignores_other_posts_platforms_and_empty_views(self):
        rows = [row(48, 5, post_id="p2"), row(48, 6, platform="youtube"), row(48, None), row(51, 100)]
        self.assertEqual(self.views(rows), 100)
        self.assertIsNone(self.views([row(48, None)]))

    def test_missing_checkpoint_is_none(self):
        """Review Focus 3: the PC was off around 48 h; the later (different) number must not stand in for it."""
        rows = [row(10, 100), row(80, 400), row(100, 500)]
        self.assertIsNone(self.views(rows))
        self.assertIsNone(self.views([]))
        self.assertIsNone(self.views([row(10, 100)]))   # nothing after the window: unknown, not guessed
        self.assertIsNone(self.views([row(80, 400)]))   # nothing before it either

    def test_unchanged_across_the_window_is_the_earlier_number(self):
        """The store only appends on a change: same views before and after the window means no change in between."""
        self.assertEqual(self.views([row(10, 100), row(80, 100)]), 100)
        self.assertEqual(self.views([row(5, 50), row(10, 100), row(80, 100), row(90, 120)]), 100)

    def test_changed_across_the_window_is_none(self):
        self.assertIsNone(self.views([row(10, 100), row(80, 101)]))
        self.assertIsNone(self.views([row(10, 100), row(80, None), row(90, 130)]))   # next real row differs

    def test_bad_posted_at_is_none(self):
        self.assertIsNone(self.views([row(48, 100)], posted=""))
        self.assertIsNone(self.views([row(48, 100)], posted="yesterday"))


class Fixture(unittest.TestCase):
    """Temp notes/data/streams dirs; this PC is the processor."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.notes, self.data, self.streams = self.dir / "clips", self.dir / "data", self.dir / "streams"
        for d in (self.notes, self.data, self.streams):
            d.mkdir()
        env = mock.patch.dict(os.environ, {"COMPUTERNAME": "HomePC"})
        env.start()
        self.addCleanup(env.stop)
        streams.save_settings({"processor": "homepc"}, self.streams)   # other case: matched case-insensitively
        self.now = POSTED_TS + 10 * 86400   # both checkpoints are over

    def tearDown(self):
        self.tmp.cleanup()

    def moment(self, cid, type_="fail", tiktok=(1000, 3000), youtube=(100, 300)):
        return {"id": cid, "keep": True, "type": type_, "reason": "r", "hook": "h", "clip_length": 20, "rank": 1,
                "estimate": {"tiktok": band(*tiktok), "youtube": band(*youtube)}}

    def stream(self, vod="2000000001", moments=None):
        streams.save({"vod": vod, "title": "t", "date": "2026-10-30", "created_at": "2026-10-30T19:00:00Z",
                      "duration": 100, "url": "u", "status": "candidates", "warnings": [], "candidates": [],
                      "curve": [], "moments": moments if moments is not None else [self.moment("c01")]},
                     self.streams)

    def note(self, name, stream='"2000000001"', candidate="c01", date="2026-11-01"):
        extra = (f"stream: {stream}\n" if stream else "") + (f"candidate: {candidate}\n" if candidate else "")
        (self.notes / f"{name}.md").write_text(
            f'---\ntype: clip-log\ndate: {date}\nhook: "h"\n{extra}---\n# {name}\n', encoding="utf-8")

    def post(self, name, platform, post_id, rows):
        statsstore.link(name, platform, post_id, "", self.data)
        statsstore.append_snapshot([{**r, "platform": platform, "post_id": post_id} for r in rows], self.data)

    def check(self, **kw):
        return estimates.check(self.notes, self.data, self.streams, now=kw.pop("now", self.now), **kw)


class Check(Fixture):
    def test_check_inside_and_ratio(self):
        self.stream()
        self.note("kip-lava")
        self.post("kip-lava", "tiktok", "t1", [row(1, 10), row(48, 1500), row(168, 4000)])   # band middle 2000
        self.post("kip-lava", "youtube", "y1", [row(2, 20), row(47, 250), row(120, 400)])    # no 7 d row
        results = {r["platform"]: r for r in self.check()}
        tt, yt = results["tiktok"], results["youtube"]
        self.assertEqual((tt["video"], tt["vod"], tt["candidate"], tt["type"]),
                         ("kip-lava", "2000000001", "c01", "fail"))
        self.assertEqual((tt["low"], tt["high"], tt["views_48h"], tt["views_7d"]), (1000, 3000, 1500, 4000))
        self.assertFalse(tt["inside"])   # judged on the latest checkpoint: 4000 > 3000
        self.assertAlmostEqual(tt["ratio"], 2.0)
        self.assertEqual((yt["views_48h"], yt["views_7d"]), (250, None))
        self.assertTrue(yt["inside"])
        self.assertAlmostEqual(yt["ratio"], 1.25)   # 250 / 200
        self.assertEqual(len(results), 2)

    def test_check_waits_until_the_checkpoint_window_has_closed(self):
        self.stream()
        self.note("kip-lava")
        self.post("kip-lava", "tiktok", "t1", [row(44, 900)])
        self.assertEqual(self.check(now=POSTED_TS + 45 * 3600), [])   # a closer row could still arrive
        self.assertEqual(self.check(now=POSTED_TS + 55 * 3600)[0]["views_48h"], 900)

    def test_check_skips_what_cannot_be_checked(self):
        skipped = self.moment("c02")
        del skipped["estimate"]
        self.stream(moments=[self.moment("c01"), skipped, self.moment("c03")])
        self.note("not-from-a-stream", stream="", candidate="")
        self.note("no-link", candidate="c01")
        self.note("no-rows", candidate="c03")
        self.note("skipped-moment", candidate="c02")
        self.note("other-stream", stream='"999"', candidate="c01")
        self.note("no-checkpoint", candidate="c01")
        self.post("no-rows", "tiktok", "t2", [])   # linked, but never snapshotted
        self.post("no-checkpoint", "tiktok", "t3", [row(10, 5), row(100, 9)])   # PC was off around 48 h
        self.post("skipped-moment", "tiktok", "t4", [row(48, 100)])
        self.post("other-stream", "tiktok", "t5", [row(48, 100)])
        self.post("not-from-a-stream", "tiktok", "t6", [row(48, 100)])
        self.assertEqual(self.check(), [])

    def test_check_reads_a_bare_number_stream_id(self):
        self.stream()
        self.note("kip-lava", stream="2000000001")   # unquoted in the note: dashdata reads it as a float
        self.post("kip-lava", "tiktok", "t1", [row(48, 1500)])
        self.assertEqual(len(self.check()), 1)

    def test_check_runs_only_on_the_processor_pc(self):
        self.stream()
        self.note("kip-lava")
        self.post("kip-lava", "tiktok", "t1", [row(48, 1500)])
        self.assertEqual(len(self.check()), 1)
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            self.assertEqual(self.check(), [])
        streams.save_settings({"processor": ""}, self.streams)
        self.assertEqual(self.check(), [])

    def test_check_zero_band_middle_has_no_ratio(self):
        self.stream(moments=[self.moment("c01", tiktok=(0, 0))])
        self.note("kip-lava")
        self.post("kip-lava", "tiktok", "t1", [row(48, 5)])
        r = self.check()[0]
        self.assertIsNone(r["ratio"])
        self.assertFalse(r["inside"])


def result(type_="fail", platform="tiktok", ratio=1.0, inside=True, video="v", posted=POSTED, **over):
    return {"vod": "1", "candidate": "c01", "video": video, "platform": platform, "type": type_, "low": 100,
            "high": 300, "posted_at": posted, "views_48h": 150, "views_7d": 200, "inside": inside, "ratio": ratio,
            **over}


class Render(unittest.TestCase):
    def test_bias_per_type(self):
        results = [result("fail", ratio=5 / 7), result("fail", ratio=5 / 7), result("fail", ratio=0.3),
                   result("reaction", ratio=2.0), result("skill", ratio=1.0), result("story", ratio=None)]
        text = estimates.render(results)
        self.assertIn("fail: 40 % too high", text)   # median ratio 5/7: the guess was 1.4x the real views
        self.assertIn("reaction: 50 % too low", text)
        self.assertIn("skill: about right", text)
        self.assertNotIn("story", text.split("## Last")[0])   # no ratio, no bias
        self.assertIn("3 checks", text)

    def test_hit_rate_per_platform(self):
        results = [result(platform="tiktok", inside=True), result(platform="tiktok", inside=False),
                   result(platform="tiktok", inside=True), result(platform="youtube", inside=False)]
        text = estimates.render(results)
        self.assertIn("tiktok: 2 of 3 inside the band (67 %)", text)
        self.assertIn("youtube: 0 of 1 inside the band (0 %)", text)

    def test_hit_rate_and_bias_use_7d_checks_only(self):
        early = dict(views_7d=None, views_48h=150)
        results = [result(platform="tiktok", inside=True, ratio=1.0), result(platform="tiktok", inside=False, ratio=0.5),
                   result(platform="tiktok", inside=True, ratio=0.1, **early),
                   result(platform="tiktok", inside=True, ratio=0.1, **early),
                   result(platform="youtube", inside=False, ratio=0.1, **early)]
        text = estimates.render(results)
        self.assertIn("tiktok: 1 of 2 inside the band (50 %)", text)
        self.assertIn("youtube: no 7 d checks yet", text)
        self.assertIn("fail: 33 % too high (2 checks)", text)
        self.assertIn("3 checks are still 48 h only", text)
        self.assertEqual(text.count("| [[v]] |"), 5)   # the table still lists every check (48 h early signal)

    def test_no_48h_only_line_when_all_have_7d(self):
        self.assertNotIn("48 h only", estimates.render([result()]))

    def test_last_20_checks_newest_first(self):
        results = [result(video=f"vid{i:02d}", posted=at(i)) for i in range(25)]
        text = estimates.render(results)
        table = text.split("## Last 20 checks")[1]
        self.assertEqual(table.count("[[vid"), 20)
        self.assertIn("vid24", table)
        self.assertNotIn("vid04", table)

    def test_nothing_checked_yet(self):
        self.assertIn("No estimate has been checked yet", estimates.render([]))


class WriteNote(Fixture):
    def setUp(self):
        super().setUp()
        self.path = self.dir / "estimate-check.md"

    def test_note_keeps_text_outside_markers(self):
        self.path.write_text("---\ntype: estimate-check\n---\n# Estimate check\n\nMy intro.\n\n## Findings\n\n"
                             "<!-- auto -->\nold generated text\n<!-- /auto -->\n\n## My notes\n\nKeep this.\n",
                             encoding="utf-8")
        estimates.write_note([result("fail", ratio=0.5)], self.path, self.streams)
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\ntype: estimate-check\n---\n# Estimate check\n\nMy intro.\n\n## Findings\n\n"
                                        "<!-- auto -->\n"))
        self.assertTrue(text.endswith("<!-- /auto -->\n\n## My notes\n\nKeep this.\n"))
        self.assertIn("fail: 100 % too high", text)
        self.assertNotIn("old generated text", text)
        self.assertEqual(text.count("<!-- auto -->"), 1)

    def test_note_without_markers_gets_a_pair_appended(self):
        original = "# Estimate check\n\n## Findings\n\n(Nothing yet.)\n"
        self.path.write_text(original, encoding="utf-8")
        estimates.write_note([result()], self.path, self.streams)
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(original))   # nothing lost
        self.assertEqual((text.count("<!-- auto -->"), text.count("<!-- /auto -->")), (1, 1))
        estimates.write_note([result()], self.path, self.streams)   # the second run reuses that pair
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_missing_note_is_created(self):
        estimates.write_note([result()], self.path, self.streams)
        self.assertIn("<!-- auto -->", self.path.read_text(encoding="utf-8"))

    def test_unchanged_text_is_not_rewritten(self):
        estimates.write_note([result()], self.path, self.streams)
        os.utime(self.path, ns=(10**18, 10**18))
        estimates.write_note([result()], self.path, self.streams)
        self.assertEqual(self.path.stat().st_mtime_ns, 10**18)   # no OneDrive conflict from an identical rewrite
        estimates.write_note([result(ratio=3.0)], self.path, self.streams)
        self.assertNotEqual(self.path.stat().st_mtime_ns, 10**18)

    def test_crlf_note_with_same_content_is_not_rewritten(self):
        estimates.write_note([result()], self.path, self.streams)
        self.path.write_bytes(self.path.read_bytes().replace(b"\n", b"\r\n"))
        before = self.path.read_bytes()
        estimates.write_note([result()], self.path, self.streams)
        self.assertEqual(self.path.read_bytes(), before)

    def test_only_the_processor_pc_writes(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            estimates.write_note([result()], self.path, self.streams)
        self.assertFalse(self.path.exists())
        self.path.write_text("# mine\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            estimates.write_note([], self.path, self.streams)   # a laptop's empty check must not blank the note
        self.assertEqual(self.path.read_text(encoding="utf-8"), "# mine\n")


if __name__ == "__main__":
    unittest.main()
