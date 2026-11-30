"""platforms.tiktok_upload: one video as an inbox draft (Content Posting API, upload mode), and its status."""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import tiktok_upload  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

MB = 1024 * 1024
NOW = 1_800_000_000.0


def creds(**over):
    c = {"client_key": "CK", "client_secret": "CS", "access_token": "AT", "refresh_token": "RT",
         "expires_at": NOW + 7200, "refresh_expires_at": NOW + 86400 * 100}
    c.update(over)
    return c


class FakeApi:
    def __init__(self, init=None, status=None):
        self.calls = []
        self.init = init if init is not None else {
            "data": {"publish_id": "v_inbox_file~1", "upload_url": "https://open-upload.tiktokapis.com/u/1"},
            "error": {"code": "ok"}}
        self.status = status

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, data, dict(headers or {})))
        if url.endswith("/oauth/token/"):
            return {"access_token": "NEW", "refresh_token": "RT2", "expires_in": 7200, "refresh_expires_in": 9}
        return self.init if "inbox/video/init" in url else self.status


class FakeRaw:
    def __init__(self, last=201):
        self.calls = []
        self.last = last

    def __call__(self, method, url, data=None, headers=None, timeout=120):
        self.calls.append((method, url, len(data or b""), dict(headers or {})))
        done = headers["Content-Range"].split("/")[0].endswith(str(int(headers["Content-Range"].split("/")[1]) - 1))
        return (self.last if done else 206), {}, {}


class Chunks(unittest.TestCase):
    def test_chunks_small_and_large(self):
        self.assertEqual(tiktok_upload.chunks(30 * MB), (30 * MB, 1))
        self.assertEqual(tiktok_upload.chunks(64 * MB), (64 * MB, 1))
        self.assertEqual(tiktok_upload.chunks(100 * MB), (10 * MB, 10))
        self.assertEqual(tiktok_upload.chunks(105 * MB), (10 * MB, 10))   # the last chunk takes the rest


class Upload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, size):
        f = Path(self.tmp.name) / "v.mp4"
        with open(f, "wb") as fh:
            fh.truncate(size)
        return f

    def test_upload_small_file_one_put(self):
        api, raw = FakeApi(), FakeRaw()
        out = tiktok_upload.upload(creds(), self.file(1000), http=api, raw=raw, now=lambda: NOW)
        self.assertEqual(out, {"publish_id": "v_inbox_file~1", "upload_http": 201})
        method, url, body, headers = api.calls[0]
        self.assertEqual((method, url), ("POST", "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"))
        self.assertEqual(body, {"source_info": {"source": "FILE_UPLOAD", "video_size": 1000, "chunk_size": 1000,
                                                "total_chunk_count": 1}})
        self.assertEqual(headers["Authorization"], "Bearer AT")
        self.assertEqual(raw.calls, [("PUT", "https://open-upload.tiktokapis.com/u/1", 1000,
                                      {"Content-Type": "video/mp4", "Content-Length": "1000",
                                       "Content-Range": "bytes 0-999/1000"})])

    def test_upload_puts_every_chunk_with_ranges(self):
        size = 75 * MB + 3
        raw = FakeRaw()
        tiktok_upload.upload(creds(), self.file(size), http=FakeApi(), raw=raw, now=lambda: NOW)
        self.assertEqual(len(raw.calls), 7)
        self.assertEqual(raw.calls[0][3]["Content-Range"], f"bytes 0-{10 * MB - 1}/{size}")
        self.assertEqual(raw.calls[-1][2], 15 * MB + 3)
        self.assertEqual(raw.calls[-1][3]["Content-Range"], f"bytes {60 * MB}-{size - 1}/{size}")

    def test_upload_unconfirmed_file_raises(self):
        """TikTok answers 201 once it has the whole file; anything else on the last part means it never got it."""
        with self.assertRaises(PlatformError) as cm:
            tiktok_upload.upload(creds(), self.file(1000), http=FakeApi(), raw=FakeRaw(last=206), now=lambda: NOW)
        self.assertIn("HTTP 206", str(cm.exception))

    def test_upload_refreshes_an_old_token_first(self):
        api, got = FakeApi(), []
        tiktok_upload.upload(creds(expires_at=NOW), self.file(10), http=api, raw=FakeRaw(), now=lambda: NOW,
                             on_tokens=got.append)
        self.assertEqual(got[0]["access_token"], "NEW")
        self.assertEqual(api.calls[1][3]["Authorization"], "Bearer NEW")

    def test_init_error_raises(self):
        api = FakeApi(init={"error": {"code": "scope_not_authorized", "message": "no"}})
        with self.assertRaises(PlatformError) as cm:
            tiktok_upload.upload(creds(), self.file(10), http=api, raw=FakeRaw(), now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)
        api = FakeApi(init={"error": {"code": "spam_risk_too_many_pending_share", "message": "too many"}})
        with self.assertRaises(PlatformError) as cm:
            tiktok_upload.upload(creds(), self.file(10), http=api, raw=FakeRaw(), now=lambda: NOW)
        self.assertFalse(cm.exception.reconnect)


class Status(unittest.TestCase):
    def test_status_complete_gives_post_id(self):
        api = FakeApi(status={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7701]},
                              "error": {"code": "ok"}})
        out = tiktok_upload.status(creds(), "p1", http=api, now=lambda: NOW)
        self.assertEqual(out, {"status": "PUBLISH_COMPLETE", "post_id": "7701", "error": None})
        self.assertEqual(api.calls[0][1], "https://open.tiktokapis.com/v2/post/publish/status/fetch/")
        self.assertEqual(api.calls[0][2], {"publish_id": "p1"})

    def test_status_waiting(self):
        api = FakeApi(status={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
        self.assertEqual(tiktok_upload.status(creds(), "p1", http=api, now=lambda: NOW),
                         {"status": "SEND_TO_USER_INBOX", "post_id": None, "error": None})

    def test_status_failed_gives_reason(self):
        api = FakeApi(status={"data": {"status": "FAILED", "fail_reason": "file_format_check_failed"},
                              "error": {"code": "ok"}})
        out = tiktok_upload.status(creds(), "p1", http=api, now=lambda: NOW)
        self.assertEqual((out["status"], out["error"]), ("FAILED", "file_format_check_failed"))


if __name__ == "__main__":
    unittest.main()
