"""Long (16:9) videos on the dashboard: the job command, the Review entry, Approve to the final folder."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import inboxreview  # noqa: E402
import jobs  # noqa: E402
import streams  # noqa: E402
import watch  # noqa: E402
import test_dashboard_server as tds  # noqa: E402

LONG = {"type": "long", "name": "gta-dag-1", "sources": [{"vod": "2933467159", "start": 4980, "end": 5400}],
        "segments": [{"vod": "2933467159", "start": 4985, "end": 5120}]}


class LongCommand(unittest.TestCase):
    def test_long_command_uses_longrender(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "long.json"
            p.write_text(json.dumps(LONG), encoding="utf-8")
            pre, dry = jobs.command("preview", p), jobs.command("dry", p)
            self.assertTrue(pre[1].endswith("longrender.py"))
            self.assertEqual((pre[-1], dry[-1]), ("--preview", "--dry"))
            with self.assertRaises(ValueError):
                jobs.command("render", p)

    def test_check_plan_accepts_long_cards(self):
        plan = dict(LONG, segments=LONG["segments"] + [{"card": "Dag 2", "dur": 2.0},
                                                       {"vod": "2933467159", "start": 5200, "end": 5300}])
        self.assertEqual(jobs.check_plan(json.dumps(plan)), [])

    def test_check_plan_long_problems(self):
        plan = dict(LONG, segments=[{"vod": "2933467159", "start": 4000, "end": 4100}])
        errors = jobs.check_plan(json.dumps(plan))
        self.assertEqual(len(errors), 1)
        self.assertIn("segment 1", errors[0])


class LongRoutes(unittest.TestCase):
    Queue = tds.InboxPreviewRoutes.Queue
    _recycle = tds.InboxPreviewRoutes._recycle
    request = tds.InboxPreviewRoutes.request
    write_plan = tds.InboxPreviewRoutes.write_plan
    dry_ok = tds.InboxPreviewRoutes.dry_ok

    def setUp(self):
        tds.InboxPreviewRoutes.setUp(self)
        root = Path(self.tmp.name).resolve()  # the long path: a CI runner's temp is an 8.3 short name (RUNNER~1)
        self.app.final_dir, self.app.long_root = root / "final", root / "long"
        self.src = self.app.long_root / "gta-dag-1" / "src"
        self.src.mkdir(parents=True)
        (self.src / "2933467159-4980.mp4").write_bytes(b"x")

    def long_entry(self, state="preview"):
        name = "gta-dag-1"
        (self.previews / f"{name}-v1.mp4").write_bytes(b"video")
        (self.previews / f"{name}-v1.md").write_text(
            f'---\ntype: long\noutput: "x"\nsources: ["{(self.src / "2933467159-4980.mp4").as_posix()}"]\n---\n'
            f'# {name}\n', encoding="utf-8")
        inboxreview.put(name, {"plan": f"{name}.json", "files": [], "state": state, "long": True,
                               "versions": [{"v": 1, "file": f"{name}-v1.mp4", "plan": f"{name}.json",
                                             "pc": streams.this_pc(), "at": "t"}]}, self.app.review_dir)

    def test_long_entry_marked(self):
        self.write_plan("gta-dag-1.json", LONG)
        self.dry_ok("gta-dag-1.json")
        resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "gta-dag-1.json"})
        self.assertEqual(resp.status, 200, data)
        e = inboxreview.load(self.app.review_dir)["gta-dag-1"]
        self.assertTrue(e["long"])
        self.assertEqual(e["files"], [str(self.src / "2933467159-4980.mp4")])
        self.assertTrue(self.queue.submitted[0][1][1].endswith("longrender.py"))
        _, items = self.request("GET", "/api/review")
        self.assertTrue(items[0]["long"])
        self.assertEqual(items[0]["kind"], "inbox")

    def test_long_approve_moves_to_final(self):
        self.long_entry()
        resp, data = self.request("POST", "/api/inbox-clips/gta-dag-1/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue((self.app.final_dir / "gta-dag-1.mp4").is_file())
        self.assertFalse((self.output / "gta-dag-1.mp4").exists())
        self.assertTrue((self.clip_notes / "gta-dag-1.md").is_file())
        self.assertFalse((self.app.data_dir / "queue.json").exists())
        self.assertIn(self.app.long_root / "gta-dag-1", self.recycled)
        self.assertNotIn(self.src / "2933467159-4980.mp4", self.recycled)   # goes with its folder
        e = inboxreview.load(self.app.review_dir)["gta-dag-1"]
        self.assertEqual(e["state"], "done")

    def test_long_approve_existing_final(self):
        self.long_entry()
        self.app.final_dir.mkdir()
        (self.app.final_dir / "gta-dag-1.mp4").write_bytes(b"old")
        resp, data = self.request("POST", "/api/inbox-clips/gta-dag-1/approve", {"version": 1})
        self.assertEqual(resp.status, 409, data)
        self.assertTrue((self.previews / "gta-dag-1-v1.mp4").is_file())
        self.assertEqual(self.recycled, [])

    def test_long_approve_folder_error_keeps_approval(self):
        self.long_entry()
        self.recycle_error = OSError("in use")
        resp, data = self.request("POST", "/api/inbox-clips/gta-dag-1/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue((self.app.final_dir / "gta-dag-1.mp4").is_file())
        self.assertTrue(data["approve"]["folder_error"])
        self.assertEqual(inboxreview.load(self.app.review_dir)["gta-dag-1"]["state"], "done")

    def test_long_feedback_line(self):
        self.long_entry(state="feedback")
        e = inboxreview.get("gta-dag-1", self.app.review_dir)
        e["feedback"] = [{"version": 1, "text": "korter", "at": "t"}]
        inboxreview.put("gta-dag-1", e, self.app.review_dir)
        w = watch.Watcher(inbox=self.inbox, plans=self.app.plans_dir, streams_dir=Path(self.tmp.name) / "streams",
                          review_dir=self.app.review_dir, beat=Path(self.tmp.name) / "beat.json")
        self.assertIn("FEEDBACK inbox gta-dag-1", w.poll())


if __name__ == "__main__":
    unittest.main()
