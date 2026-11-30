"""Stream moments (stream clipper part 2, Claude's step).

    medians / comparables / linked_counts   my platform medians and comparable earlier posts (pure functions)
    sheets(vod)                             the compact per-candidate sheets Claude reads (never the big files)
    validate / save(vod, file)              Claude's verdicts, checked as a whole and saved all-or-nothing
    summary / mark_condensed                what Claude folds into notes/playbook.md (Picking moments), and marking it done

    python scripts/moments.py summary
    python scripts/moments.py condensed <vod|link> [<vod|link> ...]
    python scripts/moments.py transcript <vod|link> [--page N]    (transcriptpick.py: the whole transcript)
    python scripts/moments.py add <vod|link> <extras.json>         (its extra spans as x candidates)
    python scripts/moments.py sheets <vod|link>
    python scripts/moments.py save <vod|link> <verdicts.json>
    python scripts/moments.py shadow <vod|link>
"""
import argparse
import copy
import datetime
import json
import math
import statistics
import sys
import time
from pathlib import Path

import dashdata
import learning
import statsstore
import streams
import vod as vodlib
import vodsignals
from common import CLIP_NOTES, NOTES
from matching import STOPWORDS, _video_words, _words
from statsstore import latest_by_post

PLATFORMS = ("tiktok", "youtube")
RECENT = 30       # posts the median is taken over
MIN_LINKED = 10   # linked posts per platform before the confidence may be above "low"
MATURE_DAYS = 7   # a post's views have mostly settled after this many days
TYPES = ("fail", "reaction", "funny line", "skill", "story", "chat interaction", "other")
CONFIDENCE = ("low", "medium", "high")
CLIP_MIN, CLIP_MAX = 5, 60   # seconds of the finished clip
TEXT_CAP = 2500   # characters of transcript on one sheet (lead-in + span, labels included)
LEAD_IN = 15      # seconds of transcript before a candidate's start
LEAD_CAP = 500    # of those characters, at most this many go to the lead-in
SUMMARY_LINES = 60   # lines of the learning summary
FEEDBACK_CHARS = 80  # of my last feedback on a clip, in its summary line
SHADOW_LINES = 5     # streams in the summary's shadow block
SHADOW_SKIPPED = 5   # skipped signal candidates shown by shadow()
TRANSCRIPT_FIRST = ("read the whole transcript first: moments.py transcript {vod} (every page), then moments.py "
                    "add {vod} <file> (an empty list when nothing was found)")


class MomentsError(Exception):
    """Anything the caller (the CLI) should print as a plain message instead of a traceback."""


class NoteNotUpdated(Exception):
    """save() stored the verdicts, but the stream note could not be written (locked, OneDrive...)."""

    def __init__(self, state, error):
        super().__init__(str(error))
        self.state, self.error = state, error


def _posted_epoch(posted_at):
    try:
        t = datetime.datetime.fromisoformat((posted_at or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t.timestamp()


def medians(rows, now, ignored=()):
    """Per platform: {"median": int | None, "posts": n} over the last RECENT posts that are >= 7 days old
    (latest views per post). Few or no posts: the count says so and the median is None for 0 posts."""
    ignored = set(ignored)
    eligible = {p: [] for p in PLATFORMS}
    for (platform, post_id), r in latest_by_post(rows).items():
        if platform not in eligible or f"{platform}:{post_id}" in ignored or r.get("views") is None:
            continue
        posted = _posted_epoch(r.get("posted_at"))
        if posted is None or now - posted < MATURE_DAYS * 86400:
            continue
        eligible[platform].append((posted, r["views"]))
    out = {}
    for platform, posts in eligible.items():
        views = [v for _, v in sorted(posts, reverse=True)[:RECENT]]
        out[platform] = {"median": math.floor(statistics.median(views) + 0.5) if views else None,
                         "posts": len(views)}
    return out


def _linked_rows(video_name, links, latest):
    """{platform: latest row} of the posts linked to a video that have a row."""
    posts = links.get(video_name)
    if video_name == "_ignored" or not isinstance(posts, dict):
        return {}
    found = {}
    for platform in PLATFORMS:
        post = posts.get(platform)
        r = latest.get((platform, post.get("id"))) if isinstance(post, dict) else None
        if r is not None:
            found[platform] = r
    return found


def comparables(text, videos, links, latest, k=3):
    """The k videos most like `text` (Jaccard word overlap with hook, note name, plan notes and the captions
    of their linked posts), each with the views of those posts. Only overlap > 0."""
    mine = _words(text) - STOPWORDS  # function words ("het", "the") must not make a match
    found = []
    for video in videos:
        linked = _linked_rows(video["name"], links, latest)
        theirs = _video_words({**video, "hook": video.get("hook") or ""})  # a note can have "hook": null
        for r in linked.values():
            theirs |= _words(r.get("caption"))
        theirs -= STOPWORDS
        union = mine | theirs
        overlap = len(mine & theirs) / len(union) if union else 0.0
        if overlap > 0:
            found.append({"video": video["name"], "hook": video.get("hook") or "", "overlap": round(overlap, 3),
                          "views": {p: r["views"] for p, r in linked.items() if r.get("views") is not None}})
    found.sort(key=lambda c: (-c["overlap"], c["video"]))
    return found[:k]


def linked_counts(links):
    """Linked posts per platform (both keys always there); `_ignored` is not a video."""
    counts = dict.fromkeys(PLATFORMS, 0)
    for name, posts in links.items():
        if name == "_ignored" or not isinstance(posts, dict):
            continue
        for platform in PLATFORMS:
            if isinstance(posts.get(platform), dict) and posts[platform].get("id"):
                counts[platform] += 1
    return counts


# ---------------------------------------------------------------------------------------------- the sheets

def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _rel(seconds):
    """Seconds after a candidate's start as '+m:ss'."""
    s = int(round(max(seconds, 0)))
    return f"+{s // 60}:{s % 60:02d}"


def _cut_middle(text, limit):
    """`text` itself when it fits, else its beginning and its end joined by '…' (exactly `limit` characters)."""
    if len(text) <= limit:
        return text
    if limit < 3:
        return text[:max(limit, 0)]
    head = limit // 2
    tail = limit - 1 - head
    return text[:head] + "…" + text[len(text) - tail:]


CHAT_LINE_CAP = 300   # characters of the chat line on a sheet
CHAT_QUOTES = 5       # different messages quoted from the busiest 10 s
CHAT_BUSY = 10        # seconds of the busiest chat window


def chat_summary(messages, start, end, duration):
    """One line on what chat did during [start, end] (stream time: messages are moved CHAT_DELAY s back): how many
    messages against the stream average, and the busiest 10 s with its most common messages. "no chat" without chat."""
    if messages is None:
        return "no chat"
    delay = vodsignals.CHAT_DELAY
    shifted = [(t - delay, text) for t, text in messages]
    inside = [(t, text) for t, text in shifted if start <= t <= end]
    if not inside:
        return "chat: quiet (0 messages)"
    span = max(end - start, 1.0)
    rate = len(messages) / duration if duration else 0.0
    ratio = f"{len(inside) / span / rate:.1f}x the stream average" if rate else "no stream average"
    best, best_n = inside[0][0], 0
    for t, _ in inside:
        n = sum(1 for u, _ in inside if t <= u < t + CHAT_BUSY)
        if n > best_n:
            best, best_n = t, n
    counts = {}
    for u, text in inside:
        if best <= u < best + CHAT_BUSY:
            counts[text] = counts.get(text, 0) + 1
    quotes = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:CHAT_QUOTES]
    said = ", ".join(f'"{_cut_middle(text, 40)}"' + (f" x{n}" if n > 1 else "") for text, n in quotes)
    line = (f"chat: {len(inside)} messages ({ratio}); busiest 10 s at {_rel(best - start)}: {said}")
    return _cut_middle(line, CHAT_LINE_CAP) if len(line) > CHAT_LINE_CAP else line


def _speech(segments, lo, hi):
    return " ".join(str(s.get("text") or "").strip() for s in segments if lo < s["end"] and s["start"] < hi).strip()


def _transcript_block(segments, start, end):
    """(the sheet's transcript lines, the span's full text). The lines (lead-in and span, labels included) are at
    most TEXT_CAP characters; the middle of a long span is cut out."""
    lead = _cut_middle(_speech(segments, start - LEAD_IN, start), LEAD_CAP)
    span = _speech(segments, start, end)
    prefix = (f"lead-in: {lead}\n" if lead else "") + "span: "
    return prefix + _cut_middle(span or "(no speech)", TEXT_CAP - len(prefix) - 1), span


def _load_state(vod, data_dir):
    state = streams.load(vod, data_dir)
    if state is None:
        raise MomentsError(f"no stream {vod} in {data_dir}: run  python scripts/vod.py process {vod}  first")
    return state


def _head(state, med, linked):
    lines = [f"# {state.get('title') or state['vod']} (stream {state['vod']}, {state.get('date', '')})",
             f"length {vodlib._hms(state.get('duration') or 0)} | {_plural(len(state['candidates']), 'candidate')}",
             "warnings: " + ("; ".join(state["warnings"]) if state.get("warnings") else "none"),
             "",
             "Read notes/playbook.md and notes/estimate-check.md first (if they exist); use nothing but "
             "this output for the rest.",
             "",
             "My results so far (median over my last posts older than 7 days):"]
    for platform in PLATFORMS:
        m, n = med[platform], linked[platform]
        said = f"median {m['median']:,} views" if m["median"] is not None else "no median"
        low = f"; confidence low (fewer than {MIN_LINKED} linked posts)" if n < MIN_LINKED else ""
        lines.append(f"- {platform}: {said} ({_plural(m['posts'], 'post')}), {_plural(n, 'linked post')}{low}")
    lines += ["",
              f"Verdict file = JSON list, one entry per candidate id: id, keep (true/false), type "
              f"({' | '.join(TYPES)}), reason; kept ones also hook, clip_length ({CLIP_MIN}-{CLIP_MAX} s), "
              f"rank (1..n) and estimate.tiktok / estimate.youtube = {{low, high, vs_median (null when there is no median), confidence "
              f"({' | '.join(CONFIDENCE)}), why}}.",
              "Candidates x01, x02, ... come from the transcript (Claude's own extra spans): judge them the same way.",
              "Save it with:  python scripts/moments.py save <vod> <file>"]
    return "\n".join(lines)


def _views(views):
    return ", ".join(f"{p} {v:,}" for p, v in views.items()) or "no views yet"


def sheets(vod, data_dir=streams.DIR, stats_dir=statsstore.DATA, notes_dir=CLIP_NOTES, work=None, now=None):
    """The head plus one compact sheet per candidate, as text for Claude. Needs the transcript that only the
    processor PC has: elsewhere it refuses and names that PC."""
    vod = vodlib.vod_id_from(vod)
    state = _load_state(vod, data_dir)
    if not state.get("candidates"):
        raise MomentsError(f"stream {vod} has no candidates yet (status: {state.get('status')})")
    work = Path(work) if work is not None else streams.work_dir(vod)
    transcript = vodlib._read_json(work / "transcript" / "transcript.json")
    if not isinstance(transcript, dict) or not isinstance(transcript.get("segments"), list):
        where = state.get("processor") or "the processor PC"
        raise MomentsError(f"the transcript of stream {vod} is not on this PC ({streams.this_pc() or '?'}): "
                           f"it was processed on {where}. Run the sheets there.")
    segments = transcript["segments"]

    rows = statsstore.read_rows(stats_dir)
    links = statsstore.load_links(stats_dir)
    med = medians(rows, time.time() if now is None else now, links.get("_ignored", []))
    linked = linked_counts(links)
    latest = latest_by_post(rows)
    videos = dashdata.list_videos(notes_dir) if Path(notes_dir).is_dir() else []

    chat = vodlib.load_chat(work)
    out = [_head(state, med, linked)]
    for c in state["candidates"]:
        start, end = c["start"], c["end"]
        block, span_text = _transcript_block(segments, start, end)
        signals = ", ".join(f"{k} {v:.1f}" for k, v in (c.get("signals") or {}).items()) or "none"
        peaks = ", ".join(_rel(p - start) for p in c.get("peaks") or []) or "none"
        similar = comparables(span_text, videos, links, latest)
        sheet = [f"## {c['id']} at {vodlib._hms(start)}, span {vodlib._hms(end - start)}"
                 + (" (from the transcript)" if c.get("source") == "transcript" else "")]
        if c.get("why"):
            sheet.append(f"why: {c['why']}")
        sheet += [f"peaks (after the start): {peaks}",
                 f"signals (z): {signals}; score {float(c.get('score', 0)):.1f}"]
        if chat is not None:   # without chat the head's "no chat" warning says it once
            sheet.append(chat_summary(chat, start, end, state.get("duration") or 0))
        sheet += [f"transcript ({LEAD_IN} s lead-in, then the span):", block]
        if similar:
            sheet.append("similar earlier posts:")
            sheet += [f"- {s['video']} \"{s['hook']}\" (overlap {s['overlap']}): {_views(s['views'])}"
                      for s in similar]
        else:
            sheet.append("similar earlier posts: none")
        out.append("\n".join(sheet))
    return "\n\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------------- the verdicts

def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _text(x):
    return isinstance(x, str) and bool(x.strip())


def _estimate_problems(cid, estimate):
    if not isinstance(estimate, dict):
        return [f"{cid}: estimate must be an object with {' and '.join(PLATFORMS)}"]
    out = []
    for platform in PLATFORMS:
        e = estimate.get(platform)
        tag = f"{cid}: estimate.{platform}"
        if not isinstance(e, dict):
            out.append(f"{tag} is missing")
            continue
        if not (_is_int(e.get("low")) and _is_int(e.get("high"))):
            out.append(f"{tag}: low and high must be whole numbers")
        elif not 0 <= e["low"] <= e["high"]:
            out.append(f"{tag}: needs 0 <= low <= high (got {e['low']} and {e['high']})")
        if e.get("vs_median") is not None and not _is_num(e.get("vs_median")):
            out.append(f"{tag}: vs_median must be a number (null when there is no median)")
        if e.get("confidence") not in CONFIDENCE:
            out.append(f"{tag}: confidence {e.get('confidence')!r} is not one of {', '.join(CONFIDENCE)}")
        if not _text(e.get("why")):
            out.append(f"{tag}: why is empty")
    return out


def validate(verdicts, state):
    """Every problem with Claude's verdicts (empty list = fine). One verdict per candidate, no unknown or double
    ids; keep is true/false; type and reason; for kept ones hook, clip_length, both estimates and a unique rank
    1..n over the kept ones. (A confidence above "low" with too few linked posts is not an error: save forces it.)"""
    if not isinstance(verdicts, list):
        return ["the verdict file must be a JSON list with one entry per candidate"]
    known = [c["id"] for c in state.get("candidates") or []]
    problems, seen, ranks = [], set(), []
    for i, v in enumerate(verdicts, 1):
        if not isinstance(v, dict):
            problems.append(f"entry {i}: must be an object")
            continue
        cid = v.get("id")
        if not _text(cid):
            problems.append(f"entry {i}: id is missing")
            continue
        if cid not in known:
            problems.append(f"{cid}: not a candidate of this stream")
            continue
        if cid in seen:
            problems.append(f"{cid}: appears more than once")
            continue
        seen.add(cid)
        if not isinstance(v.get("keep"), bool):
            problems.append(f"{cid}: keep must be true or false")
        if v.get("type") not in TYPES:
            problems.append(f"{cid}: type {v.get('type')!r} is not one of {', '.join(TYPES)}")
        if not _text(v.get("reason")):
            problems.append(f"{cid}: reason is empty")
        if v.get("keep") is not True:
            continue
        if not _text(v.get("hook")):
            problems.append(f"{cid}: hook is empty")
        length = v.get("clip_length")
        if not (_is_num(length) and CLIP_MIN <= length <= CLIP_MAX):
            problems.append(f"{cid}: clip_length must be a number of seconds from {CLIP_MIN} to {CLIP_MAX}")
        problems += _estimate_problems(cid, v.get("estimate"))
        ranks.append((cid, v.get("rank")))
    problems += [f"{cid}: has no verdict" for cid in known if cid not in seen]
    if not all(_is_int(r) for _, r in ranks) or sorted(r for _, r in ranks) != list(range(1, len(ranks) + 1)):
        got = ", ".join(f"{c}={r!r}" for c, r in ranks)
        problems.append(f"rank must be unique whole numbers 1..{len(ranks)} over the kept moments (got {got})")
    return problems


def _force_low(verdicts, linked):
    """A copy of the verdicts where a platform with fewer than MIN_LINKED linked posts has confidence "low"."""
    out = copy.deepcopy(verdicts)
    for v in out:
        if v.get("keep"):
            for platform in PLATFORMS:
                if linked.get(platform, 0) < MIN_LINKED:
                    v["estimate"][platform]["confidence"] = "low"
    return out


def _refuse(vod, data_dir, problems, message):
    """Record why a save was refused and raise MomentsError. The reason (state["moments_error"], the only key
    written) goes onto the state as it is now, so a write by another writer since save() started is kept. Recording
    it is best effort: a locked or unreadable state file (OneDrive) still gives the refusal itself."""
    try:
        state = streams.load(vod, data_dir)
        if state is not None:
            state["moments_error"] = f"{_plural(len(problems), 'problem')}, first: {problems[0]}"
            streams.save(state, data_dir)
    except (OSError, ValueError):
        pass
    raise MomentsError(message)


def _fetched_problems(verdicts, state):
    """Past the fetch: one problem per moment whose clip was fetched (or tried) but that the verdicts drop.
    Kept ids are collected defensively, so these problems join validate()'s in one refusal."""
    if not isinstance(verdicts, list):
        return []
    kept_ids = {v.get("id") for v in verdicts if isinstance(v, dict) and v.get("keep") is True}
    return [f"{cid}: its clip is fetched already, it must stay kept"
            for cid in state.get("clips") or {} if cid not in kept_ids]


def save(vod, path, data_dir=streams.DIR, notes_dir=NOTES / "streams", stats_dir=statsstore.DATA, work=None,
         learn_dir=None):
    """Check the verdict file as a whole and, only when nothing is wrong with it, store it: state["moments"]
    (confidence forced to "low" where a platform has fewer than MIN_LINKED linked posts), state["picks"] (earlier
    picks, kept only for candidates that are still kept), state["moments_at"] (time of this save), status
    "moments" (past the fetch the status stays), and the stream note. Returns the saved state. Past the fetch a
    moment whose clip was fetched (or tried) must stay kept. Anything wrong raises MomentsError listing every
    problem, and only state["moments_error"] is written (nothing while a run is live); a good save removes it."""
    vod = vodlib.vod_id_from(vod)
    state = _load_state(vod, data_dir)
    work = Path(work) if work is not None else streams.work_dir(vod)
    if vodlib.is_running(work):
        raise MomentsError(f"stream {vod} is being processed right now (a run is running): save when it has finished")
    if state.get("status") == "done":
        problem = f"stream {vod} is done: its verdicts are final"
        _refuse(vod, data_dir, [problem], problem)
    if not state.get("candidates"):   # before the file is read: a stream still in intake gets no moments_error
        raise MomentsError(f"stream {vod} has no candidates yet (status: {state.get('status')})")
    if state.get("transcript_required") and not state.get("transcript_read"):
        problem = TRANSCRIPT_FIRST.format(vod=vod)
        _refuse(vod, data_dir, [problem], problem)
    try:
        verdicts = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        _refuse(vod, data_dir, [f"cannot read the verdict file: {e}"], f"cannot read the verdict file: {e}")
    except ValueError as e:
        problem = f"the verdict file is not valid JSON: {e}"
        _refuse(vod, data_dir, [problem], problem)
    problems = validate(verdicts, state) + _fetched_problems(verdicts, state)
    if problems:
        _refuse(vod, data_dir, problems, f"verdicts refused, nothing saved ({len(problems)} problems):\n"
                + "\n".join(f"  - {p}" for p in problems))
    verdicts = _force_low(verdicts, linked_counts(statsstore.load_links(stats_dir)))
    state = _load_state(vod, data_dir)   # as it is now: the dashboard, fetch or a preview may have saved meanwhile
    problems = _fetched_problems(verdicts, state)
    if state.get("status") == "done" or problems:
        problems = problems or [f"stream {vod} is done: its verdicts are final"]
        _refuse(vod, data_dir, problems, f"verdicts refused, nothing saved ({len(problems)} problems):\n"
                + "\n".join(f"  - {p}" for p in problems))
    still_kept = {v["id"] for v in verdicts if v["keep"]}
    state["moments"] = verdicts
    state["picks"] = {cid: how for cid, how in (state.get("picks") or {}).items() if cid in still_kept}
    state["moments_at"] = time.time()
    state.pop("moments_error", None)
    if state.get("status") in streams.PAST_PICKED:
        streams.save(state, data_dir)
    else:
        streams.set_status(state, "moments", data_dir)
    learning.write_record_safe(state, data_dir, learning.DIR if learn_dir is None else learn_dir)
    try:
        vodlib.write_note(state, notes_dir)
    except OSError as e:   # the verdicts are stored; only the readable note is behind
        raise NoteNotUpdated(state, e) from e
    return state


# ---------------------------------------------------------------------------------------------- learning

def _moment_line(m, candidates, picks, clips=None):
    """One summary line; with the stream's clips (approval 2) my reject reason and my last feedback on its clip
    (cut to FEEDBACK_CHARS) are added, so the learning loop sees them."""
    c = candidates.get(m.get("id")) or {}
    signals = " ".join(f"{k} {v:.1f}" for k, v in (c.get("signals") or {}).items()) or "none"
    line = (f"{m.get('id')} {m.get('type')} | signals {signals} | "
            f"Claude {'kept' if m.get('keep') else 'skipped'}: {m.get('reason')} | me: {picks.get(m.get('id')) or '-'}")
    clip = (clips or {}).get(m.get("id"))
    if not isinstance(clip, dict):
        return line
    if clip.get("state") in ("rejected", "trial ended"):
        reason = " ".join(str(clip.get("reject_reason") or "").split())
        line += " | rejected" + (f": {reason}" if reason else "")
    feedback = [f for f in clip.get("feedback") or [] if isinstance(f, dict) and str(f.get("text") or "").strip()]
    if feedback:
        line += " | feedback: " + " ".join(str(feedback[-1]["text"]).split())[:FEEDBACK_CHARS]
    return line


PICKED_OR_LATER = ("picked",) + streams.PAST_PICKED


def _has_picks(state):
    """True once I have picked from the stream (a pick is recorded, or the status shows it was done)."""
    return bool(state.get("picks")) or state.get("status") in PICKED_OR_LATER


def _origins(state):
    """{candidate id: "signals" | "near" | "transcript"} and the local ranks of the signal candidates."""
    ranks = learning._local_ranks(state.get("candidates") or [])
    origin = {}
    for c in state.get("candidates") or []:
        if (c.get("source") or "signals") == "signals":
            origin[c["id"]] = "signals"
        else:
            origin[c["id"]] = "near" if c.get("near") else "transcript"
    return origin, ranks


def _approved_ids(state):
    return [cid for cid, clip in (state.get("clips") or {}).items() if isinstance(clip, dict) and clip.get("approved")]


def _split(ids, origin):
    return [sum(1 for i in ids if origin.get(i) == kind) for kind in ("signals", "near", "transcript")]


def shadow(state):
    """How Claude's keeps compare with the local picker: which keeps the signal candidates already had (at which
    local rank), which only the transcript found, the best-ranked signal candidates Claude skipped, and (once
    there are approvals) the same split over what I approved."""
    verdicts = [m for m in state.get("moments") or [] if isinstance(m, dict)]
    if not verdicts:
        return "shadow: no verdicts yet\n"
    origin, ranks = _origins(state)
    cands = {c["id"]: c for c in state.get("candidates") or []}
    kept_ids = [m["id"] for m in verdicts if m.get("keep") and m.get("id") in cands]
    sig = sorted(ranks[i] for i in kept_ids if origin[i] == "signals")
    near = [i for i in kept_ids if origin[i] == "near"]
    only = [i for i in kept_ids if origin[i] == "transcript"]

    def part(n, label, detail):
        return f"{n} {label}" + (f" ({detail})" if n else "")

    near_text = ", ".join(f"{i} near {cands[i]['near']}, rank {ranks.get(cands[i]['near'], '?')}" for i in near)
    only_text = ", ".join(f"{i} would rank {cands[i].get('would_rank', '?')}" for i in only)
    lines = [f"shadow: Claude kept {len(kept_ids)}: " + ", ".join([
        part(len(sig), "from signals", "ranks " + ", ".join(map(str, sig))),
        part(len(near), "near a signal", near_text), part(len(only), "transcript only", only_text)])]
    skipped_sig = sorted((ranks[m["id"]], m["id"]) for m in verdicts
                         if not m.get("keep") and origin.get(m.get("id")) == "signals")[:SHADOW_SKIPPED]
    if skipped_sig:
        lines.append("skipped signal candidates with the best local ranks: "
                     + ", ".join(f"{cid} (rank {r})" for r, cid in skipped_sig))
    approved = _approved_ids(state)
    if approved:
        counts = _split(approved, origin)
        labels = ("from signals", "near a signal", "transcript only")
        lines.append("approved so far: " + ", ".join(f"{n} {lab}" for n, lab in zip(counts, labels) if n))
    return "\n".join(lines) + "\n"


def _shadow_block(data_dir):
    """The summary's shadow lines: per stream with verdicts (newest first, at most SHADOW_LINES) what Claude kept
    and I approved, from signals / near a signal / transcript only. Labelled by date: the moment lines below
    name streams by VOD id, and a condensed stream must not look like it is waiting."""
    rows = []
    for state in [s for s in streams.all_streams(data_dir) if s.get("moments")][:SHADOW_LINES]:
        origin, _ = _origins(state)
        kept_ids = [m.get("id") for m in state["moments"] if isinstance(m, dict) and m.get("keep")]
        k, a = _split(kept_ids, origin), _split(_approved_ids(state), origin)
        label = state.get("date") or "undated"
        if state.get("transcript_read"):
            rows.append(f"{label}: kept {k[0]} signals / {k[1]} near / {k[2]} transcript; "
                        f"approved {a[0]} / {a[1]} / {a[2]}")
        else:
            rows.append(f"{label}: transcript not read; kept {k[0]} signals; approved {a[0]}")
    return ["shadow over the last streams:"] + rows if rows else []


def summary(data_dir=streams.DIR, learn_dir=None):
    """What Claude folds into notes/playbook.md (Picking moments): per stream with moments, with picks of mine, that is not
    condensed yet (a stream still waiting for my picks is left out: nothing to learn from yet; newest
    first, whole streams only) one line per moment: its type, the candidate's signals, Claude's reason and my
    pick. At most SUMMARY_LINES lines; streams that do not fit wait for the next round, and one stream bigger
    than the whole budget is cut."""
    todo = [s for s in streams.all_streams(data_dir) if s.get("moments") and not s.get("condensed")
            and _has_picks(s)]
    behind = [s["vod"] for s in streams.all_streams(data_dir) if s.get("record_behind") is not None]
    head = []
    import retention   # late: it pulls in the Google login code
    fresh = retention.new_since_report(retention.DIR if data_dir == streams.DIR else Path(data_dir) / "retention")
    if fresh:
        head.append(f"new retention data for {_plural(fresh, 'video')}: run python scripts/retention.py report "
                    "(rules: Monday)")
    if behind:
        still = learning.retry_behind(data_dir, learning.DIR if learn_dir is None else learn_dir)
        written = [v for v in behind if v not in still]
        if written:
            head.append(f"learning record written again for {', '.join(written)}")
        if still:
            head.append(f"learning record still behind for {', '.join(still)} (locked? try again later)")
    try:   # the posting queue (data/queue.json): a slot with 10+ posts and two weeks since the last review
        import postqueue
        if postqueue.review_due(None if data_dir == streams.DIR else Path(data_dir)):
            head.append("slot review due: run python scripts/postqueue.py slots")
    except Exception:   # noqa: BLE001 - the summary never fails over the queue
        pass
    head += _shadow_block(data_dir)
    if not todo:
        return "\n".join(head + ["nothing to condense: no picked stream that is not condensed yet"]) + "\n"
    budget = SUMMARY_LINES - len(head)
    lines, note = [], ""
    for i, state in enumerate(todo):
        candidates = {c["id"]: c for c in state.get("candidates") or []}
        picks = state.get("picks") or {}
        block = [f"stream {state['vod']} ({state.get('date', '')}) {state.get('title') or ''}".rstrip() + ":"]
        block += [_moment_line(m, candidates, picks, state.get("clips")) for m in state["moments"]]
        room = budget - len(lines) - (1 if i + 1 < len(todo) else 0)   # keep a line for the closing note
        if len(block) <= room:
            lines += block
            continue
        if not lines:   # bigger than the whole budget: cut it
            lines = block[:budget - 1]
            note = f"{len(block) - len(lines)} moments of stream {state['vod']} not shown"
            i += 1
        waiting = len(todo) - i
        if waiting:
            note += (", " if note else "") + f"{_plural(waiting, 'more stream')} not shown"
        break
    if note:
        lines.append(f"({note}: condense what is shown first, then run summary again)")
    return "\n".join(head + lines) + "\n"


def mark_condensed(vods, data_dir=streams.DIR):
    """Mark streams as folded into the playbook (state["condensed"] = True). All or nothing: an unknown
    stream, or one without my picks yet, raises MomentsError and nothing changes."""
    states = [_load_state(vodlib.vod_id_from(v), data_dir) for v in vods]
    waiting = [s["vod"] for s in states if not _has_picks(s)]
    if waiting:
        raise MomentsError(f"not condensed, nothing changed: no picks yet in {', '.join(waiting)} "
                           "(the guide learns from my picks)")
    for state in states:
        state["condensed"] = True
        streams.save(state, data_dir)


# ---------------------------------------------------------------------------------------------- command line

def main(argv=None, data_dir=streams.DIR, stats_dir=statsstore.DATA, notes_dir=NOTES / "streams",
         clip_notes=CLIP_NOTES, work=None, now=None, learn_dir=None):
    ap = argparse.ArgumentParser(description="Stream clipper part 2: sheets for Claude, and saving its verdicts.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary", help="print the picks and skips of streams not yet folded into notes/playbook.md (Picking moments)")
    p = sub.add_parser("condensed", help="mark streams as folded into notes/playbook.md (Picking moments)")
    p.add_argument("vods", nargs="+", metavar="vod", help="VOD ids or twitch.tv/videos/<id> URLs")
    p = sub.add_parser("transcript", help="print the whole transcript of a stream, one page of 30 minutes at a time")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p.add_argument("--page", type=int, default=None, help="page number (default: page 1 and the page count)")
    p = sub.add_parser("add", help="check and add Claude's extra spans from the transcript (all or nothing)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p.add_argument("file", help="the extras file (JSON list of {start, end, why})")
    p = sub.add_parser("sheets", help="print the compact sheets of a processed stream")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p = sub.add_parser("save", help="check and save Claude's verdicts (all or nothing)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p.add_argument("file", help="the verdict file (JSON)")
    p = sub.add_parser("shadow", help="print how Claude's keeps compare with the local picker")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "summary":
            print(summary(data_dir, learn_dir), end="")
            return 0
        if args.cmd == "condensed":
            mark_condensed(args.vods, data_dir)
            print(f"marked as condensed: {', '.join(vodlib.vod_id_from(v) for v in args.vods)}")
            return 0
        vod = vodlib.vod_id_from(args.vod)
        learn = learning.DIR if learn_dir is None else learn_dir
        if args.cmd in ("transcript", "add"):
            import transcriptpick   # late: it imports this module
            if args.cmd == "transcript":
                print(transcriptpick.transcript(vod, args.page, data_dir=data_dir, work=work, learn_dir=learn), end="")
                return 0
            before = {c["id"] for c in (streams.load(vod, data_dir) or {}).get("candidates") or []}
            state = transcriptpick.add(vod, args.file, data_dir=data_dir, work=work, learn_dir=learn,
                                       notes_dir=notes_dir)
            xs = [c["id"] for c in state["candidates"] if str(c["id"]).startswith("x")]
            new = [x for x in xs if x not in before]
            print(f"{', '.join(new) or 'nothing'} added ({len(new)} new, {len(xs) - len(new)} kept from before); "
                  "the transcript is marked as read")
            if state.get("record_behind"):
                print(f"  learning record behind: {state['record_behind']} (written again by the next summary)")
            return 0
        if args.cmd == "shadow":
            print(shadow(_load_state(vod, data_dir)), end="")
            return 0
        if args.cmd == "sheets":
            print(sheets(vod, data_dir=data_dir, stats_dir=stats_dir, notes_dir=clip_notes, work=work, now=now),
                  end="")
            return 0
        note_error = None
        try:
            state = save(vod, args.file, data_dir=data_dir, notes_dir=notes_dir, stats_dir=stats_dir, work=work,
                         learn_dir=learn)
        except NoteNotUpdated as e:
            state, note_error = e.state, e.error
    except (MomentsError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    kept = sum(1 for v in state["moments"] if v["keep"])
    print(f"{vod}: saved {len(state['moments'])} verdicts ({kept} kept, {len(state['moments']) - kept} skipped), "
          f"status {state['status']}")
    if note_error is not None:
        print(f"  saved; stream note not updated: {note_error}")
    if state.get("record_behind"):
        print(f"  learning record behind: {state['record_behind']} (written again by the next summary)")
    few = [f"{p} ({n})" for p, n in linked_counts(statsstore.load_links(stats_dir)).items() if n < MIN_LINKED]
    if few:
        print(f"  confidence is low for {', '.join(few)}: fewer than {MIN_LINKED} linked posts")
    print(shadow(state), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
