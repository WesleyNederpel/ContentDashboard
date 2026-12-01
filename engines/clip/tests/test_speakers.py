"""Speaker tests: transcript lines, the friends table, voice matching and enrolling.

    python -m unittest tests.test_speakers -v

No model, no Whisper, no audio files: the embedder is a fake that returns a fixed vector per line
(chosen by the line's start time) and the audio loader is patched to return silence.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import speakers  # noqa: E402
import voice  # noqa: E402

SR = 16000


def unit(*xs):
    v = np.zeros(8)
    v[:len(xs)] = xs
    return (v / np.linalg.norm(v)).astype(np.float32)


A, B, C = unit(1, 0), unit(0, 1), unit(0, 0, 1)
NEAR_A = unit(1, 0.3)  # cosine to A ~0.96


def at(c):
    """A unit vector whose cosine to A is c."""
    return unit(c, np.sqrt(1 - c * c))


class FakeEmbedder:
    """Returns the vector for the line whose start is nearest the window start; records the windows."""

    def __init__(self, by_start):
        self.by_start = by_start  # {line start (s): vector}
        self.windows = []

    def embed(self, samples):
        if len(samples) < voice.FRAME:
            raise ValueError("audio is shorter than one 25 ms frame")
        self.windows.append(len(samples) / SR)
        # the loader is patched to return a ramp, so sample 0 tells the window start
        start = round(float(samples[0]) * 1000.0, 3)
        key = min(self.by_start, key=lambda s: abs(s - start))
        return self.by_start[key]


def ramp(seconds):
    """Audio whose sample i holds i / 16000 / 1000, so the fake embedder can read the time back."""
    return (np.arange(int(seconds * SR)) / SR / 1000.0).astype(np.float32)


def word(t0, t1, text="x"):
    return {"start": t0, "end": t1, "word": text, "p": 0.9}


def seg(*words, text=None):
    return {"start": words[0]["start"], "end": words[-1]["end"],
            "text": text or " ".join(w["word"] for w in words), "words": list(words)}


def transcript(*segments):
    return {"segments": list(segments)}


class Lines(unittest.TestCase):
    def test_lines_split_on_gap(self):
        t = transcript(seg(word(0.0, 0.5, "hoi"), word(0.6, 1.0, "daar"), word(1.5, 2.0, "jij")))
        lines = speakers.lines_of(t)
        self.assertEqual([(l["start"], l["end"], l["text"]) for l in lines],
                         [(0.0, 1.0, "hoi daar"), (1.5, 2.0, "jij")])

    def test_gap_equal_to_limit_does_not_split(self):
        t = transcript(seg(word(0.0, 0.5), word(0.85, 1.0)))  # gap 0.35 exactly
        self.assertEqual(len(speakers.lines_of(t)), 1)

    def test_segment_without_words_is_one_line(self):
        t = transcript({"start": 1.0, "end": 3.0, "text": "kale tekst", "words": []})
        self.assertEqual(speakers.lines_of(t), [{"start": 1.0, "end": 3.0, "text": "kale tekst"}])

    def test_segments_are_never_merged(self):
        t = transcript(seg(word(0.0, 0.5)), seg(word(0.6, 1.0)))
        self.assertEqual(len(speakers.lines_of(t)), 2)


FRIENDS_TEXT = """---
type: reference
project: ClipEditor
tags: [clip-editing, captions]
---
Friends and their caption colours.

| name | colour | voice | facecam | gameplay | hide | face_height | measured |
|---|---|---|---|---|---|---|---|
| wesleynederpel | #FF6A1A | wesleynederpel.npy | | | | | |
| PiXelPaul42 | #2F8CFF | | 0 0 960 540 | | | 300 | 2026-11-03 |
"""


class Friends(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_load_friends_table(self):
        path = self.dir / "friends.md"
        path.write_text(FRIENDS_TEXT, encoding="utf-8")
        friends = speakers.load_friends(path)
        self.assertEqual(set(friends), {"wesleynederpel", "pixelpaul42"})  # lower-case keys
        self.assertEqual(friends["wesleynederpel"], {"name": "wesleynederpel", "colour": "#FF6A1A",
                                                     "voice": "wesleynederpel.npy"})  # empty cells absent
        self.assertEqual(friends["pixelpaul42"]["facecam"], "0 0 960 540")
        self.assertEqual(friends["pixelpaul42"]["measured"], "2026-11-03")
        self.assertNotIn("voice", friends["pixelpaul42"])
        self.assertEqual(speakers.colors(friends), {"wesleynederpel": "#FF6A1A", "pixelpaul42": "#2F8CFF"})

    def test_load_friends_missing_file(self):
        self.assertEqual(speakers.load_friends(self.dir / "nope.md"), {})

    def test_shipped_friends_note(self):
        friends = speakers.load_friends(speakers.FRIENDS)
        colors = speakers.colors(friends)
        self.assertEqual(colors.get("wesleynederpel"), "#FF6A1A")
        self.assertGreaterEqual(len(colors), 2)  # friends are enrolled; their names stay out of the tests
        for c in colors.values():
            self.assertRegex(c, r"^#[0-9A-Fa-f]{6}$")

    def test_voices_only_those_with_npy(self):
        np.save(self.dir / "wesleynederpel.npy", A)
        friends = {"wesleynederpel": {"name": "wesleynederpel"}, "pixelpaul42": {"name": "pixelpaul42"}}
        found = speakers.voices(friends, self.dir)
        self.assertEqual(list(found), ["wesleynederpel"])
        self.assertTrue(np.allclose(found["wesleynederpel"], A))


def silent(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


class Identify(unittest.TestCase):
    """Lines are 1 s long unless a test says otherwise; the fake embedder maps line start -> voice."""

    def run_identify(self, t, known, by_start, seconds=30):
        emb = FakeEmbedder(by_start)
        with mock.patch.object(voice, "load_audio", return_value=ramp(seconds)):
            out = speakers.identify("clip.mp4", t, known, embedder=emb)
        return out, emb

    def test_identify_known_voice(self):
        t = transcript(seg(word(0.0, 1.0)), seg(word(2.0, 3.0)), seg(word(4.0, 5.0)))
        known = {"wesleynederpel": A, "pixelpaul42": B}
        out, _ = self.run_identify(t, known, {0.0: NEAR_A, 2.0: B, 4.0: A})
        self.assertEqual([l["speaker"] for l in out], ["wesleynederpel", "pixelpaul42", "wesleynederpel"])
        self.assertTrue(all(l["sure"] for l in out))
        self.assertGreater(out[0]["score"], 0.9)
        self.assertEqual(set(out[0]), {"start", "end", "text", "speaker", "sure", "score"})
        self.assertEqual((out[1]["start"], out[1]["end"], out[1]["text"]), (2.0, 3.0, "x"))

    def test_identify_unknowns_cluster(self):
        t = transcript(seg(word(0.0, 1.0)), seg(word(2.0, 3.0)), seg(word(4.0, 5.0)), seg(word(6.0, 7.0)))
        known = {"wesleynederpel": A}
        out, _ = self.run_identify(t, known, {0.0: B, 2.0: C, 4.0: B, 6.0: A})
        self.assertEqual([l["speaker"] for l in out], ["unknown-1", "unknown-2", "unknown-1", "wesleynederpel"])

    def test_best_match_above_match_is_known(self):
        t = transcript(seg(word(0.0, 1.0)))
        out, _ = self.run_identify(t, {"wesleynederpel": A}, {0.0: at(0.22)})  # real audio: the right speaker scored 0.23
        self.assertEqual(out[0]["speaker"], "wesleynederpel")
        self.assertAlmostEqual(out[0]["score"], 0.22, places=3)

    def test_below_match_is_unknown(self):
        t = transcript(seg(word(0.0, 1.0)))
        out, _ = self.run_identify(t, {"wesleynederpel": A}, {0.0: at(0.18)})  # just under MATCH
        self.assertEqual(out[0]["speaker"], "unknown-1")
        self.assertTrue(out[0]["sure"])

    def test_small_margin_keeps_name_but_unsure(self):
        t = transcript(seg(word(0.0, 1.0)), seg(word(2.0, 3.0)))
        known = {"wesleynederpel": A, "pixelpaul42": B}
        out, _ = self.run_identify(t, known, {0.0: unit(1, 0.95), 2.0: unit(1, 0.5)})  # cosines .725/.69 and .89/.45
        self.assertEqual([l["speaker"] for l in out], ["wesleynederpel", "wesleynederpel"])
        self.assertEqual([l["sure"] for l in out], [False, True])

    def test_single_known_voice_has_no_margin_check(self):
        t = transcript(seg(word(0.0, 1.0)))
        out, _ = self.run_identify(t, {"wesleynederpel": A}, {0.0: unit(1, 0.95)})
        self.assertTrue(out[0]["sure"])

    def test_clustering_threshold(self):
        def pair(c):  # two unknown voices (orthogonal to the known one) with cosine c between them
            return {0.0: unit(0, 1, 0), 2.0: unit(0, c, np.sqrt(1 - c * c))}
        t = transcript(seg(word(0.0, 1.0)), seg(word(2.0, 3.0)))
        out, _ = self.run_identify(t, {"wesleynederpel": A}, pair(0.35))
        self.assertEqual([l["speaker"] for l in out], ["unknown-1", "unknown-1"])  # >= CLUSTER: same voice
        out, _ = self.run_identify(t, {"wesleynederpel": A}, pair(0.28))
        self.assertEqual([l["speaker"] for l in out], ["unknown-1", "unknown-2"])

    def test_short_line_gets_nearest_speaker_unsure(self):
        # "Ja" of 0.2 s (< SHORT) in the middle, 0.1 s after mine and 0.9 s before pixelpaul42's line:
        # never embedded (a borrowed window would be mostly their speech), so it takes the nearest speaker
        t = transcript(seg(word(0.0, 2.0)), seg(word(2.1, 2.3, "Ja")), seg(word(3.2, 5.2)))
        known = {"wesleynederpel": A, "pixelpaul42": B}
        # if it were embedded, the borrowed window (1.85 .. 2.55) would read as pixelpaul42
        out, emb = self.run_identify(t, known, {0.0: A, 1.85: B, 3.2: B})
        ja = out[1]
        self.assertEqual(ja["text"], "Ja")
        self.assertEqual(ja["speaker"], "wesleynederpel")
        self.assertFalse(ja["sure"])
        self.assertEqual(ja["score"], 0.0)
        self.assertEqual(len(emb.windows), 2)  # only the two long lines were embedded
        self.assertEqual([l["sure"] for l in out], [True, False, True])
        self.assertEqual([l["speaker"] for l in out], ["wesleynederpel", "wesleynederpel", "pixelpaul42"])

    def test_short_line_between_two_speakers_takes_the_nearer(self):
        t = transcript(seg(word(0.0, 2.0)), seg(word(3.0, 5.0)), seg(word(5.1, 5.1)))  # 0.0 s line
        out, _ = self.run_identify(t, {"wesleynederpel": A, "pixelpaul42": B}, {0.0: A, 3.0: B})
        self.assertEqual(out[2]["speaker"], "pixelpaul42")
        self.assertFalse(out[2]["sure"])

    def test_line_between_short_and_min_borrows(self):
        t = transcript(seg(word(0.0, 2.0)), seg(word(5.0, 5.4, "Yo")))  # 0.4 s: 0.4 + 2 x 0.25 = 0.9 s
        out, emb = self.run_identify(t, {"wesleynederpel": A}, {0.0: A, 4.75: B})
        self.assertEqual(len(emb.windows), 2)
        self.assertAlmostEqual(emb.windows[1], 0.9, places=2)
        self.assertEqual(out[1]["speaker"], "unknown-1")
        self.assertTrue(out[1]["sure"])

    def test_line_of_exactly_short_is_embedded(self):
        t = transcript(seg(word(0.0, 2.0)), seg(word(5.0, 5.3, "Yo")))  # 0.3 s = SHORT: borrows to 0.8 s
        out, emb = self.run_identify(t, {"wesleynederpel": A}, {0.0: A, 4.75: B})
        self.assertEqual(len(emb.windows), 2)
        self.assertAlmostEqual(emb.windows[1], 0.8, places=2)
        self.assertTrue(out[1]["sure"])

    def test_borrowed_window_is_clamped_to_the_audio(self):
        t = transcript(seg(word(0.0, 2.0)), seg(word(2.0, 2.4)))  # audio ends at 2.5 s: window 1.75 .. 2.5
        out, emb = self.run_identify(t, {"wesleynederpel": A}, {0.0: A, 1.75: A}, seconds=2.5)
        self.assertEqual(len(emb.windows), 2)
        self.assertAlmostEqual(emb.windows[1], 0.75, places=2)
        self.assertTrue(out[1]["sure"])

    def test_clamped_window_still_too_short_is_not_embedded(self):
        t = transcript(seg(word(0.0, 2.0)), seg(word(2.0, 2.3, "Hm")))  # audio ends at 2.4: 1.75 .. 2.4 is fine
        out, emb = self.run_identify(t, {"wesleynederpel": A}, {0.0: A, 1.75: B}, seconds=2.4)
        self.assertEqual(len(emb.windows), 2)
        t = transcript(seg(word(0.0, 0.3, "Hm")))  # the whole audio is 0.45 s: window 0 .. 0.45 < MIN_LINE
        out, emb = self.run_identify(t, {"wesleynederpel": A}, {0.0: A}, seconds=0.45)
        self.assertEqual(out, [])
        self.assertEqual(emb.windows, [])

    def test_nothing_set_up_returns_empty(self):
        t = transcript(seg(word(0.0, 1.0)))
        with mock.patch.object(voice, "load_audio", side_effect=AssertionError("must not load audio")):
            self.assertEqual(speakers.identify("clip.mp4", t, {}, embedder=FakeEmbedder({0.0: A})), [])
            with mock.patch.object(voice, "available", return_value=False), \
                    mock.patch.object(voice, "Embedder", side_effect=AssertionError("must not load the model")):
                self.assertEqual(speakers.identify("clip.mp4", t, {"wesleynederpel": A}), [])

    def test_no_line_long_enough_returns_empty(self):
        t = transcript(seg(word(0.0, 0.1)))
        out, _ = self.run_identify(t, {"wesleynederpel": A}, {0.0: A})
        self.assertEqual(out, [])


class Enroll(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.friends = self.dir / "friends.md"
        self.friends.write_text(FRIENDS_TEXT, encoding="utf-8")
        self.voices = self.dir / "data" / "voices"  # does not exist yet: enroll makes it
        patches = [mock.patch.object(speakers, "FRIENDS", self.friends),
                   mock.patch.object(speakers, "VOICES", self.voices),
                   mock.patch.object(voice, "load_audio", return_value=ramp(30))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # lines starting at 0 (0.5 s), 2 (1.5 s), 5 (2 s)
        self.t = transcript(seg(word(0.0, 0.5)), seg(word(2.0, 3.5)), seg(word(5.0, 7.0)))

    def test_enroll_writes_npy_and_row(self):
        emb = FakeEmbedder({0.0: C, 2.0: A, 5.0: unit(1, 1)})
        path = speakers.enroll("BlokBuddy2", "clip.mp4", embedder=emb, transcript=self.t)
        self.assertEqual(path, self.voices / "blokbuddy2.npy")
        vec = np.load(path)
        want = (A + unit(1, 1)) / np.linalg.norm(A + unit(1, 1))  # the 0.5 s line is skipped (< 1 s)
        self.assertTrue(np.allclose(vec, want, atol=1e-5))
        self.assertEqual(len(emb.windows), 2)
        friends = speakers.load_friends(self.friends)
        self.assertEqual(friends["blokbuddy2"]["voice"], "blokbuddy2.npy")
        self.assertEqual(friends["blokbuddy2"]["colour"], speakers.PALETTE[0])
        self.assertEqual(friends["pixelpaul42"]["facecam"], "0 0 960 540")  # existing rows untouched
        self.assertTrue(self.friends.read_text(encoding="utf-8").startswith("---\ntype: reference"))

    def test_enroll_existing_row_gets_voice_filled(self):
        emb = FakeEmbedder({0.0: A, 2.0: A, 5.0: A})
        speakers.enroll("pixelpaul42", "clip.mp4", embedder=emb, transcript=self.t)
        friends = speakers.load_friends(self.friends)
        self.assertEqual(friends["pixelpaul42"]["voice"], "pixelpaul42.npy")
        self.assertEqual(friends["pixelpaul42"]["colour"], "#2F8CFF")  # colour kept
        self.assertEqual(friends["pixelpaul42"]["measured"], "2026-11-03")
        self.assertEqual(len(friends), 2)  # no duplicate row

    def test_enroll_only_the_marked_lines(self):
        emb = FakeEmbedder({0.0: C, 2.0: A, 5.0: B})
        path = speakers.enroll("newfriend", "clip.mp4", lines=[5.2], embedder=emb, transcript=self.t)
        self.assertTrue(np.allclose(np.load(path), B, atol=1e-5))  # only the line at 5.0 (within 0.3 s)
        self.assertEqual(len(emb.windows), 1)

    def test_enroll_second_new_friend_gets_next_palette_colour(self):
        emb = FakeEmbedder({0.0: A, 2.0: A, 5.0: A})
        speakers.enroll("one", "clip.mp4", embedder=emb, transcript=self.t)
        speakers.enroll("two", "clip.mp4", embedder=emb, transcript=self.t)
        friends = speakers.load_friends(self.friends)
        self.assertEqual([friends["one"]["colour"], friends["two"]["colour"]], speakers.PALETTE[:2])

    def test_enroll_averages_over_several_sources(self):
        t2 = transcript(seg(word(10.0, 12.0)))
        emb = FakeEmbedder({0.0: C, 2.0: A, 5.0: B, 10.0: unit(1, 1)})
        path = speakers.enroll("blokbuddy", ["one.mp4", "two.mp4"], embedder=emb, transcript=[self.t, t2])
        want = A + B + unit(1, 1)  # the 0.5 s line is skipped; the rest of both sources counts
        want = want / np.linalg.norm(want)
        self.assertTrue(np.allclose(np.load(path), want, atol=1e-5))
        self.assertEqual(len(emb.windows), 3)

    def test_enroll_lines_with_two_sources_is_an_error(self):
        emb = FakeEmbedder({0.0: A})
        with self.assertRaises(ValueError):
            speakers.enroll("ghost", ["one.mp4", "two.mp4"], lines=[2.0], embedder=emb, transcript=[self.t, self.t])
        self.assertFalse(self.voices.exists())
        self.assertNotIn("ghost", speakers.load_friends(self.friends))

    def test_enroll_transcribes_each_source_in_the_language(self):
        emb = FakeEmbedder({2.0: A, 5.0: A})
        with mock.patch.object(speakers, "transcribe", return_value=self.t) as tr:
            speakers.enroll("blokbuddy", ["one.mp4", "two.mp4"], language="en", embedder=emb)
        self.assertEqual([c.args for c in tr.call_args_list], [("one.mp4", "en"), ("two.mp4", "en")])

    def test_enroll_without_usable_lines_fails_and_writes_nothing(self):
        emb = FakeEmbedder({0.0: A})
        with self.assertRaises(ValueError):
            speakers.enroll("ghost", "clip.mp4", lines=[20.0], embedder=emb, transcript=self.t)
        self.assertFalse((self.voices / "ghost.npy").exists())
        self.assertNotIn("ghost", speakers.load_friends(self.friends))


if __name__ == "__main__":
    unittest.main()
