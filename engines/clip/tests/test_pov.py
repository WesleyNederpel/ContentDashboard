"""pov: the real moment of a clip and the friend's VOD window."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))

import pov  # noqa: E402
from platforms import twitch  # noqa: E402
from test_twitch import NOW, FakeTwitch, creds  # noqa: E402
import fetch  # noqa: E402
import vod as vodlib  # noqa: E402
from test_fetch import FakeRun, fake_probe  # noqa: E402

T0 = twitch._ts("2026-11-02T20:00:00Z")


class Pov(unittest.TestCase):
    def test_clip_id_from_link_forms(self):
        for text in ("https://clips.twitch.tv/ClipMine?t=5", "https://www.twitch.tv/wesley/clip/ClipMine?filter=clips#x",
                     "m.twitch.tv/wesley/clip/ClipMine", "ClipMine"):
            self.assertEqual(pov.clip_id_from(text), "ClipMine", text)
        with self.assertRaises(ValueError):
            pov.clip_id_from("https://www.twitch.tv/videos/1")

    def test_moment_from_vod_offset(self):
        m = pov.moment(creds(), "ClipMine", http=FakeTwitch(), now=lambda: NOW)
        self.assertEqual(m, {"clip": "ClipMine", "t": T0 + 5025, "duration": 28.4, "approx": False})

    def test_moment_fresh_clip_is_approx(self):
        m = pov.moment(creds(), "ClipFresh", http=FakeTwitch(), now=lambda: NOW)
        self.assertEqual(m["t"], twitch._ts("2026-11-02T21:24:10Z") - 28.4)
        self.assertTrue(m["approx"])

    def test_moment_fresh_clip_uses_the_given_vod_time(self):
        m = pov.moment(creds(), "ClipFresh", http=FakeTwitch(), now=lambda: NOW, given={"vod": "3001", "at": 5025})
        self.assertEqual(m, {"clip": "ClipFresh", "t": T0 + 5025, "duration": 28.4, "approx": False})

    def test_moment_given_time_as_hms(self):
        m = pov.moment(creds(), "ClipFresh", http=FakeTwitch(), now=lambda: NOW, given={"vod": "3001", "at": "1:23:45"})
        self.assertEqual(m["t"], T0 + 5025)

    def test_moment_given_unknown_vod_raises(self):
        with self.assertRaisesRegex(pov.PovError, 'clip_vod: VOD 9999 not found'):
            pov.moment(creds(), "ClipFresh", http=FakeTwitch(), now=lambda: NOW, given={"vod": "9999", "at": 60})

    def test_moment_unknown_clip_raises(self):
        with self.assertRaisesRegex(pov.PovError, "Twitch clip Nope not found"):
            pov.moment(creds(), "Nope", http=FakeTwitch(), now=lambda: NOW)

    def _vods(self):
        return twitch.latest_vods({**creds(), "login": "vriend"}, FakeTwitch(friend=True), lambda: NOW, None, first=100)

    def test_find_vod_picks_covering_archive(self):
        t = twitch._ts("2026-11-02T21:00:00Z")
        vod, offset = pov.find_vod(self._vods(), t)
        self.assertEqual(vod["id"], "4001")
        self.assertEqual(offset, t - twitch._ts("2026-11-02T19:30:00Z"))

    def test_find_vod_none_when_not_streaming(self):
        self.assertIsNone(pov.find_vod(self._vods(), twitch._ts("2026-11-03T12:00:00Z")))

    def test_window_clamped_to_vod(self):
        self.assertEqual(pov.window(4, 20, 1000), (0, 34))
        self.assertEqual(pov.window(990, 20, 1000), (980, 1000))
        self.assertEqual(pov.window(500, 20, 1000), (490, 530))


class Window(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        p = mock.patch.object(fetch, "probe", fake_probe)
        p.start()
        self.addCleanup(p.stop)

    def test_paths(self):
        self.assertEqual(pov.paths("ClipMine", "vriend", self.dir),
                         (self.dir / "ClipMine-vriend.mp4", self.dir / "ClipMine-vriend.json"))

    def test_fetch_window_moves_complete_file(self):
        run = FakeRun()
        dest = self.dir / "ClipMine-vriend.mp4"
        self.assertEqual(pov.fetch_window("4001", 100, 148.4, dest, run=run), dest)
        self.assertTrue(dest.is_file())
        self.assertEqual(len(run.calls), 1)
        self.assertIn("*100.000-148.400", run.calls[0])
        self.assertEqual(Path(run.calls[0][run.calls[0].index("-o") + 1]), self.dir / "tmp" / dest.name)
        self.assertFalse((self.dir / "tmp" / dest.name).exists())

    def test_fetch_window_cached_no_run(self):
        dest = self.dir / "ClipMine-vriend.mp4"
        dest.write_text("48.4", encoding="utf-8")
        run = FakeRun()
        self.assertEqual(pov.fetch_window("4001", 100, 148.4, dest, run=run), dest)
        self.assertEqual(run.calls, [])

    def test_fetch_window_vod_gone(self):
        dest = self.dir / "ClipMine-vriend.mp4"
        run = FakeRun(fail={"ClipMine-vriend": "ERROR: This video is only available to subscribers"})
        with self.assertRaises(vodlib.VodGone):
            pov.fetch_window("4001", 100, 148.4, dest, run=run)
        self.assertFalse(dest.exists())


MEASURED = {"offset": 10.4, "confidence": 9.1, "method": "two voices", "lags": {"me": 10.52, "them": 10.28},
            "sure": True}
AT = (T0 + 5025) - twitch._ts("2026-11-02T19:30:00Z")   # my clip's first frame in the friend's VOD 4001


class FakeMeasure:
    def __init__(self, result=None):
        self.calls = []
        self.result = dict(result or MEASURED)

    def __call__(self, clip_path, pov_path, my_lines, their_lines, expected, pad=None):
        self.calls.append({"clip": str(clip_path), "pov": pov_path, "mine": my_lines, "theirs": their_lines,
                           "expected": expected, "pad": pad})
        return dict(self.result)


class NoNetwork:
    def __call__(self, *a, **kw):
        raise AssertionError("no network expected")


class Prepare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        p = mock.patch.object(fetch, "probe", fake_probe)
        p.start()
        self.addCleanup(p.stop)
        self.http, self.run, self.measure = FakeTwitch(friend=True), FakeRun(), FakeMeasure()

    def plan(self, **extra):
        segs = [{"src": "inbox/a.mp4", "start": 2.0, "end": 6.0, "pov": "Vriend"},
                {"src": "inbox/a.mp4", "start": 6.0, "end": 9.0},
                {"src": "inbox/a.mp4", "start": 9.0, "end": 12.0, "pov": "vriend", "audio": "pov"}]
        return {"clip_url": "https://clips.twitch.tv/ClipMine", "segments": segs, **extra}

    def go(self, plan, found=None, creds_=creds, http=None, run=None, measure=None, folder=None):
        return pov.prepare(plan, found, creds=creds_() if creds_ else None, http=http or self.http,
                           run=run or self.run, measure=measure or self.measure, folder=folder or self.dir,
                           probe=fake_probe, now=lambda: NOW, on_tokens=None)

    def test_prepare_without_pov_does_nothing(self):
        plan = {"segments": [{"src": "inbox/a.mp4", "start": 0, "end": 3}]}
        with mock.patch.object(pov, "_keys", side_effect=AssertionError("no keys read")):
            r = pov.prepare(plan, None, http=NoNetwork(), run=NoNetwork(), measure=NoNetwork(), folder=self.dir)
        self.assertEqual(r, {"friends": {}, "segments": {}, "lines": [], "warnings": []})

    def test_prepare_happy_path(self):
        r = self.go(self.plan())
        self.assertEqual(r["warnings"], [])
        f = r["friends"]["vriend"]
        self.assertEqual((f["vod"], f["at"], f["offset"], f["sure"], f["approx"], f["manual"]),
                         ("4001", AT, 10.4, True, False, False))
        path = str(self.dir / "ClipMine-vriend.mp4")
        self.assertEqual(r["segments"], {0: {"friend": "vriend", "path": path, "offset": 10.4, "audio": "mine"},
                                         2: {"friend": "vriend", "path": path, "offset": 10.28, "audio": "pov"}})
        self.assertEqual(r["lines"], ["POV   vriend  VOD 4001 at 1:53:45  offset 10.40 s  confidence 9.1  "
                                      "two voices (me 10.52, them 10.28)"])
        self.assertIn(f"*{AT - 10:.3f}-{AT + 28.4 + 10:.3f}", self.run.calls[0])
        self.assertEqual(self.measure.calls[0]["expected"], 10)
        self.assertTrue((self.dir / "ClipMine-vriend.json").is_file())

    def test_second_run_uses_cache_without_network(self):
        first = self.go(self.plan())
        again = self.go(self.plan(), http=NoNetwork(), run=NoNetwork(), measure=NoNetwork())
        self.assertEqual(again, first)

    def test_no_keys_falls_back_with_message(self):
        with mock.patch.object(pov, "_keys", return_value=None):
            r = self.go(self.plan(), creds_=None, http=NoNetwork())
        self.assertEqual(r["segments"], {})
        self.assertEqual(r["warnings"], ["POV needs the Twitch keys (dashboard settings, Twitch); "
                                         "segments 1, 3 use my footage"])

    def test_no_clip_url_falls_back(self):
        plan = self.plan()
        del plan["clip_url"]
        r = self.go(plan, http=NoNetwork())
        self.assertEqual(r["warnings"], ['POV needs "clip_url" (my Twitch clip link) at the top of the plan; '
                                         'segments 1, 3 use my footage'])

    def test_unknown_clip_falls_back(self):
        r = self.go(self.plan(clip_url="https://clips.twitch.tv/Nope"))
        self.assertEqual(r["warnings"], ["POV: Twitch clip Nope not found; segments 1, 3 use my footage"])

    def test_channel_not_found_falls_back(self):
        http = FakeTwitch(friend=True)
        real = http.__call__

        def no_user(method, url, params=None, **kw):
            if url.endswith("/users"):
                http.calls.append((method, url, dict(params or {}), {}, {}))
                return {"data": []}
            return real(method, url, params, **kw)
        r = self.go(self.plan(), http=no_user)
        self.assertEqual(r["warnings"], ["POV vriend: channel not found; segments 1, 3 use my footage"])

    def test_no_vod_at_moment_falls_back(self):
        http = FakeTwitch(friend=True)
        real = http.__call__

        def day_before_only(method, url, params=None, **kw):
            resp = real(method, url, params, **kw)
            if url.endswith("/videos") and "user_id" in (params or {}):
                resp = {**resp, "data": [v for v in resp["data"] if v["id"] == "4000"]}
            return resp
        r = self.go(self.plan(), http=day_before_only)
        self.assertEqual(r["segments"], {})
        self.assertRegex(r["warnings"][0], r"^POV vriend: no VOD at 2026-11-02 21:23 UTC \(not streaming, "
                                           r"deleted or not stored\); segments 1, 3 use my footage$")

    def test_vod_gone_falls_back(self):
        run = FakeRun(fail={"ClipMine-vriend": "ERROR: This video is only available to subscribers"})
        r = self.go(self.plan(), run=run)
        self.assertEqual(r["warnings"], ["POV vriend: VOD 4001 is gone or sub-only; segments 1, 3 use my footage"])
        self.assertFalse((self.dir / "ClipMine-vriend.json").exists())

    def test_download_failed_falls_back(self):
        run = FakeRun(fail={"ClipMine-vriend": "ERROR: connection reset"})
        r = self.go(self.plan(), run=run)
        self.assertEqual(r["warnings"], ["POV vriend: download failed: ERROR: connection reset; "
                                         "segments 1, 3 use my footage"])

    def test_segment_outside_download_falls_back(self):
        plan = self.plan()
        plan["segments"][2]["end"] = 40.0   # 40 + 10.4 is past the 48.4 s download
        r = self.go(plan)
        self.assertEqual(sorted(r["segments"]), [0])
        self.assertEqual(r["warnings"], ["POV vriend: segment 3 (9.00-40.00) is outside the downloaded part; "
                                         "segment 3 uses my footage"])

    def test_pov_on_other_source_falls_back(self):
        plan = self.plan()
        plan["segments"][2]["src"] = "inbox/b.mp4"
        r = self.go(plan)
        self.assertEqual(sorted(r["segments"]), [0])
        self.assertEqual(r["warnings"], ["POV: segment 3 is from another clip than clip_url's; "
                                         "segment 3 uses my footage"])

    def test_their_audio_syncs_on_their_voice(self):
        # their voice reaches my stream one Discord delay late: on their sound, their voice must land where my
        # captions have it (the "them" lag), not on the average of both lags
        r = self.go(self.plan())
        self.assertEqual((r["segments"][0]["offset"], r["segments"][2]["offset"]), (10.4, 10.28))

    def test_their_audio_one_voice_keeps_the_offset(self):
        res = {**MEASURED, "method": "one voice (mine)", "lags": {"me": 10.52, "them": None}, "offset": 10.52}
        r = self.go(self.plan(), measure=FakeMeasure(res))
        self.assertEqual(r["segments"][2]["offset"], 10.52)

    def test_cut_into_their_audio_warns_when_my_line_repeats(self):
        # my voice reaches their stream (me - them) = 0.24 s later than the their-voice sync puts it
        found = {"inbox/a.mp4": [{"start": 7.0, "end": 8.9, "speaker": "wesleynederpel"}]}
        r = self.go(self.plan(), found=found)
        self.assertEqual(r["warnings"], ["POV vriend: segment 3 starts at 9.00 while my line 7.00-8.90 is still in "
                                         "their audio until 9.14: start it at 9.14 or later, or it is heard twice"])

    def test_cut_into_their_audio_after_my_line_is_quiet(self):
        found = {"inbox/a.mp4": [{"start": 7.0, "end": 8.7, "speaker": "wesleynederpel"}]}
        r = self.go(self.plan(), found=found)
        self.assertEqual(r["warnings"], [])

    def test_lines_split_by_speaker(self):
        found = {"inbox/a.mp4": [{"start": 1.0, "end": 2.0, "speaker": "wesleynederpel"},
                                 {"start": 2.5, "end": 3.0, "speaker": "vriend"},
                                 {"start": 3.5, "end": 4.0, "speaker": "unknown-1"},
                                 {"start": 4.5, "end": 5.0, "speaker": "wesleynederpel"}]}
        self.go(self.plan(), found=found)
        self.assertEqual(self.measure.calls[0]["mine"], [(1.0, 2.0), (4.5, 5.0)])
        self.assertEqual(self.measure.calls[0]["theirs"], [(2.5, 3.0)])
        self.assertTrue(self.measure.calls[0]["clip"].endswith("a.mp4"))
        m2 = FakeMeasure()
        self.go(self.plan(), measure=m2, run=FakeRun(), folder=self.dir / "other")
        self.assertEqual((m2.calls[0]["mine"], m2.calls[0]["theirs"]), ([], []))

    def test_pov_sync_override_is_manual(self):
        r = self.go(self.plan(pov_sync={"Vriend": 10.1}), measure=FakeMeasure({**MEASURED, "sure": False}))
        self.assertEqual(r["segments"][0]["offset"], 10.1)
        self.assertTrue(r["friends"]["vriend"]["manual"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual(r["lines"], ["POV   vriend  VOD 4001 at 1:53:45  offset 10.10 s  manual"])

    def test_audio_pov_without_pov_warns(self):
        plan = {"segments": [{"src": "inbox/a.mp4", "start": 0, "end": 3, "audio": "pov"}]}
        r = pov.prepare(plan, None, http=NoNetwork(), run=NoNetwork(), measure=NoNetwork(), folder=self.dir)
        self.assertEqual(r["segments"], {})
        self.assertEqual(r["warnings"], ['POV: segment 1 has "audio": "pov" without "pov": my audio is used'])

    def test_unsure_sync_warns(self):
        r = self.go(self.plan(), measure=FakeMeasure({**MEASURED, "sure": False, "confidence": 2.04}))
        self.assertEqual(sorted(r["segments"]), [0, 2])   # still used: I check it in the preview
        self.assertEqual(r["warnings"], ['POV vriend: sync not sure (confidence 2.0 < 5.0, two voices): check lips '
                                         'and voices in the preview, or set "pov_sync": {"vriend": 10.40}'])

    def test_one_voice_warns_and_approx_is_marked(self):
        res = {**MEASURED, "method": "one voice (mine)", "lags": {"me": 10.52, "them": None}, "offset": 10.52}
        r = self.go(self.plan(clip_url="ClipFresh"), measure=FakeMeasure(res))
        self.assertTrue(r["lines"][0].endswith("one voice (mine) (me 10.52) (approximate moment)"), r["lines"])
        self.assertIn("POV vriend: synced on one voice only: may be off by the Discord delay (~0.1-0.3 s)",
                      r["warnings"])

    # --- final review fixes ---------------------------------------------------------------------

    def test_split_lags_warning_names_the_split(self):
        res = {**MEASURED, "sure": False, "confidence": 9.0, "lags": {"me": 11.25, "them": 9.55}}
        r = self.go(self.plan(), measure=FakeMeasure(res))
        self.assertEqual(r["warnings"], ['POV vriend: sync not sure (my and their lag are 1.70 s apart, two voices): '
                                         'check lips and voices in the preview, or set "pov_sync": {"vriend": 10.40}'])

    def test_cache_measures_again_when_speaker_lines_change(self):
        self.go(self.plan())   # before the friend's voice was known: no lines
        found = {"inbox/a.mp4": [{"start": 1.0, "end": 2.0, "speaker": "wesleynederpel"},
                                 {"start": 2.5, "end": 3.0, "speaker": "vriend"}]}
        m2 = FakeMeasure({**MEASURED, "offset": 10.37})
        r = self.go(self.plan(), found=found, http=NoNetwork(), run=NoNetwork(), measure=m2)
        self.assertEqual(len(m2.calls), 1)   # measured again on the download that is already there
        self.assertEqual(m2.calls[0]["theirs"], [(2.5, 3.0)])
        self.assertEqual(r["segments"][0]["offset"], 10.37)
        again = self.go(self.plan(), found=found, http=NoNetwork(), run=NoNetwork(), measure=NoNetwork())
        self.assertEqual(again, r)

    def test_cache_measures_again_for_another_source_file(self):
        self.go(self.plan())
        plan = self.plan()
        for seg in plan["segments"]:
            seg["src"] = "inbox/a-trimmed.mp4"
        m2 = FakeMeasure()
        self.go(plan, http=NoNetwork(), run=NoNetwork(), measure=m2)
        self.assertEqual(len(m2.calls), 1)

    def test_unreadable_download_falls_back(self):
        def bad_probe(path):
            raise SystemExit("Command failed (1)")
        r = pov.prepare(self.plan(), None, creds=creds(), http=self.http, run=self.run, measure=self.measure,
                        folder=self.dir, probe=bad_probe, now=lambda: NOW, on_tokens=None)
        self.assertEqual(r["segments"], {})
        self.assertTrue(r["warnings"][0].startswith("POV vriend: cannot read the download: "), r["warnings"])
        self.assertTrue(r["warnings"][0].endswith("; segments 1, 3 use my footage"))

    def test_bad_pov_sync_value_warns_and_is_ignored(self):
        r = self.go(self.plan(pov_sync={"vriend": "tien"}))
        self.assertFalse(r["friends"]["vriend"]["manual"])
        self.assertEqual(r["segments"][0]["offset"], 10.4)
        self.assertIn('POV: "pov_sync" for vriend is not a number: \'tien\'', r["warnings"])

    def test_manual_offset_survives_a_failed_sync(self):
        class Broken:
            def __call__(self, *a, **kw):
                raise RuntimeError("ffmpeg could not read the audio")
        r = self.go(self.plan(pov_sync={"vriend": 10.1}), measure=Broken())
        self.assertEqual(r["warnings"], [])
        self.assertEqual(r["segments"][0]["offset"], 10.1)
        self.assertEqual(r["lines"], ["POV   vriend  VOD 4001 at 1:53:45  offset 10.10 s  manual"])
        r = self.go(self.plan(), measure=Broken(), http=NoNetwork(), run=NoNetwork())   # without it: falls back
        self.assertTrue(r["warnings"][0].startswith("POV vriend: sync failed: ffmpeg could not read the audio"))

    def test_approx_moment_widens_the_window_and_the_search(self):
        r = self.go(self.plan(clip_url="ClipFresh"))
        at = twitch._ts("2026-11-02T21:24:10Z") - 28.4 - twitch._ts("2026-11-02T19:30:00Z")
        self.assertIn(f"*{at - pov.PAD_APPROX:.3f}-{at + 28.4 + pov.PAD_APPROX:.3f}", self.run.calls[0])
        self.assertEqual((self.measure.calls[0]["expected"], self.measure.calls[0]["pad"]),
                         (pov.PAD_APPROX, pov.PAD_APPROX))
        self.assertTrue(r["friends"]["vriend"]["approx"])

    def test_clip_vod_gives_a_fresh_clip_the_exact_window(self):
        r = self.go(self.plan(clip_url="ClipFresh", clip_vod={"vod": "3001", "at": "1:23:45"}))
        self.assertEqual(r["warnings"], [])
        self.assertIn(f"*{AT - pov.PAD:.3f}-{AT + 28.4 + pov.PAD:.3f}", self.run.calls[0])
        self.assertEqual(self.measure.calls[0]["pad"], pov.PAD)
        self.assertFalse(r["friends"]["vriend"]["approx"])

    def test_bad_clip_vod_falls_back(self):
        r = self.go(self.plan(clip_url="ClipFresh", clip_vod={"vod": "3001", "at": "soon"}), http=NoNetwork())
        self.assertEqual(r["warnings"], ['POV: "clip_vod" needs {"vod": "<id>", "at": <seconds or h:mm:ss>}, got '
                                         "{'vod': '3001', 'at': 'soon'}; segments 1, 3 use my footage"])

    def test_exact_moment_keeps_the_small_pad(self):
        self.go(self.plan())
        self.assertEqual(self.measure.calls[0]["pad"], pov.PAD)


if __name__ == "__main__":
    unittest.main()
