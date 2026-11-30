"""taste: the user's picks between version A and B of a clip (data/learning/taste.jsonl) and the reports on them.

A pick is recorded only on Pick / Pick + feedback. The reports only show; the user decides the rules."""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import learning
import variants

FILE = "taste.jsonl"


def _path(learn_dir):
    return Path(learning.DIR if learn_dir is None else learn_dir) / FILE


def _latest(versions, variant, rnd):
    found = [v for v in versions if v.get("variant") == variant and v.get("pair") == rnd]
    return max(found, key=lambda v: v.get("v", 0)) if found else None


def make_pick(item, chosen_v, differs, why, video, ids):
    """The pick record for chosen_v (the latest A or B of the latest round); ValueError when it is neither."""
    versions = item.get("versions") or []
    rnd = item.get("pair_round")
    a, b = _latest(versions, "a", rnd), _latest(versions, "b", rnd)
    if a is None or b is None:
        raise ValueError(f"round {rnd} has no complete A and B pair")
    if chosen_v == a.get("v"):
        chosen = "a"
    elif chosen_v == b.get("v"):
        chosen = "b"
    else:
        raise ValueError(f"v{chosen_v} is not the latest A or B of round {rnd}")
    ids = ids or {}
    differs = differs or {}
    return {"video": video, "stream": ids.get("stream"), "candidate": ids.get("candidate"), "game": ids.get("game"),
            "moment": ids.get("moment"), "round": rnd, "chosen": chosen, "chosen_v": chosen_v,
            "differs": list(differs.get("differs") or []), "also": list(differs.get("also") or []),
            "a": a.get("summary") or {}, "b": b.get("summary") or {}, "why": why or "", "at": time.time()}


def append(record, learn_dir=None):
    path = _path(learn_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def load(learn_dir=None):
    path = _path(learn_dir)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _at(row):
    try:
        return float(row.get("at"))
    except (TypeError, ValueError):
        return 0.0


def _note(row, side):
    return str((row.get(side) or {}).get("note") or "")


def _why(row):
    return f"  why: {row['why']}" if row.get("why") else ""


def daily_lines(since_ts, now_ts, learn_dir=None):
    picks = [r for r in load(learn_dir) if _at(r) > since_ts and _at(r) <= now_ts]
    if not picks:
        return []
    lines = []
    for r in sorted(picks, key=_at):
        side = "b" if r.get("chosen") == "b" else "a"
        cats = ", ".join(r.get("differs") or [])
        note = _note(r, side)
        lines.append(f'{r.get("video")}  picked {side.upper()}' + (f" ({cats})" if cats else "")
                     + (f': "{note}"' if note else "") + _why(r))
    week = [r for r in load(learn_dir) if now_ts - 7 * 86400 < _at(r) <= now_ts]
    lines.append(f"A picked: {sum(1 for r in week if r.get('chosen') == 'a')} of {len(week)} in the last 7 days")
    return lines


def _monday(ts):
    d = datetime.fromtimestamp(ts, timezone.utc).date()
    return (d - timedelta(days=d.weekday())).isoformat()


LIST_DAYS = 28   # week_lines lists individual picks of the last 4 weeks only


def week_lines(now_ts, learn_dir=None):
    picks = sorted((r for r in load(learn_dir) if _at(r) <= now_ts), key=_at)
    if not picks:
        return []
    lines = ["Taste (your picks; you decide the rules)"]
    patterns = []
    for cat in variants.CATEGORIES:
        rows = [r for r in picks if cat in (r.get("differs") or [])]
        if not rows:
            continue
        na = sum(1 for r in rows if r.get("chosen") == "a")
        lines.append(f"{cat}: {len(rows)} picks, A {na} / B {len(rows) - na}")
        for r in (r for r in rows if _at(r) > now_ts - LIST_DAYS * 86400):   # the counts span every pick
            win, lose = ("A", "B") if r.get("chosen") == "a" else ("B", "A")
            lines.append(f"  {win} over {lose}: {_note(r, win.lower())} | over: {_note(r, lose.lower())}{_why(r)}")
        if len(rows) >= 3:
            patterns.append(cat)
    weeks = {}
    for r in picks:
        w = weeks.setdefault(_monday(_at(r)), [0, 0])
        w[0] += r.get("chosen") == "a"
        w[1] += 1
    lines.append("A share per week: " + ", ".join(f"{k} {a}/{n}" for k, (a, n) in sorted(weeks.items())))
    lines.append("patterns with 3+ picks: " + (", ".join(patterns) if patterns else "none"))
    return lines
