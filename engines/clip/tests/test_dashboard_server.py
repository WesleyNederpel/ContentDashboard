"""dashboard server core: JSON API, static/media files, the POST guard and idle exit."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import inboxreview  # noqa: E402
import streams  # noqa: E402
from common import ROOT, SFX  # noqa: E402


class Server:
    """A dashboard on a random port for one test class."""

    def __init__(self):
        self.httpd = dashboard.make_server(port=0)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class PlanSaveRoute(unittest.TestCase):
    """POST /api/plans/<name> writes into App.plans_dir (the hand-off target of plans.py put)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app = dashboard.App(port=0)
        app.plans_dir = Path(self.tmp.name)
        app.data_dir = Path(self.tmp.name) / "data"
        self.httpd = dashboard.make_server(port=0, app=app)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = Server.__new__(Server)
        self.s.port = self.port

    def test_plan_save_route_writes_plans_dir(self):
        text = json.dumps({"name": "t", "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}]})
        resp, data = self.s.request("POST", "/api/plans/a%20b.json", body={"text": text},
                                    headers={"X-ClipEditor": "1"})
        self.assertEqual((resp.status, json.loads(data)), (200, {"ok": True, "can_render": False}))
        self.assertEqual((Path(self.tmp.name) / "a b.json").read_text(encoding="utf-8"), text)
        resp, data = self.s.request("GET", "/api/plans")
        self.assertEqual([p["name"] for p in json.loads(data)], ["a b.json"])
        self.assertEqual(list(Path(self.tmp.name).glob("*.tmp")), [])

    def test_plan_save_needs_guard(self):
        resp, _ = self.s.request("POST", "/api/plans/x.json", body={"text": "{}"})
        self.assertEqual(resp.status, 403)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])


class PreviewJobRoute(unittest.TestCase):
    """kind "preview" runs behind the same dry-run gate as "render"; meta carries the plan's stream + candidate."""

    class Queue:
        def __init__(self):
            self.submitted = []

        def submit(self, kind, args, meta=None, on_done=None, on_end=None):
            self.submitted.append((kind, args, meta))
            return "9"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = self.Queue()
        app = dashboard.App(jobs=self.queue, port=0)
        app.plans_dir = Path(self.tmp.name)
        app.data_dir = Path(self.tmp.name) / "data"
        app.streams_dir = app.notes_dir = Path(self.tmp.name) / "streams"   # a preview of a stream clip loads it
        app.streams_dir.mkdir()
        self.app = app
        self.httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = Server.__new__(Server)
        self.s.port = self.httpd.server_port

    def plan(self, name, **extra):
        p = Path(self.tmp.name) / name
        p.write_text(json.dumps({"name": "t", "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}],
                                 **extra}), encoding="utf-8")
        return p

    def submit(self, name):
        resp, data = self.s.request("POST", "/api/jobs", body={"kind": "preview", "plan": name},
                                    headers={"X-ClipEditor": "1"})
        return resp.status, json.loads(data)

    def stream(self, clip_state="fetched"):
        """Stream 123 with one clip c1 in the temp streams folder."""
        state = streams.new_state({"id": "123", "title": "t", "created_at": "2026-11-01T19:00:00Z",
                                   "duration": 3600, "url": "https://www.twitch.tv/videos/123"})
        state["clips"] = {"c1": {"state": clip_state}}
        streams.save(state, self.app.streams_dir)

    def test_preview_that_no_clip_can_take_is_refused(self):
        """Review I1: 400 / 404 / 409 before any job is submitted or any clip changes."""
        self.stream()
        self.stream_done = self.plan("d.json", stream="123", candidate="c1")
        cases = [("no candidate", {"stream": "123"}, 400),
                 ("not digits", {"stream": "../x", "candidate": "c1"}, 400),
                 ("unknown stream", {"stream": "999", "candidate": "c1"}, 404),
                 ("unknown clip", {"stream": "123", "candidate": "c9"}, 404)]
        for label, extra, want in cases:
            with self.subTest(label):
                p = self.plan("x.json", **extra)
                self.app.dry.mark(p)
                status, answer = self.submit("x.json")
                self.assertEqual(status, want, answer)
                self.assertIn("error", answer)
        for clip_state in ("done", "rejected"):
            with self.subTest(clip_state):
                self.stream(clip_state)
                self.app.dry.mark(self.stream_done)
                status, answer = self.submit("d.json")
                self.assertEqual(status, 409, answer)
                self.assertIn(clip_state, answer["error"])
                self.assertEqual(streams.load("123", self.app.streams_dir)["clips"]["c1"]["state"], clip_state)
        self.assertEqual(self.queue.submitted, [])

    def test_preview_job_needs_dry_run(self):
        self.stream()
        p = self.plan("a.json", stream="123", candidate="c1")
        status, answer = self.submit("a.json")
        self.assertEqual(status, 409)
        self.assertIn("dry-run this version of the plan first", answer["error"])
        self.assertEqual(self.queue.submitted, [])
        self.app.dry.mark(p)
        status, answer = self.submit("a.json")
        self.assertEqual((status, answer), (200, {"id": "9"}))
        kind, args, meta = self.queue.submitted[0]
        submitted = meta.pop("submitted")
        self.assertIsInstance(submitted, float)
        self.assertEqual((kind, args[-1], meta), ("preview", "--preview",
                                                  {"plan": "a.json", "stream": "123", "candidate": "c1"}))
        p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")   # a changed plan needs a new dry-run
        self.assertEqual(self.submit("a.json")[0], 409)

    def test_preview_unknown_plan_404(self):
        self.assertEqual(self.submit("nope.json")[0], 404)


class InboxPreviewRoutes(unittest.TestCase):
    """Previews of inbox clips and announcements: the inbox-review store, Approve / Feedback / Reject."""

    class Queue:
        def __init__(self):
            self.submitted, self.ends = [], []

        def submit(self, kind, args, meta=None, on_done=None, on_end=None):
            self.submitted.append((kind, args, meta))
            self.ends.append(on_end)
            return "9"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.queue, self.recycled, self.recycle_error = self.Queue(), [], None
        app = dashboard.App(jobs=self.queue, port=0)
        app.plans_dir, app.previews_dir, app.output_dir = root / "plans", root / "previews", root / "output"
        app.clip_notes, app.inbox, app.review_dir = root / "notes", root / "inbox", root / "data" / "review"
        app.data_dir = root / "data"   # Approve queues the video: never into the real data/queue.json
        for d in (app.plans_dir, app.previews_dir, app.output_dir, app.clip_notes, app.inbox):
            d.mkdir()
        app.recycle = self._recycle
        self.app, self.previews, self.output, self.clip_notes, self.inbox = (
            app, app.previews_dir, app.output_dir, app.clip_notes, app.inbox)
        (self.inbox / "a.mp4").write_bytes(b"x")
        self.httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = Server.__new__(Server)
        self.s.port = self.httpd.server_port

    def _recycle(self, p):
        if self.recycle_error:
            raise self.recycle_error
        self.recycled.append(Path(p))

    def request(self, method, path, body=None):
        resp, data = self.s.request(method, path, body=body, headers={"X-ClipEditor": "1"})
        return resp, json.loads(data or b"null")

    def write_plan(self, name, plan):
        (self.app.plans_dir / name).write_text(json.dumps(plan), encoding="utf-8")

    def dry_ok(self, name):
        self.app.dry.mark(self.app.plans_dir / name)

    def entry(self, name, folder=None, state="preview"):
        """A rendered v1 of plan <name>: the mp4 and its stub in previews, the entry in the review store."""
        (self.previews / f"{name}-v1.mp4").write_bytes(b"video")
        kind = "announcement" if folder else "clip-log"
        (self.previews / f"{name}-v1.md").write_text(
            f'---\ntype: {kind}\noutput: "x"\nsources: []\nstatus: review\n---\n# {name}\n', encoding="utf-8")
        e = {"plan": f"{name}.json", "files": [], "state": state,
             "versions": [{"v": 1, "file": f"{name}-v1.mp4", "plan": f"{name}.json", "pc": streams.this_pc(),
                           "at": "t"}]}
        if folder:
            e["folder"] = folder
        inboxreview.put(name, e, self.app.review_dir)

    def promo(self):
        (self.inbox / "promo").mkdir()
        for f in ("rec1.mp4", "logo.png", "extra.mp4"):
            (self.inbox / "promo" / f).write_bytes(b"x")
        self.entry("promo", folder="inbox/promo")

    def funny_job(self):
        self.write_plan("funny.json", {"name": "funny", "segments": [{"src": "inbox/a.mp4"}]})
        self.dry_ok("funny.json")
        return self.request("POST", "/api/jobs", {"kind": "preview", "plan": "funny.json"})

    def test_inbox_preview_job_creates_entry(self):
        resp, data = self.funny_job()
        self.assertEqual(resp.status, 200, data)
        e = inboxreview.load(self.app.review_dir)["funny"]
        self.assertEqual((e["state"], e["files"]), ("rendering", ["inbox/a.mp4"]))
        self.assertEqual(e["pc"], streams.this_pc())
        self.assertEqual(self.queue.submitted[0][1][-1], "--preview")

    def test_inbox_preview_needs_dry_run(self):
        self.write_plan("funny.json", {"name": "funny", "segments": [{"src": "inbox/a.mp4"}]})
        resp, _ = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "funny.json"})
        self.assertEqual(resp.status, 409)
        self.assertEqual(inboxreview.load(self.app.review_dir), {})

    def test_inbox_preview_ended_records_version(self):
        self.funny_job()
        self.queue.ends[0]({"code": 0, "lines": ["Done: x", "Preview: funny-v1.mp4"],
                            "meta": {"plan": "funny.json", "submitted": 1}})
        entry = inboxreview.load(self.app.review_dir)["funny"]
        self.assertEqual(entry["state"], "preview")
        self.assertEqual((entry["versions"][0]["v"], entry["versions"][0]["file"]), (1, "funny-v1.mp4"))

    def test_inbox_preview_failed(self):
        self.funny_job()
        self.queue.ends[0]({"code": 1, "lines": ["ffmpeg died"], "meta": {"plan": "funny.json", "submitted": 1}})
        self.assertEqual(inboxreview.load(self.app.review_dir)["funny"]["state"], "preview failed: ffmpeg died")

    def test_inbox_approve_moves_to_output(self):
        self.entry("funny")
        resp, data = self.request("POST", "/api/inbox-clips/funny/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue((self.output / "funny.mp4").is_file())
        self.assertTrue((self.clip_notes / "funny.md").is_file())
        e = inboxreview.load(self.app.review_dir)["funny"]
        self.assertEqual((e["state"], e["approved"]), ("done", 1))
        self.assertFalse((self.previews / "funny-v1.md").exists())

    def test_inbox_approve_conflicts(self):
        self.entry("funny")
        (self.output / "funny.mp4").write_bytes(b"old")
        resp, data = self.request("POST", "/api/inbox-clips/funny/approve", {"version": 1})
        self.assertEqual(resp.status, 409, data)
        self.assertIn("exists already", data["error"])
        self.assertTrue((self.previews / "funny-v1.mp4").is_file())   # nothing moved
        self.assertEqual(inboxreview.load(self.app.review_dir)["funny"]["state"], "preview")

    def test_inbox_approve_unknown_entry_or_version(self):
        self.entry("funny")
        for name in ("nope", "..%2Ffunny", "..", "%2E%2E"):   # never a path outside the store
            self.assertEqual(self.request("POST", f"/api/inbox-clips/{name}/approve", {"version": 1})[0].status, 404)
        self.assertEqual(self.request("POST", "/api/inbox-clips/funny/approve", {"version": 7})[0].status, 404)
        self.assertEqual(self.request("POST", "/api/inbox-clips/funny/approve", {})[0].status, 400)

    def test_inbox_feedback_and_reject(self):
        self.entry("funny")
        resp, _ = self.request("POST", "/api/inbox-clips/funny/feedback", {"version": 1, "text": "shorter"})
        self.assertEqual(resp.status, 200)
        e = inboxreview.load(self.app.review_dir)["funny"]
        self.assertEqual((e["state"], e["feedback"][0]["text"]), ("feedback", "shorter"))
        resp, _ = self.request("POST", "/api/inbox-clips/funny/reject", {"reason": "boring"})
        self.assertEqual(resp.status, 200)
        e = inboxreview.load(self.app.review_dir)["funny"]
        self.assertEqual((e["state"], e["reject_reason"]), ("rejected", "boring"))
        self.assertTrue((self.inbox / "a.mp4").is_file())
        self.assertFalse(list(self.previews.glob("funny-v*")))
        self.assertEqual(self.request("POST", "/api/inbox-clips/funny/approve", {"version": 1})[0].status, 409)

    def test_inbox_repreview_of_handled_is_409(self):
        for state in ("done", "rejected"):
            self.entry("funny", state=state)
            resp, data = self.funny_job()
            self.assertEqual(resp.status, 409, state)
            self.assertIn("rename the plan to preview it again", data["error"])
        self.assertEqual(self.queue.submitted, [])

    def test_inbox_preview_ended_after_reject_deletes_it(self):
        self.funny_job()
        self.request("POST", "/api/inbox-clips/funny/reject", {"reason": "no"})
        (self.previews / "funny-v1.mp4").write_bytes(b"video")
        self.queue.ends[0]({"code": 0, "lines": ["Preview: funny-v1.mp4"], "meta": {"plan": "funny.json", "submitted": 1}})
        self.assertFalse((self.previews / "funny-v1.mp4").exists())
        self.assertEqual(inboxreview.load(self.app.review_dir)["funny"]["state"], "rejected")

    def test_announce_approve_cleanup_failed_says_what_to_do(self):
        """jobs.approve raises after the video moved (here a hand-edited folder): the video stays approved."""
        self.promo()
        e = inboxreview.get("promo", self.app.review_dir)
        e["folder"] = "inbox/a.mp4"
        inboxreview.put("promo", e, self.app.review_dir)
        resp, data = self.request("POST", "/api/inbox-clips/promo/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue((self.output / "promo.mp4").is_file())
        self.assertIn("move inbox/a.mp4/ to the Recycle Bin yourself", data["approve"]["error"])
        self.assertEqual(inboxreview.load(self.app.review_dir)["promo"]["state"], "done")

    def test_announcement_preview_job_creates_entry(self):
        self.write_plan("promo.json", {"name": "promo", "type": "announcement",
                                       "voice": [{"src": "inbox/promo/rec1.mp4", "start": 0, "end": 4}],
                                       "logos": [{"on": 1, "file": "inbox/promo/logo.png"}]})
        self.dry_ok("promo.json")
        resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "promo.json"})
        self.assertEqual(resp.status, 200, data)
        e = inboxreview.load(self.app.review_dir)["promo"]
        self.assertEqual((e["state"], e["folder"]), ("rendering", "inbox/promo"))
        self.assertEqual(sorted(e["files"]), ["inbox/promo/logo.png", "inbox/promo/rec1.mp4"])
        self.assertTrue(self.queue.submitted[0][1][1].endswith("announce.py"))

    def test_announcement_voice_in_two_folders_is_400(self):
        for voice in ([{"src": "inbox/a/r.mp4"}, {"src": "inbox/b/r.mp4"}], [{"src": "inbox/r.mp4"}],
                      [{"src": "inbox/promo/../other/r.mp4"}]):
            self.write_plan("promo.json", {"name": "promo", "type": "announcement", "voice": voice})
            self.dry_ok("promo.json")
            resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "promo.json"})
            self.assertEqual(resp.status, 400, voice)
            self.assertEqual(data["error"], "The announcement's recordings must all be in one inbox folder.")
        self.assertEqual((self.queue.submitted, inboxreview.load(self.app.review_dir)), ([], {}))

    def test_announce_approve_empties_folder(self):
        self.promo()
        resp, data = self.request("POST", "/api/inbox-clips/promo/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue((self.output / "promo.mp4").is_file())
        self.assertIn("type: announcement", (self.clip_notes / "promo.md").read_text(encoding="utf-8"))
        self.assertEqual([p.resolve() for p in self.recycled], [(self.inbox / "promo").resolve()])

    def test_announce_approve_folder_locked(self):
        self.promo()
        self.recycle_error = OSError("file in use")
        resp, data = self.request("POST", "/api/inbox-clips/promo/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(data["message"], "Approved, but inbox/promo/ could not be emptied (file in use); it stays.")
        self.assertTrue((self.output / "promo.mp4").is_file())
        self.assertIn("status: approved", (self.clip_notes / "promo.md").read_text(encoding="utf-8"))
        self.assertEqual(inboxreview.load(self.app.review_dir)["promo"]["state"], "done")

    def test_announce_reject_keeps_folder(self):
        self.promo()
        self.request("POST", "/api/inbox-clips/promo/reject", {"reason": "redo"})
        self.assertFalse(list(self.previews.glob("promo-v*")))
        self.assertTrue((self.inbox / "promo" / "rec1.mp4").is_file())
        self.assertIn("promo", inboxreview.load(self.app.review_dir))
        self.assertEqual(self.recycled, [])


class QueueRoutes(unittest.TestCase):
    """The posting queue on the Videos screen: list, add a backlog video, edit, remove, retry."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        app = dashboard.App(port=0)
        app.data_dir, app.output_dir, app.clip_notes = d / "data", d / "output", d / "clips"
        for x in (app.data_dir, app.output_dir, app.clip_notes):
            x.mkdir()
        (app.output_dir / "old.mp4").write_bytes(b"v")
        (app.output_dir / "posted.mp4").write_bytes(b"v")
        plan = json.dumps({"post": {"caption": "Oud #wesleynederpel #gtav", "game": "GTA V", "title": "Oud"}})
        (app.clip_notes / "old.md").write_text(f'---\ntype: clip-log\nhook: "Oud *ding*"\nstatus: approved\n---\n'
                                               f"### Plan\n\n```json\n{plan}\n```\n", encoding="utf-8")
        (app.data_dir / "posts.json").write_text(json.dumps({"posted": {"tiktok": {"id": "1", "url": ""}}}),
                                                 encoding="utf-8")
        self.app = app
        self.httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = Server.__new__(Server)
        self.s.port = self.httpd.server_port

    def post(self, path, body):
        resp, data = self.s.request("POST", path, body=body, headers={"X-ClipEditor": "1"})
        return resp.status, json.loads(data)

    def get(self):
        resp, data = self.s.request("GET", "/api/queue")
        return json.loads(data)

    def test_api_queue_lists_backlog(self):
        q = self.get()
        self.assertEqual(q["entries"], [])
        self.assertEqual(q["backlog"], ["old"])     # posted.mp4 is linked to a post already
        self.assertEqual(q["slots"], ["12:30", "16:00", "19:30", "21:00"])

    def test_api_queue_add_backlog_video(self):
        status, e = self.post("/api/queue/add", {"name": "old"})
        self.assertEqual(status, 200)
        self.assertEqual((e["title"], e["game"], e["check_caption"]), ("Oud", "GTA V", False))
        status, again = self.post("/api/queue/add", {"name": "old"})
        self.assertEqual(again["slot_at"], e["slot_at"])
        q = self.get()
        self.assertEqual([x["name"] for x in q["entries"]], ["old"])
        self.assertEqual(q["backlog"], [])

    def test_api_queue_add_needs_the_video(self):
        status, _ = self.post("/api/queue/add", {"name": "nope"})
        self.assertEqual(status, 404)

    def test_api_queue_shows_dutch_times(self):
        self.post("/api/queue/add", {"name": "old"})
        e = self.get()["entries"][0]
        self.assertRegex(e["when"], r"^\w\w \d{1,2} \w{3} \d\d:\d\d$")   # "di 24 nov 19:30"

    def test_api_queue_edit_and_remove(self):
        self.post("/api/queue/add", {"name": "old"})
        status, e = self.post("/api/queue/edit", {"name": "old", "caption": "Nieuw #wesleynederpel"})
        self.assertEqual((status, e["caption"]), (200, "Nieuw #wesleynederpel"))
        status, _ = self.post("/api/queue/remove", {"name": "old"})
        self.assertEqual(status, 200)
        self.assertEqual(self.get()["entries"], [])

    def test_api_queue_edit_refused_after_upload(self):
        import postqueue
        self.post("/api/queue/add", {"name": "old"})
        q = postqueue.load(self.app.data_dir)
        q["entries"][0]["youtube"]["state"] = "waiting_tap"
        postqueue.save(q, self.app.data_dir)
        status, _ = self.post("/api/queue/edit", {"name": "old", "caption": "x"})   # Instagram still waits
        self.assertEqual(status, 200)
        q = postqueue.load(self.app.data_dir)
        q["entries"][0]["instagram"]["state"] = "live"
        postqueue.save(q, self.app.data_dir)
        status, body = self.post("/api/queue/edit", {"name": "old", "caption": "x"})
        self.assertEqual(status, 409)
        self.assertIn("already being posted", body["error"])

    def test_api_queue_retry(self):
        import postqueue
        self.post("/api/queue/add", {"name": "old"})
        q = postqueue.load(self.app.data_dir)
        q["entries"][0]["tiktok"] = {"state": "failed", "error": "boom"}
        postqueue.save(q, self.app.data_dir)
        status, e = self.post("/api/queue/retry", {"name": "old", "platform": "tiktok"})
        self.assertEqual((status, e["tiktok"]), (200, {"state": "queued"}))


class StatsLearning(unittest.TestCase):
    """The stats API reports when the daily learning and the weekly playbook rewrite last ran."""

    NOW = 1795780800   # 2026-11-27 12:00 UTC = 13:00 in the Netherlands

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        app = dashboard.App(port=0)
        app.data_dir = d / "data"
        app.data_dir.mkdir()
        app.now = lambda: self.NOW
        self.app = app
        self.httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = Server.__new__(Server)
        self.s.port = self.httpd.server_port

    def state(self, daily=None, week=None, raw=None):
        (self.app.data_dir / "learning").mkdir(exist_ok=True)
        text = raw if raw is not None else json.dumps({"daily": daily, "week": week, "groups": {}})
        (self.app.data_dir / "learning" / "state.json").write_text(text, encoding="utf-8")

    def learning(self):
        resp, data = self.s.request("GET", "/api/stats")
        self.assertEqual(resp.status, 200)
        return json.loads(data)["learning"]

    def test_stats_has_learning_state(self):
        self.state(daily="2026-11-24", week="2026-11-18")      # 3 and 9 days ago
        self.assertEqual(self.learning(), {"daily": "2026-11-24", "week": "2026-11-18",
                                           "daily_late": True, "week_late": True})
        self.state(daily="2026-11-27", week="2026-11-19")      # today and 8 days ago
        self.assertEqual(self.learning(), {"daily": "2026-11-27", "week": "2026-11-19",
                                           "daily_late": False, "week_late": False})
        self.state(daily="2026-11-25")                         # exactly 2 days
        self.assertFalse(self.learning()["daily_late"])

    def test_never_ran_counts_as_late(self):
        self.state()
        self.assertEqual(self.learning(), {"daily": None, "week": None, "daily_late": True, "week_late": True})

    def test_broken_state_does_not_break_stats(self):
        for raw in ("{not json", json.dumps({"daily": "garbage", "week": 5})):
            self.state(raw=raw)
            self.assertEqual(self.learning(), {"daily": None, "week": None, "daily_late": True, "week_late": True})


class DashboardServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Server()

    @classmethod
    def tearDownClass(cls):
        cls.s.close()

    def test_videos_endpoint_lists_notes(self):
        resp, data = self.s.request("GET", "/api/videos")
        self.assertEqual(resp.status, 200)
        names = [v["name"] for v in json.loads(data)]
        notes = {p.stem for p in (ROOT / "notes" / "clips").glob("*.md")}
        hidden = set(dashboard.hidden_names(ROOT / "data" / "hidden.json"))   # Task 7: hidden videos are left out
        self.assertEqual(len(names), len(notes - hidden))

    def test_post_without_header_403(self):
        resp, _ = self.s.request("POST", "/api/refresh", body={})
        self.assertEqual(resp.status, 403)

    def test_post_with_foreign_origin_403(self):
        resp, _ = self.s.request("POST", "/api/refresh", body={},
                                 headers={"X-ClipEditor": "1", "Origin": "https://evil.example"})
        self.assertEqual(resp.status, 403)

    def test_get_with_foreign_host_403(self):
        """M3: a DNS-rebinding page reaches 127.0.0.1 but sends its own Host; it must not read anything."""
        for path in ("/api/videos", "/api/stats", "/", "/media/sfx/pop.mp3"):
            resp, _ = self.s.request("GET", path, headers={"Host": f"evil.example:{self.s.port}"})
            self.assertEqual(resp.status, 403, path)

    def test_next_request_after_post_on_same_connection(self):
        """HTTP/1.1 keep-alive: a POST whose body the handler never read (Refresh, Approve, a refused POST) left
        that body on the connection, so the browser's next request arrived as '{"kind":"refresh"}GET' -> 501."""
        conn = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=10)
        host = {"Host": f"127.0.0.1:{self.s.port}"}
        posts = [("/api/approve/no-such-note", {**host, "X-ClipEditor": "1"}),  # handler ignores the body
                 ("/api/refresh", host)]                                         # refused by the POST guard
        for path, headers in posts:
            conn.request("POST", path, body=json.dumps({"kind": "refresh"}),
                         headers={**headers, "Content-Type": "application/json"})
            conn.getresponse().read()
            conn.request("GET", "/api/heartbeat", headers=host)
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 200, f"request after POST {path}")
        conn.close()

    def test_no_cors_headers(self):
        for path in ("/api/videos", "/api/settings", "/", "/nope"):
            resp, _ = self.s.request("GET", path, headers={"Origin": "https://evil.example"})
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"), path)

    def test_safe_path_blocks_traversal(self):
        self.assertIsNone(dashboard.safe_path(ROOT / "output", "../../secrets.json"))
        self.assertIsNone(dashboard.safe_path(ROOT / "output", "C:/Windows/win.ini"))
        self.assertEqual(dashboard.safe_path(ROOT / "sfx", "pop.mp3"), (ROOT / "sfx" / "pop.mp3").resolve())
        resp, _ = self.s.request("GET", "/media/sfx/..%2F..%2Fscripts%2Fcommon.py")
        self.assertEqual(resp.status, 404)

    def test_approve_preview_route(self):
        """M1/M2: GET /api/approve/<name> is the dialog's preview; a name outside notes/clips is a 404."""
        for name in ("..%2F..%2FCLAUDE", "no-such-note"):
            resp, data = self.s.request("GET", f"/api/approve/{name}")
            self.assertEqual(resp.status, 404)
            self.assertIn("no log note", json.loads(data)["error"])

    def test_thumbnail_appears_only_when_complete(self):
        """M6: two cards can ask at once; the cached JPEG must never be served half-written."""
        import subprocess
        import tempfile
        from common import FFMPEG, temp_dir
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "v.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:duration=1.5",
                            str(src)], check=True)
            final = temp_dir("dashboard", "thumbs") / f"thumb-test-{int(src.stat().st_mtime)}.jpg"
            final.unlink(missing_ok=True)
            seen, real_run = [], dashboard.subprocess.run

            def spy(args, **kw):
                r = real_run(args, **kw)
                seen.append(final.exists())  # ffmpeg is done, the rename has not happened yet
                return r
            dashboard.subprocess.run = spy
            try:
                out = dashboard.thumbnail({"name": "thumb-test", "output": str(src)})
            finally:
                dashboard.subprocess.run = real_run
            self.assertEqual((seen, out), ([False], final))
            self.assertEqual(final.read_bytes()[:2], b"\xff\xd8")
            final.unlink()

    def test_media_range_request_206(self):
        f = SFX / "pop.mp3"
        resp, data = self.s.request("GET", "/media/sfx/pop.mp3", headers={"Range": "bytes=0-99"})
        self.assertEqual(resp.status, 206)
        self.assertEqual(data, f.read_bytes()[:100])
        self.assertEqual(resp.getheader("Content-Range"), f"bytes 0-99/{f.stat().st_size}")

    def _discord_off(self):
        """Never this PC's own Discord switch: with the bot on, idle() is always False on the processor PC."""
        p = mock.patch.object(dashboard, "discord_settings", return_value={"on": False})
        p.start()
        self.addCleanup(p.stop)

    def test_idle_exit_waits_for_jobs(self):
        class Jobs:
            running = True

            def busy(self):
                return self.running

        self._discord_off()
        app = dashboard.App(jobs=Jobs())
        app.last_beat = 0
        late = dashboard.IDLE_EXIT + 10
        self.assertFalse(app.idle(now=late))
        app.jobs.running = False
        self.assertTrue(app.idle(now=late))
        app.last_beat = late - 10
        self.assertFalse(app.idle(now=late))

    def test_idle_waits_for_pending_tiktok_login(self):
        """I1: the login page replaces the dashboard, so no heartbeats come until TikTok redirects back."""
        self._discord_off()
        app = dashboard.App()
        app.last_beat = 0
        app.oauth["S"] = ("verifier", 1000)
        self.assertFalse(app.idle(now=1000 + 120))
        self.assertTrue(app.idle(now=1000 + dashboard.OAUTH_TTL + 1))

    def test_idle_survives_throttled_heartbeat(self):
        """I2: Edge runs timers of a minimized page about once a minute."""
        app = dashboard.App()
        app.last_beat = 0
        self.assertFalse(app.idle(now=65))

    def test_settings_never_contains_secret(self):
        resp, data = self.s.request("GET", "/api/settings")
        self.assertEqual(resp.status, 200)
        body = json.loads(data)
        self.assertEqual(set(body["platforms"]), {"tiktok", "instagram", "youtube", "twitch"})
        self.assertNotIn("secret", data.decode().lower().replace("app_secret", "").replace("client_secret", ""))


class PairPreview(unittest.TestCase):
    """A/B variants of an inbox clip: x.json and x.b.json render into the one inbox-review entry x."""
    (setUp, _recycle, request, write_plan, dry_ok) = (
        InboxPreviewRoutes.setUp, InboxPreviewRoutes._recycle, InboxPreviewRoutes.request,
        InboxPreviewRoutes.write_plan, InboxPreviewRoutes.dry_ok)
    Queue = InboxPreviewRoutes.Queue

    def plan(self, name, variant, src, note=""):
        self.write_plan(name, {"name": "funny", "variant": variant, "variant_note": note,
                               "segments": [{"src": src, "start": 0, "end": 2}]})
        self.dry_ok(name)

    def end(self, i, v=None, code=0):
        meta = self.queue.submitted[i][2]
        lines = [f"Preview: x-v{v}.mp4"] if code == 0 else ["ffmpeg died"]
        self.queue.ends[i]({"code": code, "lines": lines, "meta": meta})

    def test_inbox_b_plan_joins_entry_x(self):
        (self.inbox / "b.mp4").write_bytes(b"x")
        self.plan("x.json", "a", "inbox/a.mp4", "loud")
        self.plan("x.b.json", "b", "inbox/b.mp4", "calm")
        for name in ("x.json", "x.b.json"):
            resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": name, "pair": True})
            self.assertEqual(resp.status, 200, data)
        store = inboxreview.load(self.app.review_dir)
        self.assertEqual(list(store), ["x"])
        e = store["x"]
        self.assertEqual((e["plan"], e["plan_b"], e["files"], e["pair_round"], e["pending"], e["state"]),
                         ("x.json", "x.b.json", ["inbox/a.mp4", "inbox/b.mp4"], 1, ["a", "b"], "rendering"))
        self.assertEqual([(m["variant"], m["pair"]) for _, _, m in self.queue.submitted], [("a", 1), ("b", 1)])
        self.end(0, 1)
        self.assertEqual(inboxreview.get("x", self.app.review_dir)["state"], "rendering")
        self.end(1, 2)
        e = inboxreview.get("x", self.app.review_dir)
        self.assertEqual(e["state"], "preview")
        self.assertEqual([(v["v"], v["variant"], v["pair"], v["note"]) for v in e["versions"]],
                         [(1, "a", 1, "loud"), (2, "b", 1, "calm")])
        self.assertEqual(e["versions"][1]["summary"], {"hook": "", "length": 2.0, "zooms": 0, "note": "calm"})

    def test_inbox_failed_b(self):
        self.plan("x.json", "a", "inbox/a.mp4")
        self.plan("x.b.json", "b", "inbox/a.mp4")
        self.request("POST", "/api/jobs", {"kind": "preview", "plan": "x.json", "pair": True})
        self.request("POST", "/api/jobs", {"kind": "preview", "plan": "x.b.json", "pair": True})
        self.end(0, 1)
        self.end(1, code=1)
        e = inboxreview.get("x", self.app.review_dir)
        self.assertEqual((e["failed_variants"], e["files"]), (["b"], ["inbox/a.mp4"]))
        self.assertTrue(e["state"].startswith("preview failed: "))
        resp, data = self.request("POST", "/api/inbox-clips/x/retry")
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(inboxreview.get("x", self.app.review_dir)["feedback"][-1]["variants"], ["b"])

    def test_inbox_lone_variant_refused(self):
        self.plan("x.b.json", "b", "inbox/a.mp4")
        resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "x.b.json"})
        self.assertEqual(resp.status, 400)
        self.assertIn("use --pair", data["error"])
        self.assertEqual((inboxreview.load(self.app.review_dir), self.queue.submitted), ({}, []))

    def test_inbox_single_plan_unchanged(self):
        self.write_plan("funny.json", {"name": "funny", "segments": [{"src": "inbox/a.mp4"}]})
        self.dry_ok("funny.json")
        self.request("POST", "/api/jobs", {"kind": "preview", "plan": "funny.json"})
        self.assertEqual(set(self.queue.submitted[0][2]), {"plan", "stream", "candidate", "submitted"})
        self.queue.ends[0]({"code": 0, "lines": ["Preview: funny-v1.mp4"], "meta": self.queue.submitted[0][2]})
        e = inboxreview.get("funny", self.app.review_dir)
        self.assertEqual(set(e), {"plan", "files", "state", "versions", "pc"})
        self.assertEqual(set(e["versions"][0]), {"v", "file", "plan", "pc", "at"})



class Pick(unittest.TestCase):
    """Pick of an inbox clip's A/B pair: approve + record, or keep going with feedback (entry x)."""
    (setUp, _recycle, request, write_plan, dry_ok) = (
        InboxPreviewRoutes.setUp, InboxPreviewRoutes._recycle, InboxPreviewRoutes.request,
        InboxPreviewRoutes.write_plan, InboxPreviewRoutes.dry_ok)
    Queue = InboxPreviewRoutes.Queue

    def plan(self, name, variant=None, zoom=False, note=""):
        seg = {"src": "inbox/a.mp4", "start": 0, "end": 2}
        if zoom:
            seg["zoom"] = [{"at": 0.5}]
        plan = {"name": "x", "post": {"title": "t", "game": "Peak"}, "segments": [seg]}
        if variant:
            plan.update(variant=variant, variant_note=note)
        self.write_plan(name, plan)
        self.dry_ok(name)

    def put(self, name, pair=False):
        body = {"kind": "preview", "plan": name, **({"pair": True} if pair else {})}
        resp, data = self.request("POST", "/api/jobs", body)
        self.assertEqual(resp.status, 200, data)
        return len(self.queue.submitted) - 1

    def end(self, i, v=None, code=0):
        if code == 0:
            (self.previews / f"x-v{v}.mp4").write_bytes(f"video v{v}".encode())
            (self.previews / f"x-v{v}.md").write_text(
                '---\ntype: clip-log\noutput: "x"\nsources: []\nstatus: review\n---\n# x\n', encoding="utf-8")
        lines = [f"Preview: x-v{v}.mp4"] if code == 0 else ["ffmpeg died"]
        self.queue.ends[i]({"code": code, "lines": lines, "meta": self.queue.submitted[i][2]})

    def ready_pair(self):
        self.plan("x.json", "a", note="still")
        self.plan("x.b.json", "b", zoom=True, note="zoomed")
        ia, ib = self.put("x.json", True), self.put("x.b.json", True)
        self.end(ia, 1)
        self.end(ib, 2)

    def pick(self, body):
        resp, data = self.request("POST", "/api/inbox-clips/x/pick", body)
        return resp.status, data

    def entry(self):
        return inboxreview.get("x", self.app.review_dir)

    def taste_lines(self):
        f = self.app.data_dir / "learning" / "taste.jsonl"
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def files(self):
        return sorted(p.name for p in self.previews.iterdir())

    def note(self):
        return (self.clip_notes / "x.md").read_text(encoding="utf-8")

    def test_pick_without_feedback_approves_and_records(self):
        self.ready_pair()
        status, data = self.pick({"version": 2})
        self.assertEqual(status, 200, data)
        e = self.entry()
        self.assertEqual((e["state"], e["approved"], e["pick"]["chosen"], e["pick"]["differs"]),
                         ("done", 2, "b", ["zooms"]))
        self.assertEqual((self.output / "x.mp4").read_bytes(), b"video v2")
        self.assertEqual(self.files(), [])
        lines = self.taste_lines()
        self.assertEqual(len(lines), 1)
        rec = lines[0]
        self.assertEqual((rec["chosen"], rec["video"], rec["stream"], rec["candidate"], rec["moment"], rec["game"]),
                         ("b", "x", None, None, None, "Peak"))
        self.assertIn('\npick: "b (zooms)"\n', self.note())

    def test_pick_with_feedback_keeps_going(self):
        self.ready_pair()
        status, data = self.pick({"version": 1, "why": "calmer", "feedback": "cut the end"})
        self.assertEqual(status, 200, data)
        e = self.entry()
        self.assertEqual((e["state"], [v["v"] for v in e["versions"]], e["dropped"]), ("feedback", [1], [2]))
        self.assertEqual((e["feedback"][-1]["version"], e["feedback"][-1]["text"]), (1, "cut the end"))
        self.assertEqual((e["pick"]["chosen"], e["pick"]["why"]), ("a", "calmer"))
        self.assertEqual(self.files(), ["x-v1.md", "x-v1.mp4", "x-v2.md"])
        i = self.put("x.json")   # single again
        self.assertNotIn("variant", self.queue.submitted[i][2])
        self.end(i, 3)
        resp, data = self.request("POST", "/api/inbox-clips/x/approve", {"version": 3})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(len(self.taste_lines()), 1)
        self.assertIn('\npick: "a (zooms)"\n', self.note())
        self.assertEqual(self.files(), [])

    def test_b_plan_without_variant_after_pick_stays_in_entry_x(self):
        """Pick B + feedback, then Claude puts x.b.json without "variant": it is still entry x (Finding 1)."""
        self.ready_pair()
        self.assertEqual(self.pick({"version": 2, "feedback": "shorter"})[0], 200)
        self.plan("x.b.json", zoom=True)   # "variant" removed
        i = self.put("x.b.json")
        self.assertEqual(list(inboxreview.load(self.app.review_dir)), ["x"])
        e = self.entry()
        self.assertEqual((e["plan"], e["state"], e["files"]), ("x.b.json", "rendering", ["inbox/a.mp4"]))
        self.end(i, 3)
        resp, data = self.request("POST", "/api/inbox-clips/x/approve", {"version": 3})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(len(self.taste_lines()), 1)
        self.assertIn('\npick: "b (zooms)"\n', self.note())

    def test_reject_after_pick_cleans_dropped(self):
        self.ready_pair()
        self.pick({"version": 1, "feedback": "cut the end"})
        resp, data = self.request("POST", "/api/inbox-clips/x/reject", {"reason": "no"})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(self.files(), [])

    def test_pick_refused_while_b_missing(self):
        self.plan("x.json", "a")
        self.plan("x.b.json", "b", zoom=True)
        ia, _ = self.put("x.json", True), self.put("x.b.json", True)
        self.end(ia, 1)
        before = self.entry()
        status, data = self.pick({"version": 1})
        self.assertEqual(status, 409)
        self.assertIn("B is not ready", data["error"])
        self.assertEqual((self.entry(), self.taste_lines()), (before, []))

    def test_pick_refused_for_a_single_version_item(self):
        self.plan("x.json")
        self.end(self.put("x.json"), 1)
        status, data = self.pick({"version": 1})
        self.assertEqual(status, 400, data)
        self.assertEqual(self.entry()["state"], "preview")

    def test_pick_twice_refused(self):
        self.ready_pair()
        self.assertEqual(self.pick({"version": 2, "feedback": "louder"})[0], 200)
        self.assertEqual(self.pick({"version": 2})[0], 409)
        self.assertEqual(len(self.taste_lines()), 1)

    def test_approve_lone_version_records_no_pick(self):
        self.plan("x.json", "a")
        self.plan("x.b.json", "b", zoom=True)
        ia, ib = self.put("x.json", True), self.put("x.b.json", True)
        self.end(ia, 1)
        self.end(ib, code=1)
        resp, data = self.request("POST", "/api/inbox-clips/x/approve", {"version": 1})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(self.taste_lines(), [])
        self.assertNotIn("pick:", self.note())


if __name__ == "__main__":
    unittest.main()
