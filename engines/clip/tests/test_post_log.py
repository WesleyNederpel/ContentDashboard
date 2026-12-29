"""The scheduled posting run keeps a log: under pythonw its printed lines go nowhere."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import postqueue  # noqa: E402


class PostLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "temp" / "post.log"
        patch = mock.patch.object(dashboard, "POST_LOG", self.log)
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, **run):
        with mock.patch.object(postqueue, "run", **run), mock.patch.object(sys, "argv", ["dashboard.py", "--post"]):
            return dashboard.main()

    def test_keeps_why_a_post_waits(self):
        self.post(return_value=["post: clip instagram waits: The tunnel address never became reachable"])
        self.assertRegex(self.log.read_text(encoding="utf-8"),
                         r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d post: clip instagram waits: The tunnel address")

    def test_works_without_a_console(self):
        with mock.patch.object(sys, "stdout", None):
            self.assertEqual(self.post(return_value=["post: clip instagram live"]), 0)
        self.assertIn("instagram live", self.log.read_text(encoding="utf-8"))

    def test_a_quiet_run_writes_nothing(self):
        self.post(return_value=[])
        self.assertFalse(self.log.exists())

    def test_keeps_a_crash_and_still_raises_it(self):
        with self.assertRaises(RuntimeError):
            self.post(side_effect=RuntimeError("boom"))
        self.assertIn("RuntimeError: boom", self.log.read_text(encoding="utf-8"))

    def test_the_log_is_capped(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text("x" * (dashboard.POST_LOG_MAX + 1), encoding="utf-8")
        self.post(return_value=["post: new"])
        self.assertLess(self.log.stat().st_size, 200)
        self.assertTrue(self.log.with_name("post.log.1").is_file())


if __name__ == "__main__":
    unittest.main()
