"""Claude reads the whole stream transcript and adds the moments the signals missed (notes/claude-picks-design.md).

    transcript(vod, page)   the transcript in pages of 30 minutes, the existing candidates marked
    add(vod, file)          Claude's extra spans [{start, end, why}] -> candidates x01, x02, ... (all or nothing)
    rescore / would_rank    the signals of a span, scored like a signal candidate, for a fair comparison

    python scripts/moments.py transcript <vod> [--page N]
    python scripts/moments.py add <vod> <extras.json>
"""
import json
import math
import time
from pathlib import Path

import numpy as np

import learning
import streams
import vod as vodlib
import vodsignals
from common import NOTES
from moments import MomentsError

PAGE = 1800          # seconds of stream per transcript page
MIN_SPAN = 5         # seconds; the most is settings' max_span
PLACE_ROOM = 10**9   # "no cap" for would_rank


def _hms(t):
    return vodlib._hms(t)


def load_transcript(state, work):
    """The transcript segments; refuses (naming the processor PC) where the transcript is not on this PC."""
    data = vodlib._read_json(Path(work) / "transcript" / "transcript.json")
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        where = state.get("processor") or "the processor PC"
        raise MomentsError(f"the transcript of stream {state['vod']} is not on this PC ({streams.this_pc() or '?'}): "
                           f"it was processed on {where}. Read it there.")
    return data["segments"]


def _page_count(duration):
    return max(1, math.ceil(float(duration or 0) / PAGE))


def _page_of(t, count):
    return min(count - 1, max(0, int(t // PAGE)))


def pages(segments, candidates, duration):
    """One text per PAGE seconds: header, `[h:mm:ss] text` per segment, start/end markers of every candidate."""
    count = _page_count(duration)
    events = []   # (time, order, page, line, is_speech): starts before speech at the same time, ends after
    for c in candidates:
        events.append((c["start"], 0, _page_of(c["start"], count),
                       f"── {c['id']} starts ({_hms(c['start'])}-{_hms(c['end'])}) ──", False))
        events.append((c["end"], 2, _page_of(max(c["end"] - 1e-6, 0), count), f"── {c['id']} ends ──", False))
    for s in segments:
        text = " ".join(str(s.get("text") or "").split())
        if text:
            events.append((float(s["start"]), 1, _page_of(float(s["start"]), count),
                           f"[{_hms(s['start'])}] {text}", True))
    events.sort(key=lambda e: (e[0], e[1]))
    out = []
    for n in range(count):
        lines = [e for e in events if e[2] == n]
        lo, hi = n * PAGE, min((n + 1) * PAGE, max(float(duration or 0), n * PAGE))
        body = [e[3] for e in lines]
        if not any(e[4] for e in lines):
            body.append("(no speech)")
        out.append("\n".join([f"page {n + 1}/{count}  {_hms(lo)}-{_hms(hi)}", ""] + body))
    return out


def _load_state(vod, data_dir):
    state = streams.load(vod, data_dir)
    if state is None:
        raise MomentsError(f"no stream {vod} in {data_dir}: run  python scripts/vod.py process {vod}  first")
    return state


def transcript(vod, page=None, data_dir=streams.DIR, work=None, learn_dir=None):
    """One page of the transcript (page 1 plus a line with the page count when page is None)."""
    vod = vodlib.vod_id_from(vod)
    state = _load_state(vod, data_dir)
    work = Path(work) if work is not None else streams.work_dir(vod)
    segments = load_transcript(state, work)
    try:
        learning.archive(vod, work, learn_dir)
    except OSError:
        pass   # the archive is retried on the next call; reading must not wait for OneDrive
    all_pages = pages(segments, state.get("candidates") or [], state.get("duration"))
    n = 1 if page is None else int(page)
    if not 1 <= n <= len(all_pages):
        raise MomentsError(f"page {n} does not exist: this stream has {len(all_pages)} pages")
    text = all_pages[n - 1] + "\n"
    if page is None:
        more = (f"read them all with --page 2..{len(all_pages)}" if len(all_pages) > 1 else "this is all of it")
        text += f"\n{len(all_pages)} pages: {more}\n"
    return text


def load_series(work, duration):
    """{audio, words, clips, chat} per-second series as the intake made them (clips rebuilt from clips.json,
    chat from chat.json; None when the stream has no chat)."""
    work = Path(work)
    try:
        with np.load(work / "signals.npz") as z:
            series = {k: (z[k] if k in z.files else None) for k in ("audio", "words")}
    except (OSError, ValueError) as e:
        raise MomentsError(f"the signals of this stream are not on this PC ({work / 'signals.npz'}): {e}") from e
    clips = vodlib._read_json(work / "clips.json")
    series["clips"] = vodsignals.clip_series(clips if isinstance(clips, list) else [], duration)
    chat = vodlib.load_chat(work)
    series["chat"] = None if chat is None else vodsignals.chat_series(chat, duration)
    return series


def overlap(a, b):
    return max(0.0, min(float(a[1]), float(b[1])) - max(float(a[0]), float(b[0])))


def too_close(a, b):
    """True when the spans overlap by more than half of the shorter one."""
    shorter = min(float(a[1]) - float(a[0]), float(b[1]) - float(b[0]))
    return overlap(a, b) > shorter / 2


def rescore(span, score, series, transcript_data, silences):
    """A candidate body for [start, end] computed like one group of vodsignals.build_candidates."""
    start, end = float(span[0]), float(span[1])
    zs = {k: vodsignals.signal_z(k, s) for k, s in series.items() if s is not None}
    peaks = [p for p in vodsignals.find_peaks(score) if start <= p <= end]
    cand = {"start": round(start, 3), "end": round(end, 3), "peaks": peaks,
            **vodsignals.span_fields(start, end, score, zs, transcript_data)}
    vodsignals.add_silences([cand], [(s, e) for s, e in silences or []])
    return cand


def uncapped_scores(score, series, transcript_data, max_span):
    """Scores of every signal group the intake finds, without the cap on the number of candidates."""
    found = vodsignals.build_candidates(score, vodsignals.find_peaks(score), series, transcript_data,
                                        max_span=max_span, max_candidates=PLACE_ROOM)
    return [c["score"] for c in found]


def would_rank(x_score, scores):
    """The place this score would have among the uncapped signal groups (1 = best)."""
    return 1 + sum(1 for s in scores if s > x_score)


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _kept_ids(state):
    return set(state.get("picks") or {}) | set(state.get("clips") or {})


def validate_extras(extras, state, max_span):
    """Every problem with Claude's extra spans (empty list = fine)."""
    if not isinstance(extras, list):
        return ["the extras file must be a JSON list of {start, end, why} (an empty list when nothing was found)"]
    duration = float(state.get("duration") or 0)
    problems, good = [], []
    for i, x in enumerate(extras, 1):
        where = f"entry {i}"
        if not isinstance(x, dict):
            problems.append(f"{where}: must be an object {{start, end, why}}")
            continue
        start, end = x.get("start"), x.get("end")
        if not (_is_num(start) and _is_num(end)):
            problems.append(f"{where}: start and end must be numbers of seconds in the VOD")
            continue
        where = f"entry {i} ({_hms(start)}-{_hms(end)})"
        if start < 0 or end > duration:
            problems.append(f"{where}: outside the VOD (0-{_hms(duration)})")
        elif end <= start:
            problems.append(f"{where}: end must be after start")
        elif not MIN_SPAN <= end - start <= max_span:
            problems.append(f"{where}: a span must be {MIN_SPAN}-{max_span} s long (got {end - start:g} s)")
        elif not (isinstance(x.get("why"), str) and x["why"].strip()):
            problems.append(f"{where}: why is empty")
        else:
            good.append((where, (float(start), float(end))))
    kept = _kept_ids(state)
    others = [c for c in state.get("candidates") or []
              if not str(c["id"]).startswith("x") or c["id"] in kept]
    for where, span in good:
        for c in others:
            if too_close(span, (c["start"], c["end"])):
                problems.append(f"{where}: overlaps {c['id']} ({_hms(c['start'])}-{_hms(c['end'])}) by more than "
                                "half: that moment already has a sheet")
                break
    for i, (w1, a) in enumerate(good):
        for w2, b in good[i + 1:]:
            if too_close(a, b):
                problems.append(f"{w1} and {w2} overlap by more than half: make them one span")
    return problems


EDITABLE = ("candidates", "moments", "picked") + streams.PAST_PICKED   # done is refused separately


def _check_editable(vod, state, work):
    status = state.get("status")
    if status == "done":
        raise MomentsError(f"stream {vod} is done: its candidates are final")
    if status not in EDITABLE:
        if str(status).startswith(("failed", "skipped")):
            raise MomentsError(f"stream {vod} has no candidates to add to (status: {status})")
        raise MomentsError(f"stream {vod} is still in its intake (status: {status})")
    if vodlib.is_running(work):
        raise MomentsError(f"stream {vod} is being processed right now (a run is running): add when it has finished")


def _near(span, candidates):
    best = max(((overlap(span, (c["start"], c["end"])), c["id"]) for c in candidates
                if (c.get("source") or "signals") == "signals"), default=(0.0, None))
    return best[1] if best[0] > 0 else None


def add(vod, path, data_dir=streams.DIR, work=None, learn_dir=None, notes_dir=NOTES / "streams",
        now=time.time):
    """Check Claude's extra spans as a whole and, only when nothing is wrong, store them as x candidates; returns
    the saved state. Transcript candidates from an earlier add go unless they were picked or fetched."""
    vod = vodlib.vod_id_from(vod)
    state = _load_state(vod, data_dir)
    work = Path(work) if work is not None else streams.work_dir(vod)
    _check_editable(vod, state, work)
    segments = load_transcript(state, work)
    try:
        extras = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise MomentsError(f"cannot read the extras file: {e}") from e
    except ValueError as e:
        raise MomentsError(f"the extras file is not valid JSON: {e}") from e
    config = streams.settings(data_dir)
    problems = validate_extras(extras, state, config["max_span"])
    if problems:
        raise MomentsError(f"extra spans refused, nothing saved ({len(problems)} problems):\n"
                           + "\n".join(f"  - {p}" for p in problems))
    duration = float(state.get("duration") or 0)
    series = load_series(work, duration)
    score = vodsignals.combine(series, config["weights"])
    transcript_data = {"segments": segments}
    silences = vodlib._read_json(work / "silences.json") or []
    scores = uncapped_scores(score, series, transcript_data, config["max_span"]) if extras else []
    bodies = [rescore((float(x["start"]), float(x["end"])), score, series, transcript_data, silences)
              for x in extras]

    # The scoring above can take seconds: the dashboard or fetch may have saved the stream meanwhile (clips,
    # picks, status). Merge into a fresh copy, as moments.save does, so their write is not undone.
    state = _load_state(vod, data_dir)
    _check_editable(vod, state, work)
    problems = validate_extras(extras, state, config["max_span"])
    if problems:
        raise MomentsError(f"extra spans refused, nothing saved ({len(problems)} problems):\n"
                           + "\n".join(f"  - {p}" for p in problems))
    kept = _kept_ids(state)
    dropped = {c["id"] for c in state.get("candidates") or [] if str(c["id"]).startswith("x") and c["id"] not in kept}
    candidates = [c for c in state.get("candidates") or [] if c["id"] not in dropped]
    numbers = [int(c["id"][1:]) for c in state.get("candidates") or []
               if str(c["id"]).startswith("x") and c["id"][1:].isdigit()]
    last = max([int(state.get("x_last") or 0)] + numbers)
    for x, body in zip(extras, bodies):
        last += 1
        span = (float(x["start"]), float(x["end"]))
        candidates.append({"id": f"x{last:02d}", "source": "transcript", "why": x["why"].strip(),
                           "near": _near(span, candidates), "would_rank": would_rank(body["score"], scores), **body})
    candidates.sort(key=lambda c: (c["start"], c["id"]))
    state["candidates"] = candidates
    if state.get("moments"):
        state["moments"] = [m for m in state["moments"] if m.get("id") not in dropped]
    state["x_last"] = last
    state["transcript_read"] = {"at": now(), "pages": _page_count(duration), "added": len(extras)}
    streams.save(state, data_dir)
    try:
        vodlib.write_note(state, notes_dir)
    except OSError:
        pass   # the candidates are stored; the readable note catches up on the next status change
    learning.write_record_safe(state, data_dir, learn_dir)
    return state
