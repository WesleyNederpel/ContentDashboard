"""vodsignals: per-second stream signals, peaks and candidate spans (part 1 of the stream clipper).

Every series is a numpy array with one bin per second (`ceil(duration)` long). The functions are pure
except `audio_series`, which makes one ffmpeg call. Constant or empty input (dead air, DMCA-muted
stretches, a stream without viewer clips) never gives NaN, a division by zero or a fake peak.
"""
import math
import os
import re
import uuid

import numpy as np

from common import FFMPEG, run, temp_dir

SMOOTH = 5            # moving average of the combined score (seconds)
PEAK_GAP = 10         # peaks at least this far apart (seconds)
ABS_THRESHOLD = 2.0   # a peak is never lower than this combined score
PERCENTILE = 95       # ... nor lower than this percentile of the stream's own score
MERGE_GAP = 45        # peaks this close always belong together
TOPIC_GAP = 120       # peaks this close belong together when they talk about the same thing
TOPIC_JACCARD = 0.2   # content-word overlap that counts as "the same thing"
SETUP = 20            # the span starts this much before its first peak
TAIL = 8              # the span ends this much after its last peak
TOPIC_WINDOW = 30     # transcript seconds around a peak that tell its topic
END_EXTRA = 15        # the end may move to the end of its segment, at most this far
TEXT_MAX = 400
AUDIO_FLOOR = -120.0  # dB value for digital silence / muted stretches / bins the audio doesn't reach
CLIP_Z = 3.0          # z of one viewer clip in a second; two or more reach the cap of 6
Z_MAX = 6.0
WORD_RATE_WINDOW = 5  # seconds for the speech-rate bonus
WORD_RATE_FACTOR = 2.0
CHAT_DELAY = 7        # chat types this many seconds after the moment it reacts to
CHAT_WINDOW = 10      # rolling sum of chat weight (seconds)
REACTION_BONUS = 2.0  # extra weight of a message that holds a reaction token
# chat reactions (lowercase tokens): laughing emotes, clip requests, shock
REACTION_TOKENS = {
    "kekw", "kekl", "keklaugh", "lul", "lulw", "omegalul", "icant", "lmao", "lmfao", "lol", "xd", "xdd",
    "clip", "!clip", "pepelaugh", "pog", "pogchamp", "poggers", "pogu", "monkas", "wtf", "omg", "dead",
}
_LAUGH = re.compile(r"^(ha){2,}h?$|^(he){2,}h?$")
_QUESTIONS = re.compile(r"\?{3,}")


# Dutch + English exclamations and swear words (lowercase). Swearing counts as a reaction; slurs never
# belong in this list.
REACTION_WORDS = {
    "nee", "neenee", "nou", "wat", "wtf", "what", "no", "nope", "yes", "yess", "ja", "jaa", "oh", "ooh", "ohh",
    "wow", "whoa", "holy", "omg", "oeh", "oei", "oef", "help", "echt", "haha", "hahaha", "lol", "lmao", "jezus",
    "jeetje", "gadver", "godver", "godverdomme", "verdomme", "verdorie", "tering", "kut", "shit", "fuck",
    "fucking", "damn", "dammit", "hell", "crap", "bullshit",
}

_STOPWORDS = {
    # Dutch
    "dit", "dat", "die", "deze", "dus", "maar", "want", "ook", "nog", "niet", "wel", "geen", "naar", "voor",
    "met", "van", "uit", "ben", "bent", "heb", "heeft", "hebben", "zijn", "word", "wordt", "worden", "kan",
    "kun", "moet", "mijn", "jouw", "haar", "onze", "hier", "daar", "even", "gewoon", "echt", "zeg", "ging",
    "gaat", "gaan", "dan", "toen", "weer", "veel", "meer", "heel", "zeer", "alles", "alle", "nou", "jij",
    "ze", "we", "wij", "ons", "mij", "hem", "hun", "zich", "waar", "wie", "hoe", "welke", "elke", "iets",
    "niets", "nooit", "altijd", "misschien", "eigenlijk", "zoals", "omdat", "terwijl", "toch", "zou", "zouden",
    "kunnen", "willen", "wil", "wilt", "doen", "doet", "deed", "komt", "komen", "kwam", "weet", "weten",
    # English
    "this", "that", "with", "have", "from", "they", "what", "your", "just", "like", "then", "than", "them",
    "there", "here", "were", "will", "would", "could", "should", "about", "into", "also", "very", "when",
    "where", "which", "while", "because", "really", "going", "gonna", "been", "being", "does", "doing",
}


def _bins(duration):
    """Number of 1-second bins for a stream of `duration` seconds (0 for anything unusable)."""
    try:
        d = float(duration)
    except (TypeError, ValueError):
        return 0
    return int(math.ceil(d)) if math.isfinite(d) and d > 0 else 0


def _norm_word(w):
    return re.sub(r"[^\w]+", "", str(w).lower())


def _rolling_sum(x, width):
    """Centred rolling sum over `width` bins (zero outside the series); same length as x."""
    if len(x) == 0:
        return x.copy()
    full = np.convolve(x, np.ones(width))
    lead = width - 1 - width // 2  # bins i-width//2 .. i+lead
    return full[lead:lead + len(x)]


def audio_series(audio, duration):
    """RMS level in dB per second via ffmpeg astats (1 s windows). Digital silence counts as -120 dB; bins
    the audio doesn't reach stay at -120 dB. Only the per-window metadata is read, never raw samples."""
    n = _bins(duration)
    out = np.full(n, AUDIO_FLOOR)
    if n == 0:
        return out
    work = temp_dir("vodsignals")
    name = f"rms-{os.getpid()}-{uuid.uuid4().hex[:8]}.txt"
    path = work / name
    try:
        run([FFMPEG, "-hide_banner", "-nostats", "-i", audio, "-map", "0:a", "-af",
             "aresample=16000,asetnsamples=n=16000:p=0,astats=metadata=1:reset=1,"
             f"ametadata=print:key=lavfi.astats.Overall.RMS_level:file={name}", "-f", "null", "-"],
            capture=True, cwd=work)
        idx = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("frame:"):
                m = re.search(r"pts_time:(-?[\d.]+)", line)
                idx = int(round(float(m.group(1)))) if m else None
            elif "RMS_level=" in line and idx is not None:
                try:
                    v = float(line.split("=", 1)[1])
                except ValueError:
                    v = AUDIO_FLOOR
                if not math.isfinite(v):
                    v = AUDIO_FLOOR
                if 0 <= idx < n:
                    out[idx] = max(v, AUDIO_FLOOR)
    finally:
        path.unlink(missing_ok=True)
    return out


def word_series(transcript, duration):
    """Transcript signal: +1 per reaction word at its time, +1 per second where the 5 s word rate is more
    than 2x the median rate of the seconds that have speech (so silence can't make every word a peak)."""
    n = _bins(duration)
    reactions = np.zeros(n)
    counts = np.zeros(n)
    for seg in (transcript or {}).get("segments", []):
        for w in seg.get("words") or []:
            i = int(w.get("start", 0))
            if not 0 <= i < n:
                continue
            counts[i] += 1
            if _norm_word(w.get("word", "")) in REACTION_WORDS:
                reactions[i] += 1
    rate = _rolling_sum(counts, WORD_RATE_WINDOW)
    speaking = rate[rate > 0]
    fast = np.zeros(n)
    if len(speaking):
        fast[rate > WORD_RATE_FACTOR * float(np.median(speaking))] = 1.0
    return reactions + fast


def clip_series(clips, duration):
    """+1 over [offset, offset + duration] for every viewer clip."""
    n = _bins(duration)
    diff = np.zeros(n + 1)
    for c in clips or []:
        try:
            a, d = float(c["offset"]), float(c.get("duration") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(a) and math.isfinite(d)):
            continue
        lo = max(0, int(a))
        hi = min(n - 1, int(a + max(d, 0.0)))
        if lo <= hi:
            diff[lo] += 1
            diff[hi + 1] -= 1
    return np.cumsum(diff)[:n]


def is_reaction(text):
    """A chat message that reacts: a reaction token (KEKW, !clip ...), a laugh (hahaha) or 3+ question marks."""
    text = str(text or "")
    if _QUESTIONS.search(text):
        return True
    for tok in text.lower().split():
        if tok in REACTION_TOKENS or _LAUGH.match(_norm_word(tok)):
            return True
    return False


def chat_series(messages, duration):
    """Chat signal: weight 1 per message (+REACTION_BONUS for a reaction), placed CHAT_DELAY s earlier (where
    the stream was when chat reacted; clamped at 0), as a centred CHAT_WINDOW-second rolling sum."""
    n = _bins(duration)
    x = np.zeros(n)
    for t, text in messages or []:
        try:
            i = int(math.floor(float(t) - CHAT_DELAY))
        except (TypeError, ValueError):
            continue
        i = max(0, i)
        if i < n:
            x[i] += 1.0 + (REACTION_BONUS if is_reaction(text) else 0.0)
    return _rolling_sum(x, CHAT_WINDOW)


def robust_z(x, floor=None):
    """(x - median) / (1.4826 * MAD + 1e-6), clipped to [0, 6]. Always finite; constant or empty input gives zeros.

    Sparse series (median and MAD both 0, e.g. viewer clips in a quiet stream): the MAD of the non-zero deviations is
    used instead, so a 4-clip bin still outranks a 1-clip bin instead of both saturating at 6.
    With `floor`, median and MAD come from the bins above the floor only (muted stretches don't set the
    baseline) and the floor bins get z 0."""
    x = np.nan_to_num(np.asarray(x, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
    if x.size == 0:
        return x
    live = x > floor if floor is not None else np.ones(x.shape, dtype=bool)
    z = np.zeros(x.shape)
    if not live.any():
        return z
    base = x[live]
    med = float(np.median(base))
    dev = np.abs(base - med)
    mad = float(np.median(dev))
    if mad == 0 and (dev > 0).any():
        mad = float(np.median(dev[dev > 0]))
    z[live] = np.clip((base - med) / (1.4826 * mad + 1e-6), 0.0, Z_MAX)
    return z


def signal_z(kind, series):
    """The z series of one signal: viewer clips are 3 per clip in that second (cap 6), audio ignores the
    muted/floor bins in its baseline, everything else is robust_z."""
    if kind == "clips":
        x = np.nan_to_num(np.asarray(series, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
        return np.clip(CLIP_Z * x, 0.0, Z_MAX)
    return robust_z(series, floor=AUDIO_FLOOR if kind == "audio" else None)


def _moving_average(x, width):
    if len(x) == 0:
        return x
    k = np.ones(width)
    return np.convolve(x, k, mode="same") / np.convolve(np.ones(len(x)), k, mode="same")


def combine(series, weights):
    """Weighted sum of robust_z of the series that are present (None skipped), smoothed over SMOOTH s."""
    present = {k: s for k, s in series.items() if s is not None}
    n = max((len(s) for s in present.values()), default=0)
    total = np.zeros(n)
    for k, s in present.items():
        z = signal_z(k, s)
        total[:len(z)] += float(weights.get(k, 1.0)) * z[:n]
    return _moving_average(total, SMOOTH)


def find_peaks(score):
    """Local maxima >= max(95th percentile, ABS_THRESHOLD), at least PEAK_GAP apart (stronger wins)."""
    score = np.nan_to_num(np.asarray(score, dtype=float))
    n = len(score)
    if n == 0 or float(score.max()) == float(score.min()):
        return []
    threshold = max(float(np.percentile(score, PERCENTILE)), ABS_THRESHOLD)
    cands = [i for i in range(n)
             if score[i] >= threshold
             and (i == 0 or score[i] > score[i - 1])
             and (i == n - 1 or score[i] >= score[i + 1])]
    kept = []
    for i in sorted(cands, key=lambda i: (-score[i], i)):
        if all(abs(i - j) >= PEAK_GAP for j in kept):
            kept.append(i)
    return sorted(kept)


def _segments(transcript):
    return (transcript or {}).get("segments") or []


def _topic(transcript, t):
    """Content words of the transcript within TOPIC_WINDOW s around second t."""
    lo, hi = t - TOPIC_WINDOW / 2, t + TOPIC_WINDOW / 2
    words = set()
    for s in _segments(transcript):
        if s["end"] > lo and s["start"] < hi:
            for w in re.findall(r"\w+", s["text"].lower()):
                if len(w) >= 4 and w not in _STOPWORDS and not w.isdigit():
                    words.add(w)
    return words


def _jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _span(peaks, transcript, total):
    """(start, end) of a group of peaks, with start moved back to the start of its segment and end on to the
    end of its segment (at most END_EXTRA s further), clamped to [0, total]."""
    segs = _segments(transcript)
    start = max(0.0, float(peaks[0] - SETUP))
    for s in segs:
        if s["start"] <= start < s["end"]:
            start = float(s["start"])
            break
    end = float(peaks[-1] + TAIL)
    for s in segs:
        if s["start"] <= end <= s["end"]:
            end = min(float(s["end"]), end + END_EXTRA)
            break
    return max(0.0, start), min(float(total), end)


def span_fields(start, end, score, zs, transcript):
    """{signals, score, text} of the span [start, end]: the max of each z series and of the combined score over
    the span's whole seconds, and its transcript text (cut to TEXT_MAX). `zs` = {kind: signal_z(kind, series)}."""
    score = np.asarray(score, dtype=float)
    lo, hi = int(math.floor(start)), int(math.ceil(end))
    window = score[lo:hi + 1]
    sc = float(window.max()) if window.size else 0.0
    signals = {}
    for k, z in zs.items():
        part = z[lo:hi + 1]
        signals[k] = round(float(part.max()), 1) if part.size else 0.0
    text = " ".join(s["text"].strip() for s in _segments(transcript)
                    if s["end"] > start and s["start"] < end).strip()[:TEXT_MAX]
    return {"signals": signals, "score": round(sc, 2), "text": text}


def build_candidates(score, peaks, series, transcript, max_span=300, max_candidates=40):
    """Merge peaks into spans (<= MERGE_GAP apart, or <= TOPIC_GAP apart on the same topic, never past
    max_span), snap the edges to transcript segments, keep the max_candidates best by score and number
    them c01... by time."""
    score = np.asarray(score, dtype=float)
    total = len(score)
    peaks = sorted(int(p) for p in peaks)
    if not peaks:
        return []
    topics = {}

    def topic(p):
        if p not in topics:
            topics[p] = _topic(transcript, p)
        return topics[p]

    groups = [[peaks[0]]]
    for p in peaks[1:]:
        g = groups[-1]
        gap = p - g[-1]
        near = gap <= MERGE_GAP or (gap <= TOPIC_GAP and _jaccard(topic(g[-1]), topic(p)) >= TOPIC_JACCARD)
        if near:
            a, b = _span(g + [p], transcript, total)
            near = b - a <= max_span
        if near:
            g.append(p)
        else:
            groups.append([p])

    zs = {k: signal_z(k, s) for k, s in series.items() if s is not None}
    cands = []
    for g in groups:
        start, end = _span(g, transcript, total)
        end = min(end, start + max_span)
        cands.append({"start": round(start, 3), "end": round(end, 3), "peaks": list(g),
                      **span_fields(start, end, score, zs, transcript)})
    cands.sort(key=lambda c: -c["score"])
    cands = sorted(cands[:max_candidates], key=lambda c: c["start"])
    out = []
    for i, c in enumerate(cands, 1):
        out.append({"id": f"c{i:02d}", **c})
    return out


def add_silences(candidates, silences):
    """candidate["silences"] = [[s, e], ...] clipped to the span; `silences` = [(start, end or None)]
    as prep.silences returns them (an open end runs to the end of the span)."""
    for c in candidates:
        found = []
        for s, e in silences or []:
            a = max(float(s), c["start"])
            b = c["end"] if e is None else min(float(e), c["end"])
            if b > a:
                found.append([round(a, 3), round(b, 3)])
        c["silences"] = found


def curve(score, step=10):
    """Max of the score per `step` seconds, 2 decimals (the timeline's activity curve)."""
    score = np.nan_to_num(np.asarray(score, dtype=float))
    return [round(float(score[i:i + step].max()), 2) for i in range(0, len(score), step)]
