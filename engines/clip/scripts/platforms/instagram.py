"""My Instagram Reels with insights: Instagram API with Instagram Login (professional account, Meta app in
development mode with me as tester, so no Business Verification).

    creds: {"app_secret", "access_token", "token_created"}  (long-lived token, 60 days, renewed after 50)
Calls go to unversioned graph.instagram.com (the app's default API version).

Unified login (Meta's newer Instagram API setup, 2026) hands out Facebook tokens ("EA..."), here a system-user
token that never expires. graph.instagram.com can't parse those, and their /me is not the Instagram account, so
they are read through graph.facebook.com by the Instagram account ID (shown in the app dashboard's step 2):
    creds: {"app_secret", "access_token", "account_id", "token_created"}  (never refreshed)
"""
import time

from platforms.base import PlatformError, Post, as_int, http_json

GRAPH = "https://graph.instagram.com"
FB_GRAPH = "https://graph.facebook.com"
NEED_ID = "Instagram account ID missing: copy it from step 2 (Generate access tokens) of the Meta app dashboard"


def is_facebook_token(token):
    return (token or "").startswith("EA")
MEDIA_FIELDS = "id,caption,media_product_type,permalink,timestamp,like_count,comments_count"
METRICS = "views,likes,comments,shares,saved"
REFRESH_AFTER = 50 * 86400


def exchange_long_lived(app_secret, short_token, http=http_json, now=time.time):
    resp = http("GET", GRAPH + "/access_token", params={
        "grant_type": "ig_exchange_token", "client_secret": app_secret, "access_token": short_token})
    return {"access_token": resp["access_token"], "token_created": now()}


def accept_token(app_secret, token, account_id="", http=http_json, now=time.time):
    """A pasted token -> 60-day token fields. A 1-hour token (Business Login) is exchanged; 'Generate token'
    in the app dashboard already gives a 60-day one, which can't be exchanged again, so it's kept if it works.
    A Unified login token (EA...) is kept as it is once it can read the Instagram account by its ID."""
    if is_facebook_token(token):
        if not account_id:
            raise PlatformError(NEED_ID)
        http("GET", f"{FB_GRAPH}/{account_id}", params={"fields": "id,username", "access_token": token})  # raises if bad
        return {"access_token": token, "account_id": account_id, "token_created": now()}
    try:
        return exchange_long_lived(app_secret, token, http, now)
    except PlatformError:
        http("GET", GRAPH + "/me", params={"fields": "user_id,username", "access_token": token})  # raises if bad
        return {"access_token": token, "token_created": now()}


def needs_refresh(creds, now):
    if is_facebook_token(creds.get("access_token")):
        return False
    return now - float(creds.get("token_created") or 0) > REFRESH_AFTER


def refresh(creds, http=http_json, now=time.time):
    resp = http("GET", GRAPH + "/refresh_access_token", params={
        "grant_type": "ig_refresh_token", "access_token": creds["access_token"]})
    return {"access_token": resp["access_token"], "token_created": now()}


def _iso(ts):
    """'2026-11-02T18:30:00+0000' -> '2026-11-02T18:30:00Z'."""
    return ts.replace("+0000", "Z") if ts else ""


def _insights(http, media_id, token, graph=GRAPH):
    try:
        resp = http("GET", f"{graph}/{media_id}/insights", params={"metric": METRICS, "access_token": token})
    except PlatformError as e:
        if e.reconnect:
            raise
        return {}  # not available for this Reel (yet): keep the others
    values = {}
    for m in resp.get("data", []):
        vals = m.get("values") or [{}]
        values[m.get("name")] = as_int(vals[0].get("value"))
    return values


def views(creds, media_id, http=http_json):
    """The `views` insight of one Reel read with a Unified login token (None when absent)."""
    return _insights(http, media_id, creds["access_token"], FB_GRAPH).get("views")


def shared_to_feed(creds, media_id, http=http_json):
    """True when Instagram shared the (Trial) Reel to the feed, False when not, None when it does not say."""
    resp = http("GET", f"{FB_GRAPH}/{media_id}", params={"fields": "is_shared_to_feed",
                                                          "access_token": creds["access_token"]})
    flag = resp.get("is_shared_to_feed") if isinstance(resp, dict) else None
    return flag if isinstance(flag, bool) else None


def fetch(creds, http=http_json, now=time.time, on_tokens=None):
    """-> (posts, new token fields to store or None). on_tokens gets a refreshed token right away."""
    if not creds.get("access_token"):
        raise PlatformError("Instagram token missing", reconnect=True)
    new = None
    if needs_refresh(creds, now()):
        new = refresh(creds, http, now)
        if on_tokens:
            on_tokens(new)
        creds = {**creds, **new}
    token = creds["access_token"]
    if is_facebook_token(token):
        if not creds.get("account_id"):
            raise PlatformError(NEED_ID, reconnect=True)
        graph, media_url = FB_GRAPH, f"{FB_GRAPH}/{creds['account_id']}/media"
    else:
        graph, media_url = GRAPH, GRAPH + "/me/media"
    posts, url, params = [], media_url, {"fields": MEDIA_FIELDS, "limit": 50, "access_token": token}
    while url:
        page = http("GET", url, params=params)
        for m in page.get("data", []):
            if m.get("media_product_type") != "REELS":
                continue
            ins = _insights(http, m["id"], token, graph)
            likes = ins.get("likes", as_int(m.get("like_count")))
            comments = ins.get("comments", as_int(m.get("comments_count")))
            posts.append(Post("instagram", m["id"], m.get("permalink", ""), m.get("caption", ""),
                              _iso(m.get("timestamp")), ins.get("views"), likes, comments,
                              ins.get("shares"), ins.get("saved")))
        url, params = page.get("paging", {}).get("next"), None  # "next" already carries the query
    return posts, new
