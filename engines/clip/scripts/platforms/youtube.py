"""YouTube Shorts on my channel with public stats: YouTube Data API v3 with an API key (no login).

    creds: {"api_key", "handle"}  (handle with or without "@")
"""
import re

from platforms.base import PlatformError, Post, as_int, http_json

API = "https://www.googleapis.com/youtube/v3/"
SHORT_MAX = 180  # seconds; longer uploads aren't Shorts


def iso_duration_seconds(s):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def fetch(creds, http=http_json, on_tokens=None):  # an API key: no tokens to renew, on_tokens is never called
    key, handle = creds.get("api_key"), (creds.get("handle") or "").strip()
    if not key or not handle:
        raise PlatformError("YouTube API key or channel handle missing", reconnect=True)
    handle = handle if handle.startswith("@") else "@" + handle
    channels = http("GET", API + "channels", params={"part": "contentDetails", "forHandle": handle, "key": key})
    if not channels.get("items"):
        raise PlatformError(f"YouTube channel {handle} not found", reconnect=True)
    uploads = channels["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50, "key": key}
        if token:
            params["pageToken"] = token
        page = http("GET", API + "playlistItems", params=params)
        ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        token = page.get("nextPageToken")
        if not token:
            break
    posts = []
    for n in range(0, len(ids), 50):
        batch = http("GET", API + "videos", params={"part": "snippet,statistics,contentDetails",
                                                     "id": ",".join(ids[n:n + 50]), "key": key})
        for v in batch.get("items", []):
            raw = v.get("contentDetails", {}).get("duration")
            seconds = iso_duration_seconds(raw)
            if seconds > SHORT_MAX:
                continue
            st, sn = v.get("statistics", {}), v.get("snippet", {})
            posts.append(Post("youtube", v["id"], f"https://www.youtube.com/shorts/{v['id']}",
                              sn.get("title", ""), sn.get("publishedAt", ""), as_int(st.get("viewCount")),
                              as_int(st.get("likeCount")), as_int(st.get("commentCount")), None,
                              duration=float(seconds) if raw else None))
    return posts
