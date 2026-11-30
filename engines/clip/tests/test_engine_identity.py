"""GET /api/engine: only the --engine dashboard answers it (the shell's proof the port is its own engine)."""
import http.client
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import common  # noqa: E402
import dashboard  # noqa: E402


class EngineIdentity(unittest.TestCase):
    def get(self, engine):
        app = dashboard.App(port=0)
        app.engine = engine
        httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        conn.request("GET", "/api/engine", headers={"Host": f"127.0.0.1:{httpd.server_port}"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_engine_mode_answers_engine_true_and_the_code_path(self):
        status, data = self.get(True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"engine": True, "code": str(common.CODE)})

    def test_normal_dashboard_answers_404(self):
        status, _ = self.get(False)
        self.assertEqual(status, 404)

    def test_app_defaults_to_not_engine(self):
        self.assertFalse(dashboard.App(port=0).engine)

    def test_serve_marks_the_app_as_engine(self):
        seen = {}
        real = dashboard.make_server

        def spy(port=0, app=None):
            seen["engine"] = app.engine
            raise RuntimeError("stop here")
        dashboard.make_server = spy
        try:
            for engine in (True, False):
                with self.assertRaises(RuntimeError):
                    dashboard.serve(port=0, engine=engine)
                self.assertEqual(seen["engine"], engine)
        finally:
            dashboard.make_server = real


class ActivityShape(unittest.TestCase):
    """The shell's busy probe (shell/probes.ts clipProbe) reads these keys; its test fixtures copy this shape."""

    def test_stream_and_inbox_rows_have_the_keys_the_probe_reads(self):
        row = dashboard.activity_row({"vod": "123", "status": "fetching", "title": "t"})
        self.assertEqual(sorted(row), sorted(["kind", "id", "title", "date", "kept", "step", "waiting_claude", "error", "retry", "failed"]))
        self.assertEqual((row["kind"], row["step"], row["error"]), ("stream", "fetch", None))
        for status, step in (("new", "intake"), ("downloading", "intake"), ("transcribing", "intake"), ("signals", "intake")):
            self.assertEqual(dashboard.activity_row({"vod": "1", "status": status})["step"], step)
        self.assertEqual(dashboard.activity_row({"vod": "1", "status": "failed: fetch: x"})["error"], "Fetch failed: x.")
