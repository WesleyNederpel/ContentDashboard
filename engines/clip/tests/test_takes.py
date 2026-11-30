"""Tests for takes.py: sentences from words, takes grouped, spoken editing commands.

    python -m unittest tests.test_takes -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import takes  # noqa: E402

STEP = 0.3  # seconds between word starts
LEN = 0.25  # seconds a word lasts


def w(text, t0=0.0):
    """Synthetic Whisper words for `text`, one every STEP seconds from t0."""
    return [{"start": t0 + i * STEP, "end": t0 + i * STEP + LEN, "word": word}
            for i, word in enumerate(text.split())]


def sents(*parts):
    """Sentences for consecutive utterances `parts`, a 2 s pause between them."""
    words, t = [], 0.0
    for text in parts:
        ws = w(text, t)
        words += ws
        t = ws[-1]["end"] + 2.0
    return takes.sentences(words, "clip.mp4")


class SentencesTest(unittest.TestCase):
    def test_split_on_punctuation_and_gap(self):
        a = w("Bounty SMP. Ik doe mee", 0.0)
        b = w("vanaf 1 november", a[-1]["end"] + 1.0)
        out = takes.sentences(a + b, "clip.mp4")
        self.assertEqual([s["text"] for s in out], ["Bounty SMP.", "Ik doe mee", "vanaf 1 november"])
        self.assertEqual(out[0]["start"], a[0]["start"])
        self.assertEqual(out[0]["end"], a[1]["end"])
        self.assertEqual(out[1]["start"], a[2]["start"])
        self.assertEqual(out[1]["end"], a[-1]["end"])
        self.assertEqual(out[2]["start"], b[0]["start"])
        self.assertEqual(out[2]["end"], b[-1]["end"])
        self.assertEqual({s["src"] for s in out}, {"clip.mp4"})
        self.assertEqual(len(out[1]["words"]), 3)

    def test_small_gap_does_not_split(self):
        ws = w("Ik doe mee", 0.0) + w("vanaf nu", 0.9 + 0.2)  # gap 0.45 s
        self.assertEqual(len(takes.sentences(ws, "c")), 1)

    def test_ellipsis_does_not_split(self):
        out = sents("Dit is een SMP waar... Jezus, dat is veel SMP.")
        self.assertEqual(len(out), 1)

    def test_leading_space_is_stripped(self):
        out = takes.sentences(w(" Hallo wereld."), "c")
        self.assertEqual(out[0]["text"], "Hallo wereld.")


class CommandTest(unittest.TestCase):
    def cmd(self, text):
        return takes.command(sents(text)[0])

    def test_english_command(self):
        self.assertEqual(self.cmd("So I guess add this after the sentence."), "english")
        self.assertEqual(self.cmd("I just want to add a little bit more to the opdrachten"), "english")
        self.assertEqual(self.cmd("Or just put it wherever you think is best."), "english")
        self.assertIsNone(self.cmd("Dit is geen hardcore server"))

    def test_keyword_command(self):
        self.assertTrue(takes.command(sents("Cut. Everything.")[0]).startswith("keyword"))
        self.assertEqual(self.cmd("Knip."), "keyword: knip")
        self.assertEqual(self.cmd("Doe dit nog een keer."), "keyword: nog een keer")
        self.assertEqual(self.cmd("Plak dit maar before de intro."), "keyword: before")
        self.assertEqual(self.cmd("Dit was een notitie voor mezelf."), "keyword: notitie")

    def test_dutch_keyword_beats_english(self):
        self.assertEqual(self.cmd("Cut."), "keyword: cut")
        self.assertEqual(self.cmd("Cut everything."), "keyword: cut")

    def test_meta_command(self):
        self.assertEqual(self.cmd("Dit stukje komt aan het begin van de opname."), "meta")
        self.assertEqual(self.cmd("Deze zin moet anders."), "meta")

    def test_bare_meta_words_are_not_commands(self):
        for text in ("Ik heb er echt zin in.", "Een stukje kaas.", "Dit is mijn eerste video op Twitch."):
            self.assertIsNone(self.cmd(text), text)

    def test_normal_dutch_is_not_a_command(self):
        for text in ("Bounty SMP.",
                     "Met 49 andere streamers ga ik strijden in de Bounty SMP.",
                     "Haal je hem niet binnen de tijdslimiet, dan krijg je consequenties.",
                     "Op die manier gaan wij dus zoveel mogelijk opdrachten proberen te voltooien."):
            self.assertIsNone(self.cmd(text), text)


class GroupTakesTest(unittest.TestCase):
    def test_restart_grouped(self):
        ss = sents("Bounty SMP.", "Ik doe mee vanaf 1 november.",
                   "Bounty SMP.", "Met 49 andere streamers ga ik strijden.")
        self.assertEqual(len(ss), 4)
        groups = takes.group_takes(ss)
        bounty = [g for g in groups if ss[0] in g["sentences"]]
        self.assertEqual(len(bounty), 1)
        g = bounty[0]
        self.assertEqual(g["sentences"], [ss[0], ss[2]])
        self.assertEqual(g["sentences"][g["pick"]], ss[2])
        self.assertEqual(len(groups), 3)

    def test_similar_sentences_group_by_ratio(self):
        ss = sents("We spelen vanaf zondag samen met 49 streamers.",
                   "Vanaf zondag spelen we samen met 49 streamers.")
        groups = takes.group_takes(ss)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["pick"], 1)

    def test_parallel_sentences_are_not_takes(self):
        ss = sents("Haal je deze opdracht binnen de tijdslimiet, dan krijg jij een beloning.",
                   "Haal je hem niet binnen de tijdslimiet, dan krijg je consequenties.")
        self.assertEqual([len(g["sentences"]) for g in takes.group_takes(ss)], [1, 1])

    def test_false_start_is_prefix_of_restart(self):
        ss = sents("Bounty SMP", "Bounty SMP met 49 andere streamers ga ik strijden.")
        (g,) = takes.group_takes(ss)
        self.assertEqual(g["pick"], 1)

    def test_one_word_prefix_is_not_a_take(self):
        ss = sents("Bounty.", "Bounty SMP is geweldig.")
        self.assertEqual(len(takes.group_takes(ss)), 2)

    def test_unrelated_sentences_stay_apart(self):
        ss = sents("Dit is geen hardcore server.", "Haal je hem niet binnen de tijdslimiet.")
        self.assertEqual([len(g["sentences"]) for g in takes.group_takes(ss)], [1, 1])

    def test_cut_drops_previous(self):
        ss = sents("Dit is een SMP waar... Jezus, dat is al heel veel SMP.", "Cut. Everything.")
        groups = takes.group_takes(ss)
        self.assertEqual(len(groups), 1)
        self.assertIsNone(groups[0]["pick"])
        self.assertEqual(groups[0]["sentences"], [ss[0]])
        for s in ss[1:]:
            self.assertNotIn(s, groups[0]["sentences"])

    def test_cut_only_drops_the_group_before_it(self):
        ss = sents("Haal je hem niet binnen de tijdslimiet.", "Dit is een SMP waar... jezus.", "Knip.")
        groups = takes.group_takes(ss)
        self.assertEqual([g["pick"] for g in groups], [0, None])

    def test_this_was_the_good_one(self):
        a = "Met 49 andere streamers ga ik strijden"
        b = "Met 49 andere streamers ga ik vechten"
        ss = sents(a, b, "dit was de goeie")
        (g,) = takes.group_takes(ss)
        self.assertEqual(len(g["sentences"]), 2)
        self.assertEqual(g["pick"], 1)
        ss = sents(a, "dit was de goeie", b)
        (g,) = takes.group_takes(ss)
        self.assertEqual(len(g["sentences"]), 2)
        self.assertEqual(g["pick"], 0)

    def test_die_was_goed(self):
        a = "Met 49 andere streamers ga ik strijden"
        b = "Met 49 andere streamers ga ik vechten"
        (g,) = takes.group_takes(sents(a, "Die was goed.", b))
        self.assertEqual(g["pick"], 0)

    def test_other_commands_are_never_members(self):
        ss = sents("Haal je hem niet binnen de tijdslimiet.", "So I guess add this after the sentence.")
        groups = takes.group_takes(ss)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["sentences"], [ss[0]])


if __name__ == "__main__":
    unittest.main()
