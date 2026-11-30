"""discordbot.py: the Discord adapter, tested with fake client / channel / interaction objects (no network)."""
import asyncio
import calendar
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import discordbot  # noqa: E402
import discordsync as ds  # noqa: E402

T0 = calendar.timegm((2026, 11, 28, 8, 0, 0))     # 09:00 Dutch
EARLY = calendar.timegm((2026, 11, 28, 5, 0, 0))  # 06:00 Dutch
OWNER = 4242
KEY = "stream/111/c01"
CUT = "RENDER ok\nPOST  caption: Dikke clutch #wesleynederpel"


def run(coro):
    return asyncio.run(coro)


# ---- fakes ---------------------------------------------------------------------------------------------------

class FakeMessage:
    def __init__(self, mid, content="", files=None, view=None):
        self.id, self.content, self.files, self.view, self.edits = mid, content, files, view, []
        self.reference = self.allowed_mentions = None

    async def edit(self, **kw):
        self.edits.append(kw)
        if kw.get("content") is not None:
            self.content = kw["content"]
        if "view" in kw:
            self.view = kw["view"]
        return self


class FakeChannel:
    ids = iter(range(1000, 100000))

    def __init__(self, cid=None, name=None, fail_files=None, fail=None, registry=None):
        self.id, self.name, self.sent, self.threads, self.msgs = cid or next(self.ids), name, [], [], {}
        self.fail_files, self.fail, self.registry, self.attempts = fail_files, fail, registry, 0

    async def send(self, content=None, files=None, view=None, reference=None, allowed_mentions=None):
        self.attempts += 1
        if self.fail:
            raise self.fail
        if files and self.fail_files:
            raise self.fail_files
        m = FakeMessage(next(self.ids), content, files, view)
        m.reference, m.allowed_mentions = reference, allowed_mentions
        self.sent.append(m)
        self.msgs[m.id] = m
        return m

    def get_partial_message(self, mid):
        return self.msgs.setdefault(mid, FakeMessage(mid))


class HTTPException(Exception):   # the shape of discord.HTTPException: status + Discord error code
    def __init__(self, status, code=0):
        super().__init__(f"{status} (error code: {code})")
        self.status, self.code = status, code


class FakeClient:
    def __init__(self, channels=(), fail=None):
        self.channels = {c.id: c for c in channels}
        self.fail = fail

    def get_channel(self, cid):
        return self.channels.get(cid)

    async def fetch_channel(self, cid):
        return self.channels[cid]

    async def start(self, token):
        if self.fail:
            raise self.fail

    async def close(self):
        pass


class FakeUI:
    def view(self, buttons):
        return ("view", [b["custom_id"] for b in buttons]) if buttons else None

    def modal(self, custom_id, title, fields):
        return {"custom_id": custom_id, "title": title, "fields": [f[0] for f in fields]}

    def file(self, path):
        return ("file", Path(path))

    def reference(self, channel_id, mid):
        return ("ref", channel_id, mid)

    def no_ping(self):
        return "no-ping"


class FakeResponse:
    def __init__(self, calls):
        self.calls = calls

    async def defer(self, ephemeral=False, thinking=False):
        self.calls.append(("defer", ephemeral, thinking))

    async def send_message(self, content, ephemeral=False):
        self.calls.append(("send", content, ephemeral))

    async def send_modal(self, modal):
        self.calls.append(("modal", modal))


class FakeFollowup:
    def __init__(self, calls):
        self.calls = calls

    async def send(self, content, ephemeral=False):
        self.calls.append(("followup", content, ephemeral))


def interaction(custom_id, user=OWNER, message=None, components=None, values=None):
    calls = []
    data = {"custom_id": custom_id}
    if components is not None:
        data["components"] = components
    if values is not None:
        data["values"] = values
    return SimpleNamespace(data=data, user=SimpleNamespace(id=user), message=message, calls=calls,
                           response=FakeResponse(calls), followup=FakeFollowup(calls))


def submitted(**fields):
    return [{"type": 1, "components": [{"type": 4, "custom_id": k, "value": v}]} for k, v in fields.items()]


class FakeHttp:
    def __init__(self, routes=None, default=(200, {"ok": True})):
        self.routes, self.default, self.calls = dict(routes or {}), default, []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        r = self.routes.get((method, path), self.default)
        if isinstance(r, Exception):
            raise r
        return r


def item(v=1, file="c01-v1.mp4", state="preview"):
    return {"kind": "stream", "vod": "111", "cid": "c01", "name": "c01", "title": "Stream · Hook", "state": state,
            "version": v, "file": file, "pc": None, "cut_plan": CUT, "pair": None}


def items(n):
    out = []
    for i in range(n):
        it = item(file=None)
        it.update(cid=f"c{i:02}", name=f"c{i:02}", title=f"Clip {i}")
        out.append(it)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "data").mkdir()
        (self.dir / "previews").mkdir()
        self.app = SimpleNamespace(port=1, data_dir=self.dir / "data", previews_dir=self.dir / "previews")
        self.http = FakeHttp()
        self.clock = [T0]
        self.channel = FakeChannel(cid=77)
        self.bot = discordbot.Bot(self.app, http=self.http, ui=FakeUI(), now=lambda: self.clock[0],
                                  settings=lambda: {"on": True, "token": "x", "channel_id": "77",
                                                    "user_id": str(OWNER)},
                                  status_path=self.dir / "discord-status.json", temp_dir=self.dir / "tmp")
        self.bot.client = FakeClient([self.channel])
        self.bot.channel = self.channel
        self.channel.registry = self.bot.client.channels
        for p in (mock.patch.object(discordbot.streams, "is_processor", return_value=True),
                  mock.patch.object(discordbot, "LOG", self.dir / "discord.log"),        # never the real temp
                  mock.patch.object(discordbot, "_duration", return_value=None)):        # never ffprobe
            p.start()
            self.addCleanup(p.stop)

    def book(self):
        return json.loads((self.app.data_dir / "discord.json").read_text(encoding="utf-8"))

    def with_item(self, key=KEY, msg=None):
        msg = msg or FakeMessage(5, "**Stream · Hook**\nv2 · stream clip")
        self.bot.book = {"items": {key: {"id": ds.short_id(key), "thread": None, "message": msg.id, "sig": "x",
                                         "closed": False}}}
        return msg

    def review(self, items, day=(409, {"error": "no list"})):
        self.http.routes.update({("GET", "/api/review"): (200, items), ("GET", "/api/activity"): (200, []),
                                 ("GET", "/api/claude"): (200, {"active": True, "at": T0}),
                                 ("GET", "/api/posting/day"): day})


# ---- interactions --------------------------------------------------------------------------------------------

class Interactions(Base):
    def test_not_owner_gets_ephemeral_refusal(self):
        self.with_item()
        it = interaction(ds.custom_id("ap", KEY, 2), user=1)
        run(self.bot.handle(it))
        self.assertEqual(it.calls, [("send", "Only Wesley can review here.", True)])
        self.assertEqual(self.http.calls, [])

    def test_button_defers_then_reports_result(self):
        msg = self.with_item()
        it = interaction(ds.custom_id("ap", KEY, 2), message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[0], ("defer", True, True))
        self.assertEqual(self.http.calls, [("POST", "/api/streams/111/clips/c01/approve", {"version": 2})])
        self.assertEqual(it.calls[-1], ("followup", "Approved v2.", True))
        self.assertIsNone(msg.view)
        self.assertIn("Approved v2.", msg.content)
        self.assertTrue(self.book()["items"][KEY]["closed"])

    def test_approve_reports_inbox_files_kept_for_an_open_plan(self):   # 2026-11-29
        msg = self.with_item()
        self.http.routes[("POST", "/api/streams/111/clips/c01/approve")] = (
            200, {"approve": {"note": "kept inbox/x09.mp4: still used by hello"}})
        it = interaction(ds.custom_id("ap", KEY, 2), message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[-1], ("followup", "Approved v2. kept inbox/x09.mp4: still used by hello", True))

    def test_stale_button_shows_dashboard_error(self):
        msg = self.with_item()
        msg.view = ("view", ["x"])
        self.http.default = (409, {"error": "clip c3 is approved already"})
        it = interaction(ds.custom_id("ap", KEY, 1), message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[0][0], "defer")
        self.assertEqual(it.calls[-1], ("followup", "clip c3 is approved already", True))
        self.assertIsNone(msg.view)
        self.assertEqual(msg.content, "**Stream · Hook**\nv2 · stream clip")
        self.assertFalse(self.bot.book["items"][KEY]["closed"])

    def test_server_error_keeps_buttons(self):
        msg = self.with_item()
        msg.view = ("view", ["x"])
        self.http.default = OSError("connection refused")
        it = interaction(ds.custom_id("rj", KEY, 1), message=msg, components=submitted(text=""))
        run(self.bot.handle(it))
        self.assertIn("The dashboard did not answer", it.calls[-1][1])
        self.assertEqual(msg.view, ("view", ["x"]))

    def test_feedback_opens_modal_and_posts_text(self):
        msg = self.with_item()
        cid = ds.custom_id("fb", KEY, 1)
        it = interaction(cid, message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls, [("modal", {"custom_id": cid, "title": "Feedback", "fields": ["text"]})])
        self.assertEqual(self.http.calls, [])
        it = interaction(cid, message=msg, components=submitted(text="cut the intro"))
        run(self.bot.handle(it))
        self.assertEqual(it.calls[0][0], "defer")
        self.assertEqual(self.http.calls, [("POST", "/api/streams/111/clips/c01/feedback",
                                            {"version": 1, "text": "cut the intro"})])
        self.assertEqual(it.calls[-1], ("followup", "Feedback sent: cut the intro", True))
        self.assertIsNone(msg.view)

    def test_pick_feedback_modal_has_why(self):
        msg = self.with_item()
        cid = ds.custom_id("pf", KEY, 3)
        it = interaction(cid, message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[0][1]["fields"], ["feedback", "why"])
        it = interaction(cid, message=msg, components=submitted(feedback="louder", why="better hook"))
        run(self.bot.handle(it))
        self.assertEqual(self.http.calls, [("POST", "/api/streams/111/clips/c01/pick",
                                            {"version": 3, "why": "better hook", "feedback": "louder"})])
        self.assertTrue(self.bot.book["items"][KEY]["closed"])

    def test_modal_values_inside_label_components(self):
        self.assertEqual(discordbot.modal_values({"components": [
            {"type": 18, "component": {"type": 4, "custom_id": "why", "value": "x"}},
            {"type": 1, "components": [{"type": 4, "custom_id": "feedback", "value": "y"}]}]}),
            {"why": "x", "feedback": "y"})

    def test_unknown_item_is_stale(self):
        msg = FakeMessage(9, "old")
        msg.view = ("view", [])
        it = interaction(ds.custom_id("ap", "inbox/gone", 1), message=msg)
        run(self.bot.handle(it))
        self.assertIn("no longer", it.calls[-1][1])
        self.assertIsNone(msg.view)
        self.assertEqual(self.http.calls, [])

    def test_not_our_id_is_ignored(self):
        it = interaction("something-else")
        run(self.bot.handle(it))
        self.assertEqual(it.calls, [])

    def test_go_approves_day_and_marks_answered(self):
        msg = FakeMessage(8, "Posts for 2026-11-28:\n1. a")
        self.bot.book = {"days": {"2026-11-28": {"message": 8, "sig": "open", "leave_out": ["b"],
                                                 "names": ["a", "b"], "lines": ["1. a", "2. b"], "why": ""}}}
        self.http.routes[("POST", "/api/posting/day/approve")] = (
            200, {"clips": [{"name": "a", "slot": "18:00", "slot_at": "x"}]})
        it = interaction("ce|go|2026-11-28|-", message=msg)
        run(self.bot.handle(it))
        self.assertEqual(self.http.calls[-1][2], {"date": "2026-11-28", "names": ["a"]})
        self.assertIn("a at 18:00", it.calls[-1][1])
        self.assertEqual(self.book()["days"]["2026-11-28"]["sig"], "answered")
        self.assertIsNone(msg.view)

    def day_book(self, leave_out=()):
        self.bot.book = {"days": {"2026-11-28": {"message": 8, "sig": "open", "leave_out": list(leave_out),
                                                 "names": ["a", "b"], "lines": ["1. a", "2. b"], "why": ""}}}

    def test_go_with_everything_left_out_keeps_the_message(self):
        msg = FakeMessage(8, "Posts")
        msg.view = ("view", ["x"])
        self.day_book(["a", "b"])
        it = interaction("ce|go|2026-11-28|-", message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[-1], ("followup", "Nothing left to post today.", True))
        self.assertEqual(self.http.calls, [])
        self.assertEqual(msg.view, ("view", ["x"]))
        self.assertEqual(self.bot.book["days"]["2026-11-28"]["sig"], "open")

    def test_go_drops_the_cached_day_list(self):
        for answer in ((200, {"clips": []}), (409, {"error": "Today's list was answered already."})):
            self.day_book()
            self.bot._day, self.bot._day_at = {"date": "2026-11-28"}, T0
            self.http.routes[("POST", "/api/posting/day/approve")] = answer
            run(self.bot.handle(interaction("ce|go|2026-11-28|-", message=FakeMessage(8, "Posts"))))
            self.assertIsNone(self.bot._day_at)
        self.review([])
        run(self.bot.tick())                              # the next tick reads the list again
        self.assertIn(("GET", "/api/posting/day", None), self.http.calls)

    def test_click_with_unreadable_book_changes_nothing(self):
        msg = FakeMessage(5, "x")
        self.bot.book = None
        it = interaction(ds.custom_id("ap", KEY, 2), message=msg)
        run(self.bot.handle(it))
        self.assertIn("discord.json", it.calls[-1][1])
        self.assertEqual(self.http.calls, [])

    def test_failed_click_points_at_the_log_file(self):
        self.with_item()
        with mock.patch.object(discordbot.discordsync, "request", side_effect=KeyError("boom")):
            it = interaction(ds.custom_id("ap", KEY, 2), message=FakeMessage(5, "x"))
            run(self.bot.handle(it))
        self.assertIn("discord.log", it.calls[-1][1])
        self.assertIn("ap failed", (self.dir / "discord.log").read_text(encoding="utf-8"))

    def test_leave_out_select_edits_day_message(self):
        msg = FakeMessage(8, "Posts")
        self.bot.book = {"days": {"2026-11-28": {"message": 8, "sig": "open", "leave_out": [],
                                                 "names": ["a", "b"], "lines": ["1. a", "2. b"], "why": ""}}}
        it = interaction("ce|lo|2026-11-28|-", message=msg, values=["1"])   # the select sends option indexes
        run(self.bot.handle(it))
        self.assertEqual(self.http.calls, [])
        self.assertIn("~~2. b~~", msg.content)
        self.assertEqual(self.book()["days"]["2026-11-28"]["leave_out"], ["b"])
        self.assertIn("Left out: b", it.calls[-1][1])


# ---- tick ----------------------------------------------------------------------------------------------------

class Tick(Base):
    def test_new_item_is_channel_message_with_video_and_buttons(self):
        (self.app.previews_dir / "c01-v1.mp4").write_bytes(b"x" * 10)
        self.review([item()])
        run(self.bot.tick())
        self.assertEqual(self.channel.threads, [])
        m = self.channel.sent[0]
        self.assertIn("Stream · Hook", m.content)
        self.assertEqual(m.files, [("file", self.app.previews_dir / "c01-v1.mp4")])
        self.assertEqual(m.view[0], "view")
        self.assertIsNone(m.reference)
        entry = self.book()["items"][KEY]
        self.assertEqual((entry["thread"], entry["message"]), (None, m.id))

    def test_big_preview_uses_small_copy(self):
        big = self.app.previews_dir / "c01-v1.mp4"
        with open(big, "wb") as f:
            f.truncate(9_500_001)
        small = self.dir / "small.mp4"
        small.write_bytes(b"x")
        self.review([item()])
        with mock.patch.object(discordbot.postqueue, "small_copy", return_value=small) as sc:
            run(self.bot.tick())
        sc.assert_called_once_with(big, 9_500_000, temp=self.dir / "tmp")
        self.assertEqual(self.channel.sent[0].files, [("file", small)])

    def test_small_copy_failure_says_too_big(self):
        big = self.app.previews_dir / "c01-v1.mp4"
        with open(big, "wb") as f:
            f.truncate(9_500_001)
        self.review([item()])
        with mock.patch.object(discordbot.postqueue, "small_copy", side_effect=RuntimeError("ffmpeg")):
            run(self.bot.tick())
        m = self.channel.sent[0]
        self.assertIn("too big for Discord: watch it on the dashboard", m.content)
        self.assertFalse(m.files)
        self.assertEqual(m.view[0], "view")

    def test_upload_refused_resends_without_video(self):
        (self.app.previews_dir / "c01-v1.mp4").write_bytes(b"x")
        self.review([item()])
        self.channel.fail_files = HTTPException(413, 40005)
        run(self.bot.tick())
        m = self.channel.sent[0]
        self.assertIn("too big for Discord", m.content)
        self.assertEqual(m.view[0], "view")

    def test_other_upload_error_is_retried_not_posted_without_video(self):
        (self.app.previews_dir / "c01-v1.mp4").write_bytes(b"x")
        self.review([item()])
        self.channel.fail_files = HTTPException(403, 50013)
        run(self.bot.tick())
        self.assertEqual(self.channel.sent, [])
        self.assertIsNone(self.bot.book["items"][KEY]["message"])

    def test_failed_first_message_backs_off(self):
        self.review([item(file=None)])
        self.channel.fail = HTTPException(403, 50001)
        for t in (0, 10, 20, 50):                         # one try at T0, then nothing before 60 s
            self.clock[0] = T0 + t
            run(self.bot.tick())
        self.assertEqual(self.channel.attempts, 1)
        self.clock[0] = T0 + 61
        run(self.bot.tick())
        self.assertEqual(self.channel.attempts, 2)
        self.clock[0] = T0 + 61 + 119                     # the second wait is 120 s
        run(self.bot.tick())
        self.assertEqual(self.channel.attempts, 2)
        self.channel.fail = None
        self.clock[0] = T0 + 61 + 121
        run(self.bot.tick())
        self.assertEqual((self.channel.threads, self.channel.attempts), ([], 3))
        entry = self.book()["items"][KEY]
        self.assertEqual((entry["thread"], entry["message"]), (None, self.channel.sent[0].id))
        self.assertIn("Stream · Hook", self.channel.sent[0].content)
        self.assertIsNone(self.channel.sent[0].reference)  # the failed tries left no message to reply to
        self.clock[0] += 10
        run(self.bot.tick())
        self.assertEqual(self.channel.attempts, 3)        # sent: nothing more

    def test_new_version_replies_to_previous_message(self):
        self.review([item(file=None)])
        run(self.bot.tick())
        self.review([item(v=2, file=None)])
        self.clock[0] += 10
        run(self.bot.tick())
        first, second = self.channel.sent
        self.assertEqual(second.reference, ("ref", self.channel.id, first.id))
        self.assertEqual(second.allowed_mentions, "no-ping")
        self.assertIsNone(first.edits[-1]["view"])        # the old version's buttons are gone
        self.assertEqual(self.book()["items"][KEY]["message"], second.id)

    def test_old_thread_item_gets_plain_channel_message(self):
        t = FakeChannel(cid=555, name="Stream · Hook")
        self.bot.client.channels[t.id] = t
        old = t.get_partial_message(5)
        self.bot.book = {"items": {KEY: {"id": ds.short_id(KEY), "thread": t.id, "message": 5, "sig": "x",
                                         "closed": False}}}
        self.review([item(v=2, file=None)])
        run(self.bot.tick())
        self.assertEqual(t.sent, [])
        m = self.channel.sent[0]
        self.assertIsNone(m.reference)
        self.assertIsNone(old.edits[-1]["view"])          # buttons stripped in the old thread
        entry = self.book()["items"][KEY]
        self.assertEqual((entry["thread"], entry["message"]), (None, m.id))   # from now on: the channel
        self.review([item(v=3, file=None)])
        self.clock[0] += 10
        run(self.bot.tick())
        self.assertIsNone(self.channel.sent[0].edits[-1]["view"])
        self.assertEqual(self.channel.sent[1].reference, ("ref", self.channel.id, m.id))

    def test_failed_reply_retries_as_reply(self):
        self.review([item(file=None)])
        run(self.bot.tick())
        first = self.channel.sent[0]
        self.channel.fail = HTTPException(500)
        self.review([item(v=2, file=None)])
        self.clock[0] += 10
        run(self.bot.tick())
        self.channel.fail = None
        self.clock[0] += 61
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 2)
        self.assertEqual(self.channel.sent[1].reference, ("ref", self.channel.id, first.id))

    def test_upload_refused_on_reply_resends_as_reply(self):
        self.review([item(file=None)])
        run(self.bot.tick())
        first = self.channel.sent[0]
        (self.app.previews_dir / "c01-v2.mp4").write_bytes(b"x")
        self.channel.fail_files = HTTPException(413, 40005)
        self.review([item(v=2, file="c01-v2.mp4")])
        self.clock[0] += 10
        run(self.bot.tick())
        m = self.channel.sent[1]
        self.assertIn("too big for Discord", m.content)
        self.assertEqual(m.reference, ("ref", self.channel.id, first.id))

    def test_reply_after_failed_first_message_is_plain(self):
        self.bot.book = {"items": {KEY: {"id": ds.short_id(KEY), "thread": None, "message": None, "sig": "x",
                                         "closed": False}}}
        self.review([item(v=2, file=None)])
        run(self.bot.tick())
        self.assertIsNone(self.channel.sent[0].reference)

    def test_failed_day_post_waits_for_backoff(self):
        day = {"date": "2026-11-28", "n": 1, "why": "", "approved": [], "due": [], "left_out": [],
               "clips": [{"slot": "18:00", "name": "a", "platforms": ["tiktok"], "caption": "c"}]}
        self.review([], day=(200, day))
        self.channel.fail = HTTPException(500)
        with mock.patch.object(discordbot.postqueue, "day_lines", return_value=["18:00 a"]):
            for t in (0, 10, 30):
                self.clock[0] = T0 + t
                run(self.bot.tick())
            self.assertEqual(self.channel.attempts, 1)
            self.assertNotIn("2026-11-28", self.bot.book["days"])
            self.channel.fail = None
            self.clock[0] = T0 + 61
            run(self.bot.tick())
        self.assertEqual(self.channel.attempts, 2)
        self.assertEqual(self.bot.book["days"]["2026-11-28"]["message"], self.channel.sent[-1].id)

    def test_heartbeat_written_before_ops_run(self):
        self.review([item(file=None)])
        self.bot._state = "connected"
        self.clock[0] = T0 + 500
        seen = []
        real = self.bot._run_op

        async def spy(op, book):
            seen.append(json.loads((self.dir / "discord-status.json").read_text(encoding="utf-8")))
            await real(op, book)
        self.bot._run_op = spy
        run(self.bot.tick())
        self.assertEqual(seen, [{"state": "connected", "at": T0 + 500}])

    def test_at_most_three_new_messages_per_tick(self):
        self.review(items(5))
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 3)
        self.assertEqual(len(self.bot.book["items"]), 3)   # the other two are new again on the next tick
        self.clock[0] += 10
        run(self.bot.tick())
        self.assertEqual([sum(f"Clip {i}" in m.content for m in self.channel.sent) for i in range(5)], [1] * 5)
        self.clock[0] += 10
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 5)          # nothing twice

    def test_deferred_reply_goes_out_later_once(self):
        self.review(items(4))
        run(self.bot.tick())
        run(self.bot.tick())
        firsts = list(self.channel.sent)
        new = items(4)
        for it in new:
            it["version"] = 2
        self.review(new)
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 4 + 3)
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 4 + 4)
        run(self.bot.tick())
        self.assertEqual(len(self.channel.sent), 4 + 4)
        self.assertEqual(sorted(m.reference[2] for m in self.channel.sent[4:]), sorted(m.id for m in firsts))

    def test_long_video_too_big_skips_small_copy(self):
        big = self.app.previews_dir / "c01-v1.mp4"
        with open(big, "wb") as f:
            f.truncate(9_500_001)
        it = item()
        it["long"] = True
        self.review([it])
        with mock.patch.object(discordbot.postqueue, "small_copy") as sc:
            run(self.bot.tick())
        sc.assert_not_called()
        m = self.channel.sent[0]
        self.assertIn("too big for Discord: watch it on the dashboard", m.content)
        self.assertFalse(m.files)

    def test_too_long_for_any_bitrate_skips_small_copy(self):
        big = self.app.previews_dir / "c01-v1.mp4"
        with open(big, "wb") as f:
            f.truncate(9_500_001)
        self.review([item()])
        with mock.patch.object(discordbot, "_duration", return_value=900.0), \
                mock.patch.object(discordbot.postqueue, "small_copy") as sc:
            run(self.bot.tick())
        sc.assert_not_called()
        self.assertIn("too big for Discord", self.channel.sent[0].content)

    def test_book_saved_only_when_changed(self):
        self.review([item(file=None)])
        run(self.bot.tick())
        with mock.patch.object(self.bot, "_save_book") as save:
            self.clock[0] += 10
            run(self.bot.tick())
            save.assert_not_called()
            self.review([item(v=2, file=None)])
            self.clock[0] += 10
            run(self.bot.tick())
            save.assert_called_once()

    def test_not_the_processor_any_more_skips_the_sync(self):
        self.review([item(file=None)])
        self.bot._state = "connected"
        with mock.patch.object(discordbot.streams, "is_processor", return_value=False):
            run(self.bot.tick())
        self.assertEqual((self.http.calls, self.channel.sent), ([], []))
        self.assertFalse((self.app.data_dir / "discord.json").exists())
        self.assertEqual(json.loads((self.dir / "discord-status.json").read_text(encoding="utf-8"))["state"],
                         "not the processor PC")
        run(self.bot.tick())                              # the processor again: back to work
        self.assertEqual(len(self.channel.sent), 1)
        self.assertEqual(self.bot._state, "connected")

    def test_processor_again_rereads_the_book(self):
        """The other PC posted and saved while this one was not the processor: never sync on the frozen copy."""
        self.review([])
        with mock.patch.object(discordbot.streams, "is_processor", return_value=False):
            run(self.bot.tick())
        other = {"items": {"stream/222/c09": {"id": ds.short_id("stream/222/c09"), "thread": 9, "message": 8,
                                              "sig": "s", "closed": False}}}
        (self.app.data_dir / "discord.json").write_text(json.dumps(other), encoding="utf-8")
        run(self.bot.tick())
        self.assertIn("stream/222/c09", self.bot.book["items"])
        self.assertIn("stream/222/c09", self.book()["items"])

    def test_one_small_copy_per_tick(self):
        for i in range(2):
            with open(self.app.previews_dir / f"c0{i}-v1.mp4", "wb") as f:
                f.truncate(9_500_001)
        its = items(2)
        for i, it in enumerate(its):
            it["file"] = f"c0{i}-v1.mp4"
        self.review(its)
        small = self.dir / "small.mp4"
        small.write_bytes(b"x")
        with mock.patch.object(discordbot.postqueue, "small_copy", return_value=small) as sc:
            run(self.bot.tick())
            self.assertEqual(sc.call_count, 1)
            self.assertEqual(len(self.channel.sent), 1)
            self.clock[0] += 10
            run(self.bot.tick())
            self.assertEqual(sc.call_count, 2)
        self.assertEqual(len(self.channel.sent), 2)

    def test_unreadable_book_is_never_replaced(self):
        book = self.app.data_dir / "discord.json"
        book.write_text("{half", encoding="utf-8")
        with mock.patch.object(discordbot.time, "sleep") as sleep:
            bot = discordbot.Bot(self.app, http=self.http, ui=FakeUI(), now=lambda: self.clock[0],
                                 settings=self.bot.settings, status_path=self.dir / "discord-status.json")
        self.assertEqual(sleep.call_count, 2)             # three tries
        self.assertIsNone(bot.book)
        bot.client, bot.channel, bot._state = self.bot.client, self.channel, "connected"
        self.review([item(file=None)])
        run(bot.tick())
        self.assertEqual(book.read_text(encoding="utf-8"), "{half")
        self.assertEqual(self.channel.sent, [])
        self.assertEqual(bot._state, "discord.json unreadable")
        self.assertIn("discord.json", (self.dir / "discord.log").read_text(encoding="utf-8"))
        book.write_text("{}", encoding="utf-8")           # OneDrive finished syncing it
        run(bot.tick())
        self.assertEqual(len(self.channel.sent), 1)
        self.assertEqual(bot._state, "connected")

    def test_missing_book_is_a_first_run(self):
        self.assertEqual(self.bot.book, {})

    def test_status_file_written(self):
        self.review([])
        self.bot._state = "connected"
        run(self.bot.tick())
        self.assertEqual(json.loads((self.dir / "discord-status.json").read_text(encoding="utf-8")),
                         {"state": "connected", "at": T0})
        self.assertFalse(list(self.dir.glob("*.tmp")))

    def test_review_failure_skips_sync(self):
        self.with_item()
        self.review([])
        self.http.routes[("GET", "/api/review")] = OSError("down")
        run(self.bot.tick())
        self.assertFalse(self.bot.book["items"][KEY]["closed"])

    def test_day_only_from_8_and_cached_300s(self):
        self.review([])
        self.clock[0] = EARLY
        run(self.bot.tick())
        self.assertNotIn(("GET", "/api/posting/day", None), self.http.calls)
        self.clock[0] = T0
        run(self.bot.tick())
        self.clock[0] = T0 + 100
        run(self.bot.tick())
        self.assertEqual(self.http.calls.count(("GET", "/api/posting/day", None)), 1)
        self.clock[0] = T0 + 301
        run(self.bot.tick())
        self.assertEqual(self.http.calls.count(("GET", "/api/posting/day", None)), 2)

    def test_claude_failure_passes_last_known(self):
        self.review([])
        seen = []
        real = discordbot.discordsync.sync

        def spy(book, review, activity, claude, day, now):
            seen.append(claude)
            return real(book, review, activity, claude, day, now)
        run(self.bot.tick())
        self.http.routes[("GET", "/api/claude")] = OSError("down")
        with mock.patch.object(discordbot.discordsync, "sync", side_effect=spy):
            run(self.bot.tick())
        self.assertEqual(seen, [{"active": True, "at": T0}])

    def test_day_post_records_message(self):
        day = {"date": "2026-11-28", "n": 1, "why": "", "approved": [], "due": [], "left_out": [],
               "clips": [{"slot": "18:00", "name": "a", "platforms": ["tiktok"], "caption": "c"}]}
        self.review([], day=(200, day))
        with mock.patch.object(discordbot.postqueue, "day_lines", return_value=["18:00 a"]):
            run(self.bot.tick())
        m = self.channel.sent[-1]
        self.assertEqual(self.book()["days"]["2026-11-28"]["message"], m.id)
        self.assertIn("Posts for 2026-11-28", m.content)


# ---- helpers, status, lifecycle ------------------------------------------------------------------------------

class RealUI(unittest.TestCase):
    def test_reference_tolerates_deleted_message_and_no_ping(self):
        ui = discordbot._DiscordUI()
        ref = ui.reference(77, 5)
        self.assertEqual((ref.channel_id, ref.message_id, ref.fail_if_not_exists), (77, 5, False))
        self.assertFalse(ui.no_ping().replied_user)

    def test_no_thread_helper_left(self):
        self.assertFalse(hasattr(discordbot._DiscordUI, "create_thread"))


class Helpers(Base):
    def test_rows_wrap_at_five(self):
        btns = [{"label": str(i), "custom_id": str(i), "style": "secondary"} for i in range(6)]
        self.assertEqual([len(r) for r in discordbot.rows(btns)], [5, 1])
        sel = {"label": "Leave out…", "custom_id": "s", "style": "select", "options": ["a"]}
        self.assertEqual([len(r) for r in discordbot.rows(btns[:2] + [sel])], [2, 1])

    def test_truncation(self):
        self.assertEqual(len(discordbot.clip("x" * 3000, 2000)), 2000)
        self.assertEqual(discordbot.clip("abc", 10), "abc")

    def test_missing_library_status_not_installed(self):
        with mock.patch.dict(sys.modules, {"discord": None}):
            self.assertEqual(self.bot.status(), "not installed")
            self.bot.start()
        self.assertIsNone(self.bot._thread)

    def test_start_rereads_the_book(self):
        (self.app.data_dir / "discord.json").write_text(json.dumps({"items": {"x": {"closed": True}}}),
                                                        encoding="utf-8")
        with mock.patch.object(discordbot, "have_library", return_value=True), \
                mock.patch.object(self.bot, "run_client"):
            self.bot.start()
            self.bot._thread.join(5)
        self.assertEqual(self.bot.book, {"items": {"x": {"closed": True}}})

    def test_click_on_a_pc_that_is_not_the_processor_is_left_alone(self):
        msg = self.with_item()
        it = interaction(ds.custom_id("ap", KEY, 2), message=msg)
        with mock.patch.object(discordbot.streams, "is_processor", return_value=False):
            run(self.bot.handle(it))
        self.assertEqual((it.calls, self.http.calls), ([], []))   # the processor's bot answers it
        self.assertFalse((self.app.data_dir / "discord.json").exists())

    def test_not_processor_status_and_start_noop(self):
        with mock.patch.object(discordbot.streams, "is_processor", return_value=False):
            self.assertEqual(self.bot.status(), "not the processor PC")
            self.bot.start()
        self.assertIsNone(self.bot._thread)

    def test_token_wrong_status(self):
        class LoginFailure(Exception):
            pass
        bot = discordbot.Bot(self.app, http=self.http, ui=FakeUI(), client_factory=lambda b: FakeClient(
            fail=LoginFailure("Improper token")), settings=lambda: {"on": True, "token": "bad", "channel_id": "77",
                                                                   "user_id": "1"},
            status_path=self.dir / "s.json")
        with mock.patch.object(discordbot, "have_library", return_value=True):
            bot.run_client()
            self.assertEqual(bot.status(), "token wrong")

    def test_fit_keeps_the_last_line(self):
        out = discordbot.fit("x" * 3000, "too big for Discord: watch it on the dashboard")
        self.assertEqual(len(out), 2000)
        self.assertTrue(out.endswith("\ntoo big for Discord: watch it on the dashboard"))

    def test_result_line_survives_long_message(self):
        msg = self.with_item(msg=FakeMessage(5, "y" * 1999))
        run(self.bot.handle(interaction(ds.custom_id("ap", KEY, 2), message=msg)))
        self.assertEqual(len(msg.content), 2000)
        self.assertTrue(msg.content.endswith("\nApproved v2."))

    def test_dashboard_down_fixed_sentence(self):
        msg = self.with_item()
        self.http.default = OSError("secret detail")
        it = interaction(ds.custom_id("ap", KEY, 2), message=msg)
        run(self.bot.handle(it))
        self.assertEqual(it.calls[-1], ("followup", "The dashboard did not answer.", True))

    def test_test_message_sends_on_the_bot_loop(self):
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        self.addCleanup(lambda: (loop.call_soon_threadsafe(loop.stop), t.join(5), loop.close()))
        self.bot._loop, self.bot._state = loop, "connected"
        with mock.patch.object(discordbot, "have_library", return_value=True):
            self.assertIsNone(self.bot.test_message())
        self.assertEqual(self.channel.sent[-1].content, discordbot.TEST_TEXT)

    def test_stop_keeps_a_thread_that_did_not_end(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.bot._thread = threading.Thread(target=gate.wait, daemon=True)
        self.bot._thread.start()
        old = self.bot._thread
        with mock.patch.object(old, "join"):
            self.bot.stop()
        self.assertIs(self.bot._thread, old)
        with mock.patch.object(discordbot, "have_library", return_value=True),                 mock.patch.object(discordbot.threading, "Thread") as th:
            self.bot.start()
        th.assert_not_called()

    def test_log_file_is_capped(self):
        log = self.dir / "discord.log"
        log.write_bytes(b"x" * (discordbot.LOG_MAX + 1))
        discordbot._log("hello")
        self.assertEqual(log.read_text(encoding="utf-8").strip().split("  ", 1)[-1], "hello")
        self.assertTrue((self.dir / "discord.log.1").exists())

    def test_stopping_while_the_old_thread_lives(self):
        self.assertFalse(self.bot.stopping())
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.bot._thread = threading.Thread(target=gate.wait, daemon=True)
        self.bot._thread.start()
        self.assertFalse(self.bot.stopping())
        self.bot._stop.set()
        self.assertTrue(self.bot.stopping())

    def test_test_message_when_not_connected(self):
        self.assertIn("not connected", self.bot.test_message())


if __name__ == "__main__":
    unittest.main()
