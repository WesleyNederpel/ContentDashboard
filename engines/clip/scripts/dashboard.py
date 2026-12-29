"""ClipEditor dashboard: a local web app (http://localhost:8765) to run the pipeline and see the stats of
every video on TikTok, Instagram and YouTube. Design: notes/dashboard-design.md

    python scripts/dashboard.py --app        # start (if needed) + open the app window (the Start-menu shortcut)
    python scripts/dashboard.py --serve      # server only, stops when no window has been open for 30 s
    python scripts/dashboard.py --snapshot   # fetch all platforms once, no server (hourly scheduled task)
    python scripts/dashboard.py --post       # the posting queue once (scheduled every 15 min)
    python scripts/dashboard.py --install    # Start-menu shortcut + hourly task + posting task on this PC (--uninstall)
"""
import argparse
import datetime
import errno
import html
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if "--engine" in sys.argv:   # the engine's own imports write no __pycache__ into the (read-only) code folder
    sys.dont_write_bytecode = True

import credentials
import dashdata
import fetch
import inboxreview
import jobs
import longform
import matching
import playbook
import postqueue
import refresh
import statsstore
import streams
import taste
import trials
import variants
import vod
import watch
import common
from common import (AUDIO_EXTS, CLIP_NOTES, CODE, FFMPEG, IMAGE_EXTS, INBOX, OUTPUT, OVERLAYS, ROOT, SFX, TEMP,
                    VIDEO_EXTS, console_python, probe, rel, temp_dir)
from jobs import DryRuns, plans_dir, recycle_bin
from platforms import instagram, manual, tiktok, twitch, youtube_auth
from platforms.base import PlatformError, http_json

POST_LOG = TEMP / "post.log"   # the 15-min posting run is pythonw: what it prints goes nowhere
POST_LOG_MAX = 1024 * 1024       # then the old file moves to post.log.1

PORT = 8765
IDLE_EXIT = 150       # seconds without a heartbeat (and no job) before the server stops; Edge runs a minimized
                      # page's timers about once a minute, so this must stay well above 60
WEB = CODE / "dashboard"
MEDIA = {"output": OUTPUT, "sfx": SFX, "overlays": OVERLAYS}
MEDIA_EXTS = AUDIO_EXTS | VIDEO_EXTS | IMAGE_EXTS
OAUTH_TTL = 600       # a TikTok or Google login has 10 min to come back
PREVIEW_LINE = re.compile(r"^Preview: ([^/\\]+-v(\d+)\.mp4)$")   # render.py --preview's last line
SETTINGS_FIELDS = {"tiktok": ("client_key", "client_secret"), "youtube": ("api_key", "handle", "client_id", "client_secret"),
                   "instagram": ("app_secret", "token", "account_id"), "twitch": ("client_id", "client_secret", "login"),
                   "discord": ("token", "channel_id", "user_id")}   # the review bot (notes/discord-review-design.md)


def discord_settings():
    """The saved Discord settings (secrets.json "discord"); `on` is always a bool, False until switched on."""
    s = dict(credentials.get("discord"))
    s["on"] = bool(s.get("on"))
    return s


class NoJobs:
    def busy(self):
        return False


def datetime_utc(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)


def learning_state(data_dir, now=time.time):
    """When the daily learning and the weekly playbook rewrite last ran. Late = the daily is more than 2 days old,
    the rewrite more than 8 (Dutch dates); a run that never happened counts as late, so a silent stop shows up.
    A broken state file reads as "never": it must not break the stats API."""
    try:
        st = playbook.state(data_dir)
    except Exception:
        st = {}
    today = postqueue.to_dutch(datetime_utc(now())).date()

    def one(key, limit):
        try:
            day = datetime.date.fromisoformat(st.get(key))
        except (TypeError, ValueError):
            return None, True
        return day.isoformat(), (today - day).days > limit

    daily, daily_late = one("daily", 2)
    week, week_late = one("week", 8)
    return {"daily": daily, "week": week, "daily_late": daily_late, "week_late": week_late}


class App:
    """Server state shared by all requests."""

    def __init__(self, jobs=None, port=PORT):
        self.jobs = jobs if jobs is not None else NoJobs()
        self.dry = DryRuns()
        self.port = port
        self.engine = False                   # serve(engine=True) sets it: GET /api/engine answers only then
        self.last_beat = time.time()
        self.oauth = {}  # login state -> (code verifier, created); Google states start with "yt-"
        self.data_dir = statsstore.DATA
        self.now = time.time                  # tests swap the clock
        self.streams_dir = streams.DIR        # tests point these four at temp dirs and a fake launch
        self.notes_dir = vod.NOTES / "streams"
        self.work_dir = streams.work_dir
        self.plans_dir = plans_dir()     # likewise for the plans folder
        self.launch = vod.launch
        self.launch_fetch = fetch.launch_fetch   # tests swap this too: no test starts a real fetch.py run
        self.previews_dir = TEMP / "previews"   # approval 2 (the clip routes): tests point these at temp dirs and
        self.clip_notes = CLIP_NOTES            # a fake recycle, so no test touches output/, notes/clips/ or
        self.output_dir = OUTPUT                # the Recycle Bin
        self.inbox = INBOX
        self.recycle = recycle_bin
        self.review_dir = inboxreview.DIR       # inbox / announcement previews (tests: a temp dir)
        self.final_dir = longform.FINAL_DIR     # long videos: Approve moves them here (OneDrive\ClipEditor Long)
        self.long_root = longform.LONG_ROOT     # and recycles their downloaded footage <long_root>/<name>/
        self.beat_file = watch.BEAT             # the watcher's heartbeat: is a Claude session active?
        self.hidden_file = statsstore.DATA / "hidden.json"   # videos hidden from the Videos screen
        self.state_lock = threading.Lock()      # around every load-modify-save of a stream state here (Ruling D15)
        self.discord = None                     # discordbot.Bot, set by serve(); tests inject a fake
        self.was_processor = None               # idle()'s last look at the processor switch (None: not looked yet)
        self.write_startup = write_startup      # start at login (tests swap these two: no real shortcut)
        self.remove_startup = remove_startup

    def in_use_for(self, item=None, name=None):
        """in_use for jobs.approve / clean_rejected_clip: path -> the open plans that still use it, ignoring the
        plans of item (a stream clip or inbox entry) and <name>.json / <name>.b.json (the Clips tab's note name)."""
        skip = plan_files(item or {}) | ({f"{name}.json", f"{name}.b.json"} if name else set())
        return lambda p: jobs.plans_using(p, self.plans_dir, self.clip_notes, self.streams_dir, self.review_dir,
                                          skip=skip)

    def discord_alive(self):
        """True while the Discord bot keeps the dashboard alive without a window: on, and this PC is the processor.
        A PC that just became the processor (Activity's switch, here or synced from the other PC) starts the bot;
        on the PC that stopped being it, the bot's tick stops syncing and the dashboard may close."""
        if not discord_settings()["on"]:
            self.was_processor = None
            return False
        proc = streams.is_processor(self.streams_dir)
        if proc and self.was_processor is False and self.discord is not None:
            self.discord.start()
        self.was_processor = proc
        return proc

    def idle(self, now=None):
        now = time.time() if now is None else now
        if self.discord_alive():
            return False
        # the TikTok login page replaces the dashboard in the window, so no heartbeats come until it redirects back
        login_pending = any(now - created < OAUTH_TTL for _, created in self.oauth.values())
        return now - self.last_beat > IDLE_EXIT and not login_pending and not self.jobs.busy()

    def allowed_hosts(self):
        return {f"localhost:{self.port}", f"127.0.0.1:{self.port}"}


def safe_path(base, rel):
    """base/rel resolved, or None when it would leave base."""
    try:
        base = Path(base).resolve()
        p = (base / rel).resolve()
    except (OSError, ValueError):
        return None
    return p if p == base or base in p.parents else None


def library():
    items = []
    for kind, folder in (("sfx", SFX), ("overlays", OVERLAYS)):
        for f in sorted(folder.rglob("*")):
            if f.is_file() and f.suffix.lower() in MEDIA_EXTS:
                items.append({"kind": kind, "path": f.relative_to(folder).as_posix(), "name": f.stem,
                              "ext": f.suffix.lower(), "size": f.stat().st_size})
    return items


def thumbnail(video):
    """A small JPEG of the output at 1 s, cached in temp."""
    src = ROOT / video["output"] if video.get("output") else None
    if not src or not src.exists():
        return None
    out = temp_dir("dashboard", "thumbs") / f"{video['name']}-{int(src.stat().st_mtime)}.jpg"
    if not out.exists():  # two cards can ask at once: write aside, then rename, so nobody serves half a JPEG
        part = out.with_name(f"{out.stem}.{secrets.token_hex(4)}.part.jpg")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", "1", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=270:-2", str(part)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            os.replace(part, out)
        except OSError:
            part.unlink(missing_ok=True)
    return out if out.exists() else None


# --- approval 2: stream clip previews ----------------------------------------------------------------------
def _iso(t=None):
    """UTC with milliseconds, one fixed format: versions and feedback compare as strings."""
    t = time.time() if t is None else t
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _note_quietly(state, notes_dir):
    """Refresh the stream note; a locked note must not hide that the state is saved."""
    try:
        vod.write_note(state, notes_dir)
    except OSError:
        pass


def _unlink_quietly(path):
    """Best effort: a file still open (a paused player in the tab) stays as a stray temp file."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _delete_preview(folder, file):
    """A preview version's mp4, half-rendered part and log stub (temp files, never synced); best effort."""
    p = safe_path(folder, str(file or ""))
    if not p or p.parent != Path(folder).resolve() or not p.name.endswith(".mp4"):
        return
    for f in (p, p.with_name(p.stem + ".part.mp4"), p.with_suffix(".md")):
        _unlink_quietly(f)


def _inbox_fragment(clip, inbox):
    """The clip's inbox fragment when it is a file directly inside the inbox, else None."""
    frag = safe_path(inbox, Path(clip["inbox"]).name) if clip.get("inbox") else None
    return frag if frag and frag.parent == Path(inbox).resolve() and frag.is_file() else None


def clean_rejected_clip(clip, previews_dir, inbox, recycle, in_use=None):
    """The files of a rejected clip: its inbox fragment to the Recycle Bin (only inside the inbox, and not while
    in_use(fragment) names an open plan that still uses it), then its previews deleted (temp files, best effort).
    The fragment goes first: when recycle raises, nothing has changed (the error is raised, so Reject can be pressed
    again)."""
    frag = _inbox_fragment(clip, inbox)
    if frag and not (in_use and in_use(frag)):
        recycle(frag)
    for v in clip.get("versions") or []:   # best effort: an open preview stays as a stray temp file
        if isinstance(v, dict):
            _delete_preview(previews_dir, v.get("file"))
    _delete_dropped(clip, previews_dir)


def _move_whole(src, dest):
    """src -> dest all or nothing: a rename; across drives a copy to <dest>.part.mp4, then a rename. On an
    OSError nothing has changed (src kept, no part file); a source that cannot be removed after the copy stays."""
    try:
        return os.replace(src, dest)
    except OSError as e:
        if e.errno != errno.EXDEV and getattr(e, "winerror", None) != 17:   # 17: not the same drive
            raise
    part = dest.with_name(dest.stem + ".part" + dest.suffix)
    try:
        shutil.copyfile(src, part)
        os.replace(part, dest)
    except BaseException:
        _unlink_quietly(part)
        raise
    _unlink_quietly(src)


class ApproveError(Exception):
    """An approval that could not start: nothing changed. status is the HTTP status the dashboard answers."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def in_use_message(result):
    """One line on the inbox files Approve kept because an open plan still uses them, or None."""
    used = result.get("in_use") or []
    return "; ".join(f"kept {u['src']}: still used by {', '.join(u['plans'])}" for u in used) or None


def plan_files(item):
    """The plan files of a stream clip or inbox entry (A, B and every version's): skipped by plans_using, since
    the item being approved or rejected does not keep its own sources."""
    files = {item.get("plan"), item.get("plan_b")}
    files |= {v.get("plan") for v in item.get("versions") or [] if isinstance(v, dict)}
    return {Path(str(f)).name for f in files if f}


def approve_version(entry, n, previews_dir, out_dir, clip_notes, inbox, recycle, queue_dir, folder=None,
                    front_extra=None, in_use=None):
    """Version entry n approved: its mp4 to out_dir/<name>.mp4 as is, its stub to clip_notes/<name>.md (plus the
    frontmatter line front_extra, an A/B pick line, added before it is written, so jobs.approve sees it), then the
    normal approval clean-up (jobs.approve with folder and queue_dir: None = no posting queue). Returns
    (out, result); raises ApproveError when nothing changed. Used by Review's Approve and by trials.py (a stream
    clip whose Trial Reel is live is approved at once)."""
    file = str(entry.get("file") or "")
    mp4 = safe_path(previews_dir, file)
    m = re.fullmatch(rf"(.+)-v{n}\.mp4", file)
    if not m or not mp4 or mp4.parent != Path(previews_dir).resolve() or not mp4.is_file():
        pc = entry.get("pc") or "?"
        raise ApproveError(404, f"preview v{n} is on {pc}" if pc != streams.this_pc()
                           else f"preview v{n} is no longer on this PC")
    name, stub = m.group(1), mp4.with_suffix(".md")
    if not stub.is_file():
        raise ApproveError(404, f"the log note of preview v{n} is missing")
    out, note = Path(out_dir) / f"{name}.mp4", Path(clip_notes) / f"{name}.md"
    for existing in (out, note):
        if existing.exists():
            raise ApproveError(409, f"{rel(existing)} exists already: rename the plan's name or remove that file "
                                    "first")
    text = stub.read_text(encoding="utf-8")
    text = re.sub(r"^output: .*$", lambda _: f"output: {json.dumps(rel(out))}", text, count=1, flags=re.M)
    text = re.sub(r"^- Output: `.*`$", lambda _: f"- Output: `{rel(out)}`", text, flags=re.M)
    text = _front_extra(text, front_extra)
    out.parent.mkdir(parents=True, exist_ok=True)
    note.parent.mkdir(parents=True, exist_ok=True)
    try:   # the one step that must not half happen; a preview open in a player cannot be renamed
        _move_whole(mp4, out)
    except OSError as e:
        raise ApproveError(409, f"preview v{n} could not be moved to {rel(out)} ({e.strerror or e}): it is "
                                "probably still open in a player; close it and press Approve again. Nothing "
                                "changed") from e
    # the video is in output/: every step from here is best effort and the clip state is always saved
    try:   # a gone fragment (approved on the other PC) is listed in `missing`, not an error
        note.write_text(text, encoding="utf-8")
        result = jobs.approve(name, recycle=recycle, notes_dir=clip_notes, inbox=inbox, folder=folder,
                              queue_dir=queue_dir, in_use=in_use)
        if result.get("in_use"):
            result["note"] = in_use_message(result)
    except Exception as e:   # jobs.approve stops before `status: approved`: the Clips tab redoes it
        hint = f", then move {folder}/ to the Recycle Bin yourself" if folder else ""   # it knows no folder
        result = {"recycled": [], "missing": [], "kept": [],
                  "error": f"clean-up failed: {e}; finish it with Approve in the Clips tab{hint}"}
    if note.is_file():   # else the stub is all that is left of the log
        _unlink_quietly(stub)
    return out, result


def approve_clip(clip, n, previews_dir, output_dir, clip_notes, inbox, recycle, queue_dir, in_use=None):
    """A stream clip's version n approved (approve_version, into the posting queue), its other versions deleted
    and the clip dict updated to `done` (the caller saves the state). Returns the result; raises ApproveError
    (the clip unchanged)."""
    entry = next((v for v in clip.get("versions") or [] if isinstance(v, dict) and v.get("v") == n), None)
    if entry is None:
        raise ApproveError(404, f"no preview v{n}")
    out, result = approve_version(entry, n, previews_dir, output_dir, clip_notes, inbox, recycle, queue_dir,
                                  front_extra=pick_line(clip), in_use=in_use)
    for other in clip.get("versions") or []:
        if isinstance(other, dict) and other is not entry:
            _delete_preview(previews_dir, other.get("file"))
    _delete_dropped(clip, previews_dir)
    clip.update(state="done", output=rel(out), approved=n)
    return result


def _front_extra(text, extra):
    """text with the line extra added at the end of its YAML frontmatter (a new frontmatter without one)."""
    if not extra:
        return text
    if text.startswith("---\n"):
        end = text.find("\n---", 3)
        if end >= 0:
            return text[:end + 1] + extra + "\n" + text[end + 1:]
    return f"---\n{extra}\n---\n" + text


# --- A/B pick: Review's Pick / Pick + feedback (notes/ab-variants-design.md) -------------------------------------
def pick_line(item):
    """The note's frontmatter line of an item with a `pick`, e.g. 'pick: "b (hook, zooms)"'; None without one."""
    pick = item.get("pick")
    if not isinstance(pick, dict) or pick.get("chosen") not in VARIANTS:
        return None
    cats = ", ".join(str(c) for c in _as_list(pick.get("differs")))
    return "pick: " + json.dumps(pick["chosen"] + (f" ({cats})" if cats else ""), ensure_ascii=False)


def _round_latest(item):
    """{variant: the latest (highest v) version of that variant in the item's latest round, or None}."""
    rnd = item.get("pair_round")
    found = {v: None for v in VARIANTS}
    for ver in item.get("versions") or []:
        if (isinstance(ver, dict) and ver.get("pair") == rnd and ver.get("variant") in VARIANTS
                and isinstance(ver.get("v"), int) and not isinstance(ver.get("v"), bool)):
            cur = found[ver["variant"]]
            if cur is None or ver["v"] > cur["v"]:
                found[ver["variant"]] = ver
    return found


def pick_refusal(item, n, label):
    """(status, message) when version n of this clip / inbox entry cannot be picked, else None: 400 without a pair,
    409 once picked, while A or B of the latest round is missing, pending or failed (Review Focus 2), or when n is
    not the latest A or B of that round."""
    rnd = item.get("pair_round")
    if not isinstance(rnd, int) or isinstance(rnd, bool) or rnd < 1:
        return 400, f"{label} is not an A/B pair: use Approve"
    if item.get("pick"):
        return 409, f"{label} was picked already"
    latest = _round_latest(item)
    waiting = _as_list(item.get("pending")) + _as_list(item.get("failed_variants"))
    for variant in VARIANTS:
        if variant in waiting or latest[variant] is None:
            return 409, f"{variant.upper()} is not ready"
    if n not in (latest["a"]["v"], latest["b"]["v"]):
        return 409, f"v{n} is not the latest A or B of round {rnd}"
    return None


def _version_plan(plans_dir, version):
    """The plan a version was rendered from (its `plan` file in plans_dir), or None when it is not there."""
    p = safe_path(plans_dir, str(version.get("plan") or ""))
    return jobs.read_plan(p) if p and p.parent == Path(plans_dir).resolve() and p.is_file() else None


def make_pick(item, n, why, ids, plans_dir, label):
    """The taste record of picking version n (call pick_refusal first; taste.make_pick raises ValueError when n is
    not the latest A or B of the latest round), and the item's `pick` set. differs comes from the two plans in
    plans_dir (empty and logged when one is gone, never fatal); ids["game"] from the chosen plan's post block."""
    latest = _round_latest(item)
    plans = {v: _version_plan(plans_dir, latest[v]) if latest[v] else None for v in VARIANTS}
    if plans["a"] is None or plans["b"] is None:
        print(f"pick {label}: the plan of A or B is gone, so what differs stays empty", file=sys.stderr)
        diff = {"differs": [], "also": []}
    else:
        diff = variants.differs(plans["a"], plans["b"])
    chosen = "a" if latest["a"] and latest["a"]["v"] == n else "b"
    post = (plans[chosen] or plans["b" if chosen == "a" else "a"] or {}).get("post")
    ids = {**ids, "game": ids.get("game") or (post.get("game") if isinstance(post, dict) else None)}
    m = re.fullmatch(r"(.+)-v\d+\.mp4", str((latest[chosen] or {}).get("file") or ""))
    record = taste.make_pick(item, n, diff, why, m.group(1) if m else label, ids)
    item["pick"] = {"round": record["round"], "chosen": record["chosen"], "chosen_v": n,
                    "differs": record["differs"], "why": why, "at": _iso()}
    return record


def drop_other_variant(item, folder):
    """Pick + feedback: every version of the latest round of the variant not picked (retries too) loses its mp4
    and part file; its log stub stays, so render.preview_paths never reuses its number (Review Focus 7). They move
    from `versions` to `dropped` (their v numbers); Approve and Reject delete the stubs (_delete_dropped)."""
    other = "b" if item["pick"]["chosen"] == "a" else "a"
    rnd = item.get("pair_round")
    gone = [v for v in item.get("versions") or []
            if isinstance(v, dict) and v.get("variant") == other and v.get("pair") == rnd]
    for v in gone:
        p = safe_path(folder, str(v.get("file") or ""))
        if p and p.parent == Path(folder).resolve() and p.name.endswith(".mp4"):
            _unlink_quietly(p)
            _unlink_quietly(p.with_name(p.stem + ".part.mp4"))
    item["versions"] = [v for v in item.get("versions") or [] if not any(v is g for g in gone)]
    item["dropped"] = _as_list(item.get("dropped")) + [v["v"] for v in gone if isinstance(v.get("v"), int)]


def _delete_dropped(item, folder):
    """The leftover stubs of an item's `dropped` versions (best effort; named like its other versions)."""
    dropped = [d for d in _as_list(item.get("dropped")) if isinstance(d, int) and not isinstance(d, bool)]
    names = {m.group(1) for v in item.get("versions") or [] if isinstance(v, dict)
             for m in [re.fullmatch(r"(.+)-v\d+\.mp4", str(v.get("file") or ""))] if m}
    for name in names:
        for d in dropped:
            _delete_preview(folder, f"{name}-v{d}.mp4")


def append_taste(record, data_dir):
    """The pick into <data_dir>/learning/taste.jsonl (learning.DIR); an error is logged, never fails the approval."""
    try:
        taste.append(record, Path(data_dir) / "learning")
    except Exception as e:   # noqa: BLE001
        print(f"taste: the pick of {record.get('video')} was not recorded: {e}", file=sys.stderr)


def _all_handled(state):
    """Every picked moment's clip approved or rejected: the stream is done."""
    picked = [cid for cid, how in (state.get("picks") or {}).items() if how == "picked"]
    clips = state.get("clips") or {}
    return bool(picked) and all(isinstance(clips.get(cid), dict) and clips[cid].get("state") in fetch.HANDLED
                                for cid in picked)


def preview_ended(app, job, vod_id, cid, sound_tip=None):
    """on_end of a stream clip's preview job (Ruling D11): exit 0 -> the version from render's last 'Preview:'
    line, the plan's sound tip and the clip state `preview` (`feedback` when feedback came after the job was
    submitted: Review Focus 5); else `preview failed: <last line>`. Loads the state inside App.state_lock, so
    a route's change saved meanwhile stays (Ruling D15). The first version of a clip whose plan's game is a trial
    game (trials.eligible) also gets trial `pending`: it goes out as an Instagram Trial Reel while it is in Review
    (2026-11-27: Review always)."""
    found = next((m for m in map(PREVIEW_LINE.match, reversed(job["lines"])) if m), None)
    with app.state_lock:
        state = streams.load(vod_id, app.streams_dir)
        clip = ((state or {}).get("clips") or {}).get(cid)
        if not isinstance(clip, dict):
            return
        if clip.get("state") in fetch.HANDLED:   # approved or rejected while this version rendered: not needed
            if found:
                _delete_preview(app.previews_dir, found.group(1))
            return
        if _record_preview(job, clip, found, _variant_plan(app, job)):
            if sound_tip:
                clip["sound_tip"] = sound_tip
            else:
                clip.pop("sound_tip", None)
            if clip.get("state") != "feedback":
                try:   # a corrupt / half-synced queue.json must not lose the finished preview: stay in Review
                    if trials.eligible(clip, _job_plan(app, job), postqueue.trial_settings(app.data_dir)):
                        clip["trial"] = {"state": "pending"}
                except Exception:
                    pass
            if state.get("status") in ("editing", "previews"):   # a running fetch sets its own end status
                state["status"] = "previews"
        streams.save(state, app.streams_dir)
        _note_quietly(state, app.notes_dir)


def _job_plan(app, job):
    """The plan dict a preview job ran (job meta's plan file name); {} when it is missing or unreadable."""
    p = safe_path(app.plans_dir, str((job.get("meta") or {}).get("plan") or ""))
    return jobs.read_plan(p) if p and p.parent == Path(app.plans_dir).resolve() else {}


def _variant_plan(app, job):
    """The plan of a variant preview job (A/B pair, for the version's note/summary snapshot); None otherwise."""
    return _job_plan(app, job) if (job.get("meta") or {}).get("variant") in VARIANTS else None


def _record_preview(job, item, found, plan=None):
    """A finished preview job on its clip / inbox entry: exit 0 with a 'Preview:' line -> a new version and the
    state `preview` (`feedback` when feedback came after the job was submitted); else `preview failed: <why>`.
    A variant job (meta `variant`/`pair`, an A/B pair) also leaves the round's bookkeeping: see _record_variant.
    True when a version was added."""
    meta = job["meta"]
    ok = job["code"] == 0 and bool(found)
    newer = False
    if ok:
        version = {"v": int(found.group(2)), "file": found.group(1), "plan": meta.get("plan"),
                   "pc": streams.this_pc(), "at": _iso()}
        if meta.get("variant") in VARIANTS:
            plan = plan if isinstance(plan, dict) else {}
            version.update(variant=meta["variant"], pair=meta.get("pair"), note=str(plan.get("variant_note") or ""),
                           summary=variants.summary(plan))
        item.setdefault("versions", []).append(version)
        submitted = _iso(meta.get("submitted") or 0)
        newer = any(isinstance(f, dict) and str(f.get("at") or "") >= submitted for f in item.get("feedback") or [])
        why = None
    else:
        last = job["lines"][-1] if job["lines"] else f"exit code {job['code']}"
        why = last if job["code"] != 0 else "render printed no Preview: line"
    if meta.get("variant") in VARIANTS:
        _record_variant(item, meta, why, newer)
    elif ok:
        item["state"] = "feedback" if newer else "preview"
    else:
        item["state"] = f"preview failed: {why}"
    return ok


def _record_variant(item, meta, why, newer):
    """A variant job of round `pair` ended (why: None on success, else the reason it failed). A job of the item's
    latest round leaves `pending` and goes into / out of `failed_variants` (its reason in `failed_why`); a job of an
    older round only adds its version. The state: `rendering` while a variant of the latest round is still pending
    (Review Focus 6), then `preview failed: ...` while one of them failed (a later success of the other does not hide
    it: Review Focus 1), else `preview` (`feedback` with newer feedback)."""
    variant = meta["variant"]
    if meta.get("pair") == item.get("pair_round"):
        item["pending"] = [v for v in _as_list(item.get("pending")) if v != variant]
        failed = [v for v in _as_list(item.get("failed_variants")) if v != variant]
        reasons = {k: v for k, v in (item.get("failed_why") if isinstance(item.get("failed_why"), dict)
                                     else {}).items() if k != variant}
        if why is not None:
            failed.append(variant)
            reasons[variant] = why
        item["failed_variants"] = sorted(set(failed) & set(VARIANTS))
        item["failed_why"] = {v: reasons[v] for v in item["failed_variants"] if v in reasons}
    if _as_list(item.get("pending")):
        item["state"] = "rendering"
    elif _as_list(item.get("failed_variants")):
        reasons = item.get("failed_why") or {}
        item["state"] = FAILED + "; ".join(f"{v.upper()}: {reasons.get(v) or 'render failed'}"
                                           for v in item["failed_variants"])
    else:
        item["state"] = "feedback" if newer else "preview"


VARIANTS = ("a", "b")
USE_PAIR = ('{plan} is variant {variant} of an A/B pair: use --pair '
            '(python scripts/plans.py put "<A>" --pair "<B>" --preview)')


def _join_pair(item, data, plan_file, pair):
    """(variant, round, new pair?) of a preview submit for this clip / inbox entry: (None, None, False) for a single
    version (a plan without "variant", or the item has a `pick`: single again). An A starts a new round only with
    the request's "pair": true flag (plans.py put --pair sends it); without it an A is only a retry of a failed A of
    the latest round. ValueError(USE_PAIR) for a variant plan that is neither: a lone A, or a B with no round to
    join."""
    variant = data.get("variant")
    if variant not in VARIANTS or item.get("pick"):
        return None, None, False
    rnd = item.get("pair_round")
    rnd = rnd if isinstance(rnd, int) and not isinstance(rnd, bool) and rnd > 0 else None
    failed = _as_list(item.get("failed_variants"))
    refused = ValueError(USE_PAIR.format(plan=plan_file, variant=variant.upper()))
    if variant == "a":
        if rnd and "a" in failed:   # Retry of a failed A: the same round
            return "a", rnd, False
        if not pair:
            raise refused
        return "a", (rnd or 0) + 1, True
    if not rnd:
        raise refused
    return "b", rnd, False   # B joins its A's round (a round may hold more than one B: the latest counts)


def _start_variant(item, plan_file, variant, rnd, new):
    """The clip / inbox entry after a variant's preview job was submitted: a new pair resets the round's lists;
    the variant joins `pending`; A's file in `plan`, B's in `plan_b`."""
    if new:
        item.update(pair_round=rnd, pending=[], failed_variants=[], failed_why={})
    item["pending"] = [v for v in _as_list(item.get("pending")) if v != variant] + [variant]
    item["plan" if variant == "a" else "plan_b"] = plan_file


def inbox_preview_ended(app, job, name):
    """on_end of an inbox clip's or announcement's preview job: preview_ended's rules on its inbox-review entry
    (loaded inside App.state_lock, so a route's change saved meanwhile stays)."""
    found = next((m for m in map(PREVIEW_LINE.match, reversed(job["lines"])) if m), None)
    with app.state_lock:
        entry = inboxreview.get(name, app.review_dir)
        if entry is None:
            return
        if entry.get("state") in fetch.HANDLED:   # approved or rejected while this version rendered
            if found:
                _delete_preview(app.previews_dir, found.group(1))
            return
        _record_preview(job, entry, found, _variant_plan(app, job))
        inboxreview.put(name, entry, app.review_dir)


ONE_FOLDER = "The announcement's recordings must all be in one inbox folder."


def inbox_files(plan, long_root=None):
    """(files, folder) of an inbox preview plan: a clip's segment srcs, folder None; an announcement's voice,
    cutaway, logo and tail files, folder the one top-level inbox/<name> all its voice srcs sit in; a long video's
    downloaded sources under long_root, folder None. ValueError(ONE_FOLDER) when there is no such folder."""
    if plan.get("type") == "long":
        root = longform.LONG_ROOT if long_root is None else long_root
        return [str(longform.source_file(plan, s, root)) for s in plan.get("sources") or []
                if isinstance(s, dict) and "vod" in s and "start" in s], None
    def items(key):
        v = plan.get(key)
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    if plan.get("type") != "announcement":
        return list(dict.fromkeys(str(s["src"]) for s in items("segments") if s.get("src"))), None
    folders = set()
    for v in items("voice"):
        parts = str(v.get("src") or "").replace("\\", "/").split("/")
        ok = len(parts) >= 3 and parts[0] == "inbox" and not {"", ".", ".."} & set(parts)
        folders.add(f"inbox/{parts[1]}" if ok else None)
    if len(folders) != 1 or None in folders:
        raise ValueError(ONE_FOLDER)
    files = [str(x.get("file" if key == "logos" else "src") or "")
             for key in ("voice", "cutaways", "logos", "tail") for x in items(key)]
    return list(dict.fromkeys(f for f in files if f)), folders.pop()


# --- Task 7: what the Review and Activity screens read ----------------------------------------------------------
CLAUDE_FRESH = 30                                  # s: a younger watcher beat means a Claude session is active
OPEN_PREVIEW = ("rendering", "preview", "feedback")   # plus "preview failed: <why>": listed on the Review screen
FAILED = "preview failed: "
INTAKE_STEP = {"candidates": "moments", "moments": "fetch", "picked": "fetch", "fetching": "fetch", "editing": "edit",
               "previews": "preview", "done": "done"}   # new / downloading / transcribing / signals: intake


def _open_preview(item):
    state = str(item.get("state") or "")
    return state in OPEN_PREVIEW or state.startswith(FAILED)


def _latest(item):
    """The highest-numbered version of a clip / inbox entry, or None."""
    vs = [v for v in item.get("versions") or [] if isinstance(v, dict) and isinstance(v.get("v"), int)
          and not isinstance(v.get("v"), bool)]
    return max(vs, key=lambda v: v["v"]) if vs else None


def _sentence(prefix, why):
    """'<prefix><why>.' with exactly one full stop."""
    return f"{prefix}{str(why).strip().rstrip('.')}."


def _as_list(value):
    """value when it is a list, else [] (a hand-edited or half-synced field must not break a screen)."""
    return value if isinstance(value, list) else []


def _clip_map(state):
    """A stream's clips that are dicts, by clip id ({} when `clips` is missing or not a dict)."""
    clips = state.get("clips")
    return {cid: c for cid, c in clips.items() if isinstance(c, dict)} if isinstance(clips, dict) else {}


def activity_row(state):
    """One stream on the Activity screen: its step, whether it waits on Claude, what went wrong, and (failed)
    the clip ids whose preview failed, so Retry can name each one."""
    status = str(state.get("status") or "")
    by_id = _clip_map(state)
    clips = list(by_id.values())
    failed = sorted(cid for cid, c in by_id.items() if str(c.get("state") or "").startswith(FAILED))
    step, error, retry = INTAKE_STEP.get(status, "intake"), None, None
    if status.startswith("failed: fetch: "):
        step, error, retry = "fetch", _sentence("Fetch failed: ", status[len("failed: fetch: "):]), "fetch"
    elif status.startswith("failed: "):
        step, error, retry = "intake", _sentence("Intake failed: ", status[len("failed: "):]), "intake"
    elif status.startswith("skipped: "):
        step, error = "done", _sentence("Skipped: ", status[len("skipped: "):])
    elif failed:
        error, retry = _sentence("A preview failed: ", str(by_id[failed[0]]["state"])[len(FAILED):]), "preview"
    elif status == "candidates" and state.get("moments_error"):   # Claude fixes the verdicts and saves again
        error = _sentence("Claude's verdicts were refused: ", state["moments_error"])
    # Ruling T7-b: a fetched clip or feedback waits on Claude at `fetching`/`previews` too, not only at `editing`
    # (the watcher reports CLIPS_FETCHED whatever the status)
    waiting = status == "candidates" or (status in ("fetching", "editing", "previews")
                                         and any(c.get("state") in ("fetched", "feedback") for c in clips))
    kept = sum(1 for m in _as_list(state.get("moments")) if isinstance(m, dict) and m.get("keep") is True)
    return {"kind": "stream", "id": str(state["vod"]), "title": state.get("title") or str(state["vod"]),
            "date": state.get("date"), "kept": kept, "step": step, "waiting_claude": waiting, "error": error,
            "retry": retry, "failed": failed}


def _read_hidden(file):
    """data/hidden.json as a list of names: [] when missing, None when it is there but unreadable, broken or
    half-synced."""
    try:
        names = json.loads(Path(file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else None


def hidden_names(file):
    """The video names hidden from the Videos screen (data/hidden.json); [] when missing or broken."""
    return _read_hidden(file) or []


def _retry_preview(item):
    """A `preview failed` clip / inbox entry -> `feedback` asking for it again, so the watcher hands it to Claude.
    False (nothing changed) when it is not a failed preview."""
    state = str(item.get("state") or "")
    if not state.startswith(FAILED):
        return False
    latest = _latest(item)
    entry = {"version": latest["v"] if latest else 0,
             "text": f"The preview failed ({state[len(FAILED):]}); make it again.", "at": _iso()}
    failed = _as_list(item.get("failed_variants"))
    if failed:   # an A/B pair: the variant(s) to make again (Review Focus 1)
        entry["variants"] = list(failed)
    item.setdefault("feedback", []).append(entry)
    item["state"] = "feedback"
    return True


class JobRoutes:
    """Pipeline routes, mixed into Handler."""

    def plan_path(self, name):
        p = safe_path(self.app.plans_dir, name)
        return p if p and p.suffix == ".json" and p.is_file() else None

    def api_inbox(self):
        items = []
        for f in sorted(INBOX.iterdir()) if INBOX.exists() else []:
            item = {"name": f.name, "dir": f.is_dir(), "size": f.stat().st_size if f.is_file() else None,
                    "duration": None}
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS | AUDIO_EXTS:
                try:
                    item["duration"] = probe(f)["duration"]
                except Exception:
                    pass
            items.append(item)
        self.send_json(items)

    def api_plans(self):
        self.send_json(jobs.list_plans(self.app.plans_dir, dry=self.app.dry))

    def api_plan(self, name):
        p = self.plan_path(name)
        if not p:
            return self.send_error_json(404, f"no plan {name}")
        self.send_json({"name": name, "text": p.read_text(encoding="utf-8"),
                        "can_render": self.app.dry.can_render(p)})

    def api_plan_save(self, name):
        body = self.body_json() or {}
        try:
            jobs.save_plan(name, body.get("text", ""), plans_dir=self.app.plans_dir)
        except ValueError as e:
            return self.send_error_json(400, str(e))
        self.send_json({"ok": True, "can_render": False})

    def api_jobs(self):
        self.send_json(self.app.jobs.recent())

    def api_job(self, job_id):
        j = self.app.jobs.get(job_id)
        return self.send_json(j) if j else self.send_error_json(404, "no such job")

    def api_job_submit(self):
        body = self.body_json() or {}
        kind = body.get("kind")
        if kind == "prep":
            return self.send_json({"id": self.app.jobs.submit("prep", jobs.command("prep"))})
        if kind not in ("dry", "render", "preview"):
            return self.send_error_json(400, f"unknown job kind {kind!r}")
        p = self.plan_path(body.get("plan", ""))
        if not p:
            return self.send_error_json(404, "plan not found")
        data = jobs.read_plan(p)
        if kind in ("render", "preview") and not self.app.dry.can_render(p):
            return self.send_error_json(409, "dry-run this version of the plan first")
        meta = {"plan": p.name}
        pair = body.get("pair") is True   # plans.py put --pair: this preview is one of a new A/B pair
        if kind == "preview":
            meta.update(stream=data.get("stream"), candidate=data.get("candidate"))
        on_done = None
        if kind == "dry":
            digest = jobs.plan_hash(p)
            on_done = lambda: self.app.dry.mark(p, digest)  # noqa: E731
        if kind != "preview":
            try:
                args = jobs.command(kind, p)
            except ValueError as e:   # a long plan has no final render
                return self.send_error_json(400, str(e))
            return self.send_json({"id": self.app.jobs.submit(kind, args, meta, on_done)})
        if "stream" not in data:   # Ruling T6-b: no "stream" key -> an inbox clip or announcement
            return self._inbox_preview(p, data, meta, pair)
        vod_id, cid = str(data.get("stream") or ""), str(data.get("candidate") or "")
        if not (vod_id.isdigit() and cid):   # digits only: the state path stays in streams_dir
            return self.send_error_json(400, 'a preview needs the plan\'s "stream" and "candidate" (see fetch.py show)')
        app, tip = self.app, data.get("sound_tip")
        meta["submitted"] = time.time()   # feedback saved after this goes with the next version (Review Focus 5)
        with app.state_lock:   # on_end waits for this: the clip is `rendering` before its result comes in
            state = streams.load(vod_id, app.streams_dir)
            if not state:
                return self.send_error_json(404, f"no stream {vod_id}")
            clip = (state.get("clips") or {}).get(cid)
            if not isinstance(clip, dict):
                return self.send_error_json(404, f"no clip {cid} in stream {vod_id}")
            if clip.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"clip {cid} is {clip['state']} already")
            try:
                variant, rnd, new = _join_pair(clip, data, p.name, pair)
            except ValueError as e:
                return self.send_error_json(400, str(e))
            if variant:
                meta.update(variant=variant, pair=rnd)
            job_id = app.jobs.submit(kind, jobs.command(kind, p), meta, on_done,
                                     on_end=lambda job: preview_ended(app, job, vod_id, cid, tip))
            if variant:
                clip.update(state="rendering", pc=streams.this_pc())
                _start_variant(clip, p.name, variant, rnd, new)
            else:
                clip.update(state="rendering", plan=p.name, pc=streams.this_pc())
            streams.save(state, app.streams_dir)
            _note_quietly(state, app.notes_dir)
        self.send_json({"id": job_id})

    def _inbox_preview(self, p, data, meta, pair=False):
        """Preview of an inbox clip or announcement: its inbox-review entry (created if new) `rendering`."""
        try:
            files, folder = inbox_files(data, self.app.long_root)
        except ValueError as e:
            return self.send_error_json(400, str(e))
        app = self.app
        # an A/B variant (also after a pick) belongs to the entry of its base name: x.b.json -> x (Review Focus 4);
        # a <base>.b.json always does, "variant" or not (the picked B put again without it stays in entry x)
        paired = data.get("variant") in VARIANTS or p.name.endswith(".b.json")
        name = variants.base_name(p.name) if paired else p.stem
        meta["submitted"] = time.time()   # feedback saved after this goes with the next version
        with app.state_lock:   # on_end waits for this: the entry is `rendering` before its result comes in
            entry = inboxreview.get(name, app.review_dir) or {}
            if entry.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"{name} is {entry['state']} already: rename the plan to preview "
                                                 "it again")
            try:
                variant, rnd, new = _join_pair(entry, data, p.name, pair)
            except ValueError as e:
                return self.send_error_json(400, str(e))
            if variant:
                meta.update(variant=variant, pair=rnd)
            job_id = app.jobs.submit("preview", jobs.command("preview", p), meta,
                                     on_end=lambda job: inbox_preview_ended(app, job, name))
            if paired or entry.get("pick"):   # A's and B's sources both stay listed (watch.new_inbox_files)
                files = list(dict.fromkeys([*map(str, _as_list(entry.get("files"))), *files]))
            if variant:
                entry.update(files=files, state="rendering", pc=streams.this_pc())
                _start_variant(entry, p.name, variant, rnd, new)
            else:
                entry.update(plan=p.name, files=files, state="rendering", pc=streams.this_pc())
            if data.get("type") == "long":
                entry["long"] = True
            if folder:
                entry["folder"] = folder
            else:
                entry.pop("folder", None)
            inboxreview.put(name, entry, app.review_dir)
        self.send_json({"id": job_id})

    def api_job_stream(self, job_id):
        if not self.app.jobs.get(job_id):
            return self.send_error_json(404, "no such job")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        # an EventSource that reconnects sends the last id it saw: carry on after it instead of replaying
        last = self.headers.get("Last-Event-ID", "")
        start = int(last) if last.isdigit() else 0
        for n, line in enumerate(self.app.jobs.subscribe(job_id, start), start + 1):
            self.wfile.write(f"id: {n}\ndata: {line}\n\n".encode("utf-8"))
            self.wfile.flush()
        j = self.app.jobs.get(job_id)
        end = json.dumps({"state": j["state"], "code": j["code"]})
        self.wfile.write(f"event: end\ndata: {end}\n\n".encode("utf-8"))
        self.wfile.flush()

    def api_approve(self, name, dry=False):
        try:
            result = jobs.approve(name, dry=dry, in_use=self.app.in_use_for(name=name))
        except FileNotFoundError as e:
            return self.send_error_json(404, str(e))
        self.send_json(result)

    def api_approve_preview(self, name):
        self.api_approve(name, dry=True)


class SettingsRoutes:
    """Platform settings, the TikTok login, links between posts and videos, manual numbers. Mixed into Handler."""

    def page(self, status, title, text):
        body = (f"<!doctype html><meta charset=utf-8><title>{title}</title>"
                f"<body style='background:#14110F;color:#F4EEE6;font-family:system-ui;padding:2em'>"
                f"<h1>{title}</h1><p>{text}</p><p><a style='color:#F2711C' href='/#settings'>Back to the dashboard</a>"
                ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def tiktok_login(self):
        creds = credentials.get("tiktok")
        if not creds.get("client_key"):
            return self.redirect("/#settings")
        now = time.time()
        self.app.oauth = {s: v for s, v in self.app.oauth.items() if now - v[1] < OAUTH_TTL}
        state = secrets.token_urlsafe(24)
        verifier, challenge = tiktok.pkce_pair()
        self.app.oauth[state] = (verifier, now)
        self.redirect(tiktok.auth_url(creds["client_key"], state, challenge))

    def tiktok_callback(self):
        q = self.query
        if q.get("error"):
            return self.page(400, "TikTok login failed", html.escape(q.get("error_description") or q["error"]))
        pending = self.app.oauth.pop(q.get("state", ""), None)
        if not pending or time.time() - pending[1] > OAUTH_TTL:
            return self.page(400, "TikTok login failed", "Unknown or expired login state: start again from Settings.")
        try:
            tokens = tiktok.exchange_code(credentials.get("tiktok"), q.get("code", ""), pending[0])
        except PlatformError as e:
            return self.page(400, "TikTok login failed", html.escape(str(e)))
        credentials.put("tiktok", **tokens)
        self.redirect("/#settings")

    def youtube_login(self):
        creds = credentials.get("youtube")
        if not (creds.get("client_id") and creds.get("client_secret")):
            return self.redirect("/#settings")
        now = time.time()
        self.app.oauth = {s: v for s, v in self.app.oauth.items() if now - v[1] < OAUTH_TTL}
        state = "yt-" + secrets.token_urlsafe(24)
        verifier, challenge = youtube_auth.pkce_pair()
        self.app.oauth[state] = (verifier, now)
        self.redirect(youtube_auth.auth_url(creds["client_id"], state, challenge))

    def youtube_callback(self):
        q = self.query
        if q.get("error"):
            return self.page(400, "Google login failed", html.escape(q.get("error_description") or q["error"]))
        state = q.get("state", "")
        pending = self.app.oauth.pop(state, None) if state.startswith("yt-") else None
        if not pending or time.time() - pending[1] > OAUTH_TTL:
            return self.page(400, "Google login failed", "Unknown or expired login state: start again from Settings.")
        try:
            tokens = youtube_auth.exchange_code(credentials.get("youtube"), q.get("code", ""), pending[0])
        except PlatformError as e:
            return self.page(400, "Google login failed", html.escape(str(e)))
        credentials.put("youtube", **tokens, reconnect=False)
        self.redirect("/#settings")

    def api_settings_save(self, platform):
        if platform not in SETTINGS_FIELDS:
            return self.send_error_json(404, f"unknown platform {platform}")
        body = self.body_json() or {}
        values = {k: str(body[k]).strip() for k in SETTINGS_FIELDS[platform] if str(body.get(k) or "").strip()}
        for k, v in values.items():  # keys are plain ASCII; •••• means the portal still had it hidden
            if k not in ("handle", "login") and not (v.isascii() and v.isprintable() and " " not in v):
                return self.send_error_json(400, f"{k} looks hidden or mangled (•••• or odd characters): "
                                                 "reveal it on the developer site (eye icon) or use its copy button")
        if platform == "discord":
            bad = [k for k in ("channel_id", "user_id") if k in values and not values[k].isdigit()]
            if bad:
                return self.send_error_json(400, f"{bad[0]} must be digits only (Discord: Developer Mode, right-click, Copy ID)")
        if platform == "instagram" and values.get("token"):
            stored = credentials.get("instagram")
            app_secret = values.get("app_secret") or stored.get("app_secret", "")
            account_id = values.get("account_id") or stored.get("account_id", "")  # Unified login (EA...) tokens
            try:
                values.update(instagram.accept_token(app_secret, values.pop("token"), account_id=account_id))
            except PlatformError as e:
                return self.send_error_json(400, f"Instagram token not accepted: {e}")
        if platform == "youtube" and values.get("client_id") and \
                values["client_id"] != credentials.get("youtube").get("client_id"):
            values.update(token="", refresh="", token_expires_at=0)  # another Google client: its login is not ours
        if platform == "twitch" and values:
            values.update(access_token="", token_expires_at=0)  # new id/secret: the cached app token is not theirs
        if values:
            credentials.put(platform, **values)
        self.send_json(credentials.status())

    def api_discord(self):
        """Status only, never a value: {on, status, has_token, channel, user}."""
        cfg = discord_settings()
        bot = self.app.discord
        if not cfg["on"]:
            status = "off"
        elif bot is None:
            status = "not the processor PC" if not streams.is_processor() else "not installed"
        else:
            status = bot.status()
        self.send_json({"on": cfg["on"], "status": status, "has_token": bool(cfg.get("token")),
                        "channel": bool(cfg.get("channel_id")), "user": bool(cfg.get("user_id"))})

    def api_discord_switch(self):
        b = self.body_json() or {}
        if not isinstance(b.get("on"), bool):
            return self.send_error_json(400, "on must be true or false")
        bot = self.app.discord
        if b["on"]:
            cfg = discord_settings()
            if not all(cfg.get(k) for k in ("token", "channel_id", "user_id")):
                return self.send_error_json(409, "Save the bot token, channel id and your user id first.")
            if bot is not None and bot.stopping():   # the old client has not ended yet: never two at once
                return self.send_error_json(409, "Discord is still stopping; try again in a minute.")
            try:   # first: a failure here leaves "on" unsaved, so the dashboard still exits and nothing half-runs
                if self.app.engine:
                    # The Stream App starts this engine at login; a --background shortcut would start a second
                    # server without CLIPEDITOR_DATA. Never write it here, and remove one left from before.
                    self.app.remove_startup()
                else:
                    self.app.write_startup()
            except Exception as e:  # noqa: BLE001 - powershell missing, a bad folder, a failed shortcut
                return self.send_error_json(409, f"Could not create the startup shortcut: {e}")
            credentials.put("discord", on=True)
            if bot is not None:
                bot.start()
            return self.api_discord()
        credentials.put("discord", on=False)
        if bot is not None:
            bot.stop()
        try:
            self.app.remove_startup()
        except Exception as e:  # noqa: BLE001 - the switch is off and the bot stopped; only the shortcut is left
            return self.send_error_json(409, f"Discord is off, but the startup shortcut could not be removed: {e}")
        self.api_discord()

    def api_discord_test(self):
        if not discord_settings()["on"]:
            return self.send_error_json(409, "Discord is off")
        if self.app.discord is None:
            return self.send_error_json(409, "Discord is not installed")
        problem = self.app.discord.test_message()
        if problem:
            return self.send_error_json(409, problem)
        self.send_json({"ok": True})

    def api_refresh(self):
        args = [console_python(), str(CODE / "scripts" / "dashboard.py"), "--snapshot"]
        self.send_json({"id": self.app.jobs.submit("refresh", args)})

    def api_link(self):
        b = self.body_json() or {}
        if not all(b.get(k) for k in ("video", "platform", "post_id")):
            return self.send_error_json(400, "video, platform and post_id are needed")
        statsstore.link(b["video"], b["platform"], str(b["post_id"]), b.get("url", ""), self.app.data_dir)
        self.send_json({"ok": True})

    def api_unlink(self):
        b = self.body_json() or {}
        if not all(b.get(k) for k in ("video", "platform")):
            return self.send_error_json(400, "video and platform are needed")
        if statsstore.unlink(b["video"], b["platform"], self.app.data_dir) is None:
            return self.send_error_json(404, "not linked")
        self.send_json({"ok": True})

    def api_ignore(self):
        b = self.body_json() or {}
        statsstore.ignore(b.get("platform", ""), str(b.get("post_id", "")), self.app.data_dir)
        self.send_json({"ok": True})

    def save_manual(self, posts):
        at = refresh._iso(time.time())
        n = statsstore.append_snapshot([{**p.to_row(), "fetched_at": at} for p in posts], self.app.data_dir)
        self.send_json({"ok": True, "rows": n})

    def api_manual(self):
        b = self.body_json() or {}
        if b.get("platform") not in credentials.STATS_PLATFORMS or not (b.get("post_id") or b.get("url")):
            return self.send_error_json(400, "platform and a post id or link are needed")
        self.save_manual([manual.entry(b["platform"], b.get("post_id"), b.get("url", ""), b.get("views"),
                                       b.get("likes"), b.get("comments"), b.get("shares"), b.get("posted_at", ""))])

    def api_csv(self):
        b = self.body_json() or {}
        if b.get("platform") not in credentials.STATS_PLATFORMS:
            return self.send_error_json(400, "unknown platform")
        posts = manual.parse_csv(b.get("text", ""), b.get("mapping") or {}, b["platform"])
        if not posts:
            return self.send_error_json(400, "no rows found: check the column mapping")
        self.save_manual(posts)


class StreamRoutes:
    """Streams tab: the saved stream states, their audio, and starting the VOD intake."""

    def _running(self, vod_id):
        """A live run of this VOD on this PC (its run.lock holds a living pid). A busy status without one stopped
        (PC off, crash): the tab offers Resume."""
        vod_id = str(vod_id)
        return vod_id.isdigit() and vod.is_running(self.app.work_dir(vod_id))   # digits only: stays inside work_dir

    def api_streams(self):
        self.send_json([{"vod": s["vod"], "title": s.get("title", ""), "date": s.get("date", ""),
                         "duration": s.get("duration", 0), "status": s.get("status", ""),
                         "warnings": s.get("warnings", []), "candidates": len(s.get("candidates", [])),
                         "running": self._running(s["vod"])}
                        for s in streams.all_streams(self.app.streams_dir)])

    def api_stream(self, vod_id):
        state = streams.load(vod_id, self.app.streams_dir)
        if state is None:
            return self.send_error_json(404, f"no stream {vod_id}")
        self.send_json(self._stream_view(state))

    def _stream_view(self, state):
        """The state plus what only the server knows: a live run here, and which PC this is (the page offers
        Resume only when the stream's processor is empty or this PC)."""
        return {**state, "running": self._running(state["vod"]), "this_pc": streams.this_pc(),
                "previews_here": self._previews_here(state)}

    def _previews_here(self, state):
        """The preview files of this stream that are on this PC (TEMP is not synced: Ruling D12)."""
        here = []
        for clip in (state.get("clips") or {}).values():
            for v in clip.get("versions") or [] if isinstance(clip, dict) else []:
                p = safe_path(self.app.previews_dir, str(v.get("file") or "")) if isinstance(v, dict) else None
                if p and p.parent == Path(self.app.previews_dir).resolve() and p.is_file():
                    here.append(v["file"])
        return here

    def preview_file(self, name):
        p = safe_path(self.app.previews_dir, name)
        if (not p or p.parent != Path(self.app.previews_dir).resolve() or p.suffix != ".mp4"
                or p.name.endswith(".part.mp4") or not p.is_file()):
            return self.send_error_json(404, "no such preview on this PC")
        self.send_file(p)

    # --- approval 2: Approve / Feedback / Reject of one clip (inside App.state_lock, the state loaded there) ---
    def _load_clip(self, vod_id, cid):
        """(state, clip), or (None, None) after answering 404."""
        state = streams.load(vod_id, self.app.streams_dir)
        if state is None:
            self.send_error_json(404, f"no stream {vod_id}")
            return None, None
        clip = (state.get("clips") or {}).get(cid)
        if not isinstance(clip, dict):
            self.send_error_json(404, f"no clip {cid} in stream {vod_id}")
            return None, None
        return state, clip

    def _save_clips(self, state):
        """Save + note; the stream is `done` once every picked moment's clip is approved or rejected."""
        if _all_handled(state):
            state["status"] = "done"
        streams.save(state, self.app.streams_dir)
        _note_quietly(state, self.app.notes_dir)

    @staticmethod
    def _version(body):
        n = body.get("version") if isinstance(body, dict) else None
        return n if isinstance(n, int) and not isinstance(n, bool) else None

    @staticmethod
    def _find_version(clip, n):
        return next((v for v in clip.get("versions") or [] if isinstance(v, dict) and v.get("v") == n), None)

    def api_clip_approve(self, vod_id, cid):
        """Approve version n: its mp4 to output/<name>.mp4 as is, its stub to notes/clips/<name>.md, then the
        normal approval clean-up (jobs.approve); the clip's other versions here are deleted."""
        n = self._version(self.body_json())
        if n is None:
            return self.send_error_json(400, 'expected {"version": <n>}')
        with self.app.state_lock:
            state, clip = self._load_clip(vod_id, cid)
            if state is None:
                return
            if clip.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"clip {cid} is {clip['state']} already")
            if self._find_version(clip, n) is None:
                return self.send_error_json(404, f"no preview v{n} of {cid}")
            try:
                result = approve_clip(clip, n, self.app.previews_dir, self.app.output_dir, self.app.clip_notes,
                                      self.app.inbox, self.app.recycle, self.app.data_dir,
                                      in_use=self.app.in_use_for(clip))
            except ApproveError as e:
                return self.send_error_json(e.status, str(e))
            self._save_clips(state)
            self.send_json({**self._stream_view(state), "approve": result})

    def _approve_preview(self, entry, n, folder=None, final=False, front_extra=None, item=None):
        """approve_version for the inbox routes: (out, result), or None after answering the error (nothing
        changed then). final (a long video): to app.final_dir instead of output/, no posting queue, then
        <long_root>/<name>/ (its downloaded footage) to the Recycle Bin (folder_error if that fails)."""
        out_dir = Path(self.app.final_dir) if final else Path(self.app.output_dir)
        try:
            out, result = approve_version(entry, n, self.app.previews_dir, out_dir, self.app.clip_notes,
                                          self.app.inbox, self.app.recycle, None if final else self.app.data_dir,
                                          folder=folder, front_extra=front_extra,
                                          in_use=self.app.in_use_for(item or entry))
        except ApproveError as e:
            return self.send_error_json(e.status, str(e))
        if final and "error" not in result:
            result.update(self._recycle_long(out.stem))
        return out, result

    def _recycle_long(self, name):
        """A long video's footage folder <long_root>/<name>/ to the Recycle Bin: {"folder", "folder_error"}."""
        d = (Path(self.app.long_root) / name).resolve()
        if d.parent != Path(self.app.long_root).resolve() or not d.is_dir():
            return {"folder": str(d), "folder_error": None}
        try:
            self.app.recycle(d)
            return {"folder": str(d), "folder_error": None}
        except Exception as e:   # noqa: BLE001 - a file in use: the folder stays, the approval stands
            return {"folder": str(d), "folder_error": jobs.recycle_reason(e)}

    def api_clip_feedback(self, vod_id, cid):
        body = self.body_json()
        n = self._version(body)
        text = body.get("text") if isinstance(body, dict) else None
        if n is None or not isinstance(text, str) or not text.strip():
            return self.send_error_json(400, 'expected {"version": <n>, "text": "what to change"}')
        with self.app.state_lock:
            state, clip = self._load_clip(vod_id, cid)
            if state is None:
                return
            if clip.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"clip {cid} is {clip['state']} already")
            if self._find_version(clip, n) is None:
                return self.send_error_json(404, f"no preview v{n} of {cid}")
            clip.setdefault("feedback", []).append({"version": n, "text": text.strip(), "at": _iso()})
            clip["state"] = "feedback"
            self._save_clips(state)
            self.send_json(self._stream_view(state))

    def _pick_body(self, body):
        """(n, why, feedback or None) of a Pick body, or None after answering 400."""
        n = self._version(body)
        why = body.get("why") if isinstance(body, dict) else None
        feedback = body.get("feedback") if isinstance(body, dict) else None
        if n is None or not isinstance(why, (str, type(None))) or not isinstance(feedback, (str, type(None))):
            self.send_error_json(400, 'expected {"version": <n>, "why": "...", "feedback": "..."} (why and '
                                      'feedback optional)')
            return None
        return n, (why or "").strip(), (feedback or "").strip() or None

    def _start_pick(self, item, n, why, ids, label):
        """The taste record of picking version n of item (its `pick` set), or None after answering the refusal."""
        refusal = pick_refusal(item, n, label)
        if refusal:
            self.send_error_json(*refusal)
            return None
        try:
            return make_pick(item, n, why, ids, self.app.plans_dir, label)
        except ValueError as e:
            self.send_error_json(409, str(e))
            return None

    @staticmethod
    def _keep_going(item, n, feedback, previews_dir):
        """Pick + feedback: the other variant dropped, the feedback on the picked version, state `feedback`."""
        drop_other_variant(item, previews_dir)
        item.setdefault("feedback", []).append({"version": n, "text": feedback, "at": _iso()})
        item["state"] = "feedback"

    def api_clip_pick(self, vod_id, cid):
        """Pick version n of an A/B pair. Without feedback: approved like Approve (the note gets the pick line), then
        the pick recorded in taste.jsonl. With feedback: the pick recorded, the other variant dropped and the clip
        continues as a single version with that feedback."""
        parsed = self._pick_body(self.body_json())
        if parsed is None:
            return
        n, why, feedback = parsed
        with self.app.state_lock:
            state, clip = self._load_clip(vod_id, cid)
            if state is None:
                return
            if clip.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"clip {cid} is {clip['state']} already")
            verdict = next((m for m in state.get("moments") or [] if isinstance(m, dict) and m.get("id") == cid
                            and m.get("keep") is True), {})
            record = self._start_pick(clip, n, why, {"stream": str(vod_id), "candidate": cid,
                                                     "moment": verdict.get("type")}, f"clip {cid}")
            if record is None:
                return
            if feedback:
                self._keep_going(clip, n, feedback, self.app.previews_dir)
                self._save_clips(state)
                append_taste(record, self.app.data_dir)
                return self.send_json(self._stream_view(state))
            try:
                result = approve_clip(clip, n, self.app.previews_dir, self.app.output_dir, self.app.clip_notes,
                                      self.app.inbox, self.app.recycle, self.app.data_dir,
                                      in_use=self.app.in_use_for(clip))
            except ApproveError as e:
                clip.pop("pick", None)
                return self.send_error_json(e.status, str(e))
            append_taste(record, self.app.data_dir)
            self._save_clips(state)
            self.send_json({**self._stream_view(state), "approve": result})

    def api_clip_reject(self, vod_id, cid):
        """Reject a clip (also one without previews, e.g. a retry "VOD gone" clip): its previews deleted (temp),
        its inbox fragment to the Recycle Bin (only inside the inbox), the reason kept for the learning loop."""
        body = self.body_json()
        if not isinstance(body, dict) or not isinstance(body.get("reason", ""), (str, type(None))):
            return self.send_error_json(400, 'expected {"reason": "why"}')
        reason = body.get("reason")
        with self.app.state_lock:
            state, clip = self._load_clip(vod_id, cid)
            if state is None:
                return
            if clip.get("state") == "done":
                return self.send_error_json(409, f"clip {cid} is approved already")
            try:
                clean_rejected_clip(clip, self.app.previews_dir, self.app.inbox, self.app.recycle,
                                    in_use=self.app.in_use_for(clip))
            except (OSError, subprocess.CalledProcessError) as e:
                frag = _inbox_fragment(clip, self.app.inbox)
                return self.send_error_json(409, f"{rel(frag)} could not go to the Recycle Bin ({e}): it "
                                                 "may still be open; try again. Nothing changed")
            clip.update(state="rejected", reject_reason=(reason or "").strip())
            self._save_clips(state)
            self.send_json(self._stream_view(state))

    def stream_audio(self, vod_id):   # vod_id is digits only (the route), so it cannot leave work_dir
        audio = vod._existing_audio(self.app.work_dir(vod_id))
        if not audio:
            return self.send_error_json(404, "no audio on this PC")
        self.send_file(audio)

    def _latest_vod(self):
        """(video dict, None) for my newest VOD, or (None, why)."""
        creds = vod._twitch_keys()
        if not creds:
            return None, "Twitch is not connected (Settings)"
        try:
            if twitch.is_live(creds, on_tokens=vod._on_tokens):   # the running broadcast is listed as a VOD too
                return None, "The channel is live; wait until the stream has ended"
            videos = twitch.latest_vods(creds, on_tokens=vod._on_tokens)
        except PlatformError as e:
            return None, f"Twitch: {e}"
        return (videos[0], None) if videos else (None, "Twitch lists no VODs")

    def api_stream_process(self):
        body = self.body_json()
        if not isinstance(body, dict):
            return self.send_error_json(400, "expected a JSON object")
        video = None
        if body.get("latest"):
            video, why = self._latest_vod()
            if why:
                return self.send_error_json(400, why)
            vod_id = video["id"]
        else:
            try:
                vod_id = vod.vod_id_from(body.get("vod"))
            except ValueError as e:
                return self.send_error_json(400, str(e))
        with self.app.state_lock:
            existing = streams.load(vod_id, self.app.streams_dir)
            if existing and existing.get("moments"):   # process() would leave it untouched: say so, not "started"
                return self.send_error_json(400, f"Stream {vod_id} already has moments, so it is left alone. To redo "
                                                 f"it from the candidates run: python scripts/vod.py process {vod_id} "
                                                 "--reprocess")
            created = False
            if existing is None:   # show it in the list right away
                if video:
                    state = streams.new_state({**video,
                                               "url": video["url"] or f"https://www.twitch.tv/videos/{vod_id}"})
                else:
                    state = vod._initial_state(vod_id, http_json)
                streams.save(state, self.app.streams_dir)
                created = True
            started = bool(self.app.launch(vod_id))
            if created and not started:   # could not start: drop the empty state so a retry begins clean
                (self.app.streams_dir / f"{vod_id}.json").unlink(missing_ok=True)
        self.send_json({"vod": vod_id, "started": started})

    def _start_fetch(self, state):
        """Start the fetch on this PC: 'started', 'busy' (a run is live already) or 'waits for <PC>' (the PC that
        processed the stream starts it: its hourly resume, or Fetch now there)."""
        if not fetch.may_fetch(state):
            return f"waits for {state['processor']}"
        return "started" if self.app.launch_fetch(state["vod"]) else "busy"

    def api_stream_fetch(self, vod_id):
        with self.app.state_lock:   # the status check and the start see one fresh state (Ruling D15)
            self._stream_fetch(vod_id)

    def _stream_fetch(self, vod_id):
        """Fetch now / Resume / Try again / Retry: (re)start the span downloads of the picked moments."""
        state = streams.load(vod_id, self.app.streams_dir)
        if state is None:
            return self.send_error_json(404, f"no stream {vod_id}")
        status = state.get("status") or ""
        if status not in ("picked", *streams.PAST_PICKED[:-1]) and not status.startswith("failed: fetch"):
            return self.send_error_json(409, f"Nothing to fetch: the stream is at '{status}'")
        if "picked" not in (state.get("picks") or {}).values():
            return self.send_error_json(400, "No moment is picked in this stream")
        if not fetch.may_fetch(state):
            return self.send_error_json(409, f"Fetch runs on {state['processor']}, where this stream was processed")
        self.send_json({**self._stream_view(state), "fetch": self._start_fetch(state)})

    def stream_settings_view(self):
        return {**streams.settings(self.app.streams_dir), "this_pc": streams.this_pc()}

    def api_stream_settings(self):
        body = self.body_json()
        keys = [k for k in ("processor", "streamer") if isinstance(body, dict) and k in body]
        if not keys or not all(isinstance(body[k], bool) for k in keys):
            return self.send_error_json(400, 'expected {"processor": true|false} or {"streamer": true|false}')
        values = {}
        if "processor" in body:
            if body["processor"] and not common.production_allowed()[0]:
                return self.send_error_json(409, "Only the home PC can be the processor.")
            values["processor"] = streams.this_pc() if body["processor"] else ""
        if "streamer" in body:
            if body["streamer"]:
                values["streamer"] = streams.this_pc()
            elif (streams.settings(self.app.streams_dir)["streamer"] or "").strip().upper() == streams.this_pc():
                values["streamer"] = ""   # only the PC that is named clears it; another PC's record stays
        if values:
            streams.save_settings(values, self.app.streams_dir)
        self.send_json(self.stream_settings_view())


class InboxRoutes:
    """Approve / Feedback / Reject of an inbox clip's or announcement's preview (inside App.state_lock, the
    entry loaded there). Mixed into Handler; uses StreamRoutes' version helpers."""

    def _load_entry(self, name):
        """The entry, or None after answering 404 (also for a name that is not one file in the store)."""
        entry = inboxreview.get(name, self.app.review_dir)
        if entry is None:
            self.send_error_json(404, f"no inbox preview {name}")
        return entry

    def _save_entry(self, name, entry, extra=None):
        inboxreview.put(name, entry, self.app.review_dir)
        self.send_json({"name": name, **entry, **(extra or {})})

    def api_inbox_approve(self, name):
        n = self._version(self.body_json())
        if n is None:
            return self.send_error_json(400, 'expected {"version": <n>}')
        with self.app.state_lock:
            entry = self._load_entry(name)
            if entry is None:
                return
            if entry.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"{name} is {entry['state']} already")
            version = self._find_version(entry, n)
            if version is None:
                return self.send_error_json(404, f"no preview v{n} of {name}")
            extra = self._approve_entry(entry, version, n)
            if extra is not None:
                self._save_entry(name, entry, extra)

    def _approve_entry(self, entry, version, n):
        """Approve's work on an inbox entry (unsaved): the response's extra, or None after answering the error
        (nothing changed then)."""
        folder = entry.get("folder")
        long = bool(entry.get("long"))
        done = self._approve_preview(version, n, folder=folder, final=long, front_extra=pick_line(entry),
                                     item=entry)
        if done is None:
            return None
        out, result = done
        for other in entry.get("versions") or []:
            if isinstance(other, dict) and other is not version:
                _delete_preview(self.app.previews_dir, other.get("file"))
        _delete_dropped(entry, self.app.previews_dir)
        entry.update(state="done", output=rel(out), approved=n)
        extra = {"approve": result}
        if result.get("folder_error"):
            where = result.get("folder") if long else f"{folder}/"
            extra["message"] = f"Approved, but {where} could not be emptied ({result['folder_error']}); it stays."
        return extra

    def api_inbox_pick(self, name):
        """api_clip_pick for an inbox entry's A/B pair (no stream ids; the game from the plan)."""
        parsed = self._pick_body(self.body_json())
        if parsed is None:
            return
        n, why, feedback = parsed
        with self.app.state_lock:
            entry = self._load_entry(name)
            if entry is None:
                return
            if entry.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"{name} is {entry['state']} already")
            record = self._start_pick(entry, n, why, {"stream": None, "candidate": None, "moment": None}, name)
            if record is None:
                return
            if feedback:
                self._keep_going(entry, n, feedback, self.app.previews_dir)
                inboxreview.put(name, entry, self.app.review_dir)
                append_taste(record, self.app.data_dir)
                return self.send_json({"name": name, **entry})
            extra = self._approve_entry(entry, self._find_version(entry, n), n)
            if extra is None:
                entry.pop("pick", None)
                return
            append_taste(record, self.app.data_dir)
            self._save_entry(name, entry, extra)

    def api_inbox_feedback(self, name):
        body = self.body_json()
        n = self._version(body)
        text = body.get("text") if isinstance(body, dict) else None
        if n is None or not isinstance(text, str) or not text.strip():
            return self.send_error_json(400, 'expected {"version": <n>, "text": "what to change"}')
        with self.app.state_lock:
            entry = self._load_entry(name)
            if entry is None:
                return
            if entry.get("state") in fetch.HANDLED:
                return self.send_error_json(409, f"{name} is {entry['state']} already")
            if self._find_version(entry, n) is None:
                return self.send_error_json(404, f"no preview v{n} of {name}")
            entry.setdefault("feedback", []).append({"version": n, "text": text.strip(), "at": _iso()})
            entry["state"] = "feedback"
            self._save_entry(name, entry)

    def api_inbox_reject(self, name):
        """Reject: the previews deleted (temp); the inbox files and an announcement's folder stay (they are mine),
        and so does the entry, so the watcher never reports them as new."""
        body = self.body_json()
        if not isinstance(body, dict) or not isinstance(body.get("reason", ""), (str, type(None))):
            return self.send_error_json(400, 'expected {"reason": "why"}')
        with self.app.state_lock:
            entry = self._load_entry(name)
            if entry is None:
                return
            if entry.get("state") == "done":
                return self.send_error_json(409, f"{name} is approved already")
            for v in entry.get("versions") or []:   # best effort: an open preview stays as a stray temp file
                if isinstance(v, dict):
                    _delete_preview(self.app.previews_dir, v.get("file"))
            _delete_dropped(entry, self.app.previews_dir)
            entry.update(state="rejected", reject_reason=(body.get("reason") or "").strip())
            self._save_entry(name, entry)


class ScreenRoutes:
    """Read routes of the Review and Activity screens, Retry of a failed preview, hiding a video. Mixed into
    Handler; uses StreamRoutes' and InboxRoutes' load / save helpers."""

    def _here(self, file):
        p = safe_path(self.app.previews_dir, str(file or ""))
        return bool(p) and p.parent == Path(self.app.previews_dir).resolve() and p.is_file()

    def _cut_plan(self, file):
        """The cut plan (log stub) beside preview `file` in the previews folder, or ""."""
        mp4 = safe_path(self.app.previews_dir, file) if file else None
        if mp4 and mp4.parent == Path(self.app.previews_dir).resolve() and mp4.suffix == ".mp4":
            try:
                return mp4.with_suffix(".md").read_text(encoding="utf-8")
            except (OSError, ValueError):
                pass
        return ""

    def _review_pair(self, item):
        """Review's `pair` of an A/B item: None without a round or once picked (single again), else the latest
        round with its pending / failed variants (reasons in failed_why) and its latest A and B (None while missing)."""
        rnd = item.get("pair_round")
        if not isinstance(rnd, int) or isinstance(rnd, bool) or rnd < 1 or item.get("pick"):
            return None
        failed = [v for v in _as_list(item.get("failed_variants")) if v in VARIANTS]
        reasons = item.get("failed_why") if isinstance(item.get("failed_why"), dict) else {}
        sides = {}
        for variant, ver in _round_latest(item).items():
            file = str(ver.get("file") or "") if ver else ""
            sides[variant] = {"v": ver["v"], "file": file if self._here(file) else None, "pc": ver.get("pc"),
                              "note": str(ver.get("note") or ""), "cut_plan": self._cut_plan(file)} if ver else None
        return {"round": rnd, "pending": [v for v in _as_list(item.get("pending")) if v in VARIANTS],
                "failed": failed, "failed_why": {v: str(reasons.get(v) or "render failed") for v in failed}, **sides}

    def _review_item(self, item, **ids):
        """(the Review screen's item, its newest version / feedback time for the sort)."""
        latest = _latest(item)
        file = str(latest.get("file") or "") if latest else ""
        cut_plan = self._cut_plan(file)
        stamps = [str(x.get("at") or "") for x in _as_list(item.get("versions")) + _as_list(item.get("feedback"))
                  if isinstance(x, dict)]
        trial = item.get("trial") if isinstance(item.get("trial"), dict) else {}
        views = trial.get("views") if trial.get("state") in ("promoted", "ended") else None
        result = {"promoted": "winner", "ended": "loser"}.get(trial.get("state"))
        return ({**ids, "state": item.get("state"), "version": latest["v"] if latest else None,
                 "trial_views": views if isinstance(views, int) and not isinstance(views, bool) else None,
                 "trial_result": result, "trial_bar": self._trial_bar() if result == "loser" else None,
                 "file": file if latest and self._here(file) else None, "pc": latest.get("pc") if latest else None,
                 "cut_plan": cut_plan, "pair": self._review_pair(item)}, max(stamps, default=""))

    def _trial_bar(self):
        try:
            return int(postqueue.trial_settings(self.app.data_dir)["views"])
        except (OSError, ValueError, KeyError, TypeError):
            return 500

    def _plan_title(self, entry, name):
        p = safe_path(self.app.plans_dir, str(entry.get("plan") or ""))
        title = jobs.read_plan(p).get("name") if p and p.parent == Path(self.app.plans_dir).resolve() else None
        return str(title) if title else name

    def api_review(self):
        items = []
        for s in streams.all_streams(self.app.streams_dir):
            verdicts = {m.get("id"): m for m in s.get("moments") or [] if isinstance(m, dict)}
            for cid, clip in sorted(_clip_map(s).items()):
                if _open_preview(clip):
                    # Ruling T7-a: a moment's title is its kept verdict's hook (the clip id without one)
                    hook = str(verdicts.get(cid, {}).get("hook") or "").replace("*", "").strip() or cid
                    items.append(self._review_item(clip, kind="stream", vod=str(s["vod"]), cid=cid, name=cid,
                                                   title=f"{s.get('title') or s['vod']} \u00b7 {hook}"))
        for name, e in inboxreview.load(self.app.review_dir).items():
            if _open_preview(e):
                items.append(self._review_item(e, kind="inbox", name=name, title=self._plan_title(e, name),
                                               long=bool(e.get("long"))))
        # newest version or feedback first (a stable sort); no stamp yet = rendering its first version = newest
        items.sort(key=lambda pair: (pair[1] == "", pair[1]), reverse=True)
        self.send_json([item for item, _ in items])

    def api_claude(self):
        try:
            at = json.loads(Path(self.app.beat_file).read_text(encoding="utf-8")).get("at")
        except (OSError, ValueError, AttributeError):
            at = None
        if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at):
            return self.send_json({"active": False, "at": None})
        # abs: the beat comes from the processor PC through OneDrive, and the two clocks may differ a little
        self.send_json({"active": abs(time.time() - at) < CLAUDE_FRESH, "at": float(at)})

    def _inbox_row(self, states):
        """The Activity screen's inbox row, or None when the inbox has no new files and no open previews."""
        app = self.app
        review = inboxreview.load(app.review_dir)
        new = (watch.new_inbox_files(app.inbox, app.plans_dir, app.streams_dir, states, review=review)
               + watch.new_announce_folders(app.inbox, app.plans_dir, review))
        entries = [e for e in review.values() if e.get("state") not in fetch.HANDLED]
        if not new and not entries:
            return None
        failed = sorted(name for name, e in review.items() if str(e.get("state") or "").startswith(FAILED))
        waiting = bool(new) or any(e.get("state") == "feedback" for e in entries)
        error = _sentence("A preview failed: ", str(review[failed[0]]["state"])[len(FAILED):]) if failed else None
        return {"kind": "inbox", "id": "inbox", "title": "Inbox", "step": "edit" if waiting else "preview",
                "waiting_claude": waiting, "error": error, "retry": "preview" if failed else None, "failed": failed}

    def api_activity(self):
        states = streams.all_streams(self.app.streams_dir)
        inbox = self._inbox_row(states)
        self.send_json([activity_row(s) for s in states] + ([inbox] if inbox else []))

    def api_clip_retry(self, vod_id, cid):
        with self.app.state_lock:
            state, clip = self._load_clip(vod_id, cid)
            if state is None:
                return
            if not _retry_preview(clip):
                return self.send_error_json(409, f"clip {cid} is {clip.get('state')}, not a failed preview")
            self._save_clips(state)
            self.send_json(self._stream_view(state))

    def api_inbox_retry(self, name):
        with self.app.state_lock:
            entry = self._load_entry(name)
            if entry is None:
                return
            if not _retry_preview(entry):
                return self.send_error_json(409, f"{name} is {entry.get('state')}, not a failed preview")
            self._save_entry(name, entry)

    def api_video_hide(self, name):
        """Hide a video from the Videos screen: its files, note and stats stay (data/hidden.json, synced)."""
        if name not in {v["name"] for v in dashdata.list_videos(self.app.clip_notes)}:
            return self.send_error_json(404, f"no video {name}")
        with self.app.state_lock:
            hidden = _read_hidden(self.app.hidden_file)
            if hidden is None:   # rewriting it would un-hide every earlier video
                return self.send_error_json(409, "data/hidden.json is unreadable or still syncing; try again")
            if name not in hidden:
                hidden.append(name)
                statsstore._write_atomic(Path(self.app.hidden_file), json.dumps(hidden, ensure_ascii=False, indent=1))
        self.send_json({"hidden": hidden})


def queue_wait_text(e, on, approved):
    """The row text of a queue entry in browser mode (None: the row keeps its chip). First applicable: a failed
    TikTok/YouTube part, a part waiting for Claude at its slot, scheduled parts, (browser on) waiting for today's OK,
    approved but not scheduled yet."""
    parts = {p: e.get(p) or {} for p in ("tiktok", "youtube")}
    states = {p: v.get("state") for p, v in parts.items()}
    for p, v in parts.items():
        if states[p] == "failed":
            return f"failed: {v.get('error') or 'unknown error'}"
    if "browser_due" in states.values():
        return "Claude posts it at the slot"
    names = {"tiktok": "in TikTok", "youtube": "on YouTube"}
    sched = []
    for p, v in parts.items():
        if states[p] == "scheduled":
            try:
                d = postqueue.to_dutch(postqueue.parse(v["at"])) if v.get("at") else None
            except (ValueError, TypeError, AttributeError):   # a malformed time: the text without it
                d = None
            sched.append(f"scheduled {names[p]}" + (f" {d:%H:%M}" if d else ""))
    if sched:
        return ", ".join(sched)
    if on and "queued" in states.values():
        if not approved:
            return "waits for today's OK"
        if e.get("slot_at"):
            return f"approved, Claude schedules it {postqueue.to_dutch(postqueue.parse(e['slot_at'])):%H:%M}"
        return "approved, Claude schedules it"
    return None


class QueueRoutes:
    """The posting queue (postqueue.py) on the Videos screen: list with Dutch times, add an older video, edit,
    remove, retry a failed platform. Mixed into Handler."""

    DAYS = ("ma", "di", "wo", "do", "vr", "za", "zo")
    MONTHS = ("jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec")

    @classmethod
    def _when(cls, slot_at):
        d = postqueue.to_dutch(postqueue.parse(slot_at))
        return f"{cls.DAYS[d.weekday()]} {d.day} {cls.MONTHS[d.month - 1]} {d:%H:%M}"

    def _queue_view(self, e, q=None):
        wait = queue_wait_text(e, postqueue.browser_on(q), postqueue._approved(q, e["name"])) if q else None
        return {**e, "when": self._when(e["slot_at"]) if e.get("slot_at") else None, "wait_text": wait}

    def _backlog(self, q):
        links = statsstore.load_links(Path(self.app.data_dir))
        taken = {e["name"] for e in q["entries"]} | {k for k in links if not k.startswith("_")}
        out = Path(self.app.output_dir)
        return sorted(p.stem for p in out.glob("*.mp4") if p.stem not in taken) if out.is_dir() else []

    def api_queue(self):
        q = postqueue.load(Path(self.app.data_dir))
        entries = sorted(q["entries"], key=lambda e: (e["slot_at"] is None, e["slot_at"] or ""))
        per_day, per_day_error = None, None
        if postqueue.browser_on(q):
            try:
                per_day = postqueue.per_day(q, time.time())
                per_day["why"] = postqueue.day_why(per_day)
            except (RuntimeError, ValueError, KeyError) as err:   # e.g. no stream day set: the rest still shows
                per_day, per_day_error = None, str(err.args[0] if err.args else err)
        self.send_json({"slots": q["slots"], "entries": [self._queue_view(e, q) for e in entries],
                        "backlog": self._backlog(q), "trial_batch": self._batch_view(q),
                        "browser_posting": q["browser_posting"], "per_day": per_day,
                        "per_day_error": per_day_error})

    def api_queue_browser(self):
        body = self.body_json()
        ok = isinstance(body, dict) and isinstance(body.get("on"), bool) and all(
            k not in body or (isinstance(body[k], str) and body[k].strip()) for k in ("tiktok", "youtube"))
        if not ok:
            return self.send_error_json(400, 'expected {"on": true|false, "tiktok": "<handle>", "youtube": "<channel>"}')
        self.send_json(postqueue.set_browser(body["on"], body.get("tiktok"), body.get("youtube"),
                                             data_dir=Path(self.app.data_dir)))

    def api_posting_day(self):
        """Today's list for Chrome (the Discord morning message): plan_day + who said yes + what is due now."""
        data = Path(self.app.data_dir)
        try:
            day = postqueue.plan_day(data_dir=data)
        except (ValueError, KeyError, RuntimeError) as err:   # browser posting off, no stream day set, ...
            return self.send_error_json(409, str(err.args[0] if err.args else err))
        approved = (postqueue.load(data).get("day") or {}).get("approved", [])
        self.send_json({**day, "approved": list(approved),
                        "due": [list(p) for p in postqueue.browser_due_now(data_dir=data)]})

    def api_posting_day_approve(self):
        body = self.body_json()
        ok = (isinstance(body, dict) and isinstance(body.get("date"), str) and isinstance(body.get("names"), list)
              and all(isinstance(n, str) for n in body["names"]))
        try:
            if ok:
                datetime.date.fromisoformat(body["date"])
        except ValueError:
            ok = False
        if not ok:
            return self.send_error_json(400, 'expected {"date": "YYYY-MM-DD", "names": ["<clip>", ...]}')
        try:   # one answer per day (Discord, the chat's approve-day): a second Go would act on a stale list
            day = postqueue.load(Path(self.app.data_dir)).get("day") or {}
        except (ValueError, KeyError, RuntimeError, OSError) as err:
            return self.send_error_json(409, str(err.args[0] if err.args else err))
        if day.get("date") == body["date"] and day.get("answered"):
            return self.send_error_json(409, "Today's list was answered already.")
        try:
            clips = postqueue.approve_day(body["date"], body["names"], data_dir=Path(self.app.data_dir))
        except (ValueError, KeyError, RuntimeError) as err:
            return self.send_error_json(409, str(err.args[0] if err.args else err))
        self.send_json({"clips": clips})

    def _batch_view(self, q, now=None):
        """The batch state + how many videos are left and the Dutch date its last slot falls on (counted from the
        next slot after now when next_at has passed; none without slots)."""
        tb, left = q["trial_batch"], len(postqueue.batch_left(q))
        ends = None
        if left and tb.get("next_at") and tb.get("slots"):
            t = self.app.now() if now is None else now   # the app's clock: tests set it
            start = tb["next_at"]
            if postqueue.parse(start).timestamp() < t:   # a missed slot is never made up: the next one, unjittered
                start = postqueue._batch_next({**tb, "jitter_min": 0, "last_at": None}, t, lambda: 0.5)
            d = postqueue.to_dutch(postqueue.parse(start))
            slots = sorted(tb["slots"], key=postqueue._mins)
            now = d.hour * 60 + d.minute   # the slot next_at belongs to (it is jittered a little)
            i = min(range(len(slots)), key=lambda k: abs(postqueue._mins(slots[k]) - now))
            day, i = d.date() + datetime.timedelta(days=(i + left - 1) // len(slots)), (i + left - 1) % len(slots)
            ends = f"{self.DAYS[day.weekday()]} {day.day} {self.MONTHS[day.month - 1]} {slots[i]}"
        return {**tb, "left": left, "ends": ends, "next": self._when(tb["next_at"]) if tb.get("next_at") else None}

    def _queue_name(self):
        body = self.body_json()
        name = body.get("name") if isinstance(body, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"[^/\\:]+", name) or name in (".", ".."):
            self.send_error_json(400, 'expected {"name": "<video>"}')
            return None, body
        return name, body

    def _queue_call(self, fn):
        try:
            e = fn()
        except KeyError as e:
            return self.send_error_json(404, e.args[0] if e.args else str(e))
        except ValueError as e:
            return self.send_error_json(409, str(e))
        self.send_json(self._queue_view(e, postqueue.load(Path(self.app.data_dir))) if isinstance(e, dict)
                       else {"ok": True})

    def api_queue_add(self):
        name, _ = self._queue_name()
        if name is None:
            return
        if not (Path(self.app.output_dir) / f"{name}.mp4").is_file():
            return self.send_error_json(404, f"output/{name}.mp4 does not exist")
        note = dashdata.parse_note(Path(self.app.clip_notes) / f"{name}.md")
        post = dashdata.note_post(note)
        self._queue_call(lambda: postqueue.add(name, post, data_dir=Path(self.app.data_dir), hook=note["hook"]))

    def api_queue_trial_batch(self):
        body = self.body_json()
        if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
            return self.send_error_json(400, 'expected {"on": true|false}')
        data_dir, added, needs_caption, skipped = Path(self.app.data_dir), [], [], []
        if body["on"]:   # the backlog first: only videos with a post (plan or note) can go; the rest is listed
            for name in self._backlog(postqueue.load(data_dir)):
                note = dashdata.parse_note(Path(self.app.clip_notes) / f"{name}.md")
                post = dashdata.note_post(note)
                if post:   # a flagged caption is queued too, but held until I fix it
                    e = postqueue.add(name, post, data_dir=data_dir, hook=note["hook"], batch=True)
                    (needs_caption if e.get("check_caption") else added).append(name)
                else:
                    skipped.append(name)
        postqueue.set_batch(body["on"], data_dir)
        self.send_json({"trial_batch": self._batch_view(postqueue.load(data_dir)), "added": added,
                        "needs_caption": needs_caption, "skipped": skipped})

    def api_queue_edit(self):
        name, body = self._queue_name()
        if name is not None:
            self._queue_call(lambda: postqueue.edit(name, body, data_dir=Path(self.app.data_dir)))

    def api_queue_remove(self):
        name, _ = self._queue_name()
        if name is not None:
            self._queue_call(lambda: postqueue.remove(name, data_dir=Path(self.app.data_dir)))

    def api_queue_retry(self):
        name, body = self._queue_name()
        if name is None:
            return
        platforms = postqueue.PLATFORMS + (postqueue.TRIAL_PART,)
        if body.get("platform") not in platforms:
            return self.send_error_json(400, f"platform must be one of {', '.join(platforms)}")
        self._queue_call(lambda: postqueue.retry(name, body["platform"], data_dir=Path(self.app.data_dir)))


class Handler(SettingsRoutes, JobRoutes, StreamRoutes, InboxRoutes, ScreenRoutes, QueueRoutes,
              BaseHTTPRequestHandler):
    app: App = None
    protocol_version = "HTTP/1.1"
    ROUTES = []  # (method, compiled regex, handler name), filled below

    def log_message(self, *a):
        pass

    # --- responses -------------------------------------------------------------------------------------
    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, message):
        self.send_json({"error": message}, status)

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_file(self, path, cache=False):
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "") or "")
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            elif m.group(2):
                start = max(size - int(m.group(2)), 0)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (ConnectionError, OSError):
                    return  # the player seeked away
                left -= len(chunk)

    # --- dispatch --------------------------------------------------------------------------------------
    def guard_post(self):
        """None when allowed, else why not: only the dashboard page itself may change things."""
        if self.headers.get("X-ClipEditor") != "1":
            return "missing X-ClipEditor header"
        allowed = self.app.allowed_hosts()
        if self.headers.get("Host") not in allowed:
            return "wrong Host"
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc not in allowed:
            return "wrong Origin"
        return None

    def body_json(self):
        try:
            return json.loads(self.raw_body.decode("utf-8") or "{}")
        except ValueError:
            return None

    def dispatch(self, method):
        url = urllib.parse.urlsplit(self.path)
        self.query = dict(urllib.parse.parse_qsl(url.query))
        # read the body first, always: on a kept-alive connection an unread body becomes the start of the next request
        n = int(self.headers.get("Content-Length") or 0)
        self.raw_body = self.rfile.read(n) if n > 0 else b""
        if self.headers.get("Host") not in self.app.allowed_hosts():  # DNS rebinding: reads are private too
            return self.send_error_json(403, "wrong Host")
        if method == "POST":
            why = self.guard_post()
            if why:
                return self.send_error_json(403, why)
        for m, rx, name in self.ROUTES:
            match = rx.match(url.path)
            if m == method and match:
                try:
                    return getattr(self, name)(*(urllib.parse.unquote(g) for g in match.groups()))
                except (ConnectionError, BrokenPipeError):
                    return
                except Exception as e:  # report, don't kill the server
                    return self.send_error_json(500, f"{type(e).__name__}: {e}")
        if method == "GET":
            return self.static(url.path)
        self.send_error_json(404, "not found")

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    # --- GET -------------------------------------------------------------------------------------------
    def static(self, path):
        rel = "index.html" if path in ("", "/") else urllib.parse.unquote(path.lstrip("/"))
        p = safe_path(WEB, rel)
        if not p or not p.is_file():
            return self.send_error_json(404, "not found")
        self.send_file(p, cache=rel.startswith(("vendor/", "fonts/")))

    def api_heartbeat(self):
        self.app.last_beat = time.time()
        self.send_json({"ok": True, "busy": self.app.jobs.busy()})

    def api_engine(self):
        """The shell's proof that this is its own --engine dashboard and not an old one on the same port (an old
        dashboard answers the same URLs, but has no such route: 404)."""
        if not self.app.engine:
            return self.send_error_json(404, "not found")
        self.send_json({"engine": True, "code": str(CODE)})

    def api_busy(self):
        """What an app update would cut off, for the shell's idle probe (engine mode only, like /api/engine). Only real
        work counts: any queued or running job (not just the recent 20 the Activity screen shows) and the detached
        vod.py / fetch.py workers whose run.lock is held by a living process on THIS PC. A stream's saved status
        (e.g. `moments`, or `transcribing` from another PC's synced data) says nothing about a live worker."""
        if not self.app.engine:
            return self.send_error_json(404, "not found")
        reasons = []
        if self.app.jobs.busy():
            reasons.append("clip job running or queued")
        for s in streams.all_streams(self.app.streams_dir):
            vod_id = str(s.get("vod", ""))
            if vod_id.isdigit() and vod.is_running(self.app.work_dir(vod_id)):
                reasons.append(f"stream {vod_id} worker running")
        self.send_json({"busy": bool(reasons), "reasons": reasons})

    def api_videos(self):
        """The Videos screen's list (hidden ones left out); ?all=1 (Stats) keeps them, marked "hidden": their
        stats still count."""
        hidden = set(hidden_names(self.app.hidden_file))
        videos = dashdata.list_videos(self.app.clip_notes)
        if self.query.get("all") == "1":
            return self.send_json([{**v, "hidden": v["name"] in hidden} for v in videos])
        self.send_json([v for v in videos if v["name"] not in hidden])

    def api_video(self, name):
        v = next((v for v in dashdata.list_videos() if v["name"] == name), None)
        if not v:
            return self.send_error_json(404, f"no video {name}")
        text = (dashdata.CLIP_NOTES / f"{name}.md").read_text(encoding="utf-8")
        body = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
        self.send_json({**v, "note": body})

    def api_stats(self):
        rows = statsstore.read_rows(self.app.data_dir, since=self.query.get("since"))
        self.send_json({"rows": statsstore.latest_per_hour(rows), "links": statsstore.load_links(self.app.data_dir),
                        "learning": learning_state(self.app.data_dir, self.app.now)})

    def api_unlinked(self):
        videos = dashdata.list_videos()
        rows = matching.unlinked(statsstore.read_rows(self.app.data_dir), statsstore.load_links(self.app.data_dir))
        self.send_json([{**r, "suggestion": matching.suggest(r, videos)} for r in rows])

    def api_library(self):
        self.send_json(library())

    def api_settings(self):
        self.send_json({"platforms": credentials.status(), "refresh": refresh.last_status(),
                        "tiktok_redirect": tiktok.REDIRECT, "streams": streams.settings(self.app.streams_dir),
                        "this_pc": streams.this_pc()})

    def media(self, kind, rel):
        p = safe_path(MEDIA[kind], rel)
        if not p or not p.is_file() or p.suffix.lower() not in MEDIA_EXTS:
            return self.send_error_json(404, "not found")
        self.send_file(p)

    def thumb(self, name):
        v = next((v for v in dashdata.list_videos() if v["name"] == name), None)
        p = thumbnail(v) if v else None
        if not p:
            return self.send_error_json(404, "no thumbnail")
        self.send_file(p, cache=True)


def route(method, pattern, name):
    Handler.ROUTES.append((method, re.compile(pattern), name))


route("GET", r"^/api/heartbeat$", "api_heartbeat")
route("GET", r"^/api/engine$", "api_engine")
route("GET", r"^/api/busy$", "api_busy")
route("GET", r"^/api/videos$", "api_videos")
route("GET", r"^/api/videos/([^/]+)$", "api_video")
route("GET", r"^/api/stats$", "api_stats")
route("GET", r"^/api/unlinked$", "api_unlinked")
route("GET", r"^/api/library$", "api_library")
route("GET", r"^/api/settings$", "api_settings")
route("GET", r"^/media/(output|sfx|overlays)/(.+)$", "media")
route("GET", r"^/thumb/([^/]+)\.jpg$", "thumb")
route("GET", r"^/api/inbox$", "api_inbox")
route("GET", r"^/api/plans$", "api_plans")
route("GET", r"^/api/plans/([^/]+)$", "api_plan")
route("POST", r"^/api/plans/([^/]+)$", "api_plan_save")
route("GET", r"^/api/jobs$", "api_jobs")
route("GET", r"^/api/jobs/(\d+)$", "api_job")
route("GET", r"^/api/jobs/(\d+)/stream$", "api_job_stream")
route("POST", r"^/api/jobs$", "api_job_submit")
route("POST", r"^/api/approve/([^/]+)$", "api_approve")
route("GET", r"^/api/approve/([^/]+)$", "api_approve_preview")
route("GET", r"^/tiktok/login$", "tiktok_login")
route("GET", r"^/tiktok/callback/?$", "tiktok_callback")
route("GET", r"^/youtube/login$", "youtube_login")
route("GET", r"^/youtube/callback/?$", "youtube_callback")
route("GET", r"^/api/discord$", "api_discord")
route("POST", r"^/api/discord$", "api_discord_switch")
route("POST", r"^/api/discord/test$", "api_discord_test")
route("POST", r"^/api/settings/([^/]+)$", "api_settings_save")
route("POST", r"^/api/refresh$", "api_refresh")
route("POST", r"^/api/link$", "api_link")
route("POST", r"^/api/ignore$", "api_ignore")
route("POST", r"^/api/unlink$", "api_unlink")
route("POST", r"^/api/manual$", "api_manual")
route("POST", r"^/api/csv$", "api_csv")
route("GET", r"^/api/streams$", "api_streams")
route("GET", r"^/api/streams/([0-9]+)$", "api_stream")
route("GET", r"^/streams/([0-9]+)/audio$", "stream_audio")
route("POST", r"^/api/streams/process$", "api_stream_process")
route("POST", r"^/api/streams/([0-9]+)/fetch$", "api_stream_fetch")
route("GET", r"^/previews/([^/]+\.mp4)$", "preview_file")
route("POST", r"^/api/streams/([0-9]+)/clips/([cx]\d+)/approve$", "api_clip_approve")
route("POST", r"^/api/streams/([0-9]+)/clips/([cx]\d+)/feedback$", "api_clip_feedback")
route("POST", r"^/api/streams/([0-9]+)/clips/([cx]\d+)/reject$", "api_clip_reject")
route("POST", r"^/api/streams/([0-9]+)/clips/([cx]\d+)/pick$", "api_clip_pick")
route("POST", r"^/api/streams/settings$", "api_stream_settings")
route("POST", r"^/api/inbox-clips/([^/]+)/approve$", "api_inbox_approve")
route("POST", r"^/api/inbox-clips/([^/]+)/feedback$", "api_inbox_feedback")
route("POST", r"^/api/inbox-clips/([^/]+)/reject$", "api_inbox_reject")
route("POST", r"^/api/inbox-clips/([^/]+)/pick$", "api_inbox_pick")
route("POST", r"^/api/inbox-clips/([^/]+)/retry$", "api_inbox_retry")
route("POST", r"^/api/streams/([0-9]+)/clips/([cx]\d+)/retry$", "api_clip_retry")
route("GET", r"^/api/review$", "api_review")
route("GET", r"^/api/claude$", "api_claude")
route("GET", r"^/api/activity$", "api_activity")
route("POST", r"^/api/videos/([^/]+)/hide$", "api_video_hide")
route("GET", r"^/api/queue$", "api_queue")
route("POST", r"^/api/queue/add$", "api_queue_add")
route("POST", r"^/api/queue/trial-batch$", "api_queue_trial_batch")
route("POST", r"^/api/queue/edit$", "api_queue_edit")
route("POST", r"^/api/queue/remove$", "api_queue_remove")
route("POST", r"^/api/queue/retry$", "api_queue_retry")
route("POST", r"^/api/queue/browser$", "api_queue_browser")
route("GET", r"^/api/posting/day$", "api_posting_day")
route("POST", r"^/api/posting/day/approve$", "api_posting_day_approve")


# --- approval 1 is Claude's: every kept moment is picked and fetched by the dashboard itself -----------------
AUTO_PICK_EVERY = 10            # s between two auto_pick polls of the stream states
NOT_PICKED = "never"            # auto_picked_at of a stream never auto-picked: differs from a missing moments_at


def _auto_pick_one(app, state):
    """Pick the kept moments of one stream (loaded inside app.state_lock) and start its fetch; True when started.
    The picks are saved before the launch: the fetch is another process that reads them from disk."""
    if not fetch.may_fetch(state):
        return False
    kept = [m["id"] for m in state.get("moments") or [] if isinstance(m, dict) and m.get("keep") and m.get("id")]
    stamp = state.get("moments_at")   # None for verdicts saved before moments_at existed (Review Focus 4)
    if not kept or stamp == state.get("auto_picked_at", NOT_PICKED):
        return False
    status, before = state.get("status"), state.get("picks") or {}
    picks = before
    past = status in streams.PAST_PICKED[:-1]   # fetching / editing / previews: a second verdict save
    if status == "moments" or (status == "picked" and state.get("mode") == "auto"):
        picks = {cid: "picked" for cid in kept}   # picked + auto: an earlier poll saved the picks, the run was busy
    elif past:
        new = {cid: "picked" for cid in kept if cid not in picks}   # an old hand-made skip stays (Ruling T3-b)
        if not new:
            return False
        picks = {**picks, **new}
    else:
        return False   # picked by hand (old UI): the hourly resume fetches it
    state["picks"], state["mode"] = picks, "auto"
    if not past:
        state["status"] = "picked"
    streams.save(state, app.streams_dir)
    _note_quietly(state, app.notes_dir)
    if not app.launch_fetch(state["vod"]):   # a run is live: unstamped, so the next poll tries again
        if past:   # the new moments go back out of picks, so they are still new next poll (Ruling T3-c)
            state["picks"] = before
            streams.save(state, app.streams_dir)
            _note_quietly(state, app.notes_dir)
        return False
    state["auto_picked_at"] = stamp
    streams.save(state, app.streams_dir)
    return True


def auto_pick(app):
    """Pick every kept moment of each stream whose verdicts were saved since the last pick, and start its fetch
    (on the PC that processed it). Returns the vod ids whose fetch started. One bad stream does not stop the rest."""
    started = []
    for listed in streams.all_streams(app.streams_dir):
        try:
            with app.state_lock:   # a fresh load: the routes and moments.save may have changed it (Ruling D15)
                state = streams.load(listed["vod"], app.streams_dir)
                if state and _auto_pick_one(app, state):
                    started.append(state["vod"])
        except (OSError, ValueError) as e:   # a locked or half-synced state file: next poll
            print(f"auto pick {listed.get('vod')}: {e}", file=sys.stderr)
    return started


def watch_auto_pick(app, every=AUTO_PICK_EVERY):
    """Run auto_pick every `every` s for as long as the server lives; an error is printed, never fatal."""
    while True:
        try:
            auto_pick(app)
        except Exception as e:   # noqa: BLE001 - the loop must survive a bad state file or a locked note
            print(f"auto pick: {e}", file=sys.stderr)
        time.sleep(every)



class ExclusiveServer(ThreadingHTTPServer):
    """No port sharing: on Windows SO_REUSEADDR lets a second server bind a port that is in use, without error."""
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_server(port=PORT, app=None):
    app = app or App(port=port)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ExclusiveServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    app.port = httpd.server_port
    httpd.app = app
    return httpd


def watch_idle(httpd):
    """Stop the server once the window has been closed for IDLE_EXIT s and no job is running."""
    while True:
        time.sleep(5)
        if httpd.app.idle():
            httpd.shutdown()
            return


def private_stdin():
    """The shell's stdin pipe as a stream only this process holds; fd 0 (and the Win32 std input handle) become
    NUL, so every child gets NUL as stdin. Otherwise a child inherits the pipe the watcher keeps a synchronous read
    pending on, and on Windows it hangs in Python's startup (its lseek on fd 0 waits for that read): every job
    froze like that (2026-12-02). None when there is no stdin (pythonw)."""
    if sys.stdin is None:
        return None
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):   # not a real file (a test double): nothing is inherited
        return sys.stdin
    own = os.dup(fd)   # new fds are non-inheritable
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, fd)   # closes the inherited pipe handle; fd 0 is NUL from now on
    os.close(null)
    if os.name == "nt":   # subprocess hands children GetStdHandle(STD_INPUT_HANDLE), not fd 0
        import ctypes
        import msvcrt
        ctypes.windll.kernel32.SetStdHandle(-10, msvcrt.get_osfhandle(fd))   # -10: STD_INPUT_HANDLE
    return open(own, "r", encoding="utf-8", errors="replace")


def watch_stdin(httpd, stream=None):
    """--engine: stop the server when stdin reaches EOF (the shell that started it closed the pipe or exited).
    Returns the thread, or None when there is no stdin (pythonw): then nothing watches it. `stream` is
    injectable for tests; the real stdin is read through private_stdin()."""
    stream = private_stdin() if stream is None else stream
    if stream is None:
        print("engine: no stdin, so it will not stop when the shell exits (stop it with a signal)", file=sys.stderr)
        return None

    def run():
        try:
            while stream.readline():   # the shell may write lines; only EOF (or a broken pipe) stops us
                pass
        except Exception:   # a broken pipe, a closed file or a decode error all mean: the shell is gone
            pass
        httpd.shutdown()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


STOP_JOIN = 5         # s: the engine waits this long for the aborted job's on_end (marks its preview failed)
DISCORD_STOP = 3      # s: and this long for the Discord bot to close


def reconcile_rendering(app):
    """Startup: no job of this process exists yet, so every stream clip or inbox entry still `rendering` was cut off
    by a stop or crash. It becomes what a failed preview gets (_record_preview with exit code -1: `preview failed:
    <why>`, A/B variants in failed_variants), so Review shows Retry. Skipped while a job is queued or running.
    Returns how many were reset."""
    if app.jobs.busy():
        return 0
    why = "interrupted: the engine stopped while this preview was rendering"

    def fail(item):
        for variant in _as_list(item.get("pending")) or [None]:
            meta = {"variant": variant, "pair": item.get("pair_round")} if variant in VARIANTS else {}
            _record_preview({"meta": meta, "code": -1, "lines": [why]}, item, None)
        if item.get("state") == "rendering":   # a pending list that did not settle it
            item["state"] = f"preview failed: {why}"

    def ours(item, processor):   # only what this PC started (the data syncs: the other PC may be rendering)
        pc = str(item.get("pc") or "").upper()
        return pc == streams.this_pc() if pc else processor

    def skip(what, e):
        print(f"reconcile: skipped {what}: {type(e).__name__}: {e}", file=sys.stderr)

    count = 0
    with app.state_lock:
        try:
            processor = streams.is_processor(app.streams_dir)
            all_states = streams.all_streams(app.streams_dir)
        except Exception as e:
            skip("the streams", e)
            processor, all_states = False, []
        for state in all_states:
            try:
                hit = [c for c in _clip_map(state).values() if c.get("state") == "rendering" and ours(c, processor)]
                for clip in hit:
                    fail(clip)
                if hit:
                    streams.save(state, app.streams_dir)
                    _note_quietly(state, app.notes_dir)
                    count += len(hit)
            except Exception as e:
                skip(f"stream {state.get('vod')}", e)
        try:
            entries = inboxreview.load(app.review_dir)
        except Exception as e:
            skip("the inbox review", e)
            entries = {}
        for name, entry in entries.items():
            try:
                if isinstance(entry, dict) and entry.get("state") == "rendering" and ours(entry, processor):
                    fail(entry)
                    inboxreview.put(name, entry, app.review_dir)
                    count += 1
            except Exception as e:
                skip(f"inbox entry {name}", e)
    return count


def stop_engine(app):
    """The engine stops: kill the running job's tree, wait briefly for its on_end (the preview becomes failed),
    close the Discord bot (bounded)."""
    app.jobs.abort()
    app.jobs.join(STOP_JOIN)
    bot = getattr(app, "discord", None)
    if bot is not None and hasattr(bot, "stop"):
        t = threading.Thread(target=bot.stop, daemon=True)
        t.start()
        t.join(DISCORD_STOP)


def serve(port=PORT, on_ready=None, engine=False, stdin=None):
    """engine: no idle exit; stops when stdin closes (watch_stdin) or on SIGINT/SIGTERM/Ctrl+Break, and then
    kills the job that is running (stop_engine)."""
    app = App(jobs=jobs.JobQueue(), port=port)
    app.engine = engine
    try:   # late: discord.py is optional; without it Settings -> Discord says "not installed"
        import discordbot
        app.discord = discordbot.Bot(app)
    except ImportError:
        pass
    httpd = make_server(port, app)
    reconcile_rendering(app)   # only now the port is ours: another dashboard may be rendering (a failed bind raises above)
    if app.discord is not None and discord_settings()["on"]:
        app.discord.start()
    if engine:
        watch_stdin(httpd, stdin)
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):   # SIGBREAK: Ctrl+Break on Windows
            sig = getattr(signal, name, None)
            if sig is not None:
                signal.signal(sig, lambda *_: threading.Thread(target=httpd.shutdown, daemon=True).start())
    else:
        threading.Thread(target=watch_idle, args=(httpd,), daemon=True).start()
    threading.Thread(target=watch_auto_pick, args=(httpd.app,), daemon=True).start()
    if on_ready:
        on_ready()
    try:
        httpd.serve_forever()
    finally:
        if engine:
            stop_engine(app)
        httpd.server_close()


# --- launching and installing ------------------------------------------------------------------------------
URL = f"http://localhost:{PORT}/"
TASK_NAME = "ClipEditor snapshot"
POST_TASK = "ClipEditor post"   # every 15 min: the posting queue (notes/auto-posting-design.md)
SHORTCUT = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "ClipEditor.lnk"
STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" \
    / "ClipEditor background.lnk"   # start at login while the Discord bot is on
ICON_PNG, ICON = WEB / "icon.png", WEB / "icon.ico"


def is_running(port=PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/heartbeat", timeout=0.5) as r:
            return r.status == 200
    except OSError:
        return False


def edge_path():
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        p = Path(os.environ.get(var, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if os.environ.get(var) and p.exists():
            return p
    return None


def app_command(edge):
    """Edge as an app window with its own profile, so it gets its own taskbar entry."""
    return [str(edge), f"--app={URL}", f"--user-data-dir={TEMP.parent / 'edge'}", "--no-first-run"]


def open_window():
    edge = edge_path()
    if edge:
        subprocess.Popen(app_command(edge), creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        webbrowser.open(URL)


def pythonw():
    p = Path(sys.executable).with_name("pythonw.exe")
    return p if p.exists() else Path(sys.executable)


def _ps_str(s):
    return "'" + str(s).replace("'", "''") + "'"


def shortcut_ps(lnk, target, args, icon, workdir):
    return (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_str(lnk)}); "
            f"$s.TargetPath = {_ps_str(target)}; $s.Arguments = {_ps_str(args)}; "
            f"$s.WorkingDirectory = {_ps_str(workdir)}; $s.IconLocation = {_ps_str(icon)}; "
            f"$s.Description = 'ClipEditor dashboard'; $s.Save()")


def write_startup():
    """The login shortcut: the dashboard server without a window (--background)."""
    STARTUP.parent.mkdir(parents=True, exist_ok=True)
    ps = shortcut_ps(STARTUP, pythonw(), f'"{CODE / "scripts" / "dashboard.py"}" --background', ICON, ROOT)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True)


def remove_startup():
    STARTUP.unlink(missing_ok=True)


def schtasks_args(pyw):
    return ["schtasks", "/Create", "/F", "/SC", "HOURLY", "/TN", TASK_NAME,
            "/TR", f'"{pyw}" "{CODE / "scripts" / "dashboard.py"}" --snapshot']


def schtasks_post_args(pyw):
    return ["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "15", "/TN", POST_TASK,
            "/TR", f'"{pyw}" "{CODE / "scripts" / "dashboard.py"}" --post']


def task_is_guarded(name):
    """The task exists and its action goes through ~/claude-config's guard.js (role + single-instance lock)."""
    r = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True)
    out = r.stdout if r.returncode == 0 and isinstance(r.stdout, bytes) else b""
    return b"guard.js" in out or "guard.js".encode("utf-16-le") in out


def make_ico(png, ico):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(png), "-vf", "scale=256:256", str(ico)], check=True)


def placeholder_icon(png):
    """Until my own icon is in dashboard/icon.png: green + orange pixel blocks on the dark background."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x14110F:s=256x256",
                    "-vf", "drawbox=x=48:y=40:w=96:h=176:c=0xF2711C:t=fill,drawbox=x=48:y=40:w=96:h=176:c=white:t=8,"
                    "drawbox=x=160:y=136:w=24:h=80:c=0x2F9E3A:t=fill,drawbox=x=192:y=104:w=24:h=112:c=0x2F9E3A:t=fill,"
                    "drawbox=x=224:y=72:w=24:h=144:c=0x5CC85A:t=fill", "-frames:v", "1", str(png)], check=True)


def install():
    common.require_home("install")   # home PC only
    if not ICON_PNG.exists():
        placeholder_icon(ICON_PNG)
    make_ico(ICON_PNG, ICON)
    SHORTCUT.parent.mkdir(parents=True, exist_ok=True)
    ps = shortcut_ps(SHORTCUT, pythonw(), f'"{CODE / "scripts" / "dashboard.py"}" --app', ICON, ROOT)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True)
    if not task_is_guarded(TASK_NAME):
        subprocess.run(schtasks_args(pythonw()), check=True, capture_output=True)
    if not task_is_guarded(POST_TASK):
        subprocess.run(schtasks_post_args(pythonw()), check=True, capture_output=True)
    print(f"Start-menu shortcut: {SHORTCUT}")
    print(f"Hourly stats snapshot: Task Scheduler -> '{TASK_NAME}'")
    print(f"Posting queue every 15 min: Task Scheduler -> '{POST_TASK}'")
    print("Now right-click ClipEditor in the Start menu -> Pin to Start.")


def uninstall():
    SHORTCUT.unlink(missing_ok=True)
    remove_startup()
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True)
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", POST_TASK], capture_output=True)
    print("Removed the shortcut and the scheduled tasks.")


def snapshot():
    """One refresh of every platform, no server. Always exit 0: failures are in the refresh status."""
    for platform, r in refresh.refresh_all().items():
        print(f"{platform:10} " + (f"ok, {r['posts']} posts" if r["ok"] else f"skipped: {r['error']}"))
    try:   # posts that fit exactly one video link themselves (notes/auto-link-design.md); never fails the snapshot.
        # The processor PC only: two PCs writing posts.json unattended could undo an Unlink made on the other one.
        if streams.is_processor():
            for video, platform, post_id in matching.auto_link_all():
                print(f"auto-link: {video} <- {platform} {post_id}")
    except Exception as e:
        print(f"auto-link: {e}")
    try:   # YouTube retention of young Shorts (processor PC only, like auto-link; never fails the snapshot)
        if streams.is_processor():
            import retention
            print(f"retention: {len(retention.fetch_all())} video(s)")
    except Exception as e:
        print(f"retention: {e}")
    try:   # a VOD problem never fails the hourly snapshot
        import vod   # late: it pulls in numpy and the signal code
        started = vod.check()
        if started:
            print(f"vod: started {', '.join(started)}")
    except Exception as e:
        print(f"vod: {e}")
    try:   # and for starting the fetch of picked streams (the processor PC only; resume decides itself)
        import fetch   # late, like vod
        started = fetch.resume()
        if started:
            print(f"fetch: started {', '.join(started)}")
    except Exception as e:
        print(f"fetch: {e}")
    try:   # same for the estimate check (processor PC only; it decides itself)
        import estimates
        estimates.write_note(estimates.check())
    except Exception as e:
        print(f"estimates: {e}")
    return 0


def _keep_post_lines(lines):
    """Append the posting run's lines to POST_LOG, each with the local time. A log that cannot be written never
    stops the posting."""
    if not lines:
        return
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        POST_LOG.parent.mkdir(parents=True, exist_ok=True)
        if POST_LOG.is_file() and POST_LOG.stat().st_size > POST_LOG_MAX:
            POST_LOG.replace(POST_LOG.with_name(POST_LOG.name + ".1"))
        with open(POST_LOG, "a", encoding="utf-8") as f:
            f.writelines(f"{stamp} {line}\n" for line in lines)
    except OSError:
        pass


def post():
    """The posting queue once, its lines (why a video waits or failed) kept in POST_LOG."""
    try:
        lines = postqueue.run()
    except Exception:
        _keep_post_lines(traceback.format_exc().rstrip().splitlines())
        raise
    _keep_post_lines(lines)
    for line in lines:
        print(line)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--serve", action="store_true", help="run the server (default)")
    g.add_argument("--app", action="store_true", help="start the server if needed and open the app window")
    g.add_argument("--background", action="store_true", help="the server without a window (start at login)")
    g.add_argument("--engine", action="store_true",
                   help="the server for the desktop shell: no window, never idles out, stops when stdin closes")
    g.add_argument("--snapshot", action="store_true", help="fetch all platforms once, no server")
    g.add_argument("--post", action="store_true", help="the posting queue once (scheduled every 15 min)")
    g.add_argument("--install", action="store_true", help="Start-menu shortcut + hourly task on this PC")
    g.add_argument("--uninstall", action="store_true", help="remove the shortcut and the task")
    args = ap.parse_args()
    if args.snapshot:
        return snapshot()
    if args.post:
        return post()
    if args.install:
        return install()
    if args.uninstall:
        return uninstall()
    if args.engine:
        if is_running():
            print(f"port {PORT} is already in use by a running dashboard", file=sys.stderr)
            return 1
        print(f"ClipEditor engine on {URL}", flush=True)
        serve(engine=True)
        return 0
    if args.background:
        if is_running():
            return 0
        serve()
        return 0
    if args.app and is_running():
        return open_window()
    print(f"ClipEditor dashboard on {URL}")
    serve(on_ready=open_window if args.app else None)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except common.NotHomePC as err:
        print(err, file=sys.stderr)
        sys.exit(3)
