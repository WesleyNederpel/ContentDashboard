"""jobs: one-at-a-time job queue with live output, plan checks, the dry-run-before-render lock, approve."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import jobs  # noqa: E402

PY = sys.executable
PLAN = {"name": "t", "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}], "sfx": [{"file": "sfx/ding.mp3"}]}


def wait(q, job_id, timeout=20):
    end = time.time() + timeout
    while q.get(job_id)["state"] in ("queued", "running"):
        if time.time() > end:
            raise AssertionError("job did not finish")
        time.sleep(0.05)
    return q.get(job_id)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_queue_runs_in_order(self):
        q = jobs.JobQueue()
        stamp = "import time; print(time.time()); time.sleep({}); print(time.time())"
        a = q.submit("cmd", [PY, "-c", stamp.format(0.5)])
        b = q.submit("cmd", [PY, "-c", stamp.format(0)])
        self.assertTrue(q.busy())
        ja, jb = wait(q, a), wait(q, b)
        self.assertEqual((ja["state"], jb["state"]), ("done", "done"))
        self.assertGreaterEqual(float(jb["lines"][0]), float(ja["lines"][-1]))
        self.assertFalse(q.busy())

    def test_on_done_runs_before_job_is_done(self):
        """M8: the page reloads on 'done'; the dry-run mark must already be there, or Render stays locked."""
        q, seen, ids = jobs.JobQueue(), [], []
        ids.append(q.submit("cmd", [PY, "-c", "pass"], on_done=lambda: seen.append(q.get(ids[0])["state"])))
        wait(q, ids[0])
        self.assertEqual(seen, ["running"])

    def test_on_end_runs_for_every_exit_code(self):
        """Ruling D11: on_end(job) sees every result (on_done only exit 0), before the job's state is final."""
        q, ended, done = jobs.JobQueue(), [], []

        def on_end(job):
            ended.append({**job, "state_then": q.get(job["id"])["state"]})
        ok = q.submit("preview", [PY, "-c", "print('x'); print('Preview: a-v1.mp4')"], {"plan": "p.json"},
                      on_done=lambda: done.append("ok"), on_end=on_end)
        bad = q.submit("preview", [PY, "-c", "import sys; print('Command failed (1)'); sys.exit(3)"],
                       on_done=lambda: done.append("bad"), on_end=on_end)
        gone = q.submit("preview", [str(self.dir / "no-such-program.exe")], on_end=on_end)
        boom = q.submit("cmd", [PY, "-c", "pass"], on_end=lambda job: 1 / 0)
        for j in (ok, bad, gone):
            wait(q, j)
        self.assertEqual(wait(q, boom)["state"], "done")   # a broken callback does not break the queue
        self.assertIn("(after the job: division by zero)", q.get(boom)["lines"])
        self.assertEqual(done, ["ok"])
        self.assertEqual([(e["id"], e["kind"], e["code"], e["state_then"]) for e in ended],
                         [(ok, "preview", 0, "running"), (bad, "preview", 3, "running"),
                          (gone, "preview", -1, "running")])
        self.assertEqual(ended[0]["meta"], {"plan": "p.json"})
        self.assertEqual(ended[0]["lines"], ["x", "Preview: a-v1.mp4"])
        self.assertEqual(ended[1]["lines"][-1], "Command failed (1)")
        self.assertEqual(set(ended[0]) - {"state_then"}, {"id", "kind", "meta", "code", "lines"})

    def test_job_output_utf8(self):
        q = jobs.JobQueue()
        j = wait(q, q.submit("cmd", [PY, "-c", "print('diamonds… #dead — ë'); print('a\\rb')"]))
        self.assertEqual(j["lines"], ["diamonds… #dead — ë", "a", "b"])
        bad = wait(q, q.submit("cmd", [PY, "-c", "import sys; sys.exit(3)"]))
        self.assertEqual((bad["state"], bad["code"]), ("failed", 3))

    def test_job_does_not_inherit_engine_stdin(self):
        """A job gets NUL as stdin, never the engine's stdin pipe (which the shell keeps open): an inherited pipe
        froze every job on Windows (2026-12-02). Here a job that reads stdin must see EOF at once."""
        engine = (
            "import sys, time\n"
            f"sys.path.insert(0, {str(HERE.parent / 'scripts')!r})\n"
            "import jobs\n"
            "q = jobs.JobQueue()\n"
            "i = q.submit('cmd', [sys.executable, '-c', 'import sys; print(repr(sys.stdin.read()))'])\n"
            "end = time.time() + 15\n"
            "while q.get(i)['state'] in ('queued', 'running') and time.time() < end:\n"
            "    time.sleep(0.05)\n"
            "j = q.get(i)\n"
            "print('job', j['state'], j['lines'])\n"
            "if j['state'] == 'running':\n"
            "    q.abort()\n")
        p = subprocess.Popen([PY, "-B", "-c", engine], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        try:
            out = p.stdout.read()   # stdin stays open meanwhile, as the shell keeps the engine's pipe open
        finally:
            p.stdin.close()
            p.wait(30)
        self.assertIn("job done [\"''\"]", out)

    def test_render_locked_until_dry(self):
        plan = self.dir / "p.json"
        plan.write_text(json.dumps(PLAN), encoding="utf-8")
        dry = jobs.DryRuns()
        self.assertFalse(dry.can_render(plan))
        dry.mark(plan)
        self.assertTrue(dry.can_render(plan))
        plan.write_text(json.dumps(PLAN) + " ", encoding="utf-8")
        self.assertFalse(dry.can_render(plan))

    def test_check_plan_errors(self):
        self.assertEqual(jobs.check_plan(json.dumps(PLAN)), [])
        self.assertIn("JSON", jobs.check_plan("{oops")[0])
        bad = {"segments": [{"src": "inbox/nope.mp4", "start": 3, "end": 2}], "sfx": [{"file": "sfx/nope.mp3"}]}
        errors = " | ".join(jobs.check_plan(json.dumps(bad)))
        for part in ("inbox/nope.mp4", "sfx/nope.mp3", "start"):
            self.assertIn(part, errors)
        self.assertIn("segments", jobs.check_plan("{}")[0])
        self.assertEqual(jobs.check_plan(json.dumps({"type": "announcement", "voice": [
            {"src": "sfx/pop.mp3", "start": 0, "end": 1}]})), [])

    def test_save_plan_rejects_bad_name(self):
        with self.assertRaises(ValueError):
            jobs.save_plan("../x.json", json.dumps(PLAN), plans_dir=self.dir)
        with self.assertRaises(ValueError):
            jobs.save_plan("ok.json", "{oops", plans_dir=self.dir)
        jobs.save_plan("ok.json", json.dumps(PLAN), plans_dir=self.dir)
        self.assertEqual([p["name"] for p in jobs.list_plans(self.dir)], ["ok.json"])

    def test_list_plans_skips_moments_verdict_files(self):
        jobs.save_plan("ok.json", json.dumps(PLAN), plans_dir=self.dir)
        (self.dir / "moments-2917756468.json").write_text("[]", encoding="utf-8")   # an old verdict file
        self.assertEqual([p["name"] for p in jobs.list_plans(self.dir)], ["ok.json"])

    def test_approve_recycles_and_sets_status(self):
        src = self.dir / "clip.mp4"
        src.write_bytes(b"x")
        note = self.dir / "v.md"
        note.write_text(f'---\ntype: clip-log\nsources: ["{src.as_posix()}", "inbox/gone.mp4"]\n'
                        "status: review\n---\n# v\n", encoding="utf-8")
        recycled = []
        result = jobs.approve("v", recycle=recycled.append, notes_dir=self.dir, inbox=self.dir)
        self.assertEqual(recycled, [src.resolve()])
        self.assertEqual(result["missing"], ["inbox/gone.mp4"])
        self.assertIn("status: approved", note.read_text(encoding="utf-8"))

    def test_approve_adds_to_queue(self):
        plan = json.dumps({"post": {"caption": "Quad #wesleynederpel #gtav", "game": "GTA V"}})
        (self.dir / "q.md").write_text(f'---\ntype: clip-log\nhook: "Quad *weg*"\nstatus: review\n---\n'
                                       f"### Plan\n\n```json\n{plan}\n```\n", encoding="utf-8")
        data = self.dir / "data"
        result = jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir, queue_dir=data)
        import postqueue
        e = postqueue.load(data)["entries"][0]
        self.assertEqual(result["queued"], {"slot": e["slot"], "slot_at": e["slot_at"]})
        self.assertEqual((e["name"], e["caption"], e["game"]), ("q", "Quad #wesleynederpel #gtav", "GTA V"))

    def trial_clip(self, trial):
        """Note q made from stream 777 moment c01, whose clip has the given trial; -> the queue data folder."""
        plan = json.dumps({"post": {"caption": "Quad #wesleynederpel #gta6", "game": "GTA 6"}})
        (self.dir / "q.md").write_text(f'---\ntype: clip-log\nstream: "777"\ncandidate: c01\nstatus: review\n---\n'
                                       f"### Plan\n\n```json\n{plan}\n```\n", encoding="utf-8")
        data = self.dir / "data"
        import streams
        streams.save({"vod": "777", "clips": {"c01": {"state": "preview", "trial": trial}}}, data / "streams")
        return data

    def queued_entry(self, trial):
        data = self.trial_clip(trial)
        jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir, queue_dir=data)
        import postqueue
        return postqueue.load(data)["entries"][0]

    def test_approve_promoted_not_shared_skips_instagram(self):   # Instagram's own graduation decides (2026-11-27)
        e = self.queued_entry({"state": "promoted", "id": "M1", "url": "u", "views": 900, "shared": False})
        self.assertEqual(e["instagram"], {"state": "skipped", "reason": "Instagram decides (Trial Reel)"})
        self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("queued", "queued"))

    def test_approve_promoted_shared_skips_instagram(self):
        e = self.queued_entry({"state": "promoted", "id": "M1", "url": "u", "views": 9, "shared": True})
        self.assertEqual(e["instagram"], {"state": "skipped", "reason": "Instagram shared the Trial Reel"})

    def test_approve_ended_skips_instagram(self):
        e = self.queued_entry({"state": "ended", "id": "M1", "url": "u", "views": 9})
        self.assertEqual(e["instagram"], {"state": "skipped", "reason": "Trial Reel didn't win"})
        self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("queued", "queued"))

    def test_approve_failed_trial_with_id_skips_instagram(self):
        e = self.queued_entry({"state": "failed", "id": "M1", "error": "came out as a normal Reel"})
        self.assertEqual(e["instagram"], {"state": "skipped", "reason": "posted as a normal Reel"})

    def test_approve_live_or_uploading_trial_skips_instagram(self):   # GTA: TikTok and YouTube only
        for step in ("live", "uploading"):
            e = self.queued_entry({"state": step, "id": "M1"})
            self.assertEqual(e["instagram"], {"state": "skipped", "reason": "Instagram decides (Trial Reel)"}, step)
            self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("queued", "queued"))
            (self.dir / "data" / "queue.json").unlink()
            (self.dir / "q.md").unlink()

    def test_approve_links_the_trial_reel_to_the_video(self):   # else its stats stay unlinked
        self.queued_entry({"state": "live", "id": "M1", "url": "https://instagram.com/reel/1", "version": 1})
        import statsstore
        self.assertEqual(statsstore.load_links(self.dir / "data")["q"]["instagram"],
                         {"id": "M1", "url": "https://instagram.com/reel/1", "auto": True})

    def test_approve_links_nothing_without_a_trial_id(self):   # still uploading: trials.py links it when done
        self.queued_entry({"state": "uploading"})
        import statsstore
        self.assertNotIn("q", statsstore.load_links(self.dir / "data"))

    def test_approve_before_the_trial_went_out_queues_instagram(self):   # the queue posts the Trial Reel
        e = self.queued_entry({"state": "pending"})
        self.assertEqual(e["instagram"], {"state": "queued"})
        self.assertNotIn("instagram_reel", e)

    def test_approve_announcement_posts_a_normal_reel(self):   # a promo is for my followers, not a trial
        (self.dir / "q.md").write_text('---\ntype: announcement\nstatus: review\npost_caption: "Nieuw"\n'
                                       'game: "GTA 6"\n---\n', encoding="utf-8")
        data = self.dir / "data"
        jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir, queue_dir=data)
        import postqueue
        e = postqueue.load(data)["entries"][0]
        self.assertEqual((e["instagram"], e.get("instagram_reel")), ({"state": "queued"}, True))

    def test_approve_announcement_queues_both_instagram_parts(self):   # the Reel, then a Trial Reel
        (self.dir / "q.md").write_text('---\ntype: announcement\nstatus: review\npost_caption: "Nieuw"\n'
                                       'game: "GTA 6"\n---\n', encoding="utf-8")
        data = self.dir / "data"
        jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir, queue_dir=data)
        import postqueue
        e = postqueue.load(data)["entries"][0]
        self.assertEqual((e["instagram"]["state"], e["instagram_trial"]["state"]), ("queued", "queued"))

    def test_approve_after_failed_trial_without_post_queues_instagram(self):
        data = self.trial_clip({"state": "failed", "error": "HTTP 500"})
        jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir, queue_dir=data)
        import postqueue
        self.assertEqual(postqueue.load(data)["entries"][0]["instagram"], {"state": "queued"})

    def test_approve_queue_failure_keeps_approval(self):
        (self.dir / "q.md").write_text("---\nstatus: review\n---\n", encoding="utf-8")
        import postqueue
        real = postqueue.add
        postqueue.add = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        self.addCleanup(setattr, postqueue, "add", real)
        result = jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir,
                              queue_dir=self.dir / "data")
        self.assertNotIn("queued", result)
        self.assertIn("disk full", result["queue_error"])
        self.assertIn("status: approved", (self.dir / "q.md").read_text(encoding="utf-8"))

    def test_approve_without_queue_dir_queues_nothing(self):
        (self.dir / "q.md").write_text("---\nstatus: review\n---\n", encoding="utf-8")
        result = jobs.approve("q", recycle=lambda p: None, notes_dir=self.dir, inbox=self.dir)
        self.assertNotIn("queued", result)

    def announcement(self):
        """inbox/promo/ with a used and an unused recording, one plain inbox clip, and a note naming both."""
        inbox = self.dir / "inbox"
        (inbox / "promo").mkdir(parents=True)
        for f in ("promo/rec1.mp4", "promo/extra.mp4", "other.mp4"):
            (inbox / f).write_bytes(b"x")
        (self.dir / "promo.md").write_text(
            f'---\ntype: announcement\nsources: ["{(inbox / "promo" / "rec1.mp4").as_posix()}", '
            f'"{(inbox / "other.mp4").as_posix()}"]\nstatus: review\n---\n', encoding="utf-8")
        return inbox

    def test_approve_folder_goes_as_one_item(self):
        inbox = self.announcement()
        recycled, status = [], []

        def recycle(p):
            recycled.append(p)
            status.append("status: approved" in (self.dir / "promo.md").read_text(encoding="utf-8"))
        result = jobs.approve("promo", recycle=recycle, notes_dir=self.dir, inbox=inbox, folder="inbox/promo")
        self.assertEqual(recycled, [(inbox / "other.mp4").resolve(), (inbox / "promo").resolve()])
        self.assertEqual(status, [False, True])                     # the folder goes after the note is approved
        self.assertEqual((result["folder"], result["folder_error"]), ("inbox/promo", None))
        self.assertEqual(result["recycled"], [(inbox / "other.mp4").as_posix()])

    def test_approve_folder_outside_inbox_refused(self):
        inbox = self.announcement()
        recycled = []
        for folder in ("elsewhere", "inbox/promo/sub", "inbox", "inbox/../x"):
            with self.assertRaises(ValueError, msg=folder):
                jobs.approve("promo", recycle=recycled.append, notes_dir=self.dir, inbox=inbox, folder=folder)
        self.assertEqual(recycled, [])
        self.assertIn("status: review", (self.dir / "promo.md").read_text(encoding="utf-8"))

    def test_approve_folder_locked_keeps_the_approval(self):
        inbox = self.announcement()

        def recycle(p):
            if p.is_dir():
                raise OSError("file in use")
        result = jobs.approve("promo", recycle=recycle, notes_dir=self.dir, inbox=inbox, folder="inbox/promo")
        self.assertEqual(result["folder_error"], "file in use")
        self.assertIn("status: approved", (self.dir / "promo.md").read_text(encoding="utf-8"))

    def test_approve_folder_gone_is_not_an_error(self):
        """Emptied by hand, or approved on the other PC: nothing to recycle, no "could not be emptied"."""
        inbox = self.announcement()
        for f in (inbox / "promo").iterdir():
            f.unlink()
        (inbox / "promo").rmdir()
        recycled = []
        result = jobs.approve("promo", recycle=recycled.append, notes_dir=self.dir, inbox=inbox, folder="inbox/promo")
        self.assertEqual(recycled, [(inbox / "other.mp4").resolve()])
        self.assertIsNone(result["folder_error"])
        self.assertIn("inbox/promo", result["missing"])
        self.assertIn("status: approved", (self.dir / "promo.md").read_text(encoding="utf-8"))

    def test_approve_folder_that_is_a_file_refused(self):
        inbox = self.announcement()
        recycled = []
        with self.assertRaises(ValueError):
            jobs.approve("promo", recycle=recycled.append, notes_dir=self.dir, inbox=inbox, folder="inbox/other.mp4")
        self.assertEqual(recycled, [])
        self.assertIn("status: review", (self.dir / "promo.md").read_text(encoding="utf-8"))

    def test_folder_error_is_the_short_reason(self):
        """The real recycle_bin raises CalledProcessError, whose str() is the whole PowerShell command line."""
        inbox = self.announcement()
        stderr = (b'Exception calling "DeleteDirectory" with "3" argument(s): "The process cannot access the file '
                  b'\'C:\\x\\in\r\nbox\\promo\\rec1.mp4\' because it is being used by another process."\r\n'
                  b'At line:1 char:47\r\n+ ... isualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDir ...\r\n')

        def recycle(p):
            if p.is_dir():
                raise subprocess.CalledProcessError(1, ["powershell", "-Command", "Add-Type ..."], stderr=stderr)
        result = jobs.approve("promo", recycle=recycle, notes_dir=self.dir, inbox=inbox, folder="inbox/promo")
        self.assertEqual(result["folder_error"], "The process cannot access the file 'C:\\x\\inbox\\promo\\rec1.mp4' "
                                                 "because it is being used by another process.")

    def test_recycle_reason_without_stderr(self):
        self.assertEqual(jobs.recycle_reason(subprocess.CalledProcessError(1, ["powershell"])), "PowerShell exit code 1")
        self.assertEqual(jobs.recycle_reason(OSError("file in use")), "file in use")

    def test_approve_folder_dry(self):
        inbox = self.announcement()
        recycled = []
        result = jobs.approve("promo", recycle=recycled.append, notes_dir=self.dir, inbox=inbox,
                              folder="inbox/promo", dry=True)
        self.assertEqual((recycled, result["folder"]), ([], "inbox/promo"))
        self.assertEqual(result["recycled"], [(inbox / "other.mp4").as_posix()])

    def test_approve_only_recycles_inbox_files(self):
        inbox = self.dir / "inbox"
        inbox.mkdir()
        (inbox / "clip.mp4").write_bytes(b"x")
        outside = self.dir / "output.mp4"
        outside.write_bytes(b"keep me")
        note = self.dir / "w.md"
        note.write_text(f'---\nsources: ["{(inbox / "clip.mp4").as_posix()}", "{outside.as_posix()}"]\n'
                        "status: review\n---\n", encoding="utf-8")
        recycled = []
        result = jobs.approve("w", recycle=recycled.append, notes_dir=self.dir, inbox=inbox)
        self.assertEqual(recycled, [(inbox / "clip.mp4").resolve()])
        self.assertEqual(result["kept"], [outside.as_posix()])

    def test_approve_non_utf8_note(self):
        """M11: the note is read before anything is recycled, so an odd encoding can't leave it half done."""
        (self.dir / "clip.mp4").write_bytes(b"x")
        note = self.dir / "c.md"
        note.write_bytes(f'---\nhook: "café"\nsources: ["{(self.dir / "clip.mp4").as_posix()}"]\n'
                         "status: review\n---\n".encode("cp1252"))
        recycled = []
        jobs.approve("c", recycle=recycled.append, notes_dir=self.dir, inbox=self.dir)
        self.assertEqual(len(recycled), 1)
        self.assertIn("status: approved", note.read_text(encoding="utf-8"))
        self.assertIn("café", note.read_text(encoding="utf-8"))

    def test_approve_name_must_stay_in_notes(self):
        """M2: '..%2F' in the URL becomes '../' after unquoting; never touch a note outside notes/clips."""
        notes = self.dir / "clips"
        notes.mkdir()
        outside = self.dir / "other.md"
        outside.write_text("---\nstatus: draft\n---\n", encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            jobs.approve("../other", recycle=lambda p: self.fail("recycled"), notes_dir=notes, inbox=self.dir)
        self.assertIn("status: draft", outside.read_text(encoding="utf-8"))

    def test_approve_dry_lists_what_would_happen(self):
        """M1: the Approve dialog shows the server's own list, also for sources written with backslashes."""
        inbox = self.dir / "inbox"
        inbox.mkdir()
        (inbox / "clip.mp4").write_bytes(b"x")
        note = self.dir / "d.md"
        text = f'---\nsources: ["{str(inbox / "clip.mp4").replace(chr(92), chr(92) * 2)}"]\nstatus: review\n---\n'
        note.write_text(text, encoding="utf-8")
        result = jobs.approve("d", recycle=lambda p: self.fail("recycled"), notes_dir=self.dir, inbox=inbox, dry=True)
        self.assertEqual(len(result["recycled"]), 1)
        self.assertEqual(note.read_text(encoding="utf-8"), text)

    def test_command_picks_script_by_type(self):
        plan = self.dir / "a.json"
        plan.write_text(json.dumps({"type": "announcement", "voice": []}), encoding="utf-8")
        self.assertTrue(jobs.command("dry", plan)[1].endswith("announce.py"))
        self.assertEqual(jobs.command("render", plan)[-1], "--overwrite")
        plan.write_text(json.dumps(PLAN), encoding="utf-8")
        self.assertTrue(jobs.command("dry", plan)[1].endswith("render.py"))
        self.assertTrue(jobs.command("prep")[1].endswith("prep.py"))

    def test_command_uses_console_python(self):
        # Under the dashboard sys.executable is pythonw.exe: a job started with it has no console, so every
        # uncaptured ffmpeg it runs opens its own console window. Jobs must run python.exe (hidden console).
        plan = self.dir / "a.json"
        plan.write_text(json.dumps(PLAN), encoding="utf-8")
        fake = self.dir / "pythonw.exe"
        fake.write_text("")
        (self.dir / "python.exe").write_text("")
        orig = jobs.sys.executable
        try:
            jobs.sys.executable = str(fake)
            for kind in ("prep", "dry", "preview", "render"):
                self.assertEqual(jobs.command(kind, plan)[0], str(self.dir / "python.exe"), kind)
        finally:
            jobs.sys.executable = orig

    def test_command_preview(self):
        plan = self.dir / "a.json"
        plan.write_text(json.dumps(PLAN), encoding="utf-8")
        cmd = jobs.command("preview", plan)
        self.assertTrue(cmd[1].endswith("render.py"))
        self.assertEqual(cmd[2:], [str(plan), "--preview"])
        plan.write_text(json.dumps({"type": "announcement", "voice": []}), encoding="utf-8")
        cmd = jobs.command("preview", plan)
        self.assertTrue(cmd[1].endswith("announce.py"))
        self.assertEqual(cmd[2:], [str(plan), "--preview"])

    def test_check_plan_reports_missing_music_file(self):
        text = json.dumps({**PLAN, "music": {"file": "music/nope/none.mp3"}})
        self.assertIn("music: file not found: music/nope/none.mp3", jobs.check_plan(text))
        self.assertEqual(jobs.check_plan(json.dumps({**PLAN, "music": {"file": "sfx/pop.mp3"}})), [])

    def test_sse_stream_ends_with_end_event(self):
        import http.client
        import dashboard
        httpd = dashboard.make_server(port=0, app=dashboard.App(jobs=jobs.JobQueue(), port=0))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_port
        job = httpd.app.jobs.submit("cmd", [PY, "-c", "print('één'); print('twee')"])
        def stream(headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            conn.request("GET", f"/api/jobs/{job}/stream", headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
            resp = conn.getresponse()
            self.assertEqual(resp.getheader("Content-Type"), "text/event-stream; charset=utf-8")
            text = resp.read().decode("utf-8")
            conn.close()
            return text
        text = stream()
        # M7: an EventSource that reconnects sends the last id it saw and must not get those lines again
        resumed = stream({"Last-Event-ID": "1"})
        httpd.shutdown()
        httpd.server_close()
        self.assertIn("id: 1\ndata: één\n\n", text)
        self.assertTrue(text.rstrip().endswith('data: {"state": "done", "code": 0}'), text[-80:])
        self.assertNotIn("één", resumed)
        self.assertIn("data: twee", resumed)


if __name__ == "__main__":
    unittest.main()
