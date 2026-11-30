"""scores: the equal-weight score of every linked video (design: notes/playbook-design.md, "Equal weighting").

    views_at(rows, platform, post_id, posted_at, days)   views of a post at its age, from the nearest snapshot
    baselines(rows, links, queue, now)                   {(platform, kind, days): median views} of the last 60 days
    video_scores(data_dir, notes_dir, now)               one dict per linked video: views, ratio per platform, score

A post's ratio at day d = its views at that age / the median views at that age of the baseline posts (TikTok and
YouTube: every post on the account; Instagram: linked posts only, Trial Reels and normal Reels apart). The score is
the mean of the platforms' ratios (a platform without a post or a ratio is left out, never zero). Ages 1, 3 and 7
days; day 3 ranks. A snapshot more than 12 h from the age is no snapshot; a baseline needs 3 posts at that age.
"""
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import statsstore
from common import CLIP_NOTES

AGES = (1, 3, 7)
WINDOW_DAYS = 60       # the baseline looks at posts of this many days
TOLERANCE = 12 * 3600  # seconds a snapshot may be off the age
MIN_POSTS = 3          # baseline posts that reached the age
DAY = 86400


def _ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nearest(post_rows, posted_ts, days):
    """Views of the snapshot nearest to posted_ts + days, within TOLERANCE; None when there is none."""
    found = _nearest_row(post_rows, posted_ts, days)
    return None if found is None else int(found["views"])


def _nearest_row(post_rows, posted_ts, days):
    """The snapshot (with views) nearest to posted_ts + days, within TOLERANCE; None when there is none."""
    target = posted_ts + days * DAY
    best = None
    for r in post_rows:
        if r.get("views") is None or not r.get("fetched_at"):
            continue
        gap = abs(_ts(r["fetched_at"]) - target)
        if gap <= TOLERANCE and (best is None or gap < best[0]):
            best = (gap, r)
    return None if best is None else best[1]


def views_at(rows, platform, post_id, posted_at, days):
    """Views of the post at its age of `days` days: the nearest snapshot within +-12 h, else None."""
    mine = [r for r in rows if r.get("platform") == platform and r.get("post_id") == post_id]
    return _nearest(mine, _ts(posted_at), days)


def _index(rows):
    """{(platform, post_id): (posted_ts, [rows])}; the post's earliest posted_at counts."""
    posts = {}
    for r in rows:
        if not r.get("posted_at") or not r.get("post_id"):
            continue
        found = posts.setdefault((r["platform"], r["post_id"]), [_ts(r["posted_at"]), []])
        found[0] = min(found[0], _ts(r["posted_at"]))
        found[1].append(r)
    return {k: (v[0], v[1]) for k, v in posts.items()}


def _kind(link_platform, name, queue):
    """Instagram: "trial" for the instagram_trial link or a queue entry whose instagram.trial is set, else "reel";
    other platforms: None."""
    if not link_platform.startswith("instagram"):
        return None
    q = (queue or {}).get(name)
    queued = isinstance(q, dict) and bool(q.get("trial")) and q.get("trial_ok") is not False
    return "trial" if link_platform == "instagram_trial" or queued else "reel"


def baselines(rows, links, queue, now):
    """{(platform, kind, days): median views at that age} over the posts of the last 60 days that reached it, for
    each platform and age with at least 3 such posts. kind is "trial" or "reel" for Instagram, else None.
    queue: {video name: its queue entry's instagram dict}."""
    posts = _index(rows)
    members = {}   # (platform, kind) -> post keys
    for key in posts:
        if key[0] in ("tiktok", "youtube"):
            members.setdefault((key[0], None), []).append(key)
    for name, posts_of in links.items():
        if name in statsstore.LISTS or not isinstance(posts_of, dict):
            continue
        for platform, post in posts_of.items():
            key = ("instagram", post.get("id") if isinstance(post, dict) else None)
            if platform.startswith("instagram") and key in posts:
                members.setdefault(("instagram", _kind(platform, name, queue)), []).append(key)
    out = {}
    for (platform, kind), keys in members.items():
        for days in AGES:
            values = []
            for key in keys:
                posted, post_rows = posts[key]
                if posted < now - WINDOW_DAYS * DAY or posted + days * DAY > now:
                    continue
                views = _nearest(post_rows, posted, days)
                if views is not None:
                    values.append(views)
            if len(values) >= MIN_POSTS:
                median = statistics.median(values)
                if median > 0:
                    out[(platform, kind, days)] = float(median)
    return out


def _queue_instagram(data_dir):
    """{video: instagram dict}: the queue entries, plus the stream clips whose Instagram post was a Trial Reel."""
    out = {}
    try:
        import postqueue
        out = {e.get("name"): e.get("instagram") for e in postqueue.load(data_dir)["entries"]}
    except Exception:   # noqa: BLE001 - a half-synced queue.json: the views still count, "trial" may be off
        pass
    try:
        import streams
        for state in streams.all_streams(data_dir / "streams"):
            for clip in (state.get("clips") or {}).values():
                trial = clip.get("trial") if isinstance(clip, dict) else None
                if (isinstance(trial, dict) and trial.get("id") is not None and clip.get("output")
                        and trial.get("state") in ("live", "promoted", "ended")):
                    out.setdefault(Path(clip["output"]).stem, {"trial": True})
    except Exception:   # noqa: BLE001 - no streams folder
        pass
    return out


def _queue_games(data_dir):
    """{video: game} of the posting queue's entries (data/queue.json); {} when it cannot be read."""
    try:
        import postqueue
        return {e.get("name"): e.get("game") for e in postqueue.load(data_dir)["entries"] if e.get("game")}
    except Exception:   # noqa: BLE001 - a half-synced queue.json: the game stays empty
        return {}


def _note_fields(video, notes_dir, game=None):
    """type, game, duration, hook and tease (a cut labelled tease) from the video's clip note; None/False without.
    The game: the note's post block (the plan's, else the frontmatter's), else `game` (the queue entry's)."""
    fields = {"type": None, "game": game or None, "duration": None, "hook": None, "tease": False}
    path = Path(notes_dir) / f"{video}.md"
    if not path.is_file():
        return fields
    import dashdata
    import retention   # late: it pulls in the Google login code
    note = dashdata.parse_note(path)
    fields.update(type=note["type"], duration=note["duration"], hook=note["hook"] or None,
                  game=(dashdata.note_post(note) or {}).get("game") or game or None)
    try:
        fields["tease"] = any(p["label"] == "tease" for p in retention.parse_cuts(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return fields


def video_scores(data_dir=None, notes_dir=None, now=time.time):
    """One dict per linked video: {"video", "type", "game", "duration", "hook", "tease", "posted_at",
    "platforms": {platform: {"views": {age: n|None}, "likes": {age: n|None}, "ratio": {age: x|None}}},
    "score": {age: x|None}, "likes_per_100": {age: x|None}}.
    likes_per_100 = the likes of the platforms that report them / their views x 100 (pooled, at the same snapshot);
    it is shown in the learning reports only and never enters the score.
    An announcement counts its instagram_trial post as its Instagram post, never both."""
    data_dir = Path(data_dir) if data_dir is not None else statsstore.DATA
    notes_dir = CLIP_NOTES if notes_dir is None else notes_dir
    current = now()
    links = statsstore.load_links(data_dir)
    rows = statsstore.read_rows(data_dir)
    posts = _index(rows)
    queue = _queue_instagram(data_dir)
    games = _queue_games(data_dir)
    base = baselines(rows, links, queue, current)
    out = []
    for name, linked in links.items():
        if name in statsstore.LISTS or not isinstance(linked, dict):
            continue
        chosen = {p: x for p, x in linked.items() if isinstance(x, dict) and x.get("id")}
        if "instagram_trial" in chosen:
            chosen.pop("instagram", None)
        platforms, starts = {}, []
        for platform, post in chosen.items():
            row_platform = "instagram" if platform.startswith("instagram") else platform
            found = posts.get((row_platform, post["id"]))
            views = {d: None for d in AGES}
            likes = {d: None for d in AGES}
            ratio = {d: None for d in AGES}
            if found:
                posted = found[0]
                starts.append(posted)
                kind = _kind(platform, name, queue)
                for d in AGES:
                    if posted + d * DAY > current:
                        continue   # the age is not reached yet
                    row = _nearest_row(found[1], posted, d)
                    if row is not None:
                        views[d] = int(row["views"])
                        likes[d] = None if row.get("likes") is None else int(row["likes"])
                    median = base.get((row_platform, kind, d))
                    if views[d] is not None and median:
                        ratio[d] = views[d] / median
            platforms[platform] = {"views": views, "likes": likes, "ratio": ratio}
        score, per_100 = {}, {}
        for d in AGES:
            parts = [p["ratio"][d] for p in platforms.values() if p["ratio"][d] is not None]
            score[d] = sum(parts) / len(parts) if parts else None
            both = [(p["likes"][d], p["views"][d]) for p in platforms.values()
                    if p["likes"][d] is not None and p["views"][d]]
            per_100[d] = 100 * sum(l for l, _ in both) / sum(v for _, v in both) if both else None
        out.append({"video": name, **_note_fields(name, notes_dir, games.get(name)),
                    "posted_at": _iso(min(starts)) if starts else None, "platforms": platforms, "score": score,
                    "likes_per_100": per_100})
    return out
