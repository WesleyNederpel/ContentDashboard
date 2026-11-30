"""platforms.instagram: my Reels with insights via the Instagram API with Instagram Login."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from platforms import instagram  # noqa: E402
from platforms.base import PlatformError  # noqa: E402

FIX = HERE / "fixtures" / "platforms"
NOW = 1_800_000_000.0
DAY = 86400


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeInstagram:
    def __init__(self, broken=()):
        self.calls, self.broken = [], set(broken)

    def __call__(self, method, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        if "access_token?" in url or url.endswith("/access_token") or url.endswith("/refresh_access_token"):
            return fixture("instagram_token.json")
        if url.endswith("/me/media") or url.endswith("/1784/media"):
            return fixture("instagram_media.json")["page1"]
        if "after=X" in url:
            return fixture("instagram_media.json")["page2"]
        if url.endswith("/insights"):
            media_id = url.rstrip("/").split("/")[-2]
            if media_id in self.broken:
                raise PlatformError("HTTP 400: insights not available")
            return fixture("instagram_insights.json")[media_id]
        raise AssertionError(url)


def creds(age_days=1):
    return {"app_secret": "S", "access_token": "IGOLD", "token_created": NOW - age_days * DAY}


class Instagram(unittest.TestCase):
    def test_only_reels(self):
        posts, _ = instagram.fetch(creds(), http=FakeInstagram(), now=lambda: NOW)
        self.assertEqual([p.post_id for p in posts], ["1801", "1803"])
        self.assertEqual(posts[0].posted_at, "2026-11-02T18:30:00Z")
        self.assertEqual(posts[0].url, "https://www.instagram.com/reel/AAA/")

    def test_insights_mapped(self):
        p = instagram.fetch(creds(), http=FakeInstagram(), now=lambda: NOW)[0][0]
        self.assertEqual((p.views, p.likes, p.comments, p.shares, p.saves), (8400, 310, 9, 22, 15))

    def test_one_insights_error_keeps_others(self):
        posts, _ = instagram.fetch(creds(), http=FakeInstagram(broken={"1801"}), now=lambda: NOW)
        self.assertEqual(posts[0].views, None)
        self.assertEqual(posts[0].likes, 300)        # falls back to the media's own like_count
        self.assertEqual(posts[1].likes, 51)

    def test_refresh_after_50_days(self):
        self.assertFalse(instagram.needs_refresh(creds(49), NOW))
        self.assertTrue(instagram.needs_refresh(creds(51), NOW))
        fake = FakeInstagram()
        _, new = instagram.fetch(creds(51), http=fake, now=lambda: NOW)
        self.assertTrue(fake.calls[0][0].endswith("/refresh_access_token"))
        self.assertEqual(new, {"access_token": "IGLONG", "token_created": NOW})

    def test_refreshed_token_reported_before_media_list(self):
        saved = []

        def flaky(method, url, **kw):
            if url.endswith("/refresh_access_token"):
                return fixture("instagram_token.json")
            raise PlatformError("network down")
        with self.assertRaises(PlatformError):
            instagram.fetch(creds(51), http=flaky, now=lambda: NOW, on_tokens=saved.append)
        self.assertEqual(saved, [{"access_token": "IGLONG", "token_created": NOW}])

    def test_missing_counts_are_none(self):
        p = instagram.fetch(creds(), http=FakeInstagram(), now=lambda: NOW)[0][1]
        self.assertEqual((p.views, p.shares, p.saves), (None, None, None))

    def test_accept_token_keeps_dashboard_token(self):
        """'Generate token' in Meta's app dashboard already gives a 60-day token, which can't be exchanged again."""
        calls = []

        def meta(method, url, params=None, **kw):
            calls.append(url)
            if url.endswith("/access_token"):
                raise PlatformError("HTTP 400: Invalid OAuth access token")
            if url.endswith("/me"):
                return {"user_id": "1784", "username": "wesley"}
            raise AssertionError(url)
        self.assertEqual(instagram.accept_token("", "IGLONGFROMDASH", http=meta, now=lambda: NOW),
                         {"access_token": "IGLONGFROMDASH", "token_created": NOW})

    def test_accept_token_exchanges_short_token(self):
        tokens = instagram.accept_token("S", "SHORT", http=FakeInstagram(), now=lambda: NOW)
        self.assertEqual(tokens, {"access_token": "IGLONG", "token_created": NOW})

    def test_accept_token_bad_token_raises(self):
        def meta(method, url, params=None, **kw):
            raise PlatformError("HTTP 400: Invalid OAuth access token", reconnect=True)
        with self.assertRaises(PlatformError):
            instagram.accept_token("S", "NOPE", http=meta, now=lambda: NOW)

    def test_exchange_long_lived_stores_created(self):
        fake = FakeInstagram()
        tokens = instagram.exchange_long_lived("S", "SHORT", http=fake, now=lambda: NOW)
        self.assertEqual(tokens, {"access_token": "IGLONG", "token_created": NOW})
        self.assertEqual(fake.calls[0][1]["grant_type"], "ig_exchange_token")


def fb_creds(age_days=1, account_id="1784"):
    """A Unified login token (EA...): a Facebook token, read through graph.facebook.com by account ID."""
    return {"app_secret": "S", "access_token": "EAGTOKEN", "account_id": account_id,
            "token_created": NOW - age_days * DAY}


class UnifiedLogin(unittest.TestCase):
    def test_fetch_reads_by_account_id_on_facebook_graph(self):
        fake = FakeInstagram()
        posts, new = instagram.fetch(fb_creds(), http=fake, now=lambda: NOW)
        self.assertEqual([p.post_id for p in posts], ["1801", "1803"])
        self.assertEqual(fake.calls[0][0], "https://graph.facebook.com/1784/media")
        insights = [u for u, _ in fake.calls if u.endswith("/insights")]
        self.assertTrue(insights and all(u.startswith("https://graph.facebook.com/") for u in insights))
        self.assertIsNone(new)

    def test_never_refreshes_facebook_token(self):
        """A system-user token never expires and graph.instagram.com can't refresh it."""
        self.assertFalse(instagram.needs_refresh(fb_creds(400), NOW))
        fake = FakeInstagram()
        _, new = instagram.fetch(fb_creds(400), http=fake, now=lambda: NOW)
        self.assertFalse(any("refresh" in u for u, _ in fake.calls))
        self.assertIsNone(new)

    def test_fetch_without_account_id_asks_to_reconnect(self):
        with self.assertRaises(PlatformError) as cm:
            instagram.fetch(fb_creds(account_id=""), http=FakeInstagram(), now=lambda: NOW)
        self.assertTrue(cm.exception.reconnect)
        self.assertIn("account ID", str(cm.exception))

    def test_accept_facebook_token_checks_account(self):
        calls = []

        def meta(method, url, params=None, **kw):
            calls.append(url)
            if url == "https://graph.facebook.com/1784":
                return {"id": "1784", "username": "wesley"}
            raise AssertionError(url)
        tokens = instagram.accept_token("S", "EAGTOKEN", account_id="1784", http=meta, now=lambda: NOW)
        self.assertEqual(tokens, {"access_token": "EAGTOKEN", "account_id": "1784", "token_created": NOW})
        self.assertEqual(calls, ["https://graph.facebook.com/1784"])  # no ig_exchange_token attempt

    def test_accept_facebook_token_needs_account_id(self):
        with self.assertRaises(PlatformError) as cm:
            instagram.accept_token("S", "EAGTOKEN", http=FakeInstagram(), now=lambda: NOW)
        self.assertIn("account ID", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
