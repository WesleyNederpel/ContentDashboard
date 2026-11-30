"""learning: the learning record in data/learning/, the archive of transcript and signals, the outcome table."""
import gzip
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import learning  # noqa: E402
import retention  # noqa: E402
import statsstore  # noqa: E402
import streams  # noqa: E402


def cand(cid, start, score, **more):
    return {"id": cid, "start": start, "end": start + 30.0, "peaks": [], "signals": {"audio": 1.0},
            "score": score, "text": f"tekst {cid}", "silences": [], **more}


def verdict(cid, keep):
    v = {"id": cid, "keep": keep, "type": "reaction", "reason": "r"}
    return v


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.data, self.learn, self.stats, self.work = d / "data", d / "learn", d / "stats", d / "work"
        for p in (self.data, self.stats, self.work):
            p.mkdir()
        self.state = {
            "vod": "3001", "title": "t", "date": "2026-11-20", "created_at": "2026-11-20T19:00:00Z",
            "duration": 3600, "status": "moments", "warnings": [], "curve": [], "moments_at": 1234.5,
            "candidates": [cand("c01", 100.0, 2.5, source="signals"), cand("c02", 500.0, 4.0, source="signals"),
                           cand("c03", 900.0, 3.0, source="signals"),
                           cand("x01", 1200.0, 1.1, source="transcript", near="c02", would_rank=57, why="w")],
            "moments": [verdict("c01", False), verdict("c02", True), verdict("c03", False), verdict("x01", True)]}
        streams.save(self.state, self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def lines(self):
        path = self.learn / "3001.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class Rows(Base):
    def test_rows_local_rank_by_score(self):
        rows = {r["id"]: r for r in learning.record_rows(self.state)}
        self.assertEqual([rows[c]["local_rank"] for c in ("c02", "c03", "c01")], [1, 2, 3])
        self.assertIsNone(rows["x01"]["local_rank"])
        self.assertEqual(rows["x01"]["near"], "c02")
        self.assertEqual(rows["x01"]["would_rank"], 57)
        self.assertEqual(rows["x01"]["why"], "w")
        self.assertEqual(rows["c02"]["verdict"], {"keep": True, "type": "reaction", "reason": "r"})
        self.assertEqual(rows["c02"]["saved_at"], 1234.5)
        self.assertEqual(set(rows["c01"]), {"vod", "id", "source", "start", "end", "text", "signals", "score",
                                            "local_rank", "near", "would_rank", "why", "transcript_read",
                                            "verdict", "saved_at"})

    def test_rows_old_candidates_read_as_signals(self):
        state = dict(self.state, candidates=[cand("c01", 100.0, 2.0)], moments=[])
        row = learning.record_rows(state)[0]
        self.assertEqual(row["source"], "signals")
        self.assertFalse(row["transcript_read"])
        self.assertIsNone(row["verdict"])
        self.assertIsNone(row["near"])

    def test_rows_tie_on_score_earlier_first(self):
        state = dict(self.state, candidates=[cand("c01", 100.0, 3.0), cand("c02", 50.0, 3.0)], moments=[])
        ranks = {r["id"]: r["local_rank"] for r in learning.record_rows(state)}
        self.assertEqual(ranks, {"c02": 1, "c01": 2})

    def test_transcript_read_flag(self):
        state = dict(self.state, transcript_read={"at": 1, "pages": 2, "added": 1})
        self.assertTrue(learning.record_rows(state)[0]["transcript_read"])


class Write(Base):
    def test_write_record_atomic_and_rewritten(self):
        learning.write_record(self.state, self.learn)
        learning.write_record(self.state, self.learn)
        self.assertEqual(len(self.lines()), 4)
        self.assertEqual([p.name for p in self.learn.iterdir()], ["3001.jsonl"])
        self.state["candidates"] = self.state["candidates"][:3]
        learning.write_record(self.state, self.learn)
        self.assertEqual([r["id"] for r in self.lines()], ["c01", "c02", "c03"])

    def test_write_record_safe_sets_and_clears_behind(self):
        with mock.patch("learning.write_record", side_effect=OSError("locked")):
            self.assertEqual(learning.write_record_safe(self.state, self.data, self.learn), "locked")
        self.assertEqual(streams.load("3001", self.data)["record_behind"], "locked")
        self.assertIsNone(learning.write_record_safe(self.state, self.data, self.learn))
        self.assertNotIn("record_behind", streams.load("3001", self.data))
        self.assertNotIn("record_behind", self.state)
        self.assertEqual(len(self.lines()), 4)

    def test_write_record_safe_never_raises_when_state_is_locked_too(self):
        with mock.patch("learning.write_record", side_effect=OSError("locked")), \
                mock.patch("streams.save", side_effect=OSError("state locked")):
            self.assertEqual(learning.write_record_safe(self.state, self.data, self.learn), "locked")
        self.assertEqual(self.state["record_behind"], "locked")

    def test_retry_behind(self):
        self.state["record_behind"] = "locked"
        streams.save(self.state, self.data)
        self.assertEqual(learning.retry_behind(self.data, self.learn), [])
        self.assertNotIn("record_behind", streams.load("3001", self.data))
        self.assertTrue((self.learn / "3001.jsonl").is_file())

    def test_rebuild_all_only_streams_with_moments(self):
        streams.save({"vod": "3002", "created_at": "2026-11-21T00:00:00Z", "candidates": [cand("c01", 1, 1)],
                      "status": "candidates"}, self.data)
        self.assertEqual(learning.rebuild(None, self.data, self.learn), ["3001"])
        self.assertEqual(learning.rebuild(["3002"], self.data, self.learn), ["3002"])
        self.assertTrue((self.learn / "3002.jsonl").is_file())


class Archive(Base):
    def setUp(self):
        super().setUp()
        (self.work / "transcript").mkdir()
        (self.work / "transcript" / "transcript.json").write_text(json.dumps(
            {"segments": [{"start": 1.0, "end": 2.0, "text": " Wat doe jij? ", "words": [{"w": 1}], "x": 3}]}),
            encoding="utf-8")
        (self.work / "signals.npz").write_bytes(b"npz-bytes")

    def test_archive_once(self):
        learning.archive("3001", self.work, self.learn)
        with gzip.open(self.learn / "3001-transcript.json.gz", "rt", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"segments": [{"start": 1.0, "end": 2.0, "text": " Wat doe jij? "}]})
        self.assertEqual((self.learn / "3001-signals.npz").read_bytes(), b"npz-bytes")
        (self.work / "signals.npz").write_bytes(b"changed")
        learning.archive("3001", self.work, self.learn)
        self.assertEqual((self.learn / "3001-signals.npz").read_bytes(), b"npz-bytes")
        self.assertEqual(sorted(p.name for p in self.learn.iterdir()), ["3001-signals.npz", "3001-transcript.json.gz"])

    def test_archive_missing_sources(self):
        shutil.rmtree(self.work)
        learning.archive("3001", self.work, self.learn)   # nothing to copy: no error
        self.assertFalse((self.learn / "3001-signals.npz").exists())


class Table(Base):
    def test_table_joins_outcomes(self):
        self.state["clips"] = {"c02": {"state": "done", "output": "output/v-name.mp4", "approved": 2,
                                       "feedback": [{"version": 1, "text": "korter"}]},
                               "x01": {"state": "rejected", "reject_reason": "saai"}}
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        statsstore.append_snapshot([{"platform": "tiktok", "post_id": "t1", "url": "", "caption": "",
                                     "posted_at": "2026-11-21T00:00:00Z", "views": 500, "likes": 0, "comments": 0,
                                     "shares": 0, "saves": 0, "fetched_at": "2026-11-22T00:00:00Z",
                                     "source": "test"}], self.stats)
        statsstore.link("v-name", "tiktok", "t1", "", self.stats)
        rows = {r["id"]: r for r in learning.table(self.data, self.learn, self.stats)}
        self.assertEqual(rows["c02"]["outcome"], {"fetched": True, "approved": 2, "rejected": None, "feedback": 1,
                                                  "views": {"tiktok": 500, "youtube": None}, "retention": None,
                                                  "instagram": None, "score": {1: None, 3: None, 7: None}, "pick": None})
        self.assertEqual(rows["c01"]["outcome"], {"fetched": False, "approved": None, "rejected": None,
                                                  "feedback": 0, "views": {"tiktok": None, "youtube": None},
                                                  "retention": None, "instagram": None, "score": None, "pick": None})
        self.assertEqual(rows["x01"]["outcome"]["rejected"], "saai")

    def test_table_ignores_taste_file(self):
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        (self.learn / "taste.jsonl").write_text('{"video": "v", "chosen": "a", "at": 1.0}\n', encoding="utf-8")
        rows = learning.table(self.data, self.learn, self.stats)
        self.assertTrue(rows)
        self.assertTrue(all("id" in r for r in rows))

    def test_table_outcome_has_pick(self):
        self.state["clips"] = {"c02": {"state": "done", "output": "output/v-name.mp4", "approved": 2}}
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        (self.learn / "taste.jsonl").write_text(
            json.dumps({"video": "v-name", "chosen": "b", "differs": ["hook"], "at": 5.0}) + "\n", encoding="utf-8")
        rows = {r["id"]: r for r in learning.table(self.data, self.learn, self.stats)}
        self.assertEqual(rows["c02"]["outcome"]["pick"], {"chosen": "b", "differs": ["hook"]})
        self.assertIsNone(rows["c01"]["outcome"]["pick"])

    def ig(self, post_id, views, clip, queue_ig=None):
        """Clip c02 approved as v-name, its Instagram post post_id with views; queue_ig: the queue's instagram."""
        self.state["clips"] = {"c02": clip}
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        statsstore.append_snapshot([{"platform": "instagram", "post_id": post_id, "url": "", "caption": "",
                                     "posted_at": "2026-11-21T00:00:00Z", "views": views, "likes": 0,
                                     "comments": 0, "shares": 0, "saves": 0, "fetched_at": "2026-11-22T00:00:00Z",
                                     "source": "test"}], self.stats)
        statsstore.link("v-name", "instagram", post_id, "", self.stats)
        if queue_ig is not None:
            (self.stats / "queue.json").write_text(json.dumps({"entries": [{"name": "v-name", "instagram": queue_ig}]}),
                                                   encoding="utf-8")
        return {r["id"]: r for r in learning.table(self.data, self.learn, self.stats)}["c02"]["outcome"]

    def test_gta_trial_reel_views_with_the_version_it_showed(self):   # v1 went out, v2 was approved
        got = self.ig("M1", 1500, {"state": "done", "output": "output/v-name.mp4", "approved": 2,
                                   "trial": {"state": "live", "id": "M1", "version": 1}})
        self.assertEqual(got["instagram"], {"views": 1500, "trial": True, "version": 1})

    def test_queue_trial_reel_views_are_the_approved_version(self):
        got = self.ig("M2", 300, {"state": "done", "output": "output/v-name.mp4", "approved": 2},
                      {"state": "live", "trial": True, "trial_ok": True, "id": "M2"})
        self.assertEqual(got["instagram"], {"views": 300, "trial": True, "version": 2})

    def test_old_normal_reel_is_not_a_trial(self):   # before 2026-11-27: not comparable with Trial Reels
        got = self.ig("M3", 90, {"state": "done", "output": "output/v-name.mp4", "approved": 1},
                      {"state": "live", "id": "M3"})
        self.assertEqual(got["instagram"], {"views": 90, "trial": False, "version": 1})

    def test_trial_that_came_out_as_a_normal_reel_is_not_a_trial(self):
        got = self.ig("M4", 90, {"state": "done", "output": "output/v-name.mp4", "approved": 1},
                      {"state": "live", "trial": True, "trial_ok": False, "id": "M4"})
        self.assertFalse(got["instagram"]["trial"])

    def test_learning_outcome_has_retention(self):
        import retention
        self.state["clips"] = {"c02": {"state": "done", "output": "output/v-name.mp4", "approved": 1}}
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        notes = self.stats / "clips"
        notes.mkdir(parents=True)
        (notes / "v-name.md").write_text("---\nduration: 20.0\n---\n", encoding="utf-8")
        retention.store("v-name", {"video": "v-name", "fetched_at": "2026-11-22T00:00:00Z",
                                   "totals": {"views": 9, "avg_view_duration": 8.0, "avg_view_pct": 40.0},
                                   "curve": [[0.0, 1.0, 0.5], [0.15, 0.7, 0.5], [1.0, 0.5, 0.5]]},
                        self.stats / "retention")
        rows = {r["id"]: r for r in learning.table(self.data, self.learn, self.stats, notes_dir=notes)}
        got = rows["c02"]["outcome"]["retention"]
        self.assertEqual((got["pct_viewed"], got["end"]), (40.0, 0.5))
        self.assertAlmostEqual(got["at_3s"], 0.7)
        self.assertIsNone(rows["c01"]["outcome"]["retention"])


NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc).timestamp()


def vid(name, days_ago, s1=None, s3=None, s7=None, game="Among Us", ratios=None, **more):
    """One video_scores row posted `days_ago` days before NOW (19:30 Dutch time = 18:30 UTC)."""
    posted = datetime.fromtimestamp(NOW, tz=timezone.utc).replace(hour=18, minute=30) - timedelta(days=days_ago)
    base = {"video": name, "type": "clip", "game": game, "duration": 30.0, "hook": "Wacht maar", "tease": False,
            "posted_at": posted.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "platforms": {p: {"views": {1: None, 3: None, 7: None}, "ratio": {1: None, 3: r, 7: None}}
                          for p, r in (ratios or {"tiktok": s3}).items()},
            "score": {1: s1, 3: s3, 7: s7}}
    base.update(more)
    return base


def fixture_videos():
    vids = [vid("v1", 4, s1=1.0, s3=1.5, game="Among Us", ratios={"tiktok": 2.0, "youtube": 1.0}),
            vid("v_young", 1.5, s1=0.8)]
    for i, (s3, s7) in enumerate([(1.0, 1.0), (1.2, 1.1), (1.2, 1.2), (1.4, 1.1)]):
        vids.append(vid(f"g{i + 2}", 10 + i * 5, s3=s3, s7=s7, game="GTA 6"))
    vids.append(vid("g_old", 40, s3=2.0, s7=0.9, game="GTA 6"))
    return vids


class Reports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name) / "data"
        self.many_dir = Path(self.tmp.name) / "many"
        self.notes = Path(self.tmp.name) / "notes"
        for p in (self.d, self.many_dir, self.notes):
            p.mkdir()
        self.many = self.many_dir
        (self.d / "retention").mkdir()
        retention.store("v1", {"video": "v1", "fetched_at": "2026-11-19T00:00:00Z", "totals": {}, "curve": []},
                        self.d / "retention")
        self.videos = fixture_videos()
        self.big = [vid(f"m{i}", 1 + i * 0.2, s1=1.0, s3=0.5 + i * 0.1, game=f"Game {i // 2}", type=f"type{i}",
                        hook="Wat?" if i % 2 else "Nee", duration=10.0 + i * 5, tease=bool(i % 2))
                    for i in range(40)]
        p = mock.patch("scores.video_scores", side_effect=lambda data_dir=None, *a, **k:
                       self.big if data_dir == self.many_dir else self.videos)
        p.start()
        self.addCleanup(p.stop)


class Daily(Reports):
    def test_daily_lists_videos_that_reached_an_age_since_last_daily(self):
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertIn("v1  day 3  score 1.50  tiktok 2.00 youtube 1.00", lines)

    def test_daily_skips_ages_before_the_last_daily(self):
        (self.d / "learning").mkdir()
        (self.d / "learning" / "state.json").write_text(
            json.dumps({"daily": "2026-11-19T18:00:00Z"}), encoding="utf-8")   # v1 reached day 3 on 11-19 18:30
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertTrue(any(l.startswith("v1  day 3") for l in lines))
        (self.d / "learning" / "state.json").write_text(
            json.dumps({"daily": "2026-11-19T19:00:00Z"}), encoding="utf-8")
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertFalse(any(l.startswith("v1  day") for l in lines))

    def test_daily_best_and_worst_by_day3_only(self):
        lines = "\n".join(learning.daily_report(self.d, self.notes, now=lambda: NOW))
        self.assertIn("best (day 3): v1 1.50", lines)
        self.assertNotIn("v_young", lines.split("best")[1])        # only day 1 reached: listed, not ranked
        self.assertIn("v_young  day 1", lines)

    def test_daily_group_lines_have_n(self):
        self.assertIn("game GTA 6: median 1.20 (n=4)", learning.daily_report(self.d, self.notes, now=lambda: NOW))

    def test_daily_shows_retention_flag_without_clearing(self):
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertTrue(any("new retention data" in l for l in lines))
        self.assertGreater(retention.new_since_report(self.d / "retention"), 0)

    def test_daily_at_most_40_lines(self):
        self.assertLessEqual(len(learning.daily_report(self.many, self.notes, now=lambda: NOW)), 40)

    def test_groups_hook_length_slot(self):
        v = vid("x", 2, s3=1.0, hook="Echt?", duration=45.0)
        g = learning.group_values(v)
        self.assertEqual((g["hook_kind"], g["length"], g["slot"], g["tease"]), ("question", ">40 s", "19:30", "no tease"))
        self.assertEqual(learning.group_values(vid("y", 2, hook="\u201cHi\u201d", duration=10.0))["hook_kind"], "quote")
        self.assertEqual(learning.group_values(vid("z", 2, duration=30.0, hook="Kijk"))["length"], "20-40 s")

    def test_daily_says_how_many_groups_were_cut(self):
        lines = learning.daily_report(self.many, self.notes, now=lambda: NOW)
        self.assertEqual(len(lines), 40)
        self.assertTrue(any(l.startswith("... and ") and l.endswith(" more groups") for l in lines))


def put_picks(learn_dir, rows):
    learn_dir.mkdir(parents=True, exist_ok=True)
    (learn_dir / "taste.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def pick_row(video, chosen, differs, at, **more):
    return {"video": video, "chosen": chosen, "differs": differs, "at": at, "why": "",
            "a": {"note": "hook A"}, "b": {"note": "hook B"}, **more}


class Taste(Reports):
    def test_daily_has_taste_lines_within_40(self):
        at = NOW - 3600
        put_picks(self.many / "learning", [pick_row("pv1", "b", ["hook"], at)])
        lines = learning.daily_report(self.many, self.notes, now=lambda: NOW)
        self.assertLessEqual(len(lines), 40)
        text = "\n".join(lines)
        self.assertIn("pv1  picked B (hook)", text)
        self.assertIn("A picked: 0 of 1 in the last 7 days", text)
        self.assertLess(text.index("pv1  picked B"), text.index("groups (day 3"))

    def test_daily_without_picks_has_no_taste_lines(self):
        self.assertNotIn("picked", "\n".join(learning.daily_report(self.d, self.notes, now=lambda: NOW)))

    def test_week_has_taste_section_after_groups(self):
        put_picks(self.d / "learning", [pick_row(f"p{i}", "a", ["hook"], NOW - i * 3600) for i in range(3)])
        lines = learning.week_report(self.d, self.notes, now=lambda: NOW)
        i = lines.index("Taste (your picks; you decide the rules)")
        self.assertLess(max(n for n, l in enumerate(lines) if l.startswith("game GTA 6")), i)
        self.assertIn("patterns with 3+ picks: hook", lines)
        self.assertLess(i, next(n for n, l in enumerate(lines) if "etention" in l))


class Likes(Reports):
    def setUp(self):
        super().setUp()
        self.videos[0]["likes_per_100"] = {1: None, 3: 6.0, 7: None}
        for v, lpv in zip(self.videos[2:6], (2.0, 4.0, 6.0, 8.0)):
            v["likes_per_100"] = {1: None, 3: lpv, 7: lpv}

    def test_daily_video_line_shows_likes_per_100(self):
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertIn("v1  day 3  score 1.50  tiktok 2.00 youtube 1.00  likes/100 6.0", lines)

    def test_daily_group_line_shows_median_likes_per_100(self):
        self.assertIn("game GTA 6: median 1.20 (n=4), likes/100 5.0",
                      learning.daily_report(self.d, self.notes, now=lambda: NOW))

    def test_week_group_line_shows_likes_and_keeps_score_medians(self):
        self.assertIn("game GTA 6: median 1.10 (n=5, day 7), likes/100 5.0",
                      learning.week_report(self.d, self.notes, now=lambda: NOW))
        self.assertAlmostEqual(learning.week_groups(self.d, self.notes, now=lambda: NOW)["game GTA 6"], 1.1)


class Moment(Reports):
    def setUp(self):
        super().setUp()
        (self.d / "streams").mkdir()
        streams.save({"vod": "9001", "clips": {"c01": {"output": "output/m1.mp4"}, "c02": {"output": "output/m2.mp4"},
                                               "c03": {"output": "output/m3.mp4"}},
                      "moments": [{"id": "c01", "keep": True, "type": "fail"}, {"id": "c02", "keep": True, "type": "fail"},
                                  {"id": "c03", "keep": True, "type": "reaction"}]}, self.d / "streams")
        self.videos = [vid(f"m{i}", 2, s3=1.0 + i / 10) for i in (1, 2, 3)] + [vid("inbox1", 2, s3=1.0),
                                                                                 vid("inbox2", 2, s3=1.0)]

    def test_daily_groups_stream_clips_by_moment_type(self):
        lines = learning.daily_report(self.d, self.notes, now=lambda: NOW)
        self.assertIn("moment fail: median 1.15 (n=2)", lines)
        self.assertFalse(any(l.startswith("moment reaction") for l in lines))   # n=1: under the minimum
        self.assertFalse(any(l.startswith("type ") for l in lines))

    def test_week_has_moment_group_and_inbox_clips_have_none(self):
        lines = learning.week_report(self.d, self.notes, now=lambda: NOW)
        self.assertTrue(any(l.startswith("moment fail: median 1.15 (n=2, day 3)") for l in lines))
        self.assertFalse(any(l.startswith("type ") for l in lines))
        self.assertNotIn("moment", learning.group_values(vid("inbox1", 2), moments={"m1": "fail"}))
        self.assertEqual(learning.group_values(vid("m1", 2), moments={"m1": "fail"})["moment"], "fail")


class Week(Reports):
    def test_week_uses_day7_else_day3_and_says_which(self):
        self.assertIn("game GTA 6: median 1.10 (n=5, day 7)", learning.week_report(self.d, self.notes, now=lambda: NOW))

    def test_week_shows_change_since_last_week_from_state(self):
        (self.d / "learning").mkdir()
        (self.d / "learning" / "state.json").write_text(
            json.dumps({"groups": {"game GTA 6": 1.0}}), encoding="utf-8")
        lines = learning.week_report(self.d, self.notes, now=lambda: NOW)
        self.assertIn("game GTA 6: median 1.10 (n=5, day 7), +0.10 since last week", lines)
        self.assertAlmostEqual(learning.week_groups(self.d, self.notes, now=lambda: NOW)["game GTA 6"], 1.1)

    def test_week_includes_retention_report(self):
        lines = learning.week_report(self.d, self.notes, now=lambda: NOW)
        self.assertTrue(any("Retention" in l or "retention" in l for l in lines))


class TableScore(Base):
    def test_table_has_score(self):
        self.state["clips"] = {"c02": {"state": "done", "output": "output/v-name.mp4", "approved": 1}}
        streams.save(self.state, self.data)
        learning.write_record(self.state, self.learn)
        with mock.patch("scores.video_scores", return_value=[vid("v-name", 5, s1=1.0, s3=1.7, s7=None)]):
            rows = {r["id"]: r for r in learning.table(self.data, self.learn, self.stats)}
        self.assertEqual(rows["c02"]["outcome"]["score"], {1: 1.0, 3: 1.7, 7: None})
        self.assertIsNone(rows["c01"]["outcome"]["score"])


if __name__ == "__main__":
    unittest.main()
