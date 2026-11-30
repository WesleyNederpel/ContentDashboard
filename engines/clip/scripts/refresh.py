"""Fetch every connected platform and append one stats snapshot: on dashboard open, the Refresh button and
the hourly scheduled task (dashboard.py --snapshot). One platform failing never stops the others."""
import datetime
import json
import os
import time

import credentials
from common import TEMP
from platforms import instagram, tiktok, youtube
from platforms.base import PlatformError
from statsstore import DATA, append_snapshot, latest_by_post, load_links, read_rows

CONNECTORS = {"tiktok": tiktok.fetch, "instagram": instagram.fetch, "youtube": youtube.fetch}
STATUS_FILE = TEMP.parent / "refresh_status.json"
LOCK_FILE = TEMP.parent / "refresh.lock"  # per PC: the hourly task and the Refresh button must not both renew tokens
LOCK_STALE = 900  # a lock older than 15 min was left by a crashed run
COUNTS = ("views", "likes", "comments", "shares", "saves")


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _take_lock(lock_file):
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - lock_file.stat().st_mtime > LOCK_STALE:
            lock_file.unlink()
    except OSError:
        pass
    try:
        os.close(os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def _counts(row):
    return tuple(row.get(k) for k in COUNTS + ("duration",)) if row else None


def refresh_all(connectors=CONNECTORS, creds_mod=credentials, data_dir=DATA, now=time.time, status_file=STATUS_FILE,
                lock_file=LOCK_FILE):
    at = _iso(now())
    if not _take_lock(lock_file):
        return {p: {"ok": False, "posts": 0, "error": "another refresh is running", "reconnect": False, "at": at}
                for p in connectors}
    try:
        result = _refresh(connectors, creds_mod, data_dir, at)
    finally:
        lock_file.unlink(missing_ok=True)
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def _refresh(connectors, creds_mod, data_dir, at):
    connected = creds_mod.status()
    ignored = set(load_links(data_dir)["_ignored"])
    latest = latest_by_post(read_rows(data_dir))
    result = {}
    for platform, fetch in connectors.items():
        r = {"ok": False, "posts": 0, "error": None, "reconnect": False, "at": at}
        if not connected.get(platform, {}).get("connected"):
            r["error"] = "not connected"
        else:
            try:
                got = fetch(creds_mod.get(platform), on_tokens=lambda t, p=platform: creds_mod.put(p, **t))
                posts, tokens = got if isinstance(got, tuple) else (got, None)
                if tokens:
                    creds_mod.put(platform, **tokens)
                rows = [{**p.to_row(), "fetched_at": at} for p in posts if f"{platform}:{p.post_id}" not in ignored]
                # only changed counts are stored: an unchanged post keeps its last row (stats sync over OneDrive)
                append_snapshot([row for row in rows
                                 if _counts(row) != _counts(latest.get((platform, row["post_id"])))], data_dir)
                r.update(ok=True, posts=len(posts), missing_views=sum(row["views"] is None for row in rows))
            except PlatformError as e:
                r.update(error=str(e), reconnect=e.reconnect)
            except Exception as e:  # a bug in one connector must not stop the hourly snapshot of the others
                r["error"] = f"{type(e).__name__}: {e}"
        result[platform] = r
    return result


def last_status(status_file=STATUS_FILE):
    try:
        return json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
