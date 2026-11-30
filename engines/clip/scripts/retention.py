"""Per-moment YouTube retention for my Shorts (notes/learning-what-works-design.md).

    python scripts/retention.py fetch     fetch every due video now (the hourly snapshot does this by itself)
    python scripts/retention.py report    per video and across videos: where viewers leave, by part of the edit

data/retention/<video>.json (synced): {video, post_id, posted_at, fetched_at, age_days, final, totals, curve}
with curve = [[elapsed ratio, audienceWatchRatio, relativeRetentionPerformance], ...] (up to 100 points).
Fetched at most once per 20 h while the post is 1-28 days old, then one final fetch; never after final.
"""
import argparse
import calendar
import json
import re
import sys
import time

import credentials
import statsstore
from common import CLIP_NOTES, ROOT
from platforms import youtube_auth
from platforms.base import PlatformError, http_json

DIR = ROOT / "data" / "retention"
REPORTS = "https://youtubeanalytics.googleapis.com/v2/reports"
DAY = 86400.0
MIN_AGE, LAST_AGE, EVERY = 1.0, 28.0, 20 * 3600.0


def _ts(iso):
    try:
        return float(calendar.timegm(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return None


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def due(record, posted_at, now):
    posted = _ts(posted_at)
    if posted is None or (now - posted) / DAY < MIN_AGE:
        return False
    if not record:
        return True
    if record.get("final"):
        return False
    fetched = _ts(record.get("fetched_at"))
    return fetched is None or now - fetched >= EVERY


def fetch_one(token, post_id, start, end, http=http_json):
    base = {"ids": "channel==MINE", "filters": f"video=={post_id}", "startDate": start, "endDate": end}
    auth = {"Authorization": f"Bearer {token}"}
    curve = http("GET", REPORTS, params={**base, "dimensions": "elapsedVideoTimeRatio",
                                         "metrics": "audienceWatchRatio,relativeRetentionPerformance"}, headers=auth)
    totals = http("GET", REPORTS, params={**base, "metrics": "views,averageViewDuration,averageViewPercentage"},
                  headers=auth)
    row = (totals.get("rows") or [[None, None, None]])[0]
    return {"totals": {"views": row[0], "avg_view_duration": row[1], "avg_view_pct": row[2]},
            "curve": [[float(x) if x is not None else None for x in r[:3]] for r in curve.get("rows") or []]}


def load(video, data_dir=None):
    try:
        return json.loads(((data_dir or DIR) / f"{video}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def store(video, record, data_dir=None):
    statsstore._write_atomic((data_dir or DIR) / f"{video}.json", json.dumps(record, ensure_ascii=False, indent=1))


def linked_shorts(stats_dir=None):
    """[(video, post_id, posted_at)] for every video linked to a YouTube post."""
    stats_dir = stats_dir or statsstore.DATA
    latest = statsstore.latest_by_post(statsstore.read_rows(stats_dir))
    out = []
    for video, posts in statsstore.load_links(stats_dir).items():
        if video in statsstore.LISTS or not isinstance(posts, dict) or "youtube" not in posts:
            continue
        post_id = posts["youtube"]["id"]
        out.append((video, post_id, (latest.get(("youtube", post_id)) or {}).get("posted_at", "")))
    return out


def fetch_all(data_dir=None, stats_dir=None, creds_mod=credentials, http=http_json, now=time.time):
    """Fetch every due video; -> the videos written. Never raises for one video or a dead login."""
    data_dir = data_dir or DIR
    creds = creds_mod.get("youtube")
    if youtube_auth.state(creds) != "connected":
        return []
    t = now()
    todo = [(v, p, at) for v, p, at in linked_shorts(stats_dir) if due(load(v, data_dir), at, t)]
    if not todo:
        return []
    try:
        token = youtube_auth.access_token(creds, http=http, now=now,
                                          on_tokens=lambda new: creds_mod.put("youtube", **new))
    except PlatformError as e:
        if e.reconnect:
            creds_mod.put("youtube", reconnect=True)   # Settings now says "log in again"
        print(f"retention: {e}")
        return []
    written = []
    for video, post_id, posted_at in todo:
        try:
            got = fetch_one(token, post_id, posted_at[:10], time.strftime("%Y-%m-%d", time.gmtime(t)), http)
        except PlatformError as e:
            if str(e).startswith("HTTP 401"):   # the token itself is refused: the login is gone
                creds_mod.put("youtube", reconnect=True)
                print(f"retention: {e}")
                break
            # 403 = not this channel's video (wrong link, or logged in with another Google account): only this one
            print(f"retention: {video}: {e}" + (" (is it this channel's video?)" if str(e).startswith("HTTP 403") else ""))
            continue
        age = round((t - _ts(posted_at)) / DAY, 2)
        store(video, {"video": video, "post_id": post_id, "posted_at": posted_at, "fetched_at": _iso(t),
                      "age_days": age, "final": age > LAST_AGE, **got}, data_dir)
        written.append(video)
    return written


# ---------------------------------------------------------------- lining up with the edit
DROP, DROP_WINDOW = 0.10, 2.0     # a fall of more than 10 points within 2 s of output time
CUT_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*(\d+):(\d+(?:\.\d+)?)-(\d+):(\d+(?:\.\d+)?)\s*\|[^|]*\|[^|]*\|\s*(.*?)\s*\|\s*$")


def parse_cuts(note_text):
    """The rows of the note's ## Cuts table -> [{label, start, end, what}] in output seconds."""
    m = re.search(r"^## Cuts\s*$(.*?)(?=^## |\Z)", note_text, re.M | re.S)
    parts = []
    for line in (m.group(1) if m else "").splitlines():
        row = CUT_ROW.match(line.strip())
        if not row:
            continue
        num, m1, s1, m2, s2, what = row.groups()
        label = ("outro" if num.lower() == "outro" else "tease" if what.lower().lstrip("*_ ").startswith("tease")
                 else f"seg{num}")
        parts.append({"label": label, "start": round(int(m1) * 60 + float(s1), 3),
                      "end": round(int(m2) * 60 + float(s2), 3), "what": what})
    return parts


def note_duration(note_text):
    m = re.search(r"^duration:\s*([\d.]+)\s*$", note_text, re.M)
    return float(m.group(1)) if m else None


def _points(curve, duration):
    return [(r[0] * duration, r[1]) for r in curve if r and r[0] is not None and r[1] is not None]


def at(curve, second, duration):
    """Audience watch ratio at an output second, linear between the curve's points."""
    if not curve or not duration:
        return None
    pts = _points(curve, duration)
    if not pts:
        return None
    if second <= pts[0][0]:
        return pts[0][1]
    for (t0, w0), (t1, w1) in zip(pts, pts[1:]):
        if t0 <= second <= t1:
            return w0 if t1 == t0 else w0 + (w1 - w0) * (second - t0) / (t1 - t0)
    return pts[-1][1]


def drops(curve, duration):
    """[(second, fall)]: falls of more than DROP within DROP_WINDOW s; overlapping falls count once (the biggest)."""
    if not curve or not duration:
        return []
    pts = _points(curve, duration)
    out = []
    for i, (t, w) in enumerate(pts):
        later = [w2 for t2, w2 in pts[i + 1:] if t2 - t <= DROP_WINDOW + 1e-9]
        fall = w - min(later) if later else 0.0
        if fall <= DROP + 1e-9:
            continue
        hit = (round(t, 2), round(fall, 3))
        if out and t - out[-1][0] <= DROP_WINDOW:
            if fall > out[-1][1]:
                out[-1] = hit
            continue
        out.append(hit)
    return out


def _steepest(pts, second):
    """The middle of the biggest single step down within DROP_WINDOW s from second."""
    steps = [(w0 - w1, (t0 + t1) / 2) for (t0, w0), (t1, w1) in zip(pts, pts[1:])
             if t0 >= second - 1e-9 and t1 - second <= DROP_WINDOW + 1e-9]
    return max(steps)[1] if steps else second


def _part_types(parts):
    segs = [p for p in parts if p["label"] not in ("tease", "outro")]
    types = {}
    for i, p in enumerate(segs):
        types[id(p)] = "first" if i == 0 else "last" if i == len(segs) - 1 else "middle"
    return [p["label"] if p["label"] in ("tease", "outro") else types[id(p)] for p in parts]


def video_report(record, parts, duration):
    curve = record.get("curve") or []
    totals = record.get("totals") or {}
    out = {"pct_viewed": totals.get("avg_view_pct"), "at_3s": at(curve, 3.0, duration),
           "end": curve[-1][1] if curve else None, "drops": [], "parts": []}
    for p, kind in zip(parts, _part_types(parts)):
        a, b = at(curve, p["start"], duration), at(curve, p["end"], duration)
        length = p["end"] - p["start"]
        out["parts"].append({"label": p["label"], "type": kind, "what": p["what"], "start_ret": a, "end_ret": b,
                             "per_s": (a - b) / length if a is not None and b is not None and length > 0 else None})
    pts = _points(curve, duration) if duration else []
    for second, fall in drops(curve, duration):
        where = _steepest(pts, second)   # the part where it falls, not the high point before it
        label = next((p["label"] for p in parts if p["start"] <= where < p["end"]), parts[-1]["label"] if parts else "")
        out["drops"].append((second, fall, label))
    return out


def _note(video, notes_dir):
    try:
        return ((notes_dir or CLIP_NOTES) / f"{video}.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def records(data_dir=None):
    out = []
    for path in sorted((data_dir or DIR).glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def outcome(video, data_dir=None, notes_dir=None):
    """{pct_viewed, at_3s, end} for the learning table, or None without retention data."""
    record = load(video, data_dir)
    if not record:
        return None
    r = video_report(record, [], note_duration(_note(video, notes_dir)))
    return {"pct_viewed": r["pct_viewed"], "at_3s": r["at_3s"], "end": r["end"]}


def _pct(x):
    return "-" if x is None else f"{x * 100:.0f}%"


def _viewed(pct):
    return "-" if pct is None else f"{pct:.0f}%"


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def report(data_dir=None, notes_dir=None, now=time.time):
    data_dir = data_dir or DIR
    recs = sorted(records(data_dir), key=lambda r: r.get("posted_at") or "", reverse=True)
    if not recs:
        return "no retention data yet: log in with Google in Settings (YouTube card), the hourly refresh does the rest"
    lines = [f"Retention of {len(recs)} YouTube Short(s), newest first (watch ratio; > 100% = rewatched):"]
    reports = []
    for rec in recs:
        text = _note(rec["video"], notes_dir)
        parts, duration = parse_cuts(text), note_duration(text)
        views = (rec.get("totals") or {}).get("views")
        head = f"{rec['video']} (day {rec.get('age_days', '?')}, {views if views is not None else '?'} views)"
        if not rec.get("curve"):
            lines.append(f"{head}: no curve yet")
            continue
        r = video_report(rec, parts, duration)
        reports.append((rec, parts, r))
        line = (f"{head}: viewed {_viewed(r['pct_viewed'])}, at 3 s {_pct(r['at_3s'])}, "
                f"end {_pct(r['end'])}")
        if not parts:
            line += " · no Cuts table: parts unknown"
        elif not duration:
            line += " · no duration in the note: parts unknown"
        lines.append(line)
        what = {p["label"]: p["what"] for p in parts}
        for second, fall, label in sorted(r["drops"], key=lambda d: -d[1])[:3]:
            lines.append(f"  drop at {second:.1f} s: -{fall * 100:.0f} pts in {label or '?'}"
                         + (f" ({what[label][:60]})" if label in what else ""))
    lines += ["", "Across videos (a rule needs n >= 3):"]
    after_tease = [p["end_ret"] for _, _, r in reports for p in r["parts"] if p["label"] == "tease"]
    m = _median(after_tease)
    lines.append(f"after the tease: median {_pct(m)} (n={len([x for x in after_tease if x is not None])})")
    for name, key in (("at 3 s", "at_3s"), ("at the end", "end")):
        xs = [r[key] for _, _, r in reports if r[key] is not None]
        lines.append(f"{name}: median {_pct(_median(xs))} (n={len(xs)})")
    for kind in ("tease", "first", "middle", "last"):
        xs = [p["per_s"] for _, _, r in reports for p in r["parts"] if p["type"] == kind and p["per_s"] is not None]
        if xs:
            lines.append(f"loss per second in {kind} parts: median {_median(xs) * 100:.1f} pts/s (n={len(xs)})")
    groups = {"facecam tease": [], "other": []}
    for _, parts, r in reports:
        if not parts:
            continue
        facecam = any(p["label"] == "tease" and "facecam" in p["what"].lower() for p in parts)
        groups["facecam tease" if facecam else "other"].append(r)
    for name, rs in groups.items():
        if rs:
            lines.append(f"{name}: at 3 s {_pct(_median([r['at_3s'] for r in rs]))}, "
                         f"viewed {_viewed(_median([r['pct_viewed'] for r in rs]))} (n={len(rs)})")
    statsstore._write_atomic(data_dir / "_reported.json", json.dumps({"at": _iso(now())}))
    return "\n".join(lines)


def new_since_report(data_dir=None):
    """How many records were fetched after the last report (all of them before the first report)."""
    data_dir = data_dir or DIR
    try:
        last = _ts(json.loads((data_dir / "_reported.json").read_text(encoding="utf-8")).get("at")) or 0.0
    except (OSError, ValueError):
        last = 0.0
    return sum(1 for r in records(data_dir) if (_ts(r.get("fetched_at")) or 0.0) > last)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["fetch", "report"])
    args = ap.parse_args(argv)
    if args.command == "fetch":
        written = fetch_all()
        print(f"retention: {len(written)} video(s)" + (f": {', '.join(written)}" if written else ""))
        return 0
    print(report())
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
