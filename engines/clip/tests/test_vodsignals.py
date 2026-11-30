"""vodsignals: per-second signals, peaks and candidate spans of a stream."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import vodsignals as vs  # noqa: E402



def seg(start, end, text):
    """A transcript segment with its words spread evenly over it."""
    words = text.split()
    step = (end - start) / max(len(words), 1)
    return {"start": start, "end": end, "text": text,
            "words": [{"start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3), "word": w}
                      for i, w in enumerate(words)]}


def tr(*segs):
    return {"language": "nl", "segments": list(segs)}


def spike(n, at, height=10.0, width=3):
    """A flat series with a bump of `width` seconds at `at`."""
    x = np.zeros(n)
    x[at:at + width] = height
    return x


class Signals(unittest.TestCase):
    def test_robust_z_constant_and_empty(self):
        for x in (np.zeros(50), np.full(50, 7.0), np.full(50, -120.0)):
            z = vs.robust_z(x)
            self.assertTrue(np.all(np.isfinite(z)))
            self.assertTrue(np.all(z == 0))
        e = vs.robust_z(np.array([]))
        self.assertEqual(len(e), 0)
        z = vs.robust_z(np.array([1.0, np.nan, np.inf, 2.0, 1.5]))
        self.assertTrue(np.all(np.isfinite(z)))
        z = vs.robust_z(np.concatenate([np.random.RandomState(1).normal(0, 1, 200), [1e9]]))
        self.assertLessEqual(z.max(), 6.0)
        self.assertGreaterEqual(z.min(), 0.0)

    def test_robust_z_sparse_series_keeps_ranking(self):
        # median = MAD = 0: a 4-message bin must still outrank a 1-message bin (no 0/6 flag)
        x = np.zeros(1000)
        x[100], x[300] = 1.0, 4.0
        z = vs.robust_z(x)
        self.assertGreater(z[300], z[100])
        self.assertGreater(z[100], 0)
        self.assertLess(z[100], 6)
        self.assertTrue(np.all(np.isfinite(z)))

    def test_lone_blip_gives_no_peak(self):
        words = np.zeros(1000)
        words[493:503] = 1.0    # one small blip in an otherwise empty (sparse) series
        score = vs.combine({"words": words}, {"words": 1.0})
        self.assertEqual(vs.find_peaks(score), [])

    def test_burst_outranks_lone_blip(self):
        words = np.zeros(1500)
        words[493:503] = 1.0
        words[893:903] = 10.0
        score = vs.combine({"words": words}, {"words": 1.0})
        self.assertGreater(score[890:905].max(), score[485:500].max())

    def test_clip_z_is_three_per_clip_capped_at_six(self):
        n = 300
        clips = vs.clip_series([{"offset": 50, "duration": 5}, {"offset": 200, "duration": 5},
                                {"offset": 202, "duration": 5}, {"offset": 204, "duration": 5}], n)
        z = vs.signal_z("clips", clips)
        self.assertEqual(z[50], 3.0)
        self.assertEqual(z[200], 3.0)  # one clip only
        self.assertEqual(z[203], 6.0)  # two clips overlap
        self.assertEqual(z[205], 6.0)  # three clips: still capped at 6
        self.assertEqual(z[10], 0.0)
        self.assertTrue(np.all(vs.signal_z("clips", np.zeros(n)) == 0))
        self.assertEqual(len(vs.signal_z("clips", np.array([]))), 0)
        # through combine: the weight multiplies the clip z (interior of a long clip is not smoothed away)
        long_clip = vs.clip_series([{"offset": 100, "duration": 40}], n)
        score = vs.combine({"clips": long_clip}, {"clips": 3.0})
        self.assertAlmostEqual(score[120], 9.0)
        self.assertEqual(vs.combine({"clips": np.zeros(n)}, {"clips": 3.0}).max(), 0.0)

    def test_robust_z_floor_excluded_from_baseline(self):
        x = np.concatenate([np.full(50, -120.0), np.random.RandomState(2).normal(-30, 3, 50)])
        z = vs.robust_z(x, floor=-120.0)
        self.assertTrue(np.all(z[:50] == 0))
        self.assertTrue(np.all(np.isfinite(z)))
        self.assertLess((z[50:] == 6).mean(), 0.1)
        self.assertTrue(np.all(vs.robust_z(np.full(20, -120.0), floor=-120.0) == 0))
        self.assertEqual(len(vs.robust_z(np.array([]), floor=-120.0)), 0)

    def test_dmca_muted_audio_no_fake_peaks(self):
        n = 5930
        audio = np.random.RandomState(3).normal(-30, 3, n)
        muted = np.zeros(n, bool)
        for a in range(0, n, 1200):  # 12-minute blocks muted, ~61% of the stream
            muted[a:a + 730] = True
        audio[muted] = vs.AUDIO_FLOOR
        self.assertGreater(muted.mean(), 0.6)
        score = vs.combine({"audio": audio}, {"audio": 1.0})
        self.assertEqual(vs.find_peaks(score), [])
        # real loud moments in the unmuted part still stand out
        loud = audio.copy()
        loud[1000:1004] = -5.0
        peaks = vs.find_peaks(vs.combine({"audio": loud}, {"audio": 1.0}))
        self.assertTrue(any(998 <= p <= 1006 for p in peaks))

    def test_combine_skips_missing_signal(self):
        n = 200
        audio = spike(n, 100)
        clips = spike(n, 100, 1)
        w = {"clips": 3.0, "audio": 1.0, "words": 1.0}
        with_none = vs.combine({"audio": audio, "words": None, "clips": clips}, w)
        self.assertEqual(len(with_none), n)
        self.assertTrue(np.all(np.isfinite(with_none)))
        self.assertGreater(with_none[101], with_none[10])
        self.assertIn(int(np.argmax(with_none)), (100, 101, 102))
        # all missing -> empty / all zero, no crash
        self.assertEqual(len(vs.combine({"words": None}, w)), 0)
        self.assertEqual(len(vs.combine({}, w)), 0)
        # a constant stream (dead air everywhere) gives a score of all zeros
        flat = vs.combine({"audio": np.full(n, -120.0), "words": np.zeros(n)}, w)
        self.assertTrue(np.all(flat == 0))

    def test_word_series_reactions_and_fast_speech(self):
        slow = [seg(i * 10, i * 10 + 4, "we doen even rustig aan") for i in range(10)]
        fast = seg(100, 104, "nee nee nee kijk dat nou toch even snel snel snel snel snel snel")
        t = tr(*slow, fast)
        s = vs.word_series(t, 120)
        self.assertEqual(len(s), 120)
        self.assertGreaterEqual(s[100:104].sum(), 3)  # the "nee"s
        self.assertGreater(s[100:106].max(), s[0:90].max())
        # no words / empty transcript -> zeros, no crash
        self.assertEqual(vs.word_series({"segments": []}, 60).sum(), 0)
        self.assertEqual(vs.word_series(tr(seg(0, 3, "")), 60).sum(), 0)

    def test_word_series_silent_stream_has_no_fake_peaks(self):
        # a handful of words in an hour: the rate median is 0, which must not flag every word
        t = tr(seg(100, 101, "dit is er"), seg(900, 901, "dit is er"))
        s = vs.word_series(t, 3600)
        self.assertTrue(np.all(np.isfinite(s)))
        self.assertEqual(s.sum(), 0)

    def test_clip_series_covers_clip_window(self):
        s = vs.clip_series([{"offset": 100, "duration": 30}, {"offset": 110.5, "duration": 10}], 300)
        self.assertEqual(len(s), 300)
        self.assertEqual(s[99], 0)
        self.assertEqual(s[105], 1)
        self.assertEqual(s[115], 2)
        self.assertEqual(s[200], 0)
        self.assertEqual(vs.clip_series([], 10.2).tolist(), [0.0] * 11)
        s = vs.clip_series([{"offset": 295, "duration": 60}, {"offset": None, "duration": 5}], 300)
        self.assertEqual(len(s), 300)
        self.assertEqual(s[299], 1)

    def test_peaks_threshold_and_gap(self):
        score = np.zeros(300)
        score[50] = 5.0
        score[55] = 4.0  # within PEAK_GAP of the stronger one: dropped
        score[80] = 1.5  # below ABS_THRESHOLD
        score[120] = 3.0
        score[150:153] = [2.5, 2.5, 2.5]  # plateau: one peak
        peaks = vs.find_peaks(score)
        self.assertEqual(peaks, [50, 120, 150])
        for a, b in zip(peaks, peaks[1:]):
            self.assertGreaterEqual(b - a, vs.PEAK_GAP)

    def test_peaks_flat_or_empty_score(self):
        self.assertEqual(vs.find_peaks(np.zeros(100)), [])
        self.assertEqual(vs.find_peaks(np.full(100, 4.0)), [])
        self.assertEqual(vs.find_peaks(np.array([])), [])

    def test_close_peaks_merge_into_one_span(self):
        n = 1000
        score = np.zeros(n)
        score[400], score[430] = 5.0, 4.0
        t = tr(seg(300, 330, "iets compleet anders"), seg(380, 440, "we lopen door"))
        c = vs.build_candidates(score, [400, 430], {"audio": spike(n, 400)}, t)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["id"], "c01")
        self.assertEqual(c[0]["peaks"], [400, 430])
        self.assertLessEqual(c[0]["start"], 400 - vs.SETUP)
        self.assertGreaterEqual(c[0]["end"], 430 + vs.TAIL)

    def test_far_peaks_same_topic_merge(self):
        n = 1000
        score = np.zeros(n)
        score[400], score[500] = 5.0, 4.0
        t = tr(seg(390, 410, "die draak boss gevecht wordt moeilijk"), seg(490, 510, "die draak boss gevecht nu weer"))
        c = vs.build_candidates(score, [400, 500], {}, t)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["peaks"], [400, 500])

    def test_far_peaks_other_topic_stay_apart(self):
        n = 1000
        score = np.zeros(n)
        score[400], score[500] = 5.0, 4.0
        t = tr(seg(390, 410, "die draak boss gevecht wordt moeilijk"), seg(490, 510, "mijn pizza oven brandt vreselijk"))
        c = vs.build_candidates(score, [400, 500], {}, t)
        self.assertEqual(len(c), 2)
        # ids go by time
        self.assertEqual([x["id"] for x in c], ["c01", "c02"])
        self.assertLess(c[0]["start"], c[1]["start"])

    def test_far_peaks_without_transcript_stay_apart(self):
        score = np.zeros(1000)
        score[400], score[500] = 5.0, 4.0
        c = vs.build_candidates(score, [400, 500], {}, {"segments": []})
        self.assertEqual(len(c), 2)

    def test_span_never_exceeds_max_span(self):
        n = 2000
        score = np.zeros(n)
        peaks = list(range(300, 900, 40))  # a chain of peaks 40 s apart (all within MERGE_GAP)
        for p in peaks:
            score[p] = 5.0
        c = vs.build_candidates(score, peaks, {}, {"segments": []}, max_span=300)
        self.assertGreater(len(c), 1)
        for x in c:
            self.assertLessEqual(x["end"] - x["start"], 300 + 1e-9)
        self.assertEqual(sorted(p for x in c for p in x["peaks"]), peaks)
        c = vs.build_candidates(score, peaks, {}, {"segments": []}, max_span=120)
        for x in c:
            self.assertLessEqual(x["end"] - x["start"], 120 + 1e-9)

    def test_start_moves_to_segment_start(self):
        score = np.zeros(1000)
        score[500] = 5.0
        # SETUP before the peak is 480: in the middle of a segment that begins at 465
        t = tr(seg(465, 490, "ik begin een verhaal over de draak"), seg(495, 515, "en toen gebeurde het"),
               seg(515, 560, "ongelooflijk dat dit echt kan"))
        c = vs.build_candidates(score, [500], {}, t)[0]
        self.assertEqual(c["start"], 465)
        # the end (500 + TAIL = 508) lies in a segment ending at 515 (within +15 s): moved to 515
        self.assertEqual(c["end"], 515)
        self.assertIn("draak", c["text"])
        self.assertIn("gebeurde", c["text"])

    def test_end_moves_at_most_15s(self):
        score = np.zeros(1000)
        score[500] = 5.0
        t = tr(seg(490, 600, "een heel lang segment zonder pauze"))
        c = vs.build_candidates(score, [500], {}, t)[0]
        self.assertLessEqual(c["end"], 500 + vs.TAIL + 15)
        self.assertGreaterEqual(c["end"], 500 + vs.TAIL)

    def test_span_edges_clamped_to_stream(self):
        score = np.zeros(100)
        score[5] = 5.0
        score[98] = 6.0
        c = vs.build_candidates(score, [5, 98], {}, {"segments": []})
        self.assertEqual(c[0]["start"], 0)
        self.assertLessEqual(c[-1]["end"], 100)

    def test_candidate_fields_ranking_and_cap(self):
        n = 3000
        score = np.zeros(n)
        peaks = [200 + 200 * i for i in range(10)]
        for i, p in enumerate(peaks):
            score[p] = 3.0 + i * 0.1
        audio = np.random.RandomState(4).normal(-30, 3, n)
        audio[peaks[3]] = -5.0
        c = vs.build_candidates(score, peaks, {"audio": audio, "words": None}, {"segments": []}, max_candidates=4)
        self.assertEqual(len(c), 4)
        self.assertEqual([x["id"] for x in c], ["c01", "c02", "c03", "c04"])
        self.assertEqual([x["start"] for x in c], sorted(x["start"] for x in c))
        # the kept ones are the highest scoring (last 4 peaks)
        self.assertEqual([x["peaks"][0] for x in c], peaks[-4:])
        for x in c:
            self.assertEqual(set(x), {"id", "start", "end", "peaks", "signals", "score", "text"})
            self.assertEqual(set(x["signals"]), {"audio"})
            self.assertIsInstance(x["score"], float)
        c = vs.build_candidates(score, peaks, {"audio": audio}, {"segments": []})
        a = [x for x in c if x["peaks"][0] == peaks[3]][0]
        self.assertEqual(a["signals"]["audio"], 6.0)
        other = [x for x in c if x["peaks"][0] != peaks[3]]
        self.assertTrue(all(x["signals"]["audio"] < 6.0 for x in other))

    def test_text_is_capped(self):
        score = np.zeros(1000)
        score[500] = 5.0
        t = tr(seg(480, 520, " ".join(["woord"] * 400)))
        c = vs.build_candidates(score, [500], {}, t)[0]
        self.assertEqual(len(c["text"]), 400)

    def test_no_peaks_no_candidates(self):
        self.assertEqual(vs.build_candidates(np.zeros(100), [], {}, {"segments": []}), [])

    def test_silences_clipped_to_span(self):
        cands = [{"id": "c01", "start": 100.0, "end": 200.0}, {"id": "c02", "start": 300.0, "end": 360.0}]
        vs.add_silences(cands, [(90.0, 110.0), (150.0, 152.0), (195.0, 230.0), (250.0, 260.0), (350.0, None)])
        self.assertEqual(cands[0]["silences"], [[100.0, 110.0], [150.0, 152.0], [195.0, 200.0]])
        self.assertEqual(cands[1]["silences"], [[350.0, 360.0]])
        vs.add_silences(cands, [])
        self.assertEqual(cands[0]["silences"], [])

    def test_curve_is_max_per_step(self):
        score = np.zeros(35)
        score[3] = 1.234
        score[12] = 2.5
        score[34] = 0.5
        self.assertEqual(vs.curve(score), [1.23, 2.5, 0.0, 0.5])
        self.assertEqual(vs.curve(np.array([])), [])


class Audio(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def tone(self, name, seconds, quiet_until=0):
        from common import FFMPEG
        out = self.dir / name
        vol = f",volume='if(lt(t,{quiet_until}),0.02,1)':eval=frame" if quiet_until else ""
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={seconds}{vol}", str(out)], check=True)
        return out

    def test_audio_series_length(self):
        wav = self.tone("t.wav", 5.4)
        s = vs.audio_series(wav, 5.4)
        self.assertEqual(len(s), 6)
        self.assertTrue(np.all(np.isfinite(s)))
        self.assertGreater(s[:5].min(), -60)

    def test_audio_series_loud_part_is_louder(self):
        wav = self.tone("t2.wav", 6, quiet_until=3)
        s = vs.audio_series(wav, 6)
        self.assertEqual(len(s), 6)
        self.assertGreater(s[4], s[1] + 10)

    def test_audio_series_pads_when_shorter_than_duration(self):
        wav = self.tone("t3.wav", 3)
        s = vs.audio_series(wav, 8)
        self.assertEqual(len(s), 8)
        self.assertTrue(np.all(np.isfinite(s)))


if __name__ == "__main__":
    unittest.main()
