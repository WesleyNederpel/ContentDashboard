"""common.run and the dashboard's thumbnail: captured helper runs (ffprobe, thumbnails) never open a console window.

The dashboard runs under pythonw.exe (no console), so every console child it starts without CREATE_NO_WINDOW
flashes a terminal window: the Pipeline tab probes every inbox file.
"""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import common  # noqa: E402
import dashboard  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ok(*a, **k):
    return subprocess.CompletedProcess(a[0] if a else k.get("args"), 0, "", "")


class RunNoWindow(unittest.TestCase):
    def test_captured_run_hides_the_console(self):
        with mock.patch.object(common.subprocess, "run", side_effect=ok) as run:
            common.run(["ffprobe", "x"], capture=True)
        self.assertEqual(run.call_args.kwargs.get("creationflags"), NO_WINDOW)

    def test_uncaptured_run_keeps_the_terminal(self):
        # render/ffmpeg progress printed into the user's terminal: the child must inherit that console
        with mock.patch.object(common.subprocess, "run", side_effect=ok) as run:
            common.run(["ffmpeg", "x"])
        self.assertEqual(run.call_args.kwargs.get("creationflags", 0), 0)


class ThumbnailNoWindow(unittest.TestCase):
    def test_thumbnail_hides_the_console(self):
        src = mock.MagicMock()
        src.exists.return_value = True
        src.stat.return_value.st_mtime = 1
        out = mock.MagicMock()
        out.exists.return_value = False
        with mock.patch.object(dashboard, "ROOT", mock.MagicMock(__truediv__=lambda s, o: src)), \
                mock.patch.object(dashboard, "temp_dir", return_value=mock.MagicMock(__truediv__=lambda s, o: out)), \
                mock.patch.object(dashboard.subprocess, "run", side_effect=ok) as run, \
                mock.patch.object(dashboard.os, "replace"):
            dashboard.thumbnail({"name": "v", "output": "output/v.mp4"})
        self.assertEqual(run.call_args.kwargs.get("creationflags"), NO_WINDOW)


if __name__ == "__main__":
    unittest.main()
