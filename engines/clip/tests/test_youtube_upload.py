"""platforms.youtube_upload: one resumable upload to my channel, private, with title/description/tags."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import youtube_upload  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

NOW = 1_800_000_000.0
LOC = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=XYZ"


class FakeRaw:
    def __init__(self, location=LOC, body=None):
        self.calls = []
        self.location, self.body = location, body if body is not None else {"id": "VID123"}

    def __call__(self, method, url, data=None, headers=None, timeout=120):
        self.calls.append((method, url, data, dict(headers or {})))
        if len(self.calls) == 1:
            return 200, ({"Location": self.location} if self.location else {}), {}
        return 200, {}, self.body


def creds():
    return {"client_id": "CID", "client_secret": "CS", "token": "TOK", "refresh": "R",
            "token_expires_at": NOW + 3600}


class Upload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "v.mp4"
        self.file.write_bytes(b"x" * 1234)

    def tearDown(self):
        self.tmp.cleanup()

    def test_upload_sends_metadata_then_bytes(self):
        raw = FakeRaw()
        out = youtube_upload.upload(creds(), self.file, "Titel", "Beschrijving #wesleynederpel", ["gtav", "twitch"],
                                    raw=raw, now=lambda: NOW)
        self.assertEqual(out, {"id": "VID123", "url": "https://www.youtube.com/shorts/VID123"})
        (m1, u1, d1, h1), (m2, u2, d2, h2) = raw.calls
        self.assertEqual(m1, "POST")
        self.assertTrue(u1.startswith("https://www.googleapis.com/upload/youtube/v3/videos?"))
        self.assertIn("uploadType=resumable", u1)
        meta = json.loads(d1.decode())
        self.assertEqual(meta["snippet"]["title"], "Titel")
        self.assertEqual(meta["snippet"]["categoryId"], "20")
        self.assertEqual(meta["snippet"]["tags"], ["gtav", "twitch"])
        self.assertEqual(meta["status"]["privacyStatus"], "private")
        self.assertIs(meta["status"]["selfDeclaredMadeForKids"], False)
        self.assertEqual(h1["X-Upload-Content-Length"], "1234")
        self.assertEqual(h1["X-Upload-Content-Type"], "video/mp4")
        self.assertEqual(h1["Authorization"], "Bearer TOK")
        self.assertEqual((m2, u2, d2), ("PUT", LOC, b"x" * 1234))

    def test_upload_without_location_fails(self):
        with self.assertRaises(PlatformError):
            youtube_upload.upload(creds(), self.file, "T", "D", [], raw=FakeRaw(location=None), now=lambda: NOW)

    def test_upload_without_id_fails(self):
        with self.assertRaises(PlatformError):
            youtube_upload.upload(creds(), self.file, "T", "D", [], raw=FakeRaw(body={}), now=lambda: NOW)

    def test_long_fields_are_cut(self):
        raw = FakeRaw()
        youtube_upload.upload(creds(), self.file, "T" * 150, "D" * 6000, ["abcdefghij"] * 80, raw=raw,
                              now=lambda: NOW)
        meta = json.loads(raw.calls[0][2].decode())
        self.assertEqual(len(meta["snippet"]["title"]), 100)
        self.assertEqual(len(meta["snippet"]["description"]), 5000)
        self.assertLessEqual(sum(len(t) for t in meta["snippet"]["tags"]), 500)


if __name__ == "__main__":
    unittest.main()
