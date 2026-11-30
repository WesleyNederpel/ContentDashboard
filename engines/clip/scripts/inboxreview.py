"""Inbox review: previews of inbox clips and announcements waiting for Approve / Feedback / Reject.

    data/inbox-review/<plan stem>.json   one entry per file (small; syncs between the PCs)

One file per entry, so the two PCs' dashboards never rewrite each other's entries (OneDrive syncs whole files).

Entry: {"plan": "<p>.json", "files": [...], "folder"?: "inbox/<name>" (announcements only),
        "state": "rendering" | "preview" | "feedback" | "done" | "rejected" | "preview failed: <why>",
        "versions": [{"v", "file", "plan", "pc", "at"}], "feedback": [{"version", "text", "at"}],
        "output", "approved", "reject_reason"}
Stream clips keep their previews in data/streams/<vod>.json instead.
"""
import json
from pathlib import Path

from common import ROOT
from statsstore import _write_atomic

DIR = ROOT / "data" / "inbox-review"


def _path(name, folder):
    """<folder>/<name>.json; ValueError unless name is one plain file name (no path, no leading dot)."""
    if not isinstance(name, str) or not name or name.startswith(".") or "/" in name or "\\" in name:
        raise ValueError(f"{name!r} is not an inbox-review entry name")
    p = Path(folder) / f"{name}.json"
    if p.parent != Path(folder):
        raise ValueError(f"{name!r} is not an inbox-review entry name")
    return p


def _read(path):
    try:
        e = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return e if isinstance(e, dict) else None


def load(folder=DIR):
    """Every entry by plan stem; {} when the folder is missing. Broken files and ones not holding an object are
    skipped (a half-synced file shows up on the next load)."""
    try:
        files = sorted(p for p in Path(folder).glob("*.json") if p.is_file())
    except OSError:
        return {}
    entries = ((p.stem, _read(p)) for p in files if not p.name.startswith("."))
    return {name: e for name, e in entries if e is not None}


def get(name, folder=DIR):
    """One entry, or None (missing, broken, or a name that is not one file in the folder)."""
    try:
        return _read(_path(name, folder))
    except ValueError:
        return None


def put(name, entry, folder=DIR):
    """Write one entry (atomic: a reader never sees half a file); the other entries' files are not touched."""
    _write_atomic(_path(name, folder), json.dumps(entry, ensure_ascii=False, indent=1))
