"""Approve never recycles an inbox source another open plan still uses (2026-11-29: approving confetti-kanon sent
x09 and c13 to the Recycle Bin while hello-kitty-sub-goal still used both)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import inboxreview  # noqa: E402
import jobs  # noqa: E402
import streams  # noqa: E402


class PlansUsing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for name in ("plans", "clips", "inbox", "streams", "review"):
            (self.dir / name).mkdir()
        self.clip = self.dir / "inbox" / "x09.mp4"
        self.clip.write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, file, srcs, **extra):
        (self.dir / "plans" / file).write_text(json.dumps(
            {"segments": [{"src": str(s), "start": 0, "end": 1} for s in srcs], **extra}), encoding="utf-8")

    def using(self, path=None, skip=()):
        return jobs.plans_using(path or self.clip, self.dir / "plans", self.dir / "clips", self.dir / "streams",
                                self.dir / "review", skip=skip)

    def test_open_plan_using_the_file_is_listed(self):
        self.plan("hello.json", [self.dir / "inbox" / "c14.mp4", self.clip])
        self.plan("other.json", [self.dir / "inbox" / "c14.mp4"])
        self.assertEqual(self.using(), ["hello"])

    def test_skipped_plan_files_are_ignored(self):   # the plan (and its B) being approved
        self.plan("confetti.json", [self.clip])
        self.plan("confetti.b.json", [self.clip])
        self.assertEqual(self.using(skip={"confetti.json", "confetti.b.json"}), [])

    def test_a_b_pair_counts_once(self):
        self.plan("hello.json", [self.clip])
        self.plan("hello.b.json", [self.clip])
        self.assertEqual(self.using(), ["hello"])

    def test_approved_plan_is_closed(self):
        self.plan("hello.json", [self.clip], name="hello-kitty")
        (self.dir / "clips" / "hello-kitty.md").write_text("---\nstatus: approved\n---\n", encoding="utf-8")
        self.assertEqual(self.using(), [])

    def test_note_still_in_review_is_open(self):   # the Clips tab's note exists before Approve
        self.plan("hello.json", [self.clip])
        (self.dir / "clips" / "hello.md").write_text("---\nstatus: review\n---\n", encoding="utf-8")
        self.assertEqual(self.using(), ["hello"])

    def test_stream_clip_approved_or_rejected_is_closed(self):
        self.plan("a.json", [self.clip], stream="777", candidate="c01")
        self.plan("b.json", [self.clip], stream="777", candidate="c02")
        self.plan("c.json", [self.clip], stream="777", candidate="c03")
        streams.save({"vod": "777", "clips": {"c01": {"state": "done"}, "c02": {"state": "rejected"},
                                              "c03": {"state": "feedback"}}}, self.dir / "streams")
        self.assertEqual(self.using(), ["c"])

    def test_inbox_entry_approved_or_rejected_is_closed(self):
        self.plan("a.json", [self.clip])
        self.plan("b.b.json", [self.clip])
        self.plan("c.json", [self.clip])
        inboxreview.put("a", {"plan": "a.json", "state": "done"}, self.dir / "review")
        inboxreview.put("b", {"plan": "b.json", "state": "rejected"}, self.dir / "review")
        inboxreview.put("c", {"plan": "c.json", "state": "preview"}, self.dir / "review")
        self.assertEqual(self.using(), ["c"])

    def test_relative_src_and_odd_files(self):
        self.plan("rel.json", ["inbox/x09.mp4"])   # relative to the project root: another file than self.clip
        self.plan("moments-777.json", [self.clip])   # a verdict file, not a plan
        self.plan("draft-x09.json", [self.clip])   # prep.py's starter plan: never reviewed
        (self.dir / "plans" / "broken.json").write_text("{oops", encoding="utf-8")
        (self.dir / "plans" / "list.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.using(), [])
        self.assertEqual(self.using(jobs.resolve("inbox/x09.mp4")), ["rel"])


class ApproveKeepsUsed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.inbox = self.dir / "inbox"
        self.inbox.mkdir()
        self.shared, self.own = self.inbox / "x09.mp4", self.inbox / "c13.mp4"
        for p in (self.shared, self.own):
            p.write_bytes(b"x")
        (self.dir / "confetti.md").write_text(
            f'---\nsources: ["{self.own.as_posix()}", "{self.shared.as_posix()}"]\nstatus: review\n---\n',
            encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def in_use(self, p):
        return ["hello-kitty"] if Path(p) == self.shared.resolve() else []

    def test_used_source_is_kept_and_reported(self):
        recycled = []
        result = jobs.approve("confetti", recycle=recycled.append, notes_dir=self.dir, inbox=self.inbox,
                              in_use=self.in_use)
        self.assertEqual(recycled, [self.own.resolve()])
        self.assertEqual(result["recycled"], [self.own.as_posix()])
        self.assertEqual(result["in_use"], [{"src": self.shared.as_posix(), "plans": ["hello-kitty"]}])
        self.assertEqual(result["kept"], [])
        self.assertIn("status: approved", (self.dir / "confetti.md").read_text(encoding="utf-8"))

    def test_dry_lists_it_too(self):
        result = jobs.approve("confetti", recycle=lambda p: self.fail("recycled"), notes_dir=self.dir,
                              inbox=self.inbox, in_use=self.in_use, dry=True)
        self.assertEqual(result["in_use"], [{"src": self.shared.as_posix(), "plans": ["hello-kitty"]}])

    def test_no_in_use_key_when_nothing_is_shared(self):
        result = jobs.approve("confetti", recycle=lambda p: None, notes_dir=self.dir, inbox=self.inbox,
                              in_use=lambda p: [])
        self.assertNotIn("in_use", result)

    def test_message_names_the_kept_files(self):
        self.assertEqual(dashboard.in_use_message({"in_use": [{"src": "inbox/x09.mp4", "plans": ["a", "b"]}]}),
                         "kept inbox/x09.mp4: still used by a, b")
        self.assertIsNone(dashboard.in_use_message({"recycled": []}))


class DashboardApprove(unittest.TestCase):
    """The incident through the real stream route: two clips of stream 777, the second plan also uses the first
    clip's fragment."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        app = dashboard.App(port=0)
        for name in ("previews", "clips", "output", "inbox", "plans", "streams"):
            (self.dir / name).mkdir()
        app.data_dir, app.streams_dir = self.dir / "data", self.dir / "streams"
        app.previews_dir, app.clip_notes = self.dir / "previews", self.dir / "clips"
        app.output_dir, app.inbox, app.plans_dir = self.dir / "output", self.dir / "inbox", self.dir / "plans"
        app.review_dir = self.dir / "data" / "inbox-review"
        self.recycled = []
        app.recycle = self.recycled.append
        self.app = app
        self.c13, self.x09 = self.dir / "inbox" / "c13.mp4", self.dir / "inbox" / "x09.mp4"
        for p in (self.c13, self.x09):
            p.write_bytes(b"x")
        for file, cid, srcs in (("confetti.json", "c13", [self.c13, self.x09]),
                                ("hello.json", "x06", [self.c13, self.x09])):
            (self.dir / "plans" / file).write_text(json.dumps({"name": file[:-5], "stream": "777", "candidate": cid,
                "segments": [{"src": str(s), "start": 0, "end": 1} for s in srcs]}), encoding="utf-8")
        mp4 = self.dir / "previews" / "confetti-v1.mp4"
        mp4.write_bytes(b"video")
        mp4.with_suffix(".md").write_text(
            f'---\ntype: clip-log\nsources: [{json.dumps(self.c13.as_posix())}, {json.dumps(self.x09.as_posix())}]\n'
            'stream: "777"\ncandidate: c13\n---\n# confetti\n', encoding="utf-8")
        self.clips = {"c13": {"state": "preview", "plan": "confetti.json", "inbox": "inbox/c13.mp4",
                              "versions": [{"v": 1, "file": "confetti-v1.mp4", "plan": "confetti.json"}]},
                      "x06": {"state": "feedback", "plan": "hello.json"}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_approve_keeps_sources_of_an_open_plan(self):
        clip = self.clips["c13"]
        streams.save({"vod": "777", "clips": self.clips}, self.app.streams_dir)
        result = dashboard.approve_clip(clip, 1, self.app.previews_dir, self.app.output_dir, self.app.clip_notes,
                                        self.app.inbox, self.app.recycle, None, in_use=self.app.in_use_for(clip))
        self.assertEqual(self.recycled, [])
        self.assertEqual(sorted(u["src"] for u in result["in_use"]), sorted([self.c13.as_posix(),
                                                                              self.x09.as_posix()]))
        self.assertEqual(result["in_use"][0]["plans"], ["hello"])

    def test_last_user_closed_then_it_goes(self):
        self.clips["x06"]["state"] = "rejected"
        clip = self.clips["c13"]
        streams.save({"vod": "777", "clips": self.clips}, self.app.streams_dir)
        result = dashboard.approve_clip(clip, 1, self.app.previews_dir, self.app.output_dir, self.app.clip_notes,
                                        self.app.inbox, self.app.recycle, None, in_use=self.app.in_use_for(clip))
        self.assertEqual(sorted(self.recycled), sorted([self.c13.resolve(), self.x09.resolve()]))
        self.assertNotIn("in_use", result)

    def test_reject_keeps_a_fragment_an_open_plan_uses(self):
        clip = self.clips["c13"]
        dashboard.clean_rejected_clip(clip, self.app.previews_dir, self.app.inbox, self.app.recycle,
                                      in_use=self.app.in_use_for(clip))
        self.assertEqual(self.recycled, [])


if __name__ == "__main__":
    unittest.main()
