"""Sentences, repeated takes and spoken editing commands from a word-level transcript.

    sentences(words, src)  -> sentence dicts, built from word times (segment times are unreliable)
    command(sentence)      -> why a sentence is an instruction to the editor, or None
    group_takes(sents)     -> sentences grouped per take, with the one to keep ("pick")
"""
import difflib
import re

GAP = 0.7  # seconds of silence between two words that starts a new sentence
SIMILAR = 0.75  # SequenceMatcher ratio at which two sentences are takes of the same line
ENGLISH_SHARE = 0.5  # share of English-only words that makes a sentence an instruction

CUT_WORDS = ("cut", "knip")  # these drop the group before them
PICK_PHRASES = ("goeie", "die was goed")  # these pick the member before them
# Spoken editing keywords (words or phrases), in the order they are tried.
KEYWORDS = ("knip", "cut", "opnieuw", "nog een keer", "goeie", "die was goed", "notitie")
# Keywords that are plain English; a Dutch sentence containing one still counts.
EN_KEYWORDS = ("add", "put", "after", "before", "wherever")
# Phrases about the video itself; bare "zin", "bit", "video" are ordinary words.
META = ("in the video", "the video", "sentence", "this bit", "that bit",
        "deze zin", "die zin", "dat stukje", "dit stukje")
ENGLISH = frozenset("""the this i just want to add a after put it you think best everything cut bit
so guess or wherever more little video sentence""".split())


def norm(word):
    """Lowercase word without punctuation or the space Whisper sometimes glues on."""
    return re.sub(r"[^\w]", "", word.lower())


def norm_words(sentence):
    return [n for n in (norm(w["word"]) for w in sentence["words"]) if n]


def _ends_sentence(word):
    w = word.strip()
    return w.endswith((".", "?", "!")) and not w.endswith(("...", ".."))


def _sentence(chunk, src):
    return {"src": src, "start": chunk[0]["start"], "end": chunk[-1]["end"],
            "text": " ".join(w["word"].strip() for w in chunk), "words": chunk}


def sentences(words, src):
    """Split after .?! or at a gap > GAP between words."""
    out, chunk = [], []
    for i, word in enumerate(words):
        chunk.append(word)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or _ends_sentence(word["word"]) or nxt["start"] - word["end"] > GAP:
            out.append(_sentence(chunk, src))
            chunk = []
    return out


def _has(words, phrase):
    p = phrase.split()
    return any(words[i:i + len(p)] == p for i in range(len(words) - len(p) + 1))


def command(sentence):
    """Reason ("keyword: <kw>", "english", "meta") the sentence is an instruction, or None."""
    words = norm_words(sentence)
    for kw in KEYWORDS:
        if _has(words, kw):
            return f"keyword: {kw}"
    if words and sum(w in ENGLISH for w in words) / len(words) >= ENGLISH_SHARE:
        return "english"
    for kw in EN_KEYWORDS:
        if _has(words, kw):
            return f"keyword: {kw}"
    if any(_has(words, phrase) for phrase in META):
        return "meta"
    return None


def _same_take(words, member_words):
    short, long_ = sorted((words, member_words), key=len)
    if len(short) >= 2 and long_[:len(short)] == short:  # restart / false start
        return True
    return difflib.SequenceMatcher(None, member_words, words).ratio() >= SIMILAR


def group_takes(sents):
    """Group repeated takes in order of first appearance; command sentences are not members.

    A sentence joins the most recent open group it resembles (one is a word-prefix of the
    other, or ratio >= SIMILAR). cut/knip drops the group touched last (pick None); "dit was de goeie"
    pins the member before it. Default pick is the last member.
    """
    groups, last, pinned = [], None, set()
    for s in sents:
        reason = command(s)
        if reason:
            kw = reason.removeprefix("keyword: ")
            if last is not None and last["pick"] is not None:
                if kw in CUT_WORDS:
                    last["pick"] = None
                    last = None
                elif kw in PICK_PHRASES:
                    last["pick"] = len(last["sentences"]) - 1
                    pinned.add(id(last))
            continue
        words = norm_words(s)
        home = next((g for g in reversed(groups) if g["pick"] is not None
                     and any(_same_take(words, norm_words(m)) for m in g["sentences"])), None)
        if home is None:
            home = {"sentences": [], "pick": 0}
            groups.append(home)
        home["sentences"].append(s)
        if id(home) not in pinned:
            home["pick"] = len(home["sentences"]) - 1
        last = home
    return groups
