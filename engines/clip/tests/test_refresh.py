"""refresh.refresh_all: every connected platform fetched on its own; snapshots appended; tokens stored."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import refresh  # noqa: E402
import statsstore  # noqa: E402
from platforms.base import PlatformError, Post  # noqa: E402

NOW = 1_800_000_000.0


class FakeCreds:
    def __init__(self, data):
        self.data, self.saved = data, {}

    def get(self, platform):
        return dict(self.data.get(platform, {}))

    def put(self, platform, **values):
        self.saved.setdefault(platform, {}).update(values)

    def status(self):
        return {p: {"connected": p in self.data} for p in ("tiktok", "instagram", "youtube")}


def post(platform, pid):
    return Post(platform, pid, "", "", "2026-11-02T10:00:00Z", 10, 1, 0, 0)


def tiktok_fail(creds, **kw):
    raise PlatformError("TikTok login expired", reconnect=True)


class Refresh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.status_file = self.dir / "refresh_status.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_all(self, connectors, creds):
        return refresh.refresh_all(connectors, creds, self.dir, now=lambda: NOW, status_file=self.status_file,
                                   lock_file=self.dir / "refresh.lock")

    def test_one_platform_failing_keeps_others(self):
        creds = FakeCreds({"tiktok": {"x": 1}, "youtube": {"x": 1}})
        result = self.run_all({"tiktok": tiktok_fail, "youtube": lambda c, **k: [post("youtube", "a")]}, creds)
        self.assertFalse(result["tiktok"]["ok"])
        self.assertTrue(result["tiktok"]["reconnect"])
        self.assertEqual((result["youtube"]["ok"], result["youtube"]["posts"]), (True, 1))
        self.assertEqual([r["post_id"] for r in statsstore.read_rows(self.dir)], ["a"])
        self.assertTrue(self.status_file.exists())

    def test_unconnected_platform_skipped(self):
        result = self.run_all({"instagram": lambda c, **k: self.fail("called")}, FakeCreds({}))
        self.assertEqual(result["instagram"], {"ok": False, "posts": 0, "error": "not connected",
                                               "reconnect": False, "at": result["instagram"]["at"]})

    def test_new_tokens_saved(self):
        creds = FakeCreds({"tiktok": {"x": 1}})
        self.run_all({"tiktok": lambda c, **k: ([post("tiktok", "1")], {"access_token": "NEW"})}, creds)
        self.assertEqual(creds.saved["tiktok"], {"access_token": "NEW"})

    def test_unchanged_and_ignored_posts_not_stored_again(self):
        """I4: an hourly snapshot only stores posts whose counts changed (and never ignored posts)."""
        creds = FakeCreds({"youtube": {"x": 1}})
        statsstore.ignore("youtube", "b", self.dir)
        conn = {"youtube": lambda c, **k: [post("youtube", "a"), post("youtube", "b")]}
        self.run_all(conn, creds)
        result = refresh.refresh_all(conn, creds, self.dir, now=lambda: NOW + 3600, status_file=self.status_file,
                                     lock_file=self.dir / "refresh.lock")
        self.assertEqual([r["post_id"] for r in statsstore.read_rows(self.dir)], ["a"])
        self.assertEqual(result["youtube"]["posts"], 2)

    def test_missing_views_counted(self):
        """I5: say when a platform gives no view counts (e.g. Instagram insights permission missing)."""
        p = post("instagram", "r1")
        p.views = None
        result = self.run_all({"instagram": lambda c, **k: ([p], None)}, FakeCreds({"instagram": {"x": 1}}))
        self.assertEqual(result["instagram"]["missing_views"], 1)

    def test_tokens_saved_when_fetch_fails_after_refresh(self):
        """I6: a refreshed token must be stored even if the video list then fails."""
        def fetch(c, on_tokens=None, **k):
            on_tokens({"access_token": "NEW", "refresh_token": "R2"})
            raise PlatformError("network down")
        creds = FakeCreds({"tiktok": {"x": 1}})
        self.run_all({"tiktok": fetch}, creds)
        self.assertEqual(creds.saved["tiktok"]["refresh_token"], "R2")

    def test_second_run_skipped_while_locked(self):
        """I6: the hourly task and the Refresh button must not refresh tokens at the same time."""
        lock = self.dir / "refresh.lock"
        lock.write_text("busy")
        result = refresh.refresh_all({"youtube": lambda c, **k: self.fail("ran")}, FakeCreds({"youtube": {"x": 1}}),
                                     self.dir, now=lambda: NOW, status_file=self.status_file, lock_file=lock)
        self.assertEqual(result["youtube"]["error"], "another refresh is running")

    def test_fetched_at_same_for_one_run(self):
        creds = FakeCreds({"tiktok": {"x": 1}, "youtube": {"x": 1}})
        self.run_all({"tiktok": lambda c, **k: ([post("tiktok", "1")], None),
                      "youtube": lambda c, **k: [post("youtube", "2")]}, creds)
        stamps = {r["fetched_at"] for r in statsstore.read_rows(self.dir)}
        self.assertEqual(stamps, {"2027-01-15T08:00:00Z"})

    def test_row_rewritten_once_when_duration_appears(self):
        creds = FakeCreds({"tiktok": {"x": 1}})
        self.run_all({"tiktok": lambda c, **k: [post("tiktok", "1")]}, creds)
        with_len = Post("tiktok", "1", "", "", "2026-11-02T10:00:00Z", 10, 1, 0, 0, duration=37.0)
        conn = {"tiktok": lambda c, **k: [with_len]}
        for hour in (1, 2):
            refresh.refresh_all(conn, creds, self.dir, now=lambda h=hour: NOW + 3600 * h,
                                status_file=self.status_file, lock_file=self.dir / "refresh.lock")
        rows = statsstore.read_rows(self.dir)
        self.assertEqual([r.get("duration") for r in rows], [None, 37.0])


if __name__ == "__main__":
    unittest.main()
