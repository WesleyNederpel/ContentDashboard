"""playbook: the small state file of the playbook and the daily learning (design: notes/playbook-design.md).

    state(data_dir)   {"daily": iso|None, "week": iso|None, "groups": {"<group> <value>": median}} from
                      data/learning/state.json; a missing or broken file reads as the defaults
    my_rules(text)    every line with "(my rule," (stripped)
    save_snapshot()   the my-rule lines of the note -> data/learning/my-rules.json (`learning.py week` does this)
    check_my_rules()  saved my-rule lines that are missing, changed or fewer times in the note (position does not
                      matter); an unreadable snapshot is a problem (fails closed)
    mark_done()       a finished daily / week; `week` is refused while check_my_rules finds a problem

`daily` / `week` are when the last daily / weekly learning was done, `groups` the group medians of the last week
(for the change since last week in `learning.py week`).
"""
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import statsstore
from common import ROOT

NOTE = ROOT / "notes" / "playbook.md"
STATE = statsstore.DATA / "learning" / "state.json"
FILE = "state.json"
SNAPSHOT = "my-rules.json"
MARK = "(my rule,"
KINDS = ("daily", "week")


def state_path(data_dir=None):
    return (Path(data_dir) if data_dir is not None else statsstore.DATA) / "learning" / FILE


def state(data_dir=None):
    out = {"daily": None, "week": None, "groups": {}}
    try:
        found = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if isinstance(found, dict):
        out.update(found)
    if not isinstance(out.get("groups"), dict):
        out["groups"] = {}
    return out


def _snapshot_path(data_dir=None):
    return state_path(data_dir).with_name(SNAPSHOT)


def my_rules(text):
    return [line.strip() for line in text.splitlines() if MARK in line]


def _note_rules(note=None):
    try:
        return my_rules(Path(note if note is not None else NOTE).read_text(encoding="utf-8"))
    except OSError:
        return []


def save_snapshot(data_dir=None, note=None):
    statsstore._write_atomic(_snapshot_path(data_dir),
                             json.dumps(_note_rules(note), ensure_ascii=False, indent=1))


def check_my_rules(data_dir=None, note=None):
    """Saved my-rule lines that are not (unchanged) in the note now; new lines are fine; no snapshot: nothing."""
    path = _snapshot_path(data_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [f"{SNAPSHOT} unreadable: {exc}"]
    try:
        saved = json.loads(raw)
    except ValueError as exc:
        return [f"{SNAPSHOT} unreadable: {exc}"]
    if not isinstance(saved, list) or not all(isinstance(line, str) for line in saved):
        return [f"{SNAPSHOT} unreadable: not a list of strings"]
    left = Counter(_note_rules(note))
    missing = []
    for line in saved:
        if left[line] > 0:
            left[line] -= 1
        else:
            missing.append(line)
    return missing


def mark_done(kind, day, data_dir=None, note=None, groups=None):
    """Record a finished daily/week. `week`: refused (ValueError naming the first problem line) when a my-rule line
    was changed or removed; otherwise it also saves `groups` (this week's medians, when given). The snapshot is taken
    by `learning.py week`, not here: a line added meanwhile joins it next week."""
    if kind not in KINDS:
        raise ValueError(f"kind must be daily or week, not {kind!r}")
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError(f"date must be YYYY-MM-DD, not {day!r}")
    datetime.strptime(day, "%Y-%m-%d")
    if kind == "week":
        problems = check_my_rules(data_dir, note)
        if problems:
            raise ValueError(f"my rule line missing or changed: {problems[0]}")
    current = state(data_dir)
    current[kind] = day
    if kind == "week":
        if groups is not None:
            current["groups"] = groups
    statsstore._write_atomic(state_path(data_dir), json.dumps(current, ensure_ascii=False, indent=1))
