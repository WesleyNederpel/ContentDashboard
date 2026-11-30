"""platforms.youtube_auth: Google login (PKCE, offline) for YouTube Analytics, token renewal, status."""
import base64
import hashlib
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import credentials  # noqa: E402
from platforms import youtube_auth  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

NOW = 1_800_000_000.0


class FakeGoogle:
    def __init__(self, resp=None, error=None):
        self.calls = []
        self.resp = resp if resp is not None else {"access_token": "a", "refresh_token": "r", "expires_in": 3599}
        self.error = error

    def __call__(self, method, url, params=None, data=None, form=False, headers=None, **kw):
        self.calls.append((method, url, dict(data or {}), form))
        if self.error:
            raise self.error
        return self.resp


def creds(**over):
    c = {"api_key": "K", "handle": "@me", "client_id": "CID", "client_secret": "CS",
         "token": "old", "refresh": "R1", "token_expires_at": NOW + 3600}
    c.update(over)
    return c


class Auth(unittest.TestCase):
    def test_auth_url_asks_both_scopes(self):
        loc = urllib.parse.urlparse(youtube_auth.auth_url("CID", "ST", "CH"))
        q = dict(urllib.parse.parse_qsl(loc.query))
        self.assertEqual(loc.netloc, "accounts.google.com")
        self.assertEqual(q["scope"].split(), ["https://www.googleapis.com/auth/yt-analytics.readonly",
                                              "https://www.googleapis.com/auth/youtube.upload"])
        self.assertEqual(q["redirect_uri"], "http://localhost:8765/youtube/callback")
        self.assertEqual((q["client_id"], q["state"], q["code_challenge"]), ("CID", "ST", "CH"))
        self.assertEqual((q["code_challenge_method"], q["access_type"], q["prompt"], q["response_type"]),
                         ("S256", "offline", "consent", "code"))

    def test_challenge_is_base64url_sha256(self):
        verifier, challenge = youtube_auth.pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertRegex(verifier, r"^[A-Za-z0-9\-._~]+$")
        want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(challenge, want)

    def test_exchange_stores_token_and_refresh(self):
        g = FakeGoogle()
        tokens = youtube_auth.exchange_code(creds(), "CODE", "VER", http=g, now=lambda: 1000)
        self.assertEqual(tokens, {"token": "a", "refresh": "r", "token_expires_at": 4599})
        method, url, data, form = g.calls[0]
        self.assertEqual((method, url, form), ("POST", "https://oauth2.googleapis.com/token", True))
        self.assertEqual(data, {"client_id": "CID", "client_secret": "CS", "code": "CODE", "code_verifier": "VER",
                                "grant_type": "authorization_code",
                                "redirect_uri": "http://localhost:8765/youtube/callback"})

    def test_exchange_without_refresh_token_fails(self):
        g = FakeGoogle(resp={"access_token": "a", "expires_in": 3599})
        with self.assertRaises(PlatformError) as cm:
            youtube_auth.exchange_code(creds(), "CODE", "VER", http=g, now=lambda: 1000)
        self.assertTrue(cm.exception.reconnect)

    def test_access_token_still_valid_no_call(self):
        g = FakeGoogle()
        self.assertEqual(youtube_auth.access_token(creds(), http=g, now=lambda: NOW), "old")
        self.assertEqual(g.calls, [])

    def test_access_token_refreshes_and_keeps_refresh(self):
        g = FakeGoogle(resp={"access_token": "new", "expires_in": 3599})
        stored = []
        tok = youtube_auth.access_token(creds(token_expires_at=NOW + 100), http=g, now=lambda: NOW,
                                        on_tokens=stored.append)
        self.assertEqual(tok, "new")
        method, url, data, form = g.calls[0]
        self.assertEqual(url, "https://oauth2.googleapis.com/token")
        self.assertEqual((data["grant_type"], data["refresh_token"]), ("refresh_token", "R1"))
        self.assertEqual(stored, [{"token": "new", "token_expires_at": NOW + 3599}])
        self.assertNotIn("refresh", stored[0])

    def test_access_token_new_refresh_token_is_kept(self):
        g = FakeGoogle(resp={"access_token": "new", "refresh_token": "R2", "expires_in": 3599})
        stored = []
        youtube_auth.access_token(creds(token_expires_at=0), http=g, now=lambda: NOW, on_tokens=stored.append)
        self.assertEqual(stored[0]["refresh"], "R2")

    def test_access_token_invalid_grant_reconnects(self):
        g = FakeGoogle(error=PlatformError("HTTP 400: Token has been expired or revoked."))
        with self.assertRaises(PlatformError) as cm:
            youtube_auth.access_token(creds(token_expires_at=0), http=g, now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_access_token_network_error_keeps_login(self):
        for err in ("request failed: <urlopen error [Errno 11001] getaddrinfo failed>", "HTTP 503: Backend Error"):
            g = FakeGoogle(error=PlatformError(err))
            with self.assertRaises(PlatformError) as cm:
                youtube_auth.access_token(creds(token_expires_at=0), http=g, now=lambda: NOW)
            self.assertFalse(cm.exception.reconnect, err)

    def test_access_token_invalid_client_reconnects(self):
        g = FakeGoogle(error=PlatformError("HTTP 401: The OAuth client was not found."))
        with self.assertRaises(PlatformError) as cm:
            youtube_auth.access_token(creds(token_expires_at=0), http=g, now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_access_token_no_refresh_reconnects(self):
        with self.assertRaises(PlatformError) as cm:
            youtube_auth.access_token(creds(refresh="", token_expires_at=0), http=FakeGoogle(), now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)

    def test_status_needs_login(self):
        self.assertEqual(youtube_auth.state({}), "not set up")
        self.assertEqual(youtube_auth.state({"client_id": "C", "client_secret": "S"}), "needs login")
        self.assertEqual(youtube_auth.state(creds()), "connected")
        self.assertEqual(youtube_auth.state(creds(reconnect=True)), "needs login")


class Status(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old, credentials.PATH = credentials.PATH, Path(self.tmp.name) / "secrets.json"

    def tearDown(self):
        credentials.PATH = self.old
        self.tmp.cleanup()

    def test_status_has_analytics_state(self):
        self.assertEqual(credentials.status()["youtube"]["analytics"], "not set up")
        credentials.put("youtube", client_id="C", client_secret="S")
        self.assertEqual(credentials.status()["youtube"]["analytics"], "needs login")
        credentials.put("youtube", refresh="R")
        st = credentials.status()["youtube"]
        self.assertEqual(st["analytics"], "connected")
        self.assertFalse(st["connected"])            # the API-key pair still decides "connected"
        self.assertNotIn("analytics", credentials.status()["tiktok"])

    def test_status_has_upload_state(self):
        credentials.put("youtube", client_id="C", client_secret="S", refresh="R")
        self.assertEqual(credentials.status()["youtube"]["upload"], "needs login")
        credentials.put("youtube", scope=youtube_auth.ANALYTICS + " " + youtube_auth.UPLOAD)
        self.assertEqual(credentials.status()["youtube"]["upload"], "connected")


class UploadScope(unittest.TestCase):
    def test_exchange_keeps_granted_scope(self):
        g = FakeGoogle({"access_token": "a", "refresh_token": "r", "expires_in": 3599, "scope": "x y"})
        self.assertEqual(youtube_auth.exchange_code(creds(), "C", "V", http=g, now=lambda: 0)["scope"], "x y")

    def test_can_upload_needs_upload_scope(self):
        self.assertFalse(youtube_auth.can_upload(creds()))   # an older login: analytics only
        self.assertFalse(youtube_auth.can_upload(creds(scope=youtube_auth.ANALYTICS)))
        self.assertTrue(youtube_auth.can_upload(creds(scope=youtube_auth.ANALYTICS + " " + youtube_auth.UPLOAD)))
        self.assertFalse(youtube_auth.can_upload(creds(scope=youtube_auth.UPLOAD, reconnect=True)))

    def test_state_unchanged_for_retention(self):   # retention keeps working on an analytics-only login
        self.assertEqual(youtube_auth.state(creds(scope=youtube_auth.ANALYTICS)), "connected")


if __name__ == "__main__":
    unittest.main()
