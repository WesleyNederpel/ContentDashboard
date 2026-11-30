"""statsstore: post links (data/posts.json) and append-only stats snapshots (data/stats/*.jsonl)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import statsstore as st  # noqa: E402


def row(post_id, at, views, platform="tiktok"):
    return {"platform": platform, "post_id": post_id, "url": "", "caption": "", "posted_at": "",
            "views": views, "likes": None, "comments": None, "shares": None, "saves": None,
            "fetched_at": at, "source": "api"}


class StatsStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_links_roundtrip(self):
        self.assertEqual(st.load_links(self.dir), {"_ignored": []})
        st.link("lava", "tiktok", "123", "https://t/123", data_dir=self.dir)
        st.ignore("youtube", "abc", data_dir=self.dir)
        links = st.load_links(self.dir)
        self.assertEqual(links["lava"]["tiktok"], {"id": "123", "url": "https://t/123"})
        self.assertEqual(st.linked_post_ids(links), {("tiktok", "123"), ("youtube", "abc")})

    def test_unlink_moves_post_to_no_auto(self):
        st.link("lava", "tiktok", "123", "u", data_dir=self.dir, auto=True)
        self.assertEqual(st.load_links(self.dir)["lava"]["tiktok"], {"id": "123", "url": "u", "auto": True})
        self.assertEqual(st.unlink("lava", "tiktok", data_dir=self.dir), "123")
        links = st.load_links(self.dir)
        self.assertNotIn("tiktok", links.get("lava", {}))
        self.assertEqual(links["_no_auto"], ["tiktok:123"])
        self.assertIsNone(st.unlink("lava", "tiktok", data_dir=self.dir))
        st.link("lava", "tiktok", "123", "u", data_dir=self.dir)   # linking by hand stays possible, never auto
        self.assertEqual(st.load_links(self.dir)["lava"]["tiktok"], {"id": "123", "url": "u"})

    def test_linked_post_ids_skips_no_auto(self):
        links = {"_ignored": ["youtube:abc"], "_no_auto": ["tiktok:5"], "lava": {"tiktok": {"id": "1", "url": ""}}}
        self.assertEqual(st.linked_post_ids(links), {("tiktok", "1"), ("youtube", "abc")})
        st.save_links(links, self.dir)
        st.link("lava", "youtube", "x", "", data_dir=self.dir)   # must not choke on the _no_auto list

    def test_unreadable_posts_json_is_never_overwritten(self):
        bad = '{"lava": {"tiktok": {"id": "1"'   # half-written (OneDrive mid-sync)
        (self.dir / "posts.json").write_text(bad, encoding="utf-8")
        for write in (lambda: st.link("x", "tiktok", "2", "", data_dir=self.dir),
                      lambda: st.unlink("lava", "tiktok", data_dir=self.dir),
                      lambda: st.ignore("tiktok", "2", data_dir=self.dir)):
            with self.assertRaises(ValueError):
                write()
            self.assertEqual((self.dir / "posts.json").read_text(encoding="utf-8"), bad)
        self.assertEqual(st.load_links(self.dir), {"_ignored": []})   # reading for the screens stays forgiving

    def test_save_links_is_atomic(self):
        st.save_links({"_ignored": [], "x": {}}, self.dir)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["posts.json"])

    def test_append_and_read_by_month(self):
        n = st.append_snapshot([row("1", "2026-10-31T23:00:00Z", 5), row("1", "2026-11-01T01:00:00Z", 9)],
                               self.dir)
        self.assertEqual(n, 2)
        self.assertEqual(sorted(p.name for p in (self.dir / "stats").iterdir()),
                         ["2026-10.jsonl", "2026-11.jsonl"])
        self.assertEqual([r["views"] for r in st.read_rows(self.dir)], [5, 9])
        self.assertEqual([r["views"] for r in st.read_rows(self.dir, since="2026-11-01")], [9])

    def test_read_skips_corrupt_line(self):
        st.append_snapshot([row("1", "2026-11-02T10:00:00Z", 1)], self.dir)
        with (self.dir / "stats" / "2026-11.jsonl").open("a", encoding="utf-8") as f:
            f.write('{"broken\n')
        st.append_snapshot([row("1", "2026-11-02T11:00:00Z", 2)], self.dir)
        self.assertEqual([r["views"] for r in st.read_rows(self.dir)], [1, 2])

    def test_latest_per_hour_dedups(self):
        rows = [row("1", "2026-11-02T14:05:00Z", 100), row("1", "2026-11-02T14:40:00Z", 140),
                row("1", "2026-11-02T15:01:00Z", 200)]
        self.assertEqual([r["views"] for r in st.latest_per_hour(rows)], [140, 200])

    def test_latest_by_post(self):
        rows = [row("1", "2026-11-02T14:00:00Z", 1), row("1", "2026-11-02T16:00:00Z", 3),
                row("1", "2026-11-02T15:00:00Z", 2), row("9", "2026-11-02T15:00:00Z", 7, "youtube")]
        latest = st.latest_by_post(rows)
        self.assertEqual(latest[("tiktok", "1")]["views"], 3)
        self.assertEqual(latest[("youtube", "9")]["views"], 7)


if __name__ == "__main__":
    unittest.main()
