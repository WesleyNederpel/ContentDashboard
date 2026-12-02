"""Engine stop: the job tree dies with the engine, stuck `rendering` states are reset, children write no bytecode."""
import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import inboxreview  # noqa: E402
import jobs  # noqa: E402
import streams  # noqa: E402
import vod  # noqa: E402

PC = streams.this_pc()

GRANDCHILD = (
    "import os, subprocess, sys, time\n"
    "kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "open(sys.argv[1], 'w').write(f'{os.getpid()} {kid.pid}')\n"
    "time.sleep(120)\n")


def alive(pid):
    if os.name == "nt":
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259                # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def kill_pid(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def wait_state(q, jid, states, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if q.get(jid)["state"] in states:
            return q.get(jid)["state"]
        time.sleep(0.05)
    return q.get(jid)["state"]


def wait_running(q, jid):
    wait_state(q, jid, ("running",))
    time.sleep(0.3)   # the process is stored right after Popen


class TreeKill(unittest.TestCase):
    def test_abort_kills_the_grandchild(self):
        pids = []
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / "pids.txt"
            self.addCleanup(lambda: [kill_pid(p) for p in pids if alive(p)])   # only PIDs this test started
            q = jobs.JobQueue()
            self.addCleanup(q.abort)
            jid = q.submit("x", [sys.executable, "-c", GRANDCHILD, str(pidfile)])
            end = time.time() + 20
            while time.time() < end and not (pidfile.exists() and len(pidfile.read_text().split()) == 2):
                time.sleep(0.05)
            pids.extend(int(x) for x in pidfile.read_text().split())
            self.assertEqual(len(pids), 2)
            self.assertTrue(all(alive(p) for p in pids))
            q.abort()
            self.assertEqual(wait_state(q, jid, ("done", "failed")), "failed")
            end = time.time() + 10
            while time.time() < end and any(alive(p) for p in pids):
                time.sleep(0.1)
            self.assertEqual([p for p in pids if alive(p)], [])

    @unittest.skipUnless(os.name == "nt", "taskkill is Windows only")
    def test_abort_uses_taskkill_tree(self):
        q = jobs.JobQueue()
        proc = mock.Mock(pid=4242)
        proc.poll.return_value = None
        q.proc = proc
        with mock.patch.object(jobs.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            q.abort()
        self.assertEqual(run.call_args[0][0][:5], ["taskkill", "/PID", "4242", "/T", "/F"])
        self.assertFalse(run.call_args[1].get("check"))
        proc.kill.assert_not_called()

    def _abort_with_taskkill_code(self, code):
        q = jobs.JobQueue()
        proc = mock.Mock(pid=4242)
        proc.poll.return_value = None
        q.proc = proc
        with mock.patch.object(jobs.subprocess, "run", return_value=mock.Mock(returncode=code)), \
                mock.patch.object(jobs, "IS_WINDOWS", True):
            q.abort()
        return proc

    def test_taskkill_process_not_found_is_success(self):
        self._abort_with_taskkill_code(128).kill.assert_not_called()

    def test_taskkill_other_failure_still_kills_wrapper(self):
        self._abort_with_taskkill_code(5).kill.assert_called()

    def test_abort_falls_back_to_kill(self):
        q = jobs.JobQueue()
        proc = mock.Mock(pid=4242)
        proc.poll.return_value = None
        q.proc = proc
        with mock.patch.object(jobs.subprocess, "run", return_value=mock.Mock(returncode=1)), \
                mock.patch.object(jobs, "IS_WINDOWS", True):
            q.abort()
        proc.kill.assert_called()

    def test_abort_between_popen_and_assignment_still_kills(self):
        q = jobs.JobQueue()
        real = subprocess.Popen
        started = []

        def popen_then_abort(*a, **kw):
            p = real(*a, **kw)
            if not started:              # taskkill goes through the same patched Popen: only the job's counts
                started.append(p)
                q.abort()                # the abort lands before _run could store the process
            return p

        self.addCleanup(lambda: [kill_pid(p.pid) for p in started if p.poll() is None])
        with mock.patch.object(jobs.subprocess, "Popen", popen_then_abort):
            jid = q.submit("x", [sys.executable, "-c", "import time; time.sleep(120)"])
            self.assertEqual(wait_state(q, jid, ("done", "failed")), "failed")
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll())

    def test_proc_cleared_when_the_job_ends(self):
        q = jobs.JobQueue()
        jid = q.submit("x", [sys.executable, "-c", "print('hi')"])
        self.assertEqual(wait_state(q, jid, ("done", "failed")), "done")
        self.assertIsNone(q.proc)

    def test_join_waits_for_on_end(self):
        q = jobs.JobQueue()
        ended = []
        jid = q.submit("x", [sys.executable, "-c", "import time; time.sleep(120)"], on_end=ended.append)
        self.addCleanup(q.abort)
        wait_running(q, jid)
        q.abort()
        self.assertTrue(q.join(10))
        self.assertEqual(len(ended), 1)
        self.assertNotEqual(ended[0]["code"], 0)


class Bytecode(unittest.TestCase):
    def test_job_env_has_no_bytecode(self):
        with mock.patch.dict(os.environ), mock.patch.object(jobs.subprocess, "Popen", side_effect=OSError("stop here")) as popen:
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)   # the test must not pass on the outside value
            q = jobs.JobQueue()
            jid = q.submit("x", ["whatever"])
            wait_state(q, jid, ("done", "failed"))
        self.assertEqual(popen.call_args[1]["env"]["PYTHONDONTWRITEBYTECODE"], "1")

    def test_vod_launch_env_has_no_bytecode(self):
        seen = {}

        def popen(cmd, **kw):
            seen.update(kw)
            return mock.Mock(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ), mock.patch.object(vod.streams, "work_dir", lambda v: Path(tmp)):
                os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
                vod.launch("123", popen)
        self.assertEqual(seen["env"]["PYTHONDONTWRITEBYTECODE"], "1")


class Reconcile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.sdir, self.rdir = d / "streams", d / "review"
        self.sdir.mkdir()
        self.rdir.mkdir()
        self.app = dashboard.App(port=0)
        self.app.streams_dir, self.app.review_dir = self.sdir, self.rdir
        self.app.notes_dir = d / "notes"

    def test_stream_clip_rendering_becomes_failed(self):
        streams.save({"vod": "9", "status": "previews", "clips": {
            "c1": {"state": "rendering", "plan": "p.json", "pc": PC},
            "c2": {"state": "preview", "versions": [{"v": 1}]}}}, self.sdir)
        self.assertEqual(dashboard.reconcile_rendering(self.app), 1)
        clips = streams.load("9", self.sdir)["clips"]
        self.assertTrue(clips["c1"]["state"].startswith("preview failed: "), clips["c1"]["state"])
        self.assertEqual(clips["c2"]["state"], "preview")

    def test_variant_pair_rendering_becomes_failed(self):
        streams.save({"vod": "9", "status": "previews", "clips": {
            "c1": {"state": "rendering", "pc": PC, "pair_round": 1, "pending": ["a", "b"], "failed_variants": []}}}, self.sdir)
        dashboard.reconcile_rendering(self.app)
        clip = streams.load("9", self.sdir)["clips"]["c1"]
        self.assertTrue(clip["state"].startswith("preview failed: "), clip["state"])
        self.assertEqual(clip["pending"], [])
        self.assertEqual(clip["failed_variants"], ["a", "b"])

    def test_inbox_entry_rendering_becomes_failed(self):
        inboxreview.put("clip1", {"state": "rendering", "plan": "clip1.json", "pc": PC}, self.rdir)
        inboxreview.put("clip2", {"state": "preview"}, self.rdir)
        dashboard.reconcile_rendering(self.app)
        self.assertTrue(inboxreview.get("clip1", self.rdir)["state"].startswith("preview failed: "))
        self.assertEqual(inboxreview.get("clip2", self.rdir)["state"], "preview")

    def test_nothing_changes_while_a_job_runs(self):
        inboxreview.put("clip1", {"state": "rendering", "pc": PC}, self.rdir)
        self.app.jobs = mock.Mock(busy=lambda: True)
        self.assertEqual(dashboard.reconcile_rendering(self.app), 0)
        self.assertEqual(inboxreview.get("clip1", self.rdir)["state"], "rendering")

    def test_serve_reconciles_after_the_port_is_bound_and_engine_stop_aborts_and_joins(self):
        calls = []
        httpd = mock.Mock()
        httpd.serve_forever.side_effect = lambda: calls.append("serve")
        with mock.patch.object(dashboard, "make_server", lambda *a, **k: calls.append("bind") or httpd), \
                mock.patch.object(dashboard, "reconcile_rendering", lambda app: calls.append("reconcile")), \
                mock.patch.object(dashboard, "watch_stdin"), mock.patch.object(dashboard, "watch_auto_pick"), \
                mock.patch.object(dashboard, "watch_idle"), mock.patch.object(dashboard.signal, "signal"), \
                mock.patch.object(jobs.JobQueue, "abort", lambda s: calls.append("abort")), \
                mock.patch.object(jobs.JobQueue, "join", lambda s, t=5: calls.append("join") or True):
            dashboard.serve(port=0, engine=True)
        self.assertEqual(calls[:3], ["bind", "reconcile", "serve"])
        self.assertEqual(calls[3:5], ["abort", "join"])

    def test_failed_bind_resets_nothing(self):
        called = []
        with mock.patch.object(dashboard, "make_server", side_effect=OSError("port in use")), \
                mock.patch.object(dashboard, "reconcile_rendering", lambda app: called.append(1)):
            with self.assertRaises(OSError):
                dashboard.serve(port=0)
        self.assertEqual(called, [])

    def test_other_pcs_item_is_left_alone(self):
        streams.save({"vod": "9", "status": "previews", "clips": {"c1": {"state": "rendering", "pc": "OTHER-PC"}}},
                     self.sdir)
        inboxreview.put("clip1", {"state": "rendering", "pc": "OTHER-PC"}, self.rdir)
        self.assertEqual(dashboard.reconcile_rendering(self.app), 0)
        self.assertEqual(streams.load("9", self.sdir)["clips"]["c1"]["state"], "rendering")
        self.assertEqual(inboxreview.get("clip1", self.rdir)["state"], "rendering")

    def test_item_without_pc_is_reset_only_on_the_processor(self):
        streams.save({"vod": "9", "status": "previews", "clips": {"c1": {"state": "rendering"}}}, self.sdir)
        inboxreview.put("clip1", {"state": "rendering"}, self.rdir)
        with mock.patch.object(dashboard.streams, "is_processor", return_value=False):
            self.assertEqual(dashboard.reconcile_rendering(self.app), 0)
        self.assertEqual(inboxreview.get("clip1", self.rdir)["state"], "rendering")
        with mock.patch.object(dashboard.streams, "is_processor", return_value=True):
            self.assertEqual(dashboard.reconcile_rendering(self.app), 2)
        self.assertTrue(streams.load("9", self.sdir)["clips"]["c1"]["state"].startswith("preview failed"))
        self.assertTrue(inboxreview.get("clip1", self.rdir)["state"].startswith("preview failed"))

    def test_clips_as_a_list_does_not_block_other_streams(self):
        streams.save({"vod": "8", "status": "previews", "clips": ["junk"]}, self.sdir)
        streams.save({"vod": "9", "status": "previews", "clips": {"c1": {"state": "rendering", "pc": PC}}}, self.sdir)
        self.assertEqual(dashboard.reconcile_rendering(self.app), 1)
        self.assertTrue(streams.load("9", self.sdir)["clips"]["c1"]["state"].startswith("preview failed"))

    def test_a_save_that_raises_is_logged_and_the_rest_continues(self):
        streams.save({"vod": "8", "status": "previews", "clips": {"c1": {"state": "rendering", "pc": PC}}}, self.sdir)
        inboxreview.put("clip1", {"state": "rendering", "pc": PC}, self.rdir)

        def locked(state, d):
            raise OSError("locked by OneDrive")

        with mock.patch.object(dashboard.streams, "save", locked), mock.patch.object(dashboard.sys, "stderr") as err:
            dashboard.reconcile_rendering(self.app)
        self.assertTrue(err.write.called)
        self.assertTrue(inboxreview.get("clip1", self.rdir)["state"].startswith("preview failed"))

    def test_an_inbox_put_that_raises_does_not_stop_the_others(self):
        inboxreview.put("a", {"state": "rendering", "pc": PC}, self.rdir)
        inboxreview.put("b", {"state": "rendering", "pc": PC}, self.rdir)
        real = inboxreview.put

        def flaky(name, entry, d):
            if name == "a":
                raise OSError("locked")
            return real(name, entry, d)

        with mock.patch.object(dashboard.inboxreview, "put", flaky), mock.patch.object(dashboard.sys, "stderr"):
            dashboard.reconcile_rendering(self.app)
        self.assertTrue(inboxreview.get("b", self.rdir)["state"].startswith("preview failed"))

    def test_stop_engine_aborts_joins_and_closes_discord(self):
        calls = []
        self.app.jobs = mock.Mock(abort=lambda: calls.append("abort"), join=lambda t: calls.append("join"))
        self.app.discord = mock.Mock(stop=lambda: calls.append("discord"))
        dashboard.stop_engine(self.app)
        self.assertEqual(calls, ["abort", "join", "discord"])

    def test_stop_engine_bounds_a_stuck_discord_bot(self):
        self.app.jobs = mock.Mock()
        self.app.discord = mock.Mock(stop=lambda: time.sleep(30))
        with mock.patch.object(dashboard, "DISCORD_STOP", 0.2):
            t0 = time.time()
            dashboard.stop_engine(self.app)
        self.assertLess(time.time() - t0, 5)


class ExclusiveBind(unittest.TestCase):
    """Real sockets on an ephemeral port: Windows lets two SO_REUSEADDR servers share a port without error."""
    def plain(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.addCleanup(srv.server_close)
        return srv

    def ours(self, port=0):
        srv = dashboard.make_server(port, dashboard.App(port=port))
        self.addCleanup(srv.server_close)
        return srv

    def test_make_server_refuses_a_port_held_by_a_plain_server(self):
        held = self.plain()
        with self.assertRaises(OSError):
            self.ours(held.server_port)

    def test_a_plain_server_refuses_a_port_held_by_make_server(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        mine = self.ours()
        with self.assertRaises(OSError):
            other = ThreadingHTTPServer(("127.0.0.1", mine.server_port), BaseHTTPRequestHandler)
            other.server_close()

    def test_make_server_refuses_a_port_held_by_make_server(self):
        mine = self.ours()
        with self.assertRaises(OSError):
            self.ours(mine.server_port)

    def test_port_can_be_rebound_after_server_close(self):
        first = dashboard.make_server(0, dashboard.App(port=0))
        port = first.server_port
        first.server_close()
        self.ours(port)

    def test_serve_with_a_held_port_raises_and_does_not_reconcile(self):
        held = self.plain()
        called = []
        import socketserver   # red state must not hang: a bound server would serve forever
        with mock.patch.object(dashboard, "reconcile_rendering", lambda app: called.append(1)),                 mock.patch.object(dashboard, "watch_idle"), mock.patch.object(dashboard, "watch_auto_pick"),                 mock.patch.object(socketserver.BaseServer, "serve_forever", side_effect=RuntimeError("bound")):
            with self.assertRaises(OSError):
                dashboard.serve(port=held.server_port)
        self.assertEqual(called, [])


class EngineFlags(unittest.TestCase):
    def _serve(self, engine):
        started = []
        httpd = mock.Mock()
        with mock.patch.object(dashboard, "make_server", return_value=httpd), \
                mock.patch.object(dashboard, "reconcile_rendering"), \
                mock.patch.object(dashboard, "watch_stdin", lambda *a: started.append("stdin")), \
                mock.patch.object(dashboard, "watch_idle", lambda *a: started.append("idle")), \
                mock.patch.object(dashboard, "watch_auto_pick", lambda *a: None), \
                mock.patch.object(dashboard.signal, "signal"), \
                mock.patch.object(jobs.JobQueue, "join", lambda s, t=5: True):
            dashboard.serve(port=0, engine=engine)
            time.sleep(0.2)   # the idle watcher runs on a thread
        return started

    def test_engine_never_idles_out(self):
        got = self._serve(True)
        self.assertIn("stdin", got)
        self.assertNotIn("idle", got)

    def test_normal_serve_idles_out(self):
        self.assertIn("idle", self._serve(False))


class WatchStdin(unittest.TestCase):
    def test_no_stdin_does_not_crash(self):
        httpd = mock.Mock()
        with mock.patch.object(dashboard.sys, "stdin", None), mock.patch.object(dashboard.sys, "stderr") as err:
            t = dashboard.watch_stdin(httpd, None)
        self.assertIsNone(t)
        httpd.shutdown.assert_not_called()
        self.assertTrue(err.write.called)

    def test_readline_error_is_eof(self):
        class Broken:
            def readline(self):
                raise RuntimeError("boom")

        stopped = threading.Event()
        t = dashboard.watch_stdin(mock.Mock(shutdown=stopped.set), Broken())
        t.join(5)
        self.assertTrue(stopped.is_set())

    def test_jobs_start_while_stdin_is_watched(self):
        """Windows: a child that inherits the stdin pipe the watcher is blocked reading hangs in Python's startup
        (its lseek on fd 0 waits for the pending synchronous read). Every job froze like that (2026-12-02)."""
        engine = (
            "import subprocess, sys, time\n"
            f"sys.path.insert(0, {str(Path(dashboard.__file__).parent)!r})\n"
            "from unittest import mock\n"
            "import dashboard\n"
            "dashboard.watch_stdin(mock.Mock(), None)\n"
            "time.sleep(0.5)\n"
            "try:\n"
            "    r = subprocess.run([sys.executable, '-c', 'print(42)'], stdout=subprocess.PIPE, text=True, timeout=20)\n"
            "    print('job said', r.stdout.strip())\n"
            "except subprocess.TimeoutExpired:\n"
            "    print('job hung')\n")
        p = subprocess.Popen([sys.executable, "-B", "-c", engine], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        try:
            out = p.stdout.read()   # the pipe stays open: the watcher keeps its read pending, as in the app
        finally:
            p.stdin.close()
            p.wait(30)
        self.assertIn("job said 42", out)


class TestIsolation(unittest.TestCase):
    def _data(self, env):
        e = {k: v for k, v in os.environ.items() if k not in ("CLIPEDITOR_TEST_USE_ENV", "CLIPEDITOR_DATA")}
        e.update(env)
        code = "import sys; sys.path.insert(0, %r); import tests, os; print(os.environ['CLIPEDITOR_DATA'])" % \
               str(Path(__file__).resolve().parent.parent)
        out = subprocess.run([sys.executable, "-B", "-c", code], env=e, capture_output=True, text=True,
                             cwd=tempfile.gettempdir())
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip().splitlines()[-1]

    def test_outside_data_env_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._data({"CLIPEDITOR_DATA": tmp})
        self.assertNotEqual(Path(got).resolve(), Path(tmp).resolve())
        self.assertIn("clipeditor-test-data-", got)

    def test_use_env_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._data({"CLIPEDITOR_DATA": tmp, "CLIPEDITOR_TEST_USE_ENV": "1"})
            self.assertEqual(Path(got).resolve(), Path(tmp).resolve())
