"""fetch: download the picked spans of a VOD (fake yt-dlp, fake ffprobe, temp dirs only)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import common  # noqa: E402
import fetch  # noqa: E402
import streams  # noqa: E402
import vod as vodlib  # noqa: E402

PC = "TESTPC"


def cp(args, code=0, stderr=""):
    return subprocess.CompletedProcess(args, code, stdout="", stderr=stderr)


class FakeRun:
    """yt-dlp stand-in: writes the -o file (its text is the duration ffprobe will report), or fails per cid."""

    def __init__(self, fail=None, short=()):
        self.fail = dict(fail or {})   # cid -> stderr text (exit 1)
        self.short = set(short)
        self.calls = []
        self.on_call = None

    def __call__(self, cmd, **kw):
        self.calls.append(list(cmd))
        dest = Path(cmd[cmd.index("-o") + 1])
        cid = dest.stem
        if self.on_call:
            self.on_call(cid)
        if cid in self.fail:
            dest.with_suffix(".mp4.part").write_text("partial", encoding="utf-8")
            return cp(cmd, 1, "noise\n" + self.fail[cid])
        a, b = cmd[cmd.index("--download-sections") + 1][1:].split("-")
        length = float(b) - float(a)
        dest.write_text(str(length - 30 if cid in self.short else length), encoding="utf-8")
        return cp(cmd)


def fake_probe(path):
    try:
        return {"duration": float(Path(path).read_text(encoding="utf-8"))}
    except ValueError:
        raise SystemExit("Command failed (1)")


def cand(cid, start, end):
    return {"id": cid, "start": float(start), "end": float(end), "peaks": [], "score": 1.0, "signals": {},
            "text": "", "silences": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data, self.notes, self.inbox = self.dir / "data", self.dir / "notes", self.dir / "inbox"
        self.data.mkdir()
        for p in (mock.patch.object(common, "TEMP", self.dir / "temp"),
                  mock.patch.object(fetch, "probe", fake_probe),
                  mock.patch.object(fetch, "labels", return_value=[]),   # D2's tests label for real
                  mock.patch.object(fetch, "strips", return_value=[]),
                  mock.patch.object(fetch, "facecam_box", return_value=None),
                  mock.patch.dict(os.environ, {"COMPUTERNAME": PC})):
            p.start()
            self.addCleanup(p.stop)
        self.state = {"vod": "2001", "title": "T", "date": "2026-11-02", "created_at": "2026-11-02T19:00:00Z",
                      "duration": 7200, "url": "https://www.twitch.tv/videos/2001", "status": "picked",
                      "warnings": [], "processor": PC, "curve": [], "mode": "pick",
                      "candidates": [cand("c01", 660, 760), cand("c02", 3000, 3100), cand("c03", 5000, 5040),
                                     cand("c04", 6000, 6100)],
                      "picks": {"c01": "picked", "c02": "picked", "c03": "picked", "c04": "skipped"}}
        streams.save(self.state, self.data)
        self.run = FakeRun()

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, run=None, vod="2001"):
        return fetch.fetch(vod, run=run or self.run, data_dir=self.data, notes_dir=self.notes, inbox=self.inbox)

    def work(self):
        return streams.work_dir("2001")

    def saved(self):
        return streams.load("2001", self.data)


class Command(unittest.TestCase):
    def test_span_command(self):
        cmd = fetch.span_command("2001", 660, 760, Path("x/c01.mp4"), duration=7200)
        self.assertEqual(cmd, [sys.executable, "-m", "yt_dlp", "-f", "best[height<=1080]/best",
                               "--ffmpeg-location", str(fetch.FFMPEG), "--download-sections", "*657.000-763.000", "--force-keyframes-at-cuts",
                               "-o", str(Path("x/c01.mp4")), "https://www.twitch.tv/videos/2001"])
        self.assertIn("*0.000-13.500", fetch.span_command("2001", 2, 10.5, "d.mp4"))   # start clamped at 0
        self.assertIn("*7097.000-7200.000", fetch.span_command("2001", 7100, 7199, "d.mp4", duration=7200))
        self.assertIn("*7097.000-7202.000", fetch.span_command("2001", 7100, 7199, "d.mp4"))   # duration unknown

    def test_section_command_has_no_margin(self):
        cmd = fetch.section_command("4001", 5000.5, 5048.9, Path("x/a-b.mp4"))
        self.assertIn("*5000.500-5048.900", cmd)
        self.assertEqual(cmd[-1], "https://www.twitch.tv/videos/4001")
        self.assertEqual(cmd[cmd.index("-o") + 1], str(Path("x/a-b.mp4")))

    def test_span_command_is_section_command_of_span(self):
        self.assertEqual(fetch.span_command("2001", 660, 760, "d.mp4", duration=7200),
                         fetch.section_command("2001", 657, 763, "d.mp4"))


class Fetch(Base):
    def test_fetch_writes_clip_state(self):
        state = self.go()
        self.assertEqual(state["status"], "editing")
        self.assertEqual(sorted(state["clips"]), ["c01", "c02", "c03"])   # c04 was skipped
        self.assertEqual(state["clips"]["c01"], {"inbox": "inbox/2026-11-02-2001-c01.mp4", "offset": 657.0,
                                                 "state": "fetched", "silences": [], "strips": []})
        self.assertTrue((self.inbox / "2026-11-02-2001-c01.mp4").is_file())
        self.assertEqual(self.saved(), state)
        self.assertIn("## Clips", (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8"))
        self.assertFalse((self.work() / vodlib.LOCK).exists())
        self.assertEqual(self.saved()["processor"], PC)

    def test_one_failure_marks_retry_others_continue(self):
        run = FakeRun(fail={"c02": "ERROR: Unable to download: connection reset"})
        state = self.go(run)
        self.assertEqual(state["clips"]["c02"],
                         {"state": "retry", "reason": "ERROR: Unable to download: connection reset"})
        self.assertEqual(state["clips"]["c01"]["state"], "fetched")
        self.assertEqual(state["clips"]["c03"]["state"], "fetched")
        self.assertEqual(len(run.calls), 3)
        self.assertEqual(state["status"], "editing")
        self.assertFalse((self.inbox / "2026-11-02-2001-c02.mp4").exists())

    def test_short_download_is_a_failure(self):
        state = self.go(FakeRun(short={"c03"}))
        self.assertEqual(state["clips"]["c03"]["state"], "retry")
        self.assertIn("too short", state["clips"]["c03"]["reason"])

    def test_vod_gone_marks_the_rest_retry(self):
        run = FakeRun(fail={"c02": "ERROR: HTTP Error 404: Not Found"})
        state = self.go(run)
        self.assertEqual(state["clips"]["c01"]["state"], "fetched")
        for cid in ("c02", "c03"):
            self.assertEqual(state["clips"][cid], {"state": "retry", "reason": "VOD gone"})
        self.assertEqual(len(run.calls), 2)   # no download after the VOD turned out to be gone
        self.assertEqual(state["status"], "editing")

    def test_none_fetched_fails(self):
        state = self.go(FakeRun(fail={c: "ERROR: disk full" for c in ("c01", "c02", "c03")}))
        self.assertEqual(state["status"], "failed: fetch: ERROR: disk full")
        self.assertEqual(self.saved()["status"], state["status"])

    def test_none_fetched_vod_gone_is_skipped(self):
        state = self.go(FakeRun(fail={"c01": "ERROR: Video does not exist"}))
        self.assertEqual(state["status"], "skipped: VOD gone")
        self.assertEqual([c["reason"] for c in state["clips"].values()], ["VOD gone"] * 3)

    def test_retry_failure_keeps_previews(self):
        self.state.update(status="previews", clips={
            "c01": {"state": "preview", "inbox": "inbox/2026-11-02-2001-c01.mp4", "offset": 657.0},
            "c02": {"state": "retry", "reason": "x"}})
        streams.save(self.state, self.data)
        run = FakeRun(fail={"c02": "ERROR: network", "c03": "ERROR: network"})
        state = self.go(run)
        self.assertEqual(state["status"], "previews")   # a clip is past retry: the stream keeps its status
        self.assertEqual(state["clips"]["c01"]["state"], "preview")   # not fetched again
        self.assertEqual(len(run.calls), 2)
        self.assertEqual(state["clips"]["c02"]["state"], "retry")

    def test_fetch_keeps_clip_changes_made_meanwhile(self):
        def meanwhile(cid):
            if cid == "c03":   # the dashboard approves/feeds back c01 while c03 downloads
                s = self.saved()
                s["clips"]["c01"].update(state="feedback", feedback="shorter")
                s["note"] = "dashboard"
                streams.save(s, self.data)
        self.run.on_call = meanwhile
        state = self.go()
        self.assertEqual(state["clips"]["c01"]["state"], "feedback")
        self.assertEqual(state["clips"]["c01"]["feedback"], "shorter")
        self.assertEqual(state["clips"]["c03"]["state"], "fetched")
        self.assertEqual(self.saved()["note"], "dashboard")
        self.assertEqual(self.saved()["status"], "editing")

    def test_reject_during_download_wins(self):
        """Ruling D17: a clip rejected (or approved) in the dashboard while its span downloads keeps that state; the
        fetch drops its own result and the fragment it just wrote."""
        def meanwhile(cid):
            if cid == "c02":   # I press Reject on c02 while it downloads
                s = self.saved()
                s.setdefault("clips", {})["c02"] = {"state": "rejected", "reject_reason": "dull"}
                streams.save(s, self.data)
        self.run.on_call = meanwhile
        state = self.go()
        self.assertEqual(state["clips"]["c02"], {"state": "rejected", "reject_reason": "dull"})
        self.assertEqual(self.saved()["clips"]["c02"], {"state": "rejected", "reject_reason": "dull"})
        self.assertFalse((self.inbox / "2026-11-02-2001-c02.mp4").exists())
        self.assertEqual((state["clips"]["c01"]["state"], state["clips"]["c03"]["state"]), ("fetched", "fetched"))
        self.assertEqual(state["status"], "editing")

    def test_all_clips_handled_during_fetch_ends_done(self):
        self.state["picks"] = {"c01": "skipped", "c02": "picked", "c03": "skipped", "c04": "skipped"}
        self.state["clips"] = {"c02": {"state": "retry", "reason": "HTTP Error 503"}}
        streams.save(self.state, self.data)

        def meanwhile(cid):
            s = self.saved()
            s["clips"][cid] = {"state": "rejected", "reject_reason": ""}
            streams.save(s, self.data)
        self.run.on_call = meanwhile
        state = self.go()
        self.assertEqual((state["status"], state["clips"]["c02"]["state"]), ("done", "rejected"))
        self.assertEqual(list(self.inbox.glob("*.mp4")), [])

    def test_resume_skips_existing(self):
        self.go()
        run = FakeRun()
        self.go(run)
        self.assertEqual(run.calls, [])
        # a fetched clip whose inbox file is gone is fetched again; one in another state is left alone
        (self.inbox / "2026-11-02-2001-c02.mp4").unlink()
        s = self.saved()
        s["clips"]["c03"]["state"] = "rendering"
        (self.inbox / "2026-11-02-2001-c03.mp4").unlink()
        streams.save(s, self.data)
        run = FakeRun()
        state = self.go(run)
        self.assertEqual(len(run.calls), 1)
        self.assertTrue((self.inbox / "2026-11-02-2001-c02.mp4").is_file())
        self.assertEqual(state["clips"]["c03"]["state"], "rendering")

    def test_partial_download_never_reaches_inbox(self):
        (self.work() / "fetch").mkdir(parents=True)
        (self.work() / "fetch" / "c01.mp4").write_text("leftover", encoding="utf-8")
        (self.work() / "fetch" / "c01.mp4.part").write_text("leftover", encoding="utf-8")
        run = FakeRun(fail={"c01": "ERROR: killed"})
        self.go(run)
        self.assertFalse((self.inbox / "2026-11-02-2001-c01.mp4").exists())
        self.assertFalse((self.work() / "fetch" / "c01.mp4").exists() and
                         (self.work() / "fetch" / "c01.mp4").read_text() == "leftover")
        # exit 0 but the file is unreadable (probe exits): a failed download too
        self.go(FakeRun())
        (self.inbox / "2026-11-02-2001-c01.mp4").unlink()

        def garbage(cmd, **kw):
            Path(cmd[cmd.index("-o") + 1]).write_text("not a number", encoding="utf-8")
            return cp(cmd)
        s = self.saved()
        s["clips"].pop("c01")
        streams.save(s, self.data)
        state = self.go(garbage)
        self.assertEqual(state["clips"]["c01"]["state"], "retry")
        self.assertFalse((self.inbox / "2026-11-02-2001-c01.mp4").exists())

    def test_fetch_refuses_other_pc(self):
        self.state["processor"] = "OTHERPC"
        streams.save(self.state, self.data)
        with self.assertRaises(fetch.FetchError) as cm:
            self.go()
        self.assertIn("OTHERPC", str(cm.exception))
        self.assertEqual(self.run.calls, [])
        self.assertEqual(self.saved()["status"], "picked")
        self.assertFalse((self.work() / vodlib.LOCK).exists())

    def test_fetch_busy_leaves_state_alone(self):
        lock = self.work() / vodlib.LOCK
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        vodlib._write_lock(lock, proc.pid)
        state = self.go()
        self.assertEqual(state["status"], "picked")
        self.assertEqual(self.run.calls, [])
        self.assertTrue(lock.exists())   # never another run's lock


class Resume(Base):
    def test_resume_starts_picked_and_stopped(self):
        def add(vod, status, **over):
            s = {**self.state, "vod": vod, "status": status, **over}
            streams.save(s, self.data)

        add("2002", "fetching")                       # stopped half-way: started
        add("2003", "fetching")                       # a live run here: not started
        add("2004", "editing")
        add("2005", "candidates")
        add("2006", "picked", processor="OTHERPC")    # another PC's
        add("2007", "picked", processor="")           # none recorded: here
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        vodlib._write_lock(streams.work_dir("2003") / vodlib.LOCK, proc.pid)
        started = []
        got = fetch.resume(self.data, start=lambda v: started.append(v) or True)
        self.assertEqual(sorted(got), ["2001", "2002", "2007"])
        self.assertEqual(sorted(started), ["2001", "2002", "2007"])
        # a start that does not happen (lock taken) is not reported
        self.assertEqual(fetch.resume(self.data, start=lambda v: False), [])

    def test_launch_fetch_uses_the_run_lock(self):
        popens = []

        def popen(args, **kw):
            popens.append(list(args))
            return mock.Mock(pid=os.getpid())

        self.assertTrue(fetch.launch_fetch("2001", popen=popen))
        self.assertEqual(popens[0][1:], [str(common.ROOT / "scripts" / "fetch.py"), "run", "2001"])
        self.assertFalse(fetch.launch_fetch("2001", popen=popen))   # the lock is held
        self.assertTrue(fetch.may_fetch({}) and fetch.may_fetch({"processor": PC.lower()}))
        self.assertFalse(fetch.may_fetch({"processor": "OTHERPC"}))


class Widen(Base):
    """Refetch a clip with a wider span (my feedback 2026-11-10: the setup started before the fetched clip).
    The clip keeps its versions and feedback; only the fetch-owned fields change."""

    HISTORY = {"versions": [{"v": 1, "file": "x-v1.mp4"}], "feedback": [{"version": 1, "text": "earlier"}],
               "plan": "x.json", "sound_tip": "tip"}

    def setUp(self):
        super().setUp()
        self.state.update(status="previews", clips={
            "c01": {"state": "feedback", "inbox": "inbox/2026-11-02-2001-c01.mp4", "offset": 657.0,
                    "silences": [[1, 2]], "strips": ["s.png"], **self.HISTORY},
            "c02": {"state": "preview", "inbox": "inbox/2026-11-02-2001-c02.mp4", "offset": 2997.0},
            "c03": {"state": "rejected", "reject_reason": "dull"}})
        streams.save(self.state, self.data)
        self.inbox.mkdir()
        for cid in ("c01", "c02"):
            (self.inbox / f"2026-11-02-2001-{cid}.mp4").write_text("old", encoding="utf-8")

    def widen(self, cid="c01", **kw):
        return fetch.widen("2001", cid, data_dir=self.data, notes_dir=self.notes, **kw)

    def test_widen_moves_the_span_and_keeps_the_history(self):
        state = self.widen(before=20)
        c01 = next(c for c in state["candidates"] if c["id"] == "c01")
        self.assertEqual((c01["start"], c01["end"]), (640.0, 760.0))
        clip = state["clips"]["c01"]
        self.assertEqual(clip["state"], "refetch")
        self.assertEqual({k: clip[k] for k in self.HISTORY}, self.HISTORY)
        self.assertEqual(self.saved(), state)
        self.assertEqual(state["status"], "previews")

    def test_widen_clamps_to_the_vod(self):
        state = self.widen(before=1000, after=10000)
        c01 = next(c for c in state["candidates"] if c["id"] == "c01")
        self.assertEqual((c01["start"], c01["end"]), (0.0, 7200.0))

    def test_widen_refuses(self):
        for cid in ("c03", "c04", "c09"):   # rejected, never fetched, unknown
            with self.assertRaises(fetch.FetchError):
                self.widen(cid, before=20)
        with self.assertRaises(fetch.FetchError):
            self.widen(before=0, after=0)   # nothing to widen
        self.assertEqual(self.saved()["clips"]["c01"]["state"], "feedback")

    def test_fetch_downloads_the_wider_span_and_keeps_the_history(self):
        self.widen(before=20)
        state = self.go()
        self.assertEqual(len(self.run.calls), 1)   # only c01: c02 is in the inbox, c03 rejected
        self.assertIn("*637.000-763.000", self.run.calls[0])
        clip = state["clips"]["c01"]
        self.assertEqual((clip["state"], clip["offset"], clip["silences"], clip["strips"]),
                         ("fetched", 637.0, [], []))
        self.assertEqual({k: clip[k] for k in self.HISTORY}, self.HISTORY)
        self.assertEqual((self.inbox / "2026-11-02-2001-c01.mp4").read_text(encoding="utf-8"), "126.0")
        self.assertEqual(state["status"], "previews")

    def test_failed_refetch_keeps_the_history(self):
        self.widen(before=20)
        state = self.go(FakeRun(fail={"c01": "ERROR: network"}))
        clip = state["clips"]["c01"]
        self.assertEqual(clip["state"], "retry")
        self.assertEqual({k: clip[k] for k in self.HISTORY}, self.HISTORY)
        run = FakeRun()
        state = self.go(run)   # Retry: fetched now, history still there, the old reason gone
        self.assertEqual(state["clips"]["c01"]["state"], "fetched")
        self.assertNotIn("reason", state["clips"]["c01"])
        self.assertEqual(state["clips"]["c01"]["versions"], self.HISTORY["versions"])


BOX = [0, 0, 160, 240]
PROFILE = {"source_size": [320, 240], "facecam": BOX, "gameplay": [160, 0, 160, 240]}


def make_video(path):
    """12 s, 320x240: black, a white square moving in the left half from 6 s; audio silent 3-5 s and from 8 s."""
    subprocess.run([
        common.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=12",
        "-f", "lavfi", "-i", "color=c=white:s=100x100:r=25:d=12",
        "-f", "lavfi", "-i", "sine=f=440:d=12",
        "-filter_complex",
        "[0][1]overlay=x='if(gte(t,6),mod((t-6)*120,60),0)':y=70:eval=frame[v];"
        "[2]volume=0:enable='between(t,3,5)+gte(t,8)'[a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "12",
        str(path)], check=True)


class Labelling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.video = Path(cls.tmp.name) / "c01.mp4"
        make_video(cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def silences(self, found):
        import prep
        return mock.patch.object(prep, "silences", return_value=found)

    def test_motion_still_vs_moving(self):
        self.assertLess(fetch.motion(self.video, 0, 5, BOX), 1.0)
        self.assertGreaterEqual(fetch.motion(self.video, 7, 11, BOX), fetch.MOTION_MIN)

    def test_label_kinds(self):
        self.assertEqual(fetch.label(fetch.MOTION_MIN, 0, 0), "moving")
        self.assertEqual(fetch.label(3.9, 0, 0), "dead")
        self.assertEqual(fetch.label(None, 3.0, 2.0), "chat")      # exactly 1.5 x the baseline
        self.assertEqual(fetch.label(1.0, 2.9, 2.0), "dead")
        self.assertEqual(fetch.label(1.0, 5.0, 0), "dead")         # no chat baseline
        self.assertEqual(fetch.label(9.0, 5.0, 2.0), "moving")     # motion wins over chat

    def test_chat_window_shifted_by_delay(self):
        late = [(100 + 3 + 7 + i * 0.5, "x") for i in range(1, 5)]   # inside the shifted window of 3-5 s
        early = [(100 + 3 + i * 0.5, "x") for i in range(1, 5)]      # where the silence is, unshifted
        with self.silences([(3.0, 5.0)]):
            self.assertEqual(fetch.labels(self.video, 100, late, 400, None)[0]["kind"], "chat")
            self.assertEqual(fetch.labels(self.video, 100, early, 400, None)[0]["kind"], "dead")
            self.assertEqual(fetch.labels(self.video, 100, None, 400, None)[0]["kind"], "dead")

    def test_edge_silence_keeps_inside_part(self):
        found = [(-0.4, 0.1), (-0.4, 1.0), (5.0, 5.2), (11.5, None), (11.8, None)]
        with self.silences(found):
            got = fetch.labels(self.video, 0, None, 400, None)
        self.assertEqual([(g["start"], g["end"]) for g in got], [(0.0, 1.0), (11.5, 12.0)])

    def test_labels_real_video(self):
        got = fetch.labels(self.video, 0, None, 400, BOX)
        self.assertEqual([g["kind"] for g in got], ["dead", "moving"])   # 3-5 s still, 8 s to the end moving
        self.assertAlmostEqual(got[0]["start"], 3.0, delta=0.2)
        self.assertAlmostEqual(got[1]["end"], 12.0, delta=0.1)

    def test_strips_only_where_needed(self):
        labs = [{"start": 3.0, "end": 5.0, "kind": "dead"}, {"start": 8.0, "end": 12.0, "kind": "moving"},
                {"start": 6.0, "end": 7.0, "kind": "chat"}]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "strips"
            got = fetch.strips(self.video, labs, [], out)
            self.assertEqual([g.name for g in got], ["c01-8.0.jpg"])   # moving only
            self.assertEqual(common.probe(str(got[0]))["width"], 4 * fetch.STRIP_WIDTH)
            got = fetch.strips(self.video, labs, [1.0], out)           # 3.0 starts 2 s after the peak
            self.assertEqual([g.name for g in got], ["c01-3.0.jpg", "c01-8.0.jpg"])
            got = fetch.strips(self.video, labs, [0.5], out)           # 2.5 s after: still near
            self.assertEqual([g.name for g in got], ["c01-3.0.jpg", "c01-8.0.jpg"])
            got = fetch.strips(self.video, labs, [-1.0], out)          # 4 s after: too far
            self.assertEqual([g.name for g in got], ["c01-8.0.jpg"])
            self.assertEqual(fetch.strips(self.video, [], [1.0], out)[:0], [])
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["c01-3.0.jpg", "c01-8.0.jpg"])

    def test_no_facecam_box_never_moving(self):
        with mock.patch.object(fetch, "read_layout", return_value=None):
            self.assertIsNone(fetch.facecam_box(self.video))
        with mock.patch.object(fetch, "motion", side_effect=AssertionError("no box, no motion")):
            got = fetch.labels(self.video, 0, None, 400, None)
        self.assertEqual({g["kind"] for g in got}, {"dead"})
        self.assertEqual({g["motion"] for g in got}, {None})

    def test_facecam_box_rescaled(self):
        with mock.patch.object(fetch, "read_layout", return_value={**PROFILE, "source_size": [640, 480]}):
            self.assertEqual(fetch.facecam_box(self.video), [0, 0, 80, 120])


class ShowAndLabelState(Base):
    def put_fetched(self):
        self.state["moments"] = [{"id": "c01", "keep": True, "type": "funny", "reason": "he screams",
                                  "hook": "wait for it", "clip_length": 40, "rank": 1, "estimate": 5000}]
        self.state["candidates"][0]["peaks"] = [700.0, 100.0]   # 100 s is before the file starts
        self.state["clips"] = {
            "c01": {"inbox": "inbox/2026-11-02-2001-c01.mp4", "offset": 657.0, "state": "fetched",
                    "silences": [{"start": 3.0, "end": 5.0, "kind": "dead", "motion": 0.4},
                                 {"start": 8.0, "end": 9.0, "kind": "chat", "motion": None}],
                    "strips": ["2026-11-02-2001-c01-3.0.jpg"]},
            "c02": {"state": "retry", "reason": "ERROR: network"}}
        streams.save(self.state, self.data)

    def test_show_lists_everything(self):
        self.put_fetched()
        text = fetch.show("2001", self.data)
        for want in ("inbox/2026-11-02-2001-c01.mp4", "offset 657.0", "peaks: 43.0\n",
                     "3.0-5.0 dead (motion 0.4)", "8.0-9.0 chat",
                     str(self.work() / "strips" / "2026-11-02-2001-c01-3.0.jpg"),
                     'hook "wait for it" | type funny | length 40 | he screams',
                     '"stream": "2001", "candidate": "c01"', "moment: 3.0-103.0",
                     "not fetched yet: c02 (retry: ERROR: network)"):
            self.assertIn(want, text)
        self.assertNotIn("## c02", text)

    def test_show_lists_feedback(self):
        """'process the feedback': the clip's plan, versions and feedback, also once it is past `fetched`."""
        self.put_fetched()
        s = self.saved()
        s["clips"]["c01"].update(state="feedback", plan="c01.json", versions=[
            {"v": 1, "file": "clip-v1.mp4", "plan": "c01.json", "pc": PC, "at": "2026-11-04T10:00:00.000Z"},
            {"v": 2, "file": "clip-v2.mp4", "plan": "c01.json", "pc": PC, "at": "2026-11-04T11:00:00.000Z"}],
            feedback=[{"version": 1, "text": "too long", "at": "2026-11-04T10:30:00.000Z"},
                      {"version": 2, "text": "cut the\nintro", "at": "2026-11-04T11:05:00.000Z"}])
        s["clips"]["c03"] = {"state": "done", "inbox": "inbox/x.mp4", "output": "output/x.mp4", "approved": 1}
        s["clips"]["c04"] = {"state": "rejected", "reject_reason": "dull"}
        streams.save(s, self.data)
        text = fetch.show("2001", self.data)
        for want in ("## c01  inbox/2026-11-02-2001-c01.mp4", "state: feedback", "plan: c01.json",
                     "versions: v1 clip-v1.mp4, v2 clip-v2.mp4",
                     "feedback on v1 (2026-11-04T10:30:00.000Z): too long",
                     "feedback on v2 (2026-11-04T11:05:00.000Z): cut the intro",
                     "3.0-5.0 dead (motion 0.4)", "handled: c03 (done), c04 (rejected: dull)"):
            self.assertIn(want, text)
        for gone in ("## c03", "## c04"):
            self.assertNotIn(gone, text)

    def test_show_lists_pair(self):
        self.put_fetched()
        s = self.saved()
        s["clips"]["c01"].update(state="preview", plan="c01.json", plan_b="c01.b.json", versions=[
            {"v": 1, "file": "clip-v1.mp4", "plan": "c01.json", "variant": "a", "pair": 1},
            {"v": 2, "file": "clip-v2.mp4", "plan": "c01.b.json", "variant": "b", "pair": 1}])
        streams.save(s, self.data)
        text = fetch.show("2001", self.data)
        self.assertIn("plan: c01.json  B: c01.b.json", text)
        self.assertIn("versions: v1 A clip-v1.mp4, v2 B clip-v2.mp4", text)
        self.assertNotIn("picked", text)
        s["clips"]["c01"]["pick"] = {"round": 1, "chosen": "b", "chosen_v": 2, "differs": ["hook"], "why": ""}
        streams.save(s, self.data)
        text = fetch.show("2001", self.data)
        self.assertIn("picked B (hook)", text)
        self.assertIn("plan: c01.json\n", text)   # single again after a pick: only the plan (Finding 9)
        self.assertNotIn("  B: ", text)
        s["clips"]["c01"]["plan"] = "c01.b.json"   # the later single put of the picked B
        streams.save(s, self.data)
        text = fetch.show("2001", self.data)
        self.assertIn("plan: c01.b.json\n", text)
        self.assertNotIn("  B: ", text)
        del s["clips"]["c01"]["pick"]   # plan == plan_b without a pick: one name too
        streams.save(s, self.data)
        self.assertNotIn("  B: ", fetch.show("2001", self.data))

    def test_show_feedback_names_variants(self):
        self.put_fetched()
        s = self.saved()
        s["clips"]["c01"].update(state="feedback", plan="c01.json", feedback=[
            {"version": 2, "text": "The preview failed (x); make it again.", "at": "t1", "variants": ["b"]},
            {"version": 2, "text": "again", "at": "t2", "variants": ["a", "b"]},
            {"version": 2, "text": "plain", "at": "t3"}])
        streams.save(s, self.data)
        text = fetch.show("2001", self.data)
        self.assertIn("make it again. [variant b]", text)
        self.assertIn("again [variant a, b]", text)
        self.assertIn("on v2 (t3): plain", text)
        self.assertNotIn("plain [variant", text)

    def test_show_shows_label_error(self):
        self.put_fetched()
        s = self.saved()
        s["clips"]["c01"].update(silences=[], label_error="Command failed (1)")
        streams.save(s, self.data)
        self.assertIn("silences: not labelled (Command failed (1))", fetch.show("2001", self.data))

    def put_chat(self, messages):
        w = self.work()
        w.mkdir(parents=True, exist_ok=True)
        (w / vodlib.CHAT_FILE).write_text(json.dumps({"comments": [
            {"content_offset_seconds": t, "commenter": {"name": "geheimekijker", "display_name": "GeheimeKijker"},
             "message": {"body": body}} for t, body in messages]}), encoding="utf-8")
        (w / vodlib.CHAT_DONE).write_text("ok", encoding="utf-8")

    def test_show_lists_chat_in_clip_time_with_the_lag_corrected(self):
        self.put_fetched()   # c01: offset 657, span 657-763 (candidate 660-760 + 3 s)
        self.put_chat([(660.0, "te vroeg"), (680.0, "me vader helpt HAHAHAHAH"), (770.0, "laatste"),
                       (775.0, "te laat")])
        text = fetch.show("2001", self.data)
        self.assertIn("chat:\n  16.0  me vader helpt HAHAHAHAH\n  106.0  laatste", text)
        self.assertNotIn("te vroeg", text)
        self.assertNotIn("te laat", text)
        self.assertNotIn("eheimekijker", text.lower())

    def test_show_chat_is_compact(self):
        self.put_fetched()
        self.put_chat([(670.0 + i, f"bericht {i} " + "x" * 200) for i in range(30)])
        text = fetch.show("2001", self.data)
        lines = [x for x in text.splitlines() if x.startswith("  ") and "bericht" in x]
        self.assertLessEqual(len(lines), fetch.CHAT_LINES)
        self.assertTrue(all(len(x.split("  ", 2)[2]) <= 80 for x in lines))
        self.assertIn("more chat lines", text)

    def test_show_chat_none_when_quiet_and_nothing_without_chat(self):
        self.put_fetched()
        self.assertNotIn("chat:", fetch.show("2001", self.data))
        self.put_chat([(100.0, "ver weg")])
        self.assertIn("chat: none", fetch.show("2001", self.data))

    def test_show_refuses_other_pc(self):
        self.put_fetched()
        self.state["processor"] = "OTHERPC"
        streams.save(self.state, self.data)
        with self.assertRaises(fetch.FetchError) as cm:
            fetch.show("2001", self.data)
        self.assertIn("OTHERPC", str(cm.exception))

    def test_fetch_stores_labels_and_strips(self):
        labs = [{"start": 3.0, "end": 5.0, "kind": "dead", "motion": None}]
        self.state["candidates"][0]["peaks"] = [660.0, 5000.0]
        streams.save(self.state, self.data)
        seen = {}

        def fake_strips(video, labels, peaks, out_dir):
            if Path(video).stem.endswith("c01"):
                seen.update(peaks=peaks, out_dir=out_dir)
            return [Path(out_dir) / "s.jpg"]
        with mock.patch.object(fetch, "labels", return_value=labs), \
                mock.patch.object(fetch, "strips", fake_strips):
            state = self.go()
        self.assertEqual(state["clips"]["c01"]["silences"], labs)
        self.assertEqual(state["clips"]["c01"]["strips"], ["s.jpg"])
        self.assertEqual(seen["peaks"], [3.0])   # 660 - 657; 5000 is outside the file
        self.assertEqual(seen["out_dir"], self.work() / "strips")

    def test_fetch_labels_with_the_streams_chat(self):
        work = self.work()
        work.mkdir(parents=True, exist_ok=True)
        (work / "chat.json").write_text(json.dumps({"comments": [
            {"content_offset_seconds": 700, "commenter": {"name": "kijker"}, "message": {"body": "KEKW"}}]}),
            encoding="utf-8")
        (work / "chat.done").write_text("ok", encoding="utf-8")
        seen = []
        with mock.patch.object(fetch, "labels", side_effect=lambda v, o, m, d, b: seen.append(m) or []), \
                mock.patch.object(fetch, "strips", return_value=[]):
            self.go()
        self.assertTrue(seen)
        self.assertEqual(seen[0], [(700.0, "KEKW")])

    def test_label_error_keeps_clip_fetched(self):
        with mock.patch.object(fetch, "labels", side_effect=SystemExit("Command failed (1): ffmpeg ...")):
            state = self.go()
        c = state["clips"]["c01"]
        self.assertEqual((c["state"], c["silences"]), ("fetched", []))
        self.assertIn("Command failed", c["label_error"])
        self.assertNotIn("strips", c)
        self.assertEqual(state["status"], "editing")
        self.assertTrue((self.inbox / "2026-11-02-2001-c01.mp4").is_file())


if __name__ == "__main__":
    unittest.main()
