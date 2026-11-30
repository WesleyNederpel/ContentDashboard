"""finish.export keeps the true peak at TARGET_TP after the AAC encode (quiet VOD audio overshot to +0.8 dBFS)."""
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import finish  # noqa: E402
from common import TARGET_TP  # noqa: E402

MEASURED = {"input_i": "-32.23", "input_tp": "-6.85", "input_lra": "7.00", "input_thresh": "-42.60",
            "target_offset": "1.69"}


def check(peak):
    return {"lufs": -14.0, "peak": peak, "width": 1920, "height": 1080, "fps": 30.0, "duration": 2.0}


class ExportPeak(unittest.TestCase):
    def export(self, peaks, **kw):
        """Runs export with the encode mocked; verify returns the given peaks in turn. Returns (result, commands)."""
        cmds = []
        with mock.patch.object(finish, "loudness", lambda p: dict(MEASURED)), \
                mock.patch.object(finish, "run", lambda cmd, **k: cmds.append([str(c) for c in cmd])), \
                mock.patch.object(finish, "verify", mock.Mock(side_effect=[check(p) for p in peaks])):
            return finish.export("m.mkv", "out.mp4", **kw), cmds

    @staticmethod
    def tp_of(cmd):
        return float(re.search(r"loudnorm=[^,]*?:TP=(-?[\d.]+)", cmd[cmd.index("-af") + 1]).group(1))

    def test_overshoot_encodes_again_with_lower_target(self):
        res, cmds = self.export([0.9, -1.9])
        self.assertEqual(len(cmds), 2)
        self.assertEqual(self.tp_of(cmds[0]), TARGET_TP)
        self.assertLessEqual(self.tp_of(cmds[1]), TARGET_TP - (0.9 - TARGET_TP))
        self.assertEqual(res["peak"], -1.9)

    def test_peak_within_target_encodes_once(self):
        res, cmds = self.export([-1.6])
        self.assertEqual(len(cmds), 1)
        self.assertEqual(res["peak"], -1.6)

    def test_bitrate_default_and_override(self):
        _, cmds = self.export([-2.0])
        self.assertEqual(cmds[0][cmds[0].index("-b:a") + 1], "192k")
        _, cmds = self.export([-2.0], bitrate="384k")
        self.assertEqual(cmds[0][cmds[0].index("-b:a") + 1], "384k")


if __name__ == "__main__":
    unittest.main()
