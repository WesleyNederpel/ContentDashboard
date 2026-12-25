"""One video to my Instagram as a Reel, normal or Trial (auto-posting, posting queue).

Needs the Unified login token (EA..., graph.facebook.com) with the Instagram account ID in the creds.
Normal Reel: 1) create a container (upload_type=resumable) -> container id + upload uri, 2) POST the bytes to the
uri on rupload.facebook.com, 3) poll the container's status_code until FINISHED (once a minute, at most 10 times),
4) media_publish, 5) read the permalink.
Trial Reel: Instagram ignores trial_params on resumable uploads, so it fetches the video from a public link
(platforms.tunnel.serve_file): a container with a JSON body (video_url + trial_params), the poll while the link is
still up, media_publish, then is_shared_to_feed must be false (true = it came out as a normal Reel).
"""
import common
import time
from pathlib import Path

from platforms import tunnel
from platforms.base import PlatformError, http_json, http_raw
from platforms.instagram import FB_GRAPH, is_facebook_token

NEED_UNIFIED = "Posting to Instagram needs the Unified login token (EA...): paste it in Settings"
TRIAL_PARAMS = {"graduation_strategy": "SS_PERFORMANCE"}
POLLS, POLL_WAIT = 10, 60
LOCKED_MESSAGE = "Application does not have permission"


class TrialLocked(PlatformError):
    """Meta refuses Trial Reels for this account (too few followers); nothing is wrong with the video."""


def _wait_finished(http, container, token, sleep):
    status = None
    for i in range(POLLS):
        if i:
            sleep(POLL_WAIT)
        status = http("GET", f"{FB_GRAPH}/{container}",
                      params={"fields": "status_code", "access_token": token}).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            break
    raise PlatformError(f"Instagram did not finish processing the video (status {status})")


def _publish(http, account, container, token):
    media = http("POST", f"{FB_GRAPH}/{account}/media_publish",
                 data={"creation_id": container, "access_token": token}, form=True).get("id")
    if not media:
        raise PlatformError("Instagram published without a media id")
    return media


def _trial_upload(creds, path, caption, http, sleep, serve):
    token, account = creds["access_token"], creds["account_id"]
    with serve(path) as video_url:   # Instagram fetches the video while it processes: keep the link up until FINISHED
        try:
            made = http("POST", f"{FB_GRAPH}/{account}/media", data={
                "media_type": "REELS", "video_url": video_url, "caption": caption or "",
                "trial_params": TRIAL_PARAMS, "access_token": token}, timeout=60)
        except PlatformError as e:
            if LOCKED_MESSAGE in str(e):
                raise TrialLocked(str(e), reconnect=e.reconnect) from None
            raise
        container = made.get("id")
        if not container:
            raise PlatformError("Instagram gave no container id")
        _wait_finished(http, container, token, sleep)
    media = _publish(http, account, container, token)
    try:
        info = http("GET", f"{FB_GRAPH}/{media}",
                    params={"fields": "permalink,is_shared_to_feed", "access_token": token})
    except PlatformError:   # it is published: keep the id, and do not count it as a Trial Reel we could verify
        return {"id": media, "url": "", "trial_ok": False}
    return {"id": media, "url": info.get("permalink", ""), "trial_ok": info.get("is_shared_to_feed") is False}


def upload(creds, path, caption, trial=False, raw=http_raw, http=http_json, sleep=time.sleep, serve=tunnel.serve_file):
    """{"id", "url"} of the new Reel; a Trial Reel (trial=True) also has "trial_ok" (is_shared_to_feed is false)."""
    common.require_home("instagram upload")   # home PC only
    token, account = creds.get("access_token"), creds.get("account_id")
    if not is_facebook_token(token) or not account:
        raise PlatformError(NEED_UNIFIED)
    path = Path(path)
    if trial:
        return _trial_upload(creds, path, caption, http, sleep, serve)
    form = {"media_type": "REELS", "upload_type": "resumable", "caption": caption or "", "access_token": token}
    made = http("POST", f"{FB_GRAPH}/{account}/media", data=form, form=True)
    container, uri = made.get("id"), made.get("uri")
    if not container or not uri:
        raise PlatformError("Instagram gave no upload address")
    data = path.read_bytes()
    raw("POST", uri, data=data, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))}, timeout=600)
    _wait_finished(http, container, token, sleep)
    media = _publish(http, account, container, token)
    link = http("GET", f"{FB_GRAPH}/{media}", params={"fields": "permalink", "access_token": token})
    return {"id": media, "url": link.get("permalink", "")}
