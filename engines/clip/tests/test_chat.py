"""Chat signal (project 2, 2026-11-27): chat replay download, parsing, the chat curve and the sheet line."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import common  # noqa: E402
import moments  # noqa: E402
import streams  # noqa: E402
import vod  # noqa: E402
import vodsignals  # noqa: E402

SAMPLE = HERE / "fixtures" / "twitch" / "chat_sample.json"


def comment(offset, body, login="kijker"):
    return {"content_offset_seconds": offset, "commenter": {"name": login, "display_name": login},
            "message": {"body": body}}


def write_chat(path, comments):
    Path(path).write_text(json.dumps({"comments": comments}), encoding="utf-8")


class FindTool(unittest.TestCase):
    def test_prefers_tools_dir_then_path(self):
        with tempfile.TemporaryDirectory() as d:
            tools = Path(d)
            with mock.patch.object(common, "TOOLS", tools), \
                    mock.patch.object(common.shutil, "which", return_value=None):
                self.assertIsNone(common.find_chat_tool())
            with mock.patch.object(common, "TOOLS", tools), \
                    mock.patch.object(common.shutil, "which", return_value=r"C:\bin\TwitchDownloaderCLI.exe"):
                self.assertEqual(common.find_chat_tool(), Path(r"C:\bin\TwitchDownloaderCLI.exe"))
            (tools / "TwitchDownloaderCLI.exe").write_bytes(b"")
            with mock.patch.object(common, "TOOLS", tools), \
                    mock.patch.object(common.shutil, "which", return_value=r"C:\bin\TwitchDownloaderCLI.exe"):
                self.assertEqual(common.find_chat_tool(), tools / "TwitchDownloaderCLI.exe")


class Parse(unittest.TestCase):
    def test_parse_sample_drops_bots_and_sub_notices(self):
        got = vod.parse_chat(SAMPLE)
        raw = json.loads(SAMPLE.read_text(encoding="utf-8"))["comments"]
        self.assertLess(len(got), len(raw))
        self.assertEqual(got[0], (669.0, "hallo allemaal"))
        self.assertEqual(got, sorted(got, key=lambda m: m[0]))
        self.assertFalse(any("subscribed at Tier" in t for _, t in got))
        bots = {c["message"]["body"] for c in raw if c["commenter"]["name"] in vod.CHAT_BOTS}
        self.assertTrue(bots)
        self.assertFalse(bots & {t for _, t in got})

    def test_parse_unicode_and_emotes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "chat.json"
            write_chat(p, [comment(12, "KEKW 😂 ëën"), comment(3, "hoi"), {"content_offset_seconds": 5}])
            self.assertEqual(vod.parse_chat(p), [(3.0, "hoi"), (12.0, "KEKW 😂 ëën")])

    def test_load_chat_needs_ok_marker(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            write_chat(work / "chat.json", [comment(1, "hoi")])
            self.assertIsNone(vod.load_chat(work))
            (work / "chat.done").write_text("none", encoding="utf-8")
            self.assertIsNone(vod.load_chat(work))
            (work / "chat.done").write_text("ok", encoding="utf-8")
            self.assertEqual(vod.load_chat(work), [(1.0, "hoi")])
            (work / "chat.json").write_text("{kapot", encoding="utf-8")
            self.assertIsNone(vod.load_chat(work))


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, code=0):
        def run(args, **kw):
            args = [str(a) for a in args]
            self.calls.append(args)
            if code == 0:
                write_chat(args[args.index("-o") + 1], [comment(1, "hoi")])
            return subprocess.CompletedProcess(args, code, stdout="", stderr="boom\n")
        return run

    def test_missing_tool_writes_no_marker(self):
        with mock.patch.object(vod, "find_chat_tool", return_value=None):
            self.assertIsNone(vod.download_chat("2001", self.dir, run=self.fake()))
        self.assertEqual(self.calls, [])
        self.assertFalse((self.dir / "chat.done").exists())   # tried again once the tool is installed

    def test_success_and_resume(self):
        with mock.patch.object(vod, "find_chat_tool", return_value=Path("TDCLI.exe")):
            got = vod.download_chat("2001", self.dir, run=self.fake())
            self.assertEqual(got, self.dir / "chat.json")
            self.assertEqual((self.dir / "chat.done").read_text(encoding="utf-8"), "ok")
            cmd = self.calls[0]
            self.assertEqual(cmd[:4], ["TDCLI.exe", "chatdownload", "--id", "2001"])
            self.assertIn("--collision", cmd)
            self.assertEqual(vod.download_chat("2001", self.dir, run=self.fake()), self.dir / "chat.json")
        self.assertEqual(len(self.calls), 1)   # resume: not downloaded again

    def test_failure_is_none_and_not_retried(self):
        with mock.patch.object(vod, "find_chat_tool", return_value=Path("TDCLI.exe")):
            self.assertIsNone(vod.download_chat("2001", self.dir, run=self.fake(code=1)))
            self.assertEqual((self.dir / "chat.done").read_text(encoding="utf-8"), "none")
            self.assertIsNone(vod.download_chat("2001", self.dir, run=self.fake()))
        self.assertEqual(len(self.calls), 1)

    def test_tool_that_cannot_start_is_none(self):
        def broken(args, **kw):
            raise OSError("not a valid Win32 application")
        with mock.patch.object(vod, "find_chat_tool", return_value=Path("TDCLI.exe")):
            self.assertIsNone(vod.download_chat("2001", self.dir, run=broken))
        self.assertEqual((self.dir / "chat.done").read_text(encoding="utf-8"), "none")


class Series(unittest.TestCase):
    def test_delay_shifts_back(self):
        s = vodsignals.chat_series([(50.0, "hoi")], 100)
        self.assertEqual(len(s), 100)
        self.assertEqual(s[50 - vodsignals.CHAT_DELAY], 1)   # counted where the stream was, 7 s earlier
        self.assertEqual(s[50], 0)                            # not where chat typed it
        self.assertEqual(s.sum(), vodsignals.CHAT_WINDOW)     # a 10 s rolling sum of one message

    def test_reactions_weigh_more(self):
        plain = vodsignals.chat_series([(50.0, "hoi")], 100).max()
        for text in ("KEKW", "kekw kekw", "!clip", "LUL", "???", "hahaha", "OMEGALUL dit"):
            with self.subTest(text=text):
                self.assertEqual(vodsignals.chat_series([(50.0, text)], 100).max(),
                                 plain + vodsignals.REACTION_BONUS)
        self.assertEqual(vodsignals.chat_series([(50.0, "?")], 100).max(), plain)

    def test_out_of_range_and_empty(self):
        self.assertEqual(vodsignals.chat_series([(2.0, "hoi"), (500.0, "KEKW")], 100).tolist(),
                         vodsignals.chat_series([(7.0, "hoi")], 100).tolist())   # 2 - 7 < 0: bin 0; 500: dropped
        self.assertEqual(vodsignals.chat_series([], 100).tolist(), [0.0] * 100)
        self.assertEqual(len(vodsignals.chat_series([(1.0, "x")], 0)), 0)

    def test_burst_makes_a_peak_with_chat_weight(self):
        msgs = [(float(t), "hoi") for t in range(0, 600, 30)]            # a quiet baseline
        msgs += [(307.0 + i * 0.2, "KEKW") for i in range(15)]            # a burst at 307 s -> stream time 300
        series = {"chat": vodsignals.chat_series(msgs, 600)}
        score = vodsignals.combine(series, streams.settings(Path(tempfile.mkdtemp()))["weights"])
        peaks = vodsignals.find_peaks(score)
        self.assertTrue(any(abs(p - 302) <= 6 for p in peaks), peaks)

    def test_default_weight(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(streams.settings(Path(d))["weights"]["chat"], 1.5)


class Summary(unittest.TestCase):
    def test_none(self):
        self.assertEqual(moments.chat_summary(None, 0, 60, 3600), "no chat")

    def test_busiest_window_and_quotes(self):
        msgs = [(float(t), "hoi") for t in range(0, 3600, 60)]
        msgs += [(117.0, "KEKW"), (118.0, "nee man"), (119.0, "!clip"), (120.0, "KEKW")]
        text = moments.chat_summary(msgs, 100, 140, 3600)
        self.assertTrue(text.startswith("chat:"), text)
        self.assertIn("busiest 10 s at +0:10", text)   # 117 - 7 = 110 -> 10 s after the start
        self.assertIn("KEKW", text)
        self.assertIn("!clip", text)
        self.assertIn("stream average", text)
        self.assertLessEqual(len(text), moments.CHAT_LINE_CAP)

    def test_quiet_span(self):
        msgs = [(3000.0, "hoi")]
        self.assertEqual(moments.chat_summary(msgs, 100, 140, 3600), "chat: quiet (0 messages)")


if __name__ == "__main__":
    unittest.main()
