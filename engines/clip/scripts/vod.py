"""VOD intake (stream clipper part 1): download a Twitch VOD's audio, viewer clips and chat replay, transcribe it,
turn the signals into candidate spans.

    python scripts/vod.py process <id|url>

Everything large lands in streams.work_dir(vod) (under %LOCALAPPDATA%), never in the synced folder;
only the small state (data/streams/<vod>.json) and the stream note (notes/streams/) sync.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import credentials
import learning
import streams
import vodsignals
from common import CODE, NOTES, ROOT, child_env, console_python, find_chat_tool, probe
from platforms import twitch
from platforms.base import PlatformError, http_json
from transcribe import transcribe_long

TRUNCATED_BY = 60      # an audio file this much shorter than the VOD was cut off by a killed download (s)
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
CREATE_NEW_PROCESS_GROUP = 0x00000200   # a Ctrl+C in the dashboard's console never reaches the run
CREATE_NO_WINDOW = 0x08000000           # a hidden console, inherited by ffmpeg/ffprobe/yt-dlp
LOCK = "run.lock"
RUN_LOG = "run.log"
STALE_LOCK = 6 * 3600   # a run.lock older than this is from a dead run (s)
STILL_ACTIVE = 259
QUIET_ENV = {"HF_HUB_DISABLE_PROGRESS_BARS": "1", "TQDM_DISABLE": "1"}   # no progress bars in a run without a console
FIRST_WORDS = 8
SIGNALS = ("audio", "words", "clips", "chat")
CHAT_FILE, CHAT_DONE = "chat.json", "chat.done"
# bots and Twitch's own notices say nothing about the moment
CHAT_BOTS = {"streamelements", "nightbot", "wizebot", "moobot", "fossabot", "streamlabs", "soundalerts",
             "sery_bot", "botrixoficial", "kofistreambot"}
_NOTICE = re.compile(r"\b(subscribed (at|with)|is gifting|gifted (a|\d+)|converted from a|continuing the gift)\b",
                     re.IGNORECASE)
GONE_PHRASES = ("does not exist", "subscriber", "http error 404", "has been deleted")
_ID = re.compile(r"\d+")
_AUDIO = re.compile(r"audio\.[A-Za-z0-9]{2,4}")   # audio.m4a, audio.mp4; never audio.mp4-Frag3 or audio.temp.mp4
_URL = re.compile(r"(?:^|//)(?:[\w-]+\.)?twitch\.tv/videos/(\d+)(?=$|[/?#])", re.IGNORECASE)


class VodGone(Exception):
    """The VOD is deleted, sub-only or expired: skip it, never retry."""


class DownloadError(Exception):
    """yt-dlp failed for another reason (network, tool problem): may be retried later."""


def vod_id_from(text):
    """'2311223344' or a twitch.tv/videos/<id> URL (with ?t=...) -> '2311223344'. Else ValueError."""
    s = str(text or "").strip()
    if _ID.fullmatch(s):
        return s
    m = _URL.search(s)
    if m:
        return m.group(1)
    raise ValueError(f"not a Twitch VOD id or URL: {text!r}")


def _existing_audio(dest):
    """The finished audio file in dest: a single plain extension only, so a killed download's leftovers
    (audio.mp4-Frag3, audio.mp4.ytdl, audio.temp.mp4, audio.m4a.part) never count."""
    for f in sorted(Path(dest).glob("audio.*")):
        if f.is_file() and _AUDIO.fullmatch(f.name) and f.suffix.lower() not in (".part", ".ytdl", ".tmp"):
            return f
    return None


def _remove_audio_leftovers(dest):
    for f in Path(dest).glob("audio.*"):
        if f.is_file():
            f.unlink(missing_ok=True)


def _last_line(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "unknown error"


def download_audio(vod, dest, run=subprocess.run):
    """Audio-only download with yt-dlp into dest/audio.<ext>. An existing file is reused (resume)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    have = _existing_audio(dest)
    if have:
        return have
    _remove_audio_leftovers(dest)   # fragments, .ytdl, temp files of a killed download: start clean
    url = f"https://www.twitch.tv/videos/{vod}"
    cmd = [sys.executable, "-m", "yt_dlp", "-f", "bestaudio/worst", "--no-part",
           "-o", str(dest / "audio.%(ext)s"), url]
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise DownloadError(f"cannot start yt-dlp: {e}") from e
    err = r.stderr or ""
    if r.returncode != 0:
        low = err.lower()
        if any(p in low for p in GONE_PHRASES):
            raise VodGone(_last_line(err))
        raise DownloadError(_last_line(err))
    got = _existing_audio(dest)
    if not got:
        raise DownloadError("yt-dlp finished but wrote no audio file")
    return got


def download_chat(vod, dest, run=subprocess.run):
    """The chat replay with TwitchDownloaderCLI into dest/chat.json; chat.done records that it ran ("ok" or
    "none"), so a failure is not retried every run. No tool installed: None and no marker (tried again once it is)."""
    dest = Path(dest)
    out, done = dest / CHAT_FILE, dest / CHAT_DONE
    if done.is_file():
        return out if done.read_text(encoding="utf-8").strip() == "ok" and out.is_file() else None
    tool = find_chat_tool()
    if tool is None:
        return None
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [str(tool), "chatdownload", "--id", str(vod), "-o", str(out), "--collision", "Overwrite"]
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        ok = r.returncode == 0 and out.is_file()
    except OSError:
        ok = False
    done.write_text("ok" if ok else "none", encoding="utf-8")
    return out if ok else None


def parse_chat(path):
    """[(offset s, text)] sorted by time, from a TwitchDownloaderCLI chat.json (comments[i].content_offset_seconds,
    comments[i].message.body). Bots and sub/gift notices are left out. Bad JSON raises ValueError."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for c in data.get("comments") or []:
        try:
            t = float(c["content_offset_seconds"])
            text = str(c["message"]["body"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        login = str(((c.get("commenter") or {}).get("name")) or "").lower()
        if not text or login in CHAT_BOTS or _NOTICE.search(text):
            continue
        out.append((t, text))
    out.sort(key=lambda m: m[0])
    return out


def load_chat(work):
    """The parsed chat of a stream's work dir, or None (no chat downloaded, or unreadable)."""
    work = Path(work)
    try:
        if (work / CHAT_DONE).read_text(encoding="utf-8").strip() != "ok":
            return None
        return parse_chat(work / CHAT_FILE)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------- the run

def lower_priority():
    """Below-normal process priority (Windows only), so the PC stays usable while a stream is processed."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetPriorityClass(k.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)


def _write_json(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)   # complete or absent, so a resume can trust the file


def _read_json(path):
    """The parsed file, or None when it is missing or unreadable (a half-written file is just 'not done')."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _warn(state, text):
    if text not in state.setdefault("warnings", []):
        state["warnings"].append(text)


def _unwarn(state, text):
    if text in state.get("warnings", []):
        state["warnings"].remove(text)


def _twitch_keys():
    creds = credentials.get("twitch")
    return creds if all(creds.get(k) for k in credentials.REQUIRED["twitch"]) else None


def _on_tokens(tokens):
    credentials.put("twitch", **tokens)


def _fetch_video(vod, http):
    """{id, title, created_at, duration, url} of this VOD from Helix, or None (no keys, API trouble, not found)."""
    creds = _twitch_keys()
    if not creds:
        return None
    try:
        return twitch.video(creds, vod, http, time.time, _on_tokens)
    except (PlatformError, KeyError, ValueError, TypeError):
        pass
    return None


def _bare_state(vod):
    """Only what the id tells us (no Twitch keys, or no answer): the duration comes from the audio later."""
    state = streams.new_state({"id": vod, "title": f"VOD {vod}", "created_at": "", "duration": 0,
                               "url": f"https://www.twitch.tv/videos/{vod}"})
    state["date"] = datetime.date.today().isoformat()
    return state


def _initial_state(vod, http):
    video = _fetch_video(vod, http)
    if video:
        return streams.new_state({**video, "url": video["url"] or f"https://www.twitch.tv/videos/{vod}"})
    return _bare_state(vod)


def _audio(vod, work, state, run):
    """The audio file; one cut short by a killed download (no .part with --no-part) is thrown away first."""
    have, duration = _existing_audio(work), state.get("duration") or 0
    if have and duration:
        try:
            got = probe(str(have))["duration"] or 0
        except SystemExit:   # ffprobe cannot read it at all
            got = 0
        if got < duration - TRUNCATED_BY:
            have.unlink()
    return download_audio(vod, work, run=run)


def _clips(work, state, http):
    """Viewer clips [{id, title, offset, duration, views}]. Cached in clips.json after a success only; no
    keys or an API failure give no clips and the warning, and the next run tries again."""
    cache = work / "clips.json"
    clips = _read_json(cache)
    if not isinstance(clips, list):
        clips, creds = None, _twitch_keys()
        if creds and state.get("created_at") and state.get("duration"):
            video = {"id": state["vod"], "created_at": state["created_at"], "duration": state["duration"]}
            try:
                clips = twitch.vod_clips(creds, video, http=http, on_tokens=_on_tokens)
            except (PlatformError, KeyError, ValueError, TypeError):
                clips = None
        if clips is not None:
            _write_json(cache, clips)
    if clips is None:
        _warn(state, "no viewer clips")
        return []
    _unwarn(state, "no viewer clips")
    return clips


def _transcript(audio, work, state, transcribe, config):
    out_dir = work / "transcript"
    data = _read_json(out_dir / "transcript.json")
    if not isinstance(data, dict) or "segments" not in data:
        data = transcribe(audio, out_dir, language="nl", model=config["model"], duration=state["duration"])
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_json(out_dir / "transcript.json", data)
    if data.get("device") == "cpu":
        _warn(state, "transcribed on CPU")
    return data


def _chat(vod, work, state, run):
    """The chat messages [(VOD s, text)], or None with the warning "no chat" (tool missing or download failed)."""
    download_chat(vod, work, run=run)
    messages = load_chat(work)
    if messages is None:
        _warn(state, "no chat")
    else:
        _unwarn(state, "no chat")
    return messages


LIVE_SIGNALS = ("clips", "chat")   # rebuilt every run, never cached in signals.npz


def _signals(audio, work, state, clips, transcript, chat=None):
    """({audio, words, clips, chat} per-second arrays, None for a missing signal; silences), saved in
    signals.npz and silences.json. The clips and chat series are never cached there: they are rebuilt from
    this run's clips and chat every time (cheap), so ones that arrive on a retry reach the signals."""
    file, sil_file = work / "signals.npz", work / "silences.json"
    duration = state["duration"]
    live = {"clips": vodsignals.clip_series(clips, duration),
            "chat": None if chat is None else vodsignals.chat_series(chat, duration)}
    silences = _read_json(sil_file)
    if file.is_file() and isinstance(silences, list):
        try:
            with np.load(file) as z:
                cached = {k: (z[k] if k in z.files else None) for k in SIGNALS if k not in LIVE_SIGNALS}
            return {**cached, **live}, silences
        except Exception:   # a half-written file (BadZipFile ...): compute again
            pass
    series = {"audio": None,
              "words": vodsignals.word_series(transcript, duration),
              **live}
    try:
        series["audio"] = vodsignals.audio_series(str(audio), duration)
    except SystemExit:   # common.run exits on an ffmpeg failure
        _warn(state, "no audio signal")
    try:
        import prep   # late: prep pulls in the speaker and voice models
        silences = [[s, e] for s, e in prep.silences(str(audio))]
    except SystemExit:
        silences = []
    _write_json(sil_file, silences)
    tmp = file.with_name("signals.tmp")
    with open(tmp, "wb") as f:
        np.savez(f, **{k: v for k, v in series.items() if v is not None and k not in LIVE_SIGNALS})
    os.replace(tmp, file)
    return series, silences


def _set(state, status, data_dir, notes_dir):
    streams.set_status(state, status, data_dir)
    write_note(state, notes_dir)


def _fail(state, vod, status, data_dir, notes_dir):
    state = state or _bare_state(vod)   # None: the state could not even be created
    streams.set_status(state, status, data_dir)
    try:
        write_note(state, notes_dir)
    except OSError:
        pass   # the status is saved; a locked note must not hide the real error
    return state


PART_C_KEYS = ("moments", "picks", "mode", "condensed")   # Claude's verdicts and what came of them


def _keep_extra(extra, found, score, series, transcript, silences, max_span):
    """Claude's transcript candidates (x..) re-scored against this intake; the ones that now overlap a signal
    candidate by more than half go (that moment has its own sheet now). Ids, why, x_last and transcript_read stay."""
    if not extra:
        return []
    import transcriptpick   # late: it imports moments, which imports this module
    scores = transcriptpick.uncapped_scores(score, series, transcript, max_span)
    kept = []
    for x in extra:
        span = (float(x["start"]), float(x["end"]))
        if any(transcriptpick.too_close(span, (c["start"], c["end"])) for c in found):
            continue
        body = transcriptpick.rescore(span, score, series, transcript, silences)
        kept.append({**x, **body, "near": transcriptpick._near(span, found),
                     "would_rank": transcriptpick.would_rank(body["score"], scores)})
    return kept


def process(vod, http=http_json, run=subprocess.run, transcribe=transcribe_long, data_dir=streams.DIR,
            notes_dir=NOTES / "streams", reprocess=False):
    """Run (or resume) the whole intake of one VOD and return its state. Each step is skipped when its output
    is already in work_dir. VodGone -> 'skipped: VOD gone'; any other failure -> 'failed: <why>' (run again
    to resume).

    A stream that already has `moments` (Claude's verdicts) is left alone, status and all, unless
    `reprocess`: that clears moments, picks, mode and condensed first and runs the intake again. Once the fetch
    has started (status in PAST_PICKED) even `reprocess` leaves it alone: its clips would lose their moments."""
    vod = vod_id_from(vod)
    existing = streams.load(vod, data_dir)
    work = streams.work_dir(vod)
    past_pick = bool(existing) and existing.get("status") in streams.PAST_PICKED
    if past_pick and reprocess or existing and existing.get("moments") and not reprocess:
        if _claim_lock(work / LOCK):   # launch() took the lock for this run: nothing runs, so give it back
            _release_lock(work / LOCK)
        return existing
    owned = _claim_lock(work / LOCK)
    state = streams.load(vod, data_dir)
    if state and reprocess:
        for key in PART_C_KEYS:
            state.pop(key, None)
    extra = [c for c in (state or {}).get("candidates") or [] if str(c.get("id", "")).startswith("x")]
    try:
        if state is None:
            state = _initial_state(vod, http)
        config = streams.settings(data_dir)

        state["processor"] = streams.this_pc()   # from the first save on: another PC must not resume this run
        _set(state, "downloading", data_dir, notes_dir)
        audio = _audio(vod, work, state, run)
        if not state.get("duration"):
            state["duration"] = int(probe(str(audio))["duration"])
        clips = _clips(work, state, http)
        chat = _chat(vod, work, state, run)

        _set(state, "transcribing", data_dir, notes_dir)
        transcript = _transcript(audio, work, state, transcribe, config)

        _set(state, "signals", data_dir, notes_dir)
        series, silences = _signals(audio, work, state, clips, transcript, chat)

        score = vodsignals.combine(series, config["weights"])
        found = vodsignals.build_candidates(score, vodsignals.find_peaks(score), series, transcript,
                                            max_span=config["max_span"], max_candidates=config["max_candidates"])
        vodsignals.add_silences(found, silences)
        found += _keep_extra(extra, found, score, series, transcript, silences, config["max_span"])
        found.sort(key=lambda c: (c["start"], c["id"]))
        state.update(candidates=found, curve=vodsignals.curve(score), transcript_required=True)
        _set(state, "candidates", data_dir, notes_dir)
        if extra or reprocess:
            learning.write_record_safe(state, data_dir)
    except VodGone:
        state = _fail(state, vod, "skipped: VOD gone", data_dir, notes_dir)
    except (Exception, SystemExit) as e:
        state = _fail(state, vod, f"failed: {e or type(e).__name__}", data_dir, notes_dir)
    finally:
        if owned:
            _release_lock(work / LOCK)   # whatever the outcome; never another run's lock
    return state


# ---------------------------------------------------------------------------------- new VODs, hourly

def _console_python(exe=None):
    """common.console_python (kept under this name for callers and tests)."""
    return console_python(exe)


def _pid_alive(pid):
    """True while a process with this pid runs."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True   # it exists, owned by someone else
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5   # ERROR_ACCESS_DENIED: it exists; anything else: no such process
    try:
        code = wintypes.DWORD()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def _lock_pid(lock):
    """The pid in a run.lock ({"pid": ..., "time": ...}), or None (no lock, unreadable, an old time-only lock)."""
    try:
        data = json.loads(Path(lock).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = data.get("pid") if isinstance(data, dict) else None
    return pid if isinstance(pid, int) and not isinstance(pid, bool) else None


def _write_lock(lock, pid, now=time.time):
    Path(lock).write_text(json.dumps({"pid": pid, "time": int(now())}), encoding="utf-8")


def _lock_stale(lock, now):
    """A lock is stale when its process is gone (crash, power-off, reboot) or it is older than STALE_LOCK.
    Raises FileNotFoundError when there is no lock."""
    age = now() - Path(lock).stat().st_mtime
    pid = _lock_pid(lock)
    return age > STALE_LOCK or (pid is not None and not _pid_alive(pid))


def is_running(work, now=time.time):
    """True when a live run holds the lock in this work dir (runs on this PC only show here)."""
    try:
        return not _lock_stale(Path(work) / LOCK, now)
    except OSError:
        return False


def _take_lock(lock, now, pid=None):
    """Create the lock file exclusively (with `pid`, default this process); a stale lock is removed and taken over."""
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if not _lock_stale(lock, now):
                    return False
                lock.unlink()
            except FileNotFoundError:
                pass   # released in the meantime: try again
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid() if pid is None else pid, "time": int(now())}))
        return True
    return False


def _claim_lock(lock):
    """At the start of process(): True when this run owns the lock. launch() writes the child's pid after the
    spawn; should the child get here first, the lock still holds the launcher's (the parent's) pid and is taken
    over. With no lock (or a stale one) a manual run takes it too; a live lock of another run is left alone."""
    pid = _lock_pid(lock)
    if pid == os.getpid():
        return True
    if pid is not None and pid == os.getppid():
        try:
            _write_lock(lock, os.getpid())
            return True
        except OSError:
            return False
    try:
        return _take_lock(Path(lock), time.time)
    except OSError:
        return False


def _release_lock(lock):
    if _lock_pid(lock) == os.getpid():
        Path(lock).unlink(missing_ok=True)


def launch(vod, popen=subprocess.Popen, now=time.time, script="vod.py", args=("process",)):
    """Start `<script> <args> <vod>` (default `vod.py process <vod>`; `fetch.py run` for the fetch) in the
    background at below-normal priority, with a hidden console and its output appended to work_dir/run.log. False when that VOD is already being processed (a live run.lock in its
    work_dir) or the process cannot start. The lock holds the child's pid; process() removes it when it ends."""
    work = streams.work_dir(vod)
    lock = work / LOCK
    if not _take_lock(lock, now):
        return False
    try:
        with open(work / RUN_LOG, "ab") as log:   # closed here after the spawn; the child keeps its own handle
            proc = popen([_console_python(), str(CODE / "scripts" / script), *args, vod], cwd=ROOT,
                         close_fds=True, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         env=child_env(**QUIET_ENV, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8"),
                         creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS | CREATE_NEW_PROCESS_GROUP)
    except OSError:
        lock.unlink(missing_ok=True)
        return False
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and not isinstance(pid, bool) and _lock_pid(lock) == os.getpid():   # child not there yet
        try:
            _write_lock(lock, pid, now)
        except OSError:
            pass   # the launcher's pid stays; the child claims the lock when it starts
    return True


def check(http=http_json, start=launch, data_dir=streams.DIR, now=time.time):
    """The hourly look for new VODs: start every one that has no state yet and was created after `since`.
    Nothing happens unless this PC is the processor, Twitch keys exist and the channel is offline (Twitch
    lists the running broadcast as a VOD too). Returns the started ids; a Twitch problem gives []."""
    if not streams.is_processor(data_dir):
        return []
    since = streams.settings(data_dir)["since"]
    creds = _twitch_keys()
    if not since or not creds:   # no 'since' yet: turning it on must not process the backlog
        return []
    try:
        if twitch.is_live(creds, http=http, now=now, on_tokens=_on_tokens):
            return []
        videos = twitch.latest_vods(creds, http=http, now=now, on_tokens=_on_tokens)
    except PlatformError:
        return []
    started = []
    for video in videos:
        if streams.load(video["id"], data_dir) is not None or video["created_at"] < since:
            continue
        streams.save(streams.new_state(video), data_dir)
        if start(video["id"]):
            started.append(video["id"])
        else:   # locked or could not start: drop the empty state so the next hourly check tries again
            state = streams.load(video["id"], data_dir)
            if state and state.get("status") == "new":
                (data_dir / f"{video['id']}.json").unlink(missing_ok=True)
    return started


# ---------------------------------------------------------------------------------------------- the note

def _hms(seconds):
    s = int(round(max(float(seconds), 0)))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _twitch_t(seconds):
    s = int(max(float(seconds), 0))
    return f"{s // 3600}h{s % 3600 // 60}m{s % 60}s"


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _first_words(text):
    words = str(text or "").split()
    return " ".join(words[:FIRST_WORDS]) + ("..." if len(words) > FIRST_WORDS else "")


def _strongest(signals):
    best = max(signals.items(), key=lambda kv: kv[1], default=None)
    return best[0] if best and best[1] > 0 else ""


def _k(n):
    """2000 -> '2k', 2400 -> '2.4k', 16000 -> '16k', 900 -> '900'."""
    if n >= 1000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(n)


def _band(estimate):
    """'2–4k' (or '900–1.2k'): the low and high of one platform's estimate, '' when there is none."""
    low, high = (estimate or {}).get("low"), (estimate or {}).get("high")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        return ""
    lo, hi = _k(int(low)), _k(int(high))
    if lo.endswith("k") and hi.endswith("k"):
        lo = lo[:-1]
    return f"{lo}–{hi}"


def _moment_lines(state):
    """The 'Moments' table (kept, by rank) and the 'Skipped' list of Claude's verdicts; [] without verdicts."""
    verdicts = state.get("moments")
    if not verdicts:
        return []
    vod = state["vod"]
    starts = {c["id"]: c["start"] for c in state.get("candidates") or []}

    def when(cid):
        if cid not in starts:
            return None
        return f"[{_hms(starts[cid])}](https://www.twitch.tv/videos/{vod}?t={_twitch_t(starts[cid])})"

    keep = sorted((v for v in verdicts if v.get("keep")), key=lambda v: v.get("rank") or 0)
    picks = state.get("picks") or {}   # once I have ticked (or "do it all" has), a 'me' column says what became of each
    lines = ["## Moments", ""]
    if keep:
        lines += ["| rank | time | type | TikTok | YouTube | reason |" + (" me |" if picks else ""),
                  "|---|---|---|---|---|---|" + ("---|" if picks else "")]
        for v in keep:
            est = v.get("estimate") or {}
            me = f" {picks.get(v['id']) or '-'} |" if picks else ""
            lines.append(f"| {v.get('rank', '')} | {when(v['id']) or v['id']} | {_cell(v.get('type', ''))} | "
                         f"{_band(est.get('tiktok'))} | {_band(est.get('youtube'))} | {_cell(v.get('reason', ''))} |{me}")
    else:
        lines.append("Nothing kept.")
    skipped = [v for v in verdicts if not v.get("keep")]
    if skipped:
        lines += ["", "## Skipped", ""]
        for v in skipped:
            lines.append(f"- {when(v['id']) or v['id']} {_cell(v.get('type', ''))}: {_cell(v.get('reason', ''))}")
    return lines + [""]


def _clip_lines(state):
    """The 'Clips' table of the fetched spans (id, time, state, inbox file, reason); [] before the fetch."""
    clips = state.get("clips")
    if not clips:
        return []
    starts = {c["id"]: c["start"] for c in state.get("candidates") or []}
    lines = ["## Clips", "", "| id | time | state | file | reason |", "|---|---|---|---|---|"]
    for cid, clip in clips.items():
        when = _hms(starts[cid]) if cid in starts else "-"
        lines.append(f"| {cid} | {when} | {_cell(clip.get('state', ''))} | {_cell(clip.get('inbox') or '-')} | "
                     f"{_cell(clip.get('reason') or '')} |")
    lines.append("")
    for cid, clip in clips.items():   # approval 2: previews, my feedback, the outcome
        more = _clip_details(clip) if isinstance(clip, dict) else []
        if more:
            lines += [f"### {cid}", ""] + more + [""]
    return lines


def _clip_details(clip):
    """Versions (file, PC, time), feedback (version, time, text), sound tip, reject reason, output of one clip."""
    def one_line(text):
        return " ".join(str(text).split())

    out = []
    versions = [v for v in clip.get("versions") or [] if isinstance(v, dict)]
    if versions:
        out.append("- versions: " + ", ".join(
            f"v{v.get('v')} {streams.variant_tag(v)}`{v.get('file')}` ({v.get('pc') or '?'}, {v.get('at')})"
            for v in versions))
    if streams.variant_pick(clip):
        out.append("- " + streams.variant_pick(clip).replace("picked ", "picked: ", 1))
    for f in clip.get("feedback") or []:
        if isinstance(f, dict):
            out.append(f"- feedback on v{f.get('version')} ({f.get('at')}): {one_line(f.get('text', ''))}"
                       + streams.variants_tag(f))
    if clip.get("sound_tip"):
        out.append(f"- sound tip: {one_line(clip['sound_tip'])}")
    if clip.get("state") in ("rejected", "trial ended"):
        reason = one_line(clip.get("reject_reason") or "")
        out.append("- rejected" + (f": {reason}" if reason else ""))
    if clip.get("output"):
        out.append(f"- output: {clip['output']}" + (f" (v{clip['approved']} approved)" if clip.get("approved") else ""))
    return out


def write_note(state, notes_dir=NOTES / "streams"):
    """notes/streams/<date> <vod>.md: frontmatter, Twitch link, warnings, Claude's moments and skips (once
    there are verdicts) and the candidate table. Rewritten whole on every status change."""
    notes_dir = Path(notes_dir)
    notes_dir.mkdir(parents=True, exist_ok=True)
    vod = state["vod"]
    date = state.get("date") or "undated"
    url = state.get("url") or f"https://www.twitch.tv/videos/{vod}"
    candidates = state.get("candidates") or []
    lines = ["---", "type: stream", f"vod: {json.dumps(str(vod))}", f"date: {date}",
             f"status: {json.dumps(str(state.get('status', '')), ensure_ascii=False)}",
             f"candidates: {len(candidates)}", "tags: [stream]", "---",
             f"# {state.get('title') or f'VOD {vod}'}", "", f"[Watch on Twitch]({url})", ""]
    if state.get("warnings"):
        lines += ["## Warnings", ""] + [f"- {w}" for w in state["warnings"]] + [""]
    lines += _moment_lines(state)
    lines += _clip_lines(state)
    lines += ["## Candidates", ""]
    if candidates:
        lines += ["| time | length | source | score | strongest signal | first words |", "|---|---|---|---|---|---|"]
        for c in candidates:
            link = f"[{_hms(c['start'])}](https://www.twitch.tv/videos/{vod}?t={_twitch_t(c['start'])})"
            lines.append(f"| {link} | {_hms(c['end'] - c['start'])} | {c.get('source') or 'signals'} | "
                         f"{float(c['score']):.2f} | "
                         f"{_strongest(c.get('signals') or {})} | {_cell(_first_words(c.get('text')))} |")
    else:
        lines.append("No candidates yet.")
    path = notes_dir / f"{date} {vod}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _quiet_streams(vod):
    """A run without a console (pythonw, or started without std handles) has sys.stdout/sys.stderr = None, and
    huggingface_hub's tqdm bars crash on that while WhisperModel loads: reopen both on work_dir/run.log and
    switch the bars off (before faster_whisper is imported)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    for k, v in QUIET_ENV.items():
        os.environ.setdefault(k, v)
    try:
        log = open(streams.work_dir(vod) / RUN_LOG, "a", encoding="utf-8", buffering=1)
    except OSError:
        log = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stream clipper part 1: process a Twitch VOD.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="download, transcribe and find candidates (resumes where it stopped)")
    p.add_argument("vod", help="VOD id or twitch.tv/videos/<id> URL")
    p.add_argument("--reprocess", action="store_true",
                   help="redo a stream that already has moments (clears moments, picks, mode, condensed)")
    args = ap.parse_args(argv)
    try:
        vod = vod_id_from(args.vod)
    except ValueError as e:
        sys.exit(str(e))
    _quiet_streams(vod)
    lower_priority()
    state = process(vod, reprocess=args.reprocess)
    if args.reprocess and state.get("status") in streams.PAST_PICKED:   # refused: clips of its picks exist
        print(f"{vod}: the fetch of {vod} has started, nothing changed")
        return 1
    print(f"{vod}: {state['status']} ({len(state.get('candidates') or [])} candidates)")
    if state.get("moments") and not args.reprocess:
        print("  has moments, left alone; to redo it from the candidates: process <vod> --reprocess")
    for w in state.get("warnings") or []:
        print(f"  warning: {w}")
    return 1 if state["status"].startswith("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
