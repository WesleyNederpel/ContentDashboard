"""dashboard launch/install: Edge app window command, Start-menu shortcut script, hourly task, --snapshot."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import estimates  # noqa: E402
import fetch  # noqa: E402
import retention  # noqa: E402
import vod  # noqa: E402
from common import CODE, ROOT, TEMP  # noqa: E402


class Install(unittest.TestCase):
    def test_app_command_uses_own_profile(self):
        cmd = dashboard.app_command(Path("C:/Edge/msedge.exe"))
        self.assertEqual(cmd[0], str(Path("C:/Edge/msedge.exe")))
        self.assertIn("--app=http://localhost:8765/", cmd)
        self.assertIn(f"--user-data-dir={TEMP.parent / 'edge'}", cmd)
        self.assertIn("--no-first-run", cmd)

    def test_shortcut_ps_quotes_paths_with_spaces(self):
        ps = dashboard.shortcut_ps(Path("C:/Start Menu/ClipEditor.lnk"), Path("C:/Py/pythonw.exe"),
                                   f'"{CODE / "scripts" / "dashboard.py"}" --app', CODE / "dashboard" / "icon.ico", ROOT)
        self.assertIn(f"CreateShortcut('{Path('C:/Start Menu/ClipEditor.lnk')}')", ps)
        self.assertIn(f"Arguments = '\"{CODE / 'scripts' / 'dashboard.py'}\" --app'", ps)
        self.assertIn(f"WorkingDirectory = '{ROOT}'", ps)
        self.assertIn(f"IconLocation = '{CODE / 'dashboard' / 'icon.ico'}'", ps)
        self.assertIn(".Save()", ps)
        quoted = dashboard.shortcut_ps(Path("C:/it's/x.lnk"), Path("p"), "", Path("i"), Path("w"))
        self.assertIn("CreateShortcut('C:\\it''s\\x.lnk')", quoted)

    def test_startup_shortcut_runs_background(self):
        self.assertEqual(dashboard.STARTUP.name, "ClipEditor background.lnk")
        self.assertEqual(dashboard.STARTUP.parent.name, "Startup")
        with mock.patch.object(dashboard.subprocess, "run") as run, \
             mock.patch.object(dashboard, "STARTUP", Path(tempfile.gettempdir()) / "ce-test" / "x.lnk"):
            dashboard.write_startup()
            ps = run.call_args[0][0][-1]
        self.assertIn("--background", ps)
        self.assertIn(".Save()", ps)

    def test_background_exits_when_running(self):
        with mock.patch.object(dashboard, "is_running", return_value=True), \
             mock.patch.object(dashboard, "serve") as serve, \
             mock.patch.object(sys, "argv", ["dashboard.py", "--background"]):
            self.assertEqual(dashboard.main(), 0)
        serve.assert_not_called()

    def test_background_serves_without_window(self):
        with mock.patch.object(dashboard, "is_running", return_value=False), \
             mock.patch.object(dashboard, "serve") as serve, \
             mock.patch.object(sys, "argv", ["dashboard.py", "--background"]):
            dashboard.main()
        serve.assert_called_once_with()

    def test_schtasks_args_hourly(self):
        args = dashboard.schtasks_args(Path("C:/Py/pythonw.exe"))
        self.assertEqual(args[:7], ["schtasks", "/Create", "/F", "/SC", "HOURLY", "/TN", "ClipEditor snapshot"])
        tr = args[args.index("/TR") + 1]
        self.assertEqual(tr, f'"{Path("C:/Py/pythonw.exe")}" "{CODE / "scripts" / "dashboard.py"}" --snapshot')

    def test_post_task_args(self):
        args = dashboard.schtasks_post_args(Path("C:/Py/pythonw.exe"))
        self.assertEqual(args[:9], ["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "15", "/TN",
                                    "ClipEditor post"])
        tr = args[args.index("/TR") + 1]
        self.assertEqual(tr, f'"{Path("C:/Py/pythonw.exe")}" "{CODE / "scripts" / "dashboard.py"}" --post')

    def test_snapshot_exit_zero_on_platform_failure(self):
        old = dashboard.refresh.refresh_all
        dashboard.refresh.refresh_all = lambda: {"tiktok": {"ok": False, "posts": 0, "error": "expired",
                                                            "reconnect": True, "at": "x"}}
        try:   # never the real VODs, data or notes/estimate-check.md
            with mock.patch.object(vod, "check", return_value=[]), \
                 mock.patch.object(dashboard.matching, "auto_link_all", return_value=[]), \
                 mock.patch.object(fetch, "resume", return_value=[]), \
                 mock.patch.object(estimates, "check", return_value=[]), \
                 mock.patch.object(estimates, "write_note"), \
                 mock.patch.object(retention, "fetch_all", return_value=[]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(dashboard.snapshot(), 0)
        finally:
            dashboard.refresh.refresh_all = old

    def _snapshot(self, check, est_check=None, write_note=None, resume=None, auto_link=None, refresh_all=None,
                  processor=True, ret=None):
        ok = {"tiktok": {"ok": True, "posts": 3}}
        buf = io.StringIO()
        with mock.patch.object(dashboard.refresh, "refresh_all", refresh_all or mock.Mock(return_value=ok)), \
             mock.patch.object(dashboard.streams, "is_processor", return_value=processor), \
             mock.patch.object(dashboard.matching, "auto_link_all", auto_link or mock.Mock(return_value=[])), \
             mock.patch.object(vod, "check", check), \
             mock.patch.object(fetch, "resume", resume or mock.Mock(return_value=[])), \
             mock.patch.object(estimates, "check", est_check or mock.Mock(return_value=[])), \
             mock.patch.object(estimates, "write_note", write_note or mock.Mock()), \
             mock.patch.object(retention, "fetch_all", ret or mock.Mock(return_value=[])), \
             contextlib.redirect_stdout(buf):
            code = dashboard.snapshot()
        return code, buf.getvalue()

    def test_snapshot_auto_links_after_refresh(self):
        calls = mock.Mock()
        calls.refresh.return_value = {"tiktok": {"ok": True, "posts": 3}}
        calls.auto.return_value = [("2026-11-22-waar-is-mijn-quad", "tiktok", "1")]
        code, out = self._snapshot(mock.Mock(return_value=[]), auto_link=calls.auto, refresh_all=calls.refresh)
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in calls.mock_calls], ["refresh", "auto"])
        self.assertIn("auto-link: 2026-11-22-waar-is-mijn-quad <- tiktok 1", out)

    def test_snapshot_auto_links_only_on_processor_pc(self):
        auto = mock.Mock(return_value=[])
        code, out = self._snapshot(mock.Mock(return_value=[]), auto_link=auto, processor=False)
        self.assertEqual(code, 0)
        auto.assert_not_called()

    def test_snapshot_survives_auto_link_error(self):
        resume, write = mock.Mock(return_value=[]), mock.Mock()
        check = mock.Mock(return_value=[])
        code, out = self._snapshot(check, mock.Mock(return_value=[]), write, resume=resume,
                                   auto_link=mock.Mock(side_effect=RuntimeError("note exploded")))
        self.assertEqual(code, 0)
        self.assertIn("auto-link: note exploded", out)
        check.assert_called_once_with()
        resume.assert_called_once_with()
        write.assert_called_once_with([])

    def test_snapshot_fetches_retention_on_processor_only(self):
        ret = mock.Mock(return_value=["v1", "v2"])
        code, out = self._snapshot(mock.Mock(return_value=[]), ret=ret)
        self.assertEqual(code, 0)
        self.assertIn("retention: 2 video(s)", out)
        ret.reset_mock()
        self._snapshot(mock.Mock(return_value=[]), ret=ret, processor=False)
        ret.assert_not_called()

    def test_snapshot_survives_retention_error(self):
        check = mock.Mock(return_value=[])
        code, out = self._snapshot(check, ret=mock.Mock(side_effect=RuntimeError("google exploded")))
        self.assertEqual(code, 0)
        self.assertIn("retention: google exploded", out)
        check.assert_called_once_with()

    def test_snapshot_survives_vod_error(self):
        code, out = self._snapshot(mock.Mock(side_effect=RuntimeError("helix exploded")))
        self.assertEqual(code, 0)
        self.assertIn("vod: helix exploded", out)
        self.assertIn("tiktok", out)   # the stats refresh still reported

    def test_snapshot_reports_started_vods(self):
        check = mock.Mock(return_value=["2001", "2003"])
        code, out = self._snapshot(check)
        self.assertEqual(code, 0)
        check.assert_called_once_with()
        self.assertIn("vod: started 2001, 2003", out)

    def test_snapshot_quiet_when_nothing_started(self):
        code, out = self._snapshot(mock.Mock(return_value=[]))
        self.assertEqual(code, 0)
        self.assertNotIn("vod", out)

    def test_snapshot_resumes_fetch(self):
        resume = mock.Mock(return_value=["2001"])
        code, out = self._snapshot(mock.Mock(return_value=[]), resume=resume)
        self.assertEqual(code, 0)
        resume.assert_called_once_with()
        self.assertIn("fetch: started 2001", out)

    def test_snapshot_survives_fetch_error(self):
        write = mock.Mock()
        code, out = self._snapshot(mock.Mock(return_value=["2002"]), mock.Mock(return_value=[]), write,
                                   resume=mock.Mock(side_effect=RuntimeError("fetch exploded")))
        self.assertEqual(code, 0)
        self.assertIn("fetch: fetch exploded", out)
        self.assertIn("vod: started 2002", out)
        write.assert_called_once_with([])   # the estimate block after it still ran

    def test_snapshot_writes_the_estimate_note(self):
        results = [{"video": "v"}]
        write = mock.Mock()
        code, out = self._snapshot(mock.Mock(return_value=[]), mock.Mock(return_value=results), write)
        self.assertEqual(code, 0)
        write.assert_called_once_with(results)
        self.assertNotIn("estimates", out)

    def test_snapshot_survives_estimate_error(self):
        code, out = self._snapshot(mock.Mock(return_value=["2001"]),
                                   mock.Mock(side_effect=RuntimeError("estimates exploded")))
        self.assertEqual(code, 0)
        self.assertIn("estimates: estimates exploded", out)
        self.assertIn("vod: started 2001", out)   # the VOD block before it still reported

    def test_snapshot_estimates_run_after_a_vod_error(self):
        write = mock.Mock()
        code, out = self._snapshot(mock.Mock(side_effect=RuntimeError("helix exploded")),
                                   mock.Mock(return_value=[]), write)
        self.assertEqual(code, 0)
        self.assertIn("vod: helix exploded", out)
        write.assert_called_once_with([])


if __name__ == "__main__":
    unittest.main()
