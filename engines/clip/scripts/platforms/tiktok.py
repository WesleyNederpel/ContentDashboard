"""My TikTok videos' stats: Login Kit for Desktop (PKCE, localhost redirect) + Display API /v2/video/list/.

The app is a sandbox app with my own account as target user (no review needed).
    creds: {"client_key", "client_secret", "access_token", "refresh_token", "expires_at", "refresh_expires_at"}
Access tokens live 2 h, refresh tokens 180 days; every refresh returns a new refresh token.
"""
import datetime
import hashlib
import secrets
import string
import time
import urllib.parse

from platforms.base import PlatformError, Post, as_int, http_json

REDIRECT = "http://localhost:8765/tiktok/callback/"
SCOPES = "user.info.basic,video.list,video.upload"   # video.upload: inbox drafts (auto-posting)
AUTHORIZE = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN = "https://open.tiktokapis.com/v2/oauth/token/"
VIDEOS = "https://open.tiktokapis.com/v2/video/list/"
FIELDS = "id,title,video_description,create_time,share_url,view_count,like_count,comment_count,share_count,duration"
REFRESH_MARGIN = 600  # renew the access token when it has less than 10 min left
RECONNECT_CODES = {"access_token_invalid", "scope_not_authorized", "scope_permission_missed", "invalid_grant"}
VERIFIER_CHARS = string.ascii_letters + string.digits + "-._~"


def pkce_pair():
    """(verifier, challenge); TikTok's desktop flow wants the challenge as hex SHA-256, not base64url."""
    verifier = "".join(secrets.choice(VERIFIER_CHARS) for _ in range(64))
    return verifier, hashlib.sha256(verifier.encode()).hexdigest()


def auth_url(client_key, state, challenge):
    return AUTHORIZE + "?" + urllib.parse.urlencode({
        "client_key": client_key, "response_type": "code", "scope": SCOPES, "redirect_uri": REDIRECT,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})


def _tokens(resp, now):
    if "access_token" not in resp:
        msg = resp.get("error_description") or resp.get("error") or "no access token in the response"
        raise PlatformError(f"TikTok login failed: {msg}", reconnect=True)
    return {"access_token": resp["access_token"], "refresh_token": resp.get("refresh_token", ""),
            "expires_at": now + int(resp.get("expires_in", 0)),
            "refresh_expires_at": now + int(resp.get("refresh_expires_in", 0)),
            "open_id": resp.get("open_id", "")}


def exchange_code(creds, code, verifier, http=http_json, now=time.time):
    resp = http("POST", TOKEN, form=True, data={
        "client_key": creds["client_key"], "client_secret": creds["client_secret"], "code": code,
        "grant_type": "authorization_code", "redirect_uri": REDIRECT, "code_verifier": verifier})
    return _tokens(resp, now())


def refresh(creds, http=http_json, now=time.time):
    resp = http("POST", TOKEN, form=True, data={
        "client_key": creds["client_key"], "client_secret": creds["client_secret"],
        "grant_type": "refresh_token", "refresh_token": creds["refresh_token"]})
    return _tokens(resp, now())


def needs_refresh(creds, now):
    return float(creds.get("expires_at") or 0) - now < REFRESH_MARGIN


def _iso(ts):
    if not ts:
        return ""
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_creds(creds, http=http_json, now=time.time, on_tokens=None):
    """(creds with a usable access token, the new token fields or None); renews when < 10 min is left."""
    if not needs_refresh(creds, now()):
        return creds, None
    if float(creds.get("refresh_expires_at") or 0) <= now() or not creds.get("refresh_token"):
        raise PlatformError("TikTok login expired: connect TikTok again", reconnect=True)
    new = refresh(creds, http, now)
    if on_tokens:
        on_tokens(new)
    return {**creds, **new}, new


def fetch(creds, http=http_json, now=time.time, on_tokens=None):
    """-> (posts, new token fields to store or None). on_tokens gets new tokens right away: a refresh
    invalidates the old refresh token, so they must be stored even if the video list then fails."""
    creds, new = valid_creds(creds, http, now, on_tokens)
    posts, cursor = [], None
    while True:
        body = {"max_count": 20}
        if cursor:
            body["cursor"] = cursor
        resp = http("POST", VIDEOS, params={"fields": FIELDS}, data=body,
                    headers={"Authorization": f"Bearer {creds['access_token']}"})
        err = resp.get("error") or {}
        if err.get("code", "ok") != "ok":
            raise PlatformError(f"TikTok: {err.get('message') or err['code']}",
                                reconnect=err["code"] in RECONNECT_CODES)
        data = resp.get("data") or {}
        for v in data.get("videos", []):
            posts.append(Post("tiktok", str(v["id"]), v.get("share_url", ""),
                              v.get("video_description") or v.get("title", ""), _iso(v.get("create_time")),
                              as_int(v.get("view_count")), as_int(v.get("like_count")),
                              as_int(v.get("comment_count")), as_int(v.get("share_count")),
                              duration=float(v["duration"]) if v.get("duration") is not None else None))
        cursor = data.get("cursor")
        if not data.get("has_more") or not cursor:
            break
    return posts, new
