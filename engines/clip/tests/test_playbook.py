"""playbook: state, the my-rule guard and `learning.py done`."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import learning  # noqa: E402
import playbook  # noqa: E402

ROOT = HERE.parent


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name) / "data"
        self.path = Path(tmp.name) / "playbook.md"
        self.snap = self.d / "learning" / "my-rules.json"

    def note(self, text):
        self.path.write_text(text, encoding="utf-8")


class Guard(Base):
    def test_week_done_refused_when_my_rule_changed(self):
        self.note("- No greeting in the first 4 s (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        self.note("- No greeting in the first 3 s (my rule, 2026-11-10)\n")
        with self.assertRaisesRegex(ValueError, "No greeting in the first 4 s"):
            playbook.mark_done("week", "2026-11-30", self.d, self.path)
        self.assertIsNone(playbook.state(self.d)["week"])

    def test_moved_line_is_fine(self):
        self.note("## A\n- Keep it (my rule, 2026-11-10)\n## B\n")
        playbook.save_snapshot(self.d, self.path)
        self.note("## A\n## B\n- Keep it (my rule, 2026-11-10)\n")
        playbook.mark_done("week", "2026-11-30", self.d, self.path)
        self.assertEqual(playbook.state(self.d)["week"], "2026-11-30")

    def test_new_my_rule_line_allowed(self):
        self.note("- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        self.note("- A (my rule, 2026-11-10)\n- B (my rule, 2026-11-28)\n")
        playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_daily_done_needs_no_snapshot(self):
        playbook.mark_done("daily", "2026-11-28", self.d, self.path)
        self.assertEqual(playbook.state(self.d)["daily"], "2026-11-28")

    def test_no_snapshot_nothing_to_check(self):
        self.note("- A (my rule, 2026-11-10)\n")
        self.assertEqual(playbook.check_my_rules(self.d, self.path), [])

    def test_deleted_line_refused(self):
        self.note("- A (my rule, 2026-11-10)\n- B (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        self.note("- B (my rule, 2026-11-10)\n")
        self.assertEqual(playbook.check_my_rules(self.d, self.path), ["- A (my rule, 2026-11-10)"])
        with self.assertRaisesRegex(ValueError, "- A"):
            playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_invalid_kind_and_date(self):
        for kind, day in (("month", "2026-11-30"), ("daily", "30-11-2026"), ("daily", "2026-13-40"), ("week", None)):
            with self.assertRaises(ValueError):
                playbook.mark_done(kind, day, self.d, self.path)
        self.assertEqual(playbook.state(self.d), {"daily": None, "week": None, "groups": {}})

    def test_week_done_saves_groups_not_snapshot(self):
        self.note("- A (my rule, 2026-11-10)\n- plain\n")
        playbook.mark_done("week", "2026-11-30", self.d, self.path, groups={"game GTA 6": 1.2})
        self.assertEqual(playbook.state(self.d)["groups"], {"game GTA 6": 1.2})
        self.assertFalse(self.snap.exists())
        self.assertIsNone(playbook.state(self.d)["daily"])

    def test_done_week_does_not_rewrite_snapshot(self):
        self.note("- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        before = self.snap.read_bytes()
        self.note("- A (my rule, 2026-11-10)\n- B (my rule, 2026-11-28)\n")
        playbook.mark_done("week", "2026-11-30", self.d, self.path, groups={"g 1": 1.0})
        self.assertEqual(self.snap.read_bytes(), before)

    def test_line_changed_after_week_snapshot_refused(self):
        self.note("- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)  # what `week` does
        self.note("- A (my rule, 2026-11-10)\n- B (my rule, 2026-11-28)\n")  # new during the week: fine
        self.note("- A edited (my rule, 2026-11-10)\n")  # the rewrite changes the week-time line
        with self.assertRaisesRegex(ValueError, r"- A \(my rule"):
            playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_duplicate_line_deleted_refused(self):
        self.note("- A (my rule, 2026-11-10)\n- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        self.note("- A (my rule, 2026-11-10)\n")
        self.assertEqual(playbook.check_my_rules(self.d, self.path), ["- A (my rule, 2026-11-10)"])
        with self.assertRaises(ValueError):
            playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_corrupt_snapshot_fails_closed(self):
        self.note("- A (my rule, 2026-11-10)\n")
        self.snap.parent.mkdir(parents=True)
        for bad in ("{not json", '{"a": 1}', "[1, 2]"):
            self.snap.write_text(bad, encoding="utf-8")
            problems = playbook.check_my_rules(self.d, self.path)
            self.assertEqual(len(problems), 1, bad)
            self.assertIn("my-rules.json unreadable", problems[0])
            with self.assertRaisesRegex(ValueError, "unreadable"):
                playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_refusal_leaves_everything_untouched(self):
        self.note("- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        playbook.mark_done("daily", "2026-11-20", self.d, self.path)
        before_snap = self.snap.read_bytes()
        before_state = playbook.state(self.d)
        self.note("- A changed (my rule, 2026-11-10)\n")
        with self.assertRaises(ValueError):
            playbook.mark_done("week", "2026-11-30", self.d, self.path, groups={"g 1": 2.0})
        self.assertEqual(self.snap.read_bytes(), before_snap)
        after = playbook.state(self.d)
        self.assertEqual(after, before_state)
        self.assertIsNone(after["week"])
        self.assertEqual(after["groups"], {})

    def test_crlf_note_matches_lf_snapshot(self):
        self.path.write_bytes(b"- A (my rule, 2026-11-10)\n- B (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        self.path.write_bytes(b"- A (my rule, 2026-11-10)\r\n- B (my rule, 2026-11-10)\r\n")
        self.assertEqual(playbook.check_my_rules(self.d, self.path), [])
        playbook.mark_done("week", "2026-11-30", self.d, self.path)

    def test_missing_note_snapshot_is_empty_list(self):
        playbook.save_snapshot(self.d, self.path)
        self.assertEqual(json.loads(self.snap.read_text(encoding="utf-8")), [])


class Cli(Base):
    def run_cli(self, *args, rules_ok=True):
        self.note("- A (my rule, 2026-11-10)\n")
        playbook.save_snapshot(self.d, self.path)
        if not rules_ok:
            self.note("- A changed (my rule, 2026-11-10)\n")
        real = playbook.mark_done
        with mock.patch.object(learning, "week_groups", return_value={"game X": 1.0}), \
                mock.patch.object(playbook, "mark_done",
                                  lambda k, day, groups=None: real(k, day, self.d, self.path, groups)):
            return learning.main(list(args))

    def test_cli_done_week(self):
        self.assertEqual(self.run_cli("done", "week", "2026-11-30"), 0)
        self.assertEqual(playbook.state(self.d)["groups"], {"game X": 1.0})

    def test_cli_done_week_refused_exit_code(self):
        self.assertEqual(self.run_cli("done", "week", "2026-11-30", rules_ok=False), 1)
        self.assertIsNone(playbook.state(self.d)["week"])

    def test_week_command_saves_snapshot_before_report(self):
        self.note("- A (my rule, 2026-11-10)\n")
        seen = {}

        def report(*a, **k):
            seen["snap_at_report"] = self.snap.exists()
            return ["report line"]
        real = playbook.save_snapshot
        with mock.patch.object(learning, "week_report", report), \
                mock.patch.object(playbook, "save_snapshot", lambda: real(self.d, self.path)):
            self.assertEqual(learning.main(["week"]), 0)
        self.assertTrue(seen["snap_at_report"])
        self.assertEqual(json.loads(self.snap.read_text(encoding="utf-8")), ["- A (my rule, 2026-11-10)"])

    def test_week_report_itself_writes_no_snapshot(self):
        with mock.patch.object(playbook, "save_snapshot") as save:
            try:
                learning.week_report(self.d, self.d / "notes")
            except Exception:
                pass
        save.assert_not_called()

    def test_cli_done_daily(self):
        self.assertEqual(self.run_cli("done", "daily", "2026-11-28"), 0)
        self.assertEqual(playbook.state(self.d)["daily"], "2026-11-28")


class References(unittest.TestCase):
    def test_no_old_references(self):
        docs = [p for p in (ROOT / "CLAUDE.md", ROOT / "notes" / "pipeline.md") if p.exists()]   # not in the engine repo
        hits = [p.name for p in list((ROOT / "scripts").glob("*.py")) + docs
                if re.search(r"moment-guide|style-guide", p.read_text(encoding="utf-8"))]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
