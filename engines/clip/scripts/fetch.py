"""Stream clipper part 3: download the picked spans of a VOD into the inbox.

    python scripts/fetch.py run <id|url>      (started by the dashboard or the hourly resume; by hand only
                                               from a normal terminal, never from a Claude session)

Each picked moment becomes inbox/<date>-<vod>-<cid>.mp4: the span +- MARGIN seconds, best quality up to
1080p. A span downloads into work_dir/fetch/ and moves to the inbox only when it is complete, so a killed
download never reaches the inbox. One failing span marks only that clip `retry`. The run shares run.lock
with the intake (vod.launch), so the two never run together on one VOD.

Each fetched clip gets its silences labelled (moving / chat / dead, never cut automatically) and frame strips
of the ones worth a look; `show` prints all of it for Claude (the strips are only on the PC that processed the
stream):

    python scripts/fetch.py show <id|url>
"""
import argparse
import bisect
import shutil
import subprocess
import sys
import time
from pathlib import Path

import streams
import vod as vodlib
from common import FFMPEG, INBOX, NOTES, probe, read_layout, run as run_tool

MARGIN = 3              # seconds of context on both sides of a candidate span
SHORT_BY = 1            # a download this much shorter than its span still counts as complete (s)
NOT_FETCHED = (None, "retry", "refetch")   # clip states that still need a download ("refetch": fetch.py widen)
FETCH_KEYS = ("state", "inbox", "offset", "silences", "strips", "reason", "label_error")   # the rest is history
HANDLED = ("done", "rejected", "trial ended")  # after my Approve / Reject or a Trial Reel below the bar: nothing left to edit
MOTION_MIN = 4.0        # mean frame difference (0-255) in the facecam box from which a silence is `moving`
CHAT_FACTOR = 1.5       # a chat rate this many times the stream's average makes a silence `chat`
CHAT_DELAY = 7          # seconds chat lags behind the stream (as vodsignals.CHAT_DELAY)
CHAT_LINES = 12         # `show`: at most this many chat messages per clip
CHAT_WIDTH = 80         # `show`: a chat message is cut to this many characters
PEAK_NEAR = 3           # a silence starting this many seconds after a peak gets a frame strip
MIN_SILENCE = 0.3       # seconds of a silence that must be inside the file to keep it
MOTION_FPS = 5
MOTION_SIDE = 64        # the facecam box is scaled to this many px square before its frames are compared
STRIP_FRAMES = 4
STRIP_WIDTH = 480       # px per frame in a strip


class FetchError(Exception):
    """The fetch cannot run here (another PC processed the stream) or has nothing to work on."""


def _span(start, end, duration=None):
    a = max(0, start - MARGIN)
    b = end + MARGIN
    if duration:
        b = min(b, duration)
    return a, b


def span_command(vod, start, end, dest, duration=None):
    """The yt-dlp command for one span (+- MARGIN); `duration` (the VOD's length) caps the end."""
    return section_command(vod, *_span(start, end, duration), dest)


def section_command(vod, a, b, dest):
    """The yt-dlp command for exactly the section a-b (s) of a VOD, best quality up to 1080p."""
    return [sys.executable, "-m", "yt_dlp", "-f", "best[height<=1080]/best",
            "--ffmpeg-location", str(FFMPEG), "--download-sections",
            f"*{a:.3f}-{b:.3f}", "--force-keyframes-at-cuts", "-o", str(dest),
            f"https://www.twitch.tv/videos/{vod}"]


def may_fetch(state):
    """True on the PC that processed the stream (or when none is recorded): its work dir is there."""
    processor = (state.get("processor") or "").strip().upper()
    return not processor or processor == streams.this_pc()


def facecam_box(video):
    """The facecam box [x, y, w, h] in this video's own pixels (the layout profile for its shape, rescaled as
    layout.segment_video does); None when that shape is not measured in notes/stream-layout.md."""
    import layout
    info = probe(str(video))
    profile = read_layout(info)
    if not profile:
        return None
    box = layout._scaled(profile["facecam"], info, profile)
    return box if box[2] > 0 and box[3] > 0 else None


def motion(video, start, end, box):
    """Mean absolute difference between consecutive frames (5 fps) inside `box`, 0-255."""
    import numpy as np
    x, y, w, h = box
    res = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
         "-i", str(video), "-an", "-vf",
         f"fps={MOTION_FPS},crop={w}:{h}:{x}:{y},scale={MOTION_SIDE}:{MOTION_SIDE},format=gray",
         "-f", "rawvideo", "-"], capture_output=True)
    if res.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + vodlib._last_line(res.stderr.decode("utf-8", "replace")))
    size = MOTION_SIDE ** 2
    data = np.frombuffer(res.stdout, dtype=np.uint8)
    frames = data[:len(data) // size * size].reshape(-1, size)
    if len(frames) < 2:
        return 0.0
    return float(np.abs(np.diff(frames.astype(np.int16), axis=0)).mean())


def label(motion_value, chat_rate, baseline):
    """moving (keep) / chat (content) / dead (cut candidate) for one silence."""
    if motion_value is not None and motion_value >= MOTION_MIN:
        return "moving"
    if baseline > 0 and chat_rate >= CHAT_FACTOR * baseline:
        return "chat"
    return "dead"


def labels(video, offset, messages, duration, box):
    """The silences of `video` (file seconds, = the plan's src time), a kind each. A silence cut by the file's
    edge keeps the part inside; under MIN_SILENCE left it is dropped. Chat reacts CHAT_DELAY s late, so its
    window is shifted by that. `messages` = [(VOD seconds, text)] or None; `duration` = the VOD's length."""
    import prep   # late: it pulls in the voice models
    length = probe(str(video))["duration"]
    times = [m[0] for m in messages or []]
    baseline = len(times) / duration if times and duration else 0.0
    out = []
    for s, e in prep.silences(str(video)):
        s = max(0.0, s)
        e = length if e is None else min(e, length)
        if e - s < MIN_SILENCE:
            continue
        lo, hi = offset + s + CHAT_DELAY, offset + e + CHAT_DELAY
        rate = (bisect.bisect_right(times, hi) - bisect.bisect_left(times, lo)) / (hi - lo)
        m = motion(video, s, e, box) if box else None
        out.append({"start": round(s, 2), "end": round(e, 2), "kind": label(m, rate, baseline),
                    "motion": None if m is None else round(m, 1)})
    return out


def strips(video, labels, peaks, out_dir):
    """A 4x1 strip of frames from inside each silence that is `moving` or starts within PEAK_NEAR s after a
    peak (`peaks` in file seconds); none for the others. Returns the strip files."""
    video, out_dir = Path(video), Path(out_dir)
    made = []
    for lab in labels:
        s, e = lab["start"], lab["end"]
        if lab["kind"] != "moving" and not any(0 <= s - p <= PEAK_NEAR for p in peaks):
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / f"{video.stem}-{s:.1f}.jpg"
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y"]
        for i in range(STRIP_FRAMES):
            cmd += ["-ss", f"{s + (i + 0.5) * (e - s) / STRIP_FRAMES:.3f}", "-i", str(video)]
        scale = "".join(f"[{i}:v]scale={STRIP_WIDTH}:-2[f{i}];" for i in range(STRIP_FRAMES))
        tiles = "".join(f"[f{i}]" for i in range(STRIP_FRAMES))
        cmd += ["-filter_complex", f"{scale}{tiles}hstack=inputs={STRIP_FRAMES}", "-frames:v", "1",
                "-q:v", "4", str(dest)]
        run_tool(cmd, capture=True)
        made.append(dest)
    return made


def _label_clip(video, offset, candidate, messages, duration, out_dir):
    """(silence labels, strip file names) of one fetched clip."""
    labs = labels(video, offset, messages, duration, facecam_box(video))
    length = probe(str(video))["duration"]
    peaks = [p - offset for p in candidate.get("peaks") or [] if 0 <= p - offset <= length]
    return labs, [p.name for p in strips(video, labs, peaks, out_dir)]


def download_section(vod, a, b, cmd, dest, run):
    """Run one span download into `dest` and check it is a whole file. Raises VodGone / DownloadError."""
    for f in dest.parent.glob(dest.stem + ".*"):   # leftovers of a killed download: start clean
        if f.is_file():
            f.unlink(missing_ok=True)
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise vodlib.DownloadError(f"cannot start yt-dlp: {e}") from e
    err = r.stderr or ""
    if r.returncode != 0:
        if any(p in err.lower() for p in vodlib.GONE_PHRASES):
            raise vodlib.VodGone(vodlib._last_line(err))
        raise vodlib.DownloadError(vodlib._last_line(err))
    if not dest.is_file():
        raise vodlib.DownloadError("yt-dlp finished but wrote no file")
    try:
        got = probe(str(dest))["duration"]
    except (Exception, SystemExit) as e:   # common.run exits on an unreadable file
        raise vodlib.DownloadError(f"unreadable download: {vodlib._last_line(str(e))}") from e
    if got < (b - a) - SHORT_BY:
        raise vodlib.DownloadError(f"download too short ({got:.0f} s of {b - a:.0f} s)")


def _store(state_vod, cid, entry, data_dir, notes_dir, inbox=INBOX):
    """Write clips[cid] onto a freshly loaded state: the dashboard changes other clips while a fetch runs. A clip
    I rejected or approved meanwhile keeps that state: this run's result for it is dropped, with the inbox
    fragment it just wrote (Ruling D17)."""
    state = streams.load(state_vod, data_dir)
    current = (state.get("clips") or {}).get(cid)
    if isinstance(current, dict) and current.get("state") in HANDLED:
        if entry.get("inbox"):
            (Path(inbox) / Path(entry["inbox"]).name).unlink(missing_ok=True)
        return state
    keep = {k: v for k, v in current.items() if k not in FETCH_KEYS} if isinstance(current, dict) else {}
    state.setdefault("clips", {})[cid] = {**keep, **entry}   # versions, feedback, plan... survive a refetch
    streams.save(state, data_dir)
    _note(state, notes_dir)
    return state


def _note(state, notes_dir):
    try:
        vodlib.write_note(state, notes_dir)
    except OSError:
        pass   # the state is saved; a locked note must not stop a fetch


def _needs_fetch(clip, inbox):
    if not isinstance(clip, dict):
        return True
    if clip.get("state") in NOT_FETCHED:
        return True
    return clip.get("state") == "fetched" and not (Path(inbox) / Path(clip.get("inbox") or "-").name).is_file()


def _end_status(state, earlier):
    """From all picked clips, not only this run's downloads (Ruling D9 as amended)."""
    picked = [c for c in state.get("candidates") or [] if (state.get("picks") or {}).get(c["id"]) == "picked"]
    clips = [(state.get("clips") or {}).get(c["id"]) for c in picked]
    if clips and all(isinstance(c, dict) and c.get("state") in HANDLED for c in clips):
        return "done"   # every picked clip approved or rejected, also while this run fetched
    if any(isinstance(c, dict) and c.get("state") not in NOT_FETCHED for c in clips):
        return earlier if earlier in ("previews", "done") else "editing"
    reasons = [c.get("reason") or "unknown error" for c in clips if isinstance(c, dict)]
    if reasons and all(r == "VOD gone" for r in reasons):
        return "skipped: VOD gone"
    return f"failed: fetch: {reasons[0] if reasons else 'nothing picked'}"


def fetch(vod, run=subprocess.run, data_dir=streams.DIR, notes_dir=NOTES / "streams", inbox=INBOX, work=None):
    """Download every picked span that is not in the inbox yet and return the stream state. Resumable: spans
    already fetched are skipped, `retry` ones are tried again. A live run of the same VOD -> the state unchanged;
    another PC processed the stream -> FetchError."""
    vod = vodlib.vod_id_from(vod)
    work = Path(work) if work is not None else streams.work_dir(vod)
    owned = vodlib._claim_lock(work / vodlib.LOCK)
    state = streams.load(vod, data_dir)
    if state is None:
        if owned:
            vodlib._release_lock(work / vodlib.LOCK)
        raise FetchError(f"no stream {vod} in {data_dir}: run  python scripts/vod.py process {vod}  first")
    if not owned:
        return state   # another run holds the lock
    try:
        if not may_fetch(state):
            raise FetchError(f"stream {vod} was processed on {state['processor']}: fetch it there "
                             f"(this PC is {streams.this_pc() or '?'})")
        earlier = state.get("status")
        state["processor"] = streams.this_pc()
        streams.set_status(state, "fetching", data_dir)
        _note(state, notes_dir)

        picks = state.get("picks") or {}
        spans = [c for c in state.get("candidates") or [] if picks.get(c["id"]) == "picked"]
        out = Path(inbox)
        gone = False
        chat = vodlib.load_chat(work)   # None without chat: no silence can be labelled `chat`
        for c in spans:
            cid = c["id"]
            if not _needs_fetch((state.get("clips") or {}).get(cid), out):
                continue
            if gone:
                state = _store(vod, cid, {"state": "retry", "reason": "VOD gone"}, data_dir, notes_dir, out)
                continue
            a, b = _span(c["start"], c["end"], state.get("duration"))
            name = f"{state['date']}-{vod}-{cid}.mp4"
            tmp = work / "fetch" / f"{cid}.mp4"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            try:
                download_section(vod, a, b, span_command(vod, c["start"], c["end"], tmp, state.get("duration")), tmp, run)
                out.mkdir(parents=True, exist_ok=True)
                shutil.move(str(tmp), str(out / name))
                entry = {"inbox": f"inbox/{name}", "offset": a, "state": "fetched"}
                try:
                    entry["silences"], entry["strips"] = _label_clip(
                        out / name, a, c, chat, state.get("duration"), work / "strips")
                except (Exception, SystemExit) as e:   # the clip stays fetched, without labels
                    entry.pop("strips", None)
                    entry.update(silences=[], label_error=vodlib._last_line(str(e) or type(e).__name__))
            except vodlib.VodGone:
                gone = True
                entry = {"state": "retry", "reason": "VOD gone"}
            except (Exception, SystemExit) as e:   # this span only; the next one goes on
                entry = {"state": "retry", "reason": vodlib._last_line(str(e) or type(e).__name__)}
            state = _store(vod, cid, entry, data_dir, notes_dir, out)

        state = streams.load(vod, data_dir)   # the end status looks at all clips, with the dashboard's changes
        state["processor"] = streams.this_pc()
        streams.set_status(state, _end_status(state, earlier), data_dir)
        _note(state, notes_dir)
        return state
    finally:
        vodlib._release_lock(work / vodlib.LOCK)   # never another run's lock (it checks the pid)


def widen(vod, cid, before=0.0, after=0.0, data_dir=streams.DIR, notes_dir=NOTES / "streams"):
    """Make a fetched clip's span `before` s earlier and `after` s later (within the VOD) and mark it `refetch`,
    so the next fetch run (the dashboard's Fetch now) downloads it again. Downloads nothing; the clip keeps its
    versions, feedback and plan. Refuses a clip I approved or rejected, one never fetched, and a live run."""
    vod = vodlib.vod_id_from(vod)
    before, after = float(before), float(after)
    if before < 0 or after < 0 or not (before or after):
        raise FetchError("give --before and/or --after in seconds (more than 0)")
    if vodlib.is_running(streams.work_dir(vod)):
        raise FetchError(f"a run of {vod} is live: try again when it is done")
    state = streams.load(vod, data_dir)
    if state is None:
        raise FetchError(f"no stream {vod} in {data_dir}")
    cand = next((c for c in state.get("candidates") or [] if c["id"] == cid), None)
    clip = (state.get("clips") or {}).get(cid)
    if cand is None:
        raise FetchError(f"{cid}: no such moment in {vod}")
    if not isinstance(clip, dict) or not clip.get("inbox"):
        raise FetchError(f"{cid}: not fetched yet, so there is nothing to refetch")
    if clip.get("state") in HANDLED:
        raise FetchError(f"{cid}: already {clip['state']}")
    cand["start"] = max(0.0, cand["start"] - before)
    cand["end"] = cand["end"] + after
    if state.get("duration"):
        cand["end"] = min(cand["end"], float(state["duration"]))
    clip.update(state="refetch", widened={"before": before, "after": after})
    clip.pop("reason", None)
    streams.save(state, data_dir)
    _note(state, notes_dir)
    return state


def launch_fetch(vod, popen=subprocess.Popen, now=time.time):
    """Start `fetch.py run <vod>` in the background on the same run.lock as the intake. False when a run of
    that VOD is live or the process cannot start."""
    return vodlib.launch(vod, popen, now, script="fetch.py", args=("run",))


def resume(data_dir=streams.DIR, start=launch_fetch, work_dir=streams.work_dir):
    """Start the fetch of every stream that is picked, or stopped half-way (fetching with no live run here),
    on the PC that processed it. Returns the started ids."""
    started = []
    for state in streams.all_streams(data_dir):
        vod = state["vod"]
        status = state.get("status")
        if status != "picked" and not (status == "fetching" and not vodlib.is_running(work_dir(vod))):
            continue
        if may_fetch(state) and start(vod):
            started.append(vod)
    return started


def _f(seconds):
    return f"{seconds:.1f}"


def chat_lines(messages, offset, end):
    """`show`'s chat block of one clip: the messages sent during it, in clip-file time with the chat lag
    corrected (a message at VOD time t is about stream moment t - CHAT_DELAY). messages: vod.load_chat's
    [(offset s, text)] (no usernames), or None without chat -> no block; a quiet clip -> "chat: none"."""
    if messages is None:
        return []
    picked = [(t - CHAT_DELAY - offset, text) for t, text in messages if 0 <= t - CHAT_DELAY - offset <= end - offset]
    if not picked:
        return ["chat: none"]
    out = ["chat:"]
    for t, text in picked[:CHAT_LINES]:
        text = " ".join(text.split())
        out.append(f"  {_f(t)}  {text if len(text) <= CHAT_WIDTH else text[:CHAT_WIDTH - 1] + '…'}")
    if len(picked) > CHAT_LINES:
        out.append(f"  (+{len(picked) - CHAT_LINES} more chat lines)")
    return out


def show(vod, data_dir=streams.DIR, work=None):
    """What Claude needs to write the edit plan of every fetched clip, as compact text. The strips exist only on
    the processor PC: elsewhere it refuses and names that PC."""
    vod = vodlib.vod_id_from(vod)
    state = streams.load(vod, data_dir)
    if state is None:
        raise FetchError(f"no stream {vod} in {data_dir}")
    if not may_fetch(state):
        raise FetchError(f"stream {vod} was processed on {state['processor']}: its strips are only "
                         f"there (this PC is {streams.this_pc() or '?'}). Run show there.")
    work = Path(work) if work is not None else streams.work_dir(vod)
    verdicts = {m.get("id"): m for m in state.get("moments") or [] if isinstance(m, dict)}
    cands = {c["id"]: c for c in state.get("candidates") or []}
    clips = state.get("clips") or {}
    chat = vodlib.load_chat(work)
    out = [f"# {state.get('title') or vod} (stream {vod}, {state.get('date', '')}): clips to edit",
           f'In every plan set "stream": "{vod}" and "candidate": "<id>". All times below are seconds in the '
           "clip's own file (= the plan's src time). Silence kinds: moving = keep, chat = content, dead = cut "
           "candidate; nothing is cut automatically. Look at a strip (4 frames over the silence) before "
           "cutting a silence. Chat lines are the messages sent during the clip, at the moment they react to (lag "
           "corrected, no names): take a \"chat\" pop-up's text from them."]
    for cid, clip in clips.items():   # fetched, or a later edit state (rendering, preview, feedback, failed)
        if not isinstance(clip, dict) or clip.get("state") in NOT_FETCHED + HANDLED:
            continue
        c = cands.get(cid, {})
        offset = clip.get("offset") or 0
        v = verdicts.get(cid, {})
        out += ["", f"## {cid}  {clip.get('inbox')}  (offset {_f(offset)} s)",
                f'plan keys: "stream": "{vod}", "candidate": "{cid}"']
        if c:
            out.append(f"moment: {_f(c['start'] - offset)}-{_f(c['end'] - offset)}")
        out.append(f"hook \"{v.get('hook', '')}\" | type {v.get('type', '?')} | length {v.get('clip_length', '?')} "
                   f"| {v.get('reason', '')}")
        peaks = [p - offset for p in c.get("peaks") or [] if p - offset >= 0]
        out.append("peaks: " + (", ".join(_f(p) for p in peaks) or "none"))
        if clip.get("label_error"):
            out.append(f"silences: not labelled ({clip['label_error']})")
        else:
            labs = clip.get("silences") or []
            out.append("silences: " + ("; ".join(
                f"{_f(s['start'])}-{_f(s['end'])} {s['kind']}"
                + (f" (motion {s['motion']})" if s.get("motion") is not None else "") for s in labs)
                or "none"))
        for name in clip.get("strips") or []:
            out.append(f"strip: {work / 'strips' / name}")
        if c:
            out += chat_lines(chat, offset, _span(c["start"], c["end"], state.get("duration"))[1])
        out += _edit_lines(clip)
    pending = [f"{cid} ({c.get('state')}" + (f": {c['reason']}" if c.get("reason") else "") + ")"
               for cid, c in clips.items() if isinstance(c, dict) and c.get("state") in NOT_FETCHED]
    if pending:
        out += ["", "not fetched yet: " + ", ".join(pending)]
    handled = [f"{cid} ({c['state']}" + (f": {c['reject_reason']}" if c.get("reject_reason") else "") + ")"
               for cid, c in clips.items() if isinstance(c, dict) and c.get("state") in HANDLED]
    if handled:
        out += ["", "handled: " + ", ".join(handled)]
    return "\n".join(out)


def _edit_lines(clip):
    """Approval 2 of one clip: its state, plan, preview versions and my feedback (the input for "process the
    feedback")."""
    out = []
    if clip.get("state") != "fetched":
        out.append(f"state: {clip.get('state')}")
    if clip.get("plan"):
        b = clip.get("plan_b")   # single again after a pick (or B put alone): only the plan in use
        out.append(f"plan: {clip['plan']}" + (f"  B: {b}" if b and b != clip["plan"] and not clip.get("pick") else ""))
    versions = [v for v in clip.get("versions") or [] if isinstance(v, dict)]
    if versions:
        out.append("versions: " + ", ".join(f"v{v.get('v')} {streams.variant_tag(v)}{v.get('file')}" for v in versions))
    if streams.variant_pick(clip):
        out.append(streams.variant_pick(clip))
    for f in clip.get("feedback") or []:
        if isinstance(f, dict):
            out.append(f"feedback on v{f.get('version')} ({f.get('at')}): {' '.join(str(f.get('text', '')).split())}"
                       + streams.variants_tag(f))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stream clipper part 3: fetch the picked spans of a VOD.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="download the picked spans (resumes where it stopped)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p = sub.add_parser("show", help="print the fetched clips with silence labels and strips (for Claude)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p = sub.add_parser("widen", help="widen a fetched clip's span and mark it for a refetch (downloads nothing; "
                                     "then Fetch now on the dashboard)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p.add_argument("cid", help="the clip id, e.g. c02")
    p.add_argument("--before", type=float, default=0.0, help="seconds to add before the start")
    p.add_argument("--after", type=float, default=0.0, help="seconds to add after the end")
    args = ap.parse_args(argv)
    try:
        vod = vodlib.vod_id_from(args.vod)
    except ValueError as e:
        sys.exit(str(e))
    if args.cmd == "widen":
        try:
            state = widen(vod, args.cid, args.before, args.after)
        except FetchError as e:
            print(f"{vod}: {e}")
            return 1
        c = next(c for c in state["candidates"] if c["id"] == args.cid)
        print(f"{vod} {args.cid}: span now {c['start']:.1f}-{c['end']:.1f} s, marked refetch "
              f"(press Fetch now on the dashboard)")
        return 0
    if args.cmd == "show":
        try:
            print(show(vod))
        except FetchError as e:
            print(f"{vod}: {e}")
            return 1
        return 0
    vodlib._quiet_streams(vod)
    vodlib.lower_priority()
    try:
        state = fetch(vod)
    except FetchError as e:
        print(f"{vod}: {e}")
        return 1
    print(f"{vod}: {state['status']}")
    for cid, clip in (state.get("clips") or {}).items():
        print(f"  {cid}: {clip.get('state')}" + (f" ({clip['reason']})" if clip.get("reason") else ""))
    return 1 if state["status"].startswith("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
