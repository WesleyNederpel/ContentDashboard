"""The learning record (project 2 of notes/learning-roadmap.md): what a local picker can later learn from.

    record_rows / write_record(state)     data/learning/<vod>.jsonl: one line per candidate with Claude's verdict,
                                          rewritten whole on every moments save and transcript add
    write_record_safe / retry_behind      a failed write never fails the caller: state["record_behind"] says so
    archive(vod, work)                    the whole transcript (gz) and the per-second signals, kept in data/
    rebuild / table                       rewrite records; join them with what came of each moment

    python scripts/learning.py rebuild <vod> [<vod> ...] | --all
    python scripts/learning.py table
    python scripts/learning.py daily | week   the daily and weekly learning reports (scores.py: the equal-weight score)

Groups of the reports (GROUPS): game, moment (the moment type of a stream clip, from its stream's verdicts; an inbox
clip or announcement has none), hook_kind (question / quote / statement), length
(<20 s, 20-40 s, >40 s), slot (the posting slot the video went out at, in Dutch time: the queue's slot nearest to
its post time within 30 minutes, else "other") and tease (a cut labelled tease or not). A video without the
field is left out of that group. Every group line carries its n.
"""
import argparse
import gzip
import json
import os
import shutil
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import playbook
import scores
import statsstore
import streams
from common import ROOT, temp_dir

DIR = ROOT / "data" / "learning"
PLATFORMS = ("tiktok", "youtube")
GROUPS = ("game", "moment", "hook_kind", "length", "slot", "tease")
DAY = 86400
SLOT_REACH = 30 * 60        # seconds a post time may be off a queue slot
DAILY_DAYS, GROUP_DAYS = 7, 28
DAILY_LINES = 40
TASTE_DAILY_LINES = 8       # most lines the daily gives to the A/B picks
LISTED = 10                 # videos the daily lists one by one


def _local_ranks(candidates):
    """{id: 1-based place by score among the signal candidates} (ties: earlier start first)."""
    signal = [c for c in candidates if (c.get("source") or "signals") == "signals"]
    signal.sort(key=lambda c: (-float(c.get("score") or 0), float(c.get("start") or 0)))
    return {c["id"]: i for i, c in enumerate(signal, 1)}


def record_rows(state):
    """One row per candidate, in candidate order (see the module docstring and notes/claude-picks-design.md)."""
    candidates = state.get("candidates") or []
    ranks = _local_ranks(candidates)
    verdicts = {m.get("id"): m for m in state.get("moments") or [] if isinstance(m, dict)}
    read = bool(state.get("transcript_read"))
    rows = []
    for c in candidates:
        v = verdicts.get(c["id"])
        rows.append({"vod": state["vod"], "id": c["id"], "source": c.get("source") or "signals",
                     "start": c.get("start"), "end": c.get("end"), "text": c.get("text", ""),
                     "signals": c.get("signals") or {}, "score": c.get("score"), "local_rank": ranks.get(c["id"]),
                     "near": c.get("near"), "would_rank": c.get("would_rank"), "why": c.get("why"),
                     "transcript_read": read,
                     "verdict": {k: x for k, x in v.items() if k != "id"} if v is not None else None,
                     "saved_at": state.get("moments_at")})
    return rows


def write_record(state, learn_dir=None):
    """Write <vod>.jsonl whole and atomically. Raises OSError (locked by OneDrive ...)."""
    learn_dir = DIR if learn_dir is None else learn_dir
    path = Path(learn_dir) / f"{state['vod']}.jsonl"
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in record_rows(state))
    statsstore._write_atomic(path, text)
    return path


def write_record_safe(state, data_dir=streams.DIR, learn_dir=None):
    """write_record, but a failure only sets state["record_behind"] (saved) and returns its text; a success
    clears the flag. Never raises for the record itself."""
    try:
        write_record(state, learn_dir)
    except OSError as e:
        state["record_behind"] = str(e) or type(e).__name__
        try:
            streams.save(state, data_dir)
        except OSError:
            pass   # the state file is locked too: the flag catches up on the stream's next save
        return state["record_behind"]
    if state.pop("record_behind", None) is not None:
        try:
            streams.save(state, data_dir)
        except OSError:
            pass
    return None


def retry_behind(data_dir=streams.DIR, learn_dir=None):
    """Write the record of every stream marked record_behind; the vods still behind."""
    return [s["vod"] for s in streams.all_streams(data_dir)
            if s.get("record_behind") is not None and write_record_safe(s, data_dir, learn_dir) is not None]


def archive(vod, work, learn_dir=None):
    """Keep the whole transcript (segments start/end/text, gzip) and signals.npz in learn_dir, once each: the temp
    folder gets cleaned, and the lines nobody picked are what a local picker learns "no" from."""
    learn_dir = DIR if learn_dir is None else learn_dir
    work, learn_dir = Path(work), Path(learn_dir)
    gz = learn_dir / f"{vod}-transcript.json.gz"
    source = work / "transcript" / "transcript.json"
    if not gz.exists() and source.is_file():
        segments = json.loads(source.read_text(encoding="utf-8")).get("segments") or []
        slim = {"segments": [{"start": s.get("start"), "end": s.get("end"), "text": s.get("text", "")}
                             for s in segments]}
        learn_dir.mkdir(parents=True, exist_ok=True)
        tmp = gz.with_name(gz.name + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(slim, f, ensure_ascii=False)
        os.replace(tmp, gz)
    npz = learn_dir / f"{vod}-signals.npz"
    if not npz.exists() and (work / "signals.npz").is_file():
        learn_dir.mkdir(parents=True, exist_ok=True)
        tmp = npz.with_name(npz.name + ".tmp")
        shutil.copyfile(work / "signals.npz", tmp)
        os.replace(tmp, npz)


def rebuild(vods=None, data_dir=streams.DIR, learn_dir=None):
    """Rewrite the record of the given streams (None: every stream with verdicts); the vods written."""
    if vods is None:
        states = [s for s in streams.all_streams(data_dir) if s.get("moments")]
    else:
        states = [s for s in (streams.load(v, data_dir) for v in vods) if s is not None]
    done = []
    for state in states:
        if write_record_safe(state, data_dir, learn_dir) is None:
            done.append(state["vod"])
    return done


def _instagram(clip, posts, latest, queue_ig):
    """The video's Instagram post for the learning table: {"views", "trial", "version"} or None when none is
    linked. trial: it went out as a Trial Reel (shown to non-followers, comparable between clips; an old normal
    Reel is not). version: the version Instagram showed: a GTA clip's Trial Reel went out while it was in Review
    (clip trial "version"), the queue posts the approved one."""
    post = posts.get("instagram") if isinstance(posts, dict) else None
    if not isinstance(post, dict) or not post.get("id"):
        return None
    row = latest.get(("instagram", post["id"]))
    trial = clip.get("trial") if isinstance(clip.get("trial"), dict) else {}
    if trial.get("id") is not None and str(trial["id"]) == str(post["id"]):
        is_trial, version = trial.get("state") in ("live", "promoted", "ended"), trial.get("version")
    else:
        q = queue_ig if isinstance(queue_ig, dict) else {}
        is_trial, version = bool(q.get("trial")) and q.get("trial_ok") is not False, clip.get("approved")
    return {"views": row.get("views") if row else None, "trial": is_trial, "version": version}


def _outcome(clip, links, latest, retention_dir=None, notes_dir=None, queue=None, picks=None):
    """queue: {video name: its queue entry's instagram dict} (Trial Reel or not); picks: {video name: its A/B pick
    record} from data/learning/taste.jsonl."""
    import retention   # late: it pulls in the Google login code
    clip = clip if isinstance(clip, dict) else None
    views = {p: None for p in PLATFORMS}
    instagram = None
    if clip and clip.get("output"):
        posts = links.get(Path(clip["output"]).stem)
        instagram = _instagram(clip, posts, latest, (queue or {}).get(Path(clip["output"]).stem))
        for p in PLATFORMS:
            post = posts.get(p) if isinstance(posts, dict) else None
            row = latest.get((p, post.get("id"))) if isinstance(post, dict) else None
            if row is not None:
                views[p] = row.get("views")
    rejected = None
    if clip and clip.get("state") in ("rejected", "trial ended"):
        rejected = (clip.get("reject_reason") or "").strip() or "rejected"
    return {"fetched": clip is not None, "approved": (clip or {}).get("approved"), "rejected": rejected,
            "feedback": len([f for f in (clip or {}).get("feedback") or [] if isinstance(f, dict)]),
            "views": views,
            "retention": retention.outcome(Path(clip["output"]).stem, retention_dir, notes_dir)
            if clip and clip.get("output") else None,
            "instagram": instagram, "score": None,
            "pick": _pick_of((picks or {}).get(Path(clip["output"]).stem)) if clip and clip.get("output") else None}


def _pick_of(record):
    """{chosen, differs} of a taste record (a or b, the categories the two versions differed in); None without."""
    if not isinstance(record, dict) or record.get("chosen") not in ("a", "b"):
        return None
    return {"chosen": record["chosen"], "differs": list(record.get("differs") or [])}


def clip_output(clip):
    """The video name (output file stem) of a stream clip, None without."""
    return Path(clip["output"]).stem if isinstance(clip, dict) and clip.get("output") else None


def table(data_dir=streams.DIR, learn_dir=None, stats_dir=statsstore.DATA, notes_dir=None):
    """Every record row plus its outcome (fetched, approved version, reject reason, feedback count, latest views, score {1,3,7},
    YouTube retention {pct_viewed, at_3s, end} from data/retention/, Instagram {views, trial, version})."""
    import postqueue   # late: only the table needs the queue
    learn_dir = DIR if learn_dir is None else learn_dir
    links = statsstore.load_links(stats_dir)
    latest = statsstore.latest_by_post(statsstore.read_rows(stats_dir))
    try:
        queue = {e.get("name"): e.get("instagram") for e in postqueue.load(stats_dir)["entries"]}
    except Exception:   # noqa: BLE001 - a half-synced queue.json: the views still count, "trial" may be off
        queue = {}
    try:
        score_of = {v["video"]: v["score"] for v in scores.video_scores(stats_dir, notes_dir)}
    except Exception:   # noqa: BLE001 - a half-synced posts.json: the table still works, without scores
        score_of = {}
    import taste   # late: taste imports this module
    picks = {r.get("video"): r for r in taste.load(learn_dir)}   # the last pick of a video wins
    out = []
    for path in sorted(Path(learn_dir).glob("*.jsonl")):
        if not path.stem.isdigit():   # taste.jsonl and other non-VOD files live here too
            continue
        state = streams.load(path.stem, data_dir) or {}
        clips = state.get("clips") or {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                row["outcome"] = _outcome(clips.get(row["id"]), links, latest, Path(stats_dir) / "retention",
                                          notes_dir, queue, picks)
                row["outcome"]["score"] = score_of.get(clip_output(clips.get(row["id"])))
                out.append(row)
    return out


# --- the daily and weekly reports ---------------------------------------------------------------------------------
def _slots(data_dir):
    try:
        import postqueue
        return list(postqueue.load(data_dir)["slots"])
    except Exception:   # noqa: BLE001 - a half-synced queue.json: the default slots
        return ["12:30", "16:00", "19:30", "21:00"]


def _slot(posted_at, slots):
    import postqueue
    dutch = postqueue.to_dutch(datetime.fromisoformat(posted_at.replace("Z", "+00:00")))
    minutes = dutch.hour * 60 + dutch.minute
    best = None
    for slot in slots:
        h, m = (int(x) for x in slot.split(":"))
        gap = abs(minutes - (h * 60 + m))
        if gap * 60 <= SLOT_REACH and (best is None or gap < best[0]):
            best = (gap, slot)
    return best[1] if best else "other"


def moment_types(data_dir=None):
    """{video name: moment type} of the stream clips that have an output, from the stream states (data_dir/streams;
    None: the real ones)."""
    found = {}
    try:
        states = streams.all_streams(streams.DIR if data_dir is None else Path(data_dir) / "streams")
    except OSError:
        return found
    for state in states:
        kinds = {m.get("id"): m.get("type") for m in state.get("moments") or [] if isinstance(m, dict)}
        for cid, clip in (state.get("clips") or {}).items():
            name, kind = clip_output(clip), kinds.get(cid)
            if name and kind:
                found[name] = kind
    return found


def group_values(video, slots=("12:30", "16:00", "19:30", "21:00"), moments=None):
    """{group: value} of one video_scores row; a group the video has no field for is left out. moments: the
    moment_types() map (a stream clip's moment type)."""
    out = {}
    if video.get("game"):
        out["game"] = video["game"]
    if (moments or {}).get(video.get("video")):
        out["moment"] = moments[video["video"]]
    hook = (video.get("hook") or "").strip()
    if hook:
        out["hook_kind"] = ("question" if hook.endswith("?")
                            else "quote" if hook[0] in "\"\u201c\u201e\u00ab" else "statement")
    if video.get("duration"):
        out["length"] = "<20 s" if video["duration"] < 20 else "20-40 s" if video["duration"] <= 40 else ">40 s"
    if video.get("posted_at"):
        out["slot"] = _slot(video["posted_at"], slots)
    out["tease"] = "tease" if video.get("tease") else "no tease"
    return out


def _fmt(x):
    return "-" if x is None else f"{x:.2f}"


def _iso_ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def _likes(video, age):
    """The video's likes per 100 views at that age; None without likes data."""
    return (video.get("likes_per_100") or {}).get(age)


def _group_lines(entries, slots, basis_of=None, previous=None, minimum=2, moments=None):
    """Lines "<group> <value>: median x (n=N)" for entries (video, score[, age]); groups in GROUPS order, biggest n
    first; a value with fewer than `minimum` videos is left out. basis_of(members) adds ", day 7" to the n; members
    with likes data add ", likes/100 x" (their median, at the entry's age, day 3 without one; never in the medians).
    Also returns {"<group> <value>": median}."""
    lines, medians = [], {}
    for group in GROUPS:
        found = {}
        for entry in entries:
            value = group_values(entry[0], slots, moments).get(group)
            if value is not None:
                found.setdefault(value, []).append(entry)
        for value, members in sorted(found.items(), key=lambda kv: -len(kv[1])):
            if len(members) < minimum:
                continue
            median = statistics.median(m[1] for m in members)
            key = f"{group} {value}"
            medians[key] = median
            line = f"{key}: median {median:.2f} (n={len(members)}{basis_of(members) if basis_of else ''})"
            liked = [x for x in (_likes(m[0], m[2] if len(m) > 2 else 3) for m in members) if x is not None]
            if liked:
                line += f", likes/100 {statistics.median(liked):.1f}"
            if previous and isinstance(previous.get(key), (int, float)):
                line += f", {round(median - previous[key], 2):+.2f} since last week"
            lines.append(line)
    return lines, medians


def daily_report(data_dir=None, notes_dir=None, now=time.time):
    """The daily learning, at most 40 lines: the videos that reached day 1, 3 or 7 since the last daily
    (state["daily"]; none: the last 7 days; missed days are not caught up one by one, this one covers them all),
    best and worst of the last 7 days by the day-3 score (a video without a day-3 score is listed, never ranked),
    group medians (day 3, posts of the last 28 days, n always shown) and a note when new retention data waits.
    Read-only: it never clears the retention flag (the weekly report does)."""
    import retention
    current = now()
    state = playbook.state(data_dir)
    since = _iso_ts(state["daily"]) if state.get("daily") else current - DAILY_DAYS * DAY
    videos = [v for v in scores.video_scores(data_dir, notes_dir, now) if v.get("posted_at")]
    lines = [f"Daily learning (day 3 ranks; since {datetime.fromtimestamp(since, tz=timezone.utc):%Y-%m-%d %H:%M} UTC)"]
    listed = []
    for v in videos:
        posted = _iso_ts(v["posted_at"])
        reached = [a for a in scores.AGES if since < posted + a * DAY <= current]
        if reached:
            listed.append((posted + reached[-1] * DAY, v, reached[-1]))
    listed.sort(key=lambda t: t[0])
    for _, v, age in listed[-LISTED:]:
        parts = " ".join(f"{p} {_fmt(x['ratio'][age])}" for p, x in v["platforms"].items())
        liked = _likes(v, age)
        line = f"{v['video']}  day {age}  score {_fmt(v['score'][age])}  {parts}".rstrip()
        lines.append(line + ("" if liked is None else f"  likes/100 {liked:.1f}"))
    if len(listed) > LISTED:
        lines.append(f"... and {len(listed) - LISTED} more that reached an age")
    if not listed:
        lines.append("no video reached day 1, 3 or 7 in this period")
    week = [v for v in videos if _iso_ts(v["posted_at"]) >= current - DAILY_DAYS * DAY and v["score"][3] is not None]
    week.sort(key=lambda v: -v["score"][3])
    if week:
        best = week[:3]
        lines.append("best (day 3): " + ", ".join(f"{v['video']} {_fmt(v['score'][3])}" for v in best))
        worst = [v for v in week[::-1][:3] if v not in best]
        if worst:
            lines.append("worst (day 3): " + ", ".join(f"{v['video']} {_fmt(v['score'][3])}" for v in worst))
    taste_lines = _taste_daily(data_dir, since, current)
    fresh = retention.new_since_report(None if data_dir is None else Path(data_dir) / "retention")
    tail = ([f"new retention data for {fresh} video(s): the weekly report reads it"] if fresh else [])
    window = [(v, v["score"][3]) for v in videos
              if v["score"][3] is not None and _iso_ts(v["posted_at"]) >= current - GROUP_DAYS * DAY]
    groups, _ = _group_lines(window, _slots(data_dir), moments=moment_types(data_dir))
    lines += taste_lines
    room = max(DAILY_LINES - len(lines) - len(tail) - 1, 0)
    if groups and room:
        lines.append(f"groups (day 3, last {GROUP_DAYS} days):")
        if len(groups) > room:
            lines += groups[:room - 1] + [f"... and {len(groups) - room + 1} more groups"]
        else:
            lines += groups
    return lines + tail


def _taste_daily(data_dir, since, current):
    """The picks of the daily window as report lines (taste.daily_lines), at most TASTE_DAILY_LINES: the newest
    picks, then the A-share line."""
    import taste
    lines = taste.daily_lines(since, current, None if data_dir is None else Path(data_dir) / "learning")
    picks, share = lines[:-1], lines[-1:]
    if len(picks) > TASTE_DAILY_LINES - 2:
        keep = TASTE_DAILY_LINES - 3
        picks = [f"... and {len(picks) - keep} earlier picks"] + picks[-keep:]
    return picks + share


def _week_entries(data_dir, notes_dir, now):
    """[(video, score, age)]: the day-7 score where the video has it, else its day-3 score."""
    out = []
    for v in scores.video_scores(data_dir, notes_dir, now):
        age = 7 if v["score"][7] is not None else 3
        if v["score"][age] is not None:
            out.append((v, v["score"][age], age))
    return out


def _basis(members):
    ages = {m[2] for m in members}
    return ", day " + ("7" if ages == {7} else "3" if ages == {3} else "3+7")


def week_groups(data_dir=None, notes_dir=None, now=time.time):
    """{"<group> <value>": median} over all videos (day 7 where present, else day 3): what `learning.py done week`
    stores in state["groups"] for next week's change."""
    return _group_lines(_week_entries(data_dir, notes_dir, now), _slots(data_dir), minimum=1,
                        moments=moment_types(data_dir))[1]


def week_report(data_dir=None, notes_dir=None, now=time.time):
    """The weekly learning: group medians over all videos (day 7 where present, else day 3, said per line) with
    the change since last week (state["groups"], read only: nothing is written here), then retention.report
    (marks the retention data as reported) and moments.summary."""
    import moments
    import retention
    previous = playbook.state(data_dir)["groups"]
    entries = _week_entries(data_dir, notes_dir, now)
    groups, _ = _group_lines(entries, _slots(data_dir), _basis, previous, moments=moment_types(data_dir))
    lines = ["Weekly learning (day 7 where a video has it, else day 3; a group needs 2 videos)"]
    lines += groups or ["no scored videos yet"]
    base = None if data_dir is None else Path(data_dir)
    import taste
    taste_lines = taste.week_lines(now(), None if base is None else base / "learning")
    if taste_lines:
        lines += ["", *taste_lines]
    lines += ["", *retention.report(None if base is None else base / "retention", notes_dir, now).split("\n")]
    summary = moments.summary(*(() if base is None else (base / "streams", base / "learning")))
    if summary:
        lines += ["", *(summary.rstrip("\n").split("\n") if isinstance(summary, str) else summary)]
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="The learning record of the stream moments.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("rebuild", help="rewrite the record of streams (--all: every stream with verdicts)")
    p.add_argument("vods", nargs="*", metavar="vod")
    p.add_argument("--all", action="store_true")
    sub.add_parser("table", help="every moment with what came of it, as JSONL in temp")
    sub.add_parser("daily", help="the daily learning report")
    sub.add_parser("week", help="the weekly learning report")
    p = sub.add_parser("done", help="mark a daily/weekly learning as done (week: checks the my-rule lines)")
    p.add_argument("kind", choices=playbook.KINDS)
    p.add_argument("day", metavar="YYYY-MM-DD")
    args = ap.parse_args(argv)
    if args.cmd == "done":
        try:
            groups = week_groups() if args.kind == "week" else None
            playbook.mark_done(args.kind, args.day, groups=groups)
        except ValueError as exc:
            print(f"refused: {exc}")
            return 1
        extra = " (group medians saved)" if args.kind == "week" else ""
        print(f"{args.kind} learning marked done for {args.day}{extra}")
        return 0
    if args.cmd == "rebuild":
        if not args.vods and not args.all:
            ap.error("give VOD ids or --all")
        done = rebuild(None if args.all else args.vods)
        print(f"record written for {len(done)} stream(s): {', '.join(done) or '-'}")
        return 0
    if args.cmd == "week":
        playbook.save_snapshot()  # my-rule lines as they are now; `done week` checks the rewrite against them
    if args.cmd in ("daily", "week"):
        print("\n".join((daily_report if args.cmd == "daily" else week_report)()))
        return 0
    rows = table()
    path = temp_dir("learning") / "table.jsonl"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"{len(rows)} rows: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
