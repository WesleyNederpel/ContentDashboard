"""One video to my TikTok inbox as a draft (Content Posting API, upload mode), and its status.

Auto-posting (notes/auto-posting-design.md): TikTok sends a notification to the account's inbox; I finish the post
in the TikTok app (version 31.8+). Inbox drafts take no caption through the API: I paste it from the dashboard.
Needs the video.upload scope. At most 5 pending drafts per 24 h.
"""
import common
import time
from pathlib import Path

from platforms import tiktok
from platforms.base import PlatformError, http_json, http_raw

INIT = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
STATUS = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
MB = 1024 * 1024
SINGLE_MAX = 64 * MB
CHUNK = 10 * MB


def chunks(size):
    """(chunk_size, total_chunk_count): one chunk up to 64 MB, else 10 MB chunks with the rest in the last one."""
    if size <= SINGLE_MAX:
        return size, 1
    return CHUNK, size // CHUNK


def _check(resp, what):
    err = (resp or {}).get("error") or {}
    if err.get("code", "ok") != "ok":
        raise PlatformError(f"TikTok {what}: {err.get('message') or err['code']}",
                            reconnect=err["code"] in tiktok.RECONNECT_CODES)
    return (resp or {}).get("data") or {}


def upload(creds, path, http=http_json, raw=http_raw, now=time.time, on_tokens=None):
    """{"publish_id"} of the new inbox draft."""
    common.require_home("tiktok upload")   # home PC only
    path = Path(path)
    creds, _ = tiktok.valid_creds(creds, http, now, on_tokens)
    size = path.stat().st_size
    chunk, count = chunks(size)
    data = _check(http("POST", INIT, data={"source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                                           "chunk_size": chunk, "total_chunk_count": count}},
                       headers={"Authorization": f"Bearer {creds['access_token']}"}), "upload")
    if not data.get("upload_url") or not data.get("publish_id"):
        raise PlatformError("TikTok gave no upload address")
    with open(path, "rb") as fh:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1
            fh.seek(start)
            part = fh.read(end - start + 1)
            code, _, _ = raw("PUT", data["upload_url"], data=part, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(part)),
                "Content-Range": f"bytes {start}-{end}/{size}"}, timeout=600)
    if code != 201:   # 201 = TikTok has the whole file; 206 = it is still waiting for parts
        raise PlatformError(f"TikTok did not confirm the whole file (HTTP {code} on the last part)")
    return {"publish_id": data["publish_id"], "upload_http": code}


def status(creds, publish_id, http=http_json, now=time.time, on_tokens=None):
    """{"status", "post_id" (once public, else None), "error" (TikTok's fail_reason or None)}."""
    creds, _ = tiktok.valid_creds(creds, http, now, on_tokens)
    data = _check(http("POST", STATUS, data={"publish_id": publish_id},
                       headers={"Authorization": f"Bearer {creds['access_token']}"}), "status")
    ids = data.get("publicaly_available_post_id") or []   # TikTok's spelling
    return {"status": data.get("status", ""), "post_id": str(ids[0]) if ids else None,
            "error": data.get("fail_reason") or None}
