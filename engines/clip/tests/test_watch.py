"""watch: one line per piece of work for the Claude session (Monitor), plus the heartbeat the dashboard reads."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import watch  # noqa: E402

# Dutch winter time (UTC+1); 2026-12-05 is a Saturday
SAT_0755, SAT_0801, SAT_0802, SAT_1000 = (
    int(datetime(2026, 12, 5, h - 1, m, tzinfo=timezone.utc).timestamp()) for h, m in ((7, 55), (8, 1), (8, 2), (10, 0)))
def _dutch(y, mo, d, h, m):
    """Epoch of a Dutch winter-time (UTC+1) wall clock."""
    return int(datetime(y, mo, d, h - 1, m, tzinfo=timezone.utc).timestamp())


# 2026-11-30 is a Monday, 2026-12-02 a Wednesday, 2026-12-06 a Sunday
MON_0759, MON_0801, MON_0900 = _dutch(2026, 11, 30, 7, 59), _dutch(2026, 11, 30, 8, 1), _dutch(2026, 11, 30, 9, 0)
WED_0801 = _dutch(2026, 12, 2, 8, 1)
T = int(datetime(2026, 12, 5, 13, 0, tzinfo=timezone.utc).timestamp())   # Saturday 14:00 Dutch


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.inbox, self.plans, self.sdir = root / "inbox", root / "plans", root / "streams"
        for d in (self.inbox, self.plans, self.sdir):
            d.mkdir()
        self.review_dir, self.beat = root / "data" / "inbox-review", root / "data" / "claude-beat.json"
        env = mock.patch.dict("os.environ", {"COMPUTERNAME": "THIS-PC"})
        env.start()
        self.addCleanup(env.stop)
        # the learning lines depend on the clock and the real state: not part of these tests
        quiet = mock.patch.object(watch.Watcher, "_learning", return_value=[])
        quiet.start()
        self.addCleanup(quiet.stop)
        self.w = watch.Watcher(self.inbox, self.plans, self.sdir, self.review_dir, beat=self.beat,
                          data_dir=root / "data")

    def tearDown(self):
        self.tmp.cleanup()

    def state(self, vod, **fields):
        (self.sdir / f"{vod}.json").write_text(json.dumps({"vod": vod, **fields}), encoding="utf-8")

    def plan(self, stem, **fields):
        (self.plans / f"{stem}.json").write_text(json.dumps({"name": stem, **fields}), encoding="utf-8")

    def review(self, entries):
        """The inbox-review store as the dashboard keeps it: one <plan stem>.json per entry."""
        self.review_dir.mkdir(parents=True, exist_ok=True)
        for name, e in entries.items():
            (self.review_dir / f"{name}.json").write_text(json.dumps(e), encoding="utf-8")

    def test_stream_ready_once(self):
        self.state("777", status="candidates")
        self.assertEqual(self.w.poll(), ["STREAM_READY 777"])
        self.assertEqual(self.w.poll(), [])

    def test_stream_ready_not_for_other_pc(self):
        self.state("777", status="candidates", processor="OTHER-PC")
        self.assertEqual(self.w.poll(), [])

    def test_stream_ready_on_this_pc_any_case(self):
        self.state("777", status="candidates", processor="this-pc")
        self.assertEqual(self.w.poll(), ["STREAM_READY 777"])

    def test_clips_fetched_reports_new_cids_only(self):
        self.state("777", status="editing", clips={"c01": {"state": "fetched"}})
        self.assertEqual(self.w.poll(), ["CLIPS_FETCHED 777 c01"])
        self.state("777", status="editing", clips={"c01": {"state": "fetched"}, "c02": {"state": "fetched"}})
        self.assertEqual(self.w.poll(), ["CLIPS_FETCHED 777 c02"])

    def test_clips_fetched_lists_several_and_skips_planned(self):
        self.state("777", status="editing", clips={"c02": {"state": "fetched"}, "c01": {"state": "fetched"},
                                                   "c03": {"state": "fetched", "plan": "p.json"}})
        self.assertEqual(self.w.poll(), ["CLIPS_FETCHED 777 c01,c02"])

    def test_inbox_waits_for_stable_size(self):
        f = self.inbox / "clip.mp4"
        f.write_bytes(b"x" * 10)
        self.assertEqual(self.w.poll(), [])                  # first sight: size not known to be stable
        f.write_bytes(b"x" * 20)
        self.assertEqual(self.w.poll(), [])                  # still growing
        self.assertEqual(self.w.poll(), ["INBOX_NEW clip.mp4"])
        self.assertEqual(self.w.poll(), [])

    def test_inbox_only_video_files(self):
        (self.inbox / "notes.txt").write_bytes(b"1")
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_fetched_clip_being_labelled_is_not_inbox_new(self):
        """fetch.py moves the clip into inbox/ and labels it before it writes clips[cid]["inbox"]."""
        self.state("777", status="fetching", date="2026-11-01", candidates=[{"id": "c01"}], picks={"c01": "picked"})
        (self.inbox / "2026-11-01-777-c01.mp4").write_bytes(b"x" * 10)
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_inbox_waits_for_stable_mtime(self):
        f = self.inbox / "clip.mp4"
        f.write_bytes(b"x" * 10)                             # a preallocated copy: full size from the start
        self.w.poll()
        os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 5_000_000_000))
        self.assertEqual(self.w.poll(), [])                  # still being written
        self.assertEqual(self.w.poll(), ["INBOX_NEW clip.mp4"])

    def test_inbox_file_under_review_is_not_new(self):
        """Previewed from the other PC: no plan in this PC's plans dir, but its inbox-review entry names the file."""
        self.review({"funny": {"plan": "funny.json", "files": ["inbox/Clip.mp4"], "state": "rejected"},
                     "odd": {"plan": "odd.json", "files": "oops", "state": "feedback"}})
        (self.inbox / "clip.mp4").write_bytes(b"x" * 10)
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_empty_file_not_reported(self):
        (self.inbox / "clip.mp4").write_bytes(b"")
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_cloud_placeholder_not_reported(self):
        (self.inbox / "clip.mp4").write_bytes(b"x" * 10)
        (self.inbox / "promo").mkdir()
        (self.inbox / "promo" / "rec.mp4").write_bytes(b"x" * 10)
        with mock.patch.object(watch, "_offline", return_value=True):
            self.w.poll()
            self.assertEqual(self.w.poll(), [])
        self.w.poll()
        self.assertEqual(sorted(self.w.poll()), ["ANNOUNCE_NEW promo", "INBOX_NEW clip.mp4"])

    def test_announce_waits_for_stable_folder(self):
        d = self.inbox / "promo"
        d.mkdir()
        self.assertEqual(self.w.poll(), [])                  # empty folder: nothing to do
        (d / "rec1.mp4").write_bytes(b"x" * 10)
        self.assertEqual(self.w.poll(), [])                  # first sight
        (d / "voice").mkdir()
        (d / "voice" / "take2.mp4").write_bytes(b"x" * 5)
        self.assertEqual(self.w.poll(), [])                  # count and size changed (subfolders count)
        self.assertEqual(self.w.poll(), ["ANNOUNCE_NEW promo"])
        self.assertEqual(self.w.poll(), [])

    def test_announce_folder_used_by_plan_or_entry_is_not_new(self):
        for n in ("a", "b"):
            (self.inbox / n).mkdir()
            (self.inbox / n / "rec.mp4").write_bytes(b"1")
        self.plan("p", type="announcement", voice=[{"src": "inbox/a/rec.mp4", "start": 0, "end": 1}])
        self.review({"q": {"plan": "q.json", "folder": "inbox/b", "state": "rejected"}})
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_announce_folder_used_by_logo_or_tail_is_not_new(self):
        for n in ("a", "b"):
            (self.inbox / n).mkdir()
            (self.inbox / n / "x.png").write_bytes(b"1")
        self.plan("p", type="announcement", voice=[{"src": "inbox/c/rec.mp4"}], logos=[{"file": "inbox/a/x.png"}])
        self.plan("q", type="announcement", voice=[{"src": "inbox/d/rec.mp4"}], tail=[{"src": "inbox\\b\\x.png"}])
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_inbox_file_used_by_plan_or_stream_is_not_new(self):
        (self.inbox / "a.mp4").write_bytes(b"1")
        (self.inbox / "b.mp4").write_bytes(b"1")
        self.plan("p", segments=[{"src": "inbox/a.mp4"}])
        self.state("777", status="editing", clips={"c01": {"state": "fetched", "inbox": "inbox/b.mp4", "plan": "x.json"}})
        self.w.poll()
        self.assertEqual(self.w.poll(), [])

    def test_feedback_again_after_more_feedback(self):
        fb = [{"version": 1, "text": "shorter"}]
        self.state("777", status="previews", clips={"c01": {"state": "feedback", "plan": "p.json", "feedback": fb}})
        self.assertEqual(self.w.poll(), ["FEEDBACK 777 c01"])
        self.assertEqual(self.w.poll(), [])
        fb.append({"version": 2, "text": "louder"})
        self.state("777", status="previews", clips={"c01": {"state": "feedback", "plan": "p.json", "feedback": fb}})
        self.assertEqual(self.w.poll(), ["FEEDBACK 777 c01"])

    def test_feedback_on_inbox_entry(self):
        self.review({"funny": {"plan": "funny.json", "state": "feedback", "feedback": [{"version": 1, "text": "t"}]},
                     "calm": {"plan": "calm.json", "state": "preview", "feedback": [{"version": 1, "text": "t"}]}})
        self.assertEqual(self.w.poll(), ["FEEDBACK inbox funny"])
        self.assertEqual(self.w.poll(), [])

    def test_inbox_feedback_reported(self):
        """The dashboard's store as the dashboard writes it (inboxreview.put), in the folder the watcher reads."""
        import inboxreview
        self.assertEqual(watch.REVIEW_DIR, inboxreview.DIR)
        inboxreview.put("funny", {"plan": "funny.json", "state": "feedback",
                                  "feedback": [{"version": 1, "text": "shorter", "at": "t"}]}, self.review_dir)
        self.assertEqual(self.w.poll(), ["FEEDBACK inbox funny"])

    def test_restart_reports_waiting_work_again(self):
        self.state("777", status="candidates")
        self.assertEqual(self.w.poll(), ["STREAM_READY 777"])
        again = watch.Watcher(self.inbox, self.plans, self.sdir, self.review_dir, beat=self.beat,
                              data_dir=self.w.data_dir)   # never the real posting queue
        self.assertEqual(again.poll(), ["STREAM_READY 777"])

    def test_broken_state_skipped_and_beat_written(self):
        (self.sdir / "888.json").write_text("{half", encoding="utf-8")
        self.assertEqual(self.w.poll(now=50.0), [])
        self.assertEqual(json.loads(self.beat.read_text(encoding="utf-8")), {"at": 50.0})

    def test_broken_plan_and_review_skipped(self):
        (self.plans / "bad.json").write_text("{half", encoding="utf-8")
        self.review_dir.mkdir(parents=True, exist_ok=True)
        (self.review_dir / "q.json").write_text("[1, 2", encoding="utf-8")
        self.state("777", status="candidates")
        self.assertEqual(self.w.poll(), ["STREAM_READY 777"])

    def test_beat_write_failure_is_ignored(self):
        self.state("777", status="candidates")
        with mock.patch.object(watch.statsstore, "_write_atomic", side_effect=OSError("locked")):
            self.assertEqual(self.w.poll(), ["STREAM_READY 777"])

    def test_constants(self):
        self.assertEqual(watch.POLL, 5)
        self.assertEqual(watch.BEAT.parts[-2:], ("data", "claude-beat.json"))


class PostingLines(unittest.TestCase):
    """POST_DAY (the morning list wants approving) and POST_DUE (a browser fallback post is due)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.data.mkdir()
        for d in ("inbox", "plans", "streams"):
            (root / d).mkdir()
        self.root = root
        patcher = mock.patch.object(watch, "DISCORD_STATUS", root / "discord-status.json")   # never the live bot's
        patcher.start()
        self.addCleanup(patcher.stop)

    def watcher(self, queue=None):
        if queue is not None:
            (self.data / "queue.json").write_text(json.dumps(queue), encoding="utf-8")
        return watch.Watcher(self.root / "inbox", self.root / "plans", self.root / "streams",
                             self.root / "review", beat=self.data / "beat.json", data_dir=self.data)

    def entry(self, name="v0", **fields):
        return {"name": name, "tiktok": {"state": "queued"}, "youtube": {"state": "queued"},
                "instagram": {"state": "skipped"}, **fields}

    def on_with_unposted(self, n, day=None):
        q = {"browser_posting": {"on": True}, "entries": [self.entry(f"v{i}") for i in range(n)]}
        if day:
            q["day"] = day
        return q

    def answered_today(self):
        return self.on_with_unposted(2, {"date": "2026-12-05", "names": ["v0"], "approved": ["v0"]})

    def off_with_unposted(self, n):
        return {"browser_posting": {"on": False}, "entries": [self.entry(f"v{i}") for i in range(n)]}

    def browser_due_at(self, t):
        at = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        due = {"state": "browser_due"}
        return {"browser_posting": {"on": True},
                "entries": [self.entry("v0", slot_at=at, tiktok=due, youtube={"state": "live"})]}

    def test_post_day_once_after_eight_when_on_and_unposted(self):
        w = self.watcher(queue=self.on_with_unposted(2))
        self.assertEqual(w._posting(SAT_0755), [])
        self.assertEqual(w._posting(SAT_0801), ["POST_DAY 2026-12-05"])
        self.assertEqual(w._posting(SAT_0802), [])

    def test_post_day_again_after_restart_only_while_unanswered(self):
        self.assertEqual(self.watcher(queue=self.answered_today())._posting(SAT_1000), [])
        self.assertEqual(self.watcher(queue=self.on_with_unposted(2))._posting(SAT_1000), ["POST_DAY 2026-12-05"])

    def test_no_post_day_when_off_or_nothing_unposted(self):
        self.assertEqual(self.watcher(queue=self.off_with_unposted(2))._posting(SAT_0801), [])
        self.assertEqual(self.watcher(queue=self.on_with_unposted(0))._posting(SAT_0801), [])

    def test_post_due_at_most_every_30_min(self):
        w = self.watcher(queue=self.browser_due_at(T))
        self.assertEqual(w._posting(T + 60), ["POST_DUE v0 tiktok"])
        self.assertEqual(w._posting(T + 600), [])
        self.assertEqual(w._posting(T + 1900), ["POST_DUE v0 tiktok"])

    def test_post_due_groups_platforms_in_browser_order(self):
        q = self.browser_due_at(T)
        q["entries"][0]["youtube"] = {"state": "browser_due"}
        self.assertEqual(self.watcher(queue=q)._posting(T + 60), ["POST_DUE v0 tiktok,youtube"])

    def test_broken_or_missing_queue_prints_nothing(self):
        self.assertEqual(self.watcher()._posting(SAT_0801), [])
        (self.data / "queue.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.watcher()._posting(SAT_0801), [])

    def test_post_day_error_does_not_silence_post_due(self):
        w = self.watcher(queue=self.browser_due_at(T))
        with mock.patch.object(watch.postqueue, "per_day", side_effect=RuntimeError("no stream day set")):
            self.assertEqual(w._posting(T + 60), ["POST_DUE v0 tiktok"])

    def status_file(self, state, at):
        p = self.root / "discord-status.json"
        p.write_text(json.dumps({"state": state, "at": at}), encoding="utf-8")
        return p

    def test_discord_connected_needs_state_and_fresh_at(self):
        self.assertFalse(watch.discord_connected(SAT_0801, self.root / "missing.json"))
        self.assertTrue(watch.discord_connected(SAT_0801, self.status_file("connected", SAT_0801 - 60)))
        self.assertFalse(watch.discord_connected(SAT_0801, self.status_file("connected", SAT_0801 - 130)))
        self.assertFalse(watch.discord_connected(SAT_0801, self.status_file("token wrong", SAT_0801)))
        (self.root / "discord-status.json").write_text("{nope", encoding="utf-8")
        self.assertFalse(watch.discord_connected(SAT_0801, self.root / "discord-status.json"))

    def test_post_day_silent_while_discord_connected(self):
        w = self.watcher(queue=self.on_with_unposted(2))
        with mock.patch.object(watch, "discord_connected", return_value=True):
            self.assertEqual(w._posting(SAT_0801), [])

    def test_post_day_printed_when_discord_stale_for_the_grace_period(self):
        w = self.watcher(queue=self.on_with_unposted(2))
        self.status_file("connected", SAT_0801 - 600)          # the bot stopped beating: down, maybe a hiccup
        self.assertEqual(w._posting(SAT_0801), [])
        self.assertEqual(w._posting(SAT_0801 + watch.DISCORD_FRESH - 1), [])
        self.assertEqual(w._posting(SAT_0801 + watch.DISCORD_FRESH), ["POST_DAY 2026-12-05"])

    def test_post_day_ignores_a_gateway_reconnect_blip(self):
        # 2026-11-30: the bot said `connecting` for under a second during a routine Discord reconnect; one poll saw it
        # and POST_DAY went out while Discord had already asked the morning list
        w = self.watcher(queue=self.on_with_unposted(2))
        self.status_file("connected", SAT_0801)
        self.assertEqual(w._posting(SAT_0801), [])
        self.status_file("connecting", SAT_0801 + 5)
        self.assertEqual(w._posting(SAT_0801 + 5), [])
        self.status_file("connected", SAT_0801 + 10)
        self.assertEqual(w._posting(SAT_0801 + 10), [])
        self.status_file("connecting", SAT_0801 + 200)         # a new blip starts the clock again
        self.assertEqual(w._posting(SAT_0801 + 200), [])
        self.status_file("connecting", SAT_0801 + 200 + watch.DISCORD_FRESH)
        self.assertEqual(w._posting(SAT_0801 + 200 + watch.DISCORD_FRESH), ["POST_DAY 2026-12-05"])

    def test_post_day_at_once_when_discord_is_not_used(self):
        for state in ("off", "not installed"):
            self.status_file(state, SAT_0801)
            self.assertEqual(self.watcher(queue=self.on_with_unposted(2))._posting(SAT_0801), ["POST_DAY 2026-12-05"])

    def test_post_due_unaffected_by_discord(self):
        w = self.watcher(queue=self.browser_due_at(T))
        with mock.patch.object(watch, "discord_connected", return_value=True):
            self.assertEqual(w._posting(T + 60), ["POST_DUE v0 tiktok"])

    def test_poll_includes_posting_lines(self):
        w = self.watcher(queue=self.browser_due_at(T))
        self.assertIn("POST_DUE v0 tiktok", w.poll(now=T + 60))


class LearningLines(unittest.TestCase):
    """PLAYBOOK_WEEK (Monday, or the first day after) then LEARN_DAY, from 08:00 Dutch time, before POST_DAY."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        for d in ("inbox", "plans", "streams"):
            (self.root / d).mkdir()
        patcher = mock.patch.object(watch, "DISCORD_STATUS", self.root / "discord-status.json")   # not the live bot
        patcher.start()
        self.addCleanup(patcher.stop)

    def watcher(self, state=None, queue=None):
        if state is not None:
            (self.data / "learning").mkdir(exist_ok=True)
            (self.data / "learning" / "state.json").write_text(json.dumps(state), encoding="utf-8")
        if queue is not None:
            (self.data / "queue.json").write_text(json.dumps(queue), encoding="utf-8")
        return watch.Watcher(self.root / "inbox", self.root / "plans", self.root / "streams",
                             self.root / "review", beat=self.data / "beat.json", data_dir=self.data)

    def test_monday_after_eight_week_then_day(self):
        self.assertEqual(self.watcher(state={})._learning(MON_0801),
                         ["PLAYBOOK_WEEK 2026-11-30", "LEARN_DAY 2026-11-30"])

    def test_once_per_run_and_not_when_done(self):
        w = self.watcher(state={"daily": "2026-11-30", "week": "2026-11-30"})
        self.assertEqual(w._learning(MON_0900), [])

    def test_missed_monday_prints_on_wednesday(self):
        w = self.watcher(state={"daily": "2026-12-01", "week": "2026-11-23"})
        self.assertEqual(w._learning(WED_0801), ["PLAYBOOK_WEEK 2026-12-02", "LEARN_DAY 2026-12-02"])

    def test_nothing_before_eight(self):
        self.assertEqual(self.watcher(state={})._learning(MON_0759), [])

    def test_missing_state_file_counts_as_never_done(self):
        self.assertEqual(self.watcher()._learning(MON_0801), ["PLAYBOOK_WEEK 2026-11-30", "LEARN_DAY 2026-11-30"])

    def test_second_call_same_day_prints_nothing(self):
        w = self.watcher(state={})
        self.assertEqual(len(w._learning(MON_0801)), 2)
        self.assertEqual(w._learning(MON_0900), [])

    def test_restart_prints_again_until_done(self):
        self.assertEqual(len(self.watcher(state={})._learning(MON_0801)), 2)
        self.assertEqual(len(self.watcher()._learning(MON_0900)), 2)
        done = self.watcher(state={"daily": "2026-11-30", "week": "2026-11-30"})
        self.assertEqual(done._learning(MON_0900), [])

    def test_day_only_when_week_is_done(self):
        w = self.watcher(state={"daily": "2026-11-29", "week": "2026-11-30"})
        self.assertEqual(w._learning(MON_0801), ["LEARN_DAY 2026-11-30"])

    def test_week_stays_due_while_day_is_done(self):
        w = self.watcher(state={"daily": "2026-12-02", "week": "2026-11-23"})
        self.assertEqual(w._learning(WED_0801), ["PLAYBOOK_WEEK 2026-12-02"])

    def test_week_done_midweek_is_not_due_again(self):
        w = self.watcher(state={"daily": "2026-11-30", "week": "2026-12-02"})   # run late on Wednesday
        self.assertEqual(w._learning(_dutch(2026, 12, 3, 8, 30)), ["LEARN_DAY 2026-12-03"])

    def test_sunday_is_still_the_old_week(self):
        w = self.watcher(state={"daily": "2026-12-05", "week": "2026-11-30"})
        self.assertEqual(w._learning(_dutch(2026, 12, 6, 23, 59)), ["LEARN_DAY 2026-12-06"])

    def test_dutch_date_not_utc_date(self):
        # 23:30 UTC on Sunday 2026-11-29 is Monday 00:30 Dutch: before 08:00, nothing yet
        w = self.watcher(state={})
        self.assertEqual(w._learning(int(datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc).timestamp())), [])
        # summer time (UTC+2): 06:30 UTC on Monday 2027-06-07 is 08:30 Dutch
        at = int(datetime(2027, 6, 7, 6, 30, tzinfo=timezone.utc).timestamp())
        self.assertEqual(self.watcher(state={})._learning(at), ["PLAYBOOK_WEEK 2027-06-07", "LEARN_DAY 2027-06-07"])

    def test_broken_state_file_counts_as_never_done(self):
        (self.data / "learning").mkdir()
        (self.data / "learning" / "state.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(len(self.watcher()._learning(MON_0801)), 2)

    def test_poll_puts_learning_before_post_day(self):
        queue = {"browser_posting": {"on": True},
                 "entries": [{"name": "v0", "tiktok": {"state": "queued"}, "youtube": {"state": "queued"},
                              "instagram": {"state": "skipped"}}]}
        w = self.watcher(state={}, queue=queue)
        self.assertEqual(w.poll(now=MON_0801),
                         ["PLAYBOOK_WEEK 2026-11-30", "LEARN_DAY 2026-11-30", "POST_DAY 2026-11-30"])


if __name__ == "__main__":
    unittest.main()
