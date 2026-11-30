"""moments (part 1): platform medians and comparable earlier posts, from fixture stats in temp dirs."""
import contextlib
import copy
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import moments  # noqa: E402
import statsstore  # noqa: E402
import streams  # noqa: E402

NOW = datetime.datetime(2026, 11, 3, 12, 0, tzinfo=datetime.timezone.utc).timestamp()


def iso(days_ago):
    return (datetime.datetime.fromtimestamp(NOW, datetime.timezone.utc)
            - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(post_id, days_ago, views, platform="tiktok", caption="", fetched="2026-11-03T10:00:00Z"):
    return {"platform": platform, "post_id": post_id, "url": "", "caption": caption,
            "posted_at": iso(days_ago) if days_ago is not None else "", "views": views, "likes": 0,
            "comments": 0, "shares": 0, "saves": 0, "fetched_at": fetched, "source": "test"}


def video(name, hook, plan=None):
    return {"name": name, "hook": hook, "date": "2026-10-01", "plan": plan}


class Medians(unittest.TestCase):
    def test_median_last_30_older_than_7_days(self):
        rows = [row(f"o{i}", 100 + i, 1_000_000) for i in range(5)]  # older than the newest 30: ignored
        rows += [row(f"p{i}", 8 + i, 100 + i) for i in range(30)]  # 30 eligible posts, views 100..129
        rows += [row("fresh", 2, 9_999_999), row("edge", 6.9, 9_999_999)]  # < 7 days: not counted yet
        rows += [row("yt", 20, 777, platform="youtube")]
        out = moments.medians(rows, NOW)
        self.assertEqual(out["tiktok"], {"median": 115, "posts": 30})  # median of 100..129 = 114.5 -> 115
        self.assertEqual(out["youtube"], {"median": 777, "posts": 1})

    def test_median_uses_latest_row_per_post(self):
        rows = [row("a", 10, 10, fetched="2026-11-01T10:00:00Z"), row("a", 10, 50, fetched="2026-11-03T10:00:00Z"),
                row("b", 11, 70)]
        self.assertEqual(moments.medians(rows, NOW)["tiktok"], {"median": 60, "posts": 2})

    def test_median_few_posts_reports_count(self):
        """Review Focus 2: almost no history says so; no division by zero, no crash."""
        out = moments.medians([row("a", 10, 100), row("b", 12, 300), row("c", 14, 200)], NOW)
        self.assertEqual(out["tiktok"], {"median": 200, "posts": 3})
        none = moments.medians([], NOW)
        self.assertEqual(none, {"tiktok": {"median": None, "posts": 0}, "youtube": {"median": None, "posts": 0}})
        only_new = moments.medians([row("a", 1, 100)], NOW)
        self.assertEqual(only_new["tiktok"], {"median": None, "posts": 0})

    def test_median_skips_ignored_and_hidden_views(self):
        rows = [row("a", 10, 100), row("b", 10, 5000), row("c", 10, None), row("d", 10, 300),
                row("e", None, 9000), {**row("f", 10, 9000), "posted_at": "not a date"},
                row("g", 10, 100, platform="youtube")]
        out = moments.medians(rows, NOW, ignored=["tiktok:b", "youtube:zzz"])
        self.assertEqual(out["tiktok"], {"median": 200, "posts": 2})  # a and d only
        self.assertEqual(out["youtube"], {"median": 100, "posts": 1})

    def test_median_from_files_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            statsstore.append_snapshot([row("a", 10, 100), row("b", 10, 400)], data)
            statsstore.ignore("tiktok", "b", data)
            out = moments.medians(statsstore.read_rows(data), NOW, statsstore.load_links(data)["_ignored"])
            self.assertEqual(out["tiktok"], {"median": 100, "posts": 1})


class Comparables(unittest.TestCase):
    def setUp(self):
        self.lava = video("2026-10-01-lava-easter-egg", "Mijn fail is nu een easter egg")
        self.radio = video("2026-10-02-freaky-radio", "Wat zegt die radio?")
        self.chicken = video("2026-10-03-farm-chicken", "NIET DE KIP")
        self.rows = [row("t1", 20, 16000, caption="easter egg lava pit #minecraft"),
                     row("y1", 20, 900, platform="youtube", caption="lava easter egg"),
                     row("t2", 20, 400, caption="the radio talks back")]
        self.links = {"_ignored": [],
                      self.lava["name"]: {"tiktok": {"id": "t1", "url": ""}, "youtube": {"id": "y1", "url": ""}},
                      self.radio["name"]: {"tiktok": {"id": "t2", "url": ""}}}
        self.latest = statsstore.latest_by_post(self.rows)

    def test_comparables_rank_by_overlap(self):
        out = moments.comparables("a big fail then lava easter egg appears", [self.chicken, self.radio, self.lava],
                                  self.links, self.latest)
        self.assertEqual([c["video"] for c in out], [self.lava["name"]])  # radio shares no word with the text
        self.assertEqual(out[0]["hook"], self.lava["hook"])
        self.assertEqual(out[0]["views"], {"tiktok": 16000, "youtube": 900})
        self.assertGreater(out[0]["overlap"], 0)
        out = moments.comparables("the radio says lava easter egg", [self.radio, self.lava], self.links, self.latest)
        self.assertEqual([c["video"] for c in out], [self.lava["name"], self.radio["name"]])
        self.assertGreaterEqual(out[0]["overlap"], out[1]["overlap"])
        self.assertEqual(moments.comparables("lava easter egg radio", [self.radio, self.lava], self.links,
                                             self.latest, k=1)[0]["video"], self.lava["name"])

    def test_comparables_uses_linked_captions(self):
        # the note says nothing about "pit"; only the linked TikTok caption does
        out = moments.comparables("pit", [self.chicken, self.lava], self.links, self.latest)
        self.assertEqual([c["video"] for c in out], [self.lava["name"]])

    def test_comparables_none_without_overlap(self):
        self.assertEqual(moments.comparables("zzz qqq", [self.lava, self.radio], self.links, self.latest), [])
        self.assertEqual(moments.comparables("", [self.lava], self.links, self.latest), [])
        self.assertEqual(moments.comparables("lava", [], self.links, self.latest), [])

    def test_comparables_skip_missing_link_or_row(self):
        """A video without a link for a platform, and a linked post with no row, never raise KeyError."""
        links = {"_ignored": [], self.lava["name"]: {"tiktok": {"id": "gone", "url": ""}},  # no row for 'gone'
                 self.radio["name"]: {"youtube": {"id": "y1", "url": ""}}}  # no tiktok link at all
        out = moments.comparables("lava radio easter", [self.lava, self.radio, self.chicken], links, self.latest)
        by = {c["video"]: c for c in out}
        self.assertEqual(by[self.lava["name"]]["views"], {})
        self.assertEqual(by[self.radio["name"]]["views"], {"youtube": 900})
        self.assertNotIn(self.chicken["name"], by)

    def test_comparables_ignore_stopwords(self):
        """Function words ("the", "niet", "you") alone never make a comparable; content words outrank them."""
        self.assertEqual(moments.comparables("het is niet the end and you", [self.chicken, self.radio, self.lava],
                                             self.links, self.latest), [])
        # chicken shares only stopwords ("niet", "the"); radio shares a content word ("radio")
        text = "niet the radio"
        out = moments.comparables(text, [self.chicken, self.radio], self.links, self.latest)
        self.assertEqual([c["video"] for c in out], [self.radio["name"]])
        # exact Jaccard: text {radio}; radio video words {freaky, radio, talks, back, wat->stop...} minus stopwords
        self.assertEqual(out[0]["overlap"], round(1 / len(
            {"radio"} | (moments._video_words(self.radio) | moments._words("the radio talks back")) - moments.STOPWORDS),
            3))

    def test_comparables_leave_out_post_without_views(self):
        rows = [row("t1", 20, None, caption="lava"), row("y1", 20, 900, platform="youtube", caption="lava")]
        links = {"_ignored": [], self.lava["name"]: {"tiktok": {"id": "t1", "url": ""},
                                                     "youtube": {"id": "y1", "url": ""}}}
        out = moments.comparables("lava", [self.lava], links, statsstore.latest_by_post(rows))
        self.assertEqual(out[0]["views"], {"youtube": 900})


    def test_comparables_video_with_null_hook(self):
        """A note whose hook is null (not just missing) must not crash the word join; scoring is unchanged."""
        nohook = {"name": "2026-10-04-lava-pit", "hook": None, "date": "2026-10-04", "plan": None}
        links = {"_ignored": [], nohook["name"]: {"tiktok": {"id": "t1", "url": ""}}}
        out = moments.comparables("lava", [nohook], links, self.latest)
        self.assertEqual([c["video"] for c in out], [nohook["name"]])
        self.assertEqual(out[0]["hook"], "")
        same = moments.comparables("lava", [{**nohook, "hook": ""}], links, self.latest)
        self.assertEqual(out[0]["overlap"], same[0]["overlap"])


class LinkedCounts(unittest.TestCase):
    def test_linked_counts(self):
        links = {"_ignored": ["tiktok:9"], "a": {"tiktok": {"id": "1", "url": ""}, "youtube": {"id": "2", "url": ""}},
                 "b": {"tiktok": {"id": "3", "url": ""}}, "c": {}}
        self.assertEqual(moments.linked_counts(links), {"tiktok": 2, "youtube": 1})
        self.assertEqual(moments.linked_counts({"_ignored": []}), {"tiktok": 0, "youtube": 0})
        self.assertEqual(moments.linked_counts({}), {"tiktok": 0, "youtube": 0})


# ------------------------------------------------------------------------------------------ sheets and save

VERDICT_OK = {"keep": True, "type": "fail", "reason": "big fail", "hook": "NIET DE KIP", "clip_length": 19,
              "estimate": {p: {"low": 2000, "high": 4000, "vs_median": 1.5, "confidence": "medium", "why": "w"}
                           for p in ("tiktok", "youtube")}}


def kept(cid, rank, **over):
    return {**copy.deepcopy(VERDICT_OK), "id": cid, "rank": rank, **over}


def skipped(cid, reason="dead air", **over):
    return {"id": cid, "keep": False, "type": "other", "reason": reason, **over}


class SheetBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data, self.stats = self.dir / "data", self.dir / "stats"
        self.clips, self.work, self.notes = self.dir / "clips", self.dir / "work", self.dir / "notes"
        for d in (self.data, self.stats, self.clips, self.work):
            d.mkdir()
        self.words = [f"woord{i:04d}" for i in range(400)]     # 400 x 9 chars = ~4000 chars of speech
        self.state = {
            "vod": "2001", "title": "Hardcore Minecraft dag 12", "date": "2026-11-02",
            "created_at": "2026-11-02T19:00:00Z", "duration": 7200, "url": "https://www.twitch.tv/videos/2001",
            "status": "candidates", "warnings": ["no viewer clips"], "processor": streams.this_pc(), "curve": [],
            "candidates": [
                {"id": "c01", "start": 660.0, "end": 760.0, "peaks": [708.0, 746.0], "score": 7.9,
                 "signals": {"clips": 3.0, "audio": 2.1}, "text": "kip lava easter", "silences": []},
                {"id": "c02", "start": 3000.0, "end": 3400.0, "peaks": [3100.0], "score": 4.0,
                 "signals": {"words": 1.2}, "text": "woord0000", "silences": []},
                {"id": "c03", "start": 5000.0, "end": 5040.0, "peaks": [], "score": 2.0, "signals": {},
                 "text": "", "silences": []}]}
        streams.save(self.state, self.data)
        segs = [{"start": 630.0, "end": 640.0, "text": " te vroeg ", "words": []},      # before the lead-in
                {"start": 650.0, "end": 658.0, "text": " dit is de aanloop ", "words": []},
                {"start": 661.0, "end": 665.0, "text": " kijk de kip lava easter egg ", "words": []},
                {"start": 700.0, "end": 705.0, "text": " nee nee nee ", "words": []},
                {"start": 770.0, "end": 780.0, "text": " erna ", "words": []}]
        segs += [{"start": 3000.0 + i, "end": 3000.5 + i, "text": w, "words": []} for i, w in enumerate(self.words)]
        self.write_transcript(segs)
        # three posts older than 7 days (median 200); two of them linked
        statsstore.append_snapshot([self.row("t1", 20, 100), self.row("t2", 21, 200), self.row("t3", 22, 300)],
                                   self.stats)
        statsstore.link("2026-10-01-kip-lava", "tiktok", "t1", "", self.stats)
        statsstore.link("2026-10-02-iets-anders", "tiktok", "t2", "", self.stats)
        (self.clips / "2026-10-01-kip-lava.md").write_text(
            '---\ntype: clip-log\ndate: 2026-10-01\nhook: "Kip in de lava"\n---\n# x\n', encoding="utf-8")
        (self.clips / "2026-10-02-iets-anders.md").write_text(
            "---\ntype: clip-log\ndate: 2026-10-02\nhook: Iets anders\n---\n# y\n", encoding="utf-8")
        self.now = NOW
        self.learn = self.dir / "learn"
        patcher = mock.patch("learning.DIR", self.learn)   # never the real data/learning
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def row(self, post_id, days_ago, views, platform="tiktok"):
        return row(post_id, days_ago, views, platform=platform, caption="")

    def write_transcript(self, segments):
        (self.work / "transcript").mkdir(exist_ok=True)
        (self.work / "transcript" / "transcript.json").write_text(
            json.dumps({"segments": segments, "duration": 7200}), encoding="utf-8")

    def sheets(self, **kw):
        return moments.sheets("2001", data_dir=self.data, stats_dir=self.stats, notes_dir=self.clips,
                              work=self.work, now=self.now, **kw)

    def section(self, text, cid):
        return next(p for p in text.split("\n## ") if p.startswith(cid))


class Sheets(SheetBase):
    def test_sheet_head_has_medians_and_counts(self):
        head = self.sheets().split("\n## ")[0]
        self.assertIn("Hardcore Minecraft dag 12", head)
        self.assertIn("2:00:00", head)                       # the stream's length
        self.assertIn("no viewer clips", head)               # the warning
        self.assertIn("median 200", head)
        self.assertIn("3 posts", head)                       # Review Focus 2: the count says how thin it is
        self.assertIn("2 linked posts", head)                # tiktok
        self.assertIn("0 linked posts", head)                # youtube
        self.assertIn("no median", head)                     # youtube has no posts at all
        self.assertIn("playbook.md", head)
        self.assertIn("estimate-check.md", head)
        self.assertIn("confidence low", head)                # forced below MIN_LINKED
        self.assertIn(str(moments.MIN_LINKED), head)

    def test_sheet_head_says_vs_median_may_be_null(self):
        self.assertIn("vs_median (null when there is no median)", self.sheets())

    def test_sheet_candidate_fields(self):
        sec = self.section(self.sheets(), "c01")
        self.assertIn("0:11:00", sec)                         # start, h:mm:ss
        self.assertIn("0:01:40", sec)                         # span length
        self.assertIn("+0:48", sec)                           # peak 708 s, relative to the start (660)
        self.assertIn("+1:26", sec)
        self.assertNotIn("708", sec)
        for word in ("clips 3.0", "audio 2.1"):
            self.assertIn(word, sec)
        self.assertIn("dit is de aanloop", sec)               # lead-in comes from the transcript segments
        self.assertNotIn("te vroeg", sec)                     # more than 15 s before the start
        self.assertIn("kijk de kip lava easter egg", sec)
        self.assertIn("nee nee nee", sec)
        self.assertNotIn("erna", sec)                         # after the span
        self.assertIn("2026-10-01-kip-lava", sec)             # a comparable post ...
        self.assertIn("tiktok 100", sec)                      # ... with its views
        self.assertNotIn("2026-10-02-iets-anders", sec)       # no word overlap

    def test_sheets_without_chat(self):
        self.assertNotIn("chat:", self.sheets())   # no chat downloaded: no chat line (the head warns)

    def test_sheets_with_chat(self):
        comments = [{"content_offset_seconds": t, "commenter": {"name": "kijker"}, "message": {"body": b}}
                    for t, b in ((715.0, "KEKW"), (716.0, "KEKW"), (717.0, "!clip"), (4000.0, "hoi"))]
        (self.work / "chat.json").write_text(json.dumps({"comments": comments}), encoding="utf-8")
        (self.work / "chat.done").write_text("ok", encoding="utf-8")
        text = self.sheets()
        c01 = self.section(text, "c01")
        self.assertIn("chat: 3 messages", c01)
        self.assertIn('"KEKW" x2', c01)
        self.assertIn("busiest 10 s at +0:48", c01)   # 715 - 7 = 708, 48 s after the start (660)
        self.assertIn("chat: quiet (0 messages)", self.section(text, "c02"))
        self.assertLess(c01.index("chat:"), c01.index("transcript ("))

    def test_sheet_caps_text(self):
        sec = self.section(self.sheets(), "c02")
        lines = [ln for ln in sec.splitlines() if ln.startswith(("lead-in: ", "span: "))]
        self.assertTrue(lines)
        self.assertLessEqual(sum(len(ln) + 1 for ln in lines), moments.TEXT_CAP)
        span = next(ln for ln in lines if ln.startswith("span: "))
        self.assertIn("…", span)
        self.assertTrue(span.startswith("span: woord0000 woord0001"), span[:40])    # the beginning is kept ...
        self.assertTrue(span.endswith("woord0399"), span[-20:])                      # ... and the end
        self.assertNotIn("woord0200", span)                                          # the middle is cut out
        self.assertGreater(len(span), 2000)                                          # most of the budget is used

    def test_sheet_short_text_is_not_cut(self):
        self.assertNotIn("…", self.section(self.sheets(), "c01"))

    def test_sheet_candidate_without_speech(self):
        sec = self.section(self.sheets(), "c03")
        self.assertIn("(no speech)", sec)
        self.assertIn("similar earlier posts: none", sec)

    def test_sheet_refuses_when_transcript_is_not_on_this_pc(self):
        shutil.rmtree(self.work / "transcript")
        self.state["processor"] = "OTHER-PC"
        streams.save(self.state, self.data)
        with self.assertRaises(moments.MomentsError) as cm:
            self.sheets()
        self.assertIn("OTHER-PC", str(cm.exception))
        self.assertIn("2001", str(cm.exception))

    def test_sheet_refuses_unknown_stream_and_stream_without_candidates(self):
        with self.assertRaises(moments.MomentsError):
            moments.sheets("9999", data_dir=self.data, stats_dir=self.stats, notes_dir=self.clips, work=self.work)
        self.state["candidates"] = []
        streams.save(self.state, self.data)
        with self.assertRaises(moments.MomentsError):
            self.sheets()

    def test_sheet_with_no_history_at_all(self):
        shutil.rmtree(self.stats)
        shutil.rmtree(self.clips)
        head = self.sheets().split("\n## ")[0]
        self.assertIn("0 posts", head)
        self.assertIn("0 linked posts", head)


class Validate(SheetBase):
    def good(self):
        return [kept("c01", 1), kept("c02", 2), skipped("c03")]

    def test_validate_accepts_a_good_file(self):
        self.assertEqual(moments.validate(self.good(), self.state), [])

    def test_validate_lists_every_problem(self):
        """Review Focus 1: a file covering only some candidates, with a typo in a type: every reason, at once."""
        bad = [kept("c01", 1, type="faal"),                       # typo in the type
               kept("zzz", 2),                                    # unknown id
               kept("c02", 1, hook="", clip_length=99)]           # same rank, no hook, clip too long; c03 missing
        problems = moments.validate(bad, self.state)
        text = "\n".join(problems)
        for needle in ("c01", "faal", "zzz", "c02", "hook", "clip_length", "c03", "rank"):
            self.assertIn(needle, text)
        self.assertGreaterEqual(len(problems), 6)

    def test_validate_field_rules(self):
        def one(**over):
            rank = over.pop("rank", 1)
            return moments.validate([kept("c01", rank, **over), kept("c02", 2), skipped("c03")], self.state)

        est = VERDICT_OK["estimate"]
        self.assertEqual(one(), [])
        self.assertTrue(one(keep="yes"))
        self.assertTrue(one(reason=""))
        self.assertTrue(one(reason="  "))
        self.assertTrue(one(clip_length=4))
        self.assertTrue(one(clip_length=61))
        self.assertEqual(one(clip_length=5), [])
        self.assertEqual(one(clip_length=60), [])
        self.assertTrue(one(clip_length=True))
        self.assertTrue(one(hook=None))
        for platform in ("tiktok", "youtube"):
            other = {p: v for p, v in est.items() if p != platform}
            self.assertTrue(one(estimate=other), platform)                           # one platform missing
            self.assertTrue(one(estimate={**est, platform: {**est[platform], "low": 5000}}))     # low > high
            self.assertTrue(one(estimate={**est, platform: {**est[platform], "low": 1.5}}))      # not an int
            self.assertTrue(one(estimate={**est, platform: {**est[platform], "vs_median": "x"}}))
            self.assertTrue(one(estimate={**est, platform: {**est[platform], "confidence": "sure"}}))
            self.assertTrue(one(estimate={**est, platform: {**est[platform], "why": ""}}))
        self.assertTrue(one(estimate=None))
        self.assertTrue(one(rank=0))
        self.assertTrue(one(rank=3))                                                 # 1..n over the 2 kept
        self.assertTrue(one(rank="1"))

    def test_validate_skip_needs_only_type_and_reason(self):
        self.assertEqual(moments.validate([kept("c01", 1), skipped("c02"), skipped("c03")], self.state), [])
        self.assertTrue(moments.validate([kept("c01", 1), {"id": "c02", "keep": False, "type": "other"},
                                          skipped("c03")], self.state))

    def test_validate_duplicates_and_shape(self):
        self.assertTrue(moments.validate([kept("c01", 1), kept("c01", 2), skipped("c02"), skipped("c03")], self.state))
        self.assertTrue(moments.validate({"c01": 1}, self.state))
        self.assertTrue(moments.validate([skipped("c01"), "c02", skipped("c03")], self.state))
        self.assertTrue(moments.validate([{"keep": False, "type": "other", "reason": "x"}], self.state))
        self.assertTrue(moments.validate([], self.state))                           # covers no candidate

    def test_validate_all_types(self):
        self.assertEqual(moments.TYPES, ("fail", "reaction", "funny line", "skill", "story",
                                         "chat interaction", "other"))
        for t in moments.TYPES:
            self.assertEqual(moments.validate([skipped("c01"), skipped("c02", type=t), skipped("c03")],
                                              self.state), [], t)


class Save(SheetBase):
    def write(self, verdicts, name="verdicts.json"):
        path = self.dir / name
        path.write_text(json.dumps(verdicts), encoding="utf-8")
        return path

    def save(self, verdicts, **kw):
        return moments.save("2001", self.write(verdicts), data_dir=self.data, notes_dir=self.notes,
                            stats_dir=self.stats, **{"work": self.work, **kw})

    def set_state(self, **fields):
        state = streams.load("2001", self.data)
        state.update(fields)
        streams.save(state, self.data)

    def without_error(self):
        state = streams.load("2001", self.data)
        state.pop("moments_error", None)
        return state

    def high(self, cid, rank):
        return kept(cid, rank, estimate={p: {**VERDICT_OK["estimate"][p], "confidence": "high"}
                                         for p in ("tiktok", "youtube")})

    def test_save_stores_verdicts_status_and_note(self):
        state = self.save([kept("c01", 1), skipped("c02"), skipped("c03", "kletspraat")])
        self.assertEqual(state["status"], "moments")
        self.assertEqual([m["id"] for m in state["moments"]], ["c01", "c02", "c03"])
        self.assertEqual(state["picks"], {})
        self.assertEqual(streams.load("2001", self.data), state)
        note = (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8")
        self.assertIn("## Moments", note)
        self.assertIn("## Skipped", note)
        self.assertIn("kletspraat", note)
        self.assertIn('status: "moments"', note)

    def test_confidence_forced_low_with_few_links(self):
        """Fewer than MIN_LINKED linked posts: 'high' becomes 'low' (tiktok has 2 links, youtube 0)."""
        state = self.save([self.high("c01", 1), skipped("c02"), skipped("c03")])
        est = state["moments"][0]["estimate"]
        self.assertEqual((est["tiktok"]["confidence"], est["youtube"]["confidence"]), ("low", "low"))
        # with enough links on one platform that platform's confidence stands
        for i in range(moments.MIN_LINKED):
            statsstore.link(f"v{i}", "tiktok", f"p{i}", "", self.stats)
        state = self.save([self.high("c01", 1), skipped("c02"), skipped("c03")])
        est = state["moments"][0]["estimate"]
        self.assertEqual((est["tiktok"]["confidence"], est["youtube"]["confidence"]), ("high", "low"))

    def test_save_all_or_nothing(self):
        """Review Focus 1: refused as a whole with every reason; no state change, no note."""
        before = streams.load("2001", self.data)
        with self.assertRaises(moments.MomentsError) as cm:
            self.save([kept("c01", 1, type="faal"), kept("c02", 1, clip_length=99)])    # c03 missing too
        msg = str(cm.exception)
        for needle in ("faal", "clip_length", "c03", "rank"):
            self.assertIn(needle, msg)
        self.assertEqual(self.without_error(), before)
        self.assertFalse(self.notes.exists())

    def test_save_refuses_unreadable_file_and_unknown_stream(self):
        bad = self.dir / "bad.json"
        bad.write_text('[{"id": "c01", ', encoding="utf-8")
        before = streams.load("2001", self.data)
        kw = dict(data_dir=self.data, notes_dir=self.notes, stats_dir=self.stats)
        kw["work"] = self.work
        with self.assertRaises(moments.MomentsError):
            moments.save("2001", bad, **kw)
        with self.assertRaises(moments.MomentsError):
            moments.save("2001", self.dir / "nope.json", **kw)
        with self.assertRaises(moments.MomentsError):
            moments.save("9999", self.write([]), **kw)
        self.assertEqual(self.without_error(), before)

    def test_save_reads_a_file_with_a_bom(self):
        path = self.dir / "bom.json"
        path.write_text(json.dumps([kept("c01", 1), skipped("c02"), skipped("c03")]), encoding="utf-8-sig")
        state = moments.save("2001", path, data_dir=self.data, notes_dir=self.notes, stats_dir=self.stats,
                             work=self.work)
        self.assertEqual(state["status"], "moments")

    def test_save_refuses_while_a_run_is_in_progress(self):
        (self.work / "run.lock").write_text(json.dumps({"pid": os.getpid(), "time": "now"}), encoding="utf-8")
        before = (self.data / "2001.json").read_bytes()
        with self.assertRaises(moments.MomentsError) as cm:
            self.save([kept("c01", 1), skipped("c02"), skipped("c03")])
        self.assertIn("running", str(cm.exception))
        self.assertEqual((self.data / "2001.json").read_bytes(), before)
        (self.work / "run.lock").unlink()
        self.assertEqual(self.save([kept("c01", 1), skipped("c02"), skipped("c03")])["status"], "moments")

    def test_save_stamps_moments_at(self):
        with mock.patch.object(moments.time, "time", return_value=1700000000.5):
            state = self.save([kept("c01", 1), skipped("c02"), skipped("c03")])
        self.assertEqual(state["moments_at"], 1700000000.5)
        self.assertEqual(streams.load("2001", self.data)["moments_at"], 1700000000.5)

    def test_second_save_after_fetch_adds_moments(self):
        """Past the fetch a save may add moments: the status stays, picks keep every still-kept pick
        (the new one is picked by the dashboard, not here)."""
        for status in ("fetching", "editing", "previews"):
            with self.subTest(status=status):
                self.set_state(status=status, picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}})
                state = self.save([kept("c01", 1), kept("c02", 2), skipped("c03")])
                self.assertEqual(state["status"], status)
                self.assertEqual(state["picks"], {"c01": "picked"})
                self.assertEqual([(m["id"], m["keep"]) for m in state["moments"]],
                                 [("c01", True), ("c02", True), ("c03", False)])
                self.assertEqual(streams.load("2001", self.data), state)

    def test_second_save_must_keep_fetched(self):
        """Review Focus 2: dropping a moment whose clip was fetched (any clip entry: also tried or rejected) is
        refused, naming it; nothing changes."""
        for clip_state in ("fetched", "rejected", "retry"):
            with self.subTest(clip_state=clip_state):
                self.set_state(status="editing", picks={"c01": "picked"}, clips={"c01": {"state": clip_state}})
                before = self.without_error()
                with self.assertRaisesRegex(moments.MomentsError, "c01: .*fetched"):
                    self.save([skipped("c01"), kept("c02", 1), skipped("c03")])
                s = streams.load("2001", self.data)
                self.assertEqual(s["moments_error"], "1 problem, first: c01: its clip is fetched already, "
                                                     "it must stay kept")
                self.assertEqual(self.without_error(), before)

    def test_fetched_and_other_problems_refused_together(self):
        """One refusal lists every problem, the fetched-clip one included."""
        self.set_state(status="editing", picks={"c01": "picked"}, clips={"c01": {"state": "fetched"}})
        with self.assertRaises(moments.MomentsError) as cm:
            self.save([skipped("c01"), kept("c02", 1, type="faal"), skipped("c03")])
        self.assertIn("faal", str(cm.exception))
        self.assertIn("c01: its clip is fetched already", str(cm.exception))
        self.assertTrue(streams.load("2001", self.data)["moments_error"].startswith("2 problems, first: "))

    def test_refused_save_records_reason_only(self):
        before = streams.load("2001", self.data)
        with self.assertRaises(moments.MomentsError):
            self.save([kept("c01", 1), skipped("c02"), skipped("c03"), skipped("c99")])   # unknown id
        s = streams.load("2001", self.data)
        self.assertRegex(s["moments_error"], r"^1 problem, first: c99: not a candidate")
        self.assertEqual(self.without_error(), before)
        self.assertNotIn("moments", s)
        state = self.save([kept("c01", 1), skipped("c02"), skipped("c03")])
        self.assertNotIn("moments_error", state)
        self.assertNotIn("moments_error", streams.load("2001", self.data))

    def test_refused_save_counts_problems(self):
        with self.assertRaises(moments.MomentsError):
            self.save([kept("c01", 1, type="faal"), kept("c02", 1, clip_length=99)])
        self.assertRegex(streams.load("2001", self.data)["moments_error"], r"^\d+ problems, first: c01: type ")

    def test_save_refused_when_done(self):
        self.set_state(status="done")
        before = streams.load("2001", self.data)
        with self.assertRaisesRegex(moments.MomentsError, "final"):
            self.save([kept("c01", 1), skipped("c02"), skipped("c03")])
        self.assertEqual(self.without_error(), before)

    def test_refusal_survives_a_locked_state_file(self):
        """Recording the reason is best effort: a locked state file (OneDrive) still gives the refusal itself."""
        with mock.patch.object(moments.streams, "save", side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(moments.MomentsError, "c99: not a candidate"):
                self.save([kept("c01", 1), skipped("c02"), skipped("c03"), skipped("c99")])

    def concurrent(self, fn, **fields):
        """Wrap moments.<fn> so that, while save runs, another writer (dashboard, fetch) changes the state."""
        real = getattr(moments, fn)

        def wrapper(*a, **kw):
            self.set_state(**fields)
            return real(*a, **kw)
        return mock.patch.object(moments, fn, side_effect=wrapper)

    def test_refusal_keeps_a_concurrent_change(self):
        """A refusal writes only moments_error onto the state as it is then, not the state from the start."""
        with self.concurrent("validate", clips={"c01": {"state": "fetched"}}):
            with self.assertRaises(moments.MomentsError):
                self.save([kept("c01", 1), skipped("c02"), skipped("c03"), skipped("c99")])
        s = streams.load("2001", self.data)
        self.assertEqual(s["clips"], {"c01": {"state": "fetched"}})
        self.assertIn("moments_error", s)

    def test_save_keeps_a_concurrent_change(self):
        """A good save lays the verdicts onto the state as it is then: a clip fetched meanwhile stays."""
        self.set_state(status="editing", picks={"c01": "picked"})
        with self.concurrent("_force_low", clips={"c01": {"state": "fetched"}}):
            state = self.save([kept("c01", 1), kept("c02", 2), skipped("c03")])
        self.assertEqual(state["clips"], {"c01": {"state": "fetched"}})
        self.assertEqual(streams.load("2001", self.data), state)
        self.assertEqual(state["status"], "editing")

    def test_bad_file_without_candidates_writes_nothing(self):
        """A stream without candidates yet gets no moments_error: it would greet the finished intake."""
        self.set_state(status="signals", candidates=[])
        before = (self.data / "2001.json").read_bytes()
        bad = self.dir / "bad.json"
        bad.write_text("[", encoding="utf-8")
        with self.assertRaisesRegex(moments.MomentsError, "no candidates"):
            moments.save("2001", bad, data_dir=self.data, notes_dir=self.notes, stats_dir=self.stats,
                         work=self.work)
        self.assertEqual((self.data / "2001.json").read_bytes(), before)

    def test_running_refusal_writes_nothing(self):
        """While a run is live its own writes own the state: not even moments_error is written."""
        (self.work / "run.lock").write_text(json.dumps({"pid": os.getpid(), "time": "now"}), encoding="utf-8")
        before = (self.data / "2001.json").read_bytes()
        with self.assertRaises(moments.MomentsError):
            self.save([kept("c01", 1), skipped("c02"), skipped("c03"), skipped("c99")])
        self.assertEqual((self.data / "2001.json").read_bytes(), before)

    def test_picked_or_later_has_every_part_d_status(self):
        self.assertEqual(moments.PICKED_OR_LATER, ("picked", "fetching", "editing", "previews", "done"))

    def test_save_accepts_null_vs_median_but_not_text(self):
        est = {p: {**VERDICT_OK["estimate"][p], "vs_median": None} for p in ("tiktok", "youtube")}
        state = self.save([kept("c01", 1, estimate=est), skipped("c02"), skipped("c03")])
        self.assertIsNone(state["moments"][0]["estimate"]["tiktok"]["vs_median"])
        bad = {p: {**VERDICT_OK["estimate"][p], "vs_median": "x"} for p in ("tiktok", "youtube")}
        self.assertTrue(moments.validate([kept("c01", 1, estimate=bad), skipped("c02"), skipped("c03")], self.state))

    def test_save_accepts_a_link(self):
        path = self.write([kept("c01", 1), skipped("c02"), skipped("c03")])
        state = moments.save("https://www.twitch.tv/videos/2001?t=1h", path, data_dir=self.data,
                             notes_dir=self.notes, stats_dir=self.stats, work=self.work)
        self.assertEqual(state["vod"], "2001")

    def test_save_twice_keeps_valid_picks(self):
        """Review Focus 5 (+ ruling C7): the new verdicts replace the old; picks stay only for ids still kept;
        the status stays 'moments'."""
        self.save([kept("c01", 1), kept("c02", 2), skipped("c03")])
        state = streams.load("2001", self.data)
        state["picks"] = {"c01": "picked", "c02": "picked", "c03": "skipped"}
        streams.save(state, self.data)
        state = self.save([skipped("c01", "changed my mind"), kept("c02", 1), kept("c03", 2, type="story")])
        self.assertEqual(state["status"], "moments")
        self.assertEqual(state["picks"], {"c02": "picked", "c03": "skipped"})   # c01 is no longer kept
        self.assertEqual([(m["id"], m["keep"]) for m in state["moments"]],
                         [("c01", False), ("c02", True), ("c03", True)])
        self.assertEqual(state["moments"][2]["type"], "story")
        self.assertEqual(streams.load("2001", self.data), state)
        note = (self.notes / "2026-11-02 2001.md").read_text(encoding="utf-8")
        self.assertIn("changed my mind", note)


class Learning(unittest.TestCase):
    """summary / mark_condensed: what Claude folds into notes/playbook.md."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def stream(self, vod, created, n=2, moments=True, picks=None, **extra):
        cands = [{"id": f"c{i:02d}", "start": i * 100.0, "end": i * 100.0 + 50, "peaks": [], "score": 1.0,
                  "signals": {"chat": 3.4, "audio": 2.1} if i == 1 else {}, "text": "", "silences": []}
                 for i in range(1, n + 1)]
        state = {"vod": vod, "title": f"Stream {vod}", "date": "2026-11-02", "created_at": created,
                 "duration": 7200, "url": "", "status": "moments" if moments else "candidates",
                 "warnings": [], "candidates": cands, **extra}
        if moments:
            state["moments"] = [kept(c["id"], 1, type="fail", reason=f"reden {c['id']}") if i == 0
                                else skipped(c["id"], f"saai {c['id']}") for i, c in enumerate(cands)]
            state["picks"] = {"c01": "picked"} if picks is None else picks
        streams.save(state, self.data)
        return state

    def test_summary_only_uncondensed(self):
        self.stream("3001", "2026-11-01T19:00:00Z")
        self.stream("3002", "2026-11-02T19:00:00Z", condensed=True)
        self.stream("3003", "2026-11-03T19:00:00Z", moments=False)       # no moments: left out
        out = moments.summary(self.data)
        self.assertIn("3001", out)
        self.assertNotIn("3002", out)
        self.assertNotIn("3003", out)
        line = next(x for x in out.splitlines() if x.startswith("c01"))
        for needle in ("fail", "chat 3.4", "audio 2.1", "reden c01", "picked"):     # type, signals, reason, pick
            self.assertIn(needle, line)
        line = next(x for x in out.splitlines() if x.startswith("c02"))
        self.assertIn("saai c02", line)
        self.assertIn("signals none", line)
        self.assertIn("me: -", line)                                                # no pick recorded
        self.stream("3004", "2026-11-04T19:00:00Z", condensed=False)      # an explicit false still counts
        newer = moments.summary(self.data)
        self.assertLess(newer.index("3004"), newer.index("3001"))                  # newest first
        for state in streams.all_streams(self.data):
            state["condensed"] = True
            streams.save(state, self.data)
        self.assertIn("nothing", moments.summary(self.data).lower())

    def test_summary_shows_feedback_and_reject(self):
        """The learning loop: my reject reason and my last feedback on a clip go into its summary line."""
        long = "the hook comes too late and the music drowns his voice, cut the first five seconds please " * 2
        self.stream("3301", "2026-11-01T19:00:00Z", n=3, picks={"c01": "picked", "c02": "picked", "c03": "picked"},
                    clips={"c01": {"state": "feedback", "feedback": [
                               {"version": 1, "text": "older note", "at": "2026-11-04T10:00:00.000Z"},
                               {"version": 2, "text": long, "at": "2026-11-04T11:00:00.000Z"}]},
                           "c02": {"state": "rejected", "reject_reason": "not funny after all"},
                           "c03": {"state": "preview"}})
        lines = {x.split()[0]: x for x in moments.summary(self.data).splitlines() if x.startswith("c0")}
        self.assertTrue(lines["c01"].endswith(" | feedback: " + long[:80]), lines["c01"])
        self.assertNotIn("older note", lines["c01"])
        self.assertTrue(lines["c02"].endswith(" | rejected: not funny after all"), lines["c02"])
        self.assertTrue(lines["c03"].endswith("me: picked"), lines["c03"])   # nothing to add
        self.assertEqual(moments._moment_line({"id": "c09", "type": "x", "reason": "r"}, {}, {}),
                         "c09 x | signals none | Claude skipped: r | me: -")   # clips is optional

    def test_summary_mentions_slot_review(self):
        import postqueue
        real = postqueue.review_due
        self.addCleanup(setattr, postqueue, "review_due", real)
        postqueue.review_due = lambda *a, **k: True
        self.assertIn("slot review due: run python scripts/postqueue.py slots", moments.summary(self.data))
        postqueue.review_due = lambda *a, **k: False
        self.assertNotIn("slot review", moments.summary(self.data))

    def test_summary_leaves_out_streams_without_picks(self):
        self.stream("3101", "2026-11-01T19:00:00Z")
        self.stream("3102", "2026-11-02T19:00:00Z", picks={})                      # waiting for my picks
        self.stream("3103", "2026-11-03T19:00:00Z", picks={}, status="picked")     # picked status counts
        out = moments.summary(self.data)
        self.assertIn("3101", out)
        self.assertNotIn("3102", out)
        self.assertIn("3103", out)
        streams.save({**streams.load("3103", self.data), "condensed": True}, self.data)
        streams.save({**streams.load("3101", self.data), "condensed": True}, self.data)
        self.assertIn("nothing", moments.summary(self.data).lower())              # only 3102 is left, and it waits

    def test_mark_condensed_refuses_a_stream_without_picks(self):
        self.stream("3201", "2026-11-01T19:00:00Z")
        self.stream("3202", "2026-11-02T19:00:00Z", picks={})
        before = (self.data / "3201.json").read_bytes(), (self.data / "3202.json").read_bytes()
        with self.assertRaises(moments.MomentsError) as cm:
            moments.mark_condensed(["3201", "3202"], self.data)
        self.assertIn("3202", str(cm.exception))
        self.assertEqual(((self.data / "3201.json").read_bytes(), (self.data / "3202.json").read_bytes()), before)

    def test_summary_capped(self):
        for i in range(4):
            self.stream(f"400{i}", f"2026-11-0{i + 1}T19:00:00Z", n=25)
        out = moments.summary(self.data)
        lines = out.splitlines()
        self.assertLessEqual(len(lines), moments.SUMMARY_LINES)
        self.assertIn("4003", out)                                                  # the newest stream comes first
        self.assertIn("4002", out)
        self.assertNotIn("4000", out)                                               # no room: waits for the next round
        self.assertIn("more stream", lines[-1])
        # one stream bigger than the whole budget is cut, and says so
        for state in streams.all_streams(self.data):
            streams.save({**state, "condensed": True}, self.data)
        self.stream("4100", "2026-11-09T19:00:00Z", n=moments.SUMMARY_LINES + 20)
        lines = moments.summary(self.data).splitlines()
        self.assertEqual(len(lines), moments.SUMMARY_LINES)
        self.assertIn("not shown", lines[-1])

    def test_mark_condensed(self):
        self.stream("5001", "2026-11-01T19:00:00Z")
        self.stream("5002", "2026-11-02T19:00:00Z")
        self.assertIsNone(moments.mark_condensed(["5001"], self.data))
        self.assertIs(streams.load("5001", self.data)["condensed"], True)
        self.assertNotIn("condensed", streams.load("5002", self.data))
        self.assertNotIn("5001", moments.summary(self.data))
        self.assertIn("5002", moments.summary(self.data))
        before = (self.data / "5002.json").read_bytes()
        with self.assertRaises(moments.MomentsError):                               # an unknown stream: nothing changes
            moments.mark_condensed(["5002", "9999"], self.data)
        self.assertEqual((self.data / "5002.json").read_bytes(), before)

    def test_cli_summary_and_condensed(self):
        self.stream("6001", "2026-11-01T19:00:00Z")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(moments.main(["summary"], data_dir=self.data), 0)
            self.assertEqual(moments.main(["condensed", "https://www.twitch.tv/videos/6001?t=1h"],
                                          data_dir=self.data), 0)
            self.assertEqual(moments.main(["condensed", "9999"], data_dir=self.data), 1)
        self.assertIn("c01", out.getvalue())
        self.assertIs(streams.load("6001", self.data)["condensed"], True)
        self.assertIn("9999", err.getvalue())


class Cli(SheetBase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = moments.main(argv, data_dir=self.data, stats_dir=self.stats, notes_dir=self.notes,
                                clip_notes=self.clips, work=self.work, now=self.now)
        return code, out.getvalue(), err.getvalue()

    def test_cli_sheets_prints_the_sheets(self):
        code, out, _ = self.run_main(["sheets", "https://www.twitch.tv/videos/2001"])
        self.assertEqual(code, 0)
        self.assertIn("## c01", out)

    def test_cli_sheets_refusal_prints_message_and_exits_1(self):
        shutil.rmtree(self.work / "transcript")
        self.state["processor"] = "OTHER-PC"
        streams.save(self.state, self.data)
        code, out, err = self.run_main(["sheets", "2001"])
        self.assertEqual(code, 1)
        self.assertIn("OTHER-PC", out + err)

    def test_cli_save_ok_and_refused(self):
        good = self.dir / "v.json"
        good.write_text(json.dumps([kept("c01", 1), skipped("c02"), skipped("c03")]), encoding="utf-8")
        code, out, err = self.run_main(["save", "2001", str(good)])
        self.assertEqual(code, 0, err)
        self.assertIn("3 verdicts", out)
        self.assertIn("1 kept", out)
        bad = self.dir / "b.json"
        bad.write_text(json.dumps([kept("c01", 1, type="faal")]), encoding="utf-8")
        code, out, err = self.run_main(["save", "2001", str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("faal", out + err)

    def test_cli_save_with_a_locked_note_still_succeeds(self):
        good = self.dir / "v.json"
        good.write_text(json.dumps([kept("c01", 1), skipped("c02"), skipped("c03")]), encoding="utf-8")
        with mock.patch.object(moments.vodlib, "write_note", side_effect=PermissionError("locked")):
            code, out, err = self.run_main(["save", "2001", str(good)])
        self.assertEqual(code, 0, err)
        self.assertIn("saved; stream note not updated: locked", out + err)
        self.assertEqual(streams.load("2001", self.data)["status"], "moments")   # the verdicts are stored

class TranscriptStep(SheetBase):
    """Project 2: the transcript step before save, the learning record, x candidates on the sheets, the CLI."""

    def setUp(self):
        super().setUp()
        import numpy as np
        np.savez(self.work / "signals.npz", audio=np.linspace(-40, -20, 7200), words=np.zeros(7200))
        (self.work / "clips.json").write_text("[]", encoding="utf-8")
        (self.work / "silences.json").write_text("[]", encoding="utf-8")

    def write(self, data, name):
        path = self.dir / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def save(self, verdicts):
        return moments.save("2001", self.write(verdicts, "v.json"), data_dir=self.data, notes_dir=self.notes,
                            stats_dir=self.stats, work=self.work)

    def set_state(self, **fields):
        state = streams.load("2001", self.data)
        state.update(fields)
        streams.save(state, self.data)

    def all_verdicts(self):
        return [kept("c01", 1), skipped("c02"), skipped("c03")]

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = moments.main(argv, data_dir=self.data, stats_dir=self.stats, notes_dir=self.notes,
                                clip_notes=self.clips, work=self.work, now=self.now)
        return code, out.getvalue(), err.getvalue()

    def test_save_requires_transcript_read(self):
        self.set_state(transcript_required=True)
        with self.assertRaises(moments.MomentsError) as e:
            self.save(self.all_verdicts())
        self.assertIn("read the whole transcript first", str(e.exception))
        self.assertIn("moments.py transcript 2001", str(e.exception))
        self.assertNotIn("moments", {k for k, v in streams.load("2001", self.data).items() if v}
                         - {"moments_error"})
        self.set_state(transcript_read={"at": 1, "pages": 4, "added": 0})
        self.assertEqual(self.save(self.all_verdicts())["status"], "moments")

    def test_old_stream_saves_without_transcript(self):
        self.assertEqual(self.save(self.all_verdicts())["status"], "moments")

    def test_save_writes_record(self):
        self.save(self.all_verdicts())
        rows = [json.loads(x) for x in (self.learn / "2001.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["id"] for r in rows], ["c01", "c02", "c03"])
        self.assertTrue(rows[0]["verdict"]["keep"])
        self.assertFalse(rows[1]["verdict"]["keep"])

    def test_save_record_locked_sets_behind(self):
        good = self.write(self.all_verdicts(), "good.json")
        with mock.patch("learning.write_record", side_effect=OSError("locked")):
            code, out, err = self.run_main(["save", "2001", str(good)])
        self.assertEqual(code, 0, err)
        self.assertIn("learning record behind", out)
        state = streams.load("2001", self.data)
        self.assertEqual(len(state["moments"]), 3)
        self.assertEqual(state["record_behind"], "locked")

    def test_sheets_show_source_and_why(self):
        state = streams.load("2001", self.data)
        state["candidates"].append({"id": "x01", "start": 500.0, "end": 540.0, "peaks": [], "score": 1.0,
                                    "signals": {}, "text": "", "silences": [], "source": "transcript",
                                    "why": "quiet joke"})
        streams.save(state, self.data)
        out = self.sheets()
        self.assertIn("## x01 at 0:08:20, span 0:00:40 (from the transcript)\nwhy: quiet joke", out)
        self.assertNotIn("(from the transcript)", self.section(out, "c01"))

    def test_cli_transcript_and_add(self):
        code, out, err = self.run_main(["transcript", "2001", "--page", "2"])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("page 2/4"))
        self.assertIn("── c02 starts", out)
        code, out, err = self.run_main(["add", "2001", str(self.write([{"start": 4000, "end": 4040, "why": "w"}],
                                                                       "x.json"))])
        self.assertEqual(code, 0, err)
        self.assertIn("x01 added (1 new, 0 kept from before)", out)
        code, out, err = self.run_main(["add", "2001", str(self.write([{"start": 1, "end": 2, "why": "w"}],
                                                                       "bad.json"))])
        self.assertEqual(code, 1)
        self.assertIn("5-300 s", err)

    def test_cli_save_prints_shadow_and_shadow_command(self):
        code, out, err = self.run_main(["save", "2001", str(self.write(self.all_verdicts(), "v2.json"))])
        self.assertEqual(code, 0, err)
        self.assertIn("shadow: Claude kept 1: 1 from signals (ranks 1)", out)
        code, out, err = self.run_main(["shadow", "2001"])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("shadow: Claude kept 1"))


class Shadow(unittest.TestCase):
    """Project 2: how Claude's keeps compare with the local picker (the signal candidates)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        patcher = mock.patch("learning.DIR", self.data / "learn")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def state(self, vod="7001", created="2026-11-20T19:00:00Z", approved=True):
        # signal candidates c01..c10 with scores 10..1 -> local rank = number
        cands = [{"id": f"c{i:02d}", "start": i * 100.0, "end": i * 100.0 + 30, "score": float(11 - i),
                  "signals": {}, "peaks": [], "text": "", "silences": [], "source": "signals"} for i in range(1, 11)]
        cands += [{"id": "x01", "start": 2000.0, "end": 2030.0, "score": 0.5, "source": "transcript", "near": None,
                   "would_rank": 57, "why": "w", "signals": {}, "peaks": [], "text": "", "silences": []},
                  {"id": "x02", "start": 520.0, "end": 560.0, "score": 0.7, "source": "transcript", "near": "c05",
                   "would_rank": 30, "why": "w", "signals": {}, "peaks": [], "text": "", "silences": []},
                  {"id": "x03", "start": 3000.0, "end": 3030.0, "score": 0.1, "source": "transcript", "near": None,
                   "would_rank": 112, "why": "w", "signals": {}, "peaks": [], "text": "", "silences": []}]
        keep = {"c01", "c02", "c04", "c07", "x01", "x02", "x03"}
        state = {"vod": vod, "title": "t", "date": created[:10], "created_at": created, "status": "previews",
                 "candidates": cands, "transcript_read": {"at": 1, "pages": 2, "added": 3},
                 "moments": [kept(c["id"], 1) if c["id"] in keep else skipped(c["id"]) for c in cands],
                 "picks": {k: "picked" for k in keep}}
        if approved:
            state["clips"] = {"c01": {"approved": 1}, "c02": {"approved": 2}, "c04": {"state": "rejected"},
                              "x01": {"approved": 1}}
        return state

    def test_shadow_text(self):
        self.assertEqual(moments.shadow(self.state()).splitlines(), [
            "shadow: Claude kept 7: 4 from signals (ranks 1, 2, 4, 7), 1 near a signal (x02 near c05, rank 5), "
            "2 transcript only (x01 would rank 57, x03 would rank 112)",
            "skipped signal candidates with the best local ranks: c03 (rank 3), c05 (rank 5), c06 (rank 6), "
            "c08 (rank 8), c09 (rank 9)",
            "approved so far: 2 from signals, 1 transcript only"])

    def test_shadow_no_approvals_no_last_line(self):
        lines = moments.shadow(self.state(approved=False)).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertFalse(any(x.startswith("approved") for x in lines))

    def test_shadow_without_verdicts(self):
        state = self.state(approved=False)
        state.pop("moments")
        self.assertEqual(moments.shadow(state), "shadow: no verdicts yet\n")

    def test_summary_shadow_block_within_budget(self):
        for i in range(8):
            s = self.state(vod=f"71{i:02d}", created=f"2026-11-{10 + i}T19:00:00Z")
            if i == 0:
                s.pop("transcript_read")
            streams.save(s, self.data)
        lines = moments.summary(self.data).splitlines()
        self.assertLessEqual(len(lines), moments.SUMMARY_LINES)
        start = lines.index("shadow over the last streams:")
        block = lines[start + 1:start + 1 + moments.SHADOW_LINES]
        self.assertEqual(block[0], "2026-11-17: kept 4 signals / 1 near / 2 transcript; approved 2 / 0 / 1")
        self.assertEqual(len(block), 5)
        self.assertTrue(all(x.startswith("2026-11-1") for x in block))
        self.assertNotIn("2026-11-12", "\n".join(block))

    def test_summary_block_transcript_not_read(self):
        s = self.state()
        s.pop("transcript_read")
        streams.save(s, self.data)
        self.assertIn("2026-11-20: transcript not read; kept 4 signals; approved 2",
                      moments.summary(self.data))

    def test_summary_line_when_new_retention(self):
        import retention
        self.assertNotIn("retention", moments.summary(self.data))
        retention.store("2026-11-01-a", {"video": "2026-11-01-a", "fetched_at": "2026-11-05T00:00:00Z",
                                         "posted_at": "2026-11-01T00:00:00Z", "curve": []}, self.data / "retention")
        first = moments.summary(self.data).splitlines()[0]
        self.assertIn("new retention data for 1 video", first)
        self.assertIn("retention.py report", first)

    def test_summary_retries_behind(self):
        s = self.state()
        s["record_behind"] = "locked"
        streams.save(s, self.data)
        out = moments.summary(self.data)
        self.assertIn("learning record written again for 7001", out)
        self.assertNotIn("record_behind", streams.load("7001", self.data))
        self.assertTrue((self.data / "learn" / "7001.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
