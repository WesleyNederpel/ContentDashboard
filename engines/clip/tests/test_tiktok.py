"""platforms.tiktok: desktop Login Kit (PKCE) and my videos' stats via /v2/video/list/."""
import hashlib
import json
import sys
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import tiktok  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FIX = HERE / "fixtures" / "platforms"
NOW = 1_800_000_000.0


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeTikTok:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, dict(params or {}), dict(data or {}), dict(headers or {})))
        if url.endswith("/oauth/token/"):
            assert form
            return fixture("tiktok_token.json")
        if "/video/list/" in url:
            assert headers["Authorization"].startswith("Bearer ")
            return fixture("tiktok_videos_p2.json" if data.get("cursor") else "tiktok_videos_p1.json")
        raise AssertionError(url)


def creds(**over):
    c = {"client_key": "CK", "client_secret": "CS", "access_token": "act.OLD", "refresh_token": "rft.OLD",
         "expires_at": NOW + 3600, "refresh_expires_at": NOW + 86400 * 100}
    c.update(over)
    return c


class TikTok(unittest.TestCase):
    def test_pkce_challenge_is_hex_sha256(self):
        verifier, challenge = tiktok.pkce_pair()
        self.assertEqual(len(verifier), 64)
        self.assertRegex(verifier, r"^[A-Za-z0-9\-._~]+$")
        self.assertEqual(challenge, hashlib.sha256(verifier.encode()).hexdigest())

    def test_auth_url_params(self):
        url = tiktok.auth_url("CK", "STATE", "CHAL")
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.assertEqual(u.netloc + u.path, "www.tiktok.com/v2/auth/authorize/")
        self.assertEqual(q, {"client_key": "CK", "response_type": "code", "scope": "user.info.basic,video.list,video.upload",
                             "redirect_uri": "http://localhost:8765/tiktok/callback/", "state": "STATE",
                             "code_challenge": "CHAL", "code_challenge_method": "S256"})

    def test_exchange_code_sets_expiry(self):
        fake = FakeTikTok()
        tokens = tiktok.exchange_code(creds(), "CODE", "VERIFIER", http=fake, now=lambda: NOW)
        sent = fake.calls[0][3]
        self.assertEqual((sent["grant_type"], sent["code"], sent["code_verifier"], sent["redirect_uri"]),
                         ("authorization_code", "CODE", "VERIFIER", tiktok.REDIRECT))
        self.assertEqual(tokens["access_token"], "act.NEW")
        self.assertEqual(tokens["expires_at"], NOW + 7200)
        self.assertEqual(tokens["refresh_expires_at"], NOW + 15552000)

    def test_fetch_pages_until_has_more_false(self):
        fake = FakeTikTok()
        posts, new = tiktok.fetch(creds(), http=fake, now=lambda: NOW)
        self.assertIsNone(new)
        self.assertEqual([p.post_id for p in posts], ["7432000000000000001", "7432000000000000002"])
        self.assertEqual(fake.calls[1][3]["cursor"], 1730556000000)
        p = posts[0]
        self.assertEqual((p.views, p.likes, p.comments, p.shares), (12500, 980, 41, 12))
        self.assertEqual(p.caption, "Mijn fail is nu een easter egg #minecraft")
        self.assertIn("view_count", fake.calls[0][2]["fields"])

    def test_fetch_reports_duration(self):
        def fake(method, url, params=None, data=None, form=False, headers=None, **kw):
            body = fixture("tiktok_videos_p2.json")
            one = fixture("tiktok_videos_p1.json")["data"]["videos"][0]
            vids = [dict(one, duration=37), dict(one, id="2")]
            return {**body, "data": {"videos": vids, "has_more": False}}
        posts, _ = tiktok.fetch(creds(), http=fake, now=lambda: NOW)
        self.assertEqual(posts[0].duration, 37.0)
        self.assertIsNone(posts[1].duration)
        self.assertIn("duration", tiktok.FIELDS.split(","))

    def test_fetch_refreshes_expired_token(self):
        fake = FakeTikTok()
        posts, new = tiktok.fetch(creds(expires_at=NOW + 60), http=fake, now=lambda: NOW)
        self.assertTrue(fake.calls[0][1].endswith("/oauth/token/"))
        self.assertEqual(fake.calls[0][3]["grant_type"], "refresh_token")
        self.assertEqual(new["access_token"], "act.NEW")
        self.assertEqual(fake.calls[1][4]["Authorization"], "Bearer act.NEW")

    def test_refreshed_tokens_reported_before_video_list(self):
        saved = []
        def flaky(method, url, **kw):
            if url.endswith("/oauth/token/"):
                return fixture("tiktok_token.json")
            raise PlatformError("network down")
        with self.assertRaises(PlatformError):
            tiktok.fetch(creds(expires_at=NOW + 60), http=flaky, now=lambda: NOW, on_tokens=saved.append)
        self.assertEqual(saved[0]["refresh_token"], "rft.NEW")

    def test_refresh_token_expired_needs_reconnect(self):
        with self.assertRaises(PlatformError) as cm:
            tiktok.fetch(creds(expires_at=NOW - 1, refresh_expires_at=NOW - 1), http=FakeTikTok(), now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_missing_counts_are_none(self):
        posts, _ = tiktok.fetch(creds(), http=FakeTikTok(), now=lambda: NOW)
        self.assertEqual((posts[1].views, posts[1].likes), (None, 10))
        self.assertEqual(posts[1].caption, "NIET DE KIP")  # no description: the title

    def test_create_time_to_iso_utc(self):
        posts, _ = tiktok.fetch(creds(), http=FakeTikTok(), now=lambda: NOW)
        self.assertEqual(posts[0].posted_at, "2024-11-02T14:00:00Z")

    def test_api_error_code_raises(self):
        bad = lambda *a, **k: {"data": {}, "error": {"code": "access_token_invalid", "message": "expired"}}  # noqa: E731
        with self.assertRaises(PlatformError) as cm:
            tiktok.fetch(creds(), http=bad, now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)


if __name__ == "__main__":
    unittest.main()
