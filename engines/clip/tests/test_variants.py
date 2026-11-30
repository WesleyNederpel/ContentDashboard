"""variants.py: compare two edit plans (A and B of one clip) and check the pair."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import variants  # noqa: E402


def plan(**over):
    p = {"name": "x", "variant": "a", "hook": "Wat?", "post": {"game": "Among Us"},
         "segments": [{"src": "inbox/a.mp4", "start": 1.0, "end": 5.0,
                       "zoom": [{"at": 2.0, "dur": 1.0, "amount": 0.15}]}],
         "sfx": [{"file": "sfx/pop.mp3", "at": 3.0}]}
    p.update(over)
    return p


def b_plan(seg=None, **over):
    p = plan(variant="b", **over)
    if seg:
        p["segments"][0].update(seg)
    return p


class Variants(unittest.TestCase):
    def test_base_name(self):
        self.assertEqual(variants.base_name("x.b.json"), "x")
        self.assertEqual(variants.base_name("x.json"), "x")
        self.assertEqual(variants.base_name("a.b.c.json"), "a.b.c")

    def test_hook_only(self):
        self.assertEqual(variants.differs(plan(), b_plan(hook="Nee!")), {"differs": ["hook"], "also": []})
        self.assertEqual(variants.differs(plan(), b_plan(hook_dur=2.0))["differs"], ["hook"])

    def test_cuts_and_zooms(self):
        zooms = [{"at": 2.0, "dur": 1.0, "amount": 0.15}, {"at": 3.0, "dur": 1.0, "amount": 0.2}]
        r = variants.differs(plan(), b_plan(seg={"end": 6.0, "zoom": zooms}))
        self.assertEqual(r["differs"], ["cuts", "zooms"])
        self.assertEqual(variants.differs(plan(), b_plan(seg={"tease": True}))["differs"], ["cuts"])

    def test_sfx_time_is_not_a_difference(self):
        a = plan()
        self.assertEqual(variants.differs(a, b_plan(sfx=[{"file": "sfx/pop.mp3", "at": 4.0}]))["also"], [])
        self.assertEqual(variants.differs(a, b_plan(sfx=[{"file": "sfx/boom.mp3", "at": 3.0}]))["also"], ["sfx"])
        two = [{"file": "sfx/pop.mp3", "at": 3.0}, {"file": "sfx/pop.mp3", "at": 4.0}]
        self.assertEqual(variants.differs(a, b_plan(sfx=two))["also"], ["sfx"])
        a2 = plan(overlays=[{"file": "overlays/o.png", "at": 1.0}])
        self.assertEqual(variants.differs(a2, b_plan(overlays=[{"file": "overlays/o.png", "at": 2.0}]))["also"], [])
        self.assertEqual(variants.differs(a2, b_plan(overlays=[{"file": "overlays/p.png", "at": 1.0}]))["also"],
                         ["overlays"])

    def test_variant_fields_ignored(self):
        r = variants.differs(plan(variant_note="a"), b_plan(variant_note="b"))
        self.assertEqual(r, {"differs": [], "also": []})

    def test_summary(self):
        self.assertEqual(variants.summary(plan()), {"hook": "Wat?", "length": 4.0, "zooms": 1, "note": ""})
        self.assertEqual(variants.summary(plan(variant_note="kort"))["note"], "kort")

    def test_check_pair_refuses(self):
        def one(a, b, games=()):
            problems = variants.check_pair(a, b, list(games))
            self.assertEqual(len(problems), 1, problems)
            return problems[0]
        one(plan(), b_plan())                                   # no difference
        one(plan(), b_plan(hook="Nee!", name="y"))
        one(plan(stream="1"), b_plan(hook="Nee!", stream="2"))
        one(plan(candidate="c1"), b_plan(hook="Nee!", candidate="c2"))
        one(plan(variant="b"), b_plan(hook="Nee!"))
        one(plan(), plan(hook="Nee!"))                          # B not "b"
        one(plan(post={"game": "GTA 6"}), b_plan(hook="Nee!", post={"game": "GTA 6"}), ["GTA 6"])
        one(plan(type="announcement"), b_plan(hook="Nee!", type="announcement"))
        one(plan(type="long"), b_plan(hook="Nee!", type="long"))

    def test_check_pair_ok(self):
        self.assertEqual(variants.check_pair(plan(), b_plan(hook="Nee!"), ["GTA 6"]), [])

    def test_trial_game_match_is_loose(self):
        a, b = plan(post={"game": " gta 6 "}), b_plan(hook="Nee!", post={"game": " gta 6 "})
        self.assertEqual(len(variants.check_pair(a, b, ["GTA 6"])), 1)

    def test_snap_counts_as_cuts(self):
        self.assertEqual(variants.differs(plan(), b_plan(seg={"snap": False}))["differs"], ["cuts"])

    def test_other_segment_keys_only_on_matching_segments(self):
        r = variants.differs(plan(), b_plan(seg={"end": 6.0, "speakers": {"1.0": "x"}}))
        self.assertEqual(r, {"differs": ["cuts"], "also": []})
        r = variants.differs(plan(), b_plan(seg={"speakers": {"1.0": "x"}}))
        self.assertEqual(r, {"differs": [], "also": ["speakers"]})

    def test_inputs_not_mutated(self):
        a, b = plan(), b_plan(hook="Nee!")
        ca, cb = copy.deepcopy(a), copy.deepcopy(b)
        variants.differs(a, b)
        variants.check_pair(a, b, [])
        self.assertEqual((a, b), (ca, cb))


if __name__ == "__main__":
    unittest.main()
