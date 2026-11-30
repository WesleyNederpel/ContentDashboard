"""retention.py: per-Short YouTube retention, fetched while the post is young, lined up with the cuts."""
import calendar
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import retention  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

DAY = 86400.0
POSTED = "2026-11-01T12:00:00Z"
T0 = calendar.timegm(time.strptime(POSTED, "%Y-%m-%dT%H:%M:%SZ"))


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def rec(fetched_at, final=False):
    return {"fetched_at": iso(fetched_at), "final": final}


class FakeAnalytics:
    def __init__(self, curve_rows=None, totals_rows=None, fail_for=()):
        self.calls = []
        self.curve_rows = [[0.01, 1.2, 0.6], [0.5, 0.7, 0.5], [1.0, 0.3, 0.4]] if curve_rows is None else curve_rows
        self.totals_rows = [[120, 9.5, 62.3]] if totals_rows is None else totals_rows
        self.fail_for = fail_for

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, dict(params or {}), dict(headers or {})))
        if any(v in (params or {}).get("filters", "") for v in self.fail_for):
            raise PlatformError("HTTP 500: boom")
        if "elapsedVideoTimeRatio" in (params or {}).get("dimensions", ""):
            return {"rows": self.curve_rows} if self.curve_rows else {}
        return {"rows": self.totals_rows} if self.totals_rows else {}


class FakeCreds:
    def __init__(self, **yt):
        self.data = {"youtube": {"client_id": "C", "client_secret": "S", "refresh": "R", "token": "T",
                                 "token_expires_at": 10 ** 12, **yt}}
        self.puts = []

    def get(self, platform):
        return dict(self.data.get(platform, {}))

    def put(self, platform, **values):
        self.puts.append(values)
        self.data.setdefault(platform, {}).update(values)


class Due(unittest.TestCase):
    def test_due_rules(self):
        self.assertFalse(retention.due(None, POSTED, T0 + 0.5 * DAY))
        self.assertTrue(retention.due(None, POSTED, T0 + 2 * DAY))
        self.assertFalse(retention.due(rec(T0 + 5 * DAY - 10 * 3600), POSTED, T0 + 5 * DAY))
        self.assertTrue(retention.due(rec(T0 + 5 * DAY - 21 * 3600), POSTED, T0 + 5 * DAY))
        self.assertTrue(retention.due(rec(T0 + 27 * DAY), POSTED, T0 + 29 * DAY))
        self.assertFalse(retention.due(rec(T0 + 29 * DAY, final=True), POSTED, T0 + 40 * DAY))

    def test_due_needs_a_post_date(self):
        self.assertFalse(retention.due(None, "", T0 + 2 * DAY))

    def test_due_old_post_gets_one_final_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, stats = Path(tmp) / "ret", Path(tmp) / "data"
            _links(stats, {"v1": "Y1"}, {"Y1": POSTED})
            now = T0 + 60 * DAY
            self.assertEqual(retention.fetch_all(data, stats, FakeCreds(), FakeAnalytics(), lambda: now), ["v1"])
            stored = retention.load("v1", data)
            self.assertTrue(stored["final"])
            self.assertEqual(retention.fetch_all(data, stats, FakeCreds(), FakeAnalytics(), lambda: now + 5 * DAY), [])


def _links(stats, videos, posted):
    stats.mkdir(parents=True, exist_ok=True)
    (stats / "posts.json").write_text(json.dumps(
        {"_ignored": [], **{v: {"youtube": {"id": i, "url": "u"}} for v, i in videos.items()},
         "tiktok-only": {"tiktok": {"id": "T1", "url": "u"}}}), encoding="utf-8")
    (stats / "stats").mkdir(exist_ok=True)
    rows = [{"platform": "youtube", "post_id": i, "posted_at": p, "fetched_at": "2026-11-02T00:00:00Z"}
            for i, p in posted.items()]
    (stats / "stats" / "2026-11.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


class FetchOne(unittest.TestCase):
    def test_fetch_one_builds_requests(self):
        g = FakeAnalytics()
        out = retention.fetch_one("TOK", "VID", "2026-11-01", "2026-11-05", http=g)
        (m1, u1, p1, h1), (m2, u2, p2, h2) = g.calls
        self.assertEqual((m1, u1), ("GET", "https://youtubeanalytics.googleapis.com/v2/reports"))
        self.assertEqual(h1["Authorization"], "Bearer TOK")
        self.assertEqual(p1, {"ids": "channel==MINE", "filters": "video==VID", "startDate": "2026-11-01",
                              "endDate": "2026-11-05", "dimensions": "elapsedVideoTimeRatio",
                              "metrics": "audienceWatchRatio,relativeRetentionPerformance"})
        self.assertEqual(p2["metrics"], "views,averageViewDuration,averageViewPercentage")
        self.assertNotIn("dimensions", p2)
        self.assertEqual(h2["Authorization"], "Bearer TOK")
        self.assertEqual(out["curve"], [[0.01, 1.2, 0.6], [0.5, 0.7, 0.5], [1.0, 0.3, 0.4]])
        self.assertEqual(out["totals"], {"views": 120, "avg_view_duration": 9.5, "avg_view_pct": 62.3})

    def test_fetch_one_empty_rows(self):
        out = retention.fetch_one("TOK", "VID", "2026-11-01", "2026-11-05", http=FakeAnalytics([], []))
        self.assertEqual(out["curve"], [])
        self.assertEqual(out["totals"], {"views": None, "avg_view_duration": None, "avg_view_pct": None})


class FetchAll(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data, self.stats = Path(self.tmp.name) / "ret", Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_fetch_all_writes_due_videos_only(self):
        _links(self.stats, {"v1": "Y1", "v2": "Y2"}, {"Y1": POSTED, "Y2": POSTED})
        now = T0 + 5 * DAY
        retention.store("v2", {"video": "v2", "fetched_at": iso(now - 3600), "final": False}, self.data)
        g = FakeAnalytics()
        self.assertEqual(retention.fetch_all(self.data, self.stats, FakeCreds(), g, lambda: now), ["v1"])
        r = retention.load("v1", self.data)
        self.assertEqual((r["video"], r["post_id"], r["posted_at"], r["fetched_at"], r["final"]),
                         ("v1", "Y1", POSTED, iso(now), False))
        self.assertEqual(r["age_days"], 5.0)
        self.assertEqual(len(r["curve"]), 3)
        self.assertEqual(g.calls[0][2]["endDate"], "2026-11-06")
        self.assertFalse((self.data / "v1.json.tmp").exists())

    def test_fetch_all_not_logged_in_does_nothing(self):
        _links(self.stats, {"v1": "Y1"}, {"Y1": POSTED})
        g = FakeAnalytics()
        self.assertEqual(retention.fetch_all(self.data, self.stats, FakeCreds(refresh=""), g, lambda: T0 + 5 * DAY), [])
        self.assertEqual(g.calls, [])

    def test_fetch_all_reconnect_stops_quietly(self):
        _links(self.stats, {"v1": "Y1"}, {"Y1": POSTED})
        creds = FakeCreds(token_expires_at=0)

        def google(method, url, **kw):
            raise PlatformError("HTTP 400: Token has been expired or revoked.")

        self.assertEqual(retention.fetch_all(self.data, self.stats, creds, google, lambda: T0 + 5 * DAY), [])
        self.assertIn({"reconnect": True}, creds.puts)

    def test_fetch_all_network_error_keeps_login(self):
        _links(self.stats, {"v1": "Y1"}, {"Y1": POSTED})
        creds = FakeCreds(token_expires_at=0)

        def google(method, url, **kw):
            raise PlatformError("request failed: timed out")

        self.assertEqual(retention.fetch_all(self.data, self.stats, creds, google, lambda: T0 + 5 * DAY), [])
        self.assertNotIn({"reconnect": True}, creds.puts)

    def test_fetch_all_403_on_one_video_keeps_others_and_login(self):
        _links(self.stats, {"v1": "Y1", "v2": "Y2"}, {"Y1": POSTED, "Y2": POSTED})
        g = FakeAnalytics()

        def google(method, url, params=None, **kw):
            if "Y1" in (params or {}).get("filters", ""):
                raise PlatformError("HTTP 403: Forbidden", reconnect=True)
            return g(method, url, params=params, **kw)

        creds = FakeCreds()
        self.assertEqual(retention.fetch_all(self.data, self.stats, creds, google, lambda: T0 + 5 * DAY), ["v2"])
        self.assertNotIn({"reconnect": True}, creds.puts)

    def test_fetch_all_401_stops_and_asks_login(self):
        _links(self.stats, {"v1": "Y1", "v2": "Y2"}, {"Y1": POSTED, "Y2": POSTED})

        def google(method, url, **kw):
            raise PlatformError("HTTP 401: Invalid Credentials", reconnect=True)

        creds = FakeCreds()
        self.assertEqual(retention.fetch_all(self.data, self.stats, creds, google, lambda: T0 + 5 * DAY), [])
        self.assertIn({"reconnect": True}, creds.puts)

    def test_fetch_all_one_video_failing_keeps_others(self):
        _links(self.stats, {"v1": "Y1", "v2": "Y2"}, {"Y1": POSTED, "Y2": POSTED})
        g = FakeAnalytics(fail_for=("Y1",))
        self.assertEqual(retention.fetch_all(self.data, self.stats, FakeCreds(), g, lambda: T0 + 5 * DAY), ["v2"])
        self.assertIsNone(retention.load("v1", self.data))

    def test_fetch_all_stores_refreshed_token(self):
        _links(self.stats, {"v1": "Y1"}, {"Y1": POSTED})
        creds = FakeCreds(token_expires_at=0)

        def google(method, url, **kw):
            if "oauth2" in url:
                return {"access_token": "NEW", "expires_in": 3599}
            return FakeAnalytics()(method, url, **kw)

        retention.fetch_all(self.data, self.stats, creds, google, lambda: T0 + 5 * DAY)
        self.assertEqual(creds.data["youtube"]["token"], "NEW")


JUMPEN = (HERE / "fixtures" / "retention" / "jumpen.md").read_text(encoding="utf-8")


def note(cuts, duration=20.0):
    rows = "\n".join(f"| {i} | {a} | `inbox/x.mp4` | 00:00.00-00:01.00 | {what} |" for i, a, what in cuts)
    return (f"---\ntype: clip-log\nduration: {duration}\n---\n# x\n\n## Cuts\n"
            f"| # | Output | Source | Source time | What |\n|---|---|---|---|---|\n{rows}\n\n## SFX\n- none\n")


def flat_curve(duration, points):
    """points: [(second, watch)] -> a curve [[ratio, watch, rel]]."""
    return [[round(t / duration, 4), w, 0.5] for t, w in points]


class Lineup(unittest.TestCase):
    def test_parse_cuts(self):
        parts = retention.parse_cuts(JUMPEN)
        self.assertEqual(len(parts), 11)
        self.assertEqual((parts[0]["label"], parts[0]["start"], parts[0]["end"]), ("tease", 0.0, 2.35))
        self.assertTrue(parts[0]["what"].startswith("tease"))
        self.assertEqual((parts[1]["label"], parts[1]["start"], parts[1]["end"]), ("seg2", 2.35, 8.05))
        self.assertEqual((parts[-1]["label"], parts[-1]["start"], parts[-1]["end"]), ("outro", 46.29, 47.29))
        self.assertEqual(retention.parse_cuts("# no table\n"), [])

    def test_note_duration(self):
        self.assertEqual(retention.note_duration(JUMPEN), 47.3)
        self.assertIsNone(retention.note_duration("# nothing\n"))

    def test_at_interpolates(self):
        curve = [[0.0, 1.0, 0.5], [0.5, 0.6, 0.5], [1.0, 0.2, 0.5]]
        self.assertAlmostEqual(retention.at(curve, 5.0, 20.0), 0.8)
        self.assertAlmostEqual(retention.at(curve, 10.0, 20.0), 0.6)
        self.assertAlmostEqual(retention.at(curve, 30.0, 20.0), 0.2)    # past the end: the last point
        self.assertIsNone(retention.at([], 3.0, 20.0))
        self.assertIsNone(retention.at(curve, 3.0, None))

    def test_drops_threshold(self):
        d = 20.0
        self.assertEqual(retention.drops(flat_curve(d, [(0, 1.0), (4, 1.0), (5, 0.89), (10, 0.89)]), d),
                         [(4.0, 0.11)])
        self.assertEqual(retention.drops(flat_curve(d, [(0, 1.0), (4, 1.0), (5, 0.91), (10, 0.91)]), d), [])
        self.assertEqual(retention.drops(flat_curve(d, [(0, 1.0), (4, 1.0), (7, 0.8)]), d), [])  # over 3 s: slow

    def test_drop_after_a_cut_is_labelled_with_the_part_after_it(self):
        parts = retention.parse_cuts(note([(1, "00:00.00-00:10.00", "a"), (2, "00:10.00-00:20.00", "b")]))
        record = {"curve": flat_curve(20.0, [(0, 1.0), (9, 1.0), (10, 0.98), (11, 0.8), (20, 0.8)])}
        r = retention.video_report(record, parts, 20.0)
        self.assertEqual([lab for _, _, lab in r["drops"]], ["seg2"])

    def test_markdown_tease_is_a_tease(self):
        parts = retention.parse_cuts(note([(1, "00:00.00-00:01.00", "**Tease** (greyed): the laugh"),
                                           (2, "00:01.00-00:20.00", "a")]))
        self.assertEqual([p["label"] for p in parts], ["tease", "seg2"])

    def test_drops_one_per_fall(self):
        d = 20.0
        got = retention.drops(flat_curve(d, [(0, 1.0), (1, 0.9), (2, 0.78), (3, 0.7), (10, 0.7)]), d)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], 0.0)
        self.assertAlmostEqual(got[0][1], 0.22)

    def test_video_report_labels_drop_with_part(self):
        parts = retention.parse_cuts(note([(1, "00:00.00-00:02.00", "tease: facecam"),
                                           (2, "00:02.00-00:10.00", "the fall"),
                                           (3, "00:10.00-00:19.00", "the talk"),
                                           ("outro", "00:19.00-00:20.00", "face freeze")]))
        record = {"totals": {"views": 50, "avg_view_duration": 9.0, "avg_view_pct": 45.0},
                  "curve": flat_curve(20.0, [(0, 1.0), (2, 0.9), (3, 0.9), (12, 0.8), (13, 0.6), (20, 0.5)])}
        r = retention.video_report(record, parts, 20.0)
        self.assertEqual(r["pct_viewed"], 45.0)
        self.assertAlmostEqual(r["at_3s"], 0.9)
        self.assertEqual(r["end"], 0.5)
        self.assertEqual([(s, lab) for s, _, lab in r["drops"]], [(12.0, "seg3")])
        self.assertAlmostEqual(r["drops"][0][1], 0.2)
        tease = r["parts"][0]
        self.assertEqual(tease["label"], "tease")
        self.assertAlmostEqual(tease["start_ret"], 1.0)
        self.assertAlmostEqual(tease["end_ret"], 0.9)
        self.assertAlmostEqual(tease["per_s"], 0.05)
        self.assertEqual([p["type"] for p in r["parts"]], ["tease", "first", "last", "outro"])


class Report(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data, self.notes = Path(self.tmp.name) / "ret", Path(self.tmp.name) / "clips"
        self.notes.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, video, cuts, points, posted, fetched="2026-11-10T00:00:00Z", duration=20.0):
        if cuts is not None:
            (self.notes / f"{video}.md").write_text(note(cuts, duration), encoding="utf-8")
        retention.store(video, {"video": video, "post_id": "Y" + video, "posted_at": posted, "fetched_at": fetched,
                                "age_days": 3.0, "final": False,
                                "totals": {"views": 100, "avg_view_duration": 8.0, "avg_view_pct": 40.0},
                                "curve": flat_curve(duration, points) if points else []}, self.data)

    def test_report_empty(self):
        self.assertIn("no retention data yet", retention.report(self.data, self.notes))

    def test_report_cross_video_needs_n(self):
        cuts = [(1, "00:00.00-00:02.00", "tease: facecam only"), (2, "00:02.00-00:10.00", "a"),
                (3, "00:10.00-00:19.00", "b"), ("outro", "00:19.00-00:20.00", "face freeze")]
        plain = [(1, "00:00.00-00:10.00", "a"), (2, "00:10.00-00:19.00", "b"),
                 ("outro", "00:19.00-00:20.00", "face freeze")]
        self.add("2026-11-01-a", cuts, [(0, 1.0), (2, 0.9), (20, 0.5)], "2026-11-01T10:00:00Z")
        self.add("2026-11-02-b", cuts, [(0, 1.0), (2, 0.7), (20, 0.3)], "2026-11-02T10:00:00Z")
        self.add("2026-11-03-c", plain, [(0, 1.0), (3, 0.6), (20, 0.2)], "2026-11-03T10:00:00Z")
        out = retention.report(self.data, self.notes)
        self.assertLess(out.index("2026-11-03-c"), out.index("2026-11-01-a"))        # newest first
        self.assertRegex(out, r"after the tease: median 80% \(n=2\)")
        self.assertIn("(n=3)", out)
        self.assertRegex(out, r"facecam tease.*\(n=2\)")
        self.assertRegex(out, r"other.*\(n=1\)")
        self.assertTrue((self.data / "_reported.json").exists())

    def test_report_group_without_view_pct_shows_dash(self):
        self.add("2026-11-01-a", [(1, "00:00.00-00:20.00", "a")], [(0, 1.0), (20, 0.5)], "2026-11-01T10:00:00Z")
        rec = retention.load("2026-11-01-a", self.data)
        rec["totals"]["avg_view_pct"] = None
        retention.store("2026-11-01-a", rec, self.data)
        out = retention.report(self.data, self.notes)
        self.assertRegex(out, r"other: at 3 s \S+, viewed - \(n=1\)")

    def test_report_without_cuts(self):
        self.add("2026-11-01-old", None, [(0, 1.0), (20, 0.5)], "2026-11-01T10:00:00Z")
        self.add("2026-11-02-new", [(1, "00:00.00-00:20.00", "a")], [], "2026-11-02T10:00:00Z")
        out = retention.report(self.data, self.notes)
        old = next(x for x in out.splitlines() if "2026-11-01-old" in x)
        self.assertIn("no Cuts table", old)
        self.assertIn("end 50%", old)
        self.assertIn("no curve yet", next(x for x in out.splitlines() if "2026-11-02-new" in x))

    def test_new_since_report(self):
        self.add("2026-11-01-a", None, [(0, 1.0), (20, 0.5)], "2026-11-01T10:00:00Z", fetched="2026-11-05T00:00:00Z")
        self.assertEqual(retention.new_since_report(self.data), 1)
        retention.report(self.data, self.notes, now=lambda: retention._ts("2026-11-06T00:00:00Z"))
        self.assertEqual(retention.new_since_report(self.data), 0)
        self.add("2026-11-01-a", None, [(0, 1.0), (20, 0.5)], "2026-11-01T10:00:00Z", fetched="2026-11-07T00:00:00Z")
        self.assertEqual(retention.new_since_report(self.data), 1)
        self.assertEqual(retention.new_since_report(Path(self.tmp.name) / "none"), 0)

    def test_outcome(self):
        self.add("2026-11-01-a", [(1, "00:00.00-00:20.00", "a")], [(0, 1.0), (3, 0.7), (20, 0.5)],
                 "2026-11-01T10:00:00Z")
        got = retention.outcome("2026-11-01-a", self.data, self.notes)
        self.assertEqual(got["pct_viewed"], 40.0)
        self.assertAlmostEqual(got["at_3s"], 0.7)
        self.assertEqual(got["end"], 0.5)
        self.assertIsNone(retention.outcome("missing", self.data, self.notes))


if __name__ == "__main__":
    unittest.main()
