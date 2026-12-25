"""Publishing and production automation run on the home PC only (common.require_home). Offline: temp data, fake
uploaders, no real HTTP, Task Scheduler or login."""
import json
import os
import site
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import common  # noqa: E402
import dashboard  # noqa: E402
import postqueue  # noqa: E402
import streams  # noqa: E402
import trials  # noqa: E402
import watch  # noqa: E402
from platforms import instagram_upload, tiktok_upload, youtube_upload  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
NOT_HOME = {"laptop": '{"role": "laptop"}', "missing": None, "empty": "", "malformed": "{role: home",
            "not an object": '["home"]', "no role": "{}", "wrong case": '{"role": "Home"}', "null": '{"role": null}',
            "a directory": NotImplemented}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.machine = self.d / "machine.json"
        patch = mock.patch.object(common, "MACHINE_FILE", self.machine)
        patch.start()
        self.addCleanup(patch.stop)
        (self.d / "output").mkdir()
        (self.d / "output" / "v.mp4").write_bytes(b"video")
        self.data = self.d / "data"
        self.data.mkdir()

    def role(self, text):
        if self.machine.is_dir():
            self.machine.rmdir()
        self.machine.unlink(missing_ok=True)
        if text is NotImplemented:
            self.machine.mkdir()
        elif text is not None:
            self.machine.write_text(text, encoding="utf-8")


class Rule(Base):
    def test_only_home_is_allowed(self):
        self.role('{"role": "home"}')
        self.assertEqual(common.production_allowed(), (True, ""))
        common.require_home("x")
        for case, text in NOT_HOME.items():
            with self.subTest(case):
                self.role(text)
                self.assertFalse(common.production_allowed()[0])
                self.assertRaises(common.NotHomePC, common.require_home, "x")

    def test_processor_setting_only_narrows(self):
        with mock.patch.object(streams, "settings", return_value={"processor": streams.this_pc()}):
            self.role('{"role": "home"}')
            self.assertTrue(streams.is_processor())
            self.role('{"role": "laptop"}')   # this PC is named, but it is not the home PC
            self.assertFalse(streams.is_processor())
        with mock.patch.object(streams, "settings", return_value={"processor": "OTHER-PC"}):
            self.role('{"role": "home"}')
            self.assertFalse(streams.is_processor())


class Refused(Base):
    def refused(self, call):
        for case, text in NOT_HOME.items():
            with self.subTest(case):
                self.role(text)
                self.assertRaises(common.NotHomePC, call)

    def test_post_now_changes_nothing(self):
        up = mock.Mock()
        self.refused(lambda: postqueue.post_now("v", data_dir=self.data, root=self.d, uploaders={"youtube": up}))
        self.assertEqual(list(self.data.iterdir()), [])   # not even queued
        up.assert_not_called()

    def test_test_upload(self):
        up = mock.Mock()
        self.refused(lambda: postqueue.test_upload("youtube", self.d / "output" / "v.mp4",
                                                   uploaders={"youtube": up}))
        up.assert_not_called()

    def test_queue_runs_even_when_named_processor(self):
        self.refused(lambda: postqueue.send_due(self.data, is_processor=lambda: True, root=self.d))
        self.refused(lambda: postqueue.run(self.data, is_processor=lambda: True))
        self.refused(lambda: trials.run(streams_dir=self.data, data_dir=self.data, upload=mock.Mock()))
        self.assertEqual(list(self.data.iterdir()), [])

    def test_platform_calls_make_no_request(self):
        http, raw, serve = mock.Mock(), mock.Mock(), mock.Mock()
        v = self.d / "output" / "v.mp4"
        self.refused(lambda: youtube_upload.upload({}, v, "t", "d", [], raw=raw, http=http))
        self.refused(lambda: tiktok_upload.upload({}, v, http=http, raw=raw))
        for trial in (False, True):
            self.refused(lambda: instagram_upload.upload({}, v, "c", trial=trial, raw=raw, http=http, serve=serve))
        for m in (http, raw, serve):
            m.assert_not_called()

    def test_watcher_browser_file_and_install(self):
        self.refused(lambda: postqueue.browser_file("v", root=self.d, temp=self.d / "t"))
        with mock.patch.object(watch, "Watcher") as watcher:
            self.refused(watch.main)
        watcher.assert_not_called()
        with mock.patch.object(dashboard.subprocess, "run") as run:
            self.refused(dashboard.install)
        run.assert_not_called()

    def test_a_running_process_follows_a_role_change(self):
        up = mock.Mock(return_value={"id": "1", "url": "u"})
        send = lambda: postqueue.test_upload("youtube", self.d / "output" / "v.mp4", uploaders={"youtube": up})
        self.role('{"role": "home"}')
        send()
        self.role('{"role": "laptop"}')
        self.assertRaises(common.NotHomePC, send)
        self.assertEqual(up.call_count, 1)


class LaptopStillWorks(Base):
    def test_queue_editing_is_allowed(self):
        self.role('{"role": "laptop"}')
        postqueue.add("v", {"caption": "c", "game": "GTA V"}, self.data)
        postqueue.edit("v", {"title": "new"}, self.data)
        self.assertEqual(postqueue.load(self.data)["entries"][0]["title"], "new")

    def test_the_processor_switch_cannot_be_turned_on(self):
        self.role('{"role": "laptop"}')
        handler = mock.Mock()
        handler.body_json.return_value = {"processor": True}
        with mock.patch.object(streams, "save_settings") as save:
            dashboard.StreamRoutes.api_stream_settings(handler)
        save.assert_not_called()
        handler.send_error_json.assert_called_once_with(409, "Only the home PC can be the processor.")


class Install(Base):
    def install(self, task_xml):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, task_xml if "/Query" in cmd else b"", b"")

        self.role('{"role": "home"}')
        with mock.patch.object(dashboard.subprocess, "run", run), mock.patch.object(dashboard, "make_ico"), \
             mock.patch.object(dashboard, "placeholder_icon"), \
             mock.patch.object(dashboard, "SHORTCUT", self.d / "s" / "x.lnk"), mock.patch("builtins.print"):
            dashboard.install()
        return [c for c in calls if "/Create" in c]

    def test_guarded_tasks_are_kept(self):
        for encoding in ("utf-8", "utf-16-le"):
            self.assertEqual(self.install(r"<Arguments>C:\x\guard.js --role home</Arguments>".encode(encoding)), [])

    def test_missing_or_unguarded_tasks_are_created(self):
        self.assertEqual(len(self.install(b"<Arguments>dashboard.py --post</Arguments>")), 2)


class CommandLine(Base):
    """The real entry points, in a subprocess whose user profile says "laptop"."""

    def test_exit_3(self):
        (self.d / ".claude").mkdir()
        (self.d / ".claude" / "machine.json").write_text('{"role": "laptop"}', encoding="utf-8")
        env = {**os.environ, "USERPROFILE": str(self.d), "HOME": str(self.d), "APPDATA": str(self.d),
               "LOCALAPPDATA": str(self.d), "CLIPEDITOR_DATA": str(self.d),
               "PYTHONUSERBASE": site.getuserbase()}   # the fake profile must not hide installed packages
        video = str(self.d / "output" / "v.mp4")
        for args in (["postqueue.py", "post-now", "v"], ["postqueue.py", "test-upload", "youtube", video],
                     ["postqueue.py", "run"], ["postqueue.py", "browser-file", "v"], ["dashboard.py", "--post"],
                     ["watch.py"]):
            with self.subTest(" ".join(args[:2])):
                r = subprocess.run([sys.executable, "-B", str(SCRIPTS / args[0]), *args[1:]], env=env,
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn("home PC only", r.stderr)
        self.assertFalse((self.d / "data" / "queue.json").exists())


if __name__ == "__main__":
    unittest.main()
