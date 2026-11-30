"""Twitch Helix: my newest VODs, whether I'm live and a VOD's viewer clips (app access token, no login flow).

    creds: {"client_id", "client_secret", "login", "access_token", "token_expires_at"}
The last two are a cache; an app token lives ~60 days and is renewed when less than 10 min is left.
"""
import datetime
import re
import time

from platforms.base import PlatformError, http_json

API = "https://api.twitch.tv/helix"
TOKEN = "https://id.twitch.tv/oauth2/token"
REFRESH_MARGIN = 600  # renew the app token when it has less than 10 min left


def parse_duration(s):
    """Helix duration "3h8m33s" -> seconds; empty or unreadable -> 0."""
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", str(s or "").strip())
    if not m:
        return 0
    h, mi, sec = (int(g or 0) for g in m.groups())
    return h * 3600 + mi * 60 + sec


def app_token(creds, http=http_json, now=time.time):
    """None while the cached token is good for another 10 min, else {"access_token", "token_expires_at"}."""
    if creds.get("access_token") and float(creds.get("token_expires_at") or 0) - now() > REFRESH_MARGIN:
        return None
    try:
        resp = http("POST", TOKEN, form=True, data={
            "client_id": creds["client_id"], "client_secret": creds["client_secret"],
            "grant_type": "client_credentials"})
    except PlatformError as e:
        # Twitch answers 400 for a wrong id or secret, which http_json does not flag; network errors,
        # timeouts and 5xx stay as they are, so a wifi blip never says "reconnect Twitch"
        if e.reconnect or re.match(r"HTTP (400|401|403)\b", str(e)):
            raise PlatformError(f"Twitch login failed: {e}", reconnect=True) from None
        raise
    if "access_token" not in resp:
        raise PlatformError("Twitch login failed: no access token in the response", reconnect=True)
    return {"access_token": resp["access_token"], "token_expires_at": now() + int(resp.get("expires_in", 0))}


def _get(creds, endpoint, params, http, now, on_tokens):
    """One Helix GET; renews the app token first and hands a new one to on_tokens."""
    new = app_token(creds, http, now)
    if new:
        if on_tokens:
            on_tokens(new)
        creds = {**creds, **new}
    return http("GET", f"{API}/{endpoint}", params=params,
                headers={"Client-Id": creds["client_id"], "Authorization": f"Bearer {creds['access_token']}"})


def _user_id(creds, http, now, on_tokens):
    users = _get(creds, "users", {"login": creds["login"]}, http, now, on_tokens).get("data") or []
    if not users:
        raise PlatformError(f"Twitch channel '{creds['login']}' not found: check the channel name")
    return users[0]["id"]


def latest_vods(creds, http=http_json, now=time.time, on_tokens=None, first=5):
    """My newest past broadcasts, newest first: [{id, title, created_at, duration (int s), url}]."""
    user_id = _user_id(creds, http, now, on_tokens)
    resp = _get(creds, "videos", {"user_id": user_id, "type": "archive", "first": first}, http, now, on_tokens)
    return [{"id": str(v["id"]), "title": v.get("title", ""), "created_at": v["created_at"],
             "duration": parse_duration(v.get("duration")), "url": v.get("url", "")}
            for v in resp.get("data") or []]


def _video_item(v):
    return {"id": str(v["id"]), "title": v.get("title", ""), "created_at": v["created_at"],
            "duration": parse_duration(v.get("duration")), "url": v.get("url", "")}


def video(creds, vod_id, http=http_json, now=time.time, on_tokens=None):
    """One VOD by id, shaped like latest_vods' items, or None when Twitch doesn't know it."""
    for v in _get(creds, "videos", {"id": vod_id}, http, now, on_tokens).get("data") or []:
        if str(v.get("id")) == str(vod_id):
            return _video_item(v)
    return None


def clip(creds, clip_id, http=http_json, now=time.time, on_tokens=None):
    """One clip by id: {id, video_id ("" when none yet), vod_offset (float, or None until Twitch fills it in),
    created_at, duration}; None when not found."""
    for c in _get(creds, "clips", {"id": clip_id}, http, now, on_tokens).get("data") or []:
        off = c.get("vod_offset")
        numeric = isinstance(off, (int, float)) and not isinstance(off, bool)
        return {"id": str(c["id"]), "video_id": str(c.get("video_id") or ""),
                "vod_offset": float(off) if numeric else None,
                "created_at": c["created_at"], "duration": float(c.get("duration") or 0)}
    return None


def is_live(creds, http=http_json, now=time.time, on_tokens=None):
    resp = _get(creds, "streams", {"user_login": creds["login"]}, http, now, on_tokens)
    return bool(resp.get("data"))


def _ts(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def vod_clips(creds, video, http=http_json, now=time.time, on_tokens=None):
    """Viewer clips made during this VOD: [{id, title, offset (s into the VOD), duration (s), views}].

    A fresh clip has no vod_offset yet (Twitch fills it in later): its offset is then worked out from
    when it was made. Clips that belong to another VOD are dropped."""
    start = _ts(video["created_at"])
    params = {"broadcaster_id": _user_id(creds, http, now, on_tokens), "started_at": _iso(start),
              "ended_at": _iso(start + int(video.get("duration") or 0)), "first": 100}
    clips, after = [], None
    while True:
        resp = _get(creds, "clips", {**params, **({"after": after} if after else {})}, http, now, on_tokens)
        for c in resp.get("data") or []:
            if c.get("video_id") and str(c["video_id"]) != str(video["id"]):
                continue
            duration = float(c.get("duration") or 0)
            vod_offset = c.get("vod_offset")
            if isinstance(vod_offset, (int, float)) and not isinstance(vod_offset, bool):
                offset = float(vod_offset)
            else:
                offset = max(0.0, _ts(c["created_at"]) - start - duration)
            clips.append({"id": str(c["id"]), "title": c.get("title", ""), "offset": offset,
                          "duration": duration, "views": int(c.get("view_count") or 0)})
        after = (resp.get("pagination") or {}).get("cursor")
        if not after:
            return clips
