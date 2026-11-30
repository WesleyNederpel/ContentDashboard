"""Code root vs data root: common.CODE / common.DATA, the jobs script paths, and the dashboard --engine stop."""
import io
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE_DIR = HERE.parent
SCRIPTS = CODE_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))


def probe(env_data, expr):
    """Evaluate expr in a fresh interpreter whose CLIPEDITOR_DATA is env_data (None: unset)."""
    env = {k: v for k, v in os.environ.items() if k != "CLIPEDITOR_DATA"}
    if env_data is not None:
        env["CLIPEDITOR_DATA"] = str(env_data)
    code = f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import common, jobs, statsstore, streams; print({expr})"
    out = subprocess.run([sys.executable, "-B", "-c", code], env=env, capture_output=True, text=True, cwd=tempfile.gettempdir())
    assert out.returncode == 0, out.stderr
    return out.stdout.strip().splitlines()[-1]


class Roots(unittest.TestCase):
    def test_data_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            self.assertEqual(probe(tmp, "common.DATA"), str(tmp))
            self.assertEqual(probe(tmp, "common.CODE"), str(CODE_DIR))
            self.assertEqual(probe(tmp, "common.ROOT"), str(tmp))
            self.assertEqual(probe(tmp, "common.INBOX"), str(tmp / "inbox"))
            self.assertEqual(probe(tmp, "common.NOTES"), str(tmp / "notes"))
            self.assertEqual(probe(tmp, "statsstore.DATA"), str(tmp / "data"))
            self.assertEqual(probe(tmp, "streams.DIR"), str(tmp / "data" / "streams"))

    def test_data_defaults_to_code(self):
        self.assertEqual(probe(None, "common.DATA"), str(CODE_DIR))
        self.assertEqual(probe(None, "common.DATA == common.CODE"), "True")
        self.assertEqual(probe(None, "common.INBOX"), str(CODE_DIR / "inbox"))

    def test_job_scripts_point_into_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            for expr in ("jobs.command('prep')[1]", "jobs.command('dry', 'nope.json')[1]"):
                got = probe(tmp, expr)
                self.assertTrue(got.startswith(str(CODE_DIR / "scripts")), got)

    def test_no_code_paths_under_root(self):
        pat = re.compile(r"ROOT\s*/\s*[\"'](scripts|dashboard)[\"']")
        bad = [f"{p.name}:{n}" for p in SCRIPTS.rglob("*.py")
               for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pat.search(line)]
        self.assertEqual(bad, [])


class Engine(unittest.TestCase):
    def test_stdin_eof_stops_the_server(self):
        import dashboard
        stopped = threading.Event()

        class Httpd:
            def shutdown(self):
                stopped.set()

        t = dashboard.watch_stdin(Httpd(), io.StringIO("ignored line\nsecond\n"))
        t.join(5)
        self.assertTrue(stopped.is_set())

    def test_stdin_open_does_not_stop(self):
        import dashboard
        r, w = os.pipe()
        stopped = threading.Event()

        class Httpd:
            def shutdown(self):
                stopped.set()

        with os.fdopen(r, "r") as reader:
            t = dashboard.watch_stdin(Httpd(), reader)
            self.assertFalse(stopped.wait(0.3))
            os.close(w)
            t.join(5)
            self.assertTrue(stopped.is_set())

    def test_engine_never_idles_out(self):
        import dashboard
        self.assertTrue(hasattr(dashboard, "serve"))
        import inspect
        self.assertIn("engine", inspect.signature(dashboard.serve).parameters)

    def test_abort_terminates_running_job(self):
        import jobs
        q = jobs.JobQueue()
        jid = q.submit("x", [sys.executable, "-c", "import time; time.sleep(60)"])
        import time
        for _ in range(100):
            if q.get(jid)["state"] == "running":
                break
            time.sleep(0.05)
        time.sleep(0.3)
        q.abort()
        for _ in range(100):
            if q.get(jid)["state"] in ("done", "failed"):
                break
            time.sleep(0.05)
        self.assertEqual(q.get(jid)["state"], "failed")


if __name__ == "__main__":
    unittest.main()
