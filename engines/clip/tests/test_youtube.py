"""platforms.youtube: my Shorts with public stats, via the YouTube Data API v3 (API key)."""
import json
import sys
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import youtube  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FIX = HERE / "fixtures" / "platforms"


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeYouTube:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        assert params["key"] == "KEY"
        endpoint = urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]
        if endpoint == "channels":
            assert params["forHandle"] == "@wesley"
            return fixture("youtube_channels.json")
        if endpoint == "playlistItems":
            return fixture("youtube_playlistitems.json")[params.get("pageToken", "page1")]
        if endpoint == "videos":
            ids = params["id"].split(",")
            return {"items": [v for v in fixture("youtube_videos.json")["items"] if v["id"] in ids]}
        raise AssertionError(url)


CREDS = {"api_key": "KEY", "handle": "wesley"}


class YouTube(unittest.TestCase):
    def test_fetch_shorts_only(self):
        posts = youtube.fetch(CREDS, http=FakeYouTube())
        self.assertEqual(sorted(p.post_id for p in posts), ["short1", "short2"])
        p = next(p for p in posts if p.post_id == "short1")
        self.assertEqual((p.platform, p.views, p.likes, p.comments, p.shares), ("youtube", 1520, 88, 4, None))
        self.assertEqual(p.url, "https://www.youtube.com/shorts/short1")
        self.assertEqual(p.posted_at, "2026-11-02T18:00:00Z")

    def test_fetch_reports_duration(self):
        posts = {p.post_id: p for p in youtube.fetch(CREDS, http=FakeYouTube())}
        self.assertEqual(posts["short1"].duration, 29.0)
        self.assertEqual(posts["short2"].duration, 65.0)

    def test_pagination_follows_next_page_token(self):
        fake = FakeYouTube()
        youtube.fetch(CREDS, http=fake)
        pages = [c[1].get("pageToken") for c in fake.calls if c[0].endswith("playlistItems")]
        self.assertEqual(pages, [None, "P2"])

    def test_iso_duration(self):
        self.assertEqual([youtube.iso_duration_seconds(s) for s in ("PT1M5S", "PT45S", "PT1H", "P0D")],
                         [65, 45, 3600, 0])

    def test_missing_counts_are_none(self):
        p = next(p for p in youtube.fetch(CREDS, http=FakeYouTube()) if p.post_id == "short2")
        self.assertIsNone(p.likes)
        self.assertEqual(p.views, 900)

    def test_no_handle_raises_platformerror(self):
        with self.assertRaises(PlatformError) as cm:
            youtube.fetch({"api_key": "KEY"}, http=FakeYouTube())
        self.assertTrue(cm.exception.reconnect)


if __name__ == "__main__":
    unittest.main()
