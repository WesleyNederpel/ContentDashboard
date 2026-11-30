"""platforms.instagram_upload: resumable Reel upload (normal and Trial) through graph.facebook.com."""
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import instagram, instagram_upload  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FB = instagram.FB_GRAPH
URI = "https://rupload.facebook.com/ig-api-upload/v1/CONT"
CREDS = {"access_token": "EATOKEN", "account_id": "1784"}


class FakeHttp:
    def __init__(self, statuses=("FINISHED",), shared=False, media_error=None, events=None, read_error=None):
        self.calls, self.statuses, self.forms = [], list(statuses), []
        self.shared, self.media_error, self.events, self.read_error = shared, media_error, events, read_error

    def __call__(self, method, url, params=None, data=None, form=False, **kw):
        self.calls.append((method, url, dict(params or {}), dict(data or {})))
        self.forms.append(form)
        if self.events is not None:
            self.events.append((method, url.rsplit("/", 1)[-1]))
        if url.endswith("/1784/media"):
            if self.media_error and (data or {}).get("video_url"):
                raise self.media_error
            return {"id": "CONT", "uri": URI}
        if url.endswith("/CONT"):
            return {"status_code": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]}
        if url.endswith("/media_publish"):
            return {"id": "MEDIA"}
        if url.endswith("/MEDIA"):
            if self.read_error:
                raise self.read_error
            if self.shared is None:
                return {"permalink": "https://www.instagram.com/reel/XYZ/"}
            return {"permalink": "https://www.instagram.com/reel/XYZ/", "is_shared_to_feed": self.shared}
        raise AssertionError(url)


class FakeRaw:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, data=None, headers=None, timeout=120):
        self.calls.append((method, url, data, dict(headers or {}), timeout))
        return 200, {}, {"success": True}


class Upload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "v.mp4"
        self.path.write_bytes(b"VIDEOBYTES")
        self.http, self.raw, self.sleeps = FakeHttp(), FakeRaw(), []

    def serve(self, path):
        self.served = events = self.events if hasattr(self, "events") else []

        @contextlib.contextmanager
        def cm():
            events.append(("open", Path(path).name))
            try:
                yield "https://t.example/v.mp4"
            finally:
                events.append(("close",))
        return cm()

    def run_upload(self, creds=CREDS, trial=False):
        return instagram_upload.upload(creds, self.path, "cap #x", trial=trial, raw=self.raw, http=self.http,
                                       sleep=self.sleeps.append, serve=self.serve)

    def test_normal_reel_flow(self):
        self.assertEqual(self.run_upload(), {"id": "MEDIA", "url": "https://www.instagram.com/reel/XYZ/"})
        first = self.http.calls[0]
        self.assertEqual(first[:2], ("POST", f"{FB}/1784/media"))
        sent = {**first[2], **first[3]}
        self.assertEqual((sent["media_type"], sent["upload_type"], sent["caption"], sent["access_token"]),
                         ("REELS", "resumable", "cap #x", "EATOKEN"))
        self.assertNotIn("trial_params", sent)
        self.assertEqual(self.raw.calls, [("POST", URI, b"VIDEOBYTES", {
            "Authorization": "OAuth EATOKEN", "offset": "0", "file_size": "10"}, 600)])
        rest = [(c[0], c[1]) for c in self.http.calls[1:]]
        self.assertEqual(rest, [("GET", f"{FB}/CONT"), ("POST", f"{FB}/1784/media_publish"), ("GET", f"{FB}/MEDIA")])
        self.assertEqual(self.http.calls[1][2]["fields"], "status_code")
        self.assertEqual({**self.http.calls[2][2], **self.http.calls[2][3]}["creation_id"], "CONT")
        self.assertEqual(self.http.calls[3][2]["fields"], "permalink")
        self.assertEqual(self.sleeps, [])

    def test_trial_uses_video_url_json_body(self):
        result = self.run_upload(trial=True)
        first = self.http.calls[0]
        self.assertEqual(first[:2], ("POST", f"{FB}/1784/media"))
        self.assertIs(self.http.forms[0], False)
        body = first[3]
        self.assertEqual(body["video_url"], "https://t.example/v.mp4")
        self.assertEqual(body["trial_params"], {"graduation_strategy": "SS_PERFORMANCE"})
        self.assertEqual((body["media_type"], body["caption"], body["access_token"]), ("REELS", "cap #x", "EATOKEN"))
        self.assertNotIn("upload_type", body)
        self.assertNotIn("share_to_feed", body)
        self.assertEqual(self.raw.calls, [])
        self.assertEqual(self.http.calls[-1][2]["fields"], "permalink,is_shared_to_feed")
        self.assertEqual(result, {"id": "MEDIA", "url": "https://www.instagram.com/reel/XYZ/", "trial_ok": True})

    def test_trial_tunnel_stays_open_until_finished(self):
        self.events = []
        self.http = FakeHttp(["IN_PROGRESS", "FINISHED"], events=self.events)
        self.run_upload(trial=True)
        ev = self.events
        opened, closed = ev.index(("open", "v.mp4")), ev.index(("close",))
        polls = [i for i, e in enumerate(ev) if e == ("GET", "CONT")]
        publish = ev.index(("POST", "media_publish"))
        self.assertEqual(len(polls), 2)
        self.assertTrue(opened < ev.index(("POST", "media")) < polls[0] < polls[1] < closed < publish, ev)

    def test_trial_ok_false_when_shared_to_feed(self):
        self.http = FakeHttp(shared=True)
        self.assertIs(self.run_upload(trial=True)["trial_ok"], False)

    def test_trial_ok_false_when_field_missing(self):
        self.http = FakeHttp(shared=None)
        self.assertIs(self.run_upload(trial=True)["trial_ok"], False)

    def test_trial_read_failure_keeps_the_media_id(self):
        self.http = FakeHttp(read_error=PlatformError("HTTP 500: boom"))
        self.assertEqual(self.run_upload(trial=True), {"id": "MEDIA", "url": "", "trial_ok": False})

    def test_trial_permission_refusal_raises_trial_locked(self):
        self.http = FakeHttp(media_error=PlatformError("HTTP 400: Application does not have permission for this action"))
        with self.assertRaises(instagram_upload.TrialLocked):
            self.run_upload(trial=True)
        self.assertEqual(self.served[-1], ("close",))

    def test_trial_other_error_stays_platform_error(self):
        self.http = FakeHttp(media_error=PlatformError("HTTP 500: boom"))
        with self.assertRaises(PlatformError) as cm:
            self.run_upload(trial=True)
        self.assertNotIsInstance(cm.exception, instagram_upload.TrialLocked)

    def test_normal_reel_has_no_trial_ok_and_no_tunnel(self):
        self.assertNotIn("trial_ok", self.run_upload())
        self.assertFalse(hasattr(self, "served"))

    def test_ig_token_refused(self):
        with self.assertRaises(PlatformError) as cm:
            self.run_upload({"access_token": "IGOLD", "account_id": "1784"})
        self.assertEqual(str(cm.exception), instagram_upload.NEED_UNIFIED)
        self.assertEqual((self.http.calls, self.raw.calls), ([], []))

    def test_container_error_never_publishes(self):
        self.http = FakeHttp(["ERROR"])
        with self.assertRaisesRegex(PlatformError, "ERROR"):
            self.run_upload()
        self.assertFalse(any(c[1].endswith("/media_publish") for c in self.http.calls))

    def test_still_in_progress_gives_up_after_ten_polls(self):
        self.http = FakeHttp(["IN_PROGRESS"])
        with self.assertRaisesRegex(PlatformError, "IN_PROGRESS"):
            self.run_upload()
        self.assertEqual(sum(c[1].endswith("/CONT") for c in self.http.calls), 10)
        self.assertEqual(self.sleeps, [60] * 9)
        self.assertFalse(any(c[1].endswith("/media_publish") for c in self.http.calls))

    def test_waits_then_finishes(self):
        self.http = FakeHttp(["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
        self.assertEqual(self.run_upload()["id"], "MEDIA")
        self.assertEqual(self.sleeps, [60, 60])


class Views(unittest.TestCase):
    def test_views(self):
        http = lambda m, url, params=None, **kw: {"data": [{"name": "views", "values": [{"value": 812}]}]}  # noqa: E731
        self.assertEqual(instagram.views(CREDS, "MEDIA", http=http), 812)

    def test_views_absent(self):
        self.assertIsNone(instagram.views(CREDS, "MEDIA", http=lambda *a, **k: {"data": []}))


class SharedToFeed(unittest.TestCase):
    def test_shared_to_feed_reads_the_flag(self):
        calls = []

        def http(method, url, params=None, **kw):
            calls.append((method, url, params))
            return {"is_shared_to_feed": True}
        self.assertIs(instagram.shared_to_feed(CREDS, "MEDIA", http=http), True)
        self.assertEqual(calls[0][1], f"{instagram.FB_GRAPH}/MEDIA")
        self.assertEqual(calls[0][2]["fields"], "is_shared_to_feed")
        self.assertEqual(calls[0][2]["access_token"], CREDS["access_token"])

    def test_shared_to_feed_absent_is_none(self):
        self.assertIsNone(instagram.shared_to_feed(CREDS, "MEDIA", http=lambda *a, **k: {}))


if __name__ == "__main__":
    unittest.main()
