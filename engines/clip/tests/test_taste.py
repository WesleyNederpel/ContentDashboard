"""taste: the A/B pick record and its reports."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import taste  # noqa: E402


def ver(v, variant, pair, note="", **summ):
    return {"v": v, "file": f"x.v{v}.mp4", "plan": f"x.v{v}.json", "pc": "PC", "at": 1.0, "variant": variant,
            "pair": pair, "note": note, "summary": {"hook": "h", "length": 20.0, "zooms": 1, "note": note, **summ}}


def item():
    return {"pair_round": 2, "versions": [ver(1, "a", 1), ver(2, "b", 1), ver(3, "a", 2, "A note"),
                                          ver(4, "b", 2, "B note")]}


def pick(at, chosen="b", differs=("hook",), why="", video="v1", a_note="oud", b_note="statement hook"):
    return {"video": video, "stream": "1", "candidate": "c1", "game": "G", "moment": None, "round": 1,
            "chosen": chosen, "chosen_v": 2, "differs": list(differs), "also": [],
            "a": {"note": a_note}, "b": {"note": b_note}, "why": why, "at": at}


def ts(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc).timestamp()


class Taste(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_make_pick_round_and_choice(self):
        ids = {"stream": "99", "candidate": "c02", "moment": "m", "game": "GTA"}
        rec = taste.make_pick(item(), 4, {"differs": ["hook"], "also": ["music"]}, "why", "vid", ids)
        self.assertEqual((rec["round"], rec["chosen"], rec["chosen_v"]), (2, "b", 4))
        self.assertEqual((rec["differs"], rec["also"]), (["hook"], ["music"]))
        self.assertEqual((rec["a"]["note"], rec["b"]["note"]), ("A note", "B note"))
        self.assertEqual((rec["video"], rec["stream"], rec["candidate"], rec["game"], rec["moment"], rec["why"]),
                         ("vid", "99", "c02", "GTA", "m", "why"))
        self.assertIsInstance(rec["at"], float)
        self.assertEqual(taste.make_pick(item(), 3, {"differs": [], "also": []}, "", "v", {})["chosen"], "a")
        with self.assertRaises(ValueError):
            taste.make_pick(item(), 1, {"differs": [], "also": []}, "", "v", {})

    def test_make_pick_latest_retry_and_missing(self):
        it = item()
        it["versions"].append(ver(5, "b", 2, "B retry"))
        self.assertEqual(taste.make_pick(it, 5, {"differs": [], "also": []}, "", "v", {})["b"]["note"], "B retry")
        with self.assertRaises(ValueError):
            taste.make_pick(it, 4, {"differs": [], "also": []}, "", "v", {})
        lone = {"pair_round": 2, "versions": [ver(3, "a", 2)]}
        with self.assertRaises(ValueError):
            taste.make_pick(lone, 3, {"differs": [], "also": []}, "", "v", {})
        del it["versions"][-1]["summary"]
        self.assertEqual(taste.make_pick(it, 5, {"differs": [], "also": []}, "", "v", {})["b"], {})

    def test_append_and_load_roundtrip(self):
        rec = pick(1.0, why="langzamer é")
        taste.append(rec, self.dir)
        taste.append(pick(2.0), self.dir)
        self.assertEqual(taste.load(self.dir)[0], rec)
        self.assertIn("é", (self.dir / "taste.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(len(taste.load(self.dir)), 2)

    def test_load_skips_bad_lines(self):
        self.assertEqual(taste.load(self.dir), [])
        (self.dir / "taste.jsonl").write_text('{"at": 1}\nnot json\n\n[1]\n{"at": 2}\n', encoding="utf-8")
        self.assertEqual([r["at"] for r in taste.load(self.dir)], [1, 2])

    def test_daily_lines(self):
        now = ts(2026, 11, 28)
        taste.append(pick(now - 100, differs=("hook", "zooms"), why="langzamer is beter"), self.dir)
        taste.append(pick(now - 200, chosen="a", video="v2"), self.dir)
        taste.append(pick(now - 86400 * 20, chosen="a", video="old"), self.dir)
        lines = taste.daily_lines(now - 3600, now, self.dir)
        self.assertEqual(lines, ['v2  picked A (hook): "oud"',
                                 'v1  picked B (hook, zooms): "statement hook"  why: langzamer is beter',
                                 'A picked: 1 of 2 in the last 7 days'])
        self.assertEqual(taste.daily_lines(now + 1, now + 2, self.dir), [])

    def test_week_lines(self):
        for at, ch in ((ts(2026, 11, 23), "a"), (ts(2026, 11, 24), "b"), (ts(2026, 11, 25), "b"),
                       (ts(2026, 12, 1), "a"), (ts(2026, 12, 2), "a")):
            taste.append(pick(at, chosen=ch, why="w" if ch == "a" else ""), self.dir)
        lines = taste.week_lines(ts(2026, 12, 3), self.dir)
        self.assertEqual(lines[0], "Taste (your picks; you decide the rules)")
        self.assertEqual(lines[1], "hook: 5 picks, A 3 / B 2")
        self.assertEqual(lines[2], "  A over B: oud | over: statement hook  why: w")
        self.assertEqual(lines[3], "  B over A: statement hook | over: oud")
        self.assertEqual(lines[-2], "A share per week: 2026-11-23 1/3, 2026-11-30 2/2")
        self.assertEqual(lines[-1], "patterns with 3+ picks: hook")
        self.assertEqual(taste.week_lines(1.0, self.dir)[1:], [])

    def test_week_lines_lists_only_recent_picks(self):
        """Finding 5: counts and the A share over all picks; the pick lines only for the last 28 days."""
        now = ts(2026, 12, 3)
        taste.append(pick(now - 86400 * 40, chosen="a", a_note="old one"), self.dir)
        taste.append(pick(now - 86400 * 2, chosen="b", b_note="new one"), self.dir)
        lines = taste.week_lines(now, self.dir)
        self.assertEqual(lines[1], "hook: 2 picks, A 1 / B 1")
        self.assertFalse([l for l in lines if "old one" in l])
        self.assertTrue([l for l in lines if l.startswith("  B over A: new one")])
        self.assertEqual(lines[-2].count("/"), 2)   # both weeks in the A share

    def test_week_lines_empty(self):
        self.assertEqual(taste.week_lines(ts(2026, 12, 3), self.dir), [])


if __name__ == "__main__":
    unittest.main()
