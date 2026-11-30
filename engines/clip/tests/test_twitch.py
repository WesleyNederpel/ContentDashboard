"""platforms.twitch: app token, my latest VODs, live check and a VOD's viewer clips via Helix."""
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import twitch  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FIX = HERE / "fixtures" / "platforms"
NOW = 1_800_000_000.0
VIDEO = {"id": "2001", "title": "Hardcore Minecraft dag 12", "created_at": "2026-11-02T19:00:00Z",
         "duration": 11313, "url": "https://www.twitch.tv/videos/2001"}
LATER_CLIP = {"id": "ClipLater", "video_id": "2001", "title": "Op de volgende pagina", "view_count": 4,
              "created_at": "2026-11-02T20:00:00Z", "duration": 15.0, "vod_offset": 3000.5}


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeTwitch:
    def __init__(self, live=False, friend=False):
        self.calls = []  # (method, url, params, data, headers)
        self.live = live
        self.friend = friend

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, dict(params or {}), dict(data or {}), dict(headers or {})))
        if url == "https://id.twitch.tv/oauth2/token":
            assert form
            return fixture("twitch_token.json")
        assert url.startswith("https://api.twitch.tv/helix/")
        assert headers["Client-Id"] == "CID" and headers["Authorization"].startswith("Bearer ")
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "users":
            return fixture("twitch_users.json")
        if endpoint == "videos":
            if params.get("id") == "3001":
                return fixture("twitch_video_one.json")
            if "id" in params:
                return {"data": [], "pagination": {}}
            return fixture("twitch_friend_videos.json" if self.friend else "twitch_videos.json")
        if endpoint == "streams":
            return fixture("twitch_streams_live.json" if self.live else "twitch_streams_offline.json")
        if endpoint == "clips":
            if "id" in params:
                names = {"ClipMine": "twitch_clip_one.json", "ClipFresh": "twitch_clip_fresh.json"}
                return fixture(names[params["id"]]) if params["id"] in names else {"data": [], "pagination": {}}
            if params.get("after") == "CUR1":
                return {"data": [LATER_CLIP], "pagination": {}}
            return fixture("twitch_clips.json")
        raise AssertionError(url)


def creds(**over):
    c = {"client_id": "CID", "client_secret": "CS", "login": "wesley",
         "access_token": "apptoken.OLD", "token_expires_at": NOW + 3600}
    c.update(over)
    return c


class Twitch(unittest.TestCase):
    def test_clip_shape_and_null_offset(self):
        got = twitch.clip(creds(), "ClipMine", http=FakeTwitch(), now=lambda: NOW)
        self.assertEqual(got, {"id": "ClipMine", "video_id": "3001", "vod_offset": 5025.0,
                               "created_at": "2026-11-02T21:24:10Z", "duration": 28.4})
        self.assertIsInstance(got["vod_offset"], float)
        fresh = twitch.clip(creds(), "ClipFresh", http=FakeTwitch(), now=lambda: NOW)
        self.assertEqual((fresh["video_id"], fresh["vod_offset"]), ("", None))

    def test_clip_not_found_is_none(self):
        self.assertIsNone(twitch.clip(creds(), "Nope", http=FakeTwitch(), now=lambda: NOW))

    def test_video_by_id_shape(self):
        fake = FakeTwitch()
        self.assertEqual(twitch.video(creds(), "3001", http=fake, now=lambda: NOW),
                         {"id": "3001", "title": "Avondstream", "created_at": "2026-11-02T20:00:00Z",
                          "duration": 10800, "url": "https://www.twitch.tv/videos/3001"})
        self.assertEqual(fake.calls[-1][2], {"id": "3001"})
        self.assertIsNone(twitch.video(creds(), "9", http=fake, now=lambda: NOW))

    def test_parse_duration(self):
        self.assertEqual(twitch.parse_duration("3h8m33s"), 11313)
        self.assertEqual(twitch.parse_duration("45m"), 2700)
        self.assertEqual(twitch.parse_duration("59s"), 59)
        self.assertEqual(twitch.parse_duration(""), 0)
        self.assertEqual(twitch.parse_duration(None), 0)
        self.assertEqual(twitch.parse_duration("soon"), 0)

    def test_token_reused_until_10_min_left(self):
        fake = FakeTwitch()
        self.assertIsNone(twitch.app_token(creds(token_expires_at=NOW + 601), http=fake, now=lambda: NOW))
        self.assertEqual(fake.calls, [])
        new = twitch.app_token(creds(token_expires_at=NOW + 599), http=fake, now=lambda: NOW)
        self.assertEqual(new, {"access_token": "apptoken.NEW", "token_expires_at": NOW + 5184000})
        method, url, _, sent, _ = fake.calls[0]
        self.assertEqual((method, url), ("POST", "https://id.twitch.tv/oauth2/token"))
        self.assertEqual(sent, {"client_id": "CID", "client_secret": "CS", "grant_type": "client_credentials"})
        self.assertIsNotNone(twitch.app_token(creds(access_token=""), http=fake, now=lambda: NOW))

    def test_fresh_token_used_and_handed_back(self):
        fake, saved = FakeTwitch(), []
        twitch.is_live(creds(token_expires_at=NOW + 10), http=fake, now=lambda: NOW, on_tokens=saved.append)
        self.assertEqual(saved, [{"access_token": "apptoken.NEW", "token_expires_at": NOW + 5184000}])
        self.assertEqual(fake.calls[-1][4]["Authorization"], "Bearer apptoken.NEW")
        saved.clear()
        twitch.is_live(creds(), http=fake, now=lambda: NOW, on_tokens=saved.append)
        self.assertEqual(saved, [])  # cached token still good: nothing to store
        self.assertEqual(fake.calls[-1][4]["Authorization"], "Bearer apptoken.OLD")

    def test_latest_vods_shape(self):
        fake = FakeTwitch()
        vods = twitch.latest_vods(creds(), http=fake, now=lambda: NOW, first=2)
        self.assertEqual(vods[0], VIDEO)
        self.assertEqual([v["id"] for v in vods], ["2001", "2002"])
        self.assertEqual(vods[1]["duration"], 2700)
        self.assertIsInstance(vods[0]["duration"], int)
        self.assertEqual(fake.calls[0][1:3], ("https://api.twitch.tv/helix/users", {"login": "wesley"}))
        self.assertEqual(fake.calls[1][1:3], ("https://api.twitch.tv/helix/videos",
                                              {"user_id": "141981764", "type": "archive", "first": 2}))

    def test_latest_vods_duration_is_always_int(self):
        def odd(method, url, **kw):
            if url.endswith("/users"):
                return fixture("twitch_users.json")
            return {"data": [{**fixture("twitch_videos.json")["data"][0], "duration": ""}]}
        self.assertEqual(twitch.latest_vods(creds(), http=odd, now=lambda: NOW)[0]["duration"], 0)

    def test_unknown_channel_is_an_error(self):
        def none(method, url, **kw):
            return {"data": []}
        with self.assertRaises(PlatformError) as cm:
            twitch.latest_vods(creds(), http=none, now=lambda: NOW)
        self.assertIn("wesley", str(cm.exception))

    def test_is_live_true_and_false(self):
        self.assertTrue(twitch.is_live(creds(), http=FakeTwitch(live=True), now=lambda: NOW))
        fake = FakeTwitch(live=False)
        self.assertFalse(twitch.is_live(creds(), http=fake, now=lambda: NOW))
        self.assertEqual(fake.calls[-1][1:3], ("https://api.twitch.tv/helix/streams", {"user_login": "wesley"}))

    def test_clip_offset_from_vod_offset(self):
        clips = twitch.vod_clips(creds(), VIDEO, http=FakeTwitch(), now=lambda: NOW)
        c = clips[0]
        self.assertEqual((c["id"], c["title"], c["offset"], c["duration"], c["views"]),
                         ("ClipWithOffset", "Die creeper!", 1957.0, 30.0, 120))
        self.assertIsInstance(c["offset"], float)

    def test_clip_offset_fallback_from_created_at(self):
        """Twitch fills vod_offset in later: a fresh clip is placed from its creation time, not dropped."""
        c = next(c for c in twitch.vod_clips(creds(), VIDEO, http=FakeTwitch(), now=lambda: NOW) if c["id"] == "ClipFresh")
        self.assertEqual(c["offset"], 600 - 25.5)  # made 10 min into the VOD, the clip covers the 25.5 s before
        self.assertEqual((c["duration"], c["views"]), (25.5, 7))

    def test_clip_from_other_vod_dropped(self):
        ids = [c["id"] for c in twitch.vod_clips(creds(), VIDEO, http=FakeTwitch(), now=lambda: NOW)]
        self.assertNotIn("ClipOtherVod", ids)
        self.assertEqual(ids[:2], ["ClipWithOffset", "ClipFresh"])

    def test_clips_follow_cursor(self):
        fake = FakeTwitch()
        clips = twitch.vod_clips(creds(), VIDEO, http=fake, now=lambda: NOW)
        self.assertEqual([c["id"] for c in clips], ["ClipWithOffset", "ClipFresh", "ClipLater"])
        first, second = fake.calls[-2][2], fake.calls[-1][2]
        self.assertEqual(first, {"broadcaster_id": "141981764", "started_at": "2026-11-02T19:00:00Z",
                                 "ended_at": "2026-11-02T22:08:33Z", "first": 100})
        self.assertEqual(second, {**first, "after": "CUR1"})

    def test_401_is_reconnect(self):
        err = urllib.error.HTTPError("https://api.twitch.tv/helix/users", 401, "Unauthorized", {},
                                     io.BytesIO(b'{"error":"Unauthorized","status":401,"message":"Invalid OAuth token"}'))
        with mock.patch("platforms.base.urllib.request.urlopen", side_effect=err):
            with self.assertRaises(PlatformError) as cm:
                twitch.latest_vods(creds(), now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_refused_client_secret_is_reconnect(self):
        def refuse(method, url, **kw):
            raise PlatformError("HTTP 400: invalid client secret")
        with self.assertRaises(PlatformError) as cm:
            twitch.is_live(creds(access_token=""), http=refuse, now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_transient_token_failure_is_not_reconnect(self):
        """A wifi blip or a Twitch 5xx while fetching the token must not say "reconnect Twitch"."""
        for message in ("request failed: <urlopen error timed out>", "HTTP 503: Service Unavailable"):
            def flaky(method, url, message=message, **kw):
                raise PlatformError(message)
            with self.assertRaises(PlatformError) as cm:
                twitch.is_live(creds(access_token=""), http=flaky, now=lambda: NOW)
            self.assertFalse(cm.exception.reconnect, message)
            self.assertIn(message, str(cm.exception))

    def test_token_failure_already_flagged_reconnect_stays_reconnect(self):
        def flagged(method, url, **kw):
            raise PlatformError("HTTP 401: nope", reconnect=True)
        with self.assertRaises(PlatformError) as cm:
            twitch.app_token(creds(access_token=""), http=flagged, now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)


if __name__ == "__main__":
    unittest.main()
