"""Cut snapping tests: cut points between lines, and segment edges moved onto them.

    python -m unittest tests.test_snap -v

No audio, no Whisper: words are plain dicts, the inspiration's real word timings come from
tests/fixtures/inspiration_words.json.
"""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import snap  # noqa: E402

SRC = "inbox/a.mp4"


def words(*rows):
    return [{"start": s, "end": e, "word": w} for s, e, w in rows]


def inspiration():
    raw = json.loads((HERE / "fixtures" / "inspiration_words.json").read_text(encoding="utf-8"))
    return words(*raw)


def seg(start, end, **extra):
    return {"src": SRC, "start": start, "end": end, **extra}


class CutPointsTests(unittest.TestCase):
    def test_sentence_end_pause_and_no_boundary(self):
        w = words((0.0, 1.0, "een."), (1.2, 2.0, "twee"), (2.0, 2.5, "drie"), (2.8, 3.5, "vier"),
                  (3.5, 4.0, "vijf"))
        # "een." ends a sentence (1.2 - 0.05); the 0.3 s pause before "vier" counts; "twee"->"drie" does not
        self.assertEqual(snap.cut_points(w), [1.15, 2.75])

    def test_pause_threshold(self):
        w = words((0.0, 1.0, "a"), (1.24, 2.0, "b"), (2.25, 3.0, "c"))
        self.assertEqual(snap.cut_points(w), [2.2])  # 0.24 s is no pause, 0.25 s is

    def test_point_in_short_gap_is_middle(self):
        w = words((0.0, 1.0, "a."), (1.04, 2.0, "b"))
        self.assertAlmostEqual(snap.cut_points(w)[0], 1.02, places=3)  # not 0.99, which is inside "a."

    def test_speaker_change(self):
        w = words((0.0, 1.0, "a"), (1.1, 2.0, "b"), (2.1, 3.0, "c"), (3.1, 4.0, "d"))
        lines = [{"start": 0.0, "end": 2.05, "speaker": "me"},
                 {"start": 2.05, "end": 3.05, "speaker": "pixelpaul42"},
                 {"start": 3.05, "end": 4.0, "speaker": None}]
        # me -> pixelpaul42 is a boundary; pixelpaul42 -> None (no speaker) is not
        self.assertEqual(snap.cut_points(w, lines), [2.05])
        self.assertEqual(snap.cut_points(w), [])  # without speakers: no boundary at all

    def test_word_without_line_has_no_speaker(self):
        w = words((0.0, 1.0, "a"), (1.1, 2.0, "b"))
        self.assertEqual(snap.cut_points(w, [{"start": 0.0, "end": 1.0, "speaker": "me"}]), [])


class SnapSegmentsTests(unittest.TestCase):
    def test_inspiration_cuts(self):
        w = inspiration()
        by_src = {SRC: w}
        for real in (8.83, 12.33, 17.07, 21.03, 24.37):
            for off in (-0.2, 0.2):
                for side in ("start", "end"):
                    s = seg(real + off, 30.0) if side == "start" else seg(0.0, real + off)
                    snap.snap_segments([s], by_src)
                    self.assertAlmostEqual(s[side], real, delta=0.06 + 1e-6, msg=f"{real} {side} {off:+}")
        # Exception: the real cut at 9.47 is 0.09 s after "Hij" starts, so the snapped point is the clean
        # one in the "Yo!" -> "Hij" gap (9.14-9.38), not within 0.06 s of 9.47.
        for edge, side in ((9.27, "end"), (9.67, "start")):
            s = seg(edge, 30.0) if side == "start" else seg(0.0, edge)
            snap.snap_segments([s], by_src)
            self.assertTrue(9.14 <= s[side] <= 9.38, s[side])

    def test_log_lines(self):
        s = [seg(12.40, 17.30)]
        log = snap.snap_segments(s, {SRC: inspiration()})
        self.assertEqual(log, ["seg 1 start 12.40 -> 12.39", "seg 1 end 17.30 -> 17.01"])
        self.assertEqual((s[0]["start"], s[0]["end"]), (12.39, 17.01))

    def test_no_point_within_snap_max_warns_when_mid_word(self):
        by_src = {SRC: words((0.0, 3.0, "ongelooflijk"), (5.0, 5.5, "ja"))}
        s = [seg(1.5, 7.0)]  # the point 4.95 is 3.45 s from the start
        log = snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (1.5, 7.0))
        self.assertEqual(log, ["WARNING: seg 1 start 1.50 is inside 'ongelooflijk'"])

    def test_edge_in_silence_far_from_points_untouched(self):
        by_src = {SRC: words((0.0, 1.0, "a."), (4.0, 5.0, "b."), (9.0, 10.0, "c"))}
        s = [seg(2.5, 7.0)]  # 1.5 s from the nearest point (3.95), in silence
        log = snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (2.5, 7.0))
        self.assertEqual(log, [])

    def test_snap_never_empties_segment(self):
        by_src = {SRC: words((0.0, 1.0, "a."), (1.5, 2.5, "b."), (3.0, 4.0, "c"))}
        # both edges are 0.15 s from the point 2.95, but moving either leaves < 0.3 s
        s = [seg(2.8, 3.1)]
        log = snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (2.8, 3.1))
        self.assertTrue(all(line.startswith("WARNING: seg 1") for line in log), log)
        self.assertEqual(len([line for line in log if "not moved" in line]), 2, log)
        # an end that would land before the start
        s = [seg(2.9, 3.0)]
        snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (2.9, 3.0))
        # a segment that stays long enough still snaps
        s = [seg(1.3, 3.1)]
        snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (1.45, 2.95))

    def test_jump_cut_edges_meet(self):
        by_src = {SRC: words((0.0, 1.0, "a."), (1.40, 1.50, "b."), (1.60, 2.5, "c"))}
        # alone, 1.43 would go to 1.35 and 1.51 to 1.55: a doubled or lost word. Together: one point.
        s = [seg(0.0, 1.43), seg(1.51, 2.5)]
        log = snap.snap_segments(s, by_src)
        self.assertEqual(s[0]["end"], s[1]["start"])
        self.assertEqual(s[0]["end"], 1.55)
        self.assertEqual(log, ["seg 1 end 1.43 -> 1.55", "seg 2 start 1.51 -> 1.55"])

    def test_jump_cut_not_moved_when_one_edge_blocked(self):
        by_src = {SRC: words((0.0, 1.0, "a."), (1.40, 1.50, "b."), (1.60, 2.5, "c"))}
        s = [seg(1.3, 1.43), seg(1.51, 2.5)]  # moving seg 1's end would leave it 0.25 s long
        snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["end"], s[1]["start"]), (1.43, 1.51))

    def test_tease_and_snap_false_skipped(self):
        by_src = {SRC: words((0.0, 3.0, "ongelooflijk"), (3.5, 4.0, "ja."), (4.5, 8.0, "echt"))}
        s = [seg(1.5, 3.3, tease=True), seg(1.5, 3.3, snap=False), seg(1.5, 3.3)]
        log = snap.snap_segments(s, by_src)
        self.assertEqual((s[0]["start"], s[0]["end"]), (1.5, 3.3))
        self.assertEqual((s[1]["start"], s[1]["end"]), (1.5, 3.3))
        self.assertFalse(any(line.startswith(("seg 1", "seg 2", "WARNING: seg 1", "WARNING: seg 2"))
                             for line in log), log)
        self.assertEqual(s[2]["end"], 3.45)  # the normal segment still snaps
        # plan-level switch
        s = [seg(1.5, 3.3)]
        self.assertEqual(snap.snap_segments(s, by_src, enabled=False), [])
        self.assertEqual((s[0]["start"], s[0]["end"]), (1.5, 3.3))

    def test_source_without_words_skipped(self):
        s = [seg(1.0, 2.0), {"src": "inbox/b.mp4", "start": 1.0, "end": 3.0}]
        self.assertEqual(snap.snap_segments(s, {SRC: []}), [])
        self.assertEqual((s[1]["start"], s[1]["end"]), (1.0, 3.0))

    def test_segment_own_words_replace_source_words(self):
        by_src = {SRC: words((0.0, 9.0, "alles"))}
        own = [[0.0, 1.0, "Hallo."], [1.5, 2.5, "daar"]]
        s = [seg(1.3, 2.5, words=own)]
        snap.snap_segments(s, by_src)
        self.assertEqual(s[0]["start"], 1.45)

    def test_speaker_change_gives_a_snap_point(self):
        w = words((0.0, 1.0, "ja"), (1.1, 2.0, "nee"), (2.1, 3.0, "oke"))
        lines = [{"start": 0.0, "end": 1.05, "speaker": "me"}, {"start": 1.05, "end": 3.0, "speaker": "x"}]
        s = [seg(0.0, 1.2)]
        snap.snap_segments(s, {SRC: w}, {SRC: lines})
        self.assertEqual(s[0]["end"], 1.05)  # without speakers it would stay at 1.2, inside "nee"


class RemapOutputTime(unittest.TestCase):
    """snap.remap_output_time: an output time through the old timeline and back through the new one."""

    @staticmethod
    def tl(*spans):
        out, off = [], 0.0
        for a, b in spans:
            out.append({"offset": off, "start": a, "end": b})
            off += b - a
        return out

    def test_unchanged_timeline_returns_the_same_time(self):
        tl = self.tl((1.0, 3.0), (5.0, 6.0))
        for t in (0.0, 0.7, 2.0, 2.4):
            self.assertEqual(snap.remap_output_time(t, tl, tl), t)

    def test_time_on_a_cut_stays_on_the_cut(self):
        old, new = self.tl((0.0, 2.0), (5.0, 6.0)), self.tl((0.0, 1.8), (4.8, 6.0))
        self.assertAlmostEqual(snap.remap_output_time(2.0, old, new), 1.8)

    def test_time_inside_a_segment_keeps_its_source_moment(self):
        old, new = self.tl((0.0, 2.0), (5.0, 6.0)), self.tl((0.0, 1.8), (4.7, 6.0))
        self.assertAlmostEqual(snap.remap_output_time(2.5, old, new), 2.6)  # source 5.5: 1.8 + 0.8

    def test_time_in_a_removed_stretch_goes_to_the_nearest_kept_point(self):
        old, new = self.tl((1.0, 3.0)), self.tl((1.3, 3.0))
        self.assertAlmostEqual(snap.remap_output_time(0.1, old, new), 0.0)

    def test_time_past_the_end_shifts_with_the_total(self):
        old, new = self.tl((0.0, 2.0)), self.tl((0.0, 1.8))
        self.assertAlmostEqual(snap.remap_output_time(3.0, old, new), 2.8)


if __name__ == "__main__":
    unittest.main()
