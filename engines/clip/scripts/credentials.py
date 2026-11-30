"""API keys and login tokens, per PC in %LOCALAPPDATA%\\ClipEditor\\secrets.json (never in the synced folder).

status() is the only view the dashboard page gets: connected yes/no, never a value.
"""
import json
import os
import time

from common import TEMP

PATH = TEMP.parent / "secrets.json"
PLATFORMS = ("tiktok", "instagram", "youtube", "twitch")
STATS_PLATFORMS = ("tiktok", "instagram", "youtube")  # the ones with post stats (Twitch is only the stream source)
REQUIRED = {"tiktok": ("client_key", "client_secret", "access_token"),
            "instagram": ("access_token",),
            "youtube": ("api_key", "handle"),
            "twitch": ("client_id", "client_secret", "login")}


def load():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_name(PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, PATH)


def get(platform):
    return load().get(platform, {})


def put(platform, **values):
    data = load()
    data.setdefault(platform, {}).update(values, updated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    save(data)


def status():
    from platforms import youtube_auth  # here, not at the top: platforms imports nothing from credentials
    data = load()
    out = {p: {"connected": all(data.get(p, {}).get(k) for k in REQUIRED[p]),
               "has_app": bool(data.get(p, {}).get("client_key") or data.get(p, {}).get("app_secret")),
               "updated": data.get(p, {}).get("updated")} for p in PLATFORMS}
    out["youtube"]["analytics"] = youtube_auth.state(data.get("youtube", {}))  # the Google login for retention
    yt = data.get("youtube", {})   # the same login with the upload scope (auto-posting)
    out["youtube"]["upload"] = "connected" if youtube_auth.can_upload(yt) else         ("not set up" if youtube_auth.state(yt) == "not set up" else "needs login")
    return out
