"""GET /api/busy: what the shell's update probe asks. Real work only (jobs + live vod workers), never a stream's status."""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import jobs  # noqa: E402
import streams  # noqa: E402
import vod  # noqa: E402


class Busy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.sdir = self.dir / "streams"
        self.sdir.mkdir()
        self.app = dashboard.App(port=0)
        self.app.engine = True
        self.app.streams_dir = self.sdir
        self.app.work_dir = self.work
        self.httpd = dashboard.make_server(port=0, app=self.app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def work(self, vod_id):
        d = self.dir / "work" / vod_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def stream(self, vod_id, status):
        streams.save({**streams.new_state({"id": vod_id, "title": "t", "created_at": "2026-11-01T19:00:00Z",
                                           "duration": 60, "url": "u"}), "status": status}, self.sdir)

    def get(self, path="/api/busy"):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{self.httpd.server_port}"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_normal_dashboard_answers_404(self):
        self.app.engine = False
        self.assertEqual(self.get()[0], 404)

    def test_idle_engine_is_not_busy(self):
        status, data = self.get()
        self.assertEqual((status, json.loads(data)), (200, {"busy": False, "reasons": []}))

    def test_stream_status_without_a_worker_is_not_busy(self):
        for i, st in enumerate(("moments", "fetching", "transcribing", "downloading", "signals", "new")):
            self.stream(str(100 + i), st)
        self.assertEqual(json.loads(self.get()[1]), {"busy": False, "reasons": []})

    def test_a_live_run_lock_is_busy(self):
        self.stream("200", "transcribing")
        vod._write_lock(self.work("200") / vod.LOCK, os.getpid())
        body = json.loads(self.get()[1])
        self.assertTrue(body["busy"])
        self.assertEqual(len(body["reasons"]), 1)
        self.assertIn("200", body["reasons"][0])

    def test_a_stale_run_lock_is_not_busy(self):
        self.stream("201", "transcribing")
        vod._write_lock(self.work("201") / vod.LOCK, 2 ** 22 + 12345)   # no such pid
        self.assertFalse(json.loads(self.get()[1])["busy"])

    def test_a_queued_job_beyond_the_recent_twenty_is_busy(self):
        q = jobs.JobQueue.__new__(jobs.JobQueue)    # no worker thread: nothing runs, the jobs just sit there
        q.jobs, q.order, q.cond = {}, [], threading.Condition()
        for i in range(30):
            jid = str(i + 1)
            q.jobs[jid] = {"id": jid, "kind": "preview", "state": "queued" if i == 0 else "done", "lines": [], "code": None}
            q.order.append(jid)
        self.assertFalse(any(j["state"] == "queued" for j in q.recent()))   # the old busy job is out of the recent 20
        self.app.jobs = q
        body = json.loads(self.get()[1])
        self.assertTrue(body["busy"])
        self.assertTrue(any("job" in r for r in body["reasons"]))


if __name__ == "__main__":
    unittest.main()
