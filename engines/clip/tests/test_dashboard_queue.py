"""dashboard posting-queue routes: the Trial Reel batch switch, backlog captions from notes, batch status."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import dashdata  # noqa: E402
import postqueue  # noqa: E402

NOTE = """---
type: clip-log
status: approved
hook: "Hij pakt hem *toch*"
post_caption: "Wat een clutch #wesleynederpel #gta6"
post_title: "Clutch"
game: "GTA 6"
---
body
"""


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for d in ("data", "output", "notes"):
            (self.dir / d).mkdir()
        app = dashboard.App(port=0)
        app.data_dir = self.dir / "data"
        app.output_dir = self.dir / "output"
        app.clip_notes = self.dir / "notes"
        for attr, d in (("streams_dir", "streams"), ("review_dir", "review"), ("previews_dir", "previews"),
                        ("plans_dir", "plans")):   # never the live folders
            (self.dir / d).mkdir()
            setattr(app, attr, self.dir / d)
        self.app = app
        self.httpd = dashboard.make_server(port=0, app=app)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"localhost:{self.port}", "X-ClipEditor": "1", "Origin": f"http://localhost:{self.port}"}
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8")
        conn.close()
        return resp, (json.loads(data) if data else None)

    def video(self, name, note=None):
        (self.dir / "output" / f"{name}.mp4").write_bytes(b"x")
        if note:
            (self.dir / "notes" / f"{name}.md").write_text(note, encoding="utf-8")

    def test_parse_note_frontmatter_post(self):
        p = self.dir / "notes" / "a.md"
        p.write_text(NOTE, encoding="utf-8")
        self.assertEqual(dashdata.parse_note(p)["post"],
                         {"caption": "Wat een clutch #wesleynederpel #gta6", "title": "Clutch", "game": "GTA 6"})
        p.write_text("---\ntype: clip-log\n---\nbody\n", encoding="utf-8")
        self.assertIsNone(dashdata.parse_note(p)["post"])

    def test_batch_on_adds_backlog_with_captions(self):
        self.video("with", NOTE)
        self.video("without", "---\ntype: clip-log\n---\nbody\n")
        resp, data = self.request("POST", "/api/queue/trial-batch", {"on": True})
        self.assertEqual(resp.status, 200)
        self.assertEqual(data["added"], ["with"])
        self.assertEqual(data["skipped"], ["without"])
        self.assertTrue(data["trial_batch"]["on"])
        q = postqueue.load(self.dir / "data")
        self.assertTrue(q["trial_batch"]["on"])
        self.assertEqual([e["name"] for e in q["entries"]], ["with"])
        self.assertEqual(q["entries"][0]["caption"], "Wat een clutch #wesleynederpel #gta6")
        self.assertTrue(q["entries"][0]["batch"])   # a batch entry with a normal slot for YouTube/TikTok
        self.assertIsNotNone(q["entries"][0]["slot_at"])

    def test_queue_with_undecided_slot_sorts_last(self):   # a batch entry held without a slot (before 2026-11-27)
        postqueue.add("n", {"caption": "c #wesleynederpel", "game": "g"}, self.dir / "data")
        postqueue.add("b", {"caption": "c #wesleynederpel", "game": "g"}, self.dir / "data", batch=True)
        q = postqueue.load(self.dir / "data")
        q["entries"][1]["slot"] = q["entries"][1]["slot_day"] = q["entries"][1]["slot_at"] = None
        postqueue.save(q, self.dir / "data")
        resp, data = self.request("GET", "/api/queue")
        self.assertEqual(resp.status, 200)
        self.assertEqual([e["name"] for e in data["entries"]], ["n", "b"])
        self.assertIsNone(data["entries"][1]["when"])

    def test_queue_shows_batch_left_and_end(self):
        q = postqueue.load(self.dir / "data")
        for i in range(6):
            q["entries"].append({"name": f"v{i}", "batch": True, "slot_at": f"2026-12-0{i + 1}T08:00:00Z", "caption": "c #wesleynederpel",
                                 "game": "g", "check_caption": False, "youtube": {"state": "queued"},
                                 "tiktok": {"state": "queued"}, "instagram": {"state": "queued"}})
        tue = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)   # Tuesday 09:00 Dutch
        q["trial_batch"].update(on=True, next_at=postqueue.iso(tue))
        postqueue.save(q, self.dir / "data")
        self.app.now = lambda: tue.timestamp() - 3600   # an hour before next_at, whatever today's date is
        _, data = self.request("GET", "/api/queue")
        tb = data["trial_batch"]
        self.assertEqual(tb["left"], 6)
        self.assertEqual(tb["ends"], "di 1 dec 18:30")   # 8 slots a day: six fit on Tuesday
        self.assertIn("done_at", tb)

    def test_batch_on_lists_videos_whose_caption_needs_a_check(self):   # added, but held until fixed
        self.video("with", NOTE)
        self.video("hook", NOTE.replace('post_caption: "Wat een clutch #wesleynederpel #gta6"',
                                        'post_caption: "Hij pakt hem toch"'))   # copies the hook: flagged
        _, data = self.request("POST", "/api/queue/trial-batch", {"on": True})
        self.assertEqual((data["added"], data["needs_caption"], data["skipped"]), (["with"], ["hook"], []))
        q = postqueue.load(self.dir / "data")
        self.assertEqual([e["name"] for e in q["entries"]], ["hook", "with"])
        self.assertEqual(postqueue.batch_left(q), ["with"])

    def view(self, tb_update, left=2, now=None):
        q = postqueue.load(self.dir / "data")
        for i in range(left):
            q["entries"].append({"name": f"v{i}", "batch": True, "slot_at": "2026-12-01T08:00:00Z", "check_caption": False,
                                 "instagram": {"state": "queued"}})
        q["trial_batch"].update(tb_update)
        return dashboard.QueueRoutes()._batch_view(q, now=now)

    def test_batch_view_without_slots_does_not_raise(self):
        tb = self.view({"on": True, "slots": [], "next_at": "2026-12-01T08:00:00Z"})
        self.assertIsNone(tb["ends"])
        self.assertEqual(tb["left"], 2)

    def test_batch_view_counts_from_now_when_next_at_has_passed(self):
        now = datetime(2026, 12, 10, 7, 0, tzinfo=timezone.utc).timestamp()   # do 10 dec 08:00 Dutch
        tb = self.view({"on": True, "next_at": "2026-12-01T08:00:00Z"}, left=2, now=now)   # 9 days ago
        self.assertEqual(tb["ends"], "do 10 dec 10:30")   # 08:30 and 10:30 today, not 1 dec

    def test_batch_requires_boolean(self):
        resp, _ = self.request("POST", "/api/queue/trial-batch", {"on": "yes"})
        self.assertEqual(resp.status, 400)

    def test_batch_off_reslots(self):
        self.request("POST", "/api/queue/trial-batch", {"on": True})
        resp, data = self.request("POST", "/api/queue/trial-batch", {"on": False})
        self.assertEqual(resp.status, 200)
        self.assertFalse(data["trial_batch"]["on"])
        self.assertNotIn("done_when", data["trial_batch"])
        self.assertIsNone(postqueue.load(self.dir / "data")["trial_batch"]["done_at"])
        resp, _ = self.request("POST", "/api/queue/trial-batch/release")
        self.assertEqual(resp.status, 404)

    def test_trial_review_routes_are_gone(self):   # no winner system: Instagram decides (2026-11-27)
        postqueue.add("a", {"caption": "c #wesleynederpel", "game": "g"}, self.dir / "data", batch=True)
        for act in ("approve", "reject"):
            resp, _ = self.request("POST", f"/api/queue/trial/a/{act}")
            self.assertEqual(resp.status, 404)

    def test_review_lists_no_queue_entries(self):   # an old "review": "pending" in the data is ignored
        postqueue.add("a", {"caption": "c #wesleynederpel", "game": "g"}, self.dir / "data", batch=True)
        q = postqueue.load(self.dir / "data")
        q["entries"][0]["review"] = "pending"
        postqueue.save(q, self.dir / "data")
        _, data = self.request("GET", "/api/review")
        self.assertEqual(data, [])


class BrowserQueue(unittest.TestCase):
    setUp, tearDown, request = Queue.setUp, Queue.tearDown, Queue.request
    T = "2026-12-01T15:00:00Z"   # 16:00 Dutch (winter)

    def get(self, path):
        return self.request("GET", path)[1]

    def post(self, path, body):
        return self.request("POST", path, body)[1]

    def view(self, tiktok=None, youtube=None, on=False, approved=False, slot_at=None):
        data = self.dir / "data"
        postqueue.add("a", {"caption": "c #wesleynederpel", "game": "g"}, data)
        q = postqueue.load(data)
        q["browser_posting"]["on"] = on
        e = q["entries"][0]
        for part, val in (("tiktok", tiktok), ("youtube", youtube)):
            if val is not None:
                e[part] = {"state": val} if isinstance(val, str) else val
        e["slot_at"] = slot_at
        q["day"] = {"date": "2026-12-01", "names": ["a"], "approved": ["a"] if approved else []}
        return dashboard.QueueRoutes()._queue_view(e, q)

    def test_queue_view_texts(self):
        self.assertEqual(self.view(tiktok="queued", on=True, approved=False)["wait_text"], "waits for today's OK")
        self.assertEqual(self.view(tiktok={"state": "scheduled", "at": self.T})["wait_text"], "scheduled in TikTok 16:00")
        self.assertEqual(self.view(youtube="browser_due")["wait_text"], "Claude posts it at the slot")

    def test_wait_text_failed_first(self):
        v = self.view(tiktok={"state": "failed", "error": "no login"}, youtube="browser_due", on=True)
        self.assertEqual(v["wait_text"], "failed: no login")

    def test_wait_text_both_scheduled(self):
        v = self.view(tiktok={"state": "scheduled", "at": self.T}, youtube={"state": "scheduled", "at": self.T})
        self.assertEqual(v["wait_text"], "scheduled in TikTok 16:00, scheduled on YouTube 16:00")

    def test_wait_text_approved_not_scheduled(self):
        v = self.view(tiktok="queued", on=True, approved=True, slot_at=self.T)
        self.assertEqual(v["wait_text"], "approved, Claude schedules it 16:00")

    def test_wait_text_none_otherwise(self):
        self.assertIsNone(self.view(tiktok="queued", on=False)["wait_text"])   # browser off: the row keeps its chip
        self.assertIsNone(self.view(tiktok="live", youtube="live", on=True)["wait_text"])

    def test_wait_text_bad_scheduled_time_drops_the_time(self):
        v = self.view(tiktok={"state": "scheduled", "at": "garbage"}, youtube={"state": "scheduled"})
        self.assertEqual(v["wait_text"], "scheduled in TikTok, scheduled on YouTube")

    def test_queue_survives_no_stream_day(self):
        postqueue.add("a", {"caption": "c #wesleynederpel", "game": "g"}, self.dir / "data")
        q = postqueue.load(self.dir / "data")
        q["browser_posting"]["on"] = True
        q["streams"]["days"] = []
        postqueue.save(q, self.dir / "data")
        resp, data = self.request("GET", "/api/queue")
        self.assertEqual(resp.status, 200)
        self.assertEqual(len(data["entries"]), 1)
        self.assertIsNone(data["per_day"])
        self.assertIn("no stream day", data["per_day_error"])

    def test_post_browser_switch(self):
        r = self.post("/api/queue/browser", {"on": True, "tiktok": "@wesleynederpel", "youtube": "Wesley Nederpel"})
        self.assertEqual(r["on"], True)
        bp = postqueue.load(self.dir / "data")["browser_posting"]
        self.assertEqual((bp["tiktok"], bp["youtube"]), ("@wesleynederpel", "Wesley Nederpel"))

    def test_post_browser_rejects_bad_body(self):
        for body in ({}, {"on": "yes"}, {"on": True, "tiktok": ""}, {"on": True, "youtube": 5}, [1]):
            resp, _ = self.request("POST", "/api/queue/browser", body)
            self.assertEqual(resp.status, 400, body)

    def test_queue_has_per_day_why(self):
        self.post("/api/queue/browser", {"on": True})
        data = self.get("/api/queue")
        self.assertEqual(data["browser_posting"]["on"], True)
        self.assertIn("a day", data["per_day"]["why"])

    def test_queue_per_day_null_when_off(self):
        self.assertIsNone(self.get("/api/queue")["per_day"])




class FeedRetry(Queue):
    def failed_feed(self):
        postqueue.add("a", {"caption": "c", "game": "GTA 6"}, self.dir / "data")
        q = postqueue.load(self.dir / "data")
        q["entries"][0]["instagram_feed"] = {"state": "failed", "error": "boom"}
        postqueue.save(q, self.dir / "data")

    def test_retry_refuses_instagram_feed(self):   # no feed posts any more
        self.failed_feed()
        resp, _ = self.request("POST", "/api/queue/retry", {"name": "a", "platform": "instagram_feed"})
        self.assertEqual(resp.status, 400)

    def test_retry_still_refuses_other_platforms(self):
        self.failed_feed()
        resp, _ = self.request("POST", "/api/queue/retry", {"name": "a", "platform": "myspace"})
        self.assertEqual(resp.status, 400)

    def test_retry_accepts_the_announcement_trial_part(self):
        postqueue.add("a", {"caption": "c", "game": "GTA 6"}, self.dir / "data", instagram_reel=True)
        q = postqueue.load(self.dir / "data")
        q["entries"][0]["instagram_trial"] = {"state": "failed", "error": "boom"}
        postqueue.save(q, self.dir / "data")
        resp, _ = self.request("POST", "/api/queue/retry", {"name": "a", "platform": "instagram_trial"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(postqueue.load(self.dir / "data")["entries"][0]["instagram_trial"], {"state": "queued"})


class DayRoutes(unittest.TestCase):
    """The morning list for the Discord bot: GET /api/posting/day and POST /api/posting/day/approve. Today's list
    is seeded in the queue (the routes use the real clock), slots 3 hours away so Go does not move them."""
    setUp, tearDown, request = Queue.setUp, Queue.tearDown, Queue.request

    def seed(self, on=True, names=("a", "b")):
        data = self.dir / "data"
        for n in names:
            postqueue.add(n, {"caption": f"{n} #wesleynederpel", "game": "g"}, data)
        q = postqueue.load(data)
        q["browser_posting"]["on"] = on
        t = datetime.now(timezone.utc) + timedelta(hours=3)
        for e in q["entries"]:
            e["slot"], e["slot_at"] = "19:30", postqueue.iso(t)
        today = postqueue.to_dutch(datetime.now(timezone.utc)).date().isoformat()
        q["day"] = {"date": today, "names": list(names), "approved": [], "n": len(names), "why": "why"}
        postqueue.save(q, data)
        return today

    def test_posting_day_lists_today(self):
        today = self.seed()
        resp, d = self.request("GET", "/api/posting/day")
        self.assertEqual(resp.status, 200)
        self.assertEqual((d["date"], d["n"], d["why"]), (today, 2, "why"))
        self.assertEqual([c["name"] for c in d["clips"]], ["a", "b"])
        self.assertEqual((d["approved"], d["due"]), ([], []))
        self.assertIn("left_out", d)

    def test_posting_day_off_is_409(self):
        self.seed(on=False)
        resp, d = self.request("GET", "/api/posting/day")
        self.assertEqual(resp.status, 409)
        self.assertIn("browser posting is off", d["error"])

    def test_posting_day_approve_marks_due(self):
        today = self.seed()
        resp, d = self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["a"]})
        self.assertEqual(resp.status, 200)
        self.assertEqual([c["name"] for c in d["clips"]], ["a"])
        q = postqueue.load(self.dir / "data")
        self.assertEqual(q["entries"][0]["tiktok"]["state"], "browser_due")
        self.assertEqual(q["entries"][1]["tiktok"]["state"], "queued")
        self.assertEqual(self.request("GET", "/api/posting/day")[1]["approved"], ["a"])

    def test_posting_day_second_go_is_409(self):
        today = self.seed()
        self.assertEqual(self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["a"]})[0].status,
                         200)
        before = postqueue.load(self.dir / "data")
        resp, d = self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["a", "b"]})
        self.assertEqual(resp.status, 409)
        self.assertEqual(d["error"], "Today's list was answered already.")
        self.assertEqual(postqueue.load(self.dir / "data"), before)   # b stays queued

    def test_posting_day_go_after_chat_yes_is_409(self):
        today = self.seed()
        postqueue.approve_day(today, ["b"], data_dir=self.dir / "data")   # `postqueue.py approve-day` in chat
        resp, d = self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["a"]})
        self.assertEqual(resp.status, 409)

    def test_posting_day_carry_seed_is_not_an_answer(self):
        today = self.seed()
        q = postqueue.load(self.dir / "data")
        q["day"]["approved"] = ["a"]                  # plan_day seeds a carried clip as approved
        postqueue.save(q, self.dir / "data")
        resp, d = self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["a", "b"]})
        self.assertEqual(resp.status, 200, d)

    def test_posting_day_approve_bad_name_409(self):
        today = self.seed()
        resp, d = self.request("POST", "/api/posting/day/approve", {"date": today, "names": ["zzz"]})
        self.assertEqual(resp.status, 409)
        self.assertIn("not on the list", d["error"])

    def test_posting_day_approve_bad_body_400(self):
        today = self.seed()
        for body in ({}, [1], {"date": today}, {"date": 5, "names": []}, {"date": today, "names": "a"},
                     {"date": today, "names": [1]}, {"date": "garbage", "names": ["a"]}):
            resp, _ = self.request("POST", "/api/posting/day/approve", body)
            self.assertEqual(resp.status, 400, body)

    def test_posting_day_lists_due_for_a_passed_slot(self):
        today = self.seed()
        q = postqueue.load(self.dir / "data")
        e = q["entries"][0]
        e["slot_day"], e["slot_at"] = today, postqueue.iso(datetime.now(timezone.utc) - timedelta(minutes=5))
        for p in postqueue.BROWSER:   # what Go leaves behind (task 1), the slot has passed since
            e[p] = {"state": "browser_due", "reason": "publish at the slot"}
        q["day"]["approved"] = ["a"]
        postqueue.save(q, self.dir / "data")
        with mock.patch.object(postqueue, "is_night", return_value=False):   # no due list at night
            resp, d = self.request("GET", "/api/posting/day")
        self.assertEqual(resp.status, 200)
        self.assertEqual(d["approved"], ["a"])
        self.assertEqual(sorted(d["due"]), sorted([["a", p] for p in postqueue.BROWSER]))


if __name__ == "__main__":
    unittest.main()
