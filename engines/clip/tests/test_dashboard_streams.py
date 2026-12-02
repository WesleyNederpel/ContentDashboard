"""dashboard stream routes: list, detail, audio with Range, process by link / latest, processor toggle."""
import errno
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import credentials  # noqa: E402
import dashboard  # noqa: E402
import inboxreview  # noqa: E402
import streams  # noqa: E402
from platforms.base import PlatformError  # noqa: E402


def video(vod, created="2026-11-01T19:00:00Z", title="A stream"):
    return {"id": vod, "title": title, "created_at": created, "duration": 3600,
            "url": f"https://www.twitch.tv/videos/{vod}"}


class FakeQueue:
    """JobQueue stand-in: keeps what was submitted; a test ends a job by calling its on_end itself."""

    def __init__(self):
        self.submitted = []

    def submit(self, kind, args, meta=None, on_done=None, on_end=None):
        self.submitted.append({"id": str(len(self.submitted) + 1), "kind": kind, "args": args, "meta": meta,
                               "on_done": on_done, "on_end": on_end})
        return self.submitted[-1]["id"]

    def busy(self):
        return False


class Streams(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.old_path, credentials.PATH = credentials.PATH, self.dir / "secrets.json"
        self.sdir = self.dir / "streams"
        self.sdir.mkdir()
        self.launched = []
        self.fetched = []
        self.fetch_result = True
        self.launch_result = True
        app = dashboard.App(port=0)
        app.data_dir = self.dir / "data"
        app.streams_dir = self.sdir
        app.work_dir = self._work
        app.notes_dir = self.dir / "notes"
        app.launch = self._launch
        app.launch_fetch = self._launch_fetch
        for name in ("previews", "clips", "output", "inbox", "plans"):   # never the real ones (approval 2)
            (self.dir / name).mkdir()
        app.previews_dir, app.clip_notes = self.dir / "previews", self.dir / "clips"
        app.output_dir, app.inbox, app.plans_dir = self.dir / "output", self.dir / "inbox", self.dir / "plans"
        self.recycled = []
        app.recycle = self.recycled.append
        app.review_dir, app.beat_file = self.dir / "data" / "inbox-review", self.dir / "data" / "claude-beat.json"
        app.hidden_file = self.dir / "data" / "hidden.json"
        self.queue = FakeQueue()
        app.jobs = self.queue
        self.app = app
        self.httpd = dashboard.make_server(port=0, app=app)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        credentials.PATH = self.old_path
        self.tmp.cleanup()

    def _work(self, vod):
        d = self.dir / "work" / vod
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _launch(self, vod):
        self.launched.append(vod)
        return self.launch_result

    def _launch_fetch(self, vod):
        self.fetched.append(vod)
        return self.fetch_result

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"localhost:{self.port}", "X-ClipEditor": "1", "Origin": f"http://localhost:{self.port}"}
        h.update(headers or {})
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def save(self, vod, created="2026-11-01T19:00:00Z", title="A stream", **extra):
        state = {**streams.new_state(video(vod, created, title)), **extra}
        streams.save(state, self.sdir)
        return state

    def connect_twitch(self):
        credentials.put("twitch", client_id="ID", client_secret="SECRET", login="me")

    def test_streams_list_and_detail(self):
        self.save("111", created="2026-10-01T19:00:00Z", status="candidates", warnings=["no chat"],
                  candidates=[{"start": 1}, {"start": 2}])
        self.save("222", created="2026-11-01T19:00:00Z")
        resp, data = self.request("GET", "/api/streams")
        rows = json.loads(data)
        self.assertEqual([r["vod"] for r in rows], ["222", "111"])   # newest first
        self.assertEqual(rows[1], {"vod": "111", "title": "A stream", "date": "2026-10-01", "duration": 3600,
                                   "status": "candidates", "warnings": ["no chat"], "candidates": 2,
                                   "running": False})
        self.assertEqual(rows[0]["candidates"], 0)
        resp, data = self.request("GET", "/api/streams/111")
        self.assertEqual(resp.status, 200)
        detail = json.loads(data)
        self.assertEqual(detail["candidates"], [{"start": 1}, {"start": 2}])
        self.assertIn("curve", detail)

    def test_running_flag_follows_a_live_lock(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        for vod_id, pid in (("111", os.getpid()), ("222", dead.pid), ("333", None)):
            self.save(vod_id, status="transcribing")
            if pid:
                (self._work(vod_id) / "run.lock").write_text(json.dumps({"pid": pid, "time": int(time.time())}),
                                                            encoding="utf-8")
        rows = {r["vod"]: r["running"] for r in json.loads(self.request("GET", "/api/streams")[1])}
        self.assertEqual(rows, {"111": True, "222": False, "333": False})   # 222: crashed / PC was off
        for vod_id, want in rows.items():
            self.assertIs(json.loads(self.request("GET", f"/api/streams/{vod_id}")[1])["running"], want)

    def test_unknown_stream_404(self):
        resp, data = self.request("GET", "/api/streams/999")
        self.assertEqual(resp.status, 404)
        self.assertIn("error", json.loads(data))

    def test_audio_range_206(self):
        blob = bytes(range(256)) * 4
        (self._work("111") / "audio.m4a").write_bytes(blob)
        resp, data = self.request("GET", "/streams/111/audio", headers={"Range": "bytes=10-19"})
        self.assertEqual(resp.status, 206)
        self.assertEqual(data, blob[10:20])
        self.assertEqual(resp.getheader("Content-Range"), f"bytes 10-19/{len(blob)}")
        resp, data = self.request("GET", "/streams/111/audio")
        self.assertEqual((resp.status, data), (200, blob))

    def test_audio_absent_404(self):
        resp, _ = self.request("GET", "/streams/111/audio")
        self.assertEqual(resp.status, 404)
        (self._work("111") / "audio.m4a.part").write_bytes(b"x")   # a half download is not audio
        resp, _ = self.request("GET", "/streams/111/audio")
        self.assertEqual(resp.status, 404)

    def test_audio_rejects_non_digit_vod(self):
        (self.dir / "work" / "secret").mkdir(parents=True)
        (self.dir / "work" / "secret" / "audio.m4a").write_bytes(b"x")
        for vod in ("secret", "..%2Fwork%2Fsecret", "%2E%2E", "12a"):
            resp, _ = self.request("GET", f"/streams/{vod}/audio")
            self.assertEqual(resp.status, 404, vod)

    def test_process_by_link_and_bad_link_400(self):
        resp, data = self.request("POST", "/api/streams/process",
                                  {"vod": "https://www.twitch.tv/videos/2311223344?t=1h2m3s"})
        self.assertEqual((resp.status, json.loads(data)), (200, {"vod": "2311223344", "started": True}))
        self.assertEqual(self.launched, ["2311223344"])
        self.assertEqual(streams.load("2311223344", self.sdir)["status"], "new")   # shows in the list right away
        resp, _ = self.request("POST", "/api/streams/process", {"vod": "not a link"})
        self.assertEqual(resp.status, 400)
        resp, _ = self.request("POST", "/api/streams/process", {})
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.launched, ["2311223344"])

    def test_process_already_running_started_false(self):
        self.save("2311223344", status="transcribing")
        self.launch_result = False
        resp, data = self.request("POST", "/api/streams/process", {"vod": "2311223344"})
        self.assertEqual((resp.status, json.loads(data)), (200, {"vod": "2311223344", "started": False}))
        self.assertEqual(streams.load("2311223344", self.sdir)["status"], "transcribing")   # state untouched

    def test_process_failed_launch_leaves_no_empty_state(self):
        self.launch_result = False
        resp, data = self.request("POST", "/api/streams/process", {"vod": "555"})
        self.assertFalse(json.loads(data)["started"])
        self.assertIsNone(streams.load("555", self.sdir))

    def test_process_latest_uses_newest(self):
        self.connect_twitch()
        vods = [video("300", "2026-11-02T19:00:00Z", "Newest"), video("200", "2026-10-30T19:00:00Z")]
        with mock.patch.object(dashboard.twitch, "is_live", return_value=False),                 mock.patch.object(dashboard.twitch, "latest_vods", return_value=vods) as latest:
            resp, data = self.request("POST", "/api/streams/process", {"latest": True})
        self.assertEqual((resp.status, json.loads(data)), (200, {"vod": "300", "started": True}))
        self.assertEqual(self.launched, ["300"])
        self.assertEqual(streams.load("300", self.sdir)["title"], "Newest")
        self.assertEqual(latest.call_args.args[0]["login"], "me")

    def test_process_latest_while_live_400(self):
        self.connect_twitch()
        with mock.patch.object(dashboard.twitch, "is_live", return_value=True),                 mock.patch.object(dashboard.twitch, "latest_vods", return_value=[video("300")]) as latest:
            resp, data = self.request("POST", "/api/streams/process", {"latest": True})
        self.assertEqual(resp.status, 400)
        self.assertIn("live", json.loads(data)["error"])
        self.assertEqual(self.launched, [])
        self.assertEqual(list(self.sdir.glob("*.json")), [])
        latest.assert_not_called()

    def test_process_latest_without_twitch_or_on_error_400(self):
        resp, data = self.request("POST", "/api/streams/process", {"latest": True})
        self.assertEqual(resp.status, 400)
        self.assertIn("Twitch", json.loads(data)["error"])
        self.connect_twitch()
        with mock.patch.object(dashboard.twitch, "is_live", return_value=False),                 mock.patch.object(dashboard.twitch, "latest_vods", side_effect=PlatformError("boom")):
            resp, data = self.request("POST", "/api/streams/process", {"latest": True})
        self.assertEqual(resp.status, 400)
        self.assertIn("boom", json.loads(data)["error"])
        with mock.patch.object(dashboard.twitch, "is_live", return_value=False),                 mock.patch.object(dashboard.twitch, "latest_vods", return_value=[]):
            resp, _ = self.request("POST", "/api/streams/process", {"latest": True})
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.launched, [])

    def test_processor_toggle_sets_since(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            resp, data = self.request("POST", "/api/streams/settings", {"processor": True})
            body = json.loads(data)
            self.assertEqual((resp.status, body["processor"], body["this_pc"]), (200, "LAPTOP", "LAPTOP"))
            self.assertRegex(body["since"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(streams.settings(self.sdir)["processor"], "LAPTOP")
            resp, data = self.request("POST", "/api/streams/settings", {"processor": False})
            self.assertEqual(json.loads(data)["processor"], "")
            resp, _ = self.request("POST", "/api/streams/settings", {"processor": "yes"})
            self.assertEqual(resp.status, 400)

    def test_streamer_toggle_records_this_pc(self):
        post = lambda body: self.request("POST", "/api/streams/settings", body)
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "HOME"}):
            resp, data = post({"streamer": True})
            self.assertEqual((resp.status, json.loads(data)["streamer"]), (200, "HOME"))
            self.assertEqual(streams.settings(self.sdir)["streamer"], "HOME")
            resp, data = post({"processor": True})   # leaves streamer alone
            self.assertEqual((json.loads(data)["streamer"], json.loads(data)["processor"]), ("HOME", "HOME"))
            streams.save_settings({"streamer": "LAPTOP"}, self.sdir)
            resp, data = post({"streamer": False})   # another PC's record stays
            self.assertEqual((resp.status, json.loads(data)["streamer"]), (200, "LAPTOP"))
            streams.save_settings({"streamer": "home"}, self.sdir)
            resp, data = post({"streamer": False})
            self.assertEqual(json.loads(data)["streamer"], "")
            streams.save_settings({"streamer": ""}, self.sdir)
            post({"streamer": True})
            resp, data = self.request("GET", "/api/settings")
            body = json.loads(data)
            self.assertEqual((resp.status, body["streams"]["streamer"], body["this_pc"]), (200, "HOME", "HOME"))
            for bad in ({"streamer": "yes"}, {}, {"streamer": True, "processor": "x"}):
                resp, data = post(bad)
                self.assertEqual(resp.status, 400)
                self.assertEqual(json.loads(data)["error"],
                                 'expected {"processor": true|false} or {"streamer": true|false}')

    def test_api_settings_includes_streams(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"}):
            resp, data = self.request("GET", "/api/settings")
        body = json.loads(data)
        self.assertEqual(body["streams"], streams.settings(self.sdir))
        self.assertEqual(body["this_pc"], "LAPTOP")

    # --- approval 1: Claude's kept moments, picked and fetched by the dashboard itself (auto_pick) ----------
    def moments_stream(self, vod="777", kept=(("c01", 2), ("c02", 1), ("c03", 3), ("c04", 4), ("c05", 5)),
                       skipped=("c06",), **extra):
        """A stream at status 'moments': candidates c01.. and one verdict each (kept ones carry their rank)."""
        ids = [cid for cid, _ in kept] + list(skipped)
        candidates = [{"id": cid, "start": 100.0 * i, "end": 100.0 * i + 40, "peaks": [], "signals": {}, "score": 1.0,
                       "text": f"words of {cid}", "silences": []} for i, cid in enumerate(sorted(ids), 1)]
        est = {"low": 1000, "high": 3000, "vs_median": 1.5, "confidence": "low", "why": "w"}
        verdicts = [{"id": cid, "keep": True, "type": "fail", "reason": "r", "hook": "h", "clip_length": 18,
                     "rank": rank, "estimate": {"tiktok": est, "youtube": est}} for cid, rank in kept]
        verdicts += [{"id": cid, "keep": False, "type": "other", "reason": "dull"} for cid in skipped]
        return self.save(vod, **{"status": "moments", "picks": {}, **extra, "candidates": candidates, "moments": verdicts})

    def save_state(self, kept, vod="777", **extra):
        """A stream with candidates c01.. and a kept verdict for each id in `kept` (plus one skipped c99)."""
        ids = list(kept) + ["c99"]
        candidates = [{"id": cid, "start": 100.0 * i, "end": 100.0 * i + 40, "peaks": [], "signals": {}, "score": 1.0,
                       "text": f"words of {cid}", "silences": []} for i, cid in enumerate(ids, 1)]
        verdicts = [{"id": cid, "keep": True, "type": "fail", "reason": "r", "hook": "h", "clip_length": 18,
                     "rank": rank} for rank, cid in enumerate(kept, 1)]
        verdicts.append({"id": "c99", "keep": False, "type": "other", "reason": "dull"})
        return self.save(vod, **{**extra, "candidates": candidates, "moments": verdicts})

    def test_auto_pick_picks_all_kept_and_fetches_once(self):
        self.save_state(status="moments", moments_at=1.0, kept=["c01", "c02", "c03", "c04"])
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        s = streams.load("777", self.sdir)
        self.assertEqual(s["picks"], {c: "picked" for c in ("c01", "c02", "c03", "c04")})
        self.assertEqual((s["status"], s["auto_picked_at"], s["mode"]), ("picked", 1.0, "auto"))
        self.assertEqual(dashboard.auto_pick(self.app), [])          # next poll: nothing new
        self.assertEqual(self.fetched, ["777"])

    def test_auto_pick_second_save_adds_new_only(self):
        self.save_state(status="editing", moments_at=2.0, auto_picked_at=1.0, kept=["c01", "c02"],
                        picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}})
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        s = streams.load("777", self.sdir)
        self.assertEqual(s["picks"], {"c01": "picked", "c02": "picked"})
        self.assertEqual(s["clips"]["c01"], {"state": "fetched"})   # untouched
        self.assertEqual(s["status"], "editing")

    def test_auto_pick_past_fetch_keeps_an_old_skip(self):
        """Ruling T3-b: a kept moment skipped by hand before this change stays skipped once the fetch began."""
        self.save_state(status="fetching", moments_at=2.0, kept=["c01", "c02"],
                        picks={"c01": "picked", "c02": "skipped"})
        self.assertEqual(dashboard.auto_pick(self.app), [])
        self.assertEqual(streams.load("777", self.sdir)["picks"], {"c01": "picked", "c02": "skipped"})
        self.assertEqual(self.fetched, [])

    def test_auto_pick_old_stream(self):
        self.save_state(status="moments", kept=["c01"])              # no moments_at, no stamp
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        self.assertEqual(dashboard.auto_pick(self.app), [])

    def test_auto_pick_skips_other_pc(self):
        self.save_state(status="moments", moments_at=1.0, kept=["c01"], processor="OTHER-PC")
        self.assertEqual(dashboard.auto_pick(self.app), [])
        self.assertNotIn("picks", streams.load("777", self.sdir))

    def test_auto_pick_busy_retries(self):
        self.fetch_result = False
        self.save_state(status="moments", moments_at=1.0, kept=["c01"])
        self.assertEqual(dashboard.auto_pick(self.app), [])
        s = streams.load("777", self.sdir)
        self.assertNotIn("auto_picked_at", s)
        self.assertEqual(s["picks"], {"c01": "picked"})              # the picks are saved already
        self.fetch_result = True
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        self.assertEqual(streams.load("777", self.sdir)["auto_picked_at"], 1.0)

    def test_auto_pick_second_save_busy_retries(self):
        """Ruling T3-c: picks are saved before the launch; past the fetch a busy launch puts the old picks back."""
        self.fetch_result = False
        self.save_state(status="editing", moments_at=2.0, auto_picked_at=1.0, kept=["c01", "c02"],
                        picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}})
        self.assertEqual(dashboard.auto_pick(self.app), [])
        s = streams.load("777", self.sdir)
        self.assertEqual((s["picks"], s["auto_picked_at"]), ({"c01": "picked"}, 1.0))   # put back: c02 still new
        self.fetch_result = True
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        s = streams.load("777", self.sdir)
        self.assertEqual((s["picks"], s["auto_picked_at"]), ({"c01": "picked", "c02": "picked"}, 2.0))

    def test_nothing_kept_nothing_fetched(self):
        self.save_state(status="moments", moments_at=1.0, kept=[])
        self.assertEqual(dashboard.auto_pick(self.app), [])
        self.assertEqual(self.fetched, [])

    def test_auto_pick_leaves_other_statuses_alone(self):
        for status in ("candidates", "done", "failed: fetch: disk full", "transcribing"):
            self.save_state(status=status, moments_at=1.0, kept=["c01"])
            self.assertEqual(dashboard.auto_pick(self.app), [], status)
        self.assertEqual(self.fetched, [])

    def test_auto_pick_refreshes_the_stream_note(self):
        self.save_state(status="moments", moments_at=1.0, kept=["c01", "c02"], date="2026-11-01")
        dashboard.auto_pick(self.app)
        text = (self.dir / "notes" / "2026-11-01 777.md").read_text(encoding="utf-8")
        self.assertIn('status: "picked"', text)
        self.assertRegex(text, r"\| 2 \|.*\| picked \|")   # c02 (rank 2) shows as picked

    def test_auto_pick_waits_for_state_lock(self):
        self.save_state(status="moments", moments_at=1.0, kept=["c01"])
        results = []
        worker = threading.Thread(target=lambda: results.append(dashboard.auto_pick(self.app)))
        with self.app.state_lock:
            worker.start()
            time.sleep(0.3)
            self.assertEqual((results, streams.load("777", self.sdir)["status"]), ([], "moments"))
        worker.join(5)
        self.assertEqual(results, [["777"]])

    def test_auto_pick_saves_picks_before_launch(self):
        """The fetch is another process that reads the state from disk: the picks must be there when it starts."""
        seen = []
        self.app.launch_fetch = lambda vod: (seen.append(streams.load(vod, self.sdir)), True)[1]
        self.save_state(status="moments", moments_at=1.0, kept=["c01"])
        self.assertEqual(dashboard.auto_pick(self.app), ["777"])
        self.assertEqual((seen[0]["picks"], seen[0]["status"], seen[0]["mode"]), ({"c01": "picked"}, "picked", "auto"))

    def test_auto_pick_save_failure_launches_nothing_and_goes_on(self):
        self.save_state(status="moments", moments_at=1.0, kept=["c01"], vod="777")
        self.save_state(status="moments", moments_at=1.0, kept=["c01"], vod="778")
        real = streams.save

        def locked(state, data_dir=streams.DIR):
            if state["vod"] == "777":
                raise OSError("OneDrive has it locked")
            return real(state, data_dir)
        with mock.patch.object(dashboard.streams, "save", locked), mock.patch("sys.stderr"):
            self.assertEqual(dashboard.auto_pick(self.app), ["778"])
        self.assertEqual(self.fetched, ["778"])
        self.assertEqual(streams.load("777", self.sdir)["status"], "moments")

    def test_auto_pick_past_fetch_nothing_new(self):
        self.save_state(status="editing", moments_at=2.0, auto_picked_at=1.0, kept=["c01"],
                        picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}})
        self.assertEqual(dashboard.auto_pick(self.app), [])
        self.assertEqual(self.fetched, [])

    def test_auto_pick_leaves_old_hand_picks_to_resume(self):
        """At picked without mode "auto" the ticks were made by hand (old UI): the hourly resume fetches them."""
        self.save_state(status="picked", moments_at=1.0, kept=["c01", "c02"], picks={"c01": "picked", "c02": "skipped"})
        self.assertEqual(dashboard.auto_pick(self.app), [])
        self.assertEqual(streams.load("777", self.sdir)["picks"], {"c01": "picked", "c02": "skipped"})

    def test_picks_and_doitall_routes_gone(self):
        for path in ("/api/streams/777/picks", "/api/streams/777/doitall"):
            resp, _ = self.request("POST", path, {})
            self.assertEqual(resp.status, 404)

    # --- fetching starts from the picks; Fetch now ------------------------------------------------------------
    def test_fetch_route_fetch_now(self):
        self.moments_stream(status="picked", picks={"c01": "picked", "c02": "skipped"})
        resp, data = self.request("POST", "/api/streams/777/fetch")
        body = json.loads(data)
        self.assertEqual((resp.status, body["fetch"], body["status"], body["running"]), (200, "started", "picked", False))
        self.assertEqual(self.fetched, ["777"])
        self.fetch_result = False
        resp, data = self.request("POST", "/api/streams/777/fetch")
        self.assertEqual((resp.status, json.loads(data)["fetch"]), (200, "busy"))
        for status in ("fetching", "editing", "previews", "failed: fetch: disk full"):   # resume, retry, try again
            self.fetch_result = True
            self.moments_stream(status=status, picks={"c01": "picked"})
            resp, data = self.request("POST", "/api/streams/777/fetch")
            self.assertEqual((resp.status, json.loads(data)["fetch"]), (200, "started"), status)
        n = len(self.fetched)
        for status in ("moments", "candidates", "done", "failed: transcribing"):   # nothing to fetch in these
            self.moments_stream(status=status, picks={"c01": "picked"})
            resp, _ = self.request("POST", "/api/streams/777/fetch")
            self.assertEqual(resp.status, 409, status)
        self.moments_stream(status="picked", picks={"c01": "skipped"})
        resp, _ = self.request("POST", "/api/streams/777/fetch")
        self.assertEqual(resp.status, 400)
        self.moments_stream(status="picked", picks={"c01": "picked"}, processor="OTHERBOX")
        resp, data = self.request("POST", "/api/streams/777/fetch")
        self.assertEqual(resp.status, 409)
        self.assertEqual(json.loads(data)["error"], "Fetch runs on OTHERBOX, where this stream was processed")
        resp, _ = self.request("POST", "/api/streams/999/fetch")
        self.assertEqual(resp.status, 404)
        resp, _ = self.request("POST", "/api/streams/777/fetch", headers={"X-ClipEditor": ""})
        self.assertEqual(resp.status, 403)   # the POST guard applies
        self.assertEqual(len(self.fetched), n)

    # --- a run on another PC (Ruling B11) and a stream that already has moments (Ruling C11) -----------------
    def test_stream_detail_names_this_pc_and_the_processor(self):
        self.save("111", status="transcribing", processor="OTHERPC")
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "laptop"}):
            body = json.loads(self.request("GET", "/api/streams/111")[1])
        self.assertEqual((body["this_pc"], body["processor"], body["running"]), ("LAPTOP", "OTHERPC", False))

    def test_process_refuses_a_stream_that_has_moments(self):
        self.moments_stream()
        resp, data = self.request("POST", "/api/streams/process", {"vod": "777"})
        self.assertEqual(resp.status, 400)
        error = json.loads(data)["error"]
        self.assertIn("moments", error)
        self.assertIn("--reprocess", error)
        self.assertEqual(self.launched, [])   # nothing started, so no lock to leave behind
        self.assertEqual(streams.load("777", self.sdir)["status"], "moments")

    def test_stream_routes_need_host(self):
        evil = {"Host": f"evil.example:{self.port}"}
        for method, path in (("GET", "/api/streams"), ("GET", "/api/streams/111"), ("GET", "/streams/111/audio"),
                             ("POST", "/api/streams/process"), ("POST", "/api/streams/settings")):
            resp, _ = self.request(method, path, {"latest": True} if method == "POST" else None, headers=evil)
            self.assertEqual(resp.status, 403, path)
        self.assertEqual(self.launched, [])
        resp, _ = self.request("POST", "/api/streams/settings", {"processor": False}, headers={"X-ClipEditor": ""})
        self.assertEqual(resp.status, 403)   # the POST guard

    # --- approval 2: previews, approve, feedback, reject --------------------------------------------------------
    FRAGMENT = "2026-11-01-777-c01.mp4"

    def edit_stream(self):
        """Stream 777 at `editing` on this PC (LAPTOP): c01 fetched (its fragment in the temp inbox), c02 a retry
        "VOD gone" clip, c03 skipped. Plan c01.json (name "clip") in the temp plans folder, dry-run marked."""
        env = mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"})
        env.start()
        self.addCleanup(env.stop)
        self.moments_stream(status="editing", date="2026-11-01", processor="LAPTOP",
                            picks={"c01": "picked", "c02": "picked", "c03": "skipped"},
                            clips={"c01": {"inbox": f"inbox/{self.FRAGMENT}", "offset": 97.0, "state": "fetched"},
                                   "c02": {"state": "retry", "reason": "VOD gone"}})
        self.fragment = self.dir / "inbox" / self.FRAGMENT
        self.fragment.write_bytes(b"span")
        self.plan_file = self.dir / "plans" / "c01.json"
        self.plan_file.write_text(json.dumps({"name": "clip", "stream": "777", "candidate": "c01",
                                              "sound_tip": "the trending 'oh no' sound",
                                              "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}]}),
                                  encoding="utf-8")

    def submit_preview(self):
        """POST a preview job of c01.json (after its dry-run mark); the queued job."""
        self.app.dry.mark(self.plan_file)
        resp, data = self.request("POST", "/api/jobs", {"kind": "preview", "plan": "c01.json"})
        self.assertEqual(resp.status, 200, data)
        return self.queue.submitted[-1]

    def end_preview(self, job, v=None, code=0, lines=None):
        """What render.py --preview leaves for version v (mp4 + log stub), then the job's on_end."""
        if v is not None:
            mp4 = self.dir / "previews" / f"clip-v{v}.mp4"
            mp4.write_bytes(f"video v{v}".encode())
            mp4.with_suffix(".md").write_text(
                f'---\ntype: clip-log\ndate: 2026-11-04\noutput: {json.dumps(str(mp4))}\n'
                f'sources: [{json.dumps(self.fragment.as_posix())}]\nhook: "h"\nduration: 2.0\nstream: "777"\n'
                f'candidate: c01\ntags: [clip]\n---\n# clip\n\n## Render 2026-11-04\n\n- Output: `{mp4}`\n'
                f'- Duration 2.0s\n', encoding="utf-8")
        if lines is None:
            lines = ["Done: ...", f"Preview: clip-v{v}.mp4"]
        job["on_end"]({"id": job["id"], "kind": "preview", "meta": job["meta"], "code": code, "lines": lines})

    def preview(self, v):
        self.end_preview(self.submit_preview(), v)

    def clip(self, cid="c01"):
        return streams.load("777", self.sdir)["clips"][cid]

    def post_clip(self, action, body, cid="c01"):
        resp, data = self.request("POST", f"/api/streams/777/clips/{cid}/{action}", body)
        return resp.status, json.loads(data)

    def test_preview_job_marks_clip_and_records_version(self):
        self.edit_stream()
        job = self.submit_preview()
        self.assertEqual(job["kind"], "preview")
        self.assertIsInstance(job["meta"]["submitted"], float)
        self.assertEqual((self.clip()["state"], self.clip()["plan"]), ("rendering", "c01.json"))
        self.assertEqual(self.clip()["pc"], streams.this_pc())   # reconcile resets only what this PC started
        self.end_preview(job, 1)
        clip = self.clip()
        self.assertEqual(clip["state"], "preview")
        self.assertEqual(clip["sound_tip"], "the trending 'oh no' sound")
        v = clip["versions"][0]
        self.assertEqual((v["v"], v["file"], v["plan"], v["pc"]), (1, "clip-v1.mp4", "c01.json", "LAPTOP"))
        self.assertRegex(v["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
        state = streams.load("777", self.sdir)
        self.assertEqual(state["status"], "previews")
        self.assertIn("clip-v1.mp4", (self.dir / "notes" / "2026-11-01 777.md").read_text(encoding="utf-8"))

    def test_approve_moves_preview_and_note(self):
        self.edit_stream()
        self.preview(1)
        self.preview(2)
        status, body = self.post_clip("approve", {"version": 2})
        self.assertEqual(status, 200, body)
        out = self.dir / "output" / "clip.mp4"
        self.assertEqual(out.read_bytes(), b"video v2")
        note = (self.dir / "clips" / "clip.md").read_text(encoding="utf-8")
        self.assertIn(f"output: {json.dumps(dashboard.rel(out))}\n", note)
        self.assertIn(f"- Output: `{dashboard.rel(out)}`\n", note)
        self.assertIn("status: approved", note)
        self.assertEqual(list((self.dir / "previews").iterdir()), [])   # v2 moved, v1 (mp4 + md) deleted
        self.assertEqual(self.recycled, [self.fragment.resolve()])
        queued = body["approve"].pop("queued")
        self.assertEqual(body["approve"], {"recycled": [self.fragment.as_posix()], "missing": [], "kept": []})
        self.assertIn(queued["slot"], dashboard.postqueue.DEFAULT["slots"])   # the next free slot: depends on the hour
        entry = json.loads((self.dir / "data" / "queue.json").read_text(encoding="utf-8"))["entries"][0]
        self.assertEqual((entry["name"], entry["slot_at"]), ("clip", queued["slot_at"]))
        clip = self.clip()
        self.assertEqual((clip["state"], clip["output"], clip["approved"]), ("done", dashboard.rel(out), 2))
        self.assertEqual(body["clips"]["c01"]["state"], "done")
        self.assertEqual(body["status"], "previews")   # c02 (retry) is not handled yet

    def test_gta_preview_goes_to_review_and_gets_a_trial(self):   # 2026-11-27: Review always
        self.edit_stream()
        self.plan_file.write_text(json.dumps({"name": "clip", "stream": "777", "candidate": "c01", "post": {"title": "t", "game": "GTA 6"},
                                              "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}]}),
                                  encoding="utf-8")
        self.preview(1)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["trial"]), ("preview", {"state": "pending"}))
        _, items = self.api("GET", "/api/review")
        self.assertEqual(len(items), 1)

    def gta_plan(self):
        self.plan_file.write_text(json.dumps({"name": "clip", "stream": "777", "candidate": "c01",
                                              "post": {"title": "t", "game": "GTA 6"},
                                              "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}]}),
                                  encoding="utf-8")

    def test_corrupt_queue_json_keeps_the_preview(self):
        self.edit_stream()
        self.gta_plan()
        (self.dir / "data").mkdir(exist_ok=True)
        (self.dir / "data" / "queue.json").write_text("{garbage", encoding="utf-8")
        self.preview(1)
        clip = self.clip()
        self.assertEqual((clip["state"], len(clip["versions"]), "trial" in clip), ("preview", 1, False))

    def test_preview_ending_in_feedback_does_not_become_trial(self):
        self.edit_stream()
        self.gta_plan()
        job = self.submit_preview()
        state = streams.load("777", self.sdir)   # feedback saved after the job was submitted
        state["clips"]["c01"]["feedback"] = [{"version": 0, "text": "x", "at": "2099-01-01T00:00:00.000Z"}]
        streams.save(state, self.sdir)
        self.end_preview(job, 1)
        clip = self.clip()
        self.assertEqual((clip["state"], "trial" in clip), ("feedback", False))

    def test_other_game_or_no_post_stays_in_review(self):
        self.edit_stream()
        self.preview(1)   # the plan has no post block
        self.assertEqual((self.clip()["state"], "trial" in self.clip()), ("preview", False))

    def test_promoted_trial_shows_badge(self):
        self.save_state(["c01"], status="previews",
                        clips={"c01": {"state": "preview", "plan": "x.json", "versions": [self.version(1)],
                                       "trial": {"state": "promoted", "views": 812}}})
        _, items = self.api("GET", "/api/review")
        self.assertEqual([i["trial_views"] for i in items], [812])

    def test_ended_trial_is_a_loser_in_review(self):
        self.save_state(["c01"], status="previews",
                        clips={"c01": {"state": "preview", "plan": "x.json", "versions": [self.version(1)],
                                       "trial": {"state": "ended", "views": 120}},
                                "c02": {"state": "preview", "plan": "x.json", "versions": [self.version(1)],
                                        "trial": {"state": "promoted", "views": 812}},
                                "c03": {"state": "preview", "plan": "x.json", "versions": [self.version(1)]}})
        _, items = self.api("GET", "/api/review")
        by = {i["cid"]: i for i in items}
        self.assertEqual([(by[c]["trial_result"], by[c]["trial_views"]) for c in ("c01", "c02", "c03")],
                         [("loser", 120), ("winner", 812), (None, None)])
        self.assertEqual(by["c01"]["trial_bar"], 500)

    def test_approve_promoted_trial_queues_all(self):
        self.edit_stream()
        self.preview(1)
        state = streams.load("777", self.sdir)
        state["clips"]["c01"]["trial"] = {"state": "promoted", "views": 812}
        streams.save(state, self.sdir)
        status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual(status, 200, body)
        entry = json.loads((self.dir / "data" / "queue.json").read_text(encoding="utf-8"))["entries"][0]
        for platform in ("youtube", "tiktok", "instagram"):
            self.assertEqual(entry[platform], {"state": "queued"})

    def test_approve_with_missing_fragment(self):
        """Review Focus 2: approved on the other PC first, the fragment is gone: the move and the note still work."""
        self.edit_stream()
        self.preview(1)
        self.fragment.unlink()
        status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual(status, 200, body)
        body["approve"].pop("queued")
        self.assertEqual(body["approve"], {"recycled": [], "missing": [self.fragment.as_posix()], "kept": []})
        self.assertEqual(self.recycled, [])
        self.assertTrue((self.dir / "output" / "clip.mp4").is_file())
        self.assertIn("status: approved", (self.dir / "clips" / "clip.md").read_text(encoding="utf-8"))
        self.assertEqual(self.clip()["state"], "done")

    def test_approve_refuses_existing_output(self):
        self.edit_stream()
        self.preview(1)
        before = streams.load("777", self.sdir)
        for existing in (self.dir / "output" / "clip.mp4", self.dir / "clips" / "clip.md"):
            existing.write_bytes(b"older")
            status, body = self.post_clip("approve", {"version": 1})
            self.assertEqual(status, 409, existing)
            self.assertIn(existing.name, body["error"])
            self.assertEqual(existing.read_bytes(), b"older")
            existing.unlink()
        self.assertTrue((self.dir / "previews" / "clip-v1.mp4").is_file())   # nothing moved
        self.assertEqual(streams.load("777", self.sdir), before)
        self.assertEqual(self.recycled, [])
        for cid, body in (("c01", {"version": 5}), ("c09", {"version": 1}), ("c02", {"version": 1})):
            self.assertEqual(self.post_clip("approve", body, cid)[0], 404, (cid, body))
        self.assertEqual(self.post_clip("approve", {"version": "1"})[0], 400)
        state = streams.load("777", self.sdir)   # a version rendered on the other PC
        state["clips"]["c01"]["versions"].append({"v": 2, "file": "clip-v2.mp4", "plan": "c01.json",
                                                  "pc": "HOMEPC", "at": "2026-11-04T10:00:00.000Z"})
        streams.save(state, self.sdir)
        status, body = self.post_clip("approve", {"version": 2})
        self.assertEqual((status, body["error"]), (404, "preview v2 is on HOMEPC"))

    def test_approve_move_failure_changes_nothing(self):
        """Review D5a I1: a preview still open in a player cannot be renamed: 409, nothing changed, Approve again works."""
        self.edit_stream()
        self.preview(1)
        before = streams.load("777", self.sdir)
        with mock.patch.object(dashboard.os, "replace", side_effect=PermissionError(13, "in use by another process")):
            status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual(status, 409, body)
        self.assertIn("close it and press Approve again", body["error"])
        self.assertEqual(sorted(p.name for p in (self.dir / "previews").iterdir()), ["clip-v1.md", "clip-v1.mp4"])
        self.assertEqual(list((self.dir / "output").iterdir()) + list((self.dir / "clips").iterdir()), [])
        self.assertEqual((self.recycled, streams.load("777", self.sdir)), ([], before))
        status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual((status, self.clip()["state"]), (200, "done"), body)

    def test_approve_across_volumes_copies_then_renames(self):
        self.edit_stream()
        self.preview(1)
        real = os.replace

        def replace(src, dst):
            if Path(src).name == "clip-v1.mp4":   # TEMP and output/ on different drives
                raise OSError(errno.EXDEV, "The system cannot move the file to a different disk drive")
            return real(src, dst)
        with mock.patch.object(dashboard.os, "replace", replace):
            status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual(status, 200, body)
        self.assertEqual([p.name for p in (self.dir / "output").iterdir()], ["clip.mp4"])   # no part file left
        self.assertEqual((self.dir / "output" / "clip.mp4").read_bytes(), b"video v1")
        self.assertEqual(list((self.dir / "previews").iterdir()), [])

    def test_approve_saves_state_when_cleanup_fails(self):
        """Review D5a I1: once the video is in output/, a failing recycle or delete never leaves the clip unapproved."""
        self.edit_stream()
        self.preview(1)
        self.preview(2)
        real_unlink = Path.unlink

        def unlink(path, missing_ok=False):
            if path.name.startswith("clip-v1"):   # v1 is still playing in the tab
                raise PermissionError(13, "in use by another process")
            return real_unlink(path, missing_ok=missing_ok)

        def recycle(path):
            raise subprocess.CalledProcessError(1, ["powershell"])
        self.app.recycle = recycle
        with mock.patch.object(Path, "unlink", unlink):
            status, body = self.post_clip("approve", {"version": 2})
        self.assertEqual(status, 200, body)
        self.assertIn("finish it with Approve in the Clips tab", body["approve"]["error"])
        clip = self.clip()
        self.assertEqual((clip["state"], clip["approved"]), ("done", 2))
        self.assertEqual((self.dir / "output" / "clip.mp4").read_bytes(), b"video v2")
        self.assertTrue((self.dir / "clips" / "clip.md").is_file())
        self.assertEqual(sorted(p.name for p in (self.dir / "previews").iterdir()), ["clip-v1.md", "clip-v1.mp4"])

    def test_reject_recycle_failure_changes_nothing(self):
        self.edit_stream()
        self.preview(1)
        before = streams.load("777", self.sdir)

        def recycle(path):
            raise subprocess.CalledProcessError(1, ["powershell"])
        self.app.recycle = recycle
        status, body = self.post_clip("reject", {"reason": "dull"})
        self.assertEqual(status, 409, body)
        self.assertIn("try again", body["error"])
        self.assertEqual(streams.load("777", self.sdir), before)
        self.assertEqual(sorted(p.name for p in (self.dir / "previews").iterdir()), ["clip-v1.md", "clip-v1.mp4"])
        self.app.recycle = self.recycled.append
        real_unlink = Path.unlink

        def unlink(path, missing_ok=False):
            if path.name.startswith("clip-v1"):
                raise PermissionError(13, "in use by another process")
            return real_unlink(path, missing_ok=missing_ok)
        with mock.patch.object(Path, "unlink", unlink):   # a preview that cannot be deleted does not stop it
            status, body = self.post_clip("reject", {"reason": "dull"})
        self.assertEqual((status, self.clip()["state"]), (200, "rejected"), body)
        self.assertEqual(self.recycled, [self.fragment.resolve()])

    def test_feedback_versions_in_order(self):
        """Review Focus 5: feedback on v2 while v3 renders goes with v3's plan; v3 keeps `feedback`, next is v4."""
        self.edit_stream()
        self.preview(1)
        self.preview(2)
        v3 = self.submit_preview()
        self.assertEqual(self.clip()["state"], "rendering")
        status, body = self.post_clip("feedback", {"version": 2, "text": "  cut the intro, louder music  "})
        self.assertEqual((status, body["clips"]["c01"]["state"]), (200, "feedback"), body)
        self.end_preview(v3, 3)
        clip = self.clip()
        self.assertEqual(clip["state"], "feedback")   # the feedback came after v3 was submitted
        self.assertEqual([v["v"] for v in clip["versions"]], [1, 2, 3])
        self.assertEqual([(f["version"], f["text"]) for f in clip["feedback"]], [(2, "cut the intro, louder music")])
        self.assertRegex(clip["feedback"][0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
        self.preview(4)
        clip = self.clip()
        self.assertEqual([v["v"] for v in clip["versions"]], [1, 2, 3, 4])
        self.assertEqual(clip["state"], "preview")   # no feedback after v4 was submitted
        self.assertEqual(len(clip["feedback"]), 1)
        for body in ({"version": 2, "text": "  "}, {"version": 2}, {"text": "x"}):
            self.assertEqual(self.post_clip("feedback", body)[0], 400, body)
        self.assertEqual(self.post_clip("feedback", {"version": 9, "text": "x"})[0], 404)
        self.assertIn("feedback on v2", (self.dir / "notes" / "2026-11-01 777.md").read_text(encoding="utf-8"))

    def test_on_end_keeps_feedback_saved_meanwhile(self):
        """Ruling D15: on_end loads the state inside App.state_lock, so a change saved before it gets the lock stays."""
        self.edit_stream()
        job = self.submit_preview()
        mp4 = self.dir / "previews" / "clip-v1.mp4"
        mp4.write_bytes(b"v1")
        end = threading.Thread(target=job["on_end"], args=({"id": job["id"], "kind": "preview", "meta": job["meta"],
                                                             "code": 0, "lines": ["Preview: clip-v1.mp4"]},))
        with self.app.state_lock:
            end.start()
            time.sleep(0.2)
            self.assertTrue(end.is_alive())   # waits for the lock
            state = streams.load("777", self.sdir)   # what a route saves meanwhile
            state["clips"]["c01"]["feedback"] = [{"version": 1, "text": "x", "at": "2099-01-01T00:00:00.000Z"}]
            streams.save(state, self.sdir)
        end.join(5)
        clip = self.clip()
        self.assertEqual(clip["feedback"][0]["text"], "x")
        self.assertEqual(([v["v"] for v in clip["versions"]], clip["state"]), ([1], "feedback"))

    def test_reject_recycles_and_keeps_reason(self):
        self.edit_stream()
        self.preview(1)
        self.preview(2)
        status, body = self.post_clip("reject", {"reason": "not funny after all"})
        self.assertEqual(status, 200, body)
        self.assertEqual(list((self.dir / "previews").iterdir()), [])   # previews deleted (temp files)
        self.assertEqual(self.recycled, [self.fragment.resolve()])   # the fragment to the Recycle Bin
        clip = self.clip()
        self.assertEqual((clip["state"], clip["reject_reason"]), ("rejected", "not funny after all"))
        self.assertEqual(list((self.dir / "output").iterdir()) + list((self.dir / "clips").iterdir()), [])
        self.assertIn("not funny after all", (self.dir / "notes" / "2026-11-01 777.md").read_text(encoding="utf-8"))
        self.assertEqual(self.post_clip("reject", {"reason": "x"}, "c09")[0], 404)
        self.assertEqual(self.post_clip("reject", ["x"])[0], 400)

    def test_reject_retry_clip_without_previews(self):
        self.edit_stream()
        status, body = self.post_clip("reject", {"reason": "VOD is gone"}, "c02")
        self.assertEqual((status, body["clips"]["c02"]["state"]), (200, "rejected"), body)
        self.assertEqual(self.recycled, [])
        self.assertEqual(self.clip("c02")["reject_reason"], "VOD is gone")
        self.assertTrue(self.fragment.is_file())   # c01's fragment is not touched

    def test_transcript_clip_routes(self):
        """A transcript moment (x01) is a clip like c01: its Reject, Approve, Feedback and Retry routes exist."""
        env = mock.patch.dict(os.environ, {"COMPUTERNAME": "LAPTOP"})
        env.start()
        self.addCleanup(env.stop)
        self.moments_stream(status="editing", date="2026-11-01", processor="LAPTOP", picks={"x01": "picked"},
                            clips={"x01": {"inbox": f"inbox/{self.FRAGMENT}", "offset": 452.0, "state": "fetched"}})
        fragment = self.dir / "inbox" / self.FRAGMENT
        fragment.write_bytes(b"span")
        for action in ("approve", "feedback", "retry"):   # routed: the handler answers, not "no such route"
            status, body = self.post_clip(action, {"version": 1, "text": "x"}, "x01")
            self.assertNotEqual(body.get("error"), "not found", (action, status, body))
        status, body = self.post_clip("reject", {"reason": "starting screen, mic cut out"}, "x01")
        self.assertEqual((status, body["clips"]["x01"]["state"]), (200, "rejected"), body)
        self.assertEqual(self.recycled, [fragment.resolve()])
        self.assertEqual(self.post_clip("reject", {"reason": "x"}, "y01")[0], 404)

    def test_previews_route_only_previews(self):
        self.edit_stream()
        self.preview(1)
        blob = bytes(range(256)) * 4
        (self.dir / "previews" / "clip-v1.mp4").write_bytes(blob)
        resp, data = self.request("GET", "/previews/clip-v1.mp4")
        self.assertEqual((resp.status, data), (200, blob))
        resp, data = self.request("GET", "/previews/clip-v1.mp4", headers={"Range": "bytes=10-19"})
        self.assertEqual((resp.status, data), (206, blob[10:20]))
        (self.dir / "secret.mp4").write_bytes(b"x")
        (self.dir / "previews" / "clip-v2.part.mp4").write_bytes(b"half")
        for path in ("/previews/clip-v1.md", "/previews/..%2Fsecret.mp4", "/previews/%2E%2E%2Fsecret.mp4",
                     "/previews/clip-v2.part.mp4", "/previews/nope.mp4", "/previews/"):
            resp, _ = self.request("GET", path)
            self.assertEqual(resp.status, 404, path)
        state = streams.load("777", self.sdir)
        state["clips"]["c01"]["versions"].append({"v": 2, "file": "clip-v2.mp4", "plan": "c01.json",
                                                  "pc": "HOMEPC", "at": "2026-11-04T10:00:00.000Z"})
        streams.save(state, self.sdir)
        body = json.loads(self.request("GET", "/api/streams/777")[1])
        self.assertEqual(body["previews_here"], ["clip-v1.mp4"])   # v2 is on the other PC

    def test_stream_done_when_all_handled(self):
        self.edit_stream()
        self.preview(1)
        status, body = self.post_clip("approve", {"version": 1})
        self.assertEqual((status, body["status"]), (200, "previews"))
        status, body = self.post_clip("reject", {"reason": ""}, "c02")
        self.assertEqual((status, body["status"]), (200, "done"))   # c03 was skipped: it does not count
        self.assertEqual(streams.load("777", self.sdir)["status"], "done")
        self.assertIn('status: "done"', (self.dir / "notes" / "2026-11-01 777.md").read_text(encoding="utf-8"))

    def test_failed_preview_marked_and_no_file(self):
        self.edit_stream()
        plan_text = self.plan_file.read_text(encoding="utf-8")
        self.end_preview(self.submit_preview(), code=1, lines=["Rendering ...", "Command failed (1): ffmpeg -i x"])
        clip = self.clip()
        self.assertEqual(clip["state"], "preview failed: Command failed (1): ffmpeg -i x")
        self.assertEqual((clip.get("versions", []), clip["plan"]), ([], "c01.json"))
        self.assertEqual(self.plan_file.read_text(encoding="utf-8"), plan_text)   # the plan untouched
        self.assertEqual(list((self.dir / "previews").iterdir()), [])
        self.end_preview(self.submit_preview(), code=0, lines=["no preview line"])   # exit 0 without a file
        self.assertTrue(self.clip()["state"].startswith("preview failed:"))

    def test_stream_routes_wait_for_state_lock(self):
        """Ruling D15 / D1b carry: the fetch route checks and starts inside App.state_lock."""
        self.moments_stream(status="picked", picks={"c01": "picked"})
        results = []
        fetch_post = threading.Thread(target=lambda: results.append(
            self.request("POST", "/api/streams/777/fetch")[0].status))
        with self.app.state_lock:
            fetch_post.start()
            time.sleep(0.3)
            self.assertEqual(self.fetched, [])
        fetch_post.join(5)
        self.assertEqual((results, self.fetched), ([200], ["777"]))

    # --- Task 7: read routes of the new screens, Retry, hiding videos ----------------------------------------
    def api(self, method, path, body=None):
        """request() with the body parsed as JSON."""
        resp, data = self.request(method, path, body)
        return resp, json.loads(data or b"null")

    def version(self, n, name="x", pc=None, minute=0, here=True):
        """Version n of a preview; here: its mp4 and stub note are in the previews folder."""
        if here:
            (self.app.previews_dir / f"{name}-v{n}.mp4").write_bytes(b"video")
            (self.app.previews_dir / f"{name}-v{n}.md").write_text(f"cut plan of {name} v{n}", encoding="utf-8")
        return {"v": n, "file": f"{name}-v{n}.mp4", "plan": f"{name}.json", "pc": pc or streams.this_pc(),
                "at": f"2026-11-04T10:{minute:02d}:00.000Z"}

    def inbox_entry(self, name, state, versions=(), title=None, **extra):
        (self.app.plans_dir / f"{name}.json").write_text(json.dumps({"name": title or name}), encoding="utf-8")
        inboxreview.put(name, {"plan": f"{name}.json", "files": [], "state": state, "versions": list(versions),
                               **extra}, self.app.review_dir)

    def test_review_merges_stream_and_inbox(self):
        self.save_state(["c01"], status="previews", title="Friday",
                        clips={"c01": {"state": "preview", "plan": "x.json",
                                       "versions": [self.version(1, minute=1), self.version(2, minute=2)]}})
        self.inbox_entry("funny", "feedback", [self.version(1, "funny", pc="OTHERPC", here=False)], title="Funny one")
        _, items = self.api("GET", "/api/review")
        self.assertEqual([(i["kind"], i["state"]) for i in items], [("stream", "preview"), ("inbox", "feedback")])
        s, i = items
        self.assertEqual((s["vod"], s["cid"], s["title"], s["version"], s["file"], s["cut_plan"]),
                         ("777", "c01", "Friday · h", 2, "x-v2.mp4", "cut plan of x v2"))
        self.assertEqual((i["name"], i["title"], i["version"], i["file"], i["pc"], i["cut_plan"]),
                         ("funny", "Funny one", 1, None, "OTHERPC", ""))

    def test_review_skips_handled(self):
        clips = {"c01": {"state": "done"}, "c02": {"state": "rejected"}, "c03": {"state": "fetched"},
                 "c04": {"state": "preview failed: ffmpeg died"}, "c05": {"state": "rendering"}}
        self.save_state(["c01", "c02", "c03", "c04", "c05"], status="previews", clips=clips)
        self.inbox_entry("old", "done")
        self.inbox_entry("no", "rejected")
        _, items = self.api("GET", "/api/review")
        self.assertEqual(sorted((i["cid"], i["version"], i["file"]) for i in items),
                         [("c04", None, None), ("c05", None, None)])

    def test_claude_flips_at_30s(self):
        self.app.beat_file.parent.mkdir(parents=True, exist_ok=True)
        self.app.beat_file.write_text(json.dumps({"at": 1000.0}), encoding="utf-8")
        with mock.patch.object(dashboard.time, "time", return_value=1029.0):
            self.assertEqual(self.api("GET", "/api/claude")[1], {"active": True, "at": 1000.0})
        with mock.patch.object(dashboard.time, "time", return_value=1031.0):
            self.assertFalse(self.api("GET", "/api/claude")[1]["active"])

    def test_claude_without_or_with_broken_beat_file(self):
        self.assertEqual(self.api("GET", "/api/claude")[1], {"active": False, "at": None})
        self.app.beat_file.parent.mkdir(parents=True, exist_ok=True)
        for text in ("{half", '{"at": "soon"}', "[1]"):
            self.app.beat_file.write_text(text, encoding="utf-8")
            self.assertEqual(self.api("GET", "/api/claude")[1], {"active": False, "at": None}, text)

    def test_activity_steps(self):
        cases = {"1": ({"status": "transcribing"}, "intake", False, None, None),
                 "2": ({"status": "candidates"}, "moments", True, None, None),
                 "3": ({"status": "failed: fetch: VOD muted"}, "fetch", False, "Fetch failed: VOD muted.", "fetch"),
                 "4": ({"status": "failed: download broke."}, "intake", False, "Intake failed: download broke.", "intake"),
                 "5": ({"status": "skipped: VOD gone"}, "done", False, "Skipped: VOD gone.", None),
                 "6": ({"status": "candidates", "moments_error": "c03 has no hook"}, "moments", True,
                       "Claude's verdicts were refused: c03 has no hook.", None),
                 "7": ({"status": "editing", "clips": {"c01": {"state": "fetched"}}}, "edit", True, None, None),
                 "8": ({"status": "previews", "clips": {"c01": {"state": "preview failed: ffmpeg died"}}}, "preview",
                       False, "A preview failed: ffmpeg died.", "preview"),
                 "9": ({"status": "picked"}, "fetch", False, None, None),
                 "10": ({"status": "done"}, "done", False, None, None),
                 "11": ({"status": "previews", "clips": {"c01": {"state": "feedback"}}}, "preview", True, None, None),
                 "12": ({"status": "editing", "clips": {"c01": {"state": "rendering"}}}, "edit", False, None, None),
                 "13": ({"status": "fetching", "clips": {"c01": {"state": "fetched"}}}, "fetch", True, None, None)}
        for vod, (extra, *_) in cases.items():
            self.save(vod, title=f"stream {vod}", **extra)
        rows = {r["id"]: r for r in self.api("GET", "/api/activity")[1]}
        self.assertEqual(set(rows), set(cases))   # no inbox row: nothing in the inbox
        for vod, (_, step, waiting, error, retry) in cases.items():
            r = rows[vod]
            self.assertEqual((r["kind"], r["title"], r["step"], r["waiting_claude"], r["error"], r["retry"]),
                             ("stream", f"stream {vod}", step, waiting, error, retry), vod)

    def test_activity_newest_stream_first(self):
        self.save("1", created="2026-11-01T19:00:00Z")
        self.save("2", created="2026-11-03T19:00:00Z")
        self.assertEqual([r["id"] for r in self.api("GET", "/api/activity")[1]], ["2", "1"])

    def test_activity_inbox_row(self):
        (self.app.inbox / "new.mp4").write_bytes(b"x")
        rows = self.api("GET", "/api/activity")[1]
        self.assertEqual([(r["kind"], r["id"], r["step"], r["waiting_claude"], r["error"]) for r in rows],
                         [("inbox", "inbox", "edit", True, None)])
        (self.app.inbox / "new.mp4").unlink()
        self.inbox_entry("funny", "preview failed: ffmpeg died")
        self.inbox_entry("old", "done")
        (row,) = self.api("GET", "/api/activity")[1]
        self.assertEqual((row["step"], row["waiting_claude"], row["error"], row["retry"]),
                         ("preview", False, "A preview failed: ffmpeg died.", "preview"))
        inboxreview.put("funny", {"plan": "funny.json", "state": "rejected"}, self.app.review_dir)
        self.assertEqual(self.api("GET", "/api/activity")[1], [])   # only handled entries: no row

    def test_retry_failed_preview_becomes_feedback(self):
        self.save_state(["c01"], status="previews",
                        clips={"c01": {"state": "preview failed: ffmpeg died", "versions": [self.version(1)]}})
        resp, data = self.api("POST", "/api/streams/777/clips/c01/retry")
        self.assertEqual(resp.status, 200, data)
        clip = streams.load("777", self.sdir)["clips"]["c01"]
        self.assertEqual(clip["state"], "feedback")
        self.assertEqual((clip["feedback"][-1]["version"], clip["feedback"][-1]["text"]),
                         (1, "The preview failed (ffmpeg died); make it again."))
        self.inbox_entry("funny", "preview failed: no Preview: line")
        resp, data = self.api("POST", "/api/inbox-clips/funny/retry")
        self.assertEqual(resp.status, 200, data)
        e = inboxreview.get("funny", self.app.review_dir)
        self.assertEqual((e["state"], e["feedback"][-1]["version"], e["feedback"][-1]["text"]),
                         ("feedback", 0, "The preview failed (no Preview: line); make it again."))

    def test_retry_refused_when_not_failed(self):
        self.save_state(["c01"], status="previews", clips={"c01": {"state": "preview", "versions": [self.version(1)]}})
        self.inbox_entry("funny", "feedback")
        self.assertEqual(self.api("POST", "/api/streams/777/clips/c01/retry")[0].status, 409)
        self.assertEqual(self.api("POST", "/api/inbox-clips/funny/retry")[0].status, 409)
        self.assertEqual(self.api("POST", "/api/streams/777/clips/c02/retry")[0].status, 404)
        self.assertEqual(self.api("POST", "/api/inbox-clips/nope/retry")[0].status, 404)
        self.assertEqual(streams.load("777", self.sdir)["clips"]["c01"]["state"], "preview")

    def test_activity_inbox_file_under_review_is_not_new(self):
        """Previewed on the other PC: no plan here, but its (rejected, so kept) inbox-review entry names the file."""
        (self.app.inbox / "a.mp4").write_bytes(b"x")
        inboxreview.put("funny", {"plan": "funny.json", "files": ["inbox/a.mp4"], "state": "rejected"},
                        self.app.review_dir)
        self.assertEqual(self.api("GET", "/api/activity")[1], [])

    def test_activity_lists_failed_items(self):
        """Retry needs to know which clips / entries failed: the row lists them all (sorted), the error names the first."""
        self.save("1", status="previews", clips={"c03": {"state": "preview failed: b"},
                                                 "c01": {"state": "preview failed: a"}, "c02": {"state": "preview"}})
        self.save("2", status="previews", clips={"c01": {"state": "preview"}})
        self.inbox_entry("zed", "preview failed: z")
        self.inbox_entry("abe", "preview failed: y")
        rows = {r["id"]: r for r in self.api("GET", "/api/activity")[1]}
        self.assertEqual((rows["1"]["failed"], rows["1"]["error"]), (["c01", "c03"], "A preview failed: a."))
        self.assertEqual(rows["2"]["failed"], [])
        self.assertEqual((rows["inbox"]["failed"], rows["inbox"]["error"]), (["abe", "zed"], "A preview failed: y."))

    def test_review_newest_first(self):
        """Newest version / feedback first; an item rendering its first version (no stamps yet) is the newest."""
        self.save_state(["c01", "c02"], status="previews",
                        clips={"c01": {"state": "preview", "versions": [self.version(1, minute=1)]},
                               "c02": {"state": "rendering"}})
        self.inbox_entry("funny", "preview", [self.version(1, "funny", minute=5)])
        self.assertEqual([i["name"] for i in self.api("GET", "/api/review")[1]], ["c02", "funny", "c01"])

    def test_review_and_activity_survive_odd_fields(self):
        """A hand-edited or half-synced field must not take the whole screen down."""
        self.save_state(["c01", "c02"], status="previews",
                        clips={"c01": {"state": "feedback", "versions": "oops", "feedback": "oops"},
                               "c02": {"state": "preview", "versions": [self.version(1)]}})
        self.save("2", status="editing", clips=["not", "a", "dict"])
        resp, items = self.api("GET", "/api/review")
        self.assertEqual(resp.status, 200, items)
        self.assertEqual(sorted(i["cid"] for i in items), ["c01", "c02"])
        resp, rows = self.api("GET", "/api/activity")
        self.assertEqual(resp.status, 200, rows)
        self.assertEqual({r["id"]: (r["step"], r["failed"]) for r in rows}["2"], ("edit", []))

    def test_hide_refused_while_hidden_file_is_broken(self):
        """A half-synced hidden.json is not overwritten (that would un-hide every earlier video): 409, try again."""
        self.note("clip-a", "2026-11-01")
        self.note("clip-b", "2026-11-02")
        self.app.hidden_file.parent.mkdir(parents=True, exist_ok=True)
        self.app.hidden_file.write_text('["clip-a"', encoding="utf-8")
        resp, data = self.api("POST", "/api/videos/clip-b/hide")
        self.assertEqual(resp.status, 409, data)
        self.assertEqual(self.app.hidden_file.read_text(encoding="utf-8"), '["clip-a"')

    def note(self, name, date):
        (self.app.clip_notes / f"{name}.md").write_text(
            f'---\ntype: clip-log\ndate: {date}\noutput: "output/{name}.mp4"\nsources: []\nstatus: approved\n---\n'
            f"# {name}\n", encoding="utf-8")
        (self.app.output_dir / f"{name}.mp4").write_bytes(b"video")

    def test_hide_removes_from_list_keeps_stats(self):
        self.note("clip-a", "2026-11-01")
        self.note("clip-b", "2026-11-02")
        before = self.api("GET", "/api/stats")[1]
        self.assertEqual([v["name"] for v in self.api("GET", "/api/videos")[1]], ["clip-b", "clip-a"])
        for _ in range(2):
            resp, data = self.api("POST", "/api/videos/clip-a/hide")
            self.assertEqual(resp.status, 200, data)
        self.assertEqual([v["name"] for v in self.api("GET", "/api/videos")[1]], ["clip-b"])
        self.assertEqual(json.loads(self.app.hidden_file.read_text(encoding="utf-8")), ["clip-a"])
        self.assertEqual(self.api("GET", "/api/stats")[1], before)
        self.assertTrue((self.app.output_dir / "clip-a.mp4").exists())
        self.assertTrue((self.app.clip_notes / "clip-a.md").exists())
        self.assertEqual(self.api("POST", "/api/videos/nope/hide")[0].status, 404)

    def test_all_videos_marks_hidden(self):
        """?all=1 (the Stats screen): hidden videos stay in, marked, so their stats still count."""
        self.note("clip-a", "2026-11-01")
        self.note("clip-b", "2026-11-02")
        self.api("POST", "/api/videos/clip-a/hide")
        resp, data = self.api("GET", "/api/videos?all=1")
        self.assertEqual(resp.status, 200, data)
        self.assertEqual([(v["name"], v["hidden"]) for v in data], [("clip-b", False), ("clip-a", True)])

    def test_broken_hidden_file_hides_nothing(self):
        self.note("clip-a", "2026-11-01")
        self.app.hidden_file.parent.mkdir(parents=True, exist_ok=True)
        self.app.hidden_file.write_text('{"not": "a list"}', encoding="utf-8")
        self.assertEqual([v["name"] for v in self.api("GET", "/api/videos")[1]], ["clip-a"])


class PairPreview(unittest.TestCase):
    """A/B variants (notes/ab-variants-design.md): a pair of plans renders into one clip's version sequence."""
    FRAGMENT = Streams.FRAGMENT
    (setUp, tearDown, _work, _launch, _launch_fetch, request, save, moments_stream, edit_stream, api) = (
        Streams.setUp, Streams.tearDown, Streams._work, Streams._launch, Streams._launch_fetch, Streams.request,
        Streams.save, Streams.moments_stream, Streams.edit_stream, Streams.api)

    def plan(self, name, variant=None, note="", hook="h"):
        plan = {"name": "clip", "stream": "777", "candidate": "c01", "hook": hook,
                "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1.5, "zoom": [{"at": 0.2}]}]}
        if variant:
            plan.update(variant=variant, variant_note=note)
        (self.dir / "plans" / name).write_text(json.dumps(plan), encoding="utf-8")
        self.app.dry.mark(self.dir / "plans" / name)

    def submit(self, name, pair=False):
        """pair=True: plans.py put --pair sends "pair": true with each variant's preview request."""
        body = {"kind": "preview", "plan": name, **({"pair": True} if pair else {})}
        resp, data = self.request("POST", "/api/jobs", body)
        return resp.status, json.loads(data), (self.queue.submitted[-1] if self.queue.submitted else None)

    def pair(self):
        """plans.py put x.json --pair x.b.json --preview: both plans, both dry-run, then A's and B's preview job."""
        self.plan("x.json", "a", "big hook")
        self.plan("x.b.json", "b", "quiet hook")
        (sa, da, ja), (sb, db, jb) = self.submit("x.json", True), self.submit("x.b.json", True)
        self.assertEqual((sa, sb), (200, 200), (da, db))
        return ja, jb

    def end(self, job, v=None, code=0):
        lines = ["Done: ...", f"Preview: clip-v{v}.mp4"] if code == 0 else ["ffmpeg died"]
        job["on_end"]({"id": job["id"], "kind": "preview", "meta": job["meta"], "code": code, "lines": lines})

    def clip(self):
        return streams.load("777", self.sdir)["clips"]["c01"]

    def test_a_starts_a_round_b_joins_it(self):
        self.edit_stream()
        self.plan("x.json", "a")
        self.plan("x.b.json", "b")
        _, _, ja = self.submit("x.json", True)
        self.assertEqual((self.clip()["pair_round"], self.clip()["plan"], self.clip()["state"]),
                         (1, "x.json", "rendering"))
        self.assertEqual((ja["meta"]["variant"], ja["meta"]["pair"]), ("a", 1))
        _, _, jb = self.submit("x.b.json", True)
        clip = self.clip()
        self.assertEqual((clip["plan"], clip["plan_b"], clip["pair_round"], clip["pending"]),
                         ("x.json", "x.b.json", 1, ["a", "b"]))
        self.assertEqual((jb["meta"]["variant"], jb["meta"]["pair"]), ("b", 1))
        self.end(ja, 1)
        self.end(jb, 2)
        clip = self.clip()
        self.assertEqual([(v["v"], v["variant"], v["pair"]) for v in clip["versions"]], [(1, "a", 1), (2, "b", 1)])
        self.assertEqual((clip["state"], clip["pending"], clip["failed_variants"]), ("preview", [], []))

    def test_second_pair_is_round_two(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, 2)
        ja, jb = self.pair()
        self.assertEqual(self.clip()["pair_round"], 2)
        self.end(ja, 3)
        self.end(jb, 4)
        clip = self.clip()
        self.assertEqual([(v["v"], v["variant"], v["pair"]) for v in clip["versions"]],
                         [(1, "a", 1), (2, "b", 1), (3, "a", 2), (4, "b", 2)])
        self.assertEqual((clip["state"], clip["pair_round"]), ("preview", 2))

    def test_a_done_b_queued_stays_rendering(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.assertEqual((self.clip()["state"], self.clip()["pending"]), ("rendering", ["b"]))
        self.end(jb, 2)
        self.assertEqual((self.clip()["state"], self.clip()["pending"]), ("preview", []))

    def test_b_failing_after_a_keeps_failed_state(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, code=1)
        clip = self.clip()
        self.assertTrue(clip["state"].startswith("preview failed: "), clip["state"])
        self.assertIn("ffmpeg died", clip["state"])
        self.assertEqual(clip["failed_variants"], ["b"])
        ja, jb = self.pair()   # round 2: A fails first, B works after it
        self.end(ja, code=1)
        self.assertEqual(self.clip()["state"], "rendering")
        self.end(jb, 2)
        clip = self.clip()
        self.assertTrue(clip["state"].startswith("preview failed: "), clip["state"])
        self.assertEqual(clip["failed_variants"], ["a"])

    def test_both_failing(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, code=1)
        self.end(jb, code=1)
        clip = self.clip()
        self.assertEqual((clip["failed_variants"], clip["pending"], clip.get("versions")), (["a", "b"], [], None))
        self.assertTrue(clip["state"].startswith("preview failed: "))

    def test_retry_names_the_failed_variants(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, code=1)
        resp, data = self.api("POST", "/api/streams/777/clips/c01/retry")
        self.assertEqual(resp.status, 200, data)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["feedback"][-1]["variants"]), ("feedback", ["b"]))
        self.assertIn("ffmpeg died", clip["feedback"][-1]["text"])
        item = {"state": "preview failed: x", "failed_variants": ["a", "b"]}
        self.assertTrue(dashboard._retry_preview(item))
        self.assertEqual(item["feedback"][-1]["variants"], ["a", "b"])
        single = {"state": "preview failed: x"}
        dashboard._retry_preview(single)
        self.assertNotIn("variants", single["feedback"][-1])

    def test_retry_of_failed_a_stays_in_round(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, code=1)
        self.end(jb, 1)
        self.api("POST", "/api/streams/777/clips/c01/retry")
        status, data, ja2 = self.submit("x.json")   # plans.py put x.json --preview: the failed A again
        self.assertEqual(status, 200, data)
        self.assertEqual((self.clip()["pair_round"], ja2["meta"]["pair"], self.clip()["state"]), (1, 1, "rendering"))
        self.end(ja2, 2)
        clip = self.clip()
        self.assertEqual([(v["v"], v["variant"], v["pair"]) for v in clip["versions"]], [(1, "b", 1), (2, "a", 1)])
        self.assertEqual((clip["pair_round"], clip["failed_variants"]), (1, []))
        self.assertIn(clip["state"], ("preview", "feedback"))   # feedback: the Retry note may be newer than the job

    def test_version_snapshot(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, 2)
        a, b = self.clip()["versions"]
        self.assertEqual((a["note"], b["note"]), ("big hook", "quiet hook"))
        self.assertEqual(a["summary"], {"hook": "h", "length": 1.5, "zooms": 1, "note": "big hook"})
        self.assertEqual(set(a), {"v", "file", "plan", "pc", "at", "variant", "pair", "note", "summary"})

    def test_single_put_of_variant_plan_refused(self):
        self.edit_stream()
        self.plan("x.json", "a")   # no "pair" flag: a lone A
        status, data, _ = self.submit("x.json")
        self.assertEqual(status, 400)
        self.assertIn("use --pair", data["error"])
        self.plan("x.b.json", "b")   # a lone B: no round to join
        status, data, _ = self.submit("x.b.json")
        self.assertEqual(status, 400)
        self.assertIn("use --pair", data["error"])
        status, data, _ = self.submit("x.json")   # a stale dry-run x.b.json does not make a lone A a pair
        self.assertEqual(status, 400, data)
        self.assertIn("use --pair", data["error"])
        self.assertEqual((self.queue.submitted, self.clip()["state"]), ([], "fetched"))
        state = streams.load("777", self.sdir)
        state["clips"]["c01"]["pick"] = {"round": 1, "chosen": "a"}
        streams.save(state, self.sdir)
        (self.dir / "plans" / "x.b.json").unlink()
        status, data, job = self.submit("x.json")
        self.assertEqual(status, 200, data)
        self.assertNotIn("variant", job["meta"])
        self.end(job, 3)
        clip = self.clip()
        self.assertEqual(set(clip["versions"][0]), {"v", "file", "plan", "pc", "at"})
        self.assertFalse({"pair_round", "pending", "failed_variants", "plan_b"} & set(clip))

    def test_second_b_of_a_round_joins_it(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, 2)
        status, data, jb2 = self.submit("x.b.json")
        self.assertEqual(status, 200, data)
        self.assertEqual((jb2["meta"]["pair"], self.clip()["pending"], self.clip()["state"]), (1, ["b"], "rendering"))
        self.end(jb2, 3)
        self.assertEqual([(v["v"], v["variant"], v["pair"]) for v in self.clip()["versions"]],
                         [(1, "a", 1), (2, "b", 1), (3, "b", 1)])
        self.assertEqual(self.clip()["state"], "preview")

    def test_pair_after_failed_a_renders_both(self):
        """A failed, B ok; Claude answers with put --pair: A retries in round 1 and B joins it (no 400 halfway)."""
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, code=1)
        self.end(jb, 1)
        ja2, jb2 = self.pair()   # pair() asserts both submits are 200
        self.assertEqual((ja2["meta"]["pair"], jb2["meta"]["pair"], self.clip()["pending"]), (1, 1, ["a", "b"]))
        self.end(ja2, 2)
        self.end(jb2, 3)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["failed_variants"], clip["pair_round"]), ("preview", [], 1))
        self.assertEqual([(v["v"], v["variant"]) for v in clip["versions"]], [(1, "b"), (2, "a"), (3, "b")])

    def test_old_round_ending_late_leaves_the_new_round_alone(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        ja2, jb2 = self.pair()   # round 2 handed over while round 1's B still renders
        self.end(jb, code=1)
        clip = self.clip()
        self.assertEqual((clip["pair_round"], clip["pending"], clip["failed_variants"], clip["state"]),
                         (2, ["a", "b"], [], "rendering"))
        self.end(ja2, 2)
        self.end(jb2, 3)
        self.assertEqual(self.clip()["state"], "preview")

    def test_single_plan_unchanged(self):
        self.edit_stream()
        self.app.dry.mark(self.plan_file)
        status, data, job = self.submit("c01.json")
        self.assertEqual(status, 200, data)
        self.assertEqual(set(job["meta"]), {"plan", "stream", "candidate", "submitted"})
        self.end(job, 1)
        clip = self.clip()
        self.assertEqual(set(clip["versions"][0]), {"v", "file", "plan", "pc", "at"})
        self.assertFalse({"pair_round", "pending", "failed_variants", "plan_b"} & set(clip))
        self.assertEqual(clip["state"], "preview")



class Pick(unittest.TestCase):
    """Review's Pick of an A/B pair (notes/ab-variants-design.md): approve + record, or keep going with feedback."""
    FRAGMENT = Streams.FRAGMENT
    (setUp, tearDown, _work, _launch, _launch_fetch, request, save, moments_stream, edit_stream, api) = (
        Streams.setUp, Streams.tearDown, Streams._work, Streams._launch, Streams._launch_fetch, Streams.request,
        Streams.save, Streams.moments_stream, Streams.edit_stream, Streams.api)
    submit, clip = PairPreview.submit, PairPreview.clip

    def plan(self, name, variant=None, hook="h", note=""):
        plan = {"name": "clip", "stream": "777", "candidate": "c01", "hook": hook,
                "post": {"title": "t", "game": "Peak"},
                "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1.5}]}
        if variant:
            plan.update(variant=variant, variant_note=note)
        (self.dir / "plans" / name).write_text(json.dumps(plan), encoding="utf-8")
        self.app.dry.mark(self.dir / "plans" / name)

    def pair(self):
        self.plan("x.json", "a", "h", "calm")
        self.plan("x.b.json", "b", "LOUD", "loud")
        (sa, da, ja), (sb, db, jb) = self.submit("x.json", True), self.submit("x.b.json", True)
        self.assertEqual((sa, sb), (200, 200), (da, db))
        return ja, jb

    def end(self, job, v=None, code=0):
        """What render.py --preview leaves for version v (mp4 + log stub), then the job's on_end."""
        if code == 0:
            mp4 = self.dir / "previews" / f"clip-v{v}.mp4"
            mp4.write_bytes(f"video v{v}".encode())
            mp4.with_suffix(".md").write_text(
                f'---\ntype: clip-log\ndate: 2026-11-04\noutput: {json.dumps(str(mp4))}\n'
                f'sources: [{json.dumps(self.fragment.as_posix())}]\nhook: "h"\nduration: 2.0\nstream: "777"\n'
                f'candidate: c01\ntags: [clip]\n---\n# clip\n\n## Render 2026-11-04\n\n- Output: `{mp4}`\n',
                encoding="utf-8")
        lines = ["Done: ...", f"Preview: clip-v{v}.mp4"] if code == 0 else ["ffmpeg died"]
        job["on_end"]({"id": job["id"], "kind": "preview", "meta": job["meta"], "code": code, "lines": lines})

    def ready_pair(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, 2)

    def pick(self, body):
        resp, data = self.request("POST", "/api/streams/777/clips/c01/pick", body)
        return resp.status, json.loads(data)

    def post_approve(self, n):
        resp, data = self.request("POST", "/api/streams/777/clips/c01/approve", {"version": n})
        return resp.status, json.loads(data)

    def taste_lines(self):
        f = self.dir / "data" / "learning" / "taste.jsonl"
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def previews(self):
        return sorted(p.name for p in (self.dir / "previews").iterdir())

    def note(self):
        return (self.dir / "clips" / "clip.md").read_text(encoding="utf-8")

    def test_pick_without_feedback_approves_and_records(self):
        self.ready_pair()
        status, body = self.pick({"version": 2, "why": "the loud hook"})
        self.assertEqual(status, 200, body)
        clip = self.clip()
        self.assertEqual((clip["state"], clip["approved"]), ("done", 2))
        self.assertEqual((self.dir / "output" / "clip.mp4").read_bytes(), b"video v2")
        self.assertEqual(self.previews(), [])   # v1 deleted, v2 moved
        pick = clip["pick"]
        self.assertEqual({k: pick[k] for k in ("round", "chosen", "chosen_v", "differs", "why")},
                         {"round": 1, "chosen": "b", "chosen_v": 2, "differs": ["hook"], "why": "the loud hook"})
        self.assertRegex(pick["at"], r"^\d{4}-\d\d-\d\dT")
        lines = self.taste_lines()
        self.assertEqual(len(lines), 1)
        rec = lines[0]
        self.assertEqual((rec["chosen"], rec["chosen_v"], rec["round"], rec["video"], rec["differs"]),
                         ("b", 2, 1, "clip", ["hook"]))
        self.assertEqual((rec["stream"], rec["candidate"], rec["moment"], rec["game"]),
                         ("777", "c01", "fail", "Peak"))
        self.assertEqual((rec["a"]["note"], rec["b"]["note"]), ("calm", "loud"))
        self.assertIn('\npick: "b (hook)"\n', self.note())
        self.assertIn("status: approved", self.note())

    def test_pick_with_feedback_keeps_going(self):
        self.ready_pair()
        status, body = self.pick({"version": 1, "feedback": "shorter intro"})
        self.assertEqual(status, 200, body)
        clip = self.clip()
        self.assertEqual(clip["state"], "feedback")
        self.assertEqual(([v["v"] for v in clip["versions"]], clip["dropped"]), ([1], [2]))
        self.assertEqual({k: clip["feedback"][-1][k] for k in ("version", "text")},
                         {"version": 1, "text": "shorter intro"})
        self.assertIn("at", clip["feedback"][-1])
        self.assertEqual(clip["pick"]["chosen"], "a")
        self.assertEqual(self.previews(), ["clip-v1.md", "clip-v1.mp4", "clip-v2.md"])   # v2's stub kept
        self.assertEqual(len(self.taste_lines()), 1)
        import render
        self.assertEqual(render.preview_paths("clip", self.dir / "previews")[0].name, "clip-v3.mp4")
        status, data, job = self.submit("x.json")   # Claude's changed A: a plain single version now
        self.assertEqual(status, 200, data)
        self.assertNotIn("variant", job["meta"])
        self.end(job, 3)
        status, body = self.post_approve(3)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(self.taste_lines()), 1)
        self.assertIn('\npick: "a (hook)"\n', self.note())
        self.assertEqual(self.previews(), [])   # v1 deleted, v3 moved, v2's stub gone too

    def test_reject_after_pick_cleans_dropped(self):
        self.ready_pair()
        self.pick({"version": 1, "feedback": "shorter intro"})
        resp, data = self.request("POST", "/api/streams/777/clips/c01/reject", {"reason": "meh"})
        self.assertEqual(resp.status, 200, data)
        self.assertEqual(self.previews(), [])
        self.assertEqual(self.clip()["state"], "rejected")

    def test_pick_line_written_before_note_is_read(self):
        self.ready_pair()
        seen, real = [], dashboard.jobs.approve

        def approve(name, **kw):
            seen.append((Path(kw["notes_dir"]) / f"{name}.md").read_text(encoding="utf-8"))
            return real(name, **kw)

        with mock.patch.object(dashboard.jobs, "approve", approve):
            status, body = self.pick({"version": 2})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(seen), 1)
        self.assertIn('\npick: "b (hook)"\n', seen[0])
        self.assertTrue(seen[0].startswith("---\n"))
        self.assertLess(seen[0].index("pick:"), seen[0].index("\n---\n# clip"))   # inside the frontmatter

    def test_pick_refused_while_b_missing(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        before = self.clip()
        status, body = self.pick({"version": 1})
        self.assertEqual(status, 409)
        self.assertIn("B is not ready", body["error"])
        self.assertEqual(self.clip(), before)
        self.end(jb, code=1)   # B failed: still no pick (Approve of the lone A)
        status, body = self.pick({"version": 1})
        self.assertEqual(status, 409)
        self.assertIn("B is not ready", body["error"])
        self.assertEqual((self.taste_lines(), self.previews()), ([], ["clip-v1.md", "clip-v1.mp4"]))
        self.assertNotIn("pick", self.clip())

    def test_pick_refused_for_a_single_version_item(self):
        self.edit_stream()
        self.app.dry.mark(self.plan_file)
        status, data, job = self.submit("c01.json")
        self.assertEqual(status, 200, data)
        self.end(job, 1)
        status, body = self.pick({"version": 1})
        self.assertEqual(status, 400, body)
        self.assertEqual((self.clip()["state"], self.taste_lines()), ("preview", []))

    def test_pick_twice_refused(self):
        self.ready_pair()
        self.assertEqual(self.pick({"version": 1, "feedback": "shorter"})[0], 200)
        status, body = self.pick({"version": 1})
        self.assertEqual(status, 409, body)
        self.assertEqual(len(self.taste_lines()), 1)

    def test_pick_refused_for_an_old_version(self):
        self.ready_pair()
        status, data, jb2 = self.submit("x.b.json")   # a second B of round 1: v3 is the round's B now
        self.assertEqual(status, 200, data)
        self.end(jb2, 3)
        status, body = self.pick({"version": 2})
        self.assertEqual(status, 409, body)
        self.assertEqual(self.pick({"version": 3})[0], 200)
        self.assertEqual(self.taste_lines()[0]["chosen_v"], 3)

    def test_round_two_pick_deletes_round_one(self):
        self.ready_pair()
        self.request("POST", "/api/streams/777/clips/c01/feedback", {"version": 2, "text": "both too long"})
        ja, jb = self.pair()
        self.end(ja, 3)
        self.end(jb, 4)
        status, body = self.pick({"version": 3})
        self.assertEqual(status, 200, body)
        self.assertEqual((self.taste_lines()[0]["round"], self.clip()["pick"]["round"]), (2, 2))
        self.assertEqual(self.previews(), [])

    def test_bad_body_refused(self):
        self.ready_pair()
        for body in ({}, {"version": "2"}, {"version": 2, "feedback": 5}, {"version": 2, "why": ["x"]}):
            self.assertEqual(self.pick(body)[0], 400, body)

    def test_taste_write_error_does_not_fail_the_approve(self):
        self.ready_pair()
        with mock.patch.object(dashboard.taste, "append", side_effect=OSError("disk full")):
            status, body = self.pick({"version": 2})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.clip()["state"], "done")

    def test_approve_lone_version_records_no_pick(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, code=1)
        status, body = self.post_approve(1)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.taste_lines(), [])
        self.assertNotIn("pick:", self.note())
        self.assertNotIn("pick", self.clip())



class PairItem(unittest.TestCase):
    """Review's item of an A/B pair: `pair` carries the latest round's A and B (notes/ab-variants-design.md)."""
    FRAGMENT = Streams.FRAGMENT
    (setUp, tearDown, _work, _launch, _launch_fetch, request, save, save_state, moments_stream, edit_stream, api,
     version, inbox_entry) = (
        Streams.setUp, Streams.tearDown, Streams._work, Streams._launch, Streams._launch_fetch, Streams.request,
        Streams.save, Streams.save_state, Streams.moments_stream, Streams.edit_stream, Streams.api, Streams.version,
        Streams.inbox_entry)
    submit, clip = PairPreview.submit, PairPreview.clip
    plan, pair, end, ready_pair, pick = Pick.plan, Pick.pair, Pick.end, Pick.ready_pair, Pick.pick

    def item(self):
        (item,) = self.api("GET", "/api/review")[1]
        return item

    def stub(self, v):
        return (self.dir / "previews" / f"clip-v{v}.md").read_text(encoding="utf-8")

    def test_pair_item_has_both_with_notes(self):
        self.ready_pair()
        item = self.item()
        self.assertEqual((item["state"], item["version"]), ("preview", 2))
        pc = streams.this_pc()
        self.assertEqual(item["pair"], {
            "round": 1, "pending": [], "failed": [], "failed_why": {},
            "a": {"v": 1, "file": "clip-v1.mp4", "pc": pc, "note": "calm", "cut_plan": self.stub(1)},
            "b": {"v": 2, "file": "clip-v2.mp4", "pc": pc, "note": "loud", "cut_plan": self.stub(2)}})

    def test_pair_item_b_missing_is_null(self):
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, code=1)
        item = self.item()
        self.assertTrue(item["state"].startswith("preview failed"), item["state"])
        p = item["pair"]
        self.assertEqual((p["failed"], p["failed_why"], p["pending"], p["b"]), (["b"], {"b": "ffmpeg died"}, [], None))
        self.assertEqual((p["a"]["v"], p["a"]["note"]), (1, "calm"))

    def test_pair_item_after_retry_of_failed_b(self):
        """Retry: state `feedback` while failed_variants still names B until its new job ends (the card goes by the
        state, so no Approve / Retry then); B resubmitted: pending, state rendering."""
        self.edit_stream()
        ja, jb = self.pair()
        self.end(ja, 1)
        self.end(jb, code=1)
        resp, data = self.api("POST", "/api/streams/777/clips/c01/retry")
        self.assertEqual(resp.status, 200, data)
        item = self.item()
        p = item["pair"]
        self.assertEqual((item["state"], p["failed"], p["pending"], p["a"]["v"], p["b"]),
                         ("feedback", ["b"], [], 1, None))
        status, body, _ = self.submit("x.b.json")
        self.assertEqual(status, 200, body)
        item = self.item()
        self.assertEqual((item["state"], item["pair"]["pending"]), ("rendering", ["b"]))

    def test_pair_item_shows_pending(self):
        self.edit_stream()
        ja, _ = self.pair()
        self.end(ja, 1)
        item = self.item()
        self.assertEqual(item["state"], "rendering")   # no Approve (and no Pick) while B renders
        p = item["pair"]
        self.assertEqual((p["pending"], p["failed"], p["a"]["v"], p["b"]), (["b"], [], 1, None))

    def test_item_after_pick_with_feedback_is_single(self):
        self.ready_pair()
        status, body = self.pick({"version": 1, "feedback": "shorter intro"})
        self.assertEqual(status, 200, body)
        item = self.item()
        self.assertEqual((item["state"], item["pair"], item["version"], item["file"]),
                         ("feedback", None, 1, "clip-v1.mp4"))

    def test_single_item_pair_null(self):
        self.save_state(["c01"], status="previews",
                        clips={"c01": {"state": "preview", "versions": [self.version(1)]}})
        self.assertIsNone(self.item()["pair"])

    def test_pair_item_latest_round_and_latest_retry(self):
        """Round 2 only; a round's A or B is its highest version (a retry); an inbox entry gets the pair too."""
        def var(n, variant, rnd, note):
            return {**self.version(n, "funny", minute=n), "variant": variant, "pair": rnd, "note": note}
        self.inbox_entry("funny", "preview", [var(1, "a", 1, "r1a"), var(2, "b", 1, "r1b"), var(3, "a", 2, "r2a"),
                                              var(4, "b", 2, "r2b"), var(5, "a", 2, "r2a again")],
                         pair_round=2, pending=[], failed_variants=[], failed_why={})
        p = self.item()["pair"]
        self.assertEqual((p["round"], p["a"]["v"], p["a"]["note"], p["b"]["v"], p["b"]["cut_plan"]),
                         (2, 5, "r2a again", 4, "cut plan of funny v4"))


if __name__ == "__main__":
    unittest.main()
