"""discordsync.py: what to post, edit and close in Discord (pure logic, no network)."""
import calendar
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import discordsync as ds  # noqa: E402

# 2026-11-28 is winter: Dutch time = UTC + 1
T0 = calendar.timegm((2026, 11, 28, 8, 0, 0))   # 09:00 Dutch
EARLY = calendar.timegm((2026, 11, 28, 5, 0, 0))   # 06:00 Dutch
CUT = "RENDER ok\nPOST  caption: Dikke clutch #wesleynederpel\nPOST  title: Clutch\nWARNING: post: x"


def single(vod="111", cid="c01", v=1, state="preview", file="a-v1.mp4", title="Stream · Hook"):
    return {"kind": "stream", "vod": vod, "cid": cid, "name": cid, "title": title, "state": state, "version": v,
            "trial_views": None, "trial_result": None, "trial_bar": None, "file": file, "pc": None,
            "cut_plan": CUT, "pair": None}


def inbox(name="my clip", v=1, state="preview", file="my clip-v1.mp4"):
    return {"kind": "inbox", "name": name, "title": name, "long": False, "state": state, "version": v,
            "trial_views": None, "trial_result": None, "trial_bar": None, "file": file, "pc": None,
            "cut_plan": CUT, "pair": None}


def side(v, file, note="hook A"):
    return {"v": v, "file": file, "pc": None, "note": note, "cut_plan": CUT}


def pair(state="preview", a=True, b=True, pending=(), failed=(), rnd=1, **kw):
    it = single(state=state, v=2, **kw)
    it["pair"] = {"round": rnd, "pending": list(pending), "failed": list(failed),
                  "failed_why": {x: "render failed" for x in failed},
                  "a": side(1, "a-v1.mp4", "hook A") if a else None,
                  "b": side(2, "b-v2.mp4", "hook B") if b else None}
    return it


def labels(buttons):
    return [b["label"] for b in buttons]


def sync(book, review=(), activity=(), claude=None, day=None, now=T0):
    return ds.sync(book, list(review), list(activity), claude or {"active": True}, day, now)


def row(vod="111", step="intake", error=None, retry=None, waiting=False, title="Stream X"):
    return {"kind": "stream", "id": vod, "title": title, "step": step, "waiting_claude": waiting,
            "error": error, "retry": retry, "failed": []}


def day_data(approved=(), due=(), date="2026-11-28"):
    return {"date": date, "n": 2, "why": "2 videos today",
            "clips": [{"slot": "12:00", "name": "one", "platforms": ["tiktok", "youtube"], "caption": "cap one"},
                      {"slot": "18:00", "name": "two", "platforms": ["tiktok"], "caption": "cap two"}],
            "left_out": [{"name": "three", "reason": "too long"}], "approved": list(approved),
            "due": [list(d) for d in due]}


class Keys(unittest.TestCase):
    def test_item_key(self):
        self.assertEqual(ds.item_key(single()), "stream/111/c01")
        self.assertEqual(ds.item_key(inbox("a b")), "inbox/a b")

    def test_custom_id_short_for_long_name(self):
        name = "x" * 200
        key = ds.item_key(inbox(name))
        for action in ("ap", "fb", "rj", "pk", "pf", "fbb", "rt"):
            cid = ds.custom_id(action, key, 12)
            self.assertLessEqual(len(cid), 100)
        cid = ds.custom_id("ap", key, 3)
        act, short, v = ds.parse_custom_id(cid)
        self.assertEqual((act, v), ("ap", 3))
        _, book = sync({}, [inbox(name)])
        self.assertEqual(ds.resolve(book, short), key)

    def test_custom_id_format_and_parse(self):
        key = "stream/111/c01"
        cid = ds.custom_id("go", key)
        self.assertEqual(cid, f"ce|go|{ds.short_id(key)}|-")
        self.assertEqual(ds.parse_custom_id(cid), ("go", ds.short_id(key), None))
        self.assertEqual(ds.parse_custom_id("ce|sr|111|fetch"), ("sr", "111", "fetch"))
        self.assertEqual(len(ds.short_id(key)), 10)


class Buttons(unittest.TestCase):
    def test_single(self):
        self.assertEqual(labels(ds.buttons(single(v=3))), ["Approve v3", "Feedback", "Reject"])

    def test_single_without_file_has_no_approve(self):
        self.assertEqual(labels(ds.buttons(single(file=None))), ["Feedback", "Reject"])

    def test_single_rendering_none_failed_retry(self):
        self.assertEqual(ds.buttons(single(state="rendering")), [])
        self.assertEqual(labels(ds.buttons(single(state="preview failed: boom"))), ["Retry"])

    def test_pair_buttons_follow_card_rules(self):
        both = labels(ds.buttons(pair()))
        self.assertEqual(both, ["Pick A", "Pick A + feedback", "Pick B", "Pick B + feedback",
                                "Feedback on both", "Reject"])
        one_pending = ds.buttons(pair(b=False, pending=["b"], state="rendering"))
        self.assertEqual(one_pending, [])   # nothing to pick, nothing to reject while rendering
        failed = ds.buttons(pair(state="preview failed: x", failed=["b"]))
        self.assertEqual(labels(failed), ["Approve v1", "Retry"])
        self.assertEqual(ds.parse_custom_id(failed[0]["custom_id"])[2], 1)
        pend_in_preview = ds.buttons(pair(pending=["b"]))
        self.assertNotIn("Pick A", labels(pend_in_preview))
        self.assertEqual(labels(pend_in_preview), ["Feedback on both", "Reject"])

    def test_pick_carries_side_version(self):
        bs = ds.buttons(pair())
        self.assertEqual(ds.parse_custom_id(bs[0]["custom_id"])[2], 1)
        self.assertEqual(ds.parse_custom_id(bs[2]["custom_id"])[2], 2)
        self.assertEqual(ds.parse_custom_id(bs[4]["custom_id"])[0], "fbb")


class Items(unittest.TestCase):
    def test_first_sync_posts_review_only(self):
        review = [single(), inbox()]
        activity = [row(step="fetch", error="Fetch failed: no.", retry="fetch"), row("222", step="intake")]
        ops, book = sync({}, review, activity)
        self.assertEqual([o["op"] for o in ops], ["new", "new"])
        self.assertTrue(book["started"])
        self.assertEqual(book["streams"], {"111": "fetch", "222": "intake"})
        self.assertEqual(book["errors"], {"111": "Fetch failed: no."})
        first = ops[0]
        self.assertEqual(first["key"], "stream/111/c01")
        self.assertEqual(first["file"], "a-v1.mp4")
        self.assertIn("v1", first["text"])
        self.assertIn("POST  caption: Dikke clutch #wesleynederpel", first["text"])
        self.assertNotIn("RENDER", first["text"])
        self.assertEqual(labels(first["buttons"]), ["Approve v1", "Feedback", "Reject"])

    def test_restart_same_state_no_ops(self):
        review = [single(), pair(vod="9", cid="c02")]
        _, book = sync({}, review)
        ops, book2 = sync(copy.deepcopy(book), review)
        self.assertEqual(ops, [])
        self.assertEqual(book2["items"], book["items"])

    def test_sync_does_not_mutate_input(self):
        _, book = sync({}, [single()])
        before = copy.deepcopy(book)
        sync(book, [single(v=2, file="a-v2.mp4")])
        self.assertEqual(book, before)

    def test_new_version_replies_and_strips_old_buttons(self):
        _, book = sync({}, [single()])
        book["items"]["stream/111/c01"].update(thread=5, message=6)
        ops, book2 = sync(book, [single(v=2, file="a-v2.mp4")])
        self.assertEqual([o["op"] for o in ops], ["edit", "reply"])
        self.assertEqual(ops[0]["key"], "stream/111/c01")
        self.assertEqual(ops[0]["buttons"], [])
        self.assertEqual(ops[1]["file"], "a-v2.mp4")
        self.assertIn("Approve v2", labels(ops[1]["buttons"]))
        self.assertEqual(book2["items"]["stream/111/c01"]["thread"], 5)

    def test_pipe_in_state_does_not_cause_reply(self):
        bad = single(state="preview failed: ffmpeg | broke | badly")
        _, book = sync({}, [bad])
        self.assertEqual(sync(copy.deepcopy(book), [bad])[0], [])
        ops, book = sync(book, [single(state="preview failed: other | x")])
        self.assertEqual([o["op"] for o in ops], ["edit"])
        ops, _ = sync(book, [single(v=2, state="preview failed: a | b", file="a-v2.mp4")])
        self.assertEqual([o["op"] for o in ops], ["edit", "reply"])

    def test_state_change_same_version_edits(self):
        _, book = sync({}, [single()])
        ops, _ = sync(book, [single(state="feedback")])
        self.assertEqual([o["op"] for o in ops], ["edit"])
        self.assertEqual(ops[0]["buttons"], [])
        self.assertIn("new version", ops[0]["text"])

    def test_item_gone_closes_message(self):
        ops, book = sync({}, [single()])
        ops, book = sync(book, [])
        self.assertEqual(ops, [])                  # one missed poll: maybe a half-synced file
        ops, book2 = sync(book, [])
        self.assertEqual(len(ops), 1)
        self.assertEqual((ops[0]["op"], ops[0]["key"], ops[0]["buttons"]), ("edit", "stream/111/c01", []))
        self.assertTrue(ops[0]["text"].startswith("**Stream · Hook**\nv1 · stream clip"))   # the item text stays
        self.assertTrue(ops[0]["text"].endswith("\nHandled on the dashboard"))
        self.assertEqual(book2["items"]["stream/111/c01"]["closed"], "gone")
        self.assertEqual(sync(book2, [])[0], [])   # only once

    def test_item_missing_one_poll_then_back_is_not_closed(self):
        _, book = sync({}, [single()])
        _, book = sync(book, [])
        ops, book = sync(book, [single()])
        self.assertEqual(ops, [])
        self.assertFalse(book["items"]["stream/111/c01"]["closed"])
        self.assertEqual(sync(book, [])[0], [])    # the miss count started again

    def test_item_gone_then_back_is_reopened_with_buttons(self):
        _, book = sync({}, [single()])
        _, book = sync(book, [])
        _, book = sync(book, [])
        ops, book = sync(book, [single()])
        self.assertEqual([o["op"] for o in ops], ["edit"])
        self.assertNotIn("Handled", ops[0]["text"])
        self.assertEqual(labels(ops[0]["buttons"]), ["Approve v1", "Feedback", "Reject"])
        self.assertFalse(book["items"]["stream/111/c01"]["closed"])
        ops, _ = sync(book, [single(v=2, file="a-v2.mp4")])   # and later versions reply as usual
        self.assertEqual([o["op"] for o in ops], ["edit", "reply"])

    def test_item_gone_then_back_in_a_new_version_replies(self):
        _, book = sync({}, [single()])
        _, book = sync(book, [])
        _, book = sync(book, [])
        ops, book = sync(book, [single(v=2, file="a-v2.mp4")])
        self.assertEqual([o["op"] for o in ops], ["edit", "reply"])
        self.assertFalse(book["items"]["stream/111/c01"]["closed"])

    def test_item_closed_by_bot_is_left_alone(self):
        _, book = sync({}, [single()])
        book["items"]["stream/111/c01"]["closed"] = True
        self.assertEqual(sync(book, [single()])[0], [])   # a review fetched just before the click: not reopened
        _, book = sync(book, [])
        ops, book = sync(book, [])
        self.assertEqual(ops, [])
        self.assertEqual(sync(book, [single()])[0], [])
        self.assertTrue(book["items"]["stream/111/c01"]["closed"])

    def test_failed_preview_text_hides_local_paths(self):
        ops, _ = sync({}, [single(state="preview failed: C:\\Users\\someone\\x y\\a.mp4 missing")])
        self.assertNotIn("Users", ops[0]["text"])
        self.assertIn("<path> missing", ops[0]["text"])

    def test_file_not_on_this_pc(self):
        ops, _ = sync({}, [single(file=None)])
        self.assertIsNone(ops[0]["file"])
        self.assertIn("preview not on this PC", ops[0]["text"])

    def test_pair_text_labels_sides(self):
        ops, _ = sync({}, [pair()])
        self.assertIn("hook A", ops[0]["text"])
        self.assertIn("hook B", ops[0]["text"])
        self.assertEqual(ops[0]["files"], ["a-v1.mp4", "b-v2.mp4"])


class Requests(unittest.TestCase):
    def setUp(self):
        _, self.book = sync({}, [inbox("my clip")])
        self.s = "stream/111/c01"
        self.base = "/api/streams/111/clips/c01"

    def test_request_paths(self):
        r = ds.request
        b = self.book
        self.assertEqual(r("ap", self.s, 2, {}, b), ("POST", f"{self.base}/approve", {"version": 2}))
        self.assertEqual(r("fb", self.s, 2, {"text": "shorter"}, b),
                         ("POST", f"{self.base}/feedback", {"version": 2, "text": "shorter"}))
        self.assertEqual(r("rj", self.s, None, {"text": "bad"}, b), ("POST", f"{self.base}/reject", {"reason": "bad"}))
        self.assertEqual(r("rj", self.s, None, {}, b), ("POST", f"{self.base}/reject", {"reason": ""}))
        self.assertEqual(r("pk", self.s, 1, {}, b), ("POST", f"{self.base}/pick", {"version": 1}))
        self.assertEqual(r("pf", self.s, 1, {"why": "w", "feedback": "f"}, b),
                         ("POST", f"{self.base}/pick", {"version": 1, "why": "w", "feedback": "f"}))
        self.assertEqual(r("rt", self.s, None, {}, b), ("POST", f"{self.base}/retry", {}))
        self.assertEqual(r("ap", "inbox/my clip", 1, {}, b),
                         ("POST", "/api/inbox-clips/my%20clip/approve", {"version": 1}))
        self.assertEqual(r("rt", "inbox/my clip", None, {}, b), ("POST", "/api/inbox-clips/my%20clip/retry", {}))
        self.assertEqual(r("sr", "111", "fetch", {}, b), ("POST", "/api/streams/111/fetch", {}))
        self.assertEqual(r("sr", "111", "intake", {}, b), ("POST", "/api/streams/process", {"vod": "111"}))

    def test_fbb_prefixes_on_both(self):
        m, p, body = ds.request("fbb", self.s, 4, {"text": "less zoom"}, self.book)
        self.assertEqual((m, p), ("POST", f"{self.base}/feedback"))
        self.assertEqual(body, {"version": 4, "text": "(on both) less zoom"})

    def test_go_unknown_day_is_a_clear_error(self):
        with self.assertRaisesRegex(ValueError, "no longer known"):
            ds.request("go", "2026-01-01", None, {}, {"days": {}})

    def test_lo_never_calls_dashboard(self):
        with self.assertRaises(ValueError):
            ds.request("lo", "2026-11-28", None, {}, self.book)

    def test_go_leaves_out_selected(self):
        ops, book = sync({}, [], day=day_data())
        self.assertEqual(ops[0]["op"], "post")
        book2, edit = ds.leave_out(book, "2026-11-28", ["two"])
        self.assertEqual(book2["days"]["2026-11-28"]["leave_out"], ["two"])
        self.assertEqual(edit["op"], "edit")
        self.assertEqual(edit["day"], "2026-11-28")
        self.assertIn("~~", edit["text"])
        self.assertIn("~~18:00  two", edit["text"])
        self.assertNotIn("~~12:00", edit["text"])
        self.assertIn("Go", labels(edit["buttons"]))
        m, p, body = ds.request("go", "2026-11-28", None, {}, book2)
        self.assertEqual((m, p), ("POST", "/api/posting/day/approve"))
        self.assertEqual(body, {"date": "2026-11-28", "names": ["one"]})


class Day(unittest.TestCase):
    def test_day_list_not_before_8(self):
        ops, book = sync({}, [], day=day_data(), now=EARLY)
        self.assertEqual(ops, [])
        self.assertEqual(book["days"], {})
        ops, _ = sync(book, [], day=day_data(), now=T0)
        self.assertEqual(len(ops), 1)
        text = ops[0]["text"]
        self.assertIn("12:00  one  tiktok+youtube  cap one", text)
        self.assertIn("left out: three (too long)", text)
        self.assertIn("2 videos today", text)
        self.assertEqual(labels(ops[0]["buttons"]), ["Go", "Leave out…"])
        self.assertEqual(ops[0]["buttons"][1]["options"], ["one", "two"])

    def test_day_posted_once(self):
        _, book = sync({}, [], day=day_data())
        self.assertEqual(sync(book, [], day=day_data())[0], [])

    def test_day_answered_elsewhere_closes_message(self):
        _, book = sync({}, [], day=day_data())
        ops, book2 = sync(book, [], day=day_data(approved=["one", "two"]))
        self.assertEqual(len(ops), 1)
        self.assertEqual((ops[0]["op"], ops[0]["day"], ops[0]["text"], ops[0]["buttons"]),
                         ("edit", "2026-11-28", "Answered in chat", []))
        self.assertEqual(sync(book2, [], day=day_data(approved=["one", "two"]))[0], [])

    def test_day_answered_before_post_posts_nothing(self):
        self.assertEqual(sync({}, [], day=day_data(approved=["one"]))[0], [])

    def test_everything_left_out_offers_no_go(self):
        _, book = sync({}, [], day=day_data())
        _, edit = ds.leave_out(book, "2026-11-28", ["one", "two"])
        self.assertEqual(labels(edit["buttons"]), ["Leave out…"])

    def test_day_answered_by_bot_not_edited(self):
        _, book = sync({}, [], day=day_data())
        book["days"]["2026-11-28"]["sig"] = "answered"
        self.assertEqual(sync(book, [], day=day_data(approved=["one"]))[0], [])


class Activity(unittest.TestCase):
    def test_stream_updates_after_first_sync(self):
        _, book = sync({}, [], [row(step="intake")])
        ops, book = sync(book, [], [row(step="fetch")])
        self.assertEqual([o["op"] for o in ops], ["post"])
        self.assertEqual(ops[0]["text"], "Stream X: moments kept, fetching clips")   # never "Stream Stream X"
        ops, _ = sync(book, [], [row(step="fetch")])
        self.assertEqual(ops, [])

    def test_stream_fetch_with_count_and_date(self):
        _, book = sync({}, [], [row(step="intake")])
        r = row(step="fetch", title="Ranked grind")
        r.update(kept=5, date="2026-11-27")
        ops, _ = sync(book, [], [r])
        self.assertEqual(ops[0]["text"], "Stream 2026-11-27 Ranked grind: 5 moments kept, fetching clips")

    def test_fetch_failure_posts_only_the_failure(self):
        _, book = sync({}, [], [row(step="intake")])
        ops, _ = sync(book, [], [row(step="fetch", error="Fetch failed: no.", retry="fetch")])
        self.assertEqual([o["text"] for o in ops], ["Fetch failed: no."])

    def test_error_hides_local_paths(self):
        _, book = sync({}, [], [row(step="intake")])
        err = "Intake failed: C:\\Users\\someone\\AppData\\Local\\ClipEditor\\temp\\a b\\x.wav is broken."
        ops, _ = sync(book, [], [row(step="intake", error=err, retry="intake")])
        self.assertEqual(ops[0]["text"], "Intake failed: <path> is broken.")
        self.assertEqual(ds.no_paths("see /c/Users/someone/x.txt and \\\\pc\\share\\y"), "see <path> and <path>")

    def test_new_stream_found(self):
        _, book = sync({}, [], [])
        ops, _ = sync(book, [], [row("333", title="Nightly")])
        self.assertEqual(ops[0]["text"], "Stream Nightly found, processing")

    def test_stream_failure_has_retry_button(self):
        _, book = sync({}, [], [row(step="intake")])
        err = "Intake failed: no audio."
        ops, book = sync(book, [], [row(step="intake", error=err, retry="intake")])
        self.assertEqual(ops[0]["text"], err)
        self.assertEqual(labels(ops[0]["buttons"]), ["Retry"])
        self.assertEqual(ops[0]["buttons"][0]["custom_id"], "ce|sr|111|intake")
        ops, book = sync(book, [], [row(step="intake", error=err, retry="intake")])
        self.assertEqual(ops, [])   # the same error is not repeated
        ops, book = sync(book, [], [row(step="fetch")])
        self.assertNotIn("111", book["errors"])
        f = row(step="fetch", error="Fetch failed: x.", retry="fetch")
        ops, _ = sync(book, [], [f])
        self.assertEqual(ops[0]["buttons"][0]["custom_id"], "ce|sr|111|fetch")


class Reminder(unittest.TestCase):
    WAIT = [row(waiting=True, step="edit")]

    def run_at(self, book, t, active=False, activity=None):
        return sync(book, [], self.WAIT if activity is None else activity, {"active": active}, None, T0 + t)

    def test_reminder_once_per_stretch(self):
        ops, book = self.run_at({}, 0)
        self.assertEqual(ops, [])
        ops, book = self.run_at(book, 29 * 60)
        self.assertEqual(ops, [])
        ops, book = self.run_at(book, 31 * 60)
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0]["op"], "post")
        self.assertTrue(ops[0]["text"].startswith("Claude is not active and work is waiting ("))
        self.assertTrue(ops[0]["text"].endswith(") for 30+ min. Open a session on the home PC."))
        ops, book = self.run_at(book, 90 * 60)
        self.assertEqual(ops, [])
        ops, book = self.run_at(book, 91 * 60, active=True)
        self.assertEqual((ops, book["reminded"], book["waiting_since"]), ([], False, None))
        ops, book = self.run_at(book, 100 * 60)
        ops, book = self.run_at(book, 140 * 60)
        self.assertEqual(len(ops), 1)

    def test_no_work_no_reminder(self):
        ops, book = self.run_at({}, 0, activity=[])
        ops, book = self.run_at(book, 3600, activity=[])
        self.assertEqual(ops, [])

    def test_due_posts_count_as_work(self):
        d = day_data(due=[("one", "tiktok")], approved=["one"])
        _, book = sync({}, [], [], {"active": False}, d, T0)
        ops, _ = sync(book, [], [], {"active": False}, d, T0 + 31 * 60)
        self.assertEqual(len(ops), 1)
        self.assertIn("1 post due", ops[0]["text"])


class Prune(unittest.TestCase):
    def test_old_closed_items_days_and_gone_streams_are_dropped(self):
        _, book = sync({}, [single(), inbox()], [row("111", step="intake"), row("222", error="Intake failed: x.")])
        book["items"]["stream/111/c01"]["closed"] = True
        book["days"]["2026-11-01"] = {"message": 1, "sig": "closed", "leave_out": [], "names": [], "lines": []}
        book["days"]["2026-12-05"] = {"message": 2, "sig": "closed", "leave_out": [], "names": [], "lines": []}
        later = T0 + 15 * 86400
        _, book = sync(book, [inbox()], [row("222", error="Intake failed: x.")], now=later)
        self.assertEqual(set(book["items"]), {"inbox/my clip"})    # the closed one is 15 days old
        self.assertEqual(set(book["days"]), {"2026-12-05"})        # 2026-11-01 is older than 14 days
        self.assertEqual(set(book["streams"]), {"111", "222"})     # one missing poll: maybe a half-synced file
        for _ in range(ds.STREAM_GONE_AFTER - 1):
            _, book = sync(book, [inbox()], [row("222", error="Intake failed: x.")], now=later)
        self.assertEqual(set(book["streams"]), {"222"})
        self.assertEqual(set(book["errors"]), {"222"})
        self.assertEqual(set(book["stream_miss"]), {"222"})

    def test_stream_back_after_a_missed_poll_posts_nothing(self):
        _, book = sync({}, [], [row("111", error="Intake failed: x.", retry="intake")])
        _, book = sync(book, [], [])
        ops, _ = sync(book, [], [row("111", error="Intake failed: x.", retry="intake")])
        self.assertEqual(ops, [])

    def test_recent_closed_item_is_kept(self):
        _, book = sync({}, [single()])
        book["items"]["stream/111/c01"]["closed"] = True
        _, book = sync(book, [], now=T0 + 13 * 86400)
        self.assertIn("stream/111/c01", book["items"])

    def test_open_item_is_never_pruned(self):
        _, book = sync({}, [single()])
        _, book = sync(book, [single()], now=T0 + 30 * 86400)
        self.assertIn("stream/111/c01", book["items"])


if __name__ == "__main__":
    unittest.main()
