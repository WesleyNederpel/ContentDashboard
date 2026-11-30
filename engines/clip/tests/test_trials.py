"""trials.py: which clips go out as an Instagram Trial Reel first, and posting and judging them."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import fetch  # noqa: E402
import learning  # noqa: E402
import moments  # noqa: E402
import postqueue  # noqa: E402
import statsstore  # noqa: E402
import streams  # noqa: E402
import trials  # noqa: E402
import vod  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

SETTINGS = {"views": 500, "hours": 72, "games": ["GTA 6"]}
NOW = 1_800_000_000
HOUR = 3600
POST = {"caption": "Hij springt van het dak", "game": "GTA 6", "title": "Sprong"}   # its own caption: not flagged
HOOK = "*Wat* een sprong"


def plan(game="GTA 6"):
    return {"name": "clip", "post": {"title": "t", "game": game}}


class Eligible(unittest.TestCase):
    def clip(self, **extra):
        return {"state": "preview", "versions": [{"v": 1}], **extra}

    def test_eligible(self):
        self.assertTrue(trials.eligible(self.clip(), plan(), SETTINGS))
        self.assertTrue(trials.eligible(self.clip(), plan("gta 6"), SETTINGS))

    def test_not_eligible(self):
        self.assertFalse(trials.eligible(self.clip(), plan("Minecraft"), SETTINGS))
        self.assertFalse(trials.eligible({"versions": [{"v": 1}, {"v": 2}]}, plan(), SETTINGS))
        self.assertFalse(trials.eligible(self.clip(feedback=[{"text": "x"}]), plan(), SETTINGS))
        self.assertFalse(trials.eligible(self.clip(trial={"state": "pending"}), plan(), SETTINGS))

    def test_plan_without_post_or_game(self):
        for p in ({}, {"post": None}, {"post": {}}, {"post": {"game": None}}, {"post": "x"}, None):
            self.assertFalse(trials.eligible(self.clip(), p, SETTINGS), p)


class Run(unittest.TestCase):
    """trials.run with fake upload / views / recycle and temp streams, previews, plans and inbox folders."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.data = d / "data"
        self.sdir, self.previews, self.plans, self.inbox, self.output, self.clip_notes = (
            self.data / "streams", d / "previews", d / "plans", d / "inbox", d / "output", d / "clips")
        for p in (self.data, self.sdir, self.previews, self.plans, self.inbox, self.output, self.clip_notes):
            p.mkdir()
        self.uploads, self.recycled = [], []
        (self.plans / "c01.json").write_text(json.dumps({"name": "c01", "post": POST}), encoding="utf-8")
        (self.previews / "c01-v1.mp4").write_bytes(b"video")
        self.fragment = self.inbox / "777-c01.mp4"
        self.fragment.write_bytes(b"source")
        (self.previews / "c01-v1.md").write_text(
            f'---\ntype: clip-log\noutput: "x"\nsources: [{json.dumps(str(self.fragment))}]\nstream: "777"\n'
            f'candidate: c01\nstatus: review\n---\n# c01\n\n### Plan\n```json\n'
            f'{json.dumps({"name": "c01", "post": POST})}\n```\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def stream(self, trial=None, pc=None, **clip):
        state = {"vod": "777", "title": "Stream", "created_at": "2026-11-01T18:00:00Z", "status": "previews",
                 "moments": [{"id": "c01", "keep": True, "hook": HOOK}],
                 "clips": {"c01": {"state": "preview", "inbox": "inbox/777-c01.mp4",
                                   "versions": [{"v": 1, "file": "c01-v1.mp4", "plan": "c01.json",
                                                 "pc": streams.this_pc() if pc is None else pc,
                                                 "at": "2026-11-01T20:00:00.000Z"}],
                                   "trial": trial or {"state": "pending"}, **clip}}}
        streams.save(state, self.sdir)

    def clip(self):
        return streams.load("777", self.sdir)["clips"]["c01"]

    def live(self, hours_ago):
        return {"state": "live", "id": "M1", "url": "https://instagram.com/reel/x",
                "posted_at": postqueue.iso(postqueue._ts_dt(NOW - hours_ago * HOUR))}

    def upload(self, path, caption, trial=False):
        self.uploads.append((Path(path).name, caption, trial))
        return {"id": f"M{len(self.uploads)}", "url": f"https://instagram.com/reel/{len(self.uploads)}"}

    def run_trials(self, now=NOW, **kw):
        args = dict(streams_dir=self.sdir, previews_dir=self.previews, data_dir=self.data, plans_dir=self.plans,
                    now=lambda: now, upload=self.upload)
        args.update(kw)
        return trials.run(**args)

    def test_pending_uploads_trial(self):
        self.stream()
        lines = self.run_trials()
        caption = postqueue.caption_for(POST, "Wat een sprong")["caption"]
        self.assertEqual(self.uploads, [("c01-v1.mp4", caption, True)])
        clip = self.clip()
        self.assertEqual(clip["state"], "preview")   # still in Review for feedback (2026-11-27)
        self.assertEqual(clip["trial"], {"state": "live", "id": "M1", "url": "https://instagram.com/reel/1",
                                         "posted_at": postqueue.iso(postqueue._ts_dt(NOW)), "version": 1})
        self.assertEqual(list(self.output.iterdir()), [])   # not approved: only I approve, in Review
        self.assertTrue(any(line.startswith("trial: c01 ") for line in lines), lines)

    def test_upload_waits_for_the_instagram_gap_and_sets_it(self):
        self.stream()
        postqueue._mark_instagram(self.data, NOW - HOUR)   # an Instagram post 1 h ago
        self.run_trials()
        self.assertEqual(self.uploads, [])
        self.assertEqual(self.clip()["trial"], {"state": "pending"})
        self.run_trials(now=NOW + 1.5 * HOUR)   # 2.5 h after it
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(postqueue.load(self.data)["instagram_last_at"], postqueue.iso(postqueue._ts_dt(NOW + 1.5 * HOUR)))

    def test_one_upload_per_run(self):
        self.stream()
        state = streams.load("777", self.sdir)
        second = json.loads(json.dumps(state["clips"]["c01"]))
        second["versions"][0]["file"] = "c02-v1.mp4"
        state["clips"]["c02"] = second
        streams.save(state, self.sdir)
        (self.previews / "c02-v1.mp4").write_bytes(b"video")
        self.run_trials()
        self.assertEqual(len(self.uploads), 1)
        self.run_trials(now=NOW + 3 * HOUR)   # past the 2 h Instagram gap
        self.assertEqual(len(self.uploads), 2)
        clips = streams.load("777", self.sdir)["clips"]
        self.assertEqual({c["trial"]["state"] for c in clips.values()}, {"live"})

    def batch_on(self, paused=None):
        q = postqueue.load(self.data)
        q["trial_batch"].update(on=True, paused=paused)
        postqueue.save(q, self.data)

    def test_no_upload_while_the_batch_is_on(self):   # paused or not: the batch owns the Trial Reels
        for paused in (None, "came out as a normal Reel"):
            self.stream()
            self.batch_on(paused)
            lines = self.run_trials()
            self.assertEqual(self.uploads, [])
            self.assertEqual((self.clip()["state"], self.clip()["trial"]), ("preview", {"state": "pending"}))
            self.assertTrue(any("batch" in line for line in lines), lines)

    def test_trial_locked_leaves_the_clip_waiting(self):
        from platforms.instagram_upload import TrialLocked
        self.stream()

        def locked(path, caption, trial=False):
            raise TrialLocked("Meta refuses Trial Reels")
        lines = self.run_trials(upload=locked)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]), ("preview", {"state": "pending"}))
        self.assertTrue(any("Meta refuses Trial Reels" in line for line in lines), lines)
        self.run_trials()   # Meta allows it again: the clip goes out
        self.assertEqual((self.clip()["state"], self.clip()["trial"]["state"]), ("preview", "live"))

    def test_normal_reel_result_fails_the_trial(self):
        self.stream()

        def normal(path, caption, trial=False):
            return {"id": "M7", "url": "https://instagram.com/reel/7", "trial_ok": False}
        lines = self.run_trials(upload=normal)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]["state"]), ("preview", "failed"))
        self.assertIn("came out as a normal Reel", clip["trial"]["error"])
        self.assertEqual((clip["trial"]["id"], clip["trial"]["url"]), ("M7", "https://instagram.com/reel/7"))
        self.assertTrue(any("c01" in line and "normal Reel" in line for line in lines), lines)

    def test_trial_reel_uses_the_instagram_caption(self):
        post = dict(POST, captions={"instagram": "Alleen Instagram"})
        (self.plans / "c01.json").write_text(json.dumps({"name": "c01", "post": post}), encoding="utf-8")
        self.stream()
        self.run_trials()
        self.assertTrue(self.uploads[0][1].startswith("Alleen Instagram #wesleynederpel"))

    def test_flagged_caption_is_not_uploaded(self):   # ruling H: no caption in the plan -> the hook -> Review
        (self.plans / "c01.json").write_text(json.dumps({"name": "c01", "post": {"game": "GTA 6"}}), encoding="utf-8")
        self.stream()
        lines = self.run_trials()
        self.assertEqual(self.uploads, [])
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]), ("preview", {"state": "failed", "error": "no caption in the plan"}))
        self.assertTrue(any("c01" in line and "no caption" in line for line in lines), lines)

    def test_caption_copying_the_hook_is_not_uploaded(self):
        (self.plans / "c01.json").write_text(json.dumps({"name": "c01", "post": {**POST, "caption": "Wat een sprong"}}),
                                             encoding="utf-8")
        self.stream()
        self.run_trials()
        self.assertEqual(self.uploads, [])
        self.assertEqual((self.clip()["state"], self.clip()["trial"]["state"]), ("preview", "failed"))

    def test_preview_on_other_pc_waits(self):
        self.stream(pc="OTHER-" + streams.this_pc())
        self.run_trials()
        self.assertEqual(self.uploads, [])
        self.assertEqual((self.clip()["state"], self.clip()["trial"]), ("preview", {"state": "pending"}))

    def test_upload_error_falls_back_to_review(self):
        self.stream()

        def boom(path, caption, trial=False):
            raise PlatformError("HTTP 400: trial_params ...")
        lines = self.run_trials(upload=boom)
        clip = self.clip()
        self.assertEqual(clip["state"], "preview")
        self.assertEqual(clip["trial"], {"state": "failed", "error": "HTTP 400: trial_params ..."})
        self.assertTrue(any("c01" in line and "trial_params" in line for line in lines), lines)

    def test_missing_preview_falls_back_to_review(self):
        self.stream()
        (self.previews / "c01-v1.mp4").unlink()
        self.run_trials()
        self.assertEqual(self.uploads, [])
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]["state"]), ("preview", "failed"))
        self.assertIn("c01-v1.mp4", clip["trial"]["error"])

    def test_handled_while_uploading_keeps_state(self):
        self.stream()

        def slow(path, caption, trial=False):   # I reject the clip in the dashboard during the upload
            state = streams.load("777", self.sdir)
            state["clips"]["c01"].update(state="rejected", reject_reason="meh")
            streams.save(state, self.sdir)
            return {"id": "M9", "url": "https://instagram.com/reel/9"}
        self.run_trials(upload=slow)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["reject_reason"]), ("rejected", "meh"))
        self.assertEqual(clip["trial"]["id"], "M9")

    def test_upload_ending_after_approve_links_the_video(self):   # its stats belong to the approved video
        self.stream()

        def slow(path, caption, trial=False):   # I approve the clip in Review during the upload
            state = streams.load("777", self.sdir)
            state["clips"]["c01"].update(state="done", output="output/2026-11-27-sprong.mp4", approved=1)
            streams.save(state, self.sdir)
            return {"id": "M9", "url": "https://instagram.com/reel/9"}
        self.run_trials(upload=slow)
        self.assertEqual(statsstore.load_links(self.data)["2026-11-27-sprong"]["instagram"],
                         {"id": "M9", "url": "https://instagram.com/reel/9", "auto": True})

    def test_upload_while_in_review_links_nothing(self):   # no video name yet: the approval links it
        self.stream()
        self.run_trials()
        self.assertEqual(statsstore.load_links(self.data), {"_ignored": []})

    def test_upload_error_after_handled_keeps_state(self):
        self.stream()

        def boom(path, caption, trial=False):
            state = streams.load("777", self.sdir)
            state["clips"]["c01"].update(state="rejected", reject_reason="meh")
            streams.save(state, self.sdir)
            raise PlatformError("HTTP 500")
        self.run_trials(upload=boom)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]["state"]), ("rejected", "failed"))

    def test_stuck_upload_falls_back_to_review(self):
        self.stream(trial={"state": "uploading", "at": postqueue.iso(postqueue._ts_dt(NOW - 2 * HOUR))})
        self.run_trials()
        self.assertEqual(self.uploads, [])
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]["state"]), ("preview", "failed"))
        self.stream(trial={"state": "uploading", "at": postqueue.iso(postqueue._ts_dt(NOW - 60))})
        self.run_trials()
        self.assertEqual((self.uploads, self.clip()["trial"]["state"]), ([], "uploading"))

    def test_pending_goes_out_while_in_review_or_feedback(self):
        for state in ("preview", "feedback", "rendering"):
            self.uploads = []
            self.stream(state=state)
            self.run_trials(now=NOW + len(self.uploads))
            self.assertEqual(len(self.uploads), 1, state)
            self.assertEqual((self.clip()["state"], self.clip()["trial"]["state"]), (state, "live"))
            postqueue.save({**postqueue.load(self.data), "instagram_last_at": None}, self.data)

    def test_handled_clip_never_goes_out(self):   # approved first: the queue posts its Trial Reel instead
        for state in ("done", "rejected"):
            self.stream(state=state)
            self.assertEqual(self.run_trials(), [])
            self.assertEqual(self.uploads, [])
            self.assertEqual((self.clip()["state"], self.clip()["trial"]), (state, {"state": "pending"}))

    def test_live_trial_is_left_alone(self):   # no judging, no approving: Review decides
        self.stream(trial=self.live(80))
        self.assertEqual(self.run_trials(), [])
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]), ("preview", self.live(80)))
        self.assertTrue((self.previews / "c01-v1.mp4").is_file())

    def test_failed_upload_keeps_the_review_state(self):
        self.stream(state="feedback")

        def boom(path, caption, trial=False):
            raise PlatformError("HTTP 500")
        self.run_trials(upload=boom)
        self.assertEqual((self.clip()["state"], self.clip()["trial"]["state"]), ("feedback", "failed"))

    def test_old_trial_state_goes_to_review(self):   # a clip held back by the old rule (before 2026-11-27)
        self.stream(state="trial", trial=self.live(5))
        self.run_trials()
        self.assertEqual((self.clip()["state"], self.clip()["trial"]["state"]), ("preview", "live"))

    def test_other_clips_untouched(self):
        self.stream(trial={"state": "uploading", "at": postqueue.iso(postqueue._ts_dt(NOW - 60))})
        state = streams.load("777", self.sdir)
        state["clips"]["c02"] = {"state": "preview", "versions": []}
        streams.save(state, self.sdir)
        self.assertEqual(self.run_trials(), [])
        self.assertEqual(self.uploads, [])
        self.assertEqual(streams.load("777", self.sdir)["clips"]["c02"], {"state": "preview", "versions": []})


class PostqueueRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_not_processor_does_nothing(self):
        with mock.patch.object(trials, "run") as run:
            self.assertEqual(postqueue.run(self.d, is_processor=lambda: False), [])
        run.assert_not_called()

    def test_trials_is_the_third_step(self):
        with (mock.patch.object(postqueue, "send_due", return_value=["post: a"]),
              mock.patch.object(postqueue, "check_live", return_value=["post: b"])):
            with mock.patch.object(trials, "run", return_value=["trial: c01 live"]) as run:
                lines = postqueue.run(self.d, is_processor=lambda: True)
            run.assert_called_once_with(data_dir=self.d)
            self.assertEqual(lines, ["post: a", "post: b", "trial: c01 live"])
            with mock.patch.object(trials, "run", side_effect=RuntimeError("boom")):
                lines = postqueue.run(self.d, is_processor=lambda: True)
            self.assertEqual(lines, ["post: a", "post: b", "post: trials: boom"])


class CleanRejectedClip(unittest.TestCase):
    def test_recycle_failure_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            previews, inbox = Path(tmp) / "previews", Path(tmp) / "inbox"
            previews.mkdir()
            inbox.mkdir()
            (previews / "c01-v1.mp4").write_bytes(b"v")
            (inbox / "f.mp4").write_bytes(b"s")
            clip = {"inbox": "inbox/f.mp4", "versions": [{"file": "c01-v1.mp4"}]}

            def locked(path):
                raise subprocess.CalledProcessError(1, "powershell")
            with self.assertRaises(subprocess.CalledProcessError):
                dashboard.clean_rejected_clip(clip, previews, inbox, locked)
            self.assertTrue((previews / "c01-v1.mp4").is_file())
            recycled = []
            dashboard.clean_rejected_clip(clip, previews, inbox, recycled.append)
            self.assertEqual((recycled, list(previews.iterdir())), ([(inbox / "f.mp4").resolve()], []))


class LearningSeesTrialEnded(unittest.TestCase):
    CLIP = {"state": "trial ended", "reject_reason": "trial reel: 500 views at 48 h"}

    def test_outcome_summary_and_note(self):
        out = learning._outcome(dict(self.CLIP), {}, {})
        self.assertEqual(out["rejected"], "trial reel: 500 views at 48 h")
        line = moments._moment_line({"id": "c01", "type": "funny", "keep": True, "reason": "r"}, {}, {},
                                    {"c01": dict(self.CLIP)})
        self.assertIn("rejected: trial reel: 500 views at 48 h", line)
        self.assertIn("- rejected: trial reel: 500 views at 48 h", vod._clip_details(dict(self.CLIP)))


if __name__ == "__main__":
    unittest.main()
