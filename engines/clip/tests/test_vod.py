"""vod: VOD intake (downloads, signals, candidates)."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import common  # noqa: E402
import streams  # noqa: E402
import vod  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FIX = HERE / "fixtures" / "platforms"


def cp(args, code=0, stderr=""):
    return subprocess.CompletedProcess(args, code, stdout="", stderr=stderr)


class Vod(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_vod_id_from_url_and_id(self):
        self.assertEqual(vod.vod_id_from("2311223344"), "2311223344")
        self.assertEqual(vod.vod_id_from("https://www.twitch.tv/videos/2311223344"), "2311223344")
        self.assertEqual(vod.vod_id_from("https://www.twitch.tv/videos/2311223344?t=1h2m3s"), "2311223344")
        self.assertEqual(vod.vod_id_from("  2311223344\n"), "2311223344")
        for bad in ("", "abc", "https://www.twitch.tv/somechannel", "https://example.com/videos/12"):
            with self.assertRaises(ValueError):
                vod.vod_id_from(bad)

    def test_audio_command_and_resume_skip(self):
        calls = []

        def fake_run(args, **kw):
            calls.append(list(args))
            (self.dir / "audio.m4a").write_bytes(b"x")
            return cp(args)

        got = vod.download_audio("2311223344", self.dir, run=fake_run)
        self.assertEqual(got, self.dir / "audio.m4a")
        self.assertEqual(calls, [[sys.executable, "-m", "yt_dlp", "-f", "bestaudio/worst", "--no-part",
                                  "-o", str(self.dir / "audio.%(ext)s"),
                                  "https://www.twitch.tv/videos/2311223344"]])
        # second call: the file exists, so no download
        again = vod.download_audio("2311223344", self.dir, run=fake_run)
        self.assertEqual(again, got)
        self.assertEqual(len(calls), 1)

    def test_vod_gone_messages(self):
        for phrase in ("does not exist", "subscriber", "HTTP Error 404", "has been deleted"):
            with self.subTest(phrase=phrase):
                def fake_run(args, **kw):
                    return cp(args, 1, f"WARNING: x\nERROR: [twitch:vod] 1: Video {phrase}. Bye\n")

                with self.assertRaises(vod.VodGone):
                    vod.download_audio("1", self.dir, run=fake_run)

    def test_existing_audio_ignores_download_leftovers(self):
        # what a killed `yt-dlp --no-part` HLS download leaves behind is never "the audio"
        for name in ("audio.mp4-Frag3", "audio.mp4.ytdl", "audio.temp.mp4", "audio.m4a.part", "audio.tmp"):
            (self.dir / name).write_bytes(b"x")
        self.assertIsNone(vod._existing_audio(self.dir))
        (self.dir / "audio.m4a").write_bytes(b"x")
        self.assertEqual(vod._existing_audio(self.dir), self.dir / "audio.m4a")

    def test_download_removes_leftovers_first(self):
        for name in ("audio.mp4-Frag3", "audio.mp4.ytdl"):
            (self.dir / name).write_bytes(b"x")
        (self.dir / "chat.json").write_text("{}", encoding="utf-8")   # not audio: kept
        seen = []

        def fake_run(args, **kw):
            seen.append(sorted(p.name for p in self.dir.glob("audio.*")))
            (self.dir / "audio.mp4").write_bytes(b"x")
            return cp(args)

        got = vod.download_audio("1", self.dir, run=fake_run)
        self.assertEqual(seen, [[]])   # the run started on a clean slate
        self.assertEqual(got, self.dir / "audio.mp4")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["audio.mp4", "chat.json"])

    def test_other_download_error(self):
        def fake_run(args, **kw):
            return cp(args, 1, "ERROR: something odd\nERROR: network unreachable\n\n")

        with self.assertRaises(vod.DownloadError) as ctx:
            vod.download_audio("1", self.dir, run=fake_run)
        self.assertNotIsInstance(ctx.exception, vod.VodGone)
        self.assertIn("network unreachable", str(ctx.exception))


KEYS = {"client_id": "CID", "client_secret": "CS", "login": "wesley",
        "access_token": "apptoken.OK", "token_expires_at": 9e12}


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeHttp:
    """Helix from the recorded fixtures; the VOD is cut to 60 s so a 30 s tone is a believable audio file."""

    def __init__(self, fail_clips=False, duration="1m"):
        self.calls, self.fail_clips, self.duration = [], fail_clips, duration

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, dict(params or {})))
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "videos":
            d = fixture("twitch_videos.json")
            d["data"][0]["duration"] = self.duration
            return d
        if endpoint == "users":
            return fixture("twitch_users.json")
        if endpoint == "clips":
            if self.fail_clips:
                raise PlatformError("HTTP 500: Twitch is down")
            d = fixture("twitch_clips.json")
            d["data"][0]["vod_offset"] = 20
            d["pagination"] = {}
            return d
        raise AssertionError(url)


class FakeRun:
    """Stands in for subprocess.run: yt-dlp writes a 30 s tone; any other tool fails (and is recorded)."""

    def __init__(self, tone, gone=False):
        self.tone, self.gone = tone, gone
        self.calls = []
        self.chat = []          # comments the fake chat tool writes; None = the chat download fails

    @property
    def audio_calls(self):
        return [c for c in self.calls if "yt_dlp" in c]

    @property
    def chat_calls(self):
        return [c for c in self.calls if "chatdownload" in c]

    def __call__(self, args, **kw):
        args = [str(a) for a in args]
        self.calls.append(args)
        out = Path(args[args.index("-o") + 1])
        if "yt_dlp" in args:
            if self.gone:
                return cp(args, 1, "ERROR: [twitch:vod] 2001: Video does not exist\n")
            shutil.copyfile(self.tone, out.parent / "audio.wav")
            return cp(args)
        if "chatdownload" in args:
            if self.chat is None:
                return cp(args, 1, "chat download failed")
            out.write_text(json.dumps({"comments": self.chat}), encoding="utf-8")
            return cp(args)
        return cp(args, 1, "unexpected tool")


class FakeTranscribe:
    def __init__(self, device="cuda", fail=None):
        self.calls, self.device, self.fail = [], device, fail

    def __call__(self, audio, out_dir, language="nl", model="", chunk=600, duration=None, decode=None):
        self.calls.append({"audio": Path(audio), "out_dir": Path(out_dir), "language": language,
                           "model": model, "duration": duration})
        if self.fail:
            raise RuntimeError(self.fail)
        words = [("nee", 20.0), ("nee", 20.6), ("nee", 21.2), ("wat", 22.0), ("kut", 22.5)]
        seg = {"start": 19.0, "end": 24.0, "text": "nee nee nee wat kut dat was echt een goede grap",
               "words": [{"start": t, "end": t + 0.4, "word": w, "p": 0.9} for w, t in words]}
        return {"device": self.device, "language": language, "model": model, "duration": duration,
                "segments": [seg]}


class Process(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tones = Path(tempfile.mkdtemp())
        subprocess.run([common.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=30", "-ac", "1", "-ar", "16000",
                        str(cls.tones / "tone30.wav")], check=True)
        # a quiet tone whose level wobbles (a flat baseline has MAD 0 and hides any burst) with one loud burst at
        # 12-16 s: an audio peak without any viewer clip
        subprocess.run([common.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=30",
                        "-af", "volume='if(between(t,12,16),1,0.02*(1.5+sin(t)))':eval=frame",
                        "-ac", "1", "-ar", "16000", str(cls.tones / "burst30.wav")], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tones, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data, self.notes = self.dir / "data", self.dir / "notes"
        self.keys = dict(KEYS)
        self.http, self.run, self.tr = FakeHttp(), FakeRun(self.tones / "tone30.wav"), FakeTranscribe()
        # the seam for work_dir: streams.work_dir -> common.temp_dir -> common.TEMP
        for p in (mock.patch.object(common, "TEMP", self.dir / "temp"),
                  mock.patch.object(vod.credentials, "get", side_effect=lambda name: self.keys),
                  mock.patch.object(vod.credentials, "put"),
                  mock.patch.object(vod, "find_chat_tool", side_effect=lambda: self.chat_tool),
                  mock.patch("learning.DIR", self.dir / "learn")):   # never the real data/learning
            p.start()
            self.addCleanup(p.stop)
        self.chat_tool = Path("TDCLI.exe")

    def tearDown(self):
        self.tmp.cleanup()

    def test_chat_burst_feeds_the_signals(self):
        self.run.chat = [{"content_offset_seconds": 6 + t, "commenter": {"name": "kijker"},
                          "message": {"body": "KEKW"}} for t in (40, 40, 41, 41, 42, 42, 43)]
        self.run.chat += [{"content_offset_seconds": t, "commenter": {"name": "kijker"},
                           "message": {"body": "hoi"}} for t in (5, 20, 55)]
        state = self.go()
        self.assertNotIn("no chat", state["warnings"])
        self.assertEqual(len(self.run.chat_calls), 1)
        best = max(state["candidates"], key=lambda c: c["signals"].get("chat", 0))
        self.assertGreater(best["signals"]["chat"], 0)
        self.assertTrue(best["start"] <= 39 <= best["end"], best)   # 46 s in chat = 39 s in the stream
        self.go()
        self.assertEqual(len(self.run.chat_calls), 1)   # resume: chat.done, no second download

    def test_no_chat_tool_warns_and_retries(self):
        self.chat_tool = None
        state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertIn("no chat", state["warnings"])
        self.assertTrue(all("chat" not in c["signals"] for c in state["candidates"]))
        self.chat_tool = Path("TDCLI.exe")   # installed later: the next run fetches the chat
        streams.save({**state, "status": "failed: test"}, self.data)
        state = self.go()
        self.assertNotIn("no chat", state["warnings"])
        self.assertEqual(len(self.run.chat_calls), 1)

    def test_chat_download_failure_warns_once(self):
        self.run.chat = None
        self.assertIn("no chat", self.go()["warnings"])
        self.assertEqual(self.go()["warnings"].count("no chat"), 1)
        self.assertEqual(len(self.run.chat_calls), 1)   # chat.done = none: not retried every run

    def go(self, vod_id="2001"):
        return vod.process(vod_id, http=self.http, run=self.run, transcribe=self.tr,
                           data_dir=self.data, notes_dir=self.notes)

    def work(self, vod_id="2001"):
        return streams.work_dir(vod_id)

    def test_full_run_reaches_candidates(self):
        seen = []
        real = streams.set_status

        def spy(state, status, *a, **kw):
            seen.append(status)
            return real(state, status, *a, **kw)

        with mock.patch.object(streams, "set_status", side_effect=spy):
            state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(seen, ["downloading", "transcribing", "signals", "candidates"])
        self.assertEqual(streams.load("2001", self.data), state)
        self.assertEqual(state["processor"], streams.this_pc())
        self.assertEqual((state["title"], state["date"], state["duration"]),
                         ("Hardcore Minecraft dag 12", "2026-11-02", 60))
        self.assertEqual(state["warnings"], [])
        self.assertEqual(len(state["curve"]), 6)
        self.assertGreaterEqual(len(state["candidates"]), 1)
        c = state["candidates"][0]
        self.assertEqual(c["id"], "c01")
        self.assertTrue({"start", "end", "peaks", "signals", "score", "text", "silences"} <= set(c))
        self.assertEqual(set(c["signals"]), {"audio", "words", "clips", "chat"})
        self.assertEqual(self.tr.calls[0]["language"], "nl")
        self.assertEqual(self.tr.calls[0]["model"], "large-v3-turbo")
        self.assertEqual(self.tr.calls[0]["duration"], 60)
        self.assertTrue((self.notes / "2026-11-02 2001.md").is_file())

    def test_accepts_a_url(self):
        self.assertEqual(self.go("https://www.twitch.tv/videos/2001?t=1h2m3s")["vod"], "2001")

    def test_resume_skips_done_steps(self):
        first = self.go()
        self.assertEqual((len(self.run.audio_calls), len(self.tr.calls)), (1, 1))
        again = self.go()
        self.assertEqual((len(self.run.audio_calls), len(self.tr.calls)), (1, 1))
        self.assertEqual(again["status"], "candidates")
        self.assertEqual(again["candidates"], first["candidates"])
        for name in ("clips.json", "signals.npz"):
            self.assertTrue((self.work() / name).exists(), name)

    def test_truncated_audio_is_downloaded_again(self):
        self.http = FakeHttp(duration="3m")   # the VOD is 180 s, the file on disk only 30 s: cut off
        self.go()
        self.assertEqual(len(self.run.audio_calls), 1)
        self.go()
        self.assertEqual(len(self.run.audio_calls), 2)

    def test_vod_gone_is_skipped(self):
        self.run.gone = True
        state = self.go()
        self.assertEqual(state["status"], "skipped: VOD gone")
        self.assertEqual(streams.load("2001", self.data)["status"], "skipped: VOD gone")
        self.assertEqual(self.tr.calls, [])
        self.assertIn("skipped: VOD gone", (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8"))
        self.assertEqual(len(self.run.audio_calls), 1)   # one try, no retry loop inside the run

    def test_failure_is_recorded_and_resumable(self):
        self.tr.fail = "boom"
        state = self.go()
        self.assertEqual(state["status"], "failed: boom")
        self.assertEqual(streams.load("2001", self.data)["status"], "failed: boom")
        self.tr.fail = None
        done = self.go()
        self.assertEqual(done["status"], "candidates")
        self.assertEqual(len(self.run.audio_calls), 1)   # the download was not repeated

    def test_system_exit_from_a_tool_is_a_failure_too(self):
        with mock.patch.object(vod.vodsignals, "word_series", side_effect=SystemExit("Command failed (1): x")):
            state = self.go()
        self.assertTrue(state["status"].startswith("failed: "), state["status"])
        self.assertIn("Command failed", state["status"])

    def test_existing_chat_files_are_reused(self):
        self.work().mkdir(parents=True, exist_ok=True)
        (self.work() / "chat.json").write_text("{}", encoding="utf-8")   # an older stream's chat: no comments
        (self.work() / "chat.done").write_text("ok", encoding="utf-8")
        state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(state["candidates"][0]["signals"]["chat"], 0.0)
        self.assertEqual(self.run.chat_calls, [])   # not downloaded again
        self.assertNotIn("no chat", state["warnings"])

    def test_cached_chat_array_is_not_read(self):
        import numpy as np
        first = self.go()
        file = self.work() / "signals.npz"
        with np.load(file) as z:
            arrays = {k: z[k] for k in z.files}
        arrays["chat"] = np.full(len(arrays["audio"]), 50.0)   # a cached chat array from before the change
        np.savez(file, **arrays)
        state = self.go()   # resumes: the cached signals.npz is read again; chat is rebuilt from chat.json
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(state["candidates"], first["candidates"])

    def test_no_twitch_keys_still_runs(self):
        self.keys = {}
        self.http = mock.Mock(side_effect=AssertionError("no Twitch call without keys"))
        state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(state["url"], "https://www.twitch.tv/videos/2001")
        self.assertEqual(state["warnings"], ["no viewer clips"])
        self.assertGreater(state["duration"], 25)   # taken from the downloaded audio
        self.assertTrue((self.notes / f"{state['date']} 2001.md").is_file())
        self.http.assert_not_called()

    def test_clip_api_failure_is_only_a_warning(self):
        self.http = FakeHttp(fail_clips=True)
        state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(state["title"], "Hardcore Minecraft dag 12")
        self.assertEqual(state["warnings"], ["no viewer clips"])
        self.assertFalse((self.work() / "clips.json").exists())   # not cached: the next run tries again
        # words alone stay under the peak threshold here, so there may be no candidate at all
        self.assertTrue(all(c["signals"]["clips"] == 0 for c in state["candidates"]))
        self.http = FakeHttp()
        state = self.go()
        self.assertEqual(state["warnings"], [])
        self.assertTrue((self.work() / "clips.json").exists())
        # the stale signals.npz from the first run must not hide the clips that arrived on the retry
        self.assertGreater(max(c["signals"]["clips"] for c in state["candidates"]), 0)

    def test_audio_alone_still_gives_candidates(self):
        """Without chat or viewer clips a loud moment is still found: audio and words carry the stream."""
        self.http, self.run = FakeHttp(fail_clips=True), FakeRun(self.tones / "burst30.wav")
        state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertTrue(state["candidates"])
        self.assertTrue(all(c["signals"]["clips"] == 0 for c in state["candidates"]))
        self.assertTrue(any(c["signals"]["audio"] > 0 and c["start"] <= 16 and c["end"] >= 12
                            for c in state["candidates"]))

    def test_viewer_clips_feed_the_signals(self):
        state = self.go()
        clips = json.loads((self.work() / "clips.json").read_text(encoding="utf-8"))
        self.assertEqual([c["id"] for c in clips], ["ClipWithOffset", "ClipFresh"])
        self.assertGreater(max(c["signals"]["clips"] for c in state["candidates"]), 0)

    def test_cpu_transcription_warns(self):
        self.tr.device = "cpu"
        self.assertEqual(self.go()["warnings"], ["transcribed on CPU"])
        self.assertEqual(self.go()["warnings"], ["transcribed on CPU"])   # also on resume, never doubled

    def test_audio_signal_failure_is_a_warning(self):
        with mock.patch.object(vod.vodsignals, "audio_series", side_effect=SystemExit("Command failed (1)")):
            state = self.go()
        self.assertEqual(state["status"], "candidates")
        self.assertEqual(state["warnings"], ["no audio signal"])
        self.assertNotIn("audio", state["candidates"][0]["signals"])

    def test_note_written_with_table(self):
        self.go()
        text = (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\ntype: stream\n"))
        for line in ('vod: "2001"', "date: 2026-11-02", 'status: "candidates"', "tags: [stream]"):
            self.assertIn(line, text)
        self.assertRegex(text, r"candidates: [1-9]")
        self.assertIn("# Hardcore Minecraft dag 12", text)
        self.assertIn("https://www.twitch.tv/videos/2001", text)
        self.assertIn("| time | length | source | score | strongest signal | first words |", text)

    def test_write_note_rows(self):
        state = {"vod": "42", "title": "Test | stream", "date": "2026-11-03", "status": "candidates",
                 "url": "https://www.twitch.tv/videos/42", "warnings": ["no chat"],
                 "candidates": [
                     {"id": "c01", "start": 3725.0, "end": 3815.4, "score": 4.25,
                      "signals": {"clips": 3.0, "chat": 5.5, "audio": 1.0, "words": 0.0},
                      "text": "dit is een heel lang verhaal over een creeper die ontploft naast mijn huis"},
                     {"id": "c02", "start": 59.0, "end": 100.0, "score": 2.1, "signals": {}, "text": "a | b"}]}
        path = vod.write_note(state, self.notes)
        self.assertEqual(path, self.notes / "2026-11-03 42.md")
        text = path.read_text(encoding="utf-8")
        self.assertIn("candidates: 2", text)
        self.assertIn("- no chat", text)
        self.assertIn("| [1:02:05](https://www.twitch.tv/videos/42?t=1h2m5s) | 0:01:30 | signals | 4.25 | chat | "
                      "dit is een heel lang verhaal over een... |", text)
        self.assertIn("| [0:00:59](https://www.twitch.tv/videos/42?t=0h0m59s) | 0:00:41 | signals | 2.10 |  | a \\| b |", text)   # a pipe in the text must not break the table
        state["status"] = "failed: boom"
        vod.write_note(state, self.notes)       # rewritten on each status change
        self.assertIn('status: "failed: boom"', path.read_text(encoding="utf-8"))

    def test_note_has_moments_and_skips(self):
        """Moments / Skipped sections appear only when the state has verdicts (Part C, approval ①)."""
        est = {"tiktok": {"low": 2000, "high": 4000, "vs_median": 1.5, "confidence": "low", "why": "w"},
               "youtube": {"low": 300, "high": 900, "vs_median": 0.9, "confidence": "low", "why": "w"}}
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "candidates",
                 "url": "https://www.twitch.tv/videos/42", "warnings": [],
                 "candidates": [{"id": "c01", "start": 3725.0, "end": 3815.4, "score": 4.25, "signals": {}, "text": "a"},
                                {"id": "c02", "start": 59.0, "end": 100.0, "score": 2.1, "signals": {}, "text": "b"},
                                {"id": "c03", "start": 900.0, "end": 950.0, "score": 1.0, "signals": {}, "text": "c"}]}
        path = vod.write_note(state, self.notes)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("## Moments", text)
        self.assertNotIn("## Skipped", text)
        state["status"] = "moments"
        state["moments"] = [
            {"id": "c02", "keep": True, "type": "reaction", "reason": "loud | funny", "hook": "h", "clip_length": 18,
             "estimate": {"tiktok": {**est["tiktok"], "low": 16000, "high": 24000}, "youtube": est["youtube"]},
             "rank": 2},
            {"id": "c01", "keep": True, "type": "fail", "reason": "big fail", "hook": "h", "clip_length": 19,
             "estimate": est, "rank": 1},
            {"id": "c03", "keep": False, "type": "chat interaction", "reason": "just chatting"}]
        vod.write_note(state, self.notes)
        text = path.read_text(encoding="utf-8")
        self.assertIn('status: "moments"', text)
        self.assertIn("## Moments", text)
        self.assertIn("| rank | time | type | TikTok | YouTube | reason |", text)
        self.assertLess(text.index("big fail"), text.index("loud \\| funny"))                # sorted by rank
        self.assertIn("| 1 | [1:02:05](https://www.twitch.tv/videos/42?t=1h2m5s) | fail | 2–4k | 300–900 | big fail |", text)
        self.assertIn("| 2 | [0:00:59](https://www.twitch.tv/videos/42?t=0h0m59s) | reaction | 16–24k | 300–900 | "
                      "loud \\| funny |", text)
        self.assertIn("## Skipped", text)
        self.assertIn("- [0:15:00](https://www.twitch.tv/videos/42?t=0h15m0s) chat interaction: just chatting", text)

    def test_note_shows_my_picks_only_once_there_are_some(self):
        """Approval ①: the Moments table gets a 'me' column (picked / skipped / -) from state["picks"]."""
        est = {"tiktok": {"low": 2000, "high": 4000, "vs_median": 1.5, "confidence": "low", "why": "w"},
               "youtube": {"low": 300, "high": 900, "vs_median": 0.9, "confidence": "low", "why": "w"}}
        kept = lambda cid, rank: {"id": cid, "keep": True, "type": "fail", "reason": "r", "hook": "h",
                                  "clip_length": 18, "estimate": est, "rank": rank}
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "moments", "warnings": [],
                 "candidates": [{"id": "c01", "start": 59.0, "end": 100.0, "score": 2.1, "signals": {}, "text": "a"}],
                 "moments": [kept("c01", 1), kept("c02", 2)], "picks": {}}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("| rank | time | type | TikTok | YouTube | reason |\n", text)   # no picks: as before
        state.update(status="picked", picks={"c01": "picked", "c02": "skipped"})
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("| rank | time | type | TikTok | YouTube | reason | me |", text)
        self.assertIn("| 1 | [0:00:59](https://www.twitch.tv/videos/42?t=0h0m59s) | fail | 2–4k | 300–900 | r | picked |", text)
        self.assertIn("| 2 | c02 | fail | 2–4k | 300–900 | r | skipped |", text)

    def test_write_note_moments_without_a_matching_candidate(self):
        """A verdict whose candidate vanished (reprocessed) still renders, without a link."""
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "moments", "warnings": [],
                 "candidates": [],
                 "moments": [{"id": "c09", "keep": False, "type": "other", "reason": "gone"}]}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("- c09 other: gone", text)

    def test_process_leaves_a_stream_with_moments_alone(self):
        """Ruling C1: a stream with verdicts is not redone (no download, no status change) ..."""
        self.go()
        state = streams.load("2001", self.data)
        state.update(moments=[{"id": "c01", "keep": False, "type": "other", "reason": "x"}], picks={"c01": "skipped"},
                     status="moments")
        streams.save(state, self.data)
        calls = (len(self.run.calls), len(self.tr.calls))
        again = self.go()
        self.assertEqual((len(self.run.calls), len(self.tr.calls)), calls)
        self.assertEqual(again, state)
        self.assertEqual(streams.load("2001", self.data), state)
        self.assertFalse((self.work() / vod.LOCK).exists())

    def test_process_with_moments_releases_the_lock_launch_took(self):
        """Ruling C11: launch() has written run.lock (its pid, or the child's) before process() starts; the early
        return for a stream with moments must not leave it behind."""
        self.go()
        state = streams.load("2001", self.data)
        state.update(moments=[{"id": "c01", "keep": False, "type": "other", "reason": "x"}], status="moments")
        streams.save(state, self.data)
        lock = self.work() / vod.LOCK
        for pid in (os.getppid(), os.getpid()):
            vod._write_lock(lock, pid)
            self.assertEqual(self.go(), state)
            self.assertFalse(lock.exists(), pid)
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        vod._write_lock(lock, other.pid)   # a live run of somebody else keeps its lock
        self.go()
        self.assertTrue(lock.exists())

    def test_process_stamps_the_processor_before_the_first_status(self):
        """Ruling B11: the other PC must see who runs this stream from the first save on, not only at the end."""
        seen = []
        real = streams.set_status

        def spy(state, status, *a, **kw):
            seen.append((status, state.get("processor")))
            return real(state, status, *a, **kw)

        with mock.patch.object(streams, "set_status", side_effect=spy), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "Desktop-A"}):
            self.go()
        self.assertEqual(seen[0], ("downloading", "DESKTOP-A"))
        self.assertEqual(streams.load("2001", self.data)["processor"], "DESKTOP-A")

    def test_process_reprocess_clears_the_verdicts(self):
        """... unless it is run with reprocess: moments, picks, mode, condensed go; the intake runs again."""
        self.go()
        state = streams.load("2001", self.data)
        state.update(moments=[{"id": "c01", "keep": False, "type": "other", "reason": "x"}], picks={"c01": "skipped"},
                     mode="pick", condensed=True, status="moments")
        streams.save(state, self.data)
        again = vod.process("2001", http=self.http, run=self.run, transcribe=self.tr, data_dir=self.data,
                            notes_dir=self.notes, reprocess=True)
        self.assertEqual(again["status"], "candidates")
        for key in ("moments", "picks", "mode", "condensed"):
            self.assertNotIn(key, again)
        self.assertEqual(streams.load("2001", self.data), again)
        self.assertGreaterEqual(len(again["candidates"]), 1)
        self.assertNotIn("## Moments", (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8"))

    def test_process_marks_transcript_required(self):
        self.assertIs(self.go()["transcript_required"], True)

    def test_reprocess_keeps_extra_spans(self):
        """Project 2: Claude's transcript spans survive a new intake (re-reading costs ~60k tokens); one that now
        overlaps a signal candidate by more than half goes."""
        learn = self.dir / "learn"
        with mock.patch("learning.DIR", learn):
            first = self.go()
            c01 = first["candidates"][0]
            state = streams.load("2001", self.data)
            state["candidates"] += [
                {"id": "x01", "start": 40.0, "end": 50.0, "peaks": [], "signals": {}, "score": -1.0, "text": "",
                 "silences": [], "source": "transcript", "why": "late joke", "near": None, "would_rank": 0},
                {"id": "x02", "start": c01["start"], "end": c01["end"], "peaks": [], "signals": {}, "score": -1.0,
                 "text": "", "silences": [], "source": "transcript", "why": "same", "near": None, "would_rank": 0}]
            state.update(x_last=2, transcript_read={"at": 1, "pages": 1, "added": 2}, status="moments",
                         moments=[{"id": "x01", "keep": True}])
            streams.save(state, self.data)
            again = vod.process("2001", http=self.http, run=self.run, transcribe=self.tr, data_dir=self.data,
                                notes_dir=self.notes, reprocess=True)
        ids = [c["id"] for c in again["candidates"]]
        self.assertIn("x01", ids)
        self.assertNotIn("x02", ids)
        x01 = next(c for c in again["candidates"] if c["id"] == "x01")
        self.assertEqual((x01["why"], x01["source"]), ("late joke", "transcript"))
        self.assertNotEqual(x01["score"], -1.0)
        self.assertGreaterEqual(x01["would_rank"], 1)
        self.assertEqual(again["x_last"], 2)
        self.assertEqual(again["transcript_read"], {"at": 1, "pages": 1, "added": 2})
        self.assertNotIn("moments", again)
        rows = (learn / "2001.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), len(again["candidates"]))

    def test_resume_keeps_extra_spans(self):
        """A plain run on a stream without verdicts rebuilds the candidates too: the x spans stay."""
        with mock.patch("learning.DIR", self.dir / "learn"):
            self.go()
            state = streams.load("2001", self.data)
            state["candidates"].append({"id": "x01", "start": 40.0, "end": 50.0, "peaks": [], "signals": {},
                                        "score": 0.0, "text": "", "silences": [], "source": "transcript",
                                        "why": "w"})
            streams.save(state, self.data)
            again = self.go()
        self.assertIn("x01", [c["id"] for c in again["candidates"]])

    def test_note_source_column(self):
        state = {"vod": "43", "title": "t", "date": "2026-11-03", "status": "candidates", "warnings": [],
                 "candidates": [{"id": "c01", "start": 10.0, "end": 40.0, "score": 2.0, "signals": {}, "text": "a"},
                                {"id": "x01", "start": 60.0, "end": 90.0, "score": 0.5, "signals": {}, "text": "b",
                                 "source": "transcript"}]}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("| 0:00:30 | signals | 2.00 |", text)
        self.assertIn("| 0:00:30 | transcript | 0.50 |", text)

    def test_reprocess_refused_after_fetch_started(self):
        self.go()
        for status in streams.PAST_PICKED:
            with self.subTest(status=status):
                state = streams.load("2001", self.data)
                state.update(moments=[{"id": "c01", "keep": True, "type": "other", "reason": "x"}],
                             picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}}, status=status)
                streams.save(state, self.data)
                calls = len(self.run.calls)
                again = vod.process("2001", http=self.http, run=self.run, transcribe=self.tr, data_dir=self.data,
                                    notes_dir=self.notes, reprocess=True)
                self.assertEqual(again, state)
                self.assertEqual(streams.load("2001", self.data), state)
                self.assertEqual(len(self.run.calls), calls)
                self.assertFalse((self.work() / vod.LOCK).exists())
        buf = io.StringIO()
        with mock.patch.object(vod, "lower_priority"), mock.patch.object(vod, "process", return_value=state),              contextlib.redirect_stdout(buf):
            self.assertEqual(vod.main(["process", "2001", "--reprocess"]), 1)
        self.assertIn("the fetch of 2001 has started", buf.getvalue())

    def test_note_lists_clips(self):
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "editing", "warnings": [],
                 "candidates": [{"id": "c01", "start": 3725.0, "end": 3800.0, "score": 1.0}],
                 "clips": {"c01": {"state": "fetched", "inbox": "inbox/2026-11-03-42-c01.mp4", "offset": 3722},
                           "c02": {"state": "retry", "reason": "HTTP Error 503"}}}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("## Clips", text)
        self.assertIn("| c01 | 1:02:05 | fetched | inbox/2026-11-03-42-c01.mp4 |  |", text)
        self.assertIn("| c02 | - | retry | - | HTTP Error 503 |", text)
        state.pop("clips")
        self.assertNotIn("## Clips", vod.write_note(state, self.notes).read_text(encoding="utf-8"))

    def test_note_lists_versions_and_feedback(self):
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "previews", "warnings": [],
                 "candidates": [{"id": "c01", "start": 3725.0, "end": 3800.0, "score": 1.0}],
                 "clips": {"c01": {"state": "feedback", "inbox": "inbox/2026-11-03-42-c01.mp4", "plan": "c01.json",
                                   "sound_tip": "the 'oh no' sound",
                                   "versions": [{"v": 1, "file": "clip-v1.mp4", "plan": "c01.json", "pc": "LAPTOP",
                                                 "at": "2026-11-04T10:00:00.000Z"},
                                                {"v": 2, "file": "clip-v2.mp4", "plan": "c01.json", "pc": "HOMEPC",
                                                 "at": "2026-11-04T11:00:00.000Z"}],
                                   "feedback": [{"version": 2, "text": "cut the\nintro", "at": "2026-11-04T11:05:00.000Z"}]},
                           "c02": {"state": "rejected", "reject_reason": "not funny"},
                           "c03": {"state": "done", "output": "output/other.mp4", "approved": 1,
                                   "versions": [{"v": 1, "file": "other-v1.mp4", "plan": "c03.json", "pc": "LAPTOP",
                                                 "at": "2026-11-04T09:00:00.000Z"}]}}}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        for want in ("### c01", "- versions: v1 `clip-v1.mp4` (LAPTOP, 2026-11-04T10:00:00.000Z), "
                                "v2 `clip-v2.mp4` (HOMEPC, 2026-11-04T11:00:00.000Z)",
                     "- feedback on v2 (2026-11-04T11:05:00.000Z): cut the intro", "- sound tip: the 'oh no' sound",
                     "### c02", "- rejected: not funny", "### c03", "- output: output/other.mp4 (v1 approved)"):
            self.assertIn(want, text)
        self.assertLess(text.index("## Clips"), text.index("### c01"))
        self.assertLess(text.index("### c03"), text.index("## Candidates"))
        state["clips"] = {"c01": {"state": "fetched", "inbox": "inbox/x.mp4"}}   # nothing to add for a plain clip
        self.assertNotIn("###", vod.write_note(state, self.notes).read_text(encoding="utf-8"))

    def test_note_shows_pick(self):
        state = {"vod": "42", "title": "T", "date": "2026-11-03", "status": "previews", "warnings": [],
                 "candidates": [{"id": "c01", "start": 3725.0, "end": 3800.0, "score": 1.0}],
                 "clips": {"c01": {"state": "feedback", "inbox": "inbox/x.mp4", "plan": "c01.json",
                                   "plan_b": "c01.b.json",
                                   "pick": {"round": 1, "chosen": "b", "chosen_v": 2, "differs": ["hook", "zooms"]},
                                   "versions": [{"v": 1, "file": "c-v1.mp4", "variant": "a", "pair": 1, "pc": "L",
                                                 "at": "t"},
                                                {"v": 2, "file": "c-v2.mp4", "variant": "b", "pair": 1, "pc": "L",
                                                 "at": "t"}],
                                   "feedback": [{"version": 2, "text": "again", "at": "t2", "variants": ["b"]}]}}}
        text = vod.write_note(state, self.notes).read_text(encoding="utf-8")
        self.assertIn("- picked: B (hook, zooms)", text)
        self.assertIn("v1 A `c-v1.mp4`", text)
        self.assertIn("v2 B `c-v2.mp4`", text)
        self.assertIn("- feedback on v2 (t2): again [variant b]", text)

    def test_cli_process_reprocess_flag(self):
        seen = []

        def fake_process(v, **kw):
            seen.append((v, kw.get("reprocess", False)))
            return {"status": "candidates", "candidates": []}

        with mock.patch.object(vod, "lower_priority"), mock.patch.object(vod, "process", side_effect=fake_process), \
             contextlib.redirect_stdout(io.StringIO()):
            vod.main(["process", "2001"])
            vod.main(["process", "2001", "--reprocess"])
        self.assertEqual(seen, [("2001", False), ("2001", True)])

    def test_cli_process_hints_at_reprocess_for_a_stream_with_moments(self):
        state = {"status": "moments", "candidates": [], "moments": [{"id": "c01"}]}
        buf = io.StringIO()
        with mock.patch.object(vod, "lower_priority"), mock.patch.object(vod, "process", return_value=state), \
             contextlib.redirect_stdout(buf):
            self.assertEqual(vod.main(["process", "2001"]), 0)
        self.assertIn("--reprocess", buf.getvalue())

    @unittest.skipUnless(sys.platform == "win32", "Windows priority classes")
    def test_lower_priority_sets_below_normal(self):
        code = ("import sys, ctypes; sys.path.insert(0, sys.argv[1]); import vod; vod.lower_priority(); "
                "k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p; "
                "k.GetPriorityClass.argtypes = [ctypes.c_void_p]; "
                "print(k.GetPriorityClass(k.GetCurrentProcess()))")
        out = subprocess.run([sys.executable, "-c", code, str(HERE.parent / "scripts")],
                             capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), str(0x4000))

    def test_lower_priority_is_a_noop_off_windows(self):
        with mock.patch.object(vod.sys, "platform", "linux"):
            self.assertIsNone(vod.lower_priority())

    def test_cli_process_lowers_priority_first(self):
        order = []

        def fake_process(v, **kw):
            order.append(("process", v))
            return {"status": "candidates", "candidates": []}

        with mock.patch.object(vod, "lower_priority", side_effect=lambda: order.append("prio")), \
             mock.patch.object(vod, "process", side_effect=fake_process), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vod.main(["process", "https://www.twitch.tv/videos/2001"]), 0)
        self.assertEqual(order, ["prio", ("process", "2001")])
        with mock.patch.object(vod, "lower_priority"), \
             mock.patch.object(vod, "process", return_value={"status": "failed: boom", "candidates": []}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vod.main(["process", "2001"]), 1)

    def test_cli_without_std_streams_logs_to_run_log(self):
        # a detached child (pythonw / no console) has sys.stdout = sys.stderr = None; huggingface_hub's tqdm bars
        # write to sys.stderr while WhisperModel loads, which crashed the run
        seen = {}

        def fake_process(v, **kw):
            seen["env"] = (os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS"), os.environ.get("TQDM_DISABLE"))
            seen["streams"] = (sys.stdout, sys.stderr)
            sys.stderr.write("\rFetching 4 files:  50%|#####     | 2/4\n")   # what tqdm does
            sys.stderr.flush()
            return {"status": "candidates", "candidates": []}

        env = {k: v for k, v in os.environ.items() if k not in ("HF_HUB_DISABLE_PROGRESS_BARS", "TQDM_DISABLE")}
        with mock.patch.object(common, "TEMP", self.dir / "temp"), mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None), \
             mock.patch.object(vod, "lower_priority"), mock.patch.object(vod, "process", side_effect=fake_process):
            log = streams.work_dir("2001") / "run.log"
            try:
                code = vod.main(["process", "2001"])
            finally:
                opened = (sys.stdout, sys.stderr)
            for f in set(opened):
                if f is not None:
                    f.close()
        self.assertEqual(code, 0)
        self.assertEqual(seen["env"], ("1", "1"))
        self.assertTrue(all(s is not None for s in seen["streams"]))
        text = log.read_text(encoding="utf-8")
        self.assertIn("Fetching 4 files", text)
        self.assertIn("2001: candidates", text)


def dead_pid():
    """The pid of a process that has ended."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class Launch(unittest.TestCase):
    """launch(): per-VOD lock in work_dir (with the run's pid), hidden-console low-priority Popen whose output goes
    to work_dir/run.log; process() removes only its own lock."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        p = mock.patch.object(common, "TEMP", self.dir / "temp")
        p.start()
        self.addCleanup(p.stop)
        self.popens = []
        self.child_pid = os.getpid()   # a live pid; process() in this test process then sees the lock as its own

    def tearDown(self):
        self.tmp.cleanup()

    def popen(self, args, **kw):
        self.popens.append((list(args), kw))
        return mock.Mock(pid=self.child_pid)

    def lock(self, vod_id="2001"):
        return streams.work_dir(vod_id) / "run.lock"

    def write_lock(self, pid, vod_id="2001", t=1_000_000.0):
        self.lock(vod_id).write_text(json.dumps({"pid": pid, "time": int(t)}), encoding="utf-8")
        os.utime(self.lock(vod_id), (t, t))

    def lock_pid(self, vod_id="2001"):
        return json.loads(self.lock(vod_id).read_text(encoding="utf-8"))["pid"]

    def test_launch_lock_and_stale_lock(self):
        self.assertTrue(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        self.assertTrue(self.lock().is_file())
        self.assertEqual(self.lock_pid(), self.child_pid)   # the child's pid, written after the spawn
        args, kw = self.popens[0]
        self.assertEqual(args[1:], [str(common.ROOT / "scripts" / "vod.py"), "process", "2001"])
        self.assertEqual(kw["cwd"], common.ROOT)
        self.assertTrue(kw["close_fds"])
        # locked: nothing starts
        self.assertFalse(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        self.assertEqual(len(self.popens), 1)
        # a live lock under 6 h old still counts, one over 6 h is stale: taken over
        os.utime(self.lock(), (1_000_000.0 - 5 * 3600, 1_000_000.0 - 5 * 3600))
        self.assertFalse(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        os.utime(self.lock(), (1_000_000.0 - 7 * 3600, 1_000_000.0 - 7 * 3600))
        self.assertTrue(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        self.assertEqual(len(self.popens), 2)
        self.assertTrue(self.lock().is_file())

    def test_launch_other_script(self):
        self.assertTrue(vod.launch("2001", popen=self.popen, script="fetch.py", args=("run",)))
        args, _ = self.popens[0]
        self.assertEqual(args[1:], [str(common.ROOT / "scripts" / "fetch.py"), "run", "2001"])
        self.assertEqual(self.lock_pid(), self.child_pid)   # the same run.lock

    def test_launch_hidden_console_flags(self):
        self.assertTrue(vod.launch("2001", popen=self.popen))
        args, kw = self.popens[0]
        # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS | CREATE_NEW_PROCESS_GROUP, never DETACHED_PROCESS (which
        # makes Windows ignore CREATE_NO_WINDOW and gives every ffmpeg child its own visible console)
        self.assertEqual(kw["creationflags"], 0x08000000 | 0x4000 | 0x00000200)
        self.assertFalse(kw["creationflags"] & 0x00000008)
        self.assertNotEqual(Path(args[0]).name.lower(), "pythonw.exe")

    def test_launch_sends_output_to_run_log(self):
        self.assertTrue(vod.launch("2001", popen=self.popen))
        _, kw = self.popens[0]
        self.assertEqual(Path(kw["stdout"].name), streams.work_dir("2001") / "run.log")
        self.assertTrue(kw["stdout"].closed)   # the parent's handle is closed after the spawn
        self.assertEqual(kw["stderr"], subprocess.STDOUT)
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)
        self.assertEqual(kw["env"]["HF_HUB_DISABLE_PROGRESS_BARS"], "1")
        self.assertEqual(kw["env"]["TQDM_DISABLE"], "1")
        self.assertEqual(kw["env"]["PATH"], os.environ["PATH"])   # the rest of the environment is passed on
        # appended, never truncated: an earlier run's log stays
        self.lock().unlink()
        (streams.work_dir("2001") / "run.log").write_text("earlier run\n", encoding="utf-8")
        self.assertTrue(vod.launch("2001", popen=self.popen))
        self.assertIn("earlier run", (streams.work_dir("2001") / "run.log").read_text(encoding="utf-8"))

    def test_dead_pid_lock_is_stale(self):
        streams.work_dir("2001")
        self.write_lock(dead_pid(), t=1_000_000.0)   # fresh by time, but its process is gone (crash, reboot)
        self.assertFalse(vod.is_running(streams.work_dir("2001"), now=lambda: 1_000_000.0))
        self.assertTrue(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        self.assertEqual(self.lock_pid(), self.child_pid)

    def test_live_pid_lock_blocks(self):
        streams.work_dir("2001")
        self.write_lock(os.getpid(), t=1_000_000.0)
        self.assertTrue(vod.is_running(streams.work_dir("2001"), now=lambda: 1_000_000.0))
        self.assertFalse(vod.launch("2001", popen=self.popen, now=lambda: 1_000_000.0))
        self.assertEqual(self.popens, [])
        self.assertFalse(vod.is_running(streams.work_dir("2002")))   # no lock at all

    def test_pid_alive(self):
        self.assertTrue(vod._pid_alive(os.getpid()))
        self.assertFalse(vod._pid_alive(dead_pid()))

    def test_process_keeps_a_foreign_lock(self):
        # a manual `vod.py process` while a detached run holds the lock must not remove that run's lock
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        streams.work_dir("3005")
        self.write_lock(other.pid, vod_id="3005", t=time.time())
        with mock.patch.object(vod.credentials, "get", return_value={}):
            vod.process("3005", http=mock.Mock(), run=lambda a, **kw: cp(a, 1, "Video does not exist"),
                        data_dir=self.dir / "d", notes_dir=self.dir / "n")
        self.assertTrue(self.lock("3005").is_file())
        self.assertEqual(self.lock_pid("3005"), other.pid)

    def test_process_claims_the_launchers_lock(self):
        # launch() writes the child's pid right after the spawn; should the child get there first, the lock still
        # holds the launcher's (its parent's) pid: the child takes it over and removes it at the end
        streams.work_dir("3006")
        self.write_lock(os.getppid(), vod_id="3006", t=time.time())
        seen = []

        def run(a, **kw):
            seen.append(self.lock_pid("3006"))
            return cp(a, 1, "Video does not exist")

        with mock.patch.object(vod.credentials, "get", return_value={}):
            vod.process("3006", http=mock.Mock(), run=run, data_dir=self.dir / "d", notes_dir=self.dir / "n")
        self.assertEqual(seen, [os.getpid()])
        self.assertFalse(self.lock("3006").exists())

    def test_launch_other_vod_is_not_locked(self):
        self.assertTrue(vod.launch("2001", popen=self.popen))
        self.assertTrue(vod.launch("2002", popen=self.popen))

    def test_launch_popen_failure_removes_lock(self):
        def boom(args, **kw):
            raise OSError("cannot start")

        self.assertFalse(vod.launch("2001", popen=boom))
        self.assertFalse(self.lock().exists())
        self.assertTrue(vod.launch("2001", popen=self.popen))   # not stuck behind a dead lock

    def test_python_is_the_console_interpreter(self):
        fake = self.dir / "pythonw.exe"
        fake.write_bytes(b"")
        self.assertEqual(vod._console_python(exe=str(fake)), str(fake))   # no python.exe next to it
        (self.dir / "python.exe").write_bytes(b"")
        self.assertEqual(vod._console_python(exe=str(fake)), str(self.dir / "python.exe"))
        self.assertEqual(vod._console_python(exe=str(self.dir / "python.exe")), str(self.dir / "python.exe"))

    def test_process_removes_lock_whatever_the_outcome(self):
        for outcome in ("gone", "crash"):
            with self.subTest(outcome=outcome):
                vod_id = {"gone": "3002", "crash": "3003"}[outcome]
                self.assertTrue(vod.launch(vod_id, popen=self.popen))
                self.assertTrue(self.lock(vod_id).is_file())
                if outcome == "crash":
                    run = mock.Mock(side_effect=KeyboardInterrupt)
                else:
                    run = lambda a, **kw: cp(a, 1, "ERROR: Video does not exist")   # noqa: E731
                with mock.patch.object(vod.credentials, "get", return_value={}):
                    if outcome == "crash":
                        with self.assertRaises(KeyboardInterrupt):
                            vod.process(vod_id, http=mock.Mock(), run=run, data_dir=self.dir / "d",
                                        notes_dir=self.dir / "n")
                    else:
                        vod.process(vod_id, http=mock.Mock(), run=run, data_dir=self.dir / "d",
                                    notes_dir=self.dir / "n")
                self.assertFalse(self.lock(vod_id).exists())

    def test_process_without_a_lock_is_fine(self):
        with mock.patch.object(vod.credentials, "get", return_value={}):
            state = vod.process("3004", http=mock.Mock(), run=lambda a, **kw: cp(a, 1, "Video does not exist"),
                                data_dir=self.dir / "d", notes_dir=self.dir / "n")
        self.assertEqual(state["status"], "skipped: VOD gone")


class CheckHttp(FakeHttp):
    """FakeHttp plus the 'streams' endpoint (live or offline)."""

    def __init__(self, live=False, **kw):
        super().__init__(**kw)
        self.live = live

    def __call__(self, method, url, params=None, **kw):
        if url.rsplit("/", 1)[-1] == "streams":
            self.calls.append((method, url, dict(params or {})))
            return fixture("twitch_streams_live.json" if self.live else "twitch_streams_offline.json")
        return super().__call__(method, url, params=params, **kw)


class Check(unittest.TestCase):
    """check(): the hourly look for new VODs (Review Focus 1 and 2)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = self.dir / "data"
        self.keys = dict(KEYS)
        self.started, self.start_result = [], True
        self.put = mock.Mock()
        env = mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"})
        env.start()
        self.addCleanup(env.stop)
        for p in (mock.patch.object(vod.credentials, "get", side_effect=lambda name: self.keys),
                  mock.patch.object(vod.credentials, "put", self.put)):
            p.start()
            self.addCleanup(p.stop)
        self.settings(processor="LAPTOP", since="2026-11-01T00:00:00Z")

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self, **values):
        streams.save_settings(values, self.data)

    def start(self, vod_id):
        self.started.append(vod_id)
        return self.start_result

    def check(self, http=None):
        return vod.check(http=http or CheckHttp(), start=self.start, data_dir=self.data)

    def test_check_not_processor_does_nothing(self):
        http = CheckHttp()
        for name, processor in (("other PC", "HOMEPC"), ("unset", "")):
            with self.subTest(name):
                self.settings(processor=processor)
                self.assertEqual(self.check(http), [])
        self.assertEqual(self.started, [])
        self.assertEqual(http.calls, [])   # not even a Twitch request
        self.assertEqual(streams.all_streams(self.data), [])

    def test_check_without_twitch_keys_does_nothing(self):
        self.keys = {}
        http = CheckHttp()
        self.assertEqual(self.check(http), [])
        self.assertEqual(self.started, [])
        self.assertEqual(http.calls, [])

    def test_check_live_waits(self):
        """Review Focus 1: Twitch lists the running broadcast as an archive VOD; wait until offline."""
        self.assertEqual(self.check(CheckHttp(live=True)), [])
        self.assertEqual(self.started, [])
        self.assertEqual(streams.all_streams(self.data), [])
        self.assertEqual(self.check(CheckHttp(live=False)), ["2001"])   # offline: now it starts

    def test_check_ignores_backlog_before_since(self):
        """Review Focus 2: only VODs created after turning it on start; 2002 (30 Oct) is backlog."""
        self.assertEqual(self.check(), ["2001"])
        self.assertEqual(self.started, ["2001"])
        self.assertIsNone(streams.load("2002", self.data))
        # since right on the VOD's created_at still counts (>=), one second later does not
        os.remove(self.data / "2001.json")
        self.settings(since="2026-11-02T19:00:00Z")
        self.assertEqual(self.check(), ["2001"])
        os.remove(self.data / "2001.json")
        self.settings(since="2026-11-02T19:00:01Z")
        self.assertEqual(self.check(), [])

    def test_check_empty_since_starts_nothing(self):
        """Turning it on must not process the backlog: no 'since' yet means nothing qualifies."""
        self.settings(since="")
        self.assertEqual(self.check(), [])
        self.assertEqual(self.started, [])
        self.assertEqual(streams.all_streams(self.data), [])

    def test_check_starts_new_once(self):
        self.assertEqual(self.check(), ["2001"])
        saved = streams.load("2001", self.data)
        self.assertEqual(saved["status"], "new")
        self.assertEqual(saved["title"], "Hardcore Minecraft dag 12")
        self.assertEqual(saved["duration"], 60)   # FakeHttp cuts the VOD to "1m"
        self.assertEqual(self.check(), [])   # second call starts nothing
        self.assertEqual(self.started, ["2001"])

    def test_check_never_restarts_skipped_or_failed(self):
        for status in ("skipped: VOD gone", "failed: network down", "candidates"):
            with self.subTest(status):
                state = streams.new_state({"id": "2001", "title": "x", "created_at": "2026-11-02T19:00:00Z",
                                           "duration": 60, "url": ""})
                streams.set_status(state, status, self.data)
                self.assertEqual(self.check(), [])
        self.assertEqual(self.started, [])

    def test_check_start_refused_retries_next_hour(self):
        """launch() False (locked or Popen failed) on a fresh state: the empty 'new' state goes, so the
        next hourly check tries again instead of never starting that VOD."""
        self.start_result = False
        self.assertEqual(self.check(), [])
        self.assertIsNone(streams.load("2001", self.data))
        self.start_result = True
        self.assertEqual(self.check(), ["2001"])
        self.assertEqual(self.started, ["2001", "2001"])

    def test_check_twitch_error_is_quiet(self):
        def down(*a, **kw):
            raise PlatformError("HTTP 500: Twitch is down")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(self.check(down), [])
        self.assertEqual(buf.getvalue(), "")
        self.assertEqual(self.started, [])

    def test_check_saves_refreshed_token(self):
        self.keys = {**KEYS, "access_token": "", "token_expires_at": 0}

        class TokenHttp(CheckHttp):
            def __call__(self, method, url, params=None, **kw):
                if url.endswith("/token"):
                    return {"access_token": "fresh", "expires_in": 5000000}
                return super().__call__(method, url, params=params, **kw)

        self.assertEqual(self.check(TokenHttp()), ["2001"])
        self.put.assert_called()
        self.assertEqual(self.put.call_args.args[0], "twitch")
        self.assertEqual(self.put.call_args.kwargs["access_token"], "fresh")


if __name__ == "__main__":
    unittest.main()
