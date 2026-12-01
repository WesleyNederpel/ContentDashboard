"""dashboard settings routes: TikTok login (PKCE), keys, links, manual numbers. Secrets never come back."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import credentials  # noqa: E402
import dashboard  # noqa: E402
import statsstore  # noqa: E402


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.old_path, credentials.PATH = credentials.PATH, self.dir / "secrets.json"
        app = dashboard.App(port=0)
        app.data_dir = self.dir / "data"
        self.httpd = dashboard.make_server(port=0, app=app)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        credentials.PATH = self.old_path
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"localhost:{self.port}", "X-ClipEditor": "1", "Origin": f"http://localhost:{self.port}"}
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8")
        conn.close()
        return resp, data

    def test_tiktok_login_redirects_with_pkce(self):
        credentials.put("tiktok", client_key="CK", client_secret="CS")
        resp, _ = self.request("GET", "/tiktok/login")
        self.assertEqual(resp.status, 302)
        loc = urllib.parse.urlparse(resp.getheader("Location"))
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual(loc.netloc, "www.tiktok.com")
        self.assertEqual((q["client_key"], q["code_challenge_method"]), ("CK", "S256"))
        self.assertIn(q["state"], self.httpd.app.oauth)

    def test_callback_rejects_wrong_state(self):
        resp, data = self.request("GET", "/tiktok/callback/?code=C&state=forged")
        self.assertEqual(resp.status, 400)
        self.assertIn("state", data)

    def test_callback_stores_tokens(self):
        credentials.put("tiktok", client_key="CK", client_secret="CS")
        self.httpd.app.oauth["S1"] = ("VERIFIER", 10 ** 12)
        seen = {}

        def fake_exchange(creds, code, verifier):
            seen.update(code=code, verifier=verifier)
            return {"access_token": "AT", "refresh_token": "RT", "expires_at": 1, "refresh_expires_at": 2}

        old, dashboard.tiktok.exchange_code = dashboard.tiktok.exchange_code, fake_exchange
        try:
            resp, _ = self.request("GET", "/tiktok/callback/?code=C9&state=S1&scopes=video.list")
        finally:
            dashboard.tiktok.exchange_code = old
        self.assertEqual(resp.status, 302)
        self.assertEqual(seen, {"code": "C9", "verifier": "VERIFIER"})
        self.assertEqual(credentials.get("tiktok")["access_token"], "AT")
        self.assertTrue(credentials.status()["tiktok"]["connected"])
        self.assertNotIn("S1", self.httpd.app.oauth)  # a state works once

    def test_youtube_login_redirects_to_google(self):
        credentials.put("youtube", client_id="CID", client_secret="CS")
        resp, _ = self.request("GET", "/youtube/login")
        self.assertEqual(resp.status, 302)
        loc = urllib.parse.urlparse(resp.getheader("Location"))
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual((loc.netloc, q["client_id"], q["access_type"]), ("accounts.google.com", "CID", "offline"))
        self.assertIn(q["state"], self.httpd.app.oauth)

    def test_youtube_login_without_client_goes_to_settings(self):
        resp, _ = self.request("GET", "/youtube/login")
        self.assertEqual((resp.status, resp.getheader("Location")), (302, "/#settings"))

    def test_youtube_callback_bad_state_400(self):
        self.httpd.app.oauth["S1"] = ("VERIFIER", 10 ** 12)        # a TikTok state does not log in Google
        resp, data = self.request("GET", "/youtube/callback?code=C&state=S1")
        self.assertEqual(resp.status, 400)
        self.assertIn("state", data)
        resp, _ = self.request("GET", "/youtube/callback?error=access_denied")
        self.assertEqual(resp.status, 400)

    def test_youtube_callback_stores_tokens(self):
        credentials.put("youtube", client_id="CID", client_secret="CS", reconnect=True)
        self.httpd.app.oauth["yt-S1"] = ("VERIFIER", 10 ** 12)
        seen = {}

        def fake_exchange(creds, code, verifier):
            seen.update(code=code, verifier=verifier)
            return {"token": "AT", "refresh": "RT", "token_expires_at": 1}

        old, dashboard.youtube_auth.exchange_code = dashboard.youtube_auth.exchange_code, fake_exchange
        try:
            resp, _ = self.request("GET", "/youtube/callback?code=C9&state=yt-S1&scope=x")
        finally:
            dashboard.youtube_auth.exchange_code = old
        self.assertEqual((resp.status, resp.getheader("Location")), (302, "/#settings"))
        self.assertEqual(seen, {"code": "C9", "verifier": "VERIFIER"})
        self.assertEqual(credentials.get("youtube")["refresh"], "RT")
        self.assertEqual(credentials.status()["youtube"]["analytics"], "connected")
        self.assertNotIn("yt-S1", self.httpd.app.oauth)

    def test_youtube_client_fields_save_and_stay_hidden(self):
        resp, data = self.request("POST", "/api/settings/youtube", {"client_id": "CID.apps", "client_secret": "GOCSPX-1"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(credentials.get("youtube")["client_id"], "CID.apps")
        self.assertNotIn("GOCSPX", data)
        self.assertEqual(json.loads(data)["youtube"]["analytics"], "needs login")

    def test_settings_response_has_no_secrets(self):
        resp, data = self.request("POST", "/api/settings/youtube", {"api_key": "SECRETKEY123", "handle": "wesley"})
        self.assertEqual(resp.status, 200)
        self.assertNotIn("SECRETKEY123", data)
        self.assertTrue(json.loads(data)["youtube"]["connected"])
        resp, data = self.request("POST", "/api/settings/tiktok", {"client_key": "CK", "client_secret": "SHHH"})
        self.assertNotIn("SHHH", data)
        resp, _ = self.request("POST", "/api/settings/nope", {"x": 1})
        self.assertEqual(resp.status, 404)

    def test_masked_key_refused(self):
        """Developer portals show keys as •••• until revealed; copying that copies the dots, not the key."""
        credentials.put("tiktok", client_key="REALKEY", client_secret="REALSECRET")
        resp, data = self.request("POST", "/api/settings/tiktok",
                                  {"client_key": "••••••••••••••••1", "client_secret": "•" * 17})
        self.assertEqual(resp.status, 400)
        self.assertIn("hidden", json.loads(data)["error"])
        self.assertEqual(credentials.get("tiktok")["client_key"], "REALKEY")
        resp, _ = self.request("POST", "/api/settings/youtube", {"api_key": "AIzaOK", "handle": "wesléy"})
        self.assertEqual(resp.status, 200)  # a handle may have accents; only keys must be plain ASCII

    def test_twitch_login_may_have_accents_and_saves(self):
        resp, data = self.request("POST", "/api/settings/twitch",
                                  {"client_id": "abc123", "client_secret": "SHHH", "login": "wesléy"})
        self.assertEqual(resp.status, 200)
        self.assertNotIn("SHHH", data)
        self.assertTrue(json.loads(data)["twitch"]["connected"])
        self.assertEqual(credentials.get("twitch")["login"], "wesléy")
        credentials.put("twitch", access_token="OLDAPPTOKEN", token_expires_at=2 * 10 ** 9)
        self.request("POST", "/api/settings/twitch", {"client_secret": "NEWSECRET"})
        self.assertEqual(credentials.get("twitch")["access_token"], "")  # cached token belonged to the old secret
        resp, _ = self.request("POST", "/api/settings/twitch", {"client_id": "••••••••1", "client_secret": "x"})
        self.assertEqual(resp.status, 400)  # keys still must be plain ASCII
        self.assertEqual(credentials.get("twitch")["client_id"], "abc123")

    def test_instagram_unified_token_saved_with_account_id(self):
        seen = []

        def accept(app_secret, token, account_id="", **kw):
            seen.append((app_secret, token, account_id))
            return {"access_token": token, "account_id": account_id, "token_created": 1.0}
        with mock.patch.object(dashboard.instagram, "accept_token", accept):
            resp, _ = self.request("POST", "/api/settings/instagram",
                                   {"app_secret": "S", "token": "EAGX", "account_id": "1784"})
            self.assertEqual(resp.status, 200)
            self.assertEqual(seen, [("S", "EAGX", "1784")])
            self.assertEqual(credentials.get("instagram")["account_id"], "1784")
            resp, _ = self.request("POST", "/api/settings/instagram", {"token": "EAGY"})  # ID kept from before
            self.assertEqual(seen[-1], ("S", "EAGY", "1784"))

    def test_twitch_is_not_a_stats_platform(self):
        resp, _ = self.request("POST", "/api/manual", {"platform": "twitch", "post_id": "1", "views": 5})
        self.assertEqual(resp.status, 400)

    def test_manual_entry_becomes_snapshot(self):
        resp, _ = self.request("POST", "/api/manual", {"platform": "instagram", "post_id": "", "views": "1.200",
                                                       "url": "https://www.instagram.com/reel/AAA/", "likes": "50"})
        self.assertEqual(resp.status, 200)
        rows = statsstore.read_rows(self.dir / "data")
        self.assertEqual((rows[0]["views"], rows[0]["source"], rows[0]["post_id"]),
                         (1200, "manual", "https://www.instagram.com/reel/AAA/"))
        self.assertTrue(rows[0]["fetched_at"].endswith("Z"))

    def test_link_then_not_unlinked(self):
        self.request("POST", "/api/manual", {"platform": "tiktok", "post_id": "77", "url": "u", "views": 5})
        _, data = self.request("GET", "/api/unlinked")
        self.assertEqual([r["post_id"] for r in json.loads(data)], ["77"])
        resp, _ = self.request("POST", "/api/link", {"video": "lava", "platform": "tiktok", "post_id": "77", "url": "u"})
        self.assertEqual(resp.status, 200)
        _, data = self.request("GET", "/api/unlinked")
        self.assertEqual(json.loads(data), [])
        _, data = self.request("GET", "/api/stats")
        self.assertEqual(json.loads(data)["links"]["lava"]["tiktok"]["id"], "77")


    def test_unlink_puts_post_on_no_auto(self):
        self.request("POST", "/api/manual", {"platform": "tiktok", "post_id": "77", "url": "u", "views": 5})
        self.request("POST", "/api/link", {"video": "lava", "platform": "tiktok", "post_id": "77", "url": "u"})
        resp, _ = self.request("POST", "/api/unlink", {"video": "lava", "platform": "tiktok"})
        self.assertEqual(resp.status, 200)
        links = statsstore.load_links(self.dir / "data")
        self.assertNotIn("tiktok", links.get("lava", {}))
        self.assertEqual(links["_no_auto"], ["tiktok:77"])
        _, data = self.request("GET", "/api/unlinked")
        self.assertEqual([r["post_id"] for r in json.loads(data)], ["77"])

    def test_unlink_missing_fields_400(self):
        resp, data = self.request("POST", "/api/unlink", {"video": "lava"})
        self.assertEqual(resp.status, 400)
        self.assertIn("video and platform are needed", data.decode() if isinstance(data, bytes) else data)

    def test_unlink_not_linked_404(self):
        resp, _ = self.request("POST", "/api/unlink", {"video": "lava", "platform": "tiktok"})
        self.assertEqual(resp.status, 404)


class FakeBot:
    def __init__(self, status="connected", problem=None, stopping=False):
        self.calls, self._status, self.problem, self._stopping = [], status, problem, stopping

    def stopping(self):
        return self._stopping

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def status(self):
        return self._status

    def test_message(self):
        self.calls.append("test")
        return self.problem


class DiscordSettings(unittest.TestCase):
    tearDown, request = Settings.tearDown, Settings.request    # same temp secrets + server, without re-running its tests

    def setUp(self):
        Settings.setUp(self)
        self.app = self.httpd.app
        self.startup = []
        self.app.write_startup = lambda: self.startup.append("write")      # never a real shortcut
        self.app.remove_startup = lambda: self.startup.append("remove")

    def saved(self):
        credentials.put("discord", token="T.k", channel_id="1", user_id="2")

    def test_discord_on_needs_saved_settings(self):
        self.app.discord = bot = FakeBot()
        resp, data = self.request("POST", "/api/discord", {"on": True})
        self.assertEqual(resp.status, 409)
        self.assertIn("Save the bot token, channel id and your user id first.", data)
        self.assertEqual((bot.calls, self.startup, credentials.get("discord")), ([], [], {}))

    def test_discord_on_shortcut_failure_leaves_it_off(self):
        self.saved()
        self.app.discord = bot = FakeBot()

        def boom():
            raise OSError("no powershell")
        self.app.write_startup = boom
        resp, data = self.request("POST", "/api/discord", {"on": True})
        self.assertEqual(resp.status, 409)
        self.assertIn("Could not create the startup shortcut: no powershell", data)
        self.assertFalse(credentials.get("discord").get("on"))
        self.assertEqual(bot.calls, [])

    def test_discord_on_in_engine_mode_writes_no_login_shortcut(self):
        # Inside the Stream App the app starts the engine at login; a --background shortcut would start a second
        # server without CLIPEDITOR_DATA. So engine mode never writes it and removes a stale one.
        self.saved()
        self.app.engine = True
        self.app.discord = bot = FakeBot()
        resp, _ = self.request("POST", "/api/discord", {"on": True})
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.startup, ["remove"])
        self.assertTrue(credentials.get("discord")["on"])
        self.assertEqual(bot.calls, ["start"])

    def test_discord_off_shortcut_failure_still_turns_off(self):
        self.saved()
        credentials.put("discord", on=True)
        self.app.discord = bot = FakeBot()

        def boom():
            raise OSError("locked")
        self.app.remove_startup = boom
        resp, data = self.request("POST", "/api/discord", {"on": False})
        self.assertEqual(resp.status, 409)
        self.assertIn("locked", data)
        self.assertFalse(credentials.get("discord")["on"])
        self.assertEqual(bot.calls, ["stop"])

    def test_idle_false_while_discord_on(self):
        self.app.last_beat = 0
        self.assertTrue(self.app.idle(now=10 ** 6))
        credentials.put("discord", on=True)
        with mock.patch.object(dashboard.streams, "is_processor", return_value=True):
            self.assertFalse(self.app.idle(now=10 ** 6))

    def test_idle_ignores_discord_on_another_pc(self):
        self.app.last_beat = 0
        credentials.put("discord", on=True)
        with mock.patch.object(dashboard.streams, "is_processor", return_value=False):
            self.assertTrue(self.app.idle(now=10 ** 6))

    def test_becoming_the_processor_starts_the_bot(self):
        credentials.put("discord", on=True)
        self.app.discord = bot = FakeBot()
        with mock.patch.object(dashboard.streams, "is_processor", return_value=True):
            self.app.idle(now=10 ** 6)               # the first look: serve() started it already
        self.assertEqual(bot.calls, [])
        with mock.patch.object(dashboard.streams, "is_processor", return_value=False):
            self.app.idle(now=10 ** 6)
        with mock.patch.object(dashboard.streams, "is_processor", return_value=True):
            self.app.idle(now=10 ** 6)
            self.app.idle(now=10 ** 6)               # once: a bot that ended (token wrong) is not restarted
        self.assertEqual(bot.calls, ["start"])

    def test_discord_on_while_still_stopping_is_409(self):
        self.saved()
        self.app.discord = bot = FakeBot(stopping=True)
        resp, data = self.request("POST", "/api/discord", {"on": True})
        self.assertEqual(resp.status, 409)
        self.assertIn("Discord is still stopping; try again in a minute.", data)
        self.assertFalse(credentials.get("discord").get("on"))
        self.assertEqual((bot.calls, self.startup), ([], []))

    def test_discord_status_hides_values(self):
        credentials.put("discord", token="SECRET.TOKEN", channel_id="123", user_id="456", on=True)
        self.app.discord = FakeBot("connected")
        resp, data = self.request("GET", "/api/discord")
        self.assertEqual(json.loads(data), {"on": True, "status": "connected", "has_token": True,
                                            "channel": True, "user": True})
        for secret in ("SECRET.TOKEN", "123", "456"):
            self.assertNotIn(secret, data)

    def test_discord_status_off_and_not_installed(self):
        self.assertEqual(json.loads(self.request("GET", "/api/discord")[1])["status"], "off")
        credentials.put("discord", on=True)
        with mock.patch.object(dashboard.streams, "is_processor", return_value=True):
            self.assertEqual(json.loads(self.request("GET", "/api/discord")[1])["status"], "not installed")
        with mock.patch.object(dashboard.streams, "is_processor", return_value=False):
            self.assertEqual(json.loads(self.request("GET", "/api/discord")[1])["status"], "not the processor PC")
        resp, data = self.request("POST", "/api/discord/test")
        self.assertEqual(resp.status, 409)
        self.assertIn("not installed", data)

    def test_discord_settings_save_and_hidden(self):
        resp, data = self.request("POST", "/api/settings/discord",
                                  {"token": "AbC.dEf-123", "channel_id": "111", "user_id": "222"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(credentials.get("discord")["channel_id"], "111")
        self.assertNotIn("AbC.dEf-123", data)

    def test_discord_settings_rejects_non_digit_ids(self):
        for field in ("channel_id", "user_id"):
            resp, data = self.request("POST", "/api/settings/discord", {field: "12ab"})
            self.assertEqual(resp.status, 400)
            self.assertIn(field, data)
        self.assertEqual(credentials.get("discord"), {})

    def test_discord_on_starts_bot_and_writes_shortcut(self):
        self.saved()
        self.app.discord = bot = FakeBot()
        resp, data = self.request("POST", "/api/discord", {"on": True})
        self.assertEqual(resp.status, 200)
        self.assertTrue(credentials.get("discord")["on"])
        self.assertEqual((bot.calls, self.startup), (["start"], ["write"]))
        self.assertTrue(json.loads(data)["on"])

    def test_discord_off_stops_bot_and_removes_shortcut(self):
        credentials.put("discord", on=True)
        self.app.discord = bot = FakeBot()
        self.request("POST", "/api/discord", {"on": False})
        self.assertFalse(credentials.get("discord")["on"])
        self.assertEqual((bot.calls, self.startup), (["stop"], ["remove"]))

    def test_discord_on_must_be_bool(self):
        self.assertEqual(self.request("POST", "/api/discord", {"on": "yes"})[0].status, 400)

    def test_discord_test_message(self):
        credentials.put("discord", on=True)
        self.app.discord = FakeBot()
        resp, data = self.request("POST", "/api/discord/test")
        self.assertEqual((resp.status, json.loads(data)), (200, {"ok": True}))
        self.app.discord = FakeBot(problem="channel not found")
        resp, data = self.request("POST", "/api/discord/test")
        self.assertEqual(resp.status, 409)
        self.assertIn("channel not found", data)


if __name__ == "__main__":
    unittest.main()
