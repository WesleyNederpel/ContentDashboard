"""Claude's view estimates for stream moments, checked against the real views 48 h and 7 d after posting.

    views_at(rows, ...)   a post's views at a checkpoint, from the stats rows (None when it cannot be known)
    check(...)            one result per posted stream video and platform
    write_note(results)   the generated part of notes/estimate-check.md (hit rate, bias per type, last checks)

Run by the hourly snapshot (`dashboard.py --snapshot`), on the processor PC only: both PCs snapshot, and two
PCs rewriting the same note would make OneDrive conflicts.
"""
import statistics
import time
from pathlib import Path

import dashdata
import statsstore
import streams
from common import CLIP_NOTES, NOTES
from moments import PLATFORMS, _plural, _posted_epoch

CHECKPOINTS = (("views_48h", 48, 6), ("views_7d", 168, 24))   # key, hours after posting, tolerance (hours)
LAST_CHECKS = 20   # rows of the table in the note
START, END = "<!-- auto -->", "<!-- /auto -->"
NOTHING = "(No estimate has been checked yet: it needs a video made from a stream that was posted 48 hours ago.)"


def views_at(rows, platform, post_id, posted_at, hours, tolerance_h):
    """The views of one post `hours` after `posted_at`, or None when that cannot be known.

    The stats store appends a row only when a post's counts change, so: the row nearest the checkpoint within
    the tolerance; else the last row before the window when the next row after it shows the same views (nothing
    changed in between, so that number was still true at the checkpoint); else None. A later, different number
    is never used in its place. Rows without views are ignored."""
    posted = _posted_epoch(posted_at)
    if posted is None:
        return None
    target, tol = posted + hours * 3600, tolerance_h * 3600
    mine = []
    for r in rows:
        t = _posted_epoch(r.get("fetched_at"))
        if r.get("platform") == platform and r.get("post_id") == post_id and r.get("views") is not None \
                and t is not None:
            mine.append((t, r["views"]))
    mine.sort()
    near = [(abs(t - target), t, v) for t, v in mine if abs(t - target) <= tol]
    if near:
        return min(near)[2]   # ties: the earlier row
    before = [v for t, v in mine if t < target - tol]
    after = [v for t, v in mine if t > target + tol]
    return before[-1] if before and after and before[-1] == after[0] else None


def _moments(streams_dir):
    """{(vod, moment id): moment} of every moment that has an estimate."""
    found = {}
    for state in streams.all_streams(streams_dir):
        for m in state.get("moments") or []:
            if isinstance(m, dict) and isinstance(m.get("estimate"), dict):
                found[(str(state["vod"]), str(m.get("id")))] = m
    return found


def _is_band(e):
    return isinstance(e, dict) and all(isinstance(e.get(k), (int, float)) for k in ("low", "high"))


def check(notes_dir=CLIP_NOTES, data_dir=statsstore.DATA, streams_dir=streams.DIR, now=None):
    """Per posted video made from a stream moment and per platform: the estimated band, the real views at 48 h
    and 7 d, `inside` the band and `ratio` (views / band middle), judged on the latest checkpoint known. A
    checkpoint counts once its window has closed (a closer row could still arrive before). [] elsewhere than on
    the processor PC."""
    if not streams.is_processor(streams_dir):
        return []
    now = time.time() if now is None else now
    wanted = _moments(streams_dir)
    links = statsstore.load_links(data_dir)
    rows = statsstore.read_rows(data_dir)
    latest = statsstore.latest_by_post(rows)
    results = []
    for video in dashdata.list_videos(notes_dir):
        moment = wanted.get((video["stream"], video["candidate"]))
        posts = links.get(video["name"])
        if moment is None or not isinstance(posts, dict):
            continue
        for platform in PLATFORMS:
            band = moment["estimate"].get(platform)
            post = posts.get(platform)
            last = latest.get((platform, post.get("id"))) if isinstance(post, dict) else None
            if last is None or not _is_band(band):
                continue
            posted_at = last.get("posted_at")
            posted = _posted_epoch(posted_at)
            if posted is None:
                continue
            seen = {key: views_at(rows, platform, post["id"], posted_at, hours, tol)
                    if now >= posted + (hours + tol) * 3600 else None for key, hours, tol in CHECKPOINTS}
            views = seen["views_7d"] if seen["views_7d"] is not None else seen["views_48h"]
            if views is None:
                continue
            middle = (band["low"] + band["high"]) / 2
            results.append({"vod": video["stream"], "candidate": video["candidate"], "video": video["name"],
                            "platform": platform, "type": moment.get("type") or "other",
                            "low": band["low"], "high": band["high"], "posted_at": posted_at, **seen,
                            "inside": band["low"] <= views <= band["high"],
                            "ratio": views / middle if middle else None})
    return results


def _bias(ratio):
    """The median ratio (views / band middle) as the estimate's error: 0.71 -> '40 % too high'."""
    if ratio <= 0:
        return "far too high (no views)"
    pct = round(abs(1 / ratio - 1) * 100)
    return "about right" if pct == 0 else f"{pct} % too {'high' if ratio < 1 else 'low'}"


def _views(n):
    return "-" if n is None else f"{n:,}"


def render(results):
    """The generated part of the note, as Markdown."""
    if not results:
        return NOTHING
    settled = [r for r in results if r.get("views_7d") is not None]
    early = len(results) - len(settled)
    lines = ["Hit rate and bias are judged on the 7 d views only (the band is a settled-views estimate). 48 h "
             "numbers stay in the table as an early signal. ratio = real views / band middle: below 1 means the "
             "estimate was too high."]
    if early:
        lines.append(f"{_plural(early, 'check')} {'is' if early == 1 else 'are'} still 48 h only and not counted "
                     "in the hit rate or the bias.")
    lines += ["", "### Hit rate (views inside the band)", ""]
    for platform in PLATFORMS:
        mine = [r for r in settled if r["platform"] == platform]
        hits = sum(1 for r in mine if r["inside"])
        lines.append(f"- {platform}: {hits} of {len(mine)} inside the band ({round(100 * hits / len(mine))} %)"
                     if mine else f"- {platform}: no 7 d checks yet")
    lines += ["", "### Bias per type (median ratio)", ""]
    by_type = {}
    for r in settled:
        if r["ratio"] is not None:
            by_type.setdefault(r["type"], []).append(r["ratio"])
    if by_type:
        for type_, ratios in sorted(by_type.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            lines.append(f"- {type_}: {_bias(statistics.median(ratios))} ({len(ratios)} checks)")
    else:
        lines.append("- none yet")
    lines += ["", f"### Last {LAST_CHECKS} checks", "",
              "| posted | video | platform | type | band | 48 h | 7 d | ratio | inside |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(results, key=lambda r: (r["posted_at"], r["video"], r["platform"]), reverse=True)[:LAST_CHECKS]:
        ratio = "-" if r["ratio"] is None else f"{r['ratio']:.2f}"
        lines.append(f"| {r['posted_at'][:10]} | [[{r['video']}]] | {r['platform']} | {r['type']} | "
                     f"{r['low']:,}-{r['high']:,} | {_views(r['views_48h'])} | {_views(r['views_7d'])} | "
                     f"{ratio} | {'yes' if r['inside'] else 'no'} |")
    return "\n".join(lines)


def write_note(results, path=NOTES / "estimate-check.md", streams_dir=streams.DIR):
    """Rewrite the part of the note between the markers; text outside stays. A note without the marker pair gets
    one appended (nothing lost). Written only when the text really changed (an identical rewrite would still
    make OneDrive sync, and two PCs would conflict) and only on the processor PC."""
    if not streams.is_processor(streams_dir):
        return
    path = Path(path)
    try:
        old = dashdata.read_text(path)[0]
    except OSError:
        old = ""
    block = f"{START}\n{render(results)}\n{END}"
    i = old.rfind(START)
    j = old.find(END, i + len(START)) if i >= 0 else -1
    if j >= 0:
        new = old[:i] + block + old[j + len(END):]
    else:
        new = old + ("\n" if old and not old.endswith("\n") else "") + ("\n" if old else "") + block + "\n"
    if new != old:
        statsstore._write_atomic(path, new)
