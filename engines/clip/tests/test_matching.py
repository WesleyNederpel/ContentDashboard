"""matching: which video a new platform post probably is (date after the render + caption vs hook words)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import matching  # noqa: E402
import statsstore  # noqa: E402

LAVA = {"name": "2026-11-02-lava-easter-egg", "date": "2026-11-02", "hook": "Mijn fail is nu een *easter egg*",
        "plan": {"segments": [{"note": "deze easter egg is weer zo jammer (the RIP50 lava pit)"}]}}
OTHER = {"name": "2026-11-02-freaky-radio", "date": "2026-11-02", "hook": "Wat zegt die radio?",
         "plan": {"segments": [{"note": "radio talks back"}]}}
CHICKEN = {"name": "2026-10-29-farm-chicken", "date": "2026-10-29", "hook": "NIET DE KIP", "plan": None}


def post(caption, posted_at, platform="tiktok", post_id="1"):
    return {"platform": platform, "post_id": post_id, "caption": caption, "posted_at": posted_at,
            "fetched_at": "2026-11-03T10:00:00Z", "views": 5}


class Matching(unittest.TestCase):
    def test_post_before_render_scores_zero(self):
        self.assertEqual(matching.score(post("easter egg", "2026-11-01T10:00:00Z"), LAVA), 0)

    def test_hook_words_beat_date_only(self):
        p = post("mijn fail is nu een easter egg #minecraft #lava", "2026-11-02T19:00:00Z")
        self.assertGreater(matching.score(p, LAVA), matching.score(p, OTHER))
        self.assertEqual(matching.suggest(p, [OTHER, LAVA, CHICKEN])["video"], LAVA["name"])

    def test_no_suggestion_below_threshold(self):
        p = post("totally unrelated caption", "2026-12-30T10:00:00Z")
        self.assertIsNone(matching.suggest(p, [LAVA, CHICKEN]))

    def test_odd_plan_shapes_never_crash(self):
        """M5: hand-edited plans can be valid JSON of the wrong shape."""
        p = post("easter egg", "2026-11-02T19:00:00Z")
        for plan in ([1, 2], {"segments": "x"}, {"segments": [3, {"note": None}, {"note": "egg"}]}):
            matching.score(p, {**LAVA, "plan": plan})

    def test_unlinked_excludes_linked_and_ignored(self):
        rows = [post("a", "2026-11-02T19:00:00Z", post_id="1"), post("b", "2026-11-02T19:00:00Z", post_id="2"),
                post("c", "2026-11-02T19:00:00Z", post_id="3"), post("a", "2026-11-02T19:00:00Z", post_id="1")]
        links = {"lava": {"tiktok": {"id": "1", "url": ""}}, "_ignored": ["tiktok:2"]}
        self.assertEqual([r["post_id"] for r in matching.unlinked(rows, links)], ["3"])

    def test_unlinked_omits_a_post_linked_as_instagram_trial(self):   # the stats row says instagram
        rows = [post("a", "2026-11-02T19:00:00Z", platform="instagram", post_id="tr1")]
        links = {"promo": {"instagram_trial": {"id": "tr1", "url": ""}}}
        self.assertEqual(matching.unlinked(rows, links), [])


QUAD = {"name": "2026-11-22-waar-is-mijn-quad", "date": "2026-11-22", "hook": "Waar is mijn *QUAD*?!",
        "duration": 37.4, "plan": None}
BIER = {"name": "2026-11-22-zeven-biertjes", "date": "2026-11-22", "hook": "Zeven biertjes", "duration": 52.0,
        "plan": None}
TWIN = {"name": "2026-11-22-quad-kort", "date": "2026-11-21", "hook": "Licor 43", "duration": 37.0, "plan": None}


def lpost(duration, posted_at="2026-11-23T18:00:00Z", caption="", platform="tiktok", post_id="1"):
    return {**post(caption, posted_at, platform, post_id), "duration": duration, "url": "u" + post_id}


EMPTY = {"_ignored": []}


class AutoMatch(unittest.TestCase):
    def test_length_and_date_link_the_one_fit(self):
        self.assertEqual(matching.auto_match(lpost(37.6), [QUAD, BIER], EMPTY), QUAD["name"])

    def test_length_off_by_more_than_a_second_is_no_fit(self):
        self.assertIsNone(matching.auto_match(lpost(38.5), [QUAD, BIER], EMPTY))

    def test_post_before_video_or_after_14_days_is_no_fit(self):
        self.assertIsNone(matching.auto_match(lpost(37.4, "2026-11-21T18:00:00Z"), [QUAD], EMPTY))
        self.assertIsNone(matching.auto_match(lpost(37.4, "2026-12-07T18:00:00Z"), [QUAD], EMPTY))
        self.assertEqual(matching.auto_match(lpost(37.4, "2026-12-06T18:00:00Z"), [QUAD], EMPTY), QUAD["name"])

    def test_no_duration_never_links(self):
        self.assertIsNone(matching.auto_match(lpost(None), [QUAD], EMPTY))
        self.assertIsNone(matching.auto_match(post("quad", "2026-11-23T18:00:00Z"), [QUAD], EMPTY))
        self.assertIsNone(matching.auto_match(lpost(37.4), [{**QUAD, "duration": None}], EMPTY))

    def test_tie_without_caption_words_stays_unlinked(self):
        self.assertIsNone(matching.auto_match(lpost(37.2, caption="haha #gta6"), [QUAD, TWIN], EMPTY))

    def test_caption_breaks_tie(self):
        self.assertEqual(matching.auto_match(lpost(37.2, caption="Waar is mijn quad #gta6"), [QUAD, TWIN], EMPTY),
                         QUAD["name"])
        both = {**TWIN, "hook": "Mijn quad"}
        self.assertIsNone(matching.auto_match(lpost(37.2, caption="mijn quad"), [{**QUAD, "hook": "Mijn quad"}, both],
                                              EMPTY))

    def test_video_already_linked_on_platform_is_skipped(self):
        links = {"_ignored": [], QUAD["name"]: {"tiktok": {"id": "9", "url": ""}}}
        self.assertIsNone(matching.auto_match(lpost(37.4), [QUAD], links))
        self.assertEqual(matching.auto_match(lpost(37.4, platform="youtube"), [QUAD], links), QUAD["name"])

    def test_no_auto_list_is_respected(self):
        links = {"_ignored": [], "_no_auto": ["tiktok:1"]}
        self.assertIsNone(matching.auto_match(lpost(37.4), [QUAD], links))
        self.assertIsNone(matching.auto_match(lpost(37.4), [QUAD], {"_ignored": ["tiktok:1"]}))

    def test_auto_link_all_refuses_unreadable_posts_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            statsstore.append_snapshot([lpost(37.5)], d)
            (d / "posts.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                matching.auto_link_all(d, videos=[QUAD])
            self.assertEqual((d / "posts.json").read_text(encoding="utf-8"), "{not json")

    def test_repost_of_a_linked_video_is_not_forced_onto_another(self):
        links = {"_ignored": [], QUAD["name"]: {"tiktok": {"id": "9", "url": ""}}}
        self.assertIsNone(matching.auto_match(lpost(37.2), [QUAD, TWIN], links))

    def test_auto_link_all_links_and_marks_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            statsstore.append_snapshot([lpost(37.5), lpost(52.0, post_id="2"), lpost(52.0, post_id="3"),
                                        lpost(37.4, post_id="4"), lpost(37.4, post_id="5", platform="youtube")], d)
            statsstore.ignore("tiktok", "2", d)
            links = statsstore.load_links(d)
            links["_no_auto"] = ["tiktok:3"]
            statsstore.save_links(links, d)
            made = matching.auto_link_all(d, videos=[QUAD, BIER])
            self.assertEqual(sorted(made), [(QUAD["name"], "tiktok", "1"), (QUAD["name"], "youtube", "5")])
            links = statsstore.load_links(d)
            self.assertEqual(links[QUAD["name"]]["tiktok"], {"id": "1", "url": "u1", "auto": True})
            self.assertNotIn(BIER["name"], links)
            self.assertEqual(matching.auto_link_all(d, videos=[QUAD, BIER]), [])


if __name__ == "__main__":
    unittest.main()
