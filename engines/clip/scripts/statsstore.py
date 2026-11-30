"""Synced dashboard data in data/: which platform post belongs to which video, and stats snapshots.

    data/posts.json           {video: {platform: {id, url[, auto: true]}}, "_ignored": ["platform:id", ...],
                              "_no_auto": ["platform:id", ...]}  (unlinked by me: never auto-linked again)
    data/stats/YYYY-MM.jsonl  one JSON object per post per refresh (append-only, so OneDrive rarely conflicts)
"""
import json
import os

from common import ROOT

DATA = ROOT / "data"
LISTS = ("_ignored", "_no_auto")   # keys of posts.json that are lists of "platform:id", not videos


def _write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def load_links(data_dir=DATA, strict=False):
    """strict (every writer): only a missing file reads as empty; a file that is locked or half-synced raises, so
    it is never overwritten with a near-empty copy (the hourly auto-link writes this file unattended)."""
    try:
        links = json.loads((data_dir / "posts.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        links = {}
    except (OSError, ValueError):
        if strict:
            raise
        links = {}
    links.setdefault("_ignored", [])
    return links


def save_links(links, data_dir=DATA):
    _write_atomic(data_dir / "posts.json", json.dumps(links, ensure_ascii=False, indent=1))


def link(video, platform, post_id, url, data_dir=DATA, auto=False):
    links = load_links(data_dir, strict=True)
    for name, posts in links.items():  # a post belongs to one video
        if name not in LISTS and posts.get(platform, {}).get("id") == post_id:
            del posts[platform]
    links.setdefault(video, {})[platform] = {"id": post_id, "url": url, **({"auto": True} if auto else {})}
    save_links(links, data_dir)


def unlink(video, platform, data_dir=DATA):
    """Remove a link; the post goes on _no_auto so auto-linking never puts it back. -> its id, or None."""
    links = load_links(data_dir, strict=True)
    post = links.get(video, {}).pop(platform, None) if video not in LISTS else None
    if not isinstance(post, dict):
        return None
    key = f"{platform}:{post['id']}"
    no_auto = links.setdefault("_no_auto", [])
    if key not in no_auto:
        no_auto.append(key)
    save_links(links, data_dir)
    return post["id"]


def ignore(platform, post_id, data_dir=DATA):
    links = load_links(data_dir, strict=True)
    key = f"{platform}:{post_id}"
    if key not in links["_ignored"]:
        links["_ignored"].append(key)
    save_links(links, data_dir)


def linked_post_ids(links):
    """(platform, post_id) of every linked or ignored post."""
    ids = {tuple(k.split(":", 1)) for k in links.get("_ignored", [])}
    for name, posts in links.items():
        if name not in LISTS:
            ids |= {("instagram" if platform == "instagram_trial" else platform, p["id"])   # a trial link: its stats row says instagram
                    for platform, p in posts.items()}
    return ids


def append_snapshot(rows, data_dir=DATA):
    by_month = {}
    for r in rows:
        by_month.setdefault(r["fetched_at"][:7], []).append(r)
    for month, part in by_month.items():
        path = data_dir / "stats" / f"{month}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in part)
    return len(rows)


def read_rows(data_dir=DATA, since=None):
    rows = []
    for path in sorted((data_dir / "stats").glob("*.jsonl")):
        if since and path.stem < since[:7]:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not since or r.get("fetched_at", "") >= since:
                rows.append(r)
    return rows


def latest_per_hour(rows):
    """One row per post per hour (the last one): both PCs may snapshot in the same hour."""
    keep = {}
    for r in sorted(rows, key=lambda r: r["fetched_at"]):
        keep[(r["platform"], r["post_id"], r["fetched_at"][:13])] = r
    return sorted(keep.values(), key=lambda r: r["fetched_at"])


def latest_by_post(rows):
    latest = {}
    for r in rows:
        key = (r["platform"], r["post_id"])
        if key not in latest or r["fetched_at"] >= latest[key]["fetched_at"]:
            latest[key] = r
    return latest
