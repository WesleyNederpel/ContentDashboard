"""The dashboard's video list, read from the log notes in notes/clips/ (the notes stay the only source).

    list_videos() -> one dict per note: frontmatter + the plan of its latest render + edit features
"""
import json
import re
from pathlib import Path

from common import CLIP_NOTES, ROOT

TYPES = {"clip-log": "clip"}  # note type -> video type
PLAN_BLOCK = re.compile(r"^### Plan\s*\n+```json\n(.*?)\n```", re.S | re.M)
RENDER_DURATION = re.compile(r"^- Duration (\d+(?:\.\d+)?)s", re.M)


def _value(raw):
    raw = raw.strip()
    if raw[:1] in '["{':
        try:
            return json.loads(raw)
        except ValueError:
            return raw.strip('"')
    try:
        return float(raw) if re.fullmatch(r"-?\d+(\.\d+)?", raw) else raw
    except ValueError:
        return raw


def _id_text(value):
    """An id from the frontmatter as text: `_value` reads a bare number as a float (2000000001.0 -> "2000000001")."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    meta = {}
    for line in (m.group(1).splitlines() if m else []):
        key, sep, raw = line.partition(":")
        if sep and key.strip() and not key.startswith(" "):
            meta[key.strip()] = _value(raw)
    return meta


def read_text(path):
    """-> (text with \\n line ends, warning or None). Raises OSError only."""
    raw = Path(path).read_bytes()
    try:
        text, warning = raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:  # saved by another editor; one bad note must not break the video list
        text = raw.decode("cp1252", errors="replace")
        warning = "note is not UTF-8 (read as Windows-1252); save it as UTF-8"
    return text.replace("\r\n", "\n"), warning


def parse_note(path):
    """Frontmatter + the JSON of the last '### Plan' block. Never raises: problems go in 'warning'."""
    path = Path(path)
    v = {"name": path.stem, "type": "clip", "date": "", "status": "review", "hook": "", "duration": None,
         "output": "", "sources": [], "stream": "", "candidate": "", "plan": None, "post": None, "warning": None}
    try:
        text, warning = read_text(path)
    except OSError as e:
        v["warning"] = f"note unreadable: {e}"
        return v
    warnings = [warning] if warning else []
    meta = _frontmatter(text)
    for key in ("date", "status", "hook", "output"):
        if key in meta:
            v[key] = str(meta[key])
    for key in ("stream", "candidate"):   # videos made from a stream moment (Part C/D)
        if key in meta:
            v[key] = _id_text(meta[key])
    v["type"] = TYPES.get(str(meta.get("type", "clip")), str(meta.get("type", "clip")))
    v["duration"] = meta["duration"] if isinstance(meta.get("duration"), float) else None
    rendered = RENDER_DURATION.findall(text)  # re-renders append a section; the frontmatter keeps the first
    if rendered:
        v["duration"] = float(rendered[-1])
    if meta.get("post_caption"):   # a post for the queue without a plan (older notes): caption, title, game
        v["post"] = {"caption": str(meta["post_caption"]), "title": str(meta.get("post_title", "")),
                     "game": str(meta.get("game", ""))}
    v["sources"] = meta["sources"] if isinstance(meta.get("sources"), list) else []
    blocks = PLAN_BLOCK.findall(text)
    if blocks:
        try:
            plan = json.loads(blocks[-1])
        except ValueError as e:
            warnings.append(f"plan JSON broken: {e}")
        else:
            if isinstance(plan, dict):
                v["plan"] = plan
            else:
                warnings.append("plan is not a JSON object")
    else:
        warnings.append("no plan in this note")
    v["warning"] = "; ".join(warnings) or None
    return v


def note_post(note):
    """The post block for the queue: the plan's, else the frontmatter one (older notes); None without one."""
    return (note.get("plan") or {}).get("post") or note.get("post")


def _list(x):
    return x if isinstance(x, list) else []


def segments(plan):
    """The plan's segments that are objects (a hand-edited plan may hold anything)."""
    return [s for s in _list(plan.get("segments")) if isinstance(s, dict)] if isinstance(plan, dict) else []


def video_features(plan):
    """Edit choices to compare against views; None without a plan."""
    if not isinstance(plan, dict):
        return None
    segs = segments(plan)
    return {
        "type": plan.get("type", "clip"),
        "segments": len(segs),
        "hook": plan.get("hook", ""),
        "hook_color": plan.get("hook_color", ""),
        "sfx": len(_list(plan.get("sfx"))) + sum(len(_list(s.get("sfx"))) for s in segs),
        "zooms": sum(len(_list(s.get("zoom"))) for s in segs),
        "tease": bool(segs and segs[0].get("tease")),
        "flashback": any(s.get("tease") for s in segs[1:]),
        "outro": plan.get("outro") is not False,
    }


def list_videos(notes_dir=CLIP_NOTES):
    videos = []
    for path in Path(notes_dir).glob("*.md"):
        v = parse_note(path)
        v["features"] = video_features(v["plan"])
        v["output_exists"] = bool(v["output"]) and (ROOT / v["output"]).exists()
        videos.append(v)
    return sorted(videos, key=lambda v: (v["date"], v["name"]), reverse=True)
