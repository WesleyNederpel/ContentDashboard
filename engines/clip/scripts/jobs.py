"""Pipeline jobs for the dashboard: run prep/dry-run/render one at a time with live output, check and save
plans, lock Render until that exact plan version was dry-run, and approve a finished video."""
import codecs
import hashlib
import itertools
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from common import CLIP_NOTES, CODE, INBOX, ROOT, child_env, console_python, resolve, temp_dir

IS_WINDOWS = os.name == "nt"

PLAN_NAME = re.compile(r"^[\w.\- ]+\.json$")


def plans_dir():
    return temp_dir("plans")


def read_plan(path):
    """The plan file as a dict; {} when it is missing or not a JSON object."""
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return plan if isinstance(plan, dict) else {}


def command(kind, plan=None):
    """The subprocess for a job kind: prep (analyze inbox), dry (cut plan), render, preview (render.py or announce.py --preview)."""
    if kind == "prep":
        return [console_python(), str(CODE / "scripts" / "prep.py")]
    kind_of = read_plan(plan).get("type")
    if kind_of == "long":   # a long video has no final render: it reaches its folder only through Approve
        if kind not in ("dry", "preview"):
            raise ValueError("a long video has only dry runs and previews (Approve moves the preview)")
        return [console_python(), str(CODE / "scripts" / "longrender.py"), str(plan), f"--{kind}"]
    script = str(CODE / "scripts" / ("announce.py" if kind_of == "announcement" else "render.py"))
    flag = {"dry": "--dry", "preview": "--preview"}.get(kind, "--overwrite")
    return [console_python(), script, str(plan), flag]


class JobQueue:
    """Jobs run in submit order on one worker thread; output is kept per job and can be followed live."""

    def __init__(self):
        self.jobs, self.order = {}, []
        self.cond = threading.Condition()
        self.todo = queue.Queue()
        self.ids = itertools.count(1)
        self.proc = None        # the running job's process (abort() stops it)
        self.aborted = False
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, kind, args, meta=None, on_done=None, on_end=None):
        """on_done() runs only after exit 0; on_end(job) ({"id", "kind", "meta", "code", "lines"}) after every
        job, whatever the exit code. Both run before the job's state becomes done/failed."""
        with self.cond:
            job_id = str(next(self.ids))
            self.jobs[job_id] = {"id": job_id, "kind": kind, "state": "queued", "lines": [], "code": None,
                                 "meta": meta or {}, "started": None, "ended": None}
            self.order.append(job_id)
        self.todo.put((job_id, args, on_done, on_end))
        return job_id

    def get(self, job_id):
        with self.cond:
            j = self.jobs.get(job_id)
            return {**j, "lines": list(j["lines"])} if j else None

    def recent(self, n=20):
        with self.cond:
            return [{k: v for k, v in self.jobs[i].items() if k != "lines"} for i in self.order[-n:]]

    def busy(self):
        with self.cond:
            return any(j["state"] in ("queued", "running") for j in self.jobs.values())

    def subscribe(self, job_id, start=0):
        """Yield the job's output lines (from line `start`) as they come; returns when the job has ended."""
        sent = start
        while True:
            with self.cond:
                j = self.jobs[job_id]
                while sent == len(j["lines"]) and j["state"] in ("queued", "running"):
                    self.cond.wait(1)
                new, sent = j["lines"][sent:], len(j["lines"])
                ended = j["state"] not in ("queued", "running")
            yield from new
            if ended and sent == len(self.jobs[job_id]["lines"]):
                return

    def _add(self, job_id, line):
        with self.cond:
            self.jobs[job_id]["lines"].append(line)
            self.cond.notify_all()

    def _worker(self):
        while True:
            job_id, args, on_done, on_end = self.todo.get()
            with self.cond:
                self.jobs[job_id].update(state="running", started=time.time())
                self.cond.notify_all()
            code = self._run(job_id, args)
            if on_done and code == 0:  # before "done": the page reloads on it and must see the dry-run mark
                try:
                    on_done()
                except Exception as e:
                    self._add(job_id, f"(after the job: {e})")
            if on_end:   # also for a failed job: the preview results reach the stream state this way
                with self.cond:
                    j = self.jobs[job_id]
                    job = {"id": job_id, "kind": j["kind"], "meta": j["meta"], "code": code, "lines": list(j["lines"])}
                try:
                    on_end(job)
                except Exception as e:
                    self._add(job_id, f"(after the job: {e})")
            with self.cond:
                self.jobs[job_id].update(state="done" if code == 0 else "failed", code=code, ended=time.time())
                self.cond.notify_all()

    def abort(self):
        """Stop for good (the engine shuts down): kill the running job's whole process tree (render.py runs
        ffmpeg) and fail every queued one. A job whose process is not stored yet sees the flag in _run."""
        with self.cond:
            self.aborted = True
            proc = self.proc
        if proc is not None:
            self._kill(proc)

    @staticmethod
    def _kill(proc):
        """taskkill /T /F on Windows (the python wrapper and its ffmpeg), proc.kill() elsewhere or when that fails."""
        if proc.poll() is not None:
            return
        if IS_WINDOWS:
            try:
                done = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False,
                                      capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if done.returncode in (0, 128):   # 128: the process is already gone
                    return
            except OSError:
                pass
        try:
            proc.kill()
        except OSError:
            pass

    def join(self, timeout=5):
        """Wait until no job is queued or running (after abort(): until every on_end has run). False on timeout."""
        end = time.time() + timeout
        with self.cond:
            while any(j["state"] in ("queued", "running") for j in self.jobs.values()):
                left = end - time.time()
                if left <= 0:
                    return False
                self.cond.wait(min(left, 0.2))
        return True

    def _run(self, job_id, args):
        if self.aborted:
            self._add(job_id, "aborted: the engine is stopping")
            return -1
        env = child_env(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        try:
            # stdin NUL: an inherited engine stdin pipe froze every job at startup on Windows (2026-12-02)
            proc = subprocess.Popen(args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            self._add(job_id, f"could not start: {e}")
            return -1
        with self.cond:
            self.proc = proc
            aborted = self.aborted
        try:
            if aborted:   # abort() ran between Popen and the line above: it saw no process
                self._kill(proc)
            return self._pump(job_id, proc)
        finally:
            with self.cond:
                self.proc = None

    def _pump(self, job_id, proc):
        decoder, buf = codecs.getincrementaldecoder("utf-8")("replace"), ""
        while True:
            chunk = proc.stdout.read1(4096)
            buf += decoder.decode(chunk, final=not chunk)
            parts = re.split(r"\r\n|\r|\n", buf)
            buf = parts.pop()  # unfinished line
            for line in parts:
                if line:
                    self._add(job_id, line)
            if not chunk:
                break
        if buf:
            self._add(job_id, buf)
        proc.stdout.close()
        return proc.wait()


def plan_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DryRuns:
    """Which plan versions have had a successful dry-run (in memory: a restart asks for a new dry-run)."""

    def __init__(self):
        self.done = {}

    def mark(self, path, digest=None):
        self.done[str(Path(path).resolve())] = digest or plan_hash(path)

    def can_render(self, path):
        try:
            return self.done.get(str(Path(path).resolve())) == plan_hash(path)
        except OSError:
            return False


def check_plan(text):
    """Problems that would make a dry-run or render fail; [] when the plan looks usable."""
    try:
        plan = json.loads(text)
    except ValueError as e:
        return [f"invalid JSON: {e}"]
    if not isinstance(plan, dict):
        return ["invalid JSON: the plan must be an object"]
    if plan.get("type") == "long":   # VOD times and cards, no src files: its own check
        import longform
        return longform.validate(plan)
    key = "voice" if plan.get("type") == "announcement" else "segments"
    parts = plan.get(key)
    if not isinstance(parts, list) or not parts:
        return [f"'{key}' is missing or empty"]
    errors = []

    def need(f, where):
        if f and not resolve(f).exists():
            errors.append(f"{where}: file not found: {f}")

    for i, s in enumerate(parts, 1):
        need(s.get("src"), f"{key} {i}")
        try:
            if float(s["start"]) >= float(s["end"]):
                errors.append(f"{key} {i}: start {s['start']} is not before end {s['end']}")
        except (KeyError, TypeError, ValueError):
            errors.append(f"{key} {i}: start/end missing or not a number")
        for e in s.get("sfx", []):
            need(e.get("file"), f"{key} {i} sfx")
    if isinstance(plan.get("music"), dict):
        need(plan["music"].get("file"), "music")
    for name in ("sfx", "logos", "overlays"):
        for i, e in enumerate(plan.get(name) or [], 1):
            need(e.get("file"), f"{name} {i}")
    for name in ("cutaways", "tail"):
        for i, e in enumerate(plan.get(name) or [], 1):
            need(e.get("src"), f"{name} {i}")
    return errors


def list_plans(plans=None, dry=None):
    plans = Path(plans or plans_dir())
    out = []
    for p in sorted(plans.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if p.name.startswith("moments-"):   # Claude's verdict list of a stream, not an edit plan
            continue
        out.append({"name": p.name, "path": str(p), "modified": p.stat().st_mtime,
                    "can_render": bool(dry and dry.can_render(p))})
    return out


def save_plan(name, text, plans_dir=None):
    if not PLAN_NAME.match(name or "") or ".." in name:
        raise ValueError(f"bad plan name: {name!r}")
    errors = check_plan(text)
    if errors:
        raise ValueError("; ".join(errors))
    folder = Path(plans_dir or temp_dir("plans"))
    tmp = folder / (name + ".tmp")   # the dashboard may list or dry-run the plan while it is being written
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, folder / name)
    return folder / name


def recycle_bin(path):
    """Move a file or folder to the Windows Recycle Bin (never a hard delete)."""
    kind = "DeleteDirectory" if Path(path).is_dir() else "DeleteFile"
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; "
          f"[Microsoft.VisualBasic.FileIO.FileSystem]::{kind}($env:CLIP_RECYCLE, 'OnlyErrorDialogs', 'SendToRecycleBin')")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True,
                   env={**os.environ, "CLIP_RECYCLE": str(path)}, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def recycle_reason(e):
    """A short why for a failed recycle: recycle_bin's CalledProcessError str() is the whole PowerShell command
    line, so take the .NET message out of PowerShell's error text (wrapped at the console width) instead."""
    if not isinstance(e, subprocess.CalledProcessError):
        return str(e) or type(e).__name__
    err = e.stderr or b""
    text = err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err)
    text = re.split(r"\r?\nAt line:", text)[0].replace("\r", "").replace("\n", "")
    m = re.search(r'argument\(s\): "(.*)"\s*$', text, re.S)
    return (m.group(1) if m else text.strip()) or f"PowerShell exit code {e.returncode}"


CLOSED = ("done", "rejected", "trial ended")   # fetch.HANDLED: a Review item approved or rejected


def _plan_closed(plan, file, notes_dir, streams_dir, review_dir):
    """True when the plan's video is approved (its log note says status: approved) or its Review item (stream clip
    or inbox entry) is approved or rejected."""
    import inboxreview
    import streams
    import variants
    base = variants.base_name(file)
    for name in {base, str(plan.get("name") or "")} - {""}:
        note = Path(notes_dir) / f"{name}.md"
        try:
            if note.parent == Path(notes_dir) and re.search(r"^status: approved\s*$",
                                                            note.read_text(encoding="utf-8", errors="replace"), re.M):
                return True
        except OSError:
            pass
    if plan.get("stream") and plan.get("candidate"):
        clip = ((streams.load(str(plan["stream"]), Path(streams_dir)) or {}).get("clips") or {}).get(
            str(plan["candidate"]))
        if isinstance(clip, dict) and clip.get("state") in CLOSED:
            return True
    entry = inboxreview.get(base, Path(review_dir))
    return bool(entry and entry.get("state") in CLOSED)


def plans_using(path, plans_dir, notes_dir, streams_dir, review_dir, skip=()):
    """The open plans in plans_dir whose segments use the file path, by base name (an A/B pair counts once), sorted.
    skip: plan file names to ignore (the item being approved or rejected); moments-* and draft-* files never count.
    Open = not approved and its Review item
    not approved or rejected (_plan_closed). Unreadable plans are skipped. Approve keeps such a source in inbox/
    (2026-11-29: approving one video recycled two clips another plan still used)."""
    import variants
    target = Path(path).resolve()
    users = set()
    try:
        files = sorted(Path(plans_dir).glob("*.json"))
    except OSError:
        return []
    for p in files:
        if p.name in skip or p.name.startswith(("moments-", "draft-")):   # verdicts; prep.py's unreviewed starters
            continue
        try:
            plan = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(plan, dict) or not isinstance(plan.get("segments"), list):
            continue
        srcs = {resolve(s["src"]).resolve() for s in plan["segments"]
                if isinstance(s, dict) and isinstance(s.get("src"), str) and s["src"]}
        if target in srcs and not _plan_closed(plan, p.name, notes_dir, streams_dir, review_dir):
            users.add(variants.base_name(p.name))
    return sorted(users)


def _approve_folder(folder, inbox):
    """The announcement folder as an absolute path; ValueError unless it is a direct child of inbox/ that is not
    a file (a folder already gone is fine: approve skips it)."""
    p = Path(folder)
    p = (p if p.is_absolute() else inbox.parent / p).resolve()
    if p.parent != inbox or (p.exists() and not p.is_dir()):
        raise ValueError(f"{folder} is not a folder directly in inbox/")
    return p


def approve(note_name, recycle=recycle_bin, notes_dir=CLIP_NOTES, inbox=INBOX, dry=False, folder=None,
            queue_dir=None, in_use=None):
    """The approval clean-up: source clips to the Recycle Bin, the log note to status: approved.
    Only files inside inbox/ are ever recycled; a source anywhere else (e.g. an output video) is kept.
    in_use(path) -> the open plans that still use that inbox file (plans_using): such a file stays and is listed in
    in_use [{"src", "plans"}] (the key only when there is one); the last plan using it recycles it on its Approve.
    folder (an announcement's inbox/<name>/): its sources are not recycled one by one; once the note is approved
    the whole folder goes to the Recycle Bin as one item. A failure there leaves the folder and the approval
    stands (folder_error says why). A folder already gone (emptied by hand, approved on the other PC) is listed in
    missing.
    dry: change nothing, just say what would happen (the Approve dialog shows this list).
    queue_dir (the data folder): once approved, the video joins the posting queue (postqueue.add) with the plan's
    post block; best effort: queued {slot, slot_at}, or queue_error and the approval stands. None: no queueing."""
    import dashdata
    inbox = Path(inbox).resolve()
    whole = _approve_folder(folder, inbox) if folder else None   # before anything changes
    note = (Path(notes_dir) / f"{note_name}.md").resolve()
    if note.parent != Path(notes_dir).resolve() or not note.exists():
        raise FileNotFoundError(f"no log note {note_name}")
    text, _ = dashdata.read_text(note)  # before recycling anything: a note we can't read must stop here
    recycled, missing, kept, used = [], [], [], []
    for src in dashdata.parse_note(note)["sources"]:
        p = resolve(src).resolve()
        if not p.exists():
            missing.append(src)
        elif inbox not in p.parents:
            kept.append(src)
        elif whole and whole in p.parents:
            continue   # goes with its folder
        elif in_use and (users := in_use(p)):
            used.append({"src": src, "plans": list(users)})
        else:
            if not dry:
                recycle(p)
            recycled.append(src)
    if whole and not whole.exists():
        missing.append(folder)
        whole = None
    result = {"recycled": recycled, "missing": missing, "kept": kept}
    if used:
        result["in_use"] = used
    if folder:
        result.update(folder=folder, folder_error=None)
    if dry:
        return result
    if re.search(r"^status: .*$", text, re.M):
        text = re.sub(r"^status: .*$", "status: approved", text, count=1, flags=re.M)
    else:
        text = re.sub(r"\n---\n", "\nstatus: approved\n---\n", text, count=1)
    note.write_text(text, encoding="utf-8")
    if whole:
        try:
            recycle(whole)
        except Exception as e:   # noqa: BLE001 - a file in use: the folder stays, the approval stands
            result["folder_error"] = recycle_reason(e)
    if queue_dir is not None:
        result.update(queue_video(note, queue_dir))
    return result


def _stream_trial(v, data_dir):
    """The note's stream clip's `trial` dict, or None."""
    import streams
    if not v.get("stream") or not v.get("candidate"):
        return None
    state = streams.load(v["stream"], Path(data_dir) / "streams") or {}
    clip = (state.get("clips") or {}).get(v["candidate"])
    trial = clip.get("trial") if isinstance(clip, dict) else None
    return trial if isinstance(trial, dict) else None


def _trial_instagram(v, data_dir):
    """The `instagram_skip` reason for the note's stream clip, or None (Instagram gets a normal post). A clip that
    went out as a Trial Reel never gets a second Instagram post (2026-11-27: Instagram's own graduation decides):
    live or uploading -> Instagram decides; promoted and shared -> Instagram did it itself; promoted, not shared -> Instagram decides; ended -> it did not
    win; failed with an id -> it came out as a normal Reel. No trial, or failed without an id -> None."""
    trial = _stream_trial(v, data_dir)
    if trial is None:
        return None
    step = trial.get("state")
    if step in ("live", "uploading"):   # out (or going out) as a Trial Reel: TikTok and YouTube only
        return "Instagram decides (Trial Reel)"
    if step == "promoted":   # older clips, from the 72 h judging
        return "Instagram shared the Trial Reel" if trial.get("shared") is True else "Instagram decides (Trial Reel)"
    if step == "ended":
        return "Trial Reel didn't win"
    if step == "failed" and trial.get("id"):
        return "posted as a normal Reel"
    return None


def queue_video(note, data_dir):
    """Add an approved video to the posting queue: {"queued": {...}} or {"queue_error": "..."}; never raises.
    A stream clip's Trial Reel outcome decides Instagram (_trial_instagram). An announcement's Instagram is a
    normal Reel (for my followers); every other video's Instagram goes out as a Trial Reel (2026-11-27). A stream
    clip's Trial Reel (posted while it was in Review) is linked to the video for the stats (link_error if not)."""
    import dashdata
    import postqueue
    try:
        v = dashdata.parse_note(note)
        skip = _trial_instagram(v, data_dir)
        e = postqueue.add(v["name"], dashdata.note_post(v), data_dir=Path(data_dir), hook=v["hook"],
                          instagram_skip=skip, instagram_reel=v["type"] == "announcement")
        result = {"queued": {"slot": e["slot"], "slot_at": e["slot_at"]}}
    except Exception as e:   # noqa: BLE001 - a broken queue file must not undo the approval
        return {"queue_error": f"not queued: {e}"}
    try:   # the Trial Reel that went out while the clip was in Review is this video's Instagram post (its stats)
        trial = _stream_trial(v, data_dir)
        if trial and trial.get("id"):
            import statsstore
            statsstore.link(v["name"], "instagram", str(trial["id"]), str(trial.get("url") or ""), Path(data_dir),
                            auto=True)
    except Exception as e:   # noqa: BLE001 - a locked posts.json must not undo the approval
        result["link_error"] = f"Trial Reel not linked: {e}"
    return result
