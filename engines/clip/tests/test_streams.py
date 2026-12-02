"""streams: per-VOD state (data/streams/<vod>.json) and settings (data/streams/settings.json)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import common  # noqa: E402
import streams  # noqa: E402

VIDEO = {"id": "2311223344", "title": "Diamonds… #dead — ë", "created_at": "2026-11-03T19:02:11Z",
         "duration": 14400, "url": "https://www.twitch.tv/videos/2311223344"}


class Streams(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_state_from_video(self):
        s = streams.new_state(VIDEO)
        self.assertEqual(s, {
            "vod": "2311223344", "title": "Diamonds… #dead — ë", "date": "2026-11-03",
            "created_at": "2026-11-03T19:02:11Z", "duration": 14400,
            "url": "https://www.twitch.tv/videos/2311223344", "status": "new",
            "warnings": [], "candidates": [], "curve": []})
        self.assertEqual(streams.STATUSES, ("new", "downloading", "transcribing", "signals", "candidates",
                                           "moments", "picked", "fetching", "editing", "previews", "done"))
        self.assertEqual(streams.PAST_PICKED, ("fetching", "editing", "previews", "done"))

    def test_save_load_roundtrip_unicode(self):
        s = streams.new_state(VIDEO)
        streams.save(s, self.dir)
        self.assertEqual(streams.load("2311223344", self.dir), s)
        raw = (self.dir / "2311223344.json").read_text(encoding="utf-8")
        self.assertIn("Diamonds… #dead — ë", raw)  # ensure_ascii=False
        self.assertEqual(list(self.dir.glob("*.tmp")), [])  # atomic write leaves no temp file

    def test_load_missing_is_none(self):
        self.assertIsNone(streams.load("nope", self.dir))

    def test_all_streams_newest_first_skips_settings(self):
        for vod, created in (("1", "2026-10-01T10:00:00Z"), ("3", "2026-11-03T10:00:00Z"),
                             ("2", "2026-10-15T10:00:00Z")):
            streams.save(streams.new_state({**VIDEO, "id": vod, "created_at": created}), self.dir)
        streams.save_settings({"processor": "X"}, self.dir)
        self.assertEqual([s["vod"] for s in streams.all_streams(self.dir)], ["3", "2", "1"])

    def test_all_streams_empty_or_missing_dir(self):
        self.assertEqual(streams.all_streams(self.dir / "absent"), [])

    def test_settings_defaults_and_merge(self):
        self.assertEqual(streams.settings(self.dir), {
            "processor": "", "streamer": "", "since": "", "max_span": 300, "max_candidates": 40,
            "model": "large-v3-turbo", "weights": {"clips": 3.0, "chat": 1.5, "audio": 1.0, "words": 1.0}})
        out = streams.save_settings({"processor": "X"}, self.dir)
        self.assertEqual(out["processor"], "X")
        self.assertEqual(out["max_span"], 300)
        again = streams.settings(self.dir)
        self.assertEqual(again, out)
        self.assertEqual(again["weights"]["clips"], 3.0)
        streams.save_settings({"max_span": 200}, self.dir)
        self.assertEqual(streams.settings(self.dir)["processor"], "X")  # earlier value kept

    def test_settings_ignore_old_cap_keep_chat_weight(self):
        (self.dir / "settings.json").write_text(json.dumps(
            {"do_it_all_cap": 5, "weights": {"chat": 9, "audio": 2.0}}), encoding="utf-8")
        out = streams.settings(self.dir)
        self.assertNotIn("do_it_all_cap", out)
        self.assertEqual(out["weights"], {"clips": 3.0, "chat": 9, "audio": 2.0, "words": 1.0})

    def test_settings_survive_corrupt_file(self):
        (self.dir / "settings.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(streams.settings(self.dir)["max_candidates"], 40)

    def test_is_processor_case_insensitive(self):
        streams.save_settings({"processor": "LAPTOP"}, self.dir)
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "laptop"}):
            self.assertEqual(streams.this_pc(), "LAPTOP")
            self.assertTrue(streams.is_processor(self.dir))
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "HOMEPC"}):
            self.assertFalse(streams.is_processor(self.dir))

    def test_is_processor_false_when_unset(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": ""}):
            self.assertFalse(streams.is_processor(self.dir))  # "" == "" must not count

    def test_since_set_when_processor_becomes_this_pc(self):
        """Review Focus 2: 'since' is the moment this PC became the processor (UTC, Twitch's created_at format)."""
        clock = [1_793_995_200.0]    # 2026-11-06T20:00:00Z
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "laptop"}):
            self.assertEqual(streams.settings(self.dir)["since"], "")
            out = streams.save_settings({"processor": "LAPTOP"}, self.dir, now=lambda: clock[0])
            self.assertEqual(out["since"], "2026-11-06T20:00:00Z")
            self.assertEqual(streams.settings(self.dir)["since"], "2026-11-06T20:00:00Z")
            # saving again (other values, or the same processor in another case) keeps the moment
            clock[0] += 3600
            streams.save_settings({"max_span": 200}, self.dir, now=lambda: clock[0])
            streams.save_settings({"processor": "Laptop"}, self.dir, now=lambda: clock[0])
            self.assertEqual(streams.settings(self.dir)["since"], "2026-11-06T20:00:00Z")
            # switched to another PC: kept; switched back: a new moment
            streams.save_settings({"processor": "HOMEPC"}, self.dir, now=lambda: clock[0])
            self.assertEqual(streams.settings(self.dir)["since"], "2026-11-06T20:00:00Z")
            clock[0] += 3600
            out = streams.save_settings({"processor": "LAPTOP"}, self.dir, now=lambda: clock[0])
            self.assertEqual(out["since"], "2026-11-06T22:00:00Z")

    def test_since_untouched_for_another_pc_or_empty(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            self.assertEqual(streams.save_settings({"processor": "HOMEPC"}, self.dir)["since"], "")
            self.assertEqual(streams.save_settings({"processor": ""}, self.dir)["since"], "")
        with mock.patch.dict(os.environ, {"COMPUTERNAME": ""}):   # an unknown PC name never matches ""
            self.assertEqual(streams.save_settings({"processor": ""}, self.dir)["since"], "")

    def test_since_given_explicitly_is_kept(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            out = streams.save_settings({"processor": "LAPTOP", "since": "2026-01-01T00:00:00Z"}, self.dir)
        self.assertEqual(out["since"], "2026-01-01T00:00:00Z")

    def test_set_status_keeps_warnings_unique(self):
        s = streams.new_state(VIDEO)
        streams.set_status(s, "downloading", self.dir)
        self.assertEqual(s["status"], "downloading")
        streams.set_status(s, "transcribing", self.dir, warning="no chat")
        streams.set_status(s, "signals", self.dir, warning="no chat")
        streams.set_status(s, "candidates", self.dir, warning="muted stretch")
        saved = streams.load("2311223344", self.dir)
        self.assertEqual(saved["status"], "candidates")
        self.assertEqual(saved["warnings"], ["no chat", "muted stretch"])

    def test_work_dir_is_under_temp_streams(self):
        with mock.patch.object(streams, "temp_dir", return_value=Path("X")) as td:
            self.assertEqual(streams.work_dir("123"), Path("X"))
            td.assert_called_once_with("streams", "123")


class Tools(unittest.TestCase):
    """common.TOOLS: the folder for downloaded helper tools."""

    def test_chat_tool_lookup_exists(self):
        self.assertTrue(callable(common.find_chat_tool))   # chat is back since 2026-11-27 (tests in test_chat)

    def test_tools_dir_is_under_user_cache(self):
        self.assertEqual(common.TOOLS, Path.home() / ".cache" / "clipeditor" / "tools")


if __name__ == "__main__":
    unittest.main()
