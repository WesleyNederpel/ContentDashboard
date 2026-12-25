"""One video to my YouTube channel as a private upload (auto-posting, notes/auto-posting-design.md).

Resumable upload: a POST with the metadata gives a session URL (Location header), a PUT sends the bytes.
Needs the Google login with the youtube.upload scope (youtube_auth.can_upload). Costs 1,600 quota units.
"""
import common
import json
import time
import urllib.parse
from pathlib import Path

from platforms import youtube_auth
from platforms.base import PlatformError, http_json, http_raw

ENDPOINT = "https://www.googleapis.com/upload/youtube/v3/videos"
GAMING = "20"
TITLE_MAX, DESCRIPTION_MAX, TAGS_MAX = 100, 5000, 500


def _tags(tags):
    out, total = [], 0
    for t in tags or []:
        t = str(t).strip().lstrip("#")
        if t and total + len(t) <= TAGS_MAX:
            out.append(t)
            total += len(t)
    return out


def upload(creds, path, title, description, tags, raw=http_raw, http=http_json, now=time.time, on_tokens=None):
    """{"id", "url"} of the new private video."""
    common.require_home("youtube upload")   # home PC only
    path = Path(path)
    token = youtube_auth.access_token(creds, http=http, now=now, on_tokens=on_tokens)
    meta = {"snippet": {"title": (title or path.stem)[:TITLE_MAX], "description": (description or "")[:DESCRIPTION_MAX],
                        "tags": _tags(tags), "categoryId": GAMING},
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}}
    size = path.stat().st_size
    url = ENDPOINT + "?" + urllib.parse.urlencode({"uploadType": "resumable", "part": "snippet,status"})
    _, headers, _ = raw("POST", url, data=json.dumps(meta).encode(), headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
    location = next((v for k, v in (headers or {}).items() if k.lower() == "location"), None)
    if not location:
        raise PlatformError("YouTube gave no upload address")
    _, _, body = raw("PUT", location, data=path.read_bytes(), headers={
        "Authorization": f"Bearer {token}", "Content-Type": "video/mp4"}, timeout=600)
    vid = (body or {}).get("id")
    if not vid:
        raise PlatformError("YouTube finished the upload without a video id")
    return {"id": vid, "url": f"https://www.youtube.com/shorts/{vid}"}
