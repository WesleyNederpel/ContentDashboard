"""postqueue.py: the posting queue (4 slots a day, Dutch time), sending and slot learning."""
import calendar
import sys
import tempfile
import unittest
from unittest import mock
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import postqueue  # noqa: E402
import statsstore  # noqa: E402
from platforms import tunnel  # noqa: E402
from platforms.base import PlatformError  # noqa: E402


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def at(*a):
    """A now() callable for that UTC moment."""
    ts = calendar.timegm(utc(*a).timetuple())
    return lambda: ts


def half():
    return 0.5


class QueueBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class DutchTime(unittest.TestCase):
    def test_dutch_offset_winter_and_summer(self):
        self.assertEqual(postqueue.dutch_offset(utc(2026, 11, 24, 12)), timedelta(hours=1))
        self.assertEqual(postqueue.dutch_offset(utc(2026, 7, 1, 12)), timedelta(hours=2))

    def test_dst_boundaries(self):
        self.assertEqual(postqueue.dutch_offset(utc(2026, 3, 29, 0, 59)), timedelta(hours=1))
        self.assertEqual(postqueue.dutch_offset(utc(2026, 3, 29, 1, 0)), timedelta(hours=2))
        self.assertEqual(postqueue.dutch_offset(utc(2026, 10, 25, 0, 59)), timedelta(hours=2))
        self.assertEqual(postqueue.dutch_offset(utc(2026, 10, 25, 1, 0)), timedelta(hours=1))

    def test_slot_utc_across_dst(self):
        self.assertEqual(postqueue.slot_utc(date(2026, 3, 28), "12:30"), utc(2026, 3, 28, 11, 30))
        self.assertEqual(postqueue.slot_utc(date(2026, 3, 29), "12:30"), utc(2026, 3, 29, 10, 30))
        self.assertEqual(postqueue.slot_utc(date(2026, 10, 25), "19:30"), utc(2026, 10, 25, 18, 30))

    def test_to_dutch(self):
        self.assertEqual(postqueue.to_dutch(utc(2026, 11, 24, 11, 30)), datetime(2026, 11, 24, 12, 30))


class Queue(QueueBase):
    def test_load_defaults(self):
        q = postqueue.load(self.d)
        self.assertEqual(q["slots"], ["12:30", "16:00", "19:30", "21:00"])   # 4 a day (2026-11-27)
        self.assertEqual(q["jitter_min"], 20)   # 19:30 and 21:00 never swap
        self.assertEqual(q["entries"], [])

    def test_next_slot_fills_in_order(self):   # now = 24 Nov 13:00 Dutch, no jitter
        a = postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 12), rand=half)
        b = postqueue.add("b", {}, self.d, now=at(2026, 11, 24, 12), rand=half)
        self.assertEqual((a["slot"], a["slot_at"]), ("16:00", "2026-11-24T15:00:00Z"))
        self.assertEqual((b["slot"], b["slot_at"]), ("19:30", "2026-11-24T18:30:00Z"))
        self.assertEqual(len(postqueue.load(self.d)["entries"]), 2)

    def test_next_slot_needs_ten_minutes(self):   # 12:25 Dutch: 12:30 is too close
        a = postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 11, 25), rand=half)
        self.assertEqual(a["slot_at"], "2026-11-24T15:00:00Z")   # 16:00 Dutch

    def test_jitter_within_20_min_and_5_min_steps(self):
        lo = postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=lambda: 0.0)
        hi = postqueue.add("b", {}, self.d, now=at(2026, 11, 24, 6), rand=lambda: 1.0)
        self.assertEqual(lo["slot_at"], "2026-11-24T11:10:00Z")   # 12:10 Dutch
        self.assertEqual(hi["slot_at"], "2026-11-24T15:20:00Z")   # 16:20 Dutch
        odd = postqueue.add("c", {}, self.d, now=at(2026, 11, 24, 6), rand=lambda: 0.37)
        self.assertEqual(int(odd["slot_at"][14:16]) % 5, 0)

    def test_add_is_idempotent(self):
        a = postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        again = postqueue.add("a", {"caption": "x"}, self.d, now=at(2026, 11, 25, 6), rand=lambda: 0.0)
        self.assertEqual(again["slot_at"], a["slot_at"])
        self.assertEqual(len(postqueue.load(self.d)["entries"]), 1)

    def test_entry_shape(self):
        e = postqueue.add("vid", {"caption": "Hoi #wesleynederpel #gtav", "game": "GTA V", "title": "T"}, self.d,
                          now=at(2026, 11, 24, 6), rand=half)
        self.assertEqual(e["output"], "output/vid.mp4")
        self.assertEqual(e["youtube"], {"state": "queued"})
        self.assertEqual(e["tiktok"], {"state": "queued"})
        self.assertEqual(e["instagram"], {"state": "queued"})
        self.assertEqual(e["title"], "T")
        self.assertFalse(e["check_caption"])

    def test_caption_fallback_and_hashtags(self):
        c = postqueue.caption_for(None, "Waar is mijn *QUAD*?!")
        self.assertTrue(c["check_caption"])
        self.assertIn("Waar is mijn QUAD?!", c["caption"])
        self.assertIn("#wesleynederpel", c["caption"])
        self.assertEqual(c["title"], "Waar is mijn QUAD?!")
        c = postqueue.caption_for({"caption": "Quad kwijt", "game": "GTA V"}, "x")
        self.assertIn("#gtav", c["caption"])
        self.assertIn("#wesleynederpel", c["caption"])
        self.assertFalse(c["check_caption"])

    def test_caption_or_title_that_copies_the_hook_is_flagged(self):
        hook = "*VLIEGTUIG* slippen"
        c = postqueue.caption_for({"caption": "Vliegtuig slippen! #gta6", "game": "GTA 6"}, hook)
        self.assertTrue(c["check_caption"])
        c = postqueue.caption_for({"caption": "Brevet uit een doos", "title": "VLIEGTUIG slippen", "game": "GTA 6"},
                                  hook)
        self.assertTrue(c["check_caption"])
        c = postqueue.caption_for({"caption": "Brevet uit een doos #gta6", "game": "GTA 6"}, hook)
        self.assertFalse(c["check_caption"])
        self.assertEqual(c["title"], "Brevet uit een doos")

    def test_caption_without_game_is_flagged(self):
        c = postqueue.caption_for({"caption": "Hoi #wesleynederpel"}, "x")
        self.assertTrue(c["check_caption"])
        self.assertEqual(c["caption"].count("#wesleynederpel"), 1)

    PER = {"caption": "Gedeeld", "game": "GTA V",
           "captions": {"tiktok": "POV: je quad is weg", "instagram": "Quad kwijt, weer"}}

    def test_caption_per_platform_gets_the_tags(self):
        c = postqueue.caption_for(self.PER, "x")
        self.assertEqual(c["captions"]["tiktok"], "POV: je quad is weg #wesleynederpel #gtav")
        self.assertEqual(c["captions"]["instagram"], "Quad kwijt, weer #wesleynederpel #gtav")
        self.assertNotIn("youtube", c["captions"])
        self.assertFalse(c["check_caption"])

    def test_platform_without_its_own_caption_falls_back_to_the_shared_one(self):
        c = postqueue.caption_for(self.PER, "x")
        self.assertEqual(postqueue.caption_of(c, "youtube"), "Gedeeld #wesleynederpel #gtav")
        self.assertEqual(postqueue.caption_of(c, "tiktok"), "POV: je quad is weg #wesleynederpel #gtav")
        self.assertEqual(postqueue.caption_of({"caption": "oud"}, "instagram"), "oud")   # an entry from before

    def test_old_plan_has_no_platform_captions(self):
        self.assertEqual(postqueue.caption_for({"caption": "Quad kwijt", "game": "GTA V"}, "x")["captions"], {})

    def test_youtube_caption_is_the_description_and_the_title_stays(self):
        post = dict(self.PER, captions={"youtube": "Ik zoek mijn quad"})
        c = postqueue.caption_for(post, "x")
        self.assertEqual(c["description"], "Ik zoek mijn quad #wesleynederpel #gtav")
        self.assertEqual(c["title"], "Gedeeld")
        c = postqueue.caption_for(dict(post, description="Eigen beschrijving"), "x")
        self.assertEqual(c["description"], "Eigen beschrijving")

    def test_platform_caption_that_copies_the_hook_is_flagged(self):
        post = dict(self.PER, captions={"tiktok": "Vliegtuig slippen!"})
        self.assertTrue(postqueue.caption_for(post, "*VLIEGTUIG* slippen")["check_caption"])

    def test_edit_platform_captions_and_flag_one_without_the_tag(self):
        postqueue.add("a", {"caption": "c #wesleynederpel", "game": "GTA V"}, self.d, now=at(2026, 11, 24, 6), rand=half)
        e = postqueue.edit("a", {"captions": {"tiktok": "Eigen #wesleynederpel"}}, self.d)
        self.assertEqual(e["captions"], {"tiktok": "Eigen #wesleynederpel"})
        self.assertFalse(e["check_caption"])
        e = postqueue.edit("a", {"captions": {"tiktok": "Zonder tag"}}, self.d)
        self.assertTrue(e["check_caption"])
        e = postqueue.edit("a", {"captions": {"tiktok": " ", "insta": "x", "youtube": 5}}, self.d)
        self.assertEqual(e["captions"], {})   # empty = the shared caption again; no other keys or types

    def test_instagram_upload_uses_its_own_caption(self):
        seen = []
        creds = mock.Mock(get=lambda name: {})
        with mock.patch("platforms.instagram_upload.upload",
                        side_effect=lambda c, path, caption, trial=False: seen.append(caption) or {"id": "1"}):
            ups = postqueue.default_uploaders(creds)
            ups["instagram"]("x.mp4", postqueue.caption_for(self.PER, "x"))
            ups["instagram-trial"]("x.mp4", {"caption": "oud #wesleynederpel"})
        self.assertEqual(seen, ["Quad kwijt, weer #wesleynederpel #gtav", "oud #wesleynederpel"])

    def test_edit_and_remove_only_while_queued(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        postqueue.edit("a", {"caption": "nieuw", "views": 9}, self.d)
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual(e["caption"], "nieuw")
        self.assertNotIn("views", e)
        q = postqueue.load(self.d)
        q["entries"][0]["tiktok"]["state"] = "waiting_tap"
        postqueue.save(q, self.d)
        with self.assertRaises(ValueError):
            postqueue.remove("a", self.d)
        q = postqueue.load(self.d)
        q["entries"][0]["instagram"]["state"] = "live"
        postqueue.save(q, self.d)
        with self.assertRaises(ValueError):
            postqueue.edit("a", {"caption": "x"}, self.d)

    def test_edit_while_instagram_still_queued(self):   # YouTube/TikTok sent, Instagram held for its caption
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        q = postqueue.load(self.d)
        q["entries"][0]["youtube"] = {"state": "waiting_tap"}
        q["entries"][0]["tiktok"] = {"state": "waiting_tap"}
        postqueue.save(q, self.d)
        e = postqueue.edit("a", {"caption": "Brevet #wesleynederpel #gta6", "game": "GTA 6"}, self.d)
        self.assertEqual(e["caption"], "Brevet #wesleynederpel #gta6")
        self.assertFalse(e["check_caption"])
        q = postqueue.load(self.d)
        q["entries"][0]["instagram"] = {"state": "uploading"}
        postqueue.save(q, self.d)
        with self.assertRaises(ValueError):
            postqueue.edit("a", {"caption": "x"}, self.d)

    def test_remove_frees_the_slot(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        postqueue.remove("a", self.d)
        self.assertEqual(postqueue.load(self.d)["entries"], [])
        b = postqueue.add("b", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        self.assertEqual(b["slot_at"], "2026-11-24T11:30:00Z")

    def test_unknown_name_raises_keyerror(self):
        with self.assertRaises(KeyError):
            postqueue.remove("nope", self.d)

    def test_retry_clears_error(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        q = postqueue.load(self.d)
        q["entries"][0]["tiktok"] = {"state": "failed", "error": "boom"}
        postqueue.save(q, self.d)
        postqueue.retry("a", "tiktok", self.d)
        self.assertEqual(postqueue.load(self.d)["entries"][0]["tiktok"], {"state": "queued"})


    def test_old_entries_get_instagram(self):
        base = {"output": "output/x.mp4", "added_at": "2026-11-01T00:00:00Z", "slot": "12:30",
                "slot_day": "2026-11-24", "slot_at": "2026-11-24T11:30:00Z", "caption": "c"}
        old = [dict(base, name="new", youtube={"state": "queued"}, tiktok={"state": "waiting_tap"}),
               dict(base, name="done", slot_day="2026-11-23", youtube={"state": "live", "id": "Y"},
                    tiktok={"state": "queued"})]
        postqueue.save({"slots": ["12:30", "19:30"], "jitter_min": 60, "moves": [], "entries": old}, self.d)
        ents = {e["name"]: e for e in postqueue.load(self.d)["entries"]}
        self.assertEqual(ents["new"]["instagram"], {"state": "queued"})
        self.assertEqual(ents["done"]["instagram"], {"state": "skipped"})

    def test_skipped_instagram_does_not_block_edit_or_remove(self):
        postqueue.add("a", {"caption": "c"}, self.d, now=at(2026, 11, 24, 6), rand=half)
        q = postqueue.load(self.d)
        q["entries"][0]["instagram"] = {"state": "skipped"}
        postqueue.save(q, self.d)
        postqueue.edit("a", {"title": "T"}, self.d)
        postqueue.remove("a", self.d)

    def test_new_entry_queues_instagram(self):
        e = postqueue.add("a", {"caption": "c"}, self.d, now=at(2026, 11, 24, 6), rand=half)
        self.assertEqual(e["instagram"], {"state": "queued"})
        self.assertEqual(postqueue.PLATFORMS, ("youtube", "tiktok", "instagram"))

    def test_trial_settings_default_and_set(self):
        self.assertEqual(postqueue.trial_settings(self.d), {"views": 500, "hours": 72, "games": ["GTA 6"]})
        r = postqueue.set_trial(views=600, data_dir=self.d)
        self.assertEqual(r["views"], 600)
        self.assertEqual(postqueue.load(self.d)["trial"], {"views": 600, "hours": 72, "games": ["GTA 6"]})
        self.assertEqual(postqueue.set_trial(hours=24, data_dir=self.d)["hours"], 24)


class TestUpload(QueueBase):
    def test_test_upload_uses_the_platform_uploader(self):
        seen = []
        ups = {"youtube": lambda path, e: seen.append((path, e["title"])) or {"id": "V", "url": "U"}}
        f = self.d / "x.mp4"
        f.write_bytes(b"1")
        self.assertEqual(postqueue.test_upload("youtube", f, uploaders=ups), {"id": "V", "url": "U"})
        self.assertEqual(seen, [(f, "ClipEditor test")])

    def test_test_upload_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            postqueue.test_upload("youtube", self.d / "nope.mp4", uploaders={"youtube": None})


class Uploaders:
    """Fake connectors: record calls, return ids, or raise what fail[platform] says."""
    def __init__(self, fail=None):
        self.calls, self.fail = [], dict(fail or {})

    def table(self):
        def make(platform):
            def up(path, e):
                self.calls.append((platform, e["name"], Path(path).name))
                if platform in self.fail:
                    raise self.fail[platform]
                if platform == "youtube":
                    return {"id": "Y1", "url": "https://www.youtube.com/shorts/Y1"}
                if platform == "instagram":
                    return {"id": "9", "url": "u"}
                if platform == "instagram-trial":
                    return {"id": "9", "url": "u", "trial_ok": True}
                return {"publish_id": "P1"}
            return up
        return {p: make(p) for p in ("youtube", "tiktok", "instagram", "instagram-trial")}


class Sending(QueueBase):
    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)
        self.ups = Uploaders()

    def queue(self, name, when=(2026, 11, 24, 6), video=True):
        e = postqueue.add(name, {"caption": "c", "game": "GTA V"}, self.d, now=at(*when), rand=half)
        if video:
            (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        return e

    def send(self, when, ups=None, processor=True):
        return postqueue.send_due(self.d, now=at(*when), uploaders=(ups or self.ups).table(),
                                  is_processor=lambda: processor, root=self.root,
                                  lock_file=self.d / "post.lock")

    def entry(self, name):
        return next(e for e in postqueue.load(self.d)["entries"] if e["name"] == name)

    def test_post_now_queues_and_sends_at_once_on_any_pc(self):
        notes = self.d / "notes"
        notes.mkdir()
        (notes / "v.md").write_text('---\nhook: "*VLIEGTUIG* slippen"\nstatus: approved\n---\n', encoding="utf-8")
        (self.root / "output" / "v.mp4").write_bytes(b"video")
        self.queue("older", when=(2026, 11, 20, 6))          # overdue, but post-now sends only its own video
        lines = postqueue.post_now("v", game="GTA 6", data_dir=self.d, now=at(2026, 11, 24, 10, 30),
                                   uploaders=self.ups.table(), root=self.root, notes_dir=notes,
                                   lock_file=self.d / "post.lock")
        self.assertEqual(sorted(self.ups.calls), [("tiktok", "v", "v.mp4"), ("youtube", "v", "v.mp4")])
        e = self.entry("v")
        self.assertTrue(e["check_caption"])   # the hook as caption: Instagram (public) waits for my check
        self.assertEqual((e["instagram"]["state"], e["wait"]), ("queued", postqueue.WAIT_CAPTION))
        self.assertEqual((e["slot"], e["slot_day"], e["slot_at"]), ("12:30", "2026-11-24", "2026-11-24T10:30:00Z"))
        self.assertEqual(e["caption"], "VLIEGTUIG slippen #wesleynederpel #gta6 #streamer #twitch")
        self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("waiting_tap", "waiting_tap"))
        self.assertEqual(self.entry("older")["youtube"]["state"], "queued")
        self.assertTrue(any("v youtube uploaded" in x for x in lines))

    def test_post_now_uses_the_note_frontmatter_post(self):   # an older note without a plan
        notes = self.d / "notes"
        notes.mkdir()
        (notes / "v.md").write_text('---\nhook: "*VLIEGTUIG* slippen"\nstatus: approved\npost_caption: "Eigen tekst"\n'
                                    'game: "GTA 6"\n---\n', encoding="utf-8")
        (self.root / "output" / "v.mp4").write_bytes(b"video")
        postqueue.post_now("v", data_dir=self.d, now=at(2026, 11, 24, 10, 30), uploaders=self.ups.table(),
                           root=self.root, notes_dir=notes, lock_file=self.d / "post.lock")
        e = self.entry("v")
        self.assertEqual((e["caption"], e["game"]), ("Eigen tekst #wesleynederpel #gta6", "GTA 6"))

    def test_post_now_needs_the_video(self):
        with self.assertRaises(FileNotFoundError):
            postqueue.post_now("nope", data_dir=self.d, uploaders=self.ups.table(), root=self.root,
                               notes_dir=self.d, lock_file=self.d / "post.lock")

    def test_send_due_not_before_slot(self):
        self.queue("a")                                   # slot 12:30 Dutch = 11:30 UTC
        self.assertEqual(self.send((2026, 11, 24, 11, 29)), [])
        self.assertEqual(self.ups.calls, [])

    def test_send_due_sends_both_and_links_youtube(self):
        self.queue("a")
        self.send((2026, 11, 24, 11, 31))
        self.assertEqual(sorted(self.ups.calls), [("instagram-trial", "a", "a.mp4"), ("tiktok", "a", "a.mp4"), ("youtube", "a", "a.mp4")])
        e = self.entry("a")
        self.assertEqual((e["youtube"]["state"], e["youtube"]["id"]), ("waiting_tap", "Y1"))
        self.assertEqual((e["tiktok"]["state"], e["tiktok"]["publish_id"]), ("waiting_tap", "P1"))
        self.assertEqual(statsstore.load_links(self.d)["a"]["youtube"]["id"], "Y1")
        self.assertFalse((self.d / "post.lock").exists())

    def test_instagram_goes_out_as_a_trial_reel(self):   # 2026-11-27: every approved clip
        self.queue("a")
        self.send((2026, 11, 24, 11, 31))
        self.assertIn(("instagram-trial", "a", "a.mp4"), self.ups.calls)
        self.assertNotIn("instagram", [c[0] for c in self.ups.calls])
        ig = self.entry("a")["instagram"]
        self.assertEqual((ig["state"], ig["trial"], ig["trial_ok"], ig["id"]), ("live", True, True, "9"))

    def test_announcement_instagram_is_a_normal_reel(self):
        postqueue.add("a", {"caption": "c", "game": "GTA V"}, self.d, now=at(2026, 11, 24, 6), rand=half,
                      instagram_reel=True)
        (self.root / "output" / "a.mp4").write_bytes(b"video")
        self.send((2026, 11, 24, 11, 31))
        self.assertIn(("instagram", "a", "a.mp4"), self.ups.calls)
        self.assertNotIn("instagram-trial", [c[0] for c in self.ups.calls])

    def test_trial_reel_refused_or_no_tunnel_waits(self):   # not the video's fault: the next run tries again
        from platforms.instagram_upload import TrialLocked
        from platforms.tunnel import TunnelError
        for err in (TrialLocked("Meta refuses Trial Reels"), TunnelError("no cloudflared")):
            self.ups = Uploaders(fail={"instagram-trial": err})
            postqueue.save({**postqueue.load(self.d), "entries": []}, self.d)
            self.queue("a")
            lines = self.send((2026, 11, 24, 11, 31))
            e = self.entry("a")
            self.assertEqual(e["instagram"], {"state": "queued"}, err)
            self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("waiting_tap", "waiting_tap"))
            self.assertTrue(any("instagram" in x and str(err) in x for x in lines), lines)

    def test_instagram_goes_live_without_tap(self):
        self.queue("a")
        self.send((2026, 11, 24, 11, 31))
        e = self.entry("a")
        self.assertEqual((e["instagram"]["state"], e["instagram"]["id"], e["instagram"]["url"]), ("live", "9", "u"))
        self.assertIn("live_at", e["instagram"])
        self.assertEqual(statsstore.load_links(self.d)["a"]["instagram"]["id"], "9")

    def test_instagram_failure_leaves_others(self):
        self.queue("a")
        self.send((2026, 11, 24, 11, 31), ups=Uploaders(fail={"instagram-trial": PlatformError("nope")}))
        e = self.entry("a")
        self.assertEqual(e["instagram"]["state"], "failed")
        self.assertEqual((e["youtube"]["state"], e["tiktok"]["state"]), ("waiting_tap", "waiting_tap"))

    def test_skipped_instagram_is_never_sent(self):
        self.queue("a")
        q = postqueue.load(self.d)
        q["entries"][0]["instagram"] = {"state": "skipped"}
        postqueue.save(q, self.d)
        self.send((2026, 11, 24, 11, 31))
        self.assertNotIn("instagram", [c[0] for c in self.ups.calls])
        self.assertEqual(self.entry("a")["instagram"], {"state": "skipped"})

    def test_send_due_catches_up_in_order(self):
        self.queue("a")
        self.queue("b")                                   # 19:30 the same day
        self.send((2026, 11, 25, 9))                      # PC was off: both overdue
        self.assertEqual({c[1] for c in self.ups.calls}, {"a"})
        self.send((2026, 11, 25, 11, 5))                  # Instagram of b waits MIN_GAP after a's
        self.assertEqual([c[1] for c in self.ups.calls].count("b"), 3)

    def test_send_due_never_resends(self):
        self.queue("a")
        self.send((2026, 11, 24, 12))
        self.send((2026, 11, 24, 12, 15))
        self.assertEqual(len(self.ups.calls), 3)

    def test_send_due_locked_does_nothing(self):
        self.queue("a")
        (self.d / "post.lock").write_text("")
        self.assertEqual(self.send((2026, 11, 24, 12)), ["post: another run is busy"])
        self.assertEqual(self.ups.calls, [])

    def test_send_due_one_platform_fails(self):
        self.queue("a")
        ups = Uploaders(fail={"tiktok": PlatformError("token gone", reconnect=True)})
        self.send((2026, 11, 24, 12), ups=ups)
        e = self.entry("a")
        self.assertEqual(e["tiktok"]["state"], "failed")
        self.assertIn("log in again in Settings", e["tiktok"]["error"])
        self.assertEqual(e["youtube"]["state"], "waiting_tap")

    def test_retry_after_failure_sends_only_that_platform(self):
        self.queue("a")
        self.send((2026, 11, 24, 12), ups=Uploaders(fail={"tiktok": PlatformError("down")}))
        postqueue.retry("a", "tiktok", self.d)
        self.send((2026, 11, 24, 12, 15))
        self.assertEqual(self.ups.calls, [("tiktok", "a", "a.mp4")])

    def test_send_due_waits_for_missing_file(self):
        self.queue("a", video=False)
        self.queue("b")
        self.send((2026, 11, 24, 20))
        self.assertEqual(self.entry("a")["wait"], "waiting for the file to sync")
        self.assertEqual(self.entry("a")["youtube"]["state"], "queued")
        self.assertEqual({c[1] for c in self.ups.calls}, {"b"})   # the next video keeps its own slot

    def test_flagged_caption_holds_instagram_only(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)   # no caption: check_caption
        (self.root / "output" / "a.mp4").write_bytes(b"video")
        lines = self.send((2026, 11, 24, 12))
        self.assertEqual(sorted(self.ups.calls), [("tiktok", "a", "a.mp4"), ("youtube", "a", "a.mp4")])
        e = self.entry("a")
        self.assertEqual((e["instagram"], e["wait"]), ({"state": "queued"}, "check the caption first"))
        self.assertTrue(any("check the caption" in x for x in lines), lines)
        self.send((2026, 11, 24, 12, 15))   # still flagged: nothing more is sent
        self.assertEqual(len(self.ups.calls), 2)
        postqueue.edit("a", {"caption": "Brevet #wesleynederpel #gta6", "game": "GTA 6"}, self.d)
        self.send((2026, 11, 24, 12, 30))
        self.assertEqual(self.ups.calls[2:], [("instagram-trial", "a", "a.mp4")])
        e = self.entry("a")
        self.assertEqual(e["instagram"]["state"], "live")
        self.assertNotIn("wait", e)

    def test_flagged_caption_does_not_block_the_next_video(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        (self.root / "output" / "a.mp4").write_bytes(b"video")
        q = postqueue.load(self.d)
        q["entries"][0]["youtube"] = {"state": "waiting_tap"}
        q["entries"][0]["tiktok"] = {"state": "waiting_tap"}
        postqueue.save(q, self.d)
        self.queue("b")
        self.send((2026, 11, 24, 20))
        self.assertEqual({c[1] for c in self.ups.calls}, {"b"})
        self.assertEqual(self.entry("a")["wait"], "check the caption first")

    def test_queue_change_during_upload_survives(self):   # the dashboard adds a video while Instagram uploads
        self.queue("a")
        ups = Uploaders()
        table = ups.table()
        slow = table["instagram-trial"]

        def instagram(path, e):
            postqueue.add("b", {"caption": "c", "game": "GTA V"}, self.d, now=at(2026, 11, 24, 6), rand=half)
            postqueue.set_trial(views=700, data_dir=self.d)
            return slow(path, e)
        table["instagram-trial"] = instagram
        postqueue.send_due(self.d, now=at(2026, 11, 24, 11, 31), uploaders=table, is_processor=lambda: True,
                           root=self.root, lock_file=self.d / "post.lock")
        self.assertEqual(self.entry("a")["instagram"]["state"], "live")
        self.assertEqual(self.entry("b")["youtube"], {"state": "queued"})
        self.assertEqual(postqueue.load(self.d)["trial"]["views"], 700)

    def test_send_due_only_on_processor(self):
        self.queue("a")
        self.assertEqual(self.send((2026, 11, 24, 12), processor=False), [])
        self.assertEqual(self.ups.calls, [])

    def test_interrupted_upload_becomes_failed(self):
        self.queue("a")
        q = postqueue.load(self.d)
        q["entries"][0]["youtube"] = {"state": "uploading", "started": "2026-11-24T11:31:00Z"}
        postqueue.save(q, self.d)
        self.send((2026, 11, 24, 13))
        self.assertEqual(self.entry("a")["youtube"]["state"], "failed")
        self.assertIn("Retry", self.entry("a")["youtube"]["error"])


class Live(QueueBase):
    def waiting(self):
        postqueue.add("a", {}, self.d, now=at(2026, 11, 24, 6), rand=half)
        q = postqueue.load(self.d)
        q["entries"][0]["youtube"] = {"state": "waiting_tap", "id": "Y1", "url": "u"}
        q["entries"][0]["tiktok"] = {"state": "waiting_tap", "publish_id": "P1"}
        postqueue.save(q, self.d)

    @staticmethod
    def waiting_status(pid):
        return {"status": "SEND_TO_USER_INBOX", "post_id": None, "error": None}

    def test_check_live_tiktok_complete(self):
        self.waiting()
        rows = [{"platform": "tiktok", "post_id": "7701", "posted_at": "2026-11-24T19:02:00Z",
                 "url": "https://www.tiktok.com/@me/video/7701", "fetched_at": "2026-11-24T20:00:00Z"}]

        def status(pid):
            return {"status": "PUBLISH_COMPLETE", "post_id": "7701", "error": None}
        postqueue.check_live(self.d, now=at(2026, 11, 24, 21), tiktok_status=status, rows=rows)
        t = postqueue.load(self.d)["entries"][0]["tiktok"]
        self.assertEqual((t["state"], t["post_id"], t["live_at"]), ("live", "7701", "2026-11-24T19:02:00Z"))
        self.assertEqual(statsstore.load_links(self.d)["a"]["tiktok"]["id"], "7701")

    def test_check_live_tiktok_still_waiting(self):
        self.waiting()
        postqueue.check_live(self.d, now=at(2026, 11, 24, 21), tiktok_status=self.waiting_status, rows=[])
        self.assertEqual(postqueue.load(self.d)["entries"][0]["tiktok"]["state"], "waiting_tap")

    def test_check_live_tiktok_failed(self):
        self.waiting()

        def status(pid):
            return {"status": "FAILED", "post_id": None, "error": "file_format_check_failed"}
        postqueue.check_live(self.d, now=at(2026, 11, 24, 21), tiktok_status=status, rows=[])
        t = postqueue.load(self.d)["entries"][0]["tiktok"]
        self.assertEqual(t["state"], "failed")
        self.assertIn("file_format_check_failed", t["error"])

    def test_check_live_youtube_seen_in_stats(self):
        self.waiting()
        rows = [{"platform": "youtube", "post_id": "Y1", "fetched_at": "2026-11-24T15:00:00Z"},
                {"platform": "youtube", "post_id": "Y1", "fetched_at": "2026-11-24T14:00:00Z"}]
        postqueue.check_live(self.d, now=at(2026, 11, 24, 21), tiktok_status=self.waiting_status, rows=rows)
        y = postqueue.load(self.d)["entries"][0]["youtube"]
        self.assertEqual((y["state"], y["live_at"]), ("live", "2026-11-24T14:00:00Z"))

    def test_run_does_nothing_off_the_processor(self):
        self.waiting()
        self.assertEqual(postqueue.run(self.d, is_processor=lambda: False), [])
        self.assertEqual(postqueue.load(self.d)["entries"][0]["tiktok"]["state"], "waiting_tap")

    def test_check_live_survives_status_error(self):
        self.waiting()

        def boom(pid):
            raise PlatformError("down")
        lines = postqueue.check_live(self.d, now=at(2026, 11, 24, 21), tiktok_status=boom, rows=[])
        self.assertTrue(any("down" in line for line in lines))
        self.assertEqual(postqueue.load(self.d)["entries"][0]["tiktok"]["state"], "waiting_tap")


class TrialUps:
    """Fake connectors for the batch: instagram-trial returns `result` or raises `fail`; others record calls."""
    def __init__(self, fail=None, result=None):
        self.calls, self.fail = [], fail
        self.result = result if result is not None else {"id": "T1", "url": "https://www.instagram.com/reel/T1/",
                                                         "trial_ok": True}

    def table(self):
        def make(platform):
            def up(path, e):
                self.calls.append((platform, e["name"]))
                if platform == "instagram-trial" and self.fail:
                    raise self.fail
                return dict(self.result)
            return up
        return {p: make(p) for p in ("youtube", "tiktok", "instagram", "instagram-trial")}


class TrialBatch(QueueBase):
    NEXT = "2026-11-24T08:00:00Z"        # 09:00 Dutch

    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)
        self.ups = TrialUps()

    def queue(self, name, caption="c", game="GTA V", batch=True, sent=True):
        """A queued video; by default a batch entry whose YouTube/TikTok already went out at its normal slot (they
        never wait for the Trial Reel), so only its Trial Reel is left. sent=False: YouTube/TikTok still queued."""
        e = postqueue.add(name, {"caption": caption, "game": game}, self.d, now=at(2026, 11, 23, 6), rand=half)
        if batch:
            q = postqueue.load(self.d)
            x = postqueue._find(q, name)
            x["batch"] = True
            if sent:
                x["youtube"], x["tiktok"] = {"state": "live"}, {"state": "live"}
            postqueue.save(q, self.d)
        (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        return e

    def batch(self, on=True, next_at=NEXT, paused=None):
        q = postqueue.load(self.d)
        q["trial_batch"].update(on=on, next_at=next_at, paused=paused)
        postqueue.save(q, self.d)

    def send(self, when, ups=None):
        return postqueue.send_due(self.d, now=at(*when), uploaders=(ups or self.ups).table(),
                                  is_processor=lambda: True, root=self.root, lock_file=self.d / "post.lock")

    def entry(self, name):
        return next(e for e in postqueue.load(self.d)["entries"] if e["name"] == name)

    def tb(self):
        return postqueue.load(self.d)["trial_batch"]

    def test_load_defaults(self):
        self.assertEqual(postqueue.load(self.d)["trial_batch"],
                         {"on": False, "slots": ["08:30", "10:30", "12:30", "14:30", "16:30", "18:30", "20:30",
                                                 "22:30"], "jitter_min": 20,
                          "next_at": None, "paused": None, "done_at": None, "last_at": None})

    def test_set_batch_on_and_off(self):
        tb = postqueue.set_batch(True, self.d, now=at(2026, 11, 24, 6), rand=half)   # 07:00 Dutch
        self.assertEqual((tb["on"], tb["next_at"], tb["paused"]), (True, "2026-11-24T07:30:00Z", None))   # 08:30
        self.assertTrue(self.tb()["on"])
        self.assertFalse(postqueue.set_batch(False, self.d)["on"])

    def test_set_batch_on_clears_pause_and_keeps_ten_minutes_lead(self):
        self.batch(on=False, paused="Meta refuses")
        tb = postqueue.set_batch(True, self.d, now=at(2026, 11, 24, 7, 25), rand=half)   # 08:25: 08:30 too close
        self.assertEqual((tb["next_at"], tb["paused"]), ("2026-11-24T09:30:00Z", None))   # 10:30 Dutch

    def test_batch_left_skips_flagged_and_sent(self):
        self.queue("a")
        self.queue("b", caption="")
        self.queue("c")
        q = postqueue.load(self.d)
        q["entries"][2]["instagram"] = {"state": "live"}
        self.assertEqual(postqueue.batch_left(q), ["a"])

    def test_add_batch_entry_takes_a_normal_slot(self):   # YouTube/TikTok no longer wait for the verdict
        e = postqueue.add("b", {"caption": "c", "game": "g"}, self.d, now=at(2026, 11, 23, 6), rand=half, batch=True)
        self.assertTrue(e["batch"])
        self.assertEqual((e["slot"], e["slot_day"]), ("12:30", "2026-11-23"))
        n = postqueue.add("n", {"caption": "c", "game": "g"}, self.d, now=at(2026, 11, 23, 6), rand=half)
        self.assertEqual((n["slot"], n["slot_day"]), ("16:00", "2026-11-23"))

    def test_batch_left_only_batch_entries(self):
        self.queue("a", batch=False)
        self.queue("b")
        self.assertEqual(postqueue.batch_left(postqueue.load(self.d)), ["b"])
        self.assertFalse(postqueue.is_batch(self.entry("a")))
        self.assertTrue(postqueue.is_batch(self.entry("b")))

    def test_migrate_marks_and_keeps_slots(self):
        self.queue("a", batch=False)
        self.queue("b", batch=False)
        self.queue("c", batch=False)
        q = postqueue.load(self.d)
        q["trial_batch"].update(on=True, next_at=self.NEXT, last_at="2026-11-23T20:00:00Z")
        for e in q["entries"]:
            if e["name"] == "b":
                e["instagram"] = {"state": "live", "trial": True, "trial_ok": True, "id": "T"}
            if e["name"] == "c":
                e["instagram"] = {"state": "live"}
                e["youtube"] = {"state": "live"}
        postqueue.save(q, self.d)
        before = postqueue.load(self.d)
        slot_c = next(e for e in before["entries"] if e["name"] == "c")["slot_at"]
        self.assertEqual(postqueue.migrate_batch(self.d), ["a", "b"])
        after = postqueue.load(self.d)
        self.assertEqual(after["trial_batch"], before["trial_batch"])
        for i, n in enumerate(("a", "b")):
            e = self.entry(n)
            self.assertTrue(e["batch"])
            self.assertEqual(e["slot_at"], before["entries"][i]["slot_at"])
        self.assertEqual(self.entry("b")["instagram"], before["entries"][1]["instagram"])
        c = self.entry("c")
        self.assertNotIn("batch", c)
        self.assertEqual(c["slot_at"], slot_c)
        self.assertEqual(postqueue.migrate_batch(self.d), [])   # twice: the same result
        self.assertEqual(postqueue.load(self.d), after)

    def test_failed_trial_upload_retries_once(self):
        self.queue("a")
        self.batch()
        self.ups.fail = RuntimeError("boom")
        lines = self.send((2026, 11, 24, 8, 5))
        self.assertIn("post: a instagram trial failed, retry next slot", lines)
        ig = self.entry("a")["instagram"]
        self.assertEqual((ig["state"], ig["retried"]), ("queued", True))
        self.assertGreater(postqueue.parse(self.tb()["next_at"]), utc(2026, 11, 24, 8, 5))   # the slot is used
        self.batch(next_at=self.NEXT)
        self.send((2026, 11, 24, 8, 10))
        ig = self.entry("a")["instagram"]
        self.assertEqual(ig["state"], "failed")
        self.assertIn("boom", ig["error"])

    def test_none_slots_never_raise(self):
        self.queue("a")
        self.queue("n", batch=False)
        q = postqueue.load(self.d)
        e = postqueue._find(q, "a")
        e["slot"] = e["slot_day"] = e["slot_at"] = None
        postqueue.save(q, self.d)
        lines = self.send((2026, 11, 25, 12))   # the batch is off: normal posting
        self.assertIn(("youtube", "n"), self.ups.calls)
        self.assertNotIn(("youtube", "a"), self.ups.calls)
        self.assertTrue(lines)
        hhmm, day, base = postqueue.next_slot(postqueue.load(self.d), at(2026, 11, 23, 6)())
        self.assertNotEqual((day, hhmm), (None, None))
        postqueue.reslot_waiting_instagram(postqueue.load(self.d), at(2026, 11, 26, 6)(), half)
        postqueue.apply_move(postqueue.load(self.d)["slots"][0], "10:00", self.d, now=at(2026, 11, 26, 6), rand=half, rows=[])

    def test_one_trial_per_slot_in_queue_order(self):
        self.queue("a")
        self.queue("b")
        self.batch()
        lines = self.send((2026, 11, 24, 8, 5))
        self.assertEqual(self.ups.calls, [("instagram-trial", "a")])
        self.assertIn("post: a instagram trial live", lines)
        ig = self.entry("a")["instagram"]
        self.assertEqual((ig["state"], ig["trial"], ig["trial_ok"], ig["id"]), ("live", True, True, "T1"))
        self.assertEqual(ig["uploaded_at"], ig["live_at"])
        self.assertEqual(self.entry("b")["instagram"]["state"], "queued")
        self.assertEqual(self.tb()["next_at"], "2026-11-24T10:05:00Z")   # the 10:30 slot, moved to 2 h after 09:05
        self.assertEqual(statsstore.load_links(self.d)["a"]["instagram"]["id"], "T1")
        self.assertEqual(self.send((2026, 11, 24, 8, 20)), [])   # next slot not reached: nothing
        self.assertEqual(len(self.ups.calls), 1)

    def test_missed_slots_send_one_and_skip_ahead(self):
        self.queue("a")
        self.queue("b")
        self.batch()
        self.send((2026, 11, 24, 17))   # 18:00 Dutch
        self.assertEqual(self.ups.calls, [("instagram-trial", "a")])
        self.assertEqual(self.tb()["next_at"], "2026-11-24T19:00:00Z")   # 18:30 slot moved to 2 h after: 20:00

    def test_flagged_caption_skipped(self):
        self.queue("a", caption="")
        self.queue("b")
        self.batch()
        self.send((2026, 11, 24, 8, 5))
        self.assertEqual(self.ups.calls, [("instagram-trial", "b")])
        self.assertEqual(self.entry("a")["instagram"]["state"], "queued")

    def test_trial_locked_pauses_batch(self):
        from platforms.instagram_upload import TrialLocked
        self.queue("a")
        self.batch()
        ups = TrialUps(fail=TrialLocked("Meta refuses Trial Reels"))
        lines = self.send((2026, 11, 24, 8, 5), ups)
        self.assertEqual(self.tb()["paused"], "Meta refuses Trial Reels")
        self.assertEqual(self.entry("a")["instagram"], {"state": "queued"})
        self.assertEqual(self.tb()["next_at"], self.NEXT)
        self.assertTrue(any("paused" in line for line in lines))
        self.assertEqual(self.send((2026, 11, 24, 8, 20)), [])   # nothing more while paused
        self.assertEqual(len(ups.calls), 1)

    def test_normal_reel_pauses_batch(self):
        self.queue("a")
        self.queue("b")
        self.batch()
        ups = TrialUps(result={"id": "N1", "url": "u", "trial_ok": False})
        self.send((2026, 11, 24, 8, 5), ups)
        ig = self.entry("a")["instagram"]
        self.assertEqual((ig["state"], ig["trial"], ig["trial_ok"], ig["id"]), ("live", True, False, "N1"))
        self.assertEqual(self.tb()["paused"], "came out as a normal Reel")
        self.assertEqual(self.entry("b")["instagram"]["state"], "queued")

    def test_tunnel_error_requeues(self):
        self.queue("a")
        self.batch()
        ups = TrialUps(fail=tunnel.TunnelError(tunnel.TUNNEL_MISSING))   # the real text: no "tunnel" in it
        lines = self.send((2026, 11, 24, 8, 5), ups)
        self.assertEqual(self.entry("a")["instagram"], {"state": "queued"})
        self.assertEqual((self.tb()["next_at"], self.tb()["paused"]), (self.NEXT, None))
        self.assertTrue(any("queued" in line for line in lines))

    def test_other_upload_error_fails_the_entry_and_uses_the_slot(self):
        self.queue("a")
        self.batch()
        q = postqueue.load(self.d)   # its one retry is used already
        q["entries"][0]["instagram"] = {"state": "queued", "retried": True}
        postqueue.save(q, self.d)
        ups = TrialUps(fail=PlatformError("HTTP 500"))
        self.send((2026, 11, 24, 8, 5), ups)
        ig = self.entry("a")["instagram"]
        self.assertEqual((ig["state"], ig["error"]), ("failed", "HTTP 500"))
        self.assertNotEqual(self.tb()["next_at"], self.NEXT)
        self.assertIsNone(self.tb()["paused"])

    def test_paused_batch_sends_nothing(self):
        self.queue("a")
        self.batch(paused="Meta refuses")
        self.assertEqual(self.send((2026, 11, 24, 8, 5)), [])
        self.assertEqual(self.ups.calls, [])
        self.assertTrue(self.tb()["on"])

    def test_batch_turns_off_when_none_left(self):
        self.queue("a", caption="")   # flagged: not left
        self.batch()
        lines = self.send((2026, 11, 24, 8, 5))
        self.assertFalse(self.tb()["on"])
        self.assertTrue(any("batch" in line and "off" in line for line in lines))
        self.assertEqual(self.ups.calls, [])

    def test_missing_file_waits_for_sync(self):
        self.queue("a")
        (self.root / "output" / "a.mp4").unlink()
        self.batch()
        lines = self.send((2026, 11, 24, 8, 5))
        self.assertEqual(self.entry("a")["wait"], postqueue.WAIT_SYNC)
        self.assertEqual((self.ups.calls, self.tb()["next_at"]), ([], self.NEXT))
        self.assertTrue(any(postqueue.WAIT_SYNC in line for line in lines))

    def test_next_at_never_before_now_plus_lead(self):   # 20:45 Dutch, next base 21:00, jitter -30
        tb = {"slots": ["09:00", "21:00"], "jitter_min": 30}
        nxt = postqueue._batch_next(tb, at(2026, 11, 24, 19, 45)(), lambda: 0.0)
        self.assertGreaterEqual(postqueue.parse(nxt), utc(2026, 11, 24, 19, 55))

    def test_slots_sorted_by_time_not_text(self):
        tb = {"slots": ["9:00", "13:00"], "jitter_min": 0}
        self.assertEqual(postqueue._batch_next(tb, at(2026, 11, 24, 6)(), half), "2026-11-24T08:00:00Z")

    def test_batch_ending_by_itself_sets_no_done_at(self):
        self.queue("a", caption="")   # flagged: none left, batch switches itself off
        self.batch()
        self.send((2026, 11, 24, 8, 5))
        self.assertFalse(self.tb()["on"])
        self.assertIsNone(self.tb()["done_at"])
        self.assertEqual(self.send((2026, 11, 25, 12)), [])   # a's YouTube/TikTok went already: nothing
        self.assertEqual(self.ups.calls, [])

    def test_switching_off_sets_no_done_at_and_ignores_an_old_one(self):
        self.queue("n", batch=False)
        self.batch()
        postqueue.set_batch(False, self.d, now=at(2026, 11, 24, 7))
        self.assertIsNone(self.tb()["done_at"])
        q = postqueue.load(self.d)
        q["trial_batch"]["done_at"] = "2026-11-20T00:00:00Z"   # a leftover of the old release rule
        postqueue.save(q, self.d)
        self.send((2026, 11, 25, 12))
        self.assertEqual({c[0] for c in self.ups.calls}, {"youtube", "tiktok", "instagram-trial"})

    def test_normal_entry_posts_while_batch_on(self):
        self.queue("a")   # a batch entry left: the batch stays on
        self.queue("n", batch=False)
        self.batch(next_at="2026-11-30T08:00:00Z")
        lines = self.send((2026, 11, 25, 12))
        self.assertEqual(self.ups.calls, [("youtube", "n"), ("tiktok", "n")])
        self.assertEqual(self.entry("n")["instagram"]["state"], "queued")
        self.assertIn("post: n instagram: waits for the Trial Reel batch", lines)
        self.assertEqual(self.send((2026, 11, 25, 12, 20)), [])   # said once; nothing to post
        self.assertEqual(len(self.ups.calls), 2)

    def test_batch_entry_youtube_tiktok_go_before_the_verdict(self):
        self.queue("a", sent=False)
        self.batch(on=True, next_at="2026-11-30T08:00:00Z")
        self.send((2026, 11, 25, 12))
        self.assertEqual(self.ups.calls, [("youtube", "a"), ("tiktok", "a")])
        self.assertEqual(self.entry("a")["instagram"]["state"], "queued")   # still the batch's Trial Reel

    def test_instagram_two_hours_after_any_instagram_post(self):
        self.queue("n", batch=False)
        q = postqueue.load(self.d)
        q["instagram_last_at"] = "2026-11-25T11:00:00Z"
        postqueue.save(q, self.d)
        self.send((2026, 11, 25, 12))
        self.assertEqual(self.ups.calls, [("youtube", "n"), ("tiktok", "n")])
        self.assertEqual(self.entry("n")["instagram"]["state"], "queued")
        self.send((2026, 11, 25, 13, 5))
        self.assertEqual(self.ups.calls[-1], ("instagram-trial", "n"))
        self.assertEqual(postqueue.load(self.d)["instagram_last_at"], "2026-11-25T13:05:00Z")

    def test_batch_next_respects_instagram_last_at(self):
        q = postqueue.load(self.d)
        q["instagram_last_at"] = "2026-11-24T09:30:00Z"   # +2 h = 11:30: the 12:00 slot (11:00 UTC) is too early
        postqueue.save(q, self.d)
        tb = postqueue.set_batch(True, self.d, now=at(2026, 11, 24, 8, 40), rand=half)
        self.assertEqual(tb["next_at"], "2026-11-24T11:30:00Z")

    def test_batch_off_reslots_waiting_instagram_one_per_slot(self):
        for n in "abc":
            self.queue(n, batch=False)
        q = postqueue.load(self.d)
        for e in q["entries"]:
            e["youtube"], e["tiktok"] = {"state": "live"}, {"state": "live"}
        postqueue.save(q, self.d)
        self.batch()
        postqueue.set_batch(False, self.d, now=at(2026, 11, 25, 6), rand=half)   # 07:00 Dutch
        es = postqueue.load(self.d)["entries"]
        self.assertEqual([(e["slot_day"], e["slot"]) for e in es],
                         [("2026-11-25", "12:30"), ("2026-11-25", "16:00"), ("2026-11-25", "19:30")])

    def test_batch_running_out_reslots_waiting_instagram(self):
        self.queue("n", batch=False)
        q = postqueue.load(self.d)
        q["entries"][0]["youtube"] = q["entries"][0]["tiktok"] = {"state": "live"}
        postqueue.save(q, self.d)
        self.batch()
        self.send((2026, 11, 25, 12))   # nothing left in the batch: it switches off
        self.assertFalse(self.tb()["on"])
        self.assertGreater(postqueue.parse(self.entry("n")["slot_at"]), utc(2026, 11, 25, 12))

    def test_trial_reels_at_least_two_hours_apart(self):   # 09:00 missed, posted 11:50: not again at 12:00
        self.queue("a")
        self.queue("b")
        self.batch()
        self.send((2026, 11, 24, 10, 50))                   # 11:50 Dutch
        tb = self.tb()
        self.assertEqual(tb["last_at"], "2026-11-24T10:50:00Z")
        self.assertGreaterEqual(postqueue.parse(tb["next_at"]), utc(2026, 11, 24, 12, 50))   # the 15:00 slot

    def test_batch_next_moves_to_last_at_plus_gap_after_jitter(self):   # pushed to the gap, the slot not skipped
        tb = {"slots": ["09:00", "12:00", "15:00"], "jitter_min": 30, "last_at": "2026-11-24T08:40:00Z"}
        nxt = postqueue._batch_next(tb, at(2026, 11, 24, 8, 40)(), lambda: 0.0)   # 12:00 -30 = 10:30 UTC < 10:40
        self.assertEqual(nxt, "2026-11-24T10:40:00Z")

    def test_no_trial_reel_at_night(self):   # slot missed at 22:30, PC on at 02:00 Dutch: waits until 08:00
        self.queue("a")
        self.batch(next_at="2026-11-24T21:30:00Z")
        self.assertEqual(self.send((2026, 11, 25, 1)), [])
        self.assertEqual(self.send((2026, 11, 25, 6, 45)), [])   # 07:45 Dutch
        self.assertEqual(self.ups.calls, [])
        self.send((2026, 11, 25, 7))                           # 08:00 Dutch
        self.assertEqual(self.ups.calls, [("instagram-trial", "a")])

    def test_batch_next_never_at_night(self):
        late = postqueue._batch_next({"slots": ["22:45"], "jitter_min": 30}, at(2026, 11, 24, 12)(), lambda: 1.0)
        self.assertLess(postqueue.parse(late), utc(2026, 11, 24, 22))          # 22:45 +30 would be 23:15
        early = postqueue._batch_next({"slots": ["08:15"], "jitter_min": 30}, at(2026, 11, 24, 0)(), lambda: 0.0)
        self.assertGreaterEqual(postqueue.parse(early), utc(2026, 11, 24, 7))   # 08:15 -30 would be 07:45
        tb = {"slots": ["08:30", "22:30"], "jitter_min": 0, "last_at": "2026-11-24T20:00:00Z"}   # gap -> 23:00
        self.assertEqual(postqueue._batch_next(tb, at(2026, 11, 24, 20)(), half), "2026-11-25T07:30:00Z")

    def test_normal_instagram_waits_at_night(self):
        self.queue("n", batch=False)
        q = postqueue.load(self.d)
        e = q["entries"][0]
        e["slot_at"], e["youtube"], e["tiktok"] = "2026-11-24T22:30:00Z", {"state": "live"}, {"state": "live"}
        postqueue.save(q, self.d)
        self.send((2026, 11, 24, 23))   # 00:00 Dutch
        self.assertEqual(self.ups.calls, [])
        self.send((2026, 11, 25, 7, 5))
        self.assertEqual(self.ups.calls, [("instagram-trial", "n")])

    def test_normal_reel_sets_last_at_too(self):
        self.queue("a")
        self.batch()
        self.send((2026, 11, 24, 8, 5), TrialUps(result={"id": "N1", "url": "u", "trial_ok": False}))
        self.assertEqual(self.tb()["last_at"], "2026-11-24T08:05:00Z")

    def test_expired_login_pauses_the_batch(self):
        self.queue("a")
        self.batch()
        lines = self.send((2026, 11, 24, 8, 5), TrialUps(fail=PlatformError("token expired", reconnect=True)))
        self.assertEqual(self.entry("a")["instagram"], {"state": "queued"})
        self.assertEqual(self.tb()["paused"], "Instagram login expired: reconnect in Settings")
        self.assertEqual(self.tb()["next_at"], self.NEXT)
        self.assertTrue(any("paused" in line for line in lines))

    def test_missing_file_does_not_block_the_next_ready_video(self):
        self.queue("a")
        self.queue("b")
        (self.root / "output" / "a.mp4").unlink()
        self.batch()
        lines = self.send((2026, 11, 24, 8, 5))
        self.assertEqual(self.ups.calls, [("instagram-trial", "b")])
        self.assertEqual(self.entry("a")["wait"], postqueue.WAIT_SYNC)
        self.assertEqual(self.entry("a")["instagram"]["state"], "queued")
        self.assertTrue(any(line.startswith("post: a ") and postqueue.WAIT_SYNC in line for line in lines))

class Slots(QueueBase):
    """Task 6: slots that learn from the day-3 views (2-a-day posting, see auto-posting-design)."""

    def live(self, n, slot="19:30", platform="youtube", start=utc(2026, 11, 2), side=None):
        """n live posts on slot, one a day from start; side(i) -> (offset minutes, views)."""
        q = postqueue.load(self.d)
        rows = []
        for i in range(n):
            off, views = side(i)
            day = (start + timedelta(days=i)).date()
            t = postqueue.slot_utc(day, slot) + timedelta(minutes=off)
            pid = f"p{slot}{i}"
            e = {"name": f"v{slot}{i}", "slot": slot, "slot_day": day.isoformat(), "slot_at": postqueue.iso(t),
                 "added_at": postqueue.iso(t - timedelta(days=1)), "youtube": {"state": "queued"},
                 "tiktok": {"state": "queued"}}
            e[platform] = {"state": "live", "live_at": postqueue.iso(t), "id": pid, "post_id": pid}
            q["entries"].append(e)
            rows.append({"platform": platform, "post_id": pid, "views": views,
                         "fetched_at": postqueue.iso(t + timedelta(hours=72))})
        postqueue.save(q, self.d)
        return rows

    def report(self, rows, slot="19:30", platform="youtube"):
        out = postqueue.slot_report(self.d, rows=rows)
        return next(r for r in out if r["slot"] == slot and r["platform"] == platform)

    def test_day3_views_picks_closest_row(self):
        live = "2026-11-02T18:30:00Z"
        rows = [{"platform": "youtube", "post_id": "a", "views": v, "fetched_at": f}
                for v, f in ((10, "2026-11-04T18:30:00Z"),     # 48 h: too early
                             (50, "2026-11-05T16:30:00Z"),     # 70 h
                             (60, "2026-11-05T19:30:00Z"),     # 73 h: closest
                             (90, "2026-11-07T18:30:00Z"))]    # 120 h: too late
        rows.append({"platform": "tiktok", "post_id": "a", "views": 999, "fetched_at": "2026-11-05T18:30:00Z"})
        self.assertEqual(postqueue.day3_views(rows, "youtube", "a", live), 60)
        self.assertIsNone(postqueue.day3_views(rows[:1], "youtube", "a", live))

    def test_report_needs_ten_posts(self):
        rows = self.live(8, side=lambda i: (45, 300) if i % 2 else (-45, 100))
        r = self.report(rows)
        self.assertEqual(r["n"], 8)
        self.assertIsNone(r["propose"])

    def test_report_proposes_later_when_both_halves_agree(self):
        rows = self.live(12, side=lambda i: (45, 300) if i % 2 else (-45, 100))
        r = self.report(rows)
        self.assertEqual((r["n"], r["holds"], r["propose"]), (12, True, "20:00"))
        self.assertGreater(r["later"], r["earlier"])
        self.assertEqual(self.report(rows, slot="12:30")["n"], 0)

    def test_report_no_move_when_halves_disagree(self):
        # first half: later wins; second half: earlier wins
        rows = self.live(12, side=lambda i: ((45, 300) if i % 2 else (-45, 100)) if i < 6
                         else ((45, 100) if i % 2 else (-45, 300)))
        r = self.report(rows)
        self.assertEqual((r["n"], r["holds"], r["propose"]), (12, False, None))

    def test_report_only_counts_since_the_last_move(self):
        rows = self.live(12, side=lambda i: (45, 300) if i % 2 else (-45, 100))
        q = postqueue.load(self.d)
        q["moves"].append({"at": "2026-11-20T00:00:00Z", "from": "19:00", "to": "19:30", "n": 10})
        postqueue.save(q, self.d)
        self.assertLess(self.report(rows)["n"], 12)

    def test_apply_move_reslots_future_entries_only(self):
        now = at(2026, 11, 24, 9, 0)
        q = postqueue.load(self.d)
        q["entries"] = [
            {"name": "past", "slot": "19:30", "slot_day": "2026-11-23", "slot_at": "2026-11-23T18:30:00Z",
             "youtube": {"state": "queued"}, "tiktok": {"state": "queued"}},
            {"name": "sent", "slot": "19:30", "slot_day": "2026-11-25", "slot_at": "2026-11-25T18:30:00Z",
             "youtube": {"state": "waiting_tap"}, "tiktok": {"state": "queued"}},
            {"name": "next", "slot": "19:30", "slot_day": "2026-11-24", "slot_at": "2026-11-24T18:40:00Z",
             "youtube": {"state": "queued"}, "tiktok": {"state": "queued"}},
            {"name": "noon", "slot": "12:30", "slot_day": "2026-11-25", "slot_at": "2026-11-25T11:30:00Z",
             "youtube": {"state": "queued"}, "tiktok": {"state": "queued"}}]
        postqueue.save(q, self.d)
        line = postqueue.apply_move("19:30", "20:00", self.d, now=now, rand=half)
        q = postqueue.load(self.d)
        self.assertEqual(q["slots"], ["12:30", "16:00", "20:00", "21:00"])
        self.assertEqual(q["moves"][-1]["from"], "19:30")
        self.assertEqual(q["moves"][-1]["to"], "20:00")
        e = {x["name"]: x for x in q["entries"]}
        self.assertEqual((e["next"]["slot"], e["next"]["slot_at"]), ("20:00", "2026-11-24T19:00:00Z"))
        self.assertEqual(e["past"]["slot_at"], "2026-11-23T18:30:00Z")
        self.assertEqual(e["sent"]["slot"], "19:30")
        self.assertEqual(e["noon"]["slot_at"], "2026-11-25T11:30:00Z")
        self.assertIn("19:30 -> 20:00", line)
        with self.assertRaises(ValueError):
            postqueue.apply_move("08:00", "08:30", self.d, now=now)

    def test_review_due_after_14_days(self):
        rows = self.live(12, side=lambda i: (45, 300) if i % 2 else (-45, 100))
        first = postqueue.load(self.d)["entries"][0]["added_at"]          # 2026-11-01T18:30:00Z
        self.assertTrue(first.startswith("2026-11-01"))
        self.assertFalse(postqueue.review_due(self.d, now=at(2026, 11, 10), rows=rows))
        self.assertTrue(postqueue.review_due(self.d, now=at(2026, 11, 16), rows=rows))
        postqueue.mark_reviewed(self.d, now=at(2026, 11, 16))
        self.assertFalse(postqueue.review_due(self.d, now=at(2026, 11, 20), rows=rows))
        self.assertFalse(postqueue.review_due(Path(self.tmp.name) / "empty", now=at(2026, 12, 30), rows=[]))

    def test_review_not_due_without_ten_posts(self):
        rows = self.live(6, side=lambda i: (45, 300) if i % 2 else (-45, 100))
        self.assertFalse(postqueue.review_due(self.d, now=at(2026, 12, 30), rows=rows))




class HeldBatch(QueueBase):
    """No winner system since 2026-11-27: Instagram's own graduation (SS_PERFORMANCE) decides whether a Trial Reel
    reaches the feed. A batch entry held without a slot (from before) only gets a normal slot."""
    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)

    def add(self, name, when=(2026, 11, 23, 6), **kw):
        e = postqueue.add(name, {"caption": "c", "game": "GTA V"}, self.d, now=at(*when), rand=half, **kw)
        (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        return e

    def entry(self, name):
        return next(e for e in postqueue.load(self.d)["entries"] if e["name"] == name)

    def held(self, name="a", **ig):
        """A batch entry from before 2026-11-27: no slot, YouTube/TikTok queued, its Trial Reel live 100 h ago."""
        self.add(name, batch=True)
        q = postqueue.load(self.d)
        e = postqueue._find(q, name)
        e["slot"] = e["slot_day"] = e["slot_at"] = None
        e["instagram"] = {"state": "live", "trial": True, "trial_ok": True, "id": "T1", "url": "u",
                          "uploaded_at": "2026-11-20T08:00:00Z", **ig}
        postqueue.save(q, self.d)

    def test_slot_held_gives_the_back_of_the_line(self):
        self.held()
        lines = postqueue.slot_held(self.d, now=at(2026, 11, 24, 8), rand=half)
        e = self.entry("a")
        self.assertEqual((e["slot_day"], e["slot"]), ("2026-11-24", "12:30"))
        self.assertEqual(lines, ["post: a slot 2026-11-24 12:30"])
        self.assertEqual(postqueue.slot_held(self.d, now=at(2026, 11, 24, 9), rand=half), [])   # not again

    def test_slot_held_never_judges_the_trial_reel(self):
        self.held()
        before = self.entry("a")["instagram"]
        postqueue.slot_held(self.d, now=at(2026, 11, 24, 8), rand=half)
        e = self.entry("a")
        self.assertEqual(e["instagram"], before)   # no trial_views, trial_winner, trial_shared
        self.assertNotIn("review", e)

    def test_slot_held_skips_an_entry_with_nothing_left(self):
        self.held()
        q = postqueue.load(self.d)
        postqueue._find(q, "a")["youtube"] = postqueue._find(q, "a")["tiktok"] = {"state": "live"}
        postqueue.save(q, self.d)
        self.assertEqual(postqueue.slot_held(self.d, now=at(2026, 11, 24, 8), rand=half), [])
        self.assertIsNone(self.entry("a")["slot_at"])

    def test_old_feed_post_field_is_never_sent(self):   # an instagram_feed left in old data: ignored
        self.add("a")
        q = postqueue.load(self.d)
        e = postqueue._find(q, "a")
        e["youtube"] = e["tiktok"] = {"state": "live"}
        e["instagram"] = {"state": "live", "trial": True, "trial_ok": True, "id": "T1"}
        e["instagram_feed"] = {"state": "queued"}
        postqueue.save(q, self.d)
        calls = []

        def up(p):
            return lambda path, e: calls.append((p, e["name"])) or {"id": "X"}
        postqueue.send_due(self.d, now=at(2026, 11, 25, 12), uploaders={p: up(p) for p in postqueue.PLATFORMS},
                           is_processor=lambda: True, root=self.root, lock_file=self.d / "post.lock")
        self.assertEqual(calls, [])

    def test_run_has_no_judging_step(self):
        self.held()
        import trials
        old, trials.run = trials.run, lambda data_dir=None: []
        try:
            lines = postqueue.run(self.d, is_processor=lambda: True)
        finally:
            trials.run = old
        self.assertIn("post: a slot", " ".join(lines))
        self.assertFalse(hasattr(postqueue, "judge_trials"))
        self.assertFalse(hasattr(postqueue, "approve_trial"))

    def test_slot_entry_clears_the_wait_text(self):
        self.add("a")
        q = postqueue.load(self.d)
        e = q["entries"][0]
        e["wait"] = postqueue.WAIT_BATCH
        postqueue.slot_entry(q, e, at(2026, 11, 24, 8)(), half)
        self.assertNotIn("wait", e)


class BrowserMode(QueueBase):
    """Browser mode: no TikTok/YouTube slot (Chrome schedules those), Instagram due by its own instagram_at."""
    POST = {"caption": "c", "game": "GTA V"}

    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)
        self.ups = Uploaders()

    def switch_on(self):
        q = postqueue.load(self.d)
        q["browser_posting"]["on"] = True
        postqueue.save(q, self.d)

    def add_due(self, name):
        e = postqueue.add(name, self.POST, self.d, now=at(2026, 11, 24, 6), rand=half)
        (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        return e

    def send(self, when):
        return postqueue.send_due(self.d, now=at(*when), uploaders=self.ups.table(), is_processor=lambda: True,
                                  root=self.root, lock_file=self.d / "post.lock")

    def test_defaults_off(self):
        q = postqueue.load(self.d)
        self.assertEqual(q["browser_posting"], {"on": False, "tiktok": "@wesleynederpel", "youtube": "Wesley Nederpel",
                                                 "after_go": "due"})
        self.assertEqual(q["slot_order"], ["12:30", "19:30", "16:00", "21:00"])
        self.assertEqual(q["streams"], {"days": ["wed", "sun"], "at": "20:00"})
        self.assertFalse(postqueue.browser_on(q))

    def test_add_in_browser_mode_has_no_slot_but_instagram_at(self):
        self.switch_on()
        e = postqueue.add("v1", self.POST, data_dir=self.d, now=at(2026, 11, 24, 6), rand=half)
        self.assertIsNone(e["slot_at"])
        self.assertIsNone(e["slot"])
        self.assertEqual(e["instagram_at"], "2026-11-24T11:30:00Z")   # 12:30 Dutch, no jitter

    def test_browser_entries_take_different_instagram_slots(self):
        self.switch_on()
        a = postqueue.add("a", self.POST, self.d, now=at(2026, 11, 24, 6), rand=half)
        b = postqueue.add("b", self.POST, self.d, now=at(2026, 11, 24, 6), rand=half)
        self.assertNotEqual(a["instagram_at"], b["instagram_at"])

    def test_add_with_browser_mode_off_is_unchanged(self):
        e = postqueue.add("v1", self.POST, self.d, now=at(2026, 11, 24, 6), rand=half)
        self.assertEqual((e["slot"], e["slot_at"]), ("12:30", "2026-11-24T11:30:00Z"))
        self.assertNotIn("instagram_at", e)

    def test_send_due_never_uploads_tiktok_or_youtube_in_browser_mode(self):
        self.switch_on()
        self.add_due("v1")
        self.send((2026, 11, 24, 12))
        self.assertEqual([c[0] for c in self.ups.calls], ["instagram-trial"])
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual((e["tiktok"]["state"], e["youtube"]["state"]), ("queued", "queued"))
        self.assertEqual(e["instagram"]["state"], "live")

    def test_instagram_waits_for_its_own_due_time(self):
        self.switch_on()
        self.add_due("v1")
        self.send((2026, 11, 24, 11, 0))   # before 11:30
        self.assertEqual(self.ups.calls, [])

    def test_browser_mode_off_still_sends_all_three(self):
        self.add_due("v1")
        self.send((2026, 11, 24, 12))
        self.assertEqual(sorted(c[0] for c in self.ups.calls), ["instagram-trial", "tiktok", "youtube"])

    def test_post_now_sends_instagram_in_browser_mode(self):
        self.switch_on()
        (self.root / "output" / "v.mp4").write_bytes(b"video")
        notes = self.d / "notes"
        notes.mkdir()
        (notes / "v.md").write_text('---\nhook: "x"\nstatus: approved\npost_caption: "Eigen tekst"\n'
                                    'game: "GTA V"\n---\n', encoding="utf-8")
        now = at(2026, 11, 24, 8)   # 09:00 Dutch, before instagram_at (12:30 Dutch)
        lines = postqueue.post_now("v", data_dir=self.d, now=now, uploaders=self.ups.table(),
                                   root=self.root, notes_dir=notes, lock_file=self.d / "post.lock")
        self.assertEqual([c[0] for c in self.ups.calls], ["instagram-trial"], lines)
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual(e["instagram_at"], postqueue.iso(postqueue._ts_dt(now())))
        self.assertEqual((e["tiktok"]["state"], e["youtube"]["state"]), ("queued", "queued"))

    def test_slot_held_gives_no_normal_slot_in_browser_mode(self):
        self.switch_on()
        e = self.add_due("v1")
        self.assertIsNone(e["slot_at"])
        e["batch"] = True
        q = postqueue.load(self.d)
        q["entries"][0]["batch"] = True
        postqueue.save(q, self.d)
        self.assertEqual(postqueue.slot_held(self.d, now=at(2026, 11, 24, 7), rand=half), [])
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual((e["slot"], e["slot_day"], e["slot_at"]), (None, None, None))
        self.assertTrue(e["instagram_at"])

    def test_slot_entry_gives_no_normal_slot_in_browser_mode(self):
        self.switch_on()
        self.add_due("v1")
        q = postqueue.load(self.d)
        e = q["entries"][0]
        postqueue.slot_entry(q, e, at(2026, 11, 24, 7)(), half)
        self.assertEqual((e["slot"], e["slot_day"], e["slot_at"]), (None, None, None))

    def test_reslot_waiting_instagram_keeps_the_day_list_slot_in_browser_mode(self):
        self.switch_on()
        self.add_due("v1")
        q = postqueue.load(self.d)
        e = q["entries"][0]
        e.update(slot="12:30", slot_day="2026-11-24", slot_at="2026-11-24T11:30:00Z", instagram_at="2026-11-24T11:30:00Z")
        e["tiktok"] = e["youtube"] = {"state": "scheduled", "at": "2026-11-24T11:30:00Z", "id": None}
        names = postqueue.reslot_waiting_instagram(q, at(2026, 11, 24, 13)(), half)
        self.assertEqual(names, ["v1"])
        self.assertEqual((e["slot"], e["slot_day"], e["slot_at"]), ("12:30", "2026-11-24", "2026-11-24T11:30:00Z"))
        self.assertGreater(postqueue.parse(e["instagram_at"]), postqueue.parse("2026-11-24T13:00:00Z"))


def _ts(*a):
    return calendar.timegm(utc(*a).timetuple())


# December 2026: Dutch time is UTC+1; 2026-12-03 is a Thursday, 12-05 Saturday, 12-06 Sunday
THU_0900 = _ts(2026, 12, 3, 8)
SAT_0900 = _ts(2026, 12, 5, 8)
SAT_0930 = _ts(2026, 12, 5, 8, 30)
SAT_1210 = _ts(2026, 12, 5, 11, 10)
SUN_0900 = _ts(2026, 12, 6, 8)
SUN_1900 = _ts(2026, 12, 6, 18)
SUN_2030 = _ts(2026, 12, 6, 19, 30)


class DayList(QueueBase):
    """Browser mode: how many clips a day until the next stream, and the morning list (`today`)."""
    POST = {"caption": "c", "game": "GTA V"}

    def setUp(self):
        super().setUp()
        q = postqueue.load(self.d)
        q["browser_posting"]["on"] = True
        postqueue.save(q, self.d)

    def q(self):
        return postqueue.load(self.d)

    def add_unposted(self, n, flagged=()):
        for i in range(n):
            postqueue.add(f"v{i}", self.POST, self.d, now=at(2026, 11, 20, 6, i), rand=half)
        q = self.q()
        for e in q["entries"]:
            e["check_caption"] = e["name"] in flagged
        postqueue.save(q, self.d)

    def test_per_day_thursday_seven_unposted(self):        # Thu 2026-12-03 09:00 Dutch, next stream Sun 12-06
        self.add_unposted(7)
        self.assertEqual(postqueue.per_day(self.q(), THU_0900),
                         {"n": 2, "unposted": 7, "days_left": 4, "stream": "2026-12-06"})

    def test_per_day_cap_four(self):
        self.add_unposted(20)
        self.assertEqual(postqueue.per_day(self.q(), SAT_0900)["n"], 4)

    def test_stream_day_before_and_after_20(self):
        self.assertEqual(postqueue.next_stream(self.q(), SUN_1900).isoformat(), "2026-12-06")
        self.assertEqual(postqueue.next_stream(self.q(), SUN_2030).isoformat(), "2026-12-09")

    def test_plan_day_fills_in_slot_order_oldest_first(self):
        self.add_unposted(5)                                  # Saturday: 2 days to Sunday, 3 a day; v0 oldest
        d = postqueue.plan_day(self.d, now=lambda: SAT_0900, rand=lambda: 0.5)
        self.assertEqual([(c["name"], c["slot"]) for c in d["clips"]], [("v0", "12:30"), ("v1", "19:30"), ("v2", "16:00")])

    def test_plan_day_skips_slots_under_30_min(self):         # 12:10: 12:30 is too close
        self.add_unposted(1)
        self.assertEqual(postqueue.plan_day(self.d, now=lambda: SAT_1210)["clips"][0]["slot"], "19:30")

    def test_day_list_and_tiktok_live_match_use_the_tiktok_caption(self):
        post = dict(self.POST, captions={"tiktok": "Alleen TikTok"})
        postqueue.add("v0", post, self.d, now=at(2026, 11, 20, 6), rand=half)
        d = postqueue.plan_day(self.d, now=lambda: SAT_0900)
        self.assertTrue(d["clips"][0]["caption"].startswith("Alleen TikTok"))
        e = self.q()["entries"][0]
        st = {"state": "scheduled", "at": "2026-12-05T11:30:00Z"}
        row = {"platform": "tiktok", "post_id": "T1", "posted_at": "2026-12-05T11:31:00Z",
               "caption": "Alleen TikTok #wesleynederpel #gtav"}
        self.assertIs(postqueue._find_tiktok_row(e, st, [row], set()), row)

    def test_flagged_caption_left_out_and_not_counted(self):
        self.add_unposted(2, flagged={"v1"})
        d = postqueue.plan_day(self.d, now=lambda: SAT_0900)
        self.assertEqual(d["left_out"], [{"name": "v1", "reason": "caption flagged"}])
        self.assertEqual(postqueue.per_day(self.q(), SAT_0900)["unposted"], 1)

    def test_second_run_same_day_same_list(self):
        self.add_unposted(3)
        a = postqueue.plan_day(self.d, now=lambda: SAT_0900, rand=lambda: 0.1)
        b = postqueue.plan_day(self.d, now=lambda: SAT_0930, rand=lambda: 0.9)
        self.assertEqual(a["clips"], b["clips"])

    def test_unanswered_day_releases_slots_next_day(self):
        self.add_unposted(1)
        postqueue.plan_day(self.d, now=lambda: SAT_0900)
        d = postqueue.plan_day(self.d, now=lambda: SUN_0900)
        self.assertEqual(d["date"], "2026-12-06")
        self.assertTrue(d["clips"][0]["slot_at"].startswith("2026-12-06"))

    def test_day_record_and_why(self):
        self.add_unposted(7)
        d = postqueue.plan_day(self.d, now=lambda: THU_0900)
        self.assertEqual(d["why"], "7 unposted, 4 days to Sunday: 2 a day")
        self.assertEqual(self.q()["day"], {"date": "2026-12-03", "names": ["v0", "v1"], "approved": [],
                                           "n": 2, "why": d["why"]})
        self.assertEqual(d["clips"][0]["platforms"], ["tiktok", "youtube"])


SAT_0905 = _ts(2026, 12, 5, 8, 5)
SAT_1500 = _ts(2026, 12, 5, 14)          # 15:00 Dutch
SAT_2130 = _ts(2026, 12, 5, 20, 30)      # 21:30 Dutch: every slot of the day is gone
SUN_0010 = _ts(2026, 12, 5, 23, 10)      # 00:10 Dutch on Sunday 2026-12-06


class DayCommands(QueueBase):
    """Browser mode: the user's yes (approve-day), what Chrome did (scheduled / posted / failed / due), the upload file."""
    POST = {"caption": "c", "game": "GTA V"}

    def setUp(self):
        super().setUp()
        q = postqueue.load(self.d)
        q["browser_posting"]["on"] = True
        postqueue.save(q, self.d)
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)

    def q(self):
        return postqueue.load(self.d)

    def entry(self, name):
        return postqueue._find(self.q(), name)

    def slot_at(self, name):
        return self.entry(name)["slot_at"]

    def list_day(self, names):   # twice as many unposted clips as listed ones: N a day = len(names) on a Saturday
        for i in range(2 * len(names)):
            postqueue.add(f"v{i}", self.POST, self.d, now=at(2026, 11, 20, 6, i), rand=half)
        got = postqueue.plan_day(self.d, now=lambda: SAT_0900, rand=half)
        self.assertEqual([c["name"] for c in got["clips"]], names)

    def approved(self, *names):
        self.list_day(list(names))
        return postqueue.approve_day("2026-12-05", list(names), self.d, now=lambda: SAT_0905, rand=half)

    def test_approve_only_listed_names(self):
        self.list_day(["v0", "v1"])
        with self.assertRaisesRegex(ValueError, "v9 is not on the list of 2026-12-05"):
            postqueue.approve_day("2026-12-05", ["v0", "v9"], self.d, now=lambda: SAT_0905)
        self.assertEqual(self.q()["day"]["approved"], [])

    def test_approve_keeps_slots_and_stores_names(self):
        got = self.approved("v0", "v1")
        self.assertEqual([(g["name"], g["slot"], g["slot_at"]) for g in got],
                         [("v0", "12:30", self.slot_at("v0")), ("v1", "19:30", self.slot_at("v1"))])
        self.assertEqual(self.q()["day"]["approved"], ["v0", "v1"])

    def test_late_yes_moves_to_next_free_slot(self):       # listed 12:30 + 19:30, yes at 15:00
        self.list_day(["v0", "v1"])
        got = postqueue.approve_day("2026-12-05", ["v0", "v1"], self.d, now=lambda: SAT_1500, rand=half)
        self.assertEqual([(g["name"], g["slot"]) for g in got], [("v0", "16:00"), ("v1", "19:30")])
        self.assertEqual(self.entry("v0")["slot"], "16:00")
        self.assertEqual(self.entry("v0")["slot_at"], "2026-12-05T15:00:00Z")

    def test_late_yes_without_free_slot_is_carried_to_tomorrow(self):
        self.list_day(["v0", "v1"])
        got = postqueue.approve_day("2026-12-05", ["v0", "v1"], self.d, now=lambda: SAT_2130, rand=half)
        self.assertEqual([(g["name"], g["slot"], g["slot_at"]) for g in got], [("v0", None, None), ("v1", None, None)])
        day = self.q()["day"]
        self.assertEqual(day["carry"], ["v0", "v1"])
        self.assertEqual(day["approved"], [])
        self.assertIsNone(self.entry("v0")["slot_at"])

    def test_carried_names_come_first_and_are_approved_next_day(self):
        self.list_day(["v0", "v1"])                                # 4 unposted: v0 v1 listed, v2 v3 not
        postqueue.approve_day("2026-12-05", ["v1"], self.d, now=lambda: SAT_2130, rand=half)
        self.assertEqual(self.q()["day"]["carry"], ["v1"])
        d = postqueue.plan_day(self.d, now=lambda: SUN_0900, rand=half)   # Sunday: stream day, 1 day left
        self.assertEqual(d["clips"][0]["name"], "v1")             # v0 is older but v1 was carried
        self.assertEqual(d["clips"][0]["slot"], "12:30")
        day = self.q()["day"]
        self.assertEqual(day["date"], "2026-12-06")
        self.assertEqual(day["approved"], ["v1"])
        self.assertNotIn("carry", day)
        postqueue.mark_scheduled("v1", "tiktok", self.slot_at("v1"), data_dir=self.d)

    def test_yes_for_a_past_day_refused(self):
        self.list_day(["v0"])
        with self.assertRaisesRegex(ValueError, "is over"):
            postqueue.approve_day("2026-12-05", ["v0"], self.d, now=lambda: SUN_0010)

    def test_scheduled_requires_approval_and_matching_time(self):
        self.list_day(["v0"])
        with self.assertRaisesRegex(ValueError, "not approved"):
            postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        postqueue.approve_day("2026-12-05", ["v0"], self.d, now=lambda: SAT_0905)
        with self.assertRaisesRegex(ValueError, "slot"):
            postqueue.mark_scheduled("v0", "tiktok", "2026-12-05T20:00:00Z", data_dir=self.d)
        postqueue.mark_scheduled("v0", "youtube", self.slot_at("v0"), post_id="yt1", data_dir=self.d)
        self.assertEqual(self.entry("v0")["youtube"], {"state": "scheduled", "at": self.slot_at("v0"), "id": "yt1"})

    def test_scheduled_accepts_a_minute_off(self):
        self.approved("v0")
        postqueue.mark_scheduled("v0", "tiktok", "2026-12-05T11:30:50Z", data_dir=self.d)   # slot 11:30:00 + 50 s
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")

    def test_scheduled_only_tiktok_or_youtube(self):
        self.approved("v0")
        with self.assertRaises(ValueError):
            postqueue.mark_scheduled("v0", "instagram", self.slot_at("v0"), data_dir=self.d)

    def test_browser_failed_sets_failed_with_reason(self):
        self.approved("v0")
        postqueue.browser_failed("v0", "tiktok", "not logged in", data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"], {"state": "failed", "error": "not logged in"})

    def test_browser_due_keeps_slot_and_needs_approval(self):
        self.list_day(["v0"])
        with self.assertRaisesRegex(ValueError, "not approved"):
            postqueue.browser_due("v0", "youtube", "the studio refused the time", data_dir=self.d)
        postqueue.approve_day("2026-12-05", ["v0"], self.d, now=lambda: SAT_0905)
        at_ = self.slot_at("v0")
        postqueue.browser_due("v0", "youtube", "the studio refused the time", data_dir=self.d)
        self.assertEqual(self.entry("v0")["youtube"], {"state": "browser_due", "reason": "the studio refused the time"})
        self.assertEqual(self.slot_at("v0"), at_)

    def test_posted_youtube_is_live_and_linked(self):
        self.approved("v0")
        postqueue.mark_posted("v0", "youtube", "https://youtube.com/shorts/abc123", post_id="abc123", data_dir=self.d,
                              now=lambda: SAT_1500)
        self.assertEqual(self.entry("v0")["youtube"], {"state": "live", "url": "https://youtube.com/shorts/abc123",
                                                       "id": "abc123", "live_at": "2026-12-05T14:00:00Z"})
        self.assertEqual(statsstore.load_links(self.d)["v0"]["youtube"]["id"], "abc123")

    def test_posted_tiktok_needs_an_id(self):
        self.approved("v0")
        with self.assertRaisesRegex(ValueError, "id"):
            postqueue.mark_posted("v0", "tiktok", "https://tiktok.com/@x/video/1", data_dir=self.d)
        postqueue.mark_posted("v0", "tiktok", "https://tiktok.com/@x/video/1", post_id="1", data_dir=self.d)
        self.assertEqual(statsstore.load_links(self.d)["v0"]["tiktok"]["id"], "1")

    def test_posted_refuses_a_name_not_approved(self):
        self.list_day(["v0"])                                  # v0 listed, not approved; v1 not even listed
        for name in ("v0", "v1"):
            with self.assertRaisesRegex(ValueError, "not approved"):
                postqueue.mark_posted(name, "youtube", "https://youtube.com/shorts/abc123", post_id="abc123",
                                      data_dir=self.d)
        self.assertEqual(self.entry("v0")["youtube"], {"state": "queued"})

    def test_posted_accepts_scheduled_part_after_the_day_was_replaced(self):
        self.approved("v0")
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        postqueue.browser_due("v0", "youtube", "the studio refused the time", data_dir=self.d)
        postqueue.plan_day(self.d, now=lambda: SUN_0900, rand=half)          # a new day record: v0 no longer approved
        self.assertNotIn("v0", self.q()["day"]["approved"])
        postqueue.mark_posted("v0", "tiktok", "u", post_id="7", data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")
        with self.assertRaisesRegex(ValueError, "not approved"):        # its missed due part waits for a new yes
            postqueue.mark_posted("v0", "youtube", "https://youtube.com/shorts/abc123", data_dir=self.d)

    def test_posted_links_before_it_writes_live(self):
        self.approved("v0")
        real = statsstore.link
        statsstore.link = lambda *a, **k: (_ for _ in ()).throw(OSError("posts.json is locked"))
        try:
            with self.assertRaises(OSError):
                postqueue.mark_posted("v0", "youtube", "u", post_id="abc123", data_dir=self.d)
        finally:
            statsstore.link = real
        self.assertEqual(self.entry("v0")["youtube"], {"state": "browser_due", "reason": "publish at the slot"})

    def test_second_yes_does_not_move_a_clip_chrome_already_scheduled(self):
        self.approved("v0", "v1")
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        before = self.entry("v0")["slot_at"]
        got = postqueue.approve_day("2026-12-05", ["v0", "v1"], self.d, now=lambda: SAT_1500, rand=half)
        self.assertEqual(self.entry("v0")["slot_at"], before)
        self.assertEqual(self.entry("v0")["tiktok"]["at"], before)
        self.assertEqual([(g["name"], g["slot_at"]) for g in got][0], ("v0", before))
        self.assertTrue(self.q()["day"]["answered"])   # the CLI accepts a second yes; the dashboard refuses it

    def test_approve_marks_the_day_answered(self):
        self.list_day(["v0", "v1"])
        self.assertNotIn("answered", self.q()["day"])
        postqueue.approve_day("2026-12-05", [], self.d, now=lambda: SAT_0905, rand=half)
        self.assertTrue(self.q()["day"]["answered"])

    def test_cli(self):
        self.list_day(["v0"])
        self.assertEqual(postqueue.main_browser(["approve-day", "2026-12-05", "v0"], self.d, now=lambda: SAT_0905), 0)
        at_ = self.slot_at("v0")
        self.assertEqual(postqueue.main_browser(["scheduled", "v0", "youtube", "--at", at_, "--id", "yt9"], self.d), 0)
        self.assertEqual(self.entry("v0")["youtube"]["id"], "yt9")
        self.assertEqual(postqueue.main_browser(["browser-due", "v0", "tiktok", "too close"], self.d), 0)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "browser_due")
        self.assertEqual(postqueue.main_browser(["posted", "v0", "tiktok", "--url", "u", "--id", "7"], self.d), 0)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")
        self.assertEqual(postqueue.main_browser(["browser-failed", "v0", "tiktok", "oops"], self.d), 1)   # live
        self.assertEqual(postqueue.main_browser(["browser-failed", "v0", "youtube", "oops"], self.d), 0)
        self.assertEqual(self.entry("v0")["youtube"]["error"], "oops")
        self.assertEqual(postqueue.main_browser(["scheduled", "v9", "tiktok", "--at", at_], self.d), 1)
        self.assertIsNone(postqueue.main_browser(["run"], self.d))

    def test_approve_day_marks_due_by_default(self):
        self.approved("v0", "v1")
        for n in ("v0", "v1"):
            e = self.entry(n)
            for p in ("tiktok", "youtube"):
                self.assertEqual(e[p], {"state": "browser_due", "reason": "publish at the slot"})
        at_ = postqueue.parse(self.slot_at("v0"))
        self.assertEqual(postqueue.browser_due_now(self.d, now=lambda: at_.timestamp() - 60), [])
        got = postqueue.browser_due_now(self.d, now=lambda: at_.timestamp() + 60)
        self.assertIn(("v0", "tiktok"), got)
        self.assertIn(("v0", "youtube"), got)

    def test_approve_day_keeps_slot_when_marking_due(self):
        self.list_day(["v0"])
        before = self.slot_at("v0")
        postqueue.approve_day("2026-12-05", ["v0"], self.d, now=lambda: SAT_0905, rand=half)
        self.assertEqual(self.slot_at("v0"), before)

    def test_approve_day_schedule_mode_leaves_queued(self):
        q = self.q()
        q["browser_posting"]["after_go"] = "schedule"
        postqueue.save(q, self.d)
        self.approved("v0")
        self.assertEqual(self.entry("v0")["tiktok"], {"state": "queued"})
        self.assertEqual(self.entry("v0")["youtube"], {"state": "queued"})

    def test_approve_day_carried_clip_not_due(self):
        self.list_day(["v0", "v1"])
        postqueue.approve_day("2026-12-05", ["v0", "v1"], self.d, now=lambda: SAT_2130, rand=half)
        self.assertEqual(self.entry("v0")["tiktok"], {"state": "queued"})
        self.assertEqual(self.entry("v0")["youtube"], {"state": "queued"})

    def test_small_copy_under_limit_returns_source(self):
        src = self.root / "output" / "small.mp4"
        src.write_bytes(b"x" * 100)
        self.assertEqual(postqueue.small_copy(src), src)

    def test_browser_file_uses_small_copy(self):
        import common
        (self.root / "output" / "big.mp4").write_bytes(b"x" * 1000)
        calls = []
        real = postqueue.small_copy
        postqueue.small_copy = lambda src, limit=9_500_000, temp=None: calls.append((src, limit, temp)) or Path("copy.mp4")
        try:
            got = postqueue.browser_file("big", root=self.root, limit=500, temp=self.d / "tmp")
        finally:
            postqueue.small_copy = real
        self.assertEqual(got, Path("copy.mp4"))
        self.assertEqual(calls, [(self.root / "output" / "big.mp4", 500, self.d / "tmp")])
        calls.clear()
        postqueue.small_copy = lambda src, limit=9_500_000, temp=None: calls.append((src, limit, temp)) or Path("c.mp4")
        try:
            postqueue.browser_file("big", root=self.root)
        finally:
            postqueue.small_copy = real
        self.assertEqual(calls[0][2], common.TEMP / "browser")

    def test_browser_file_small_is_the_output_itself(self):
        (self.root / "output" / "small.mp4").write_bytes(b"x" * 100)
        self.assertEqual(postqueue.browser_file("small", root=self.root), self.root / "output" / "small.mp4")

    def test_browser_file_big_is_reencoded_under_the_limit(self):
        import subprocess
        import common
        src = self.root / "output" / "big.mp4"
        subprocess.run([common.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=30:duration=3",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:v", "libx264", "-b:v", "2M",
                        "-c:a", "aac", "-b:a", "16k", "-shortest", str(src)], check=True)
        self.assertGreater(src.stat().st_size, 50_000)
        got = postqueue.browser_file("big", root=self.root, limit=50_000, temp=self.d / "tmp")
        self.assertEqual(got, self.d / "tmp" / "big.mp4")
        self.assertTrue(got.exists())
        self.assertLessEqual(got.stat().st_size, 50_000)
        mtime = got.stat().st_mtime_ns
        self.assertEqual(postqueue.browser_file("big", root=self.root, limit=50_000, temp=self.d / "tmp"), got)
        self.assertEqual(got.stat().st_mtime_ns, mtime)          # reused, not encoded again

    def test_browser_file_interrupted_encode_leaves_no_cached_file(self):
        import common
        (self.root / "output" / "big.mp4").write_bytes(b"x" * 1000)

        def broken_run(cmd, **kw):
            Path(cmd[-1]).write_bytes(b"half")   # ffmpeg wrote part of the file, then died
            raise RuntimeError("ffmpeg stopped")
        real_probe, real_run = common.probe, common.run
        common.probe, common.run = (lambda p: {"has_audio": False, "duration": 3}), broken_run
        try:
            with self.assertRaises(RuntimeError):
                postqueue.browser_file("big", root=self.root, limit=500, temp=self.d / "tmp")
        finally:
            common.probe, common.run = real_probe, real_run
        self.assertFalse((self.d / "tmp" / "big.mp4").exists())

    def test_scheduled_refuses_a_part_already_scheduled_or_live(self):
        self.approved("v0")
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        with self.assertRaisesRegex(ValueError, "tiktok of v0 is already scheduled"):
            postqueue.browser_due("v0", "tiktok", "too close", data_dir=self.d)
        with self.assertRaisesRegex(ValueError, "tiktok of v0 is already scheduled"):
            postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        postqueue.mark_posted("v0", "youtube", "https://youtube.com/shorts/abc123", data_dir=self.d)
        with self.assertRaisesRegex(ValueError, "youtube of v0 is already live"):
            postqueue.mark_scheduled("v0", "youtube", self.slot_at("v0"), post_id="abc123", data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")
        self.assertEqual(self.entry("v0")["youtube"]["state"], "live")

    def test_browser_failed_refuses_a_live_part(self):
        self.approved("v0")
        postqueue.mark_posted("v0", "youtube", "https://youtube.com/shorts/abc123", data_dir=self.d)
        with self.assertRaisesRegex(ValueError, "youtube of v0 is already live"):
            postqueue.browser_failed("v0", "youtube", "upload stuck", data_dir=self.d)
        self.assertEqual(self.entry("v0")["youtube"]["state"], "live")
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        postqueue.browser_failed("v0", "tiktok", "schedule vanished", data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "failed")

    def test_browser_due_part_can_still_be_scheduled_and_scheduled_posted(self):
        self.approved("v0")
        postqueue.browser_due("v0", "tiktok", "too close", data_dir=self.d)
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")
        postqueue.mark_posted("v0", "tiktok", "u", post_id="7", data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")

    def test_scheduled_tiktok_keeps_the_caption_start(self):
        self.approved("v0")
        postqueue.mark_scheduled("v0", "tiktok", self.slot_at("v0"), data_dir=self.d)
        self.assertEqual(self.entry("v0")["tiktok"]["caption40"], postqueue._norm(self.entry("v0")["caption"])[:40])

    def test_scheduled_youtube_needs_an_id(self):
        self.approved("v0")
        with self.assertRaisesRegex(ValueError, "id"):
            postqueue.mark_scheduled("v0", "youtube", self.slot_at("v0"), data_dir=self.d)
        self.assertEqual(self.entry("v0")["youtube"], {"state": "browser_due", "reason": "publish at the slot"})
        self.assertEqual(postqueue.main_browser(["scheduled", "v0", "youtube", "--at", self.slot_at("v0")], self.d), 1)

    def test_missed_browser_due_goes_back_on_the_next_days_list(self):
        self.approved("v0")
        for p in ("tiktok", "youtube"):
            postqueue.browser_due("v0", p, "the studio refused the time", data_dir=self.d)
        self.assertEqual(postqueue.per_day(self.q(), SUN_0900)["unposted"], 2)   # v0 counts again next morning
        d = postqueue.plan_day(self.d, now=lambda: SUN_0900, rand=half)
        self.assertEqual(self.entry("v0")["tiktok"], {"state": "queued"})
        self.assertEqual(self.entry("v0")["youtube"], {"state": "queued"})
        self.assertIn("v0", [c["name"] for c in d["clips"]])
        self.assertTrue(self.slot_at("v0").startswith("2026-12-06"))
        self.assertNotIn("v0", self.q()["day"]["approved"])

    def test_today_and_approve_refused_when_browser_posting_is_off(self):
        self.list_day(["v0"])
        q = self.q()
        q["browser_posting"]["on"] = False
        postqueue.save(q, self.d)
        with self.assertRaisesRegex(ValueError, "browser posting is off"):
            postqueue.plan_day(self.d, now=lambda: SAT_0900)
        with self.assertRaisesRegex(ValueError, "browser posting is off"):
            postqueue.approve_day("2026-12-05", ["v0"], self.d, now=lambda: SAT_0905)
        self.assertEqual(postqueue.today_cli(self.d, now=lambda: SAT_0900), 1)


class ScheduledLive(QueueBase):
    """Browser mode: check_live notices a scheduled post going live (or not), browser_due_now lists the fallback ones.
    December 2026: Dutch time is UTC+1, so T (the slot) is 12:30 Dutch."""
    T = _ts(2026, 12, 5, 11, 30)
    T_PLUS_1M = T + 60
    T_PLUS_2MIN = T + 120
    T_PLUS_1H = T + 3600
    T_PLUS_3H_1M = T + 3 * 3600 + 60
    NIGHT_2330 = _ts(2026, 12, 5, 22, 30)

    def setUp(self):
        super().setUp()
        postqueue.add("v0", {"caption": "Wat een clutch moment in GTA", "game": "GTA V"}, self.d,
                      now=at(2026, 11, 20, 6), rand=half)
        q = postqueue.load(self.d)
        q["browser_posting"]["on"] = True
        postqueue.save(q, self.d)

    @staticmethod
    def stamp(ts):
        return postqueue.iso(postqueue._ts_dt(ts))

    def entry(self, name):
        return postqueue._find(postqueue.load(self.d), name)

    def caption(self, name):
        return self.entry(name)["caption"]

    def _set(self, name, platform, part, **entry_fields):
        q = postqueue.load(self.d)
        e = postqueue._find(q, name)
        e[platform] = part
        e.update(entry_fields)
        postqueue.save(q, self.d)

    def scheduled(self, name, platform, at, post_id=None):
        self._set(name, platform, {"state": "scheduled", "at": self.stamp(at), "id": post_id})

    def browser_due(self, name, platform, slot_at):
        self._set(name, platform, {"state": "browser_due", "reason": "the studio refused the time"},
                  slot_at=self.stamp(slot_at))

    def test_scheduled_youtube_goes_live_when_seen(self):
        self.scheduled("v0", "youtube", at=self.T, post_id="yt1")
        rows = [{"platform": "youtube", "post_id": "yt1", "fetched_at": "2026-12-05T12:00:00Z"}]
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=rows, tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["youtube"]["state"], "live")
        self.assertEqual(statsstore.load_links(self.d)["v0"]["youtube"]["id"], "yt1")

    def test_scheduled_tiktok_found_by_time_and_caption(self):
        self.scheduled("v0", "tiktok", at=self.T)
        rows = [{"platform": "tiktok", "post_id": "tt9", "posted_at": self.stamp(self.T_PLUS_2MIN),
                 "caption": self.caption("v0").upper(), "url": "u", "fetched_at": self.stamp(self.T_PLUS_1H)}]
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=rows, tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")
        self.assertEqual(statsstore.load_links(self.d)["v0"]["tiktok"]["id"], "tt9")

    def test_scheduled_tiktok_with_another_caption_or_time_is_not_a_match(self):
        self.scheduled("v0", "tiktok", at=self.T)
        rows = [{"platform": "tiktok", "post_id": "a", "posted_at": self.stamp(self.T_PLUS_2MIN),
                 "caption": "iets heel anders", "url": "u", "fetched_at": self.stamp(self.T_PLUS_1H)},
                {"platform": "tiktok", "post_id": "b", "posted_at": self.stamp(self.T + 3600),
                 "caption": self.caption("v0"), "url": "u", "fetched_at": self.stamp(self.T_PLUS_1H)}]
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=rows, tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")

    def test_scheduled_tiktok_already_linked_row_is_skipped(self):
        statsstore.link("other", "tiktok", "tt9", "u", self.d)
        self.scheduled("v0", "tiktok", at=self.T)
        rows = [{"platform": "tiktok", "post_id": "tt9", "posted_at": self.stamp(self.T_PLUS_2MIN),
                 "caption": self.caption("v0"), "url": "u", "fetched_at": self.stamp(self.T_PLUS_1H)}]
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=rows, tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")

    def test_not_live_after_three_hours_fails(self):
        self.scheduled("v0", "tiktok", at=self.T)
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_3H_1M, rows=[], tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["error"], "scheduled for 12:30, not live by 15:30")

    def test_not_live_yet_stays_scheduled(self):
        self.scheduled("v0", "tiktok", at=self.T)
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=[], tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")

    def test_browser_due_listed_after_slot_not_at_night(self):
        self.browser_due("v0", "tiktok", slot_at=self.T)
        self.assertEqual(postqueue.browser_due_now(self.d, now=lambda: self.T_PLUS_1M), [("v0", "tiktok")])
        self.assertEqual(postqueue.browser_due_now(self.d, now=lambda: self.NIGHT_2330), [])

    def test_browser_due_not_listed_before_slot(self):
        self.browser_due("v0", "youtube", slot_at=self.T)
        self.assertEqual(postqueue.browser_due_now(self.d, now=lambda: self.T - 60), [])

    def _tt_row(self, pid="tt9"):
        return {"platform": "tiktok", "post_id": pid, "posted_at": self.stamp(self.T_PLUS_2MIN),
                "caption": self.caption("v0"), "url": "u", "fetched_at": self.stamp(self.T_PLUS_1H)}

    def test_scheduled_tiktok_already_linked_to_this_entry_is_live(self):   # the hourly auto-link came first
        statsstore.link("v0", "tiktok", "tt9", "u", self.d, auto=True)
        self.scheduled("v0", "tiktok", at=self.T)
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_3H_1M, rows=[self._tt_row()], tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")

    def test_scheduled_tiktok_by_id_not_stolen_from_another_video(self):
        statsstore.link("other", "tiktok", "tt9", "u", self.d)
        self.scheduled("v0", "tiktok", at=self.T, post_id="tt9")
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=[self._tt_row()], tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")
        self.assertEqual(statsstore.load_links(self.d)["other"]["tiktok"]["id"], "tt9")

    def test_scheduled_tiktok_by_id_linked_to_this_entry_is_live(self):
        statsstore.link("v0", "tiktok", "tt9", "u", self.d, auto=True)
        self.scheduled("v0", "tiktok", at=self.T, post_id="tt9")
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=[self._tt_row()], tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")

    def test_scheduled_tiktok_matched_by_the_caption_it_was_scheduled_with(self):
        old = self.caption("v0")
        self._set("v0", "tiktok", {"state": "scheduled", "at": self.stamp(self.T), "id": None,
                                   "caption40": postqueue._norm(old)[:40]}, caption="Een heel andere tekst nu")
        rows = [dict(self._tt_row(), caption=old)]
        postqueue.check_live(self.d, now=lambda: self.T_PLUS_1H, rows=rows, tiktok_status=lambda pid: None)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "live")

    def test_browser_due_from_an_earlier_day_is_not_listed(self):
        self.browser_due("v0", "tiktok", slot_at=self.T)
        next_morning = _ts(2026, 12, 6, 9)
        self.assertEqual(postqueue.browser_due_now(self.d, now=lambda: next_morning), [])


class FakeUps(dict):
    """Uploader table that records each call by platform key."""
    def __init__(self):
        super().__init__()
        self.calls = {}
        for p in ("youtube", "tiktok", "instagram", "instagram-trial"):
            self[p] = self._make(p)

    def _make(self, p):
        def up(path, e):
            self.calls.setdefault(p, []).append(e["name"])
            return {"id": "X1", "url": "u", "publish_id": "P1", "trial_ok": True}
        return up


class BrowserSwitch(QueueBase):
    """set_browser: switching browser posting on and off keeps sent parts and moves the rest safely."""
    NOW = calendar.timegm(utc(2026, 11, 24, 6).timetuple())
    FUTURE = "2026-11-25T11:30:00Z"
    PAST = "2026-11-23T11:30:00Z"
    POST = {"caption": "c", "game": "GTA V"}

    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)
        self.lock = self.d / "post.lock"
        self.ups = FakeUps()

    def switch_on(self):
        q = postqueue.load(self.d)
        q["browser_posting"]["on"] = True
        postqueue.save(q, self.d)

    def entry_with(self, name="v0", tiktok="queued", youtube="queued", instagram="queued", slot_at=None):
        postqueue.add(name, self.POST, self.d, now=lambda: self.NOW, rand=half)
        (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        q = postqueue.load(self.d)
        e = postqueue._find(q, name)
        e["slot"], e["slot_day"], e["slot_at"] = (("12:30", slot_at[:10], slot_at) if slot_at else (None, None, None))
        for p, st in (("tiktok", tiktok), ("youtube", youtube), ("instagram", instagram)):
            e[p] = {"state": st}
        if tiktok == "scheduled":
            e["tiktok"].update(at=self.FUTURE)
        if youtube == "scheduled":
            e["youtube"].update(at=self.FUTURE, id="Y1")
        if tiktok == "browser_due" or youtube == "browser_due":
            for p in ("tiktok", "youtube"):
                if e[p]["state"] == "browser_due":
                    e[p]["reason"] = "later"
        postqueue.save(q, self.d)

    def entry(self, name):
        return postqueue._find(postqueue.load(self.d), name)

    def test_on_keeps_sent_parts_and_frees_future_slots(self):
        self.entry_with(tiktok="waiting_tap", youtube="queued", slot_at=self.FUTURE)
        postqueue.set_browser(True, data_dir=self.d, now=lambda: self.NOW)
        e = self.entry("v0")
        self.assertEqual(e["tiktok"]["state"], "waiting_tap")
        self.assertIsNone(e["slot_at"])
        self.assertIsNotNone(e["instagram_at"])
        self.assertTrue(postqueue.browser_on(postqueue.load(self.d)))

    def test_on_keeps_a_past_slot_and_skips_entries_with_nothing_unsent(self):
        self.entry_with("old", tiktok="queued", youtube="queued", slot_at=self.PAST)
        self.entry_with("sent", tiktok="waiting_tap", youtube="waiting_tap", slot_at=self.FUTURE)
        postqueue.set_browser(True, data_dir=self.d, now=lambda: self.NOW)
        self.assertEqual(self.entry("old")["slot_at"], self.PAST)
        self.assertEqual(self.entry("sent")["slot_at"], self.FUTURE)
        self.assertNotIn("instagram_at", self.entry("sent"))

    def test_off_leaves_scheduled_and_slots_the_rest(self):
        self.switch_on()
        self.entry_with(tiktok="scheduled", youtube="browser_due", slot_at=None)
        postqueue.set_browser(False, data_dir=self.d, now=lambda: self.NOW, rand=lambda: 0.5)
        e = self.entry("v0")
        self.assertEqual(e["tiktok"]["state"], "scheduled")
        self.assertEqual(e["youtube"]["state"], "queued")
        self.assertIsNotNone(e["slot_at"])
        self.assertFalse(postqueue.browser_on(postqueue.load(self.d)))

    def test_off_clears_the_day_list(self):
        self.switch_on()
        q = postqueue.load(self.d)
        q["day"] = {"date": "2026-11-24", "names": ["v0"], "approved": ["v0"]}
        postqueue.save(q, self.d)
        postqueue.set_browser(False, data_dir=self.d, now=lambda: self.NOW)
        self.assertNotIn("day", postqueue.load(self.d))

    def test_scheduled_never_resent_by_api_after_off(self):
        self.switch_on()
        self.entry_with(tiktok="scheduled", youtube="scheduled", slot_at=self.PAST)
        postqueue.set_browser(False, data_dir=self.d, now=lambda: self.NOW)
        postqueue.send_due(self.d, now=lambda: self.NOW, uploaders=self.ups, is_processor=lambda: True,
                           root=self.root, lock_file=self.lock)
        self.assertNotIn("tiktok", self.ups.calls)
        self.assertNotIn("youtube", self.ups.calls)
        self.assertEqual(self.entry("v0")["tiktok"]["state"], "scheduled")

    def test_handles_are_updated_when_given(self):
        r = postqueue.set_browser(True, tiktok="@other", youtube="Other Channel", data_dir=self.d,
                                  now=lambda: self.NOW)
        self.assertEqual(r, {"on": True, "tiktok": "@other", "youtube": "Other Channel", "after_go": "due"})
        self.assertEqual(postqueue.load(self.d)["browser_posting"], r)

    def test_switching_to_the_same_state_changes_no_slots(self):
        self.entry_with(slot_at=self.FUTURE)
        postqueue.set_browser(False, data_dir=self.d, now=lambda: self.NOW)
        self.assertEqual(self.entry("v0")["slot_at"], self.FUTURE)
        postqueue.set_browser(True, data_dir=self.d, now=lambda: self.NOW)
        first = self.entry("v0")
        postqueue.set_browser(True, data_dir=self.d, now=lambda: self.NOW)
        self.assertEqual(self.entry("v0"), first)

    def test_cli_prints_the_dict(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(postqueue.main_browser(["browser", "on", "--tiktok", "@x"], self.d, now=lambda: self.NOW), 0)
        self.assertIn('"tiktok": "@x"', buf.getvalue())
        self.assertIn('"on": true', buf.getvalue())


class TrialUploaders(Uploaders):
    """Uploaders whose Trial Reel returns the id tr1."""
    def table(self):
        t = super().table()
        base = t["instagram-trial"]

        def trial(path, e):
            base(path, e)
            return {"id": "tr1", "url": "u2", "trial_ok": True}
        t["instagram-trial"] = trial
        return t


class AnnouncementTrial(QueueBase):
    """An announcement goes out twice on Instagram: a normal Reel, and 2 h later a Trial Reel (instagram_trial)."""
    POST = {"caption": "Nieuw #wesleynederpel", "game": "GTA V"}
    T = calendar.timegm(utc(2026, 11, 24, 12).timetuple())

    def setUp(self):
        super().setUp()
        self.root = self.d / "root"
        (self.root / "output").mkdir(parents=True)
        self.ups = TrialUploaders()

    def add_due_announcement(self, name, **fields):
        e = postqueue.add(name, self.POST, self.d, now=at(2026, 11, 24, 6), rand=half, instagram_reel=True)
        (self.root / "output" / f"{name}.mp4").write_bytes(b"video")
        if fields:
            q = postqueue.load(self.d)
            postqueue._find(q, name).update(fields)
            postqueue.save(q, self.d)
        return e

    def run_at(self, t):
        return postqueue.send_due(self.d, now=lambda: t, uploaders=self.ups.table(), is_processor=lambda: True,
                                  root=self.root, lock_file=self.d / "post.lock")

    def ig_calls(self):
        return [c[0] for c in self.ups.calls if c[0].startswith("instagram")]

    def test_announcement_has_both_instagram_parts(self):
        e = postqueue.add("a1", self.POST, data_dir=self.d, now=at(2026, 11, 24, 6), instagram_reel=True)
        self.assertEqual((e["instagram"]["state"], e["instagram_trial"]["state"]), ("queued", "queued"))

    def test_other_entries_have_no_trial_part(self):
        e = postqueue.add("v1", self.POST, data_dir=self.d, now=at(2026, 11, 24, 6))
        self.assertNotIn("instagram_trial", e)

    def test_both_go_out_two_hours_apart(self):
        T = self.T
        self.add_due_announcement("a1")
        self.run_at(T)
        self.assertEqual(self.ig_calls(), ["instagram"])
        self.run_at(T + 3600)   # MIN_GAP holds it
        self.assertEqual(self.ig_calls(), ["instagram"])
        self.run_at(T + 7201)
        self.assertEqual(self.ig_calls(), ["instagram", "instagram-trial"])
        links = statsstore.load_links(self.d)["a1"]
        self.assertEqual(links["instagram_trial"]["id"], "tr1")
        self.assertEqual(links["instagram"]["id"], "9")   # the normal Reel keeps its own link
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual((e["instagram"]["state"], e["instagram_trial"]["state"]), ("live", "live"))
        self.assertTrue(e["instagram_trial"]["trial"])
        self.assertNotIn("trial", e["instagram"])

    def test_a_held_caption_holds_both(self):
        self.add_due_announcement("a1", check_caption=True)
        self.run_at(self.T + 7201)
        self.assertEqual(self.ig_calls(), [])

    def test_a_failed_reel_does_not_stop_the_trial(self):
        self.ups = TrialUploaders(fail={"instagram": RuntimeError("boom")})
        self.add_due_announcement("a1")
        self.run_at(self.T)
        self.run_at(self.T + 7201)
        self.assertEqual(self.ig_calls(), ["instagram", "instagram-trial"])
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual((e["instagram"]["state"], e["instagram_trial"]["state"]), ("failed", "live"))

    def test_an_interrupted_trial_upload_fails_and_retries(self):
        self.add_due_announcement("a1", instagram_trial={"state": "uploading", "started": "2026-11-24T08:00:00Z"})
        self.run_at(self.T)
        e = postqueue.load(self.d)["entries"][0]
        self.assertEqual(e["instagram_trial"]["state"], "failed")
        postqueue.retry("a1", "instagram_trial", self.d)
        self.assertEqual(postqueue.load(self.d)["entries"][0]["instagram_trial"], {"state": "queued"})

    def test_edit_is_refused_once_instagram_is_going_out(self):
        self.add_due_announcement("a1")
        self.run_at(self.T)
        with self.assertRaises(ValueError):
            postqueue.edit("a1", {"caption": "x"}, self.d)

    def test_slot_report_ignores_the_trial_part(self):
        q = postqueue.load(self.d)
        t = postqueue.slot_utc(date(2026, 11, 2), "19:30")
        e = {"name": "a1", "slot": "19:30", "slot_day": "2026-11-02", "slot_at": postqueue.iso(t),
             "youtube": {"state": "queued"}, "tiktok": {"state": "queued"}, "instagram": {"state": "queued"},
             "instagram_trial": {"state": "live", "live_at": postqueue.iso(t), "id": "tr1"}}
        q["entries"].append(e)
        postqueue.save(q, self.d)
        rows = [{"platform": "instagram", "post_id": "tr1", "views": 50,
                 "fetched_at": postqueue.iso(t + timedelta(hours=72))}]
        out = postqueue.slot_report(self.d, rows=rows)
        self.assertEqual({r["platform"] for r in out}, {"youtube", "tiktok", "instagram"})
        self.assertTrue(all(r["n"] == 0 for r in out))

    def test_retention_and_auto_link_ignore_the_trial_key(self):
        import matching
        import retention
        statsstore.save_links({"a1": {"instagram_trial": {"id": "tr1", "url": "u"}}}, self.d)
        self.assertEqual(retention.linked_shorts(self.d), [])
        video = {"name": "a1", "duration": 30.0, "date": "2026-11-24"}
        post = {"platform": "instagram", "post_id": "p9", "duration": 30.0, "posted_at": "2026-11-24T12:00:00Z"}
        self.assertEqual(matching.auto_match(post, [video], statsstore.load_links(self.d)), "a1")


if __name__ == "__main__":
    unittest.main()
