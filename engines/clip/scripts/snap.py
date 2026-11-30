"""Snap segment edges to the gap between spoken lines, so a cut never lands mid-word.

    from snap import snap_segments
    log = snap_segments(plan["segments"], words_by_src, speakers_by_src)   # moves start/end in place

words_by_src maps a segment's "src" string to the words of that source: [{"start","end","word"}, ...]
in source time (transcribe.words_of(transcript)). A segment with its own "words" key
([[start, end, "word"], ...], game dialogue) uses those instead, and has no speakers.
speakers_by_src maps "src" to the lines from speakers.identify(): [{"start","end","speaker",...}].

Skipped: "tease" segments, "snap": false (on the segment, or enabled=False for the whole plan, which is
how the plan-level "snap": false is passed), and sources without words.
The returned lines are the cut plan: "seg 2 start 12.40 -> 12.33", "WARNING: seg 3 end 17.30 is inside 'Holy'".
"""
import bisect

CUT_LEAD = 0.05   # a cut lands this long before the next line starts
SNAP_MAX = 0.4    # an edge further than this from every cut point stays where it is
MIN_SEG = 0.3     # a move that leaves a segment shorter than this (or flips it) is not made
PAUSE = 0.25      # a pause between two words this long is a place to cut
JOIN = 0.1        # segment n ends and n+1 starts this close in one source: a jump cut, both edges meet
SENTENCE_END = (".", "!", "?", "…")
CLOSERS = "\"')]»”’ "  # a closing quote after the full stop still ends the sentence
EPS = 1e-9
ON_CUT = 0.01     # an output time this close to a cut counts as being on it (remap_output_time)


def _as_words(raw):
    return [{"start": float(s), "end": float(e), "word": w} for s, e, w in raw]


def _speaker_at(lines, starts, t):
    k = bisect.bisect_right(starts, t) - 1
    if k >= 0 and lines[k]["end"] >= t:
        return lines[k].get("speaker")
    return None


def cut_points(words, speakers=None):
    """Source times where a cut is clean: one per boundary between consecutive words.

    A boundary is where the previous word ends in . ! ? … or the pause is at least PAUSE, or the speaker
    changes (a word's speaker is the speaker of the line containing its middle; no line = no speaker, and
    a change only counts when both words have one). The point is the next word's start - CUT_LEAD, or the
    middle of the gap when that would fall before the previous word's end.
    """
    ws = sorted(words, key=lambda w: (w["start"], w["end"]))
    who = [None] * len(ws)
    if speakers:
        lines = sorted(speakers, key=lambda l: l["start"])
        starts = [l["start"] for l in lines]
        who = [_speaker_at(lines, starts, (w["start"] + w["end"]) / 2) for w in ws]
    points = set()
    for k in range(1, len(ws)):
        prev, nxt = ws[k - 1], ws[k]
        ends = prev["word"].rstrip(CLOSERS).endswith(SENTENCE_END)
        pause = round(nxt["start"] - prev["end"], 3) >= PAUSE
        changed = who[k - 1] is not None and who[k] is not None and who[k - 1] != who[k]
        if not (ends or pause or changed):
            continue
        p = nxt["start"] - CUT_LEAD
        if p < prev["end"]:
            p = (prev["end"] + nxt["start"]) / 2
        points.add(round(p, 3))
    return sorted(points)


def _nearest(points, x, limit):
    """The point closest to x, or None when none is within limit."""
    k = bisect.bisect_left(points, x)
    best = None
    for p in points[max(0, k - 1):k + 1]:
        if abs(p - x) <= limit + EPS and (best is None or abs(p - x) < abs(best - x)):
            best = p
    return best


def _word_around(words, starts, t):
    """The word that t falls strictly inside, or None."""
    k = bisect.bisect_right(starts, t) - 1
    for w in words[max(0, k - 1):k + 1]:
        if w["start"] + EPS < t < w["end"] - EPS:
            return w
    return None


def _prepare(seg, words_by_src, speakers_by_src, cache):
    """(words, starts, points) for a segment that may be snapped, else None."""
    if seg.get("tease") or seg.get("snap") is False:
        return None
    if seg.get("words"):
        words, speakers = _as_words(seg["words"]), None
        key = None
    else:
        words, speakers = words_by_src.get(seg["src"]), speakers_by_src.get(seg["src"])
        key = seg["src"]
    if not words:
        return None
    if key is not None and key in cache:
        return cache[key]
    words = sorted(words, key=lambda w: (w["start"], w["end"]))
    out = (words, [w["start"] for w in words], cut_points(words, speakers))
    if key is not None:
        cache[key] = out
    return out


def snap_segments(segments, words_by_src, speakers_by_src=None, enabled=True):
    """Move each segment's start/end (in place) to the nearest cut point within SNAP_MAX.

    A move that would leave a segment under MIN_SEG, or flip it, is not made (WARNING). Where segment n
    ends and n+1 starts within JOIN of each other in one source (a jump cut), both edges go to the same
    point, or neither moves. An edge that finishes inside a word gets a WARNING. Returns the cut-plan lines.
    """
    if not enabled:
        return []
    words_by_src, speakers_by_src = words_by_src or {}, speakers_by_src or {}
    cache = {}
    info = [_prepare(s, words_by_src, speakers_by_src, cache) for s in segments]
    lines = [[] for _ in segments]
    done = set()

    def blocked(j, side, target):
        seg = segments[j]
        a, b = (target, float(seg["end"])) if side == "start" else (float(seg["start"]), target)
        return b - a < MIN_SEG - EPS

    for i, seg in enumerate(segments):
        if info[i] is None:
            continue
        points = info[i][2]
        for side in ("start", "end"):
            if (i, side) in done:
                continue
            value = float(seg[side])
            edges, target = [(i, side)], _nearest(points, value, SNAP_MAX)
            nxt = segments[i + 1] if i + 1 < len(segments) else None
            if (side == "end" and nxt is not None and info[i + 1] is not None and nxt["src"] == seg["src"]
                    and abs(float(nxt["start"]) - value) <= JOIN):
                other = float(nxt["start"])
                target = _nearest(points, (value + other) / 2, SNAP_MAX)
                if target is not None and (abs(target - value) > SNAP_MAX or abs(target - other) > SNAP_MAX):
                    target = None
                edges.append((i + 1, "start"))
                done.add((i + 1, "start"))
            if target is None:
                continue
            moving = [(j, s) for j, s in edges if abs(float(segments[j][s]) - target) > EPS]
            stuck = [(j, s) for j, s in moving if blocked(j, s, target)]
            if stuck:
                for j, s in stuck:
                    lines[j].append(f"WARNING: seg {j + 1} {s} {float(segments[j][s]):.2f} not moved to "
                                    f"{target:.2f} (segment would be shorter than {MIN_SEG} s)")
                continue
            for j, s in moving:
                lines[j].append(f"seg {j + 1} {s} {float(segments[j][s]):.2f} -> {target:.2f}")
                segments[j][s] = target

    for i, seg in enumerate(segments):
        if info[i] is None:
            continue
        words, starts, _ = info[i]
        for side in ("start", "end"):
            w = _word_around(words, starts, float(seg[side]))
            if w is not None:
                lines[i].append(f"WARNING: seg {i + 1} {side} {float(seg[side]):.2f} is inside '{w['word']}'")
    return [line for per_seg in lines for line in per_seg]


def remap_output_time(t, old, new):
    """An output time (seconds in the finished video) placed against the timeline `old`, as the same moment
    in the timeline `new`. Both are lists of {"offset", "start", "end"} for the same segments (build_timeline
    entries), `new` being `old` after snap_segments moved the edges.

    A time on a cut (within ON_CUT of a segment's offset) stays on that cut. Any other time keeps its source
    moment: it is mapped to (segment, source time) and back; where snapping removed that stretch it goes to
    the nearest kept point (the segment's new start or end). A time past the end shifts with the total length.
    """
    t = float(t)
    for o, n in zip(old, new):
        if abs(t - o["offset"]) <= ON_CUT:
            return t if o["offset"] == n["offset"] else round(n["offset"], 4)
    for o, n in zip(old, new):
        dur = o["end"] - o["start"]
        if o["offset"] <= t < o["offset"] + dur:
            shift = (n["offset"] - o["offset"]) + (o["start"] - n["start"])
            src = o["start"] + (t - o["offset"])
            if src < n["start"]:
                return round(n["offset"], 4)
            if src > n["end"]:
                return round(n["offset"] + n["end"] - n["start"], 4)
            return round(t + shift, 4) if shift else t
    if old and t >= old[-1]["offset"] + old[-1]["end"] - old[-1]["start"]:
        delta = (new[-1]["offset"] + new[-1]["end"] - new[-1]["start"])             - (old[-1]["offset"] + old[-1]["end"] - old[-1]["start"])
        return round(t + delta, 4) if delta else t
    return t
