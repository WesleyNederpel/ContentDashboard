"""Tests for prep.py --announce: the take/command listing and the draft announcement plan.

    python -m unittest tests.test_prep -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import prep  # noqa: E402
import takes  # noqa: E402


def words(*parts, gap=2.0):
    """Synthetic Whisper words: one per 0.3 s, `gap` seconds of silence between the utterances `parts`."""
    out, t = [], 0.0
    for part in parts:
        for word in part.split():
            out.append({"start": t, "end": t + 0.25, "word": word})
            t += 0.3
        t += gap
    return out


class StarterPlans(unittest.TestCase):
    """Clips go together only when they belong together, which only Claude can judge: one starter per clip."""

    def test_one_starter_plan_per_clip(self):
        segs = [{"src": "inbox/2026-11-01-2916666488-c12.mp4", "start": 0, "end": 160.48, "layout": "auto", "note": ""},
                {"src": "inbox/other clip.mp4", "start": 0, "end": 34.6, "layout": "auto", "note": ""}]
        plans = prep.starter_plans(segs, "nl")
        self.assertEqual(sorted(plans), ["draft-2026-11-01-2916666488-c12.json", "draft-other-clip.json"])
        p = plans["draft-2026-11-01-2916666488-c12.json"]
        self.assertEqual(p["segments"], [segs[0]])
        self.assertEqual((p["name"], p["hook"], p["language"]), ("", "", "nl"))


class VoiceListing(unittest.TestCase):
    def setUp(self):
        self.sents = takes.sentences(words("Bounty SMP.", "Bounty SMP is terug.", "Hallo allemaal.",
                                           "Dat was slecht.", "Cut.", "Doei."), "inbox/rec.mp4")
        self.lines = prep.voice_lines(self.sents, takes.group_takes(self.sents))

    def line(self, text):
        return next(line for line in self.lines if text in line)

    def test_takes_numbered_and_last_picked(self):
        self.assertIn("take 1/2", self.line("Bounty SMP."))
        self.assertNotIn("<- pick", self.line("Bounty SMP."))
        self.assertIn("take 2/2", self.line("is terug"))
        self.assertIn("<- pick", self.line("is terug"))

    def test_single_take_has_no_take_label(self):
        self.assertNotIn("take", self.line("Hallo allemaal."))

    def test_cut_group_dropped_and_command_flagged(self):
        self.assertIn("dropped (cut)", self.line("Dat was slecht."))
        self.assertIn(">> COMMAND (keyword: cut)", self.line("Cut."))

    def test_long_pause_listed(self):
        self.assertTrue(any("pause 2.0" in line for line in self.lines))

    def test_times_shown(self):
        self.assertIn("00:00.00", self.line("Bounty SMP."))


class DraftPlan(unittest.TestCase):
    def test_picks_in_recording_order_and_commands(self):
        s1 = takes.sentences(words("Bounty SMP.", "Bounty SMP is terug.", "Notitie voor de edit."), "inbox/a.mp4")
        s2 = takes.sentences(words("Hallo allemaal.", "Add this after the sentence."), "inbox/b.mp4")
        per_file = [("inbox/a.mp4", s1, takes.group_takes(s1)), ("inbox/b.mp4", s2, takes.group_takes(s2))]
        plan = prep.draft_announcement(per_file, "nl")
        self.assertEqual(plan["type"], "announcement")
        self.assertEqual([(v["src"], v["start"]) for v in plan["voice"]],
                         [("inbox/a.mp4", round(s1[1]["start"], 2)), ("inbox/b.mp4", round(s2[0]["start"], 2))])
        self.assertEqual([v["id"] for v in plan["voice"]], ["s1", "s2"])
        self.assertEqual(plan["voice"][0]["end"], round(s1[1]["end"], 2))
        self.assertIn("take 2/2", plan["voice"][0]["note"])
        self.assertEqual([c["said"] for c in plan["commands"]], ["Notitie voor de edit.", "Add this after the sentence."])
        self.assertEqual(plan["commands"][1]["src"], "inbox/b.mp4")
        for key in ("cutaways", "logos", "sfx", "tail", "big"):
            self.assertEqual(plan[key], [])


if __name__ == "__main__":
    unittest.main()
