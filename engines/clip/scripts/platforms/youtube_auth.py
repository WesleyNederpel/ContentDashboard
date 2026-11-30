"""Google login for YouTube Analytics (retention): OAuth for a Desktop client, PKCE, localhost redirect.

Fields in secrets.json["youtube"], next to the API key: client_id, client_secret, token, refresh,
token_expires_at, scope (what Google granted), reconnect (True after Google refused the login: Settings then says "log in again").
Access tokens live 1 h; a refresh gives no new refresh token, so the old one is kept.
"""
import base64
import hashlib
import re
import secrets
import time
import urllib.parse

from platforms.base import PlatformError, http_json

REDIRECT = "http://localhost:8765/youtube/callback"
ANALYTICS = "https://www.googleapis.com/auth/yt-analytics.readonly"
UPLOAD = "https://www.googleapis.com/auth/youtube.upload"   # auto-posting (notes/auto-posting-design.md)
SCOPE = ANALYTICS + " " + UPLOAD
AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REFRESH_MARGIN = 600  # renew when less than 10 min is left


def pkce_pair():
    """(verifier, challenge); Google wants the challenge as base64url SHA-256 without padding."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def auth_url(client_id, state, challenge):
    return AUTHORIZE + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPE,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent"})


def _tokens(resp, now):
    if "access_token" not in resp:
        msg = resp.get("error_description") or resp.get("error") or "no access token in the response"
        raise PlatformError(f"Google login failed: {msg}", reconnect=True)
    out = {"token": resp["access_token"], "token_expires_at": now + int(resp.get("expires_in", 0))}
    if resp.get("refresh_token"):
        out["refresh"] = resp["refresh_token"]
    if resp.get("scope"):
        out["scope"] = resp["scope"]   # what Google granted: an older login has no upload scope
    return out


def exchange_code(creds, code, verifier, http=http_json, now=time.time):
    resp = http("POST", TOKEN, form=True, data={
        "client_id": creds.get("client_id", ""), "client_secret": creds.get("client_secret", ""), "code": code,
        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": REDIRECT})
    tokens = _tokens(resp, now())
    if "refresh" not in tokens:
        raise PlatformError("Google gave no refresh token: remove the app's access in your Google account "
                            "(Security → Third-party access) and log in again", reconnect=True)
    return tokens


DEAD_LOGIN = re.compile(r"HTTP 40[01]\b")   # Google's token endpoint: 400 invalid_grant, 401 invalid_client


def access_token(creds, http=http_json, now=time.time, on_tokens=None):
    """A valid access token; renews it when < 10 min is left and hands the new fields to on_tokens first."""
    if creds.get("token") and float(creds.get("token_expires_at") or 0) - now() >= REFRESH_MARGIN:
        return creds["token"]
    if not creds.get("refresh"):
        raise PlatformError("YouTube Analytics: log in with Google in Settings", reconnect=True)
    try:
        resp = http("POST", TOKEN, form=True, data={
            "client_id": creds.get("client_id", ""), "client_secret": creds.get("client_secret", ""),
            "grant_type": "refresh_token", "refresh_token": creds["refresh"]})
    except PlatformError as e:
        if not DEAD_LOGIN.match(str(e)):   # no network, timeout, 5xx: try again next time, the login is fine
            raise
        # 400 invalid_grant (revoked/expired) or 401 invalid_client: the login is gone
        raise PlatformError(f"Google login expired: log in again in Settings ({e})", reconnect=True) from None
    new = _tokens(resp, now())
    if on_tokens:
        on_tokens(new)
    return new["token"]


def can_upload(creds):
    """True when the stored login includes the upload scope (an analytics-only login must log in again)."""
    return state(creds) == "connected" and UPLOAD in str(creds.get("scope") or "").split()


def state(creds):
    """'connected' | 'needs login' | 'not set up' for Settings."""
    if not (creds.get("client_id") and creds.get("client_secret")):
        return "not set up"
    if not creds.get("refresh") or creds.get("reconnect"):
        return "needs login"
    return "connected"
