"""Caption tests: big words (announcement shorts) and a golden for the normal clip captions.

    python -m unittest tests.test_captions -v

tests/golden/captions_clip.ass was captured with the code BEFORE big words existed; clip plans (no "big"
in opts) must keep producing it byte for byte (compared with line endings normalised).
"""
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import captions  # noqa: E402
from common import temp_dir  # noqa: E402

GOLDEN = HERE / "golden" / "captions_clip.ass"


def w(start, end, word, seg=0):
    return {"start": start, "end": end, "word": word, "seg": seg}


CLIP_WORDS = [  # fixed word list: punctuation, braces, a gap, a segment change, a split number
    w(0.00, 0.30, "Yo"), w(0.32, 0.60, "chat,"), w(0.62, 0.90, "dit"), w(0.92, 1.30, "is"),
    w(1.32, 1.70, "ongelooflijk"), w(2.40, 2.70, "kijk"), w(2.72, 3.00, "dan"),
    w(3.02, 3.40, "{wacht}"), w(3.42, 3.80, "echt?"), w(3.82, 4.10, "Nee"),
    w(4.12, 4.40, "he!"), w(4.42, 4.70, "serieus"), w(5.00, 5.40, "bounty", 1),
    w(5.42, 5.80, "smp", 1), w(5.82, 6.20, "20.000", 1), w(6.22, 6.60, "kills", 1),
]


def ass_text(words, total=8.65, **kw):
    path = temp_dir("tests") / "captions_test.ass"
    captions.write_ass(path, words, total, **kw)
    return path.read_text(encoding="utf-8")


def dialogues(text, style):
    return [ln for ln in text.splitlines() if ln.startswith("Dialogue:") and f",{style}," in ln]


class BigWords(unittest.TestCase):
    SENTENCE = [w(0.0, 0.3, "kom"), w(0.3, 0.6, "naar"), w(0.6, 0.8, "de"),
                w(1.0, 1.4, "bounty"), w(1.4, 1.9, "smp")]

    def test_big_word_replaces_caption(self):
        text = ass_text(self.SENTENCE, total=3.0, opts={"big": ["BOUNTY SMP"], "key_color": "#00C8FF"})
        big = dialogues(text, "Big")
        self.assertEqual(len(big), 1)
        self.assertIn("BOUNTY SMP", big[0])
        self.assertIn("\\frz4", big[0])
        self.assertIn("\\c&H00FFC800&", big[0])  # #00C8FF in ASS BGR
        self.assertTrue(big[0].startswith("Dialogue: 0,0:00:01.00,"))
        self.assertFalse([ln for ln in dialogues(text, "Caption") if "BOUNTY" in ln])
        self.assertTrue(dialogues(text, "Caption"))  # the other words keep their normal captions

    def test_big_word_default_key_color(self):
        text = ass_text(self.SENTENCE, total=3.0, opts={"big": ["BOUNTY SMP"]})
        self.assertIn(f"\\c{captions.HIGHLIGHT}", dialogues(text, "Big")[0])

    def test_big_word_punctuation(self):
        words = [w(0.0, 0.3, "kom"), w(1.0, 1.9, "Bounty-SMP.")]
        text = ass_text(words, total=3.0, opts={"big": ["BOUNTY SMP"]})
        big = dialogues(text, "Big")
        self.assertEqual(len(big), 1)
        self.assertIn("BOUNTY SMP", big[0])

    def test_long_big_word_shrinks(self):
        phrase = "WESLEYNEDERPEL OP TWITCH"
        words = [w(0.0, 0.4, "wesleynederpel"), w(0.4, 0.8, "op"), w(0.8, 1.4, "twitch")]
        text = ass_text(words, total=3.0, opts={"big": [phrase]})
        big = dialogues(text, "Big")
        self.assertEqual(len(big), 1)
        size = int(re.search(r"\\fs(\d+)", big[0]).group(1))
        self.assertLess(size, 230)
        self.assertEqual(size, int(captions.BIG_WIDTH / (captions.BIG_CHAR_W * len(phrase))))

    def test_medium_big_words_reach_the_cap(self):
        for phrase in ("BOUNTY SMP", "15 NOVEMBER"):
            parts = phrase.split()
            words = [w(i * 0.5, i * 0.5 + 0.4, x) for i, x in enumerate(parts)]
            big = dialogues(ass_text(words, total=3.0, opts={"big": [phrase]}), "Big")
            self.assertIn("\\fs230", big[0], phrase)

    def test_short_big_word_capped(self):
        text = ass_text([w(0.0, 0.5, "ja")], total=2.0, opts={"big": ["JA"]})
        self.assertIn("\\fs230", dialogues(text, "Big")[0])

    def test_mark_big_merges_and_keeps_rest(self):
        marked = captions.mark_big(self.SENTENCE, ["bounty smp"])
        self.assertEqual([m["word"] for m in marked], ["kom", "naar", "de", "bounty smp"])
        self.assertEqual((marked[-1]["start"], marked[-1]["end"], marked[-1]["big"]), (1.0, 1.9, True))
        self.assertNotIn("big", marked[0])

    def test_mark_big_needs_whole_words(self):
        words = [w(0.0, 0.5, "bounty"), w(0.5, 1.0, "smpx")]
        self.assertEqual(captions.mark_big(words, ["BOUNTY SMP"]), words)

    def test_chunk_isolates_big_item(self):
        marked = captions.mark_big(self.SENTENCE + [w(2.0, 2.3, "nu")], ["BOUNTY SMP"])
        chunks = captions.chunk(marked)
        self.assertEqual([[x["word"] for x in c] for c in chunks],
                         [["kom", "naar", "de"], ["BOUNTY SMP"], ["nu"]])


class ClipCaptions(unittest.TestCase):
    def test_clip_captions_unchanged(self):
        text = ass_text(CLIP_WORDS, hook="Dit is *echt* gek", opts={"hook_color": "#FF2D2D"},
                        outro={"start": 7.0})
        self.assertEqual(text, GOLDEN.read_text(encoding="utf-8"))
        self.assertNotIn("Big", text)


def sw(start, end, word, speaker=None, seg=0):
    x = w(start, end, word, seg)
    if speaker:
        x["speaker"] = speaker
    return x


def line(start, end, speaker, sure=True):
    return {"start": start, "end": end, "text": "", "speaker": speaker, "sure": sure, "score": 0.9}


class SpeakerCaptions(unittest.TestCase):
    ME, FRIEND = "wesleynederpel", "pixelpaul42"
    COLORS = {ME: "#FF6A1A", FRIEND: "#2F8CFF"}
    SRC = "a.mp4"
    TRANSCRIPT = {"segments": [{"words": [
        {"start": 10.0, "end": 10.4, "word": "Yo"}, {"start": 10.5, "end": 10.9, "word": "chat"},
        {"start": 12.0, "end": 12.4, "word": "ja"}, {"start": 12.5, "end": 12.9, "word": "echt"},
        {"start": 20.0, "end": 20.4, "word": "stil"}]}]}

    def plan_words(self, speakers, seg=None):
        seg = seg or {"start": 10.0, "end": 21.0}
        timeline = [{"seg": seg, "src": self.SRC, "offset": 0.0, "i": 0}]
        return captions.caption_words({}, timeline, {self.SRC: self.TRANSCRIPT},
                                      {self.SRC: speakers} if speakers is not None else None)

    def test_golden_unchanged_without_speakers(self):
        text = ass_text(CLIP_WORDS, hook="Dit is *echt* gek", opts={"hook_color": "#FF2D2D"},
                        outro={"start": 7.0})
        self.assertEqual(text, GOLDEN.read_text(encoding="utf-8"))
        text = ass_text(CLIP_WORDS, hook="Dit is *echt* gek",
                        opts={"hook_color": "#FF2D2D", "speaker_colors": self.COLORS}, outro={"start": 7.0})
        self.assertEqual(text, GOLDEN.read_text(encoding="utf-8"))  # colours given, no speakers: still yellow

    def test_words_get_the_speaker_of_their_line(self):
        got = self.plan_words([line(10.0, 10.9, self.ME), line(12.0, 12.9, self.FRIEND, sure=False)])
        self.assertEqual([(x["word"], x.get("speaker"), x.get("sure")) for x in got],
                         [("Yo", self.ME, True), ("chat", self.ME, True),
                          ("ja", self.FRIEND, False), ("echt", self.FRIEND, False), ("stil", None, None)])
        self.assertNotIn("speaker", got[-1])  # no containing line: no key at all

    def test_no_speakers_adds_no_keys(self):
        for given in (None, [], {}):
            got = self.plan_words(given)
            self.assertEqual(len(got), 5)
            self.assertFalse(any("speaker" in x or "sure" in x for x in got))

    def test_active_word_in_speaker_color(self):
        words = [sw(0.0, 0.4, "yo", self.ME), sw(0.5, 0.9, "chat", self.ME)]
        cap = dialogues(ass_text(words, total=3.0, opts={"speaker_colors": self.COLORS}), "Caption")
        self.assertEqual(len(cap), 2)
        self.assertTrue(cap[0].endswith("{\\c&H001A6AFF&}YO{\\c&H00FFFFFF&} CHAT"))
        self.assertTrue(cap[1].endswith("YO {\\c&H001A6AFF&}CHAT{\\c&H00FFFFFF&}"))
        self.assertNotIn(captions.HIGHLIGHT, "".join(cap))

    def test_word_without_speaker_stays_yellow(self):
        words = [sw(0.0, 0.4, "yo", self.ME), sw(0.5, 0.9, "chat")]
        cap = dialogues(ass_text(words, total=3.0, opts={"speaker_colors": self.COLORS}), "Caption")
        self.assertIn("{\\c&H001A6AFF&}YO", cap[0])
        self.assertIn(f"{{\\c{captions.HIGHLIGHT}}}CHAT", cap[1])

    def test_chunk_breaks_on_speaker_change(self):
        words = [sw(0.0, 0.3, "yo", self.ME), sw(0.32, 0.6, "chat", self.FRIEND), sw(0.62, 0.9, "dit", self.FRIEND)]
        self.assertEqual([[x["word"] for x in c] for c in captions.chunk(words)], [["yo"], ["chat", "dit"]])
        plain = [w(0.0, 0.3, "yo"), w(0.32, 0.6, "chat"), w(0.62, 0.9, "dit")]
        self.assertEqual(len(captions.chunk(plain)), 1)  # no speakers: as before
        mixed = [sw(0.0, 0.3, "yo", self.ME), w(0.32, 0.6, "chat")]
        self.assertEqual(len(captions.chunk(mixed)), 2)  # speaker -> none is a change too

    def test_unknown_gets_palette_color(self):
        pal = captions.PALETTE
        words = [sw(0.0, 0.4, "a", "unknown-2"), sw(0.5, 0.9, "b", self.ME),
                 sw(1.0, 1.4, "c", "unknown-1"), sw(1.5, 1.9, "d", "unknown-2")]
        cap = dialogues(ass_text(words, total=4.0, opts={"speaker_colors": self.COLORS}), "Caption")
        want = [captions._ass_color(c) for c in (pal[0], self.COLORS[self.ME], pal[1], pal[0])]
        for ln, c in zip(cap, want):  # first appearance order: unknown-2 gets pal[0], unknown-1 pal[1]
            self.assertIn(f"{{\\c{c}}}", ln)

    def test_unknown_skips_colors_in_use(self):
        pal = captions.PALETTE
        colors = {self.ME: pal[0].lower(), self.FRIEND: pal[1]}  # case must not matter
        cap = dialogues(ass_text([sw(0.0, 0.4, "a", "unknown-1")], total=2.0, opts={"speaker_colors": colors}),
                        "Caption")
        self.assertIn(f"{{\\c{captions._ass_color(pal[2])}}}", cap[0])

    def test_unknown_without_speaker_colors(self):
        cap = dialogues(ass_text([sw(0.0, 0.4, "a", "unknown-1")], total=2.0), "Caption")
        self.assertIn(f"{{\\c{captions._ass_color(captions.PALETTE[0])}}}", cap[0])

    def test_plan_override_speaker(self):
        seg = {"start": 10.0, "end": 21.0, "speakers": {"12": self.ME}}  # line at 12.0 is really me
        got = self.plan_words([line(10.0, 10.9, self.FRIEND), line(12.0, 12.9, "unknown-1", sure=False)], seg)
        self.assertEqual([(x["word"], x.get("speaker"), x.get("sure")) for x in got[:4]],
                         [("Yo", self.FRIEND, True), ("chat", self.FRIEND, True),
                          ("ja", self.ME, True), ("echt", self.ME, True)])
        seg = {"start": 10.0, "end": 21.0, "speakers": {"12.2": self.ME}}  # within 0.3 s of the start
        self.assertEqual(self.plan_words([line(12.0, 12.9, "unknown-1")], seg)[2]["speaker"], self.ME)
        seg = {"start": 10.0, "end": 21.0, "speakers": {"15.0": self.ME}}  # no line there: nothing changes
        self.assertEqual(self.plan_words([line(12.0, 12.9, "unknown-1")], seg)[2]["speaker"], "unknown-1")

    def test_custom_words_have_no_speaker(self):
        seg = {"start": 10.0, "end": 14.0, "words": [[10.0, 10.4, "boss"], [10.5, 10.9, "fight"]],
               "speakers": {"10": self.ME}}
        got = self.plan_words([line(10.0, 10.9, self.ME)], seg)
        self.assertEqual([x["word"] for x in got], ["boss", "fight"])
        self.assertFalse(any("speaker" in x for x in got))

    def test_custom_word_can_name_its_speaker(self):
        """A fourth item names the speaker, for hand-written lines that should keep a friend's colour."""
        seg = {"start": 10.0, "end": 14.0, "words": [[10.0, 10.4, "I", self.FRIEND], [10.5, 10.9, "need"]]}
        got = self.plan_words([line(10.0, 10.9, self.ME)], seg)
        self.assertEqual((got[0]["speaker"], got[0]["sure"]), (self.FRIEND, True))
        self.assertNotIn("speaker", got[1])


if __name__ == "__main__":
    unittest.main()


class HookFit(unittest.TestCase):
    """The hook is at most 2 lines: a hook that doesn't fit gets a smaller font (my feedback, 2026-11-06)."""

    def test_short_hook_keeps_the_size(self):
        self.assertEqual(captions.hook_fit_size("Dit is *echt* gek", 130), 130)

    def test_long_hook_shrinks_to_two_lines(self):
        hook = "Bro probeert de *LEEUW* weg te halen..."
        self.assertGreater(captions.hook_lines(hook, 130), 2)
        size = captions.hook_fit_size(hook, 130)
        self.assertLess(size, 130)
        self.assertLessEqual(captions.hook_lines(hook, size), 2)

    def test_longer_hook_gets_smaller(self):
        a = captions.hook_fit_size("Bro probeert de *LEEUW* weg te halen...", 130)
        b = captions.hook_fit_size("Bro probeert de *LEEUW* weg te halen en dat gaat helemaal mis", 130)
        self.assertLess(b, a)

    def test_ass_sets_the_fitted_size_on_the_hook(self):
        text = ass_text(CLIP_WORDS, hook="Bro probeert de *LEEUW* weg te halen...")
        line = next(l for l in text.splitlines() if l.startswith("Dialogue") and "LEEUW" in l)
        size = captions.hook_fit_size("Bro probeert de *LEEUW* weg te halen...", 130)
        self.assertIn("\\fs" + str(size), line)


class OutroPosition(unittest.TestCase):
    def test_default_lower_third_and_custom_y(self):
        self.assertIn(f"\pos(540,{captions.OUTRO_Y})", ass_text(CLIP_WORDS, outro={"start": 7.0}))
        self.assertIn("\pos(540,960)", ass_text(CLIP_WORDS, outro={"start": 7.0, "y": 960}))
