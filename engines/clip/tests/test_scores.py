"""scores: the equal-weight score of every linked video (views at day 1/3/7 against the 60-day median)."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import scores  # noqa: E402
import statsstore  # noqa: E402

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc).timestamp()
POSTED = "2026-11-10T00:00:00Z"
BASE_POSTED = "2026-11-01T00:00:00Z"


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(posted):
    return datetime.fromisoformat(posted.replace("Z", "+00:00"))


def rows_for(platform, post_id, posted, views_by_day, likes_by_day=None):
    """Snapshots at exactly day 1/3/7 (and none else) with the given views: {day: views} (and likes: {day: n})."""
    p = stamp(posted)
    return [{"platform": platform, "post_id": post_id, "posted_at": posted, "views": v,
             **({"likes": likes_by_day[d]} if likes_by_day and d in likes_by_day else {}),
             "fetched_at": iso(p + timedelta(days=d))} for d, v in views_by_day.items()]


class Scores(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.notes = Path(self._tmp.name) / "notes"
        self.notes.mkdir()
        self.links = {"_ignored": []}
        self.queue_trial = {"v1": {"trial": True}}

    def rows_at(self, hours):
        p = stamp(POSTED)
        """One snapshot per listed hour after the post; its views are hour + 15 (so the one at 70 h shows 85)."""
        return [{"platform": "tiktok", "post_id": "p", "posted_at": POSTED, "views": h + 15,
                 "fetched_at": iso(p + timedelta(hours=h))} for h in hours]

    def rows_with_posts(self, platform, n, linked=0):
        out = []
        for i in range(n):
            out += rows_for(platform, f"{platform}{i}", BASE_POSTED, {1: 50, 3: 100, 7: 150})
            if platform == "instagram" or i < linked:
                self.links[f"b-{platform}{i}"] = {platform: {"id": f"{platform}{i}", "url": ""}}
        return out

    def score_of(self, name, tiktok=None, youtube=None, instagram_trial_reel=None, instagram_reel=None,
                 instagram_trial=None, announcement=False, likes=None):
        """Five baseline posts per platform (day-3 medians: tiktok 100, youtube 50, Instagram Trial Reel 20,
        Instagram Reel 40), then the video with the given day-3 views (day 1 half, day 7 double)."""
        rows, links, queue = [], {"_ignored": []}, []
        for plat, med, trial in (("tiktok", 100, False), ("youtube", 50, False), ("instagram", 20, True),
                                 ("instagram", 40, False)):
            for i in range(5):
                pid, vid = f"{plat}-{med}-{i}", f"base-{plat}-{med}-{i}"
                rows += rows_for(plat, pid, BASE_POSTED, {1: med / 2, 3: med, 7: med * 2})
                if plat == "instagram":
                    links[vid] = {"instagram": {"id": pid, "url": ""}}
                    if trial:
                        queue.append({"name": vid, "instagram": {"trial": True}})
        mine = {}
        for link_key, row_plat, views, trial in (
                ("tiktok", "tiktok", tiktok, False), ("youtube", "youtube", youtube, False),
                ("instagram", "instagram", instagram_trial_reel, True),
                ("instagram", "instagram", instagram_reel, False),
                ("instagram_trial", "instagram", instagram_trial, True)):
            if views is None:
                continue
            pid = f"mine-{link_key}-{trial}"
            mine[link_key] = {"id": pid, "url": ""}
            n = (likes or {}).get(link_key)
            rows += rows_for(row_plat, pid, POSTED, {1: views / 2, 3: views, 7: views * 2},
                             None if n is None else {1: n / 2, 3: n, 7: n * 2})
            if link_key == "instagram" and trial:
                queue.append({"name": name, "instagram": {"trial": True}})
        links[name] = mine
        statsstore.append_snapshot(rows, self.data)
        statsstore.save_links(links, self.data)
        (self.data / "queue.json").write_text(json.dumps({"entries": queue}), encoding="utf-8")
        found = scores.video_scores(self.data, self.notes, now=lambda: NOW)
        return next(v for v in found if v["video"] == name)

    def test_equal_weight_mean_of_ratios(self):        # TikTok 2x its median, YouTube 1x, Instagram trial 0.5x at day 3
        v = self.score_of("v1", tiktok=200, youtube=50, instagram_trial_reel=10)   # medians 100, 50, 20
        self.assertAlmostEqual(v["score"][3], (2.0 + 1.0 + 0.5) / 3)

    def test_missing_platform_left_out_not_zero(self):
        v = self.score_of("v1", tiktok=200, youtube=50)
        self.assertAlmostEqual(v["score"][3], 1.5)

    def test_announcement_counts_trial_reel_only(self):
        v = self.score_of("a1", instagram_reel=1000, instagram_trial=10, announcement=True)
        self.assertEqual(set(v["platforms"]), {"instagram_trial"})

    def test_nearest_snapshot_within_12h_else_none(self):
        self.assertEqual(scores.views_at(self.rows_at(hours=[70, 85]), "tiktok", "p", POSTED, 3), 85)   # 72±12
        self.assertIsNone(scores.views_at(self.rows_at(hours=[50, 100]), "tiktok", "p", POSTED, 3))

    def test_baseline_needs_three_posts(self):
        b = scores.baselines(self.rows_with_posts("instagram", 2), self.links, self.queue_trial, NOW)
        self.assertNotIn(("instagram", "trial", 3), b)

    def test_tiktok_baseline_uses_unlinked_posts_too(self):
        b = scores.baselines(self.rows_with_posts("tiktok", 5, linked=1), self.links, {}, NOW)
        self.assertIn(("tiktok", None, 3), b)

    def test_baseline_median_and_old_posts_dropped(self):
        rows = self.rows_with_posts("tiktok", 3)
        rows += rows_for("tiktok", "old", "2026-08-01T00:00:00Z", {3: 99999})
        b = scores.baselines(rows, self.links, {}, NOW)
        self.assertEqual(b[("tiktok", None, 3)], 100)

    def test_instagram_trial_and_reel_baselines_separate(self):
        rows = self.rows_with_posts("instagram", 3)
        queue = {"b-instagram0": {"trial": True}, "b-instagram1": {"trial": True},
                 "b-instagram2": {"trial": True}}
        b = scores.baselines(rows, self.links, queue, NOW)
        self.assertIn(("instagram", "trial", 3), b)
        self.assertNotIn(("instagram", "reel", 3), b)

    def test_note_fields_and_tease(self):
        (self.notes / "v1.md").write_text(
            "---\ntype: clip-log\nhook: \"Wacht maar\"\nduration: 12.5\ngame: Among Us\n---\n"
            "## Cuts\n| # | Output | Source | Source time | What |\n|---|---|---|---|---|\n"
            "| 1 | 00:00.00-00:03.00 | `a.mp4` | 00:01.00-00:04.00 | tease: the fall |\n", encoding="utf-8")
        v = self.score_of("v1", tiktok=200)
        self.assertEqual((v["type"], v["hook"], v["duration"]), ("clip", "Wacht maar", 12.5))
        self.assertTrue(v["tease"])

    def game_of(self, name):
        return next(v for v in scores.video_scores(self.data, self.notes, now=lambda: NOW) if v["video"] == name)["game"]

    def queue_game(self, name, game):
        queue = json.loads((self.data / "queue.json").read_text(encoding="utf-8"))
        queue["entries"].append({"name": name, "game": game})
        (self.data / "queue.json").write_text(json.dumps(queue), encoding="utf-8")

    def test_game_from_the_plans_post_block(self):
        (self.notes / "v1.md").write_text(
            '---\ntype: clip-log\n---\n### Plan\n\n```json\n{"post": {"game": "GTA 6"}}\n```\n', encoding="utf-8")
        self.score_of("v1", tiktok=200)
        self.assertEqual(self.game_of("v1"), "GTA 6")

    def test_game_from_the_queue_entry_when_the_note_has_none(self):
        (self.notes / "v1.md").write_text('---\ntype: clip-log\ngame: ""\n---\n', encoding="utf-8")
        self.score_of("v1", tiktok=200)
        self.assertIsNone(self.game_of("v1"))
        self.queue_game("v1", "Minecraft")
        self.assertEqual(self.game_of("v1"), "Minecraft")

    def test_note_game_beats_the_queue(self):
        (self.notes / "v1.md").write_text(
            '---\ntype: clip-log\npost_caption: "x"\ngame: "Among Us"\n---\n', encoding="utf-8")
        self.score_of("v1", tiktok=200)
        self.queue_game("v1", "Minecraft")
        self.assertEqual(self.game_of("v1"), "Among Us")

    def test_likes_per_100_views_pooled_over_platforms(self):   # (10 + 5) likes / (200 + 50) views
        v = self.score_of("v1", tiktok=200, youtube=50, likes={"tiktok": 10, "youtube": 5})
        self.assertEqual(v["platforms"]["tiktok"]["likes"][3], 10)
        self.assertAlmostEqual(v["likes_per_100"][3], 6.0)

    def test_likes_per_100_leaves_out_a_platform_without_likes(self):
        v = self.score_of("v1", tiktok=200, youtube=50, likes={"tiktok": 10})
        self.assertAlmostEqual(v["likes_per_100"][3], 5.0)

    def test_likes_per_100_none_without_likes_and_score_stays_views_only(self):
        v = self.score_of("v1", tiktok=200, youtube=50)
        self.assertIsNone(v["likes_per_100"][3])
        w = self.score_of("v2", tiktok=200, youtube=50, likes={"tiktok": 100})
        self.assertAlmostEqual(w["score"][3], v["score"][3])


if __name__ == "__main__":
    unittest.main()
