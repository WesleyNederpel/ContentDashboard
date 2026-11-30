"""platforms.tunnel: one video behind a temporary public cloudflared URL (Trial Reels)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import tunnel  # noqa: E402
from platforms.base import PlatformError  # noqa: E402


class FakePopen:
    made = []
    folder = None

    def __init__(self, argv, lines=(), code=0, hang=False, **kw):
        self.code, self.hang, self.waited, self.killed = code, hang, False, False
        self.argv, self.kw, self.terminated = argv, kw, False
        self.stdout = iter(lines)
        FakePopen.made.append(self)

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.waited = True
        self.folder_existed_at_wait = FakePopen.folder and FakePopen.folder.exists()
        if self.hang:
            raise subprocess.TimeoutExpired("x", timeout)
        return self.code

    def kill(self):
        self.killed = True


def factory(cloudflared_lines, code=0, hang=False):
    """popen stand-in: first call is the web server (silent), second is cloudflared."""
    def popen(argv, **kw):
        lines = cloudflared_lines if "tunnel" in argv else ()
        p = FakePopen(argv, lines, code=code, hang=hang, **kw)
        if "--directory" in argv:
            FakePopen.folder = Path(argv[argv.index("--directory") + 1])
        return p
    return popen


def ok(url):
    return True


class TunnelTests(unittest.TestCase):
    def setUp(self):
        FakePopen.made = []
        FakePopen.folder = None
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.video = Path(self.tmp.name) / "v.mp4"
        self.video.write_bytes(b"video")
        p = mock.patch.object(tunnel.common, "TEMP", Path(self.tmp.name) / "temp")
        p.start()
        self.addCleanup(p.stop)

    def serve(self, lines, check=ok, sleep=lambda s: None, **fk):
        return tunnel.serve_file(self.video, cloudflared="cf.exe", popen=factory(lines, **fk),
                                 ready_timeout=5, check=check, sleep=sleep)

    def test_url_from_cloudflared_output(self):
        lines = ["INF starting\n", "INF |  https://abc-def.trycloudflare.com  |\n"]
        with self.serve(lines) as url:
            self.assertEqual(url, "https://abc-def.trycloudflare.com/v.mp4")
        server = FakePopen.made[0].argv
        self.assertEqual(server[server.index("--bind") + 1], "127.0.0.1")
        cf = FakePopen.made[1].argv
        self.assertEqual(cf[0], "cf.exe")
        self.assertIn("--no-autoupdate", cf)

    def test_no_console_window_on_windows(self):   # the scheduled run must not flash two windows
        lines = ["INF |  https://abc-def.trycloudflare.com  |\n"]
        with mock.patch.object(tunnel, "os", mock.Mock(name="os", wraps=tunnel.os)) as fake_os:
            fake_os.name = "nt"
            with self.serve(lines):
                pass
        self.assertEqual(len(FakePopen.made), 2)
        for p in FakePopen.made:
            self.assertEqual(p.kw.get("creationflags"), getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

    def test_no_creationflags_elsewhere(self):
        lines = ["INF |  https://abc-def.trycloudflare.com  |\n"]
        with mock.patch.object(tunnel, "os", mock.Mock(name="os", wraps=tunnel.os)) as fake_os:
            fake_os.name = "posix"
            with self.serve(lines):
                pass
        self.assertTrue(all("creationflags" not in p.kw for p in FakePopen.made))

    def test_serves_only_a_copy(self):
        seen = {}
        with self.serve(["https://a-b.trycloudflare.com\n"]):
            argv = FakePopen.made[0].argv
            d = Path(argv[argv.index("--directory") + 1])
            seen["d"] = d
            self.assertEqual([f.name for f in d.iterdir()], ["v.mp4"])
            self.assertEqual((d / "v.mp4").read_bytes(), b"video")
        self.assertFalse(seen["d"].exists())
        self.assertTrue(self.video.exists())

    def test_both_processes_terminated_on_error(self):
        with self.assertRaises(RuntimeError):
            with self.serve(["https://a-b.trycloudflare.com\n"]):
                raise RuntimeError("boom")
        self.assertEqual(len(FakePopen.made), 2)
        self.assertTrue(all(p.terminated for p in FakePopen.made))

    def test_no_url_raises(self):
        with self.assertRaises(tunnel.TunnelError) as cm:
            with self.serve(["INF nothing here\n"]):
                pass
        self.assertIn("tunnel", str(cm.exception))
        self.assertTrue(all(p.terminated for p in FakePopen.made))

    def test_url_never_resolves_raises_after_20_tries(self):
        sleeps = []
        with self.assertRaises(tunnel.TunnelError) as cm:
            with self.serve(["https://a-b.trycloudflare.com\n"], check=lambda u: False,
                            sleep=sleeps.append):
                pass
        self.assertIn("tunnel", str(cm.exception))
        self.assertEqual(sleeps, [tunnel.FIRST_WAIT] + [3] * 19)
        self.assertTrue(all(p.terminated for p in FakePopen.made))

    def test_first_check_waits_for_the_address_to_exist(self):
        # a DNS lookup before Cloudflare made the address gets a "does not exist" that Windows caches for minutes,
        # so every later try failed too (2026-11-25): the first check comes only after FIRST_WAIT
        events = []
        with self.serve(["https://a-b.trycloudflare.com\n"], check=lambda u: events.append("check") or True,
                        sleep=lambda s: events.append(s)):
            pass
        self.assertGreaterEqual(tunnel.FIRST_WAIT, 10)
        self.assertEqual(events, [tunnel.FIRST_WAIT, "check"])

    def test_check_succeeds_on_later_try(self):
        results = iter([False, False, True])
        with self.serve(["https://a-b.trycloudflare.com\n"], check=lambda u: next(results)) as url:
            self.assertTrue(url.endswith("/v.mp4"))

    def test_processes_waited_before_folder_removed(self):
        with self.serve(["https://a-b.trycloudflare.com\n"]):
            pass
        for p in FakePopen.made:
            self.assertTrue(p.waited)
            self.assertTrue(p.folder_existed_at_wait)
        self.assertFalse(FakePopen.folder.exists())

    def test_hung_process_is_killed(self):
        with self.serve(["https://a-b.trycloudflare.com\n"], hang=True):
            pass
        self.assertTrue(all(p.killed for p in FakePopen.made))

    def test_process_exit_before_url_reports_exit_code(self):
        with self.assertRaises(tunnel.TunnelError) as cm:
            with self.serve(["INF bye\n"], code=7):
                pass
        msg = str(cm.exception)
        self.assertIn("tunnel process exited", msg)
        self.assertIn("7", msg)

    def test_file_name_is_url_quoted(self):
        self.video = Path(self.tmp.name) / "my clip #1.mp4"
        self.video.write_bytes(b"v")
        with self.serve(["https://a-b.trycloudflare.com\n"]) as url:
            self.assertEqual(url, "https://a-b.trycloudflare.com/my%20clip%20%231.mp4")

    def test_missing_cloudflared(self):
        with mock.patch.object(tunnel, "find_cloudflared", return_value=None):
            with self.assertRaises(tunnel.TunnelError) as cm:
                with tunnel.serve_file(self.video, popen=factory([])):
                    pass
        self.assertEqual(str(cm.exception), tunnel.TUNNEL_MISSING)
        self.assertIn(r"%USERPROFILE%\.cache\clipeditor\tools\cloudflared.exe", tunnel.TUNNEL_MISSING)
        self.assertEqual(FakePopen.made, [])

    def test_find_cloudflared_prefers_tools_folder_then_path(self):
        home = Path(self.tmp.name) / "home"
        exe = home / ".cache" / "clipeditor" / "tools" / "cloudflared.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"x")
        with mock.patch.dict(tunnel.os.environ, {"USERPROFILE": str(home)}):
            self.assertEqual(tunnel.find_cloudflared(), exe)
            exe.unlink()
            with mock.patch.object(tunnel.shutil, "which", return_value="C:/x/cloudflared"):
                self.assertEqual(tunnel.find_cloudflared(), Path("C:/x/cloudflared"))
            with mock.patch.object(tunnel.shutil, "which", return_value=None):
                self.assertIsNone(tunnel.find_cloudflared())


if __name__ == "__main__":
    unittest.main()
