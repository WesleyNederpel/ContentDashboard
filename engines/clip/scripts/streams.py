"""Stream state (stream clipper): one synced JSON per Twitch VOD plus a settings file.

    data/streams/<vod>.json     status, warnings, candidates, curve (small; syncs between the PCs)
    data/streams/settings.json  processor PC, since, max span, candidate cap, model, signal weights

Large or regenerable files (audio, transcript, signal arrays) never go here: they live in
work_dir(vod) under %LOCALAPPDATA%.
"""
import copy
import datetime
import json
import os
import time

import common
from common import ROOT, temp_dir
from statsstore import _write_atomic

DIR = ROOT / "data" / "streams"
STATUSES = ("new", "downloading", "transcribing", "signals", "candidates", "moments", "picked",
            "fetching", "editing", "previews", "done")  # also "skipped: <why>", "failed: <why>"
PAST_PICKED = ("fetching", "editing", "previews", "done")   # the fetch has started: the picks are final
SETTINGS_FILE = "settings.json"
DEFAULTS = {"processor": "", "streamer": "", "since": "", "max_span": 300, "max_candidates": 40,
            "model": "large-v3-turbo", "weights": {"clips": 3.0, "chat": 1.5, "audio": 1.0, "words": 1.0}}


def new_state(video):
    """Fresh state from a Twitch video dict {id, title, created_at, duration, url}."""
    return {"vod": video["id"], "title": video["title"], "date": video["created_at"][:10],
            "created_at": video["created_at"], "duration": int(video["duration"]), "url": video["url"],
            "status": "new", "warnings": [], "candidates": [], "curve": []}


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load(vod, data_dir=DIR):
    return _read(data_dir / f"{vod}.json")


def save(state, data_dir=DIR):
    _write_atomic(data_dir / f"{state['vod']}.json", json.dumps(state, ensure_ascii=False, indent=1))


def set_status(state, status, data_dir=DIR, warning=None):
    state["status"] = status
    if warning and warning not in state.setdefault("warnings", []):
        state["warnings"].append(warning)
    save(state, data_dir)
    return state


def all_streams(data_dir=DIR):
    """Every saved stream, newest created_at first (settings.json and unreadable files are skipped)."""
    found = []
    for path in data_dir.glob("*.json"):
        if path.name == SETTINGS_FILE:
            continue
        state = _read(path)
        if state and "vod" in state:
            found.append(state)
    return sorted(found, key=lambda s: s.get("created_at", ""), reverse=True)


def _merge(out, values):
    """Merge only keys of DEFAULTS (and of DEFAULTS["weights"]) into `out`: an old key such as
    do_it_all_cap is ignored."""
    values = dict(values)
    weights = values.pop("weights", None)
    out.update({k: v for k, v in values.items() if k in DEFAULTS})
    if isinstance(weights, dict):
        out["weights"].update({k: v for k, v in weights.items() if k in DEFAULTS["weights"]})
    return out


def settings(data_dir=DIR):
    """Saved settings over the defaults (a missing or broken file gives the defaults)."""
    saved = _read(data_dir / SETTINGS_FILE)
    return _merge(copy.deepcopy(DEFAULTS), saved if isinstance(saved, dict) else {})


def _utc_iso(ts):
    """Seconds since the epoch -> '2026-11-03T19:02:11Z', the format of Twitch's created_at (so strings compare)."""
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_settings(values, data_dir=DIR, now=time.time):
    """Merge `values` into the saved settings (weights key by key) and return the result.

    When `processor` changes to this PC, `since` becomes the current UTC time (unless `values` gives one):
    only VODs created from then on start automatically, so turning it on never processes the backlog."""
    merged = settings(data_dir)
    before = (merged["processor"] or "").strip().upper()
    _merge(merged, values)
    after = (merged["processor"] or "").strip().upper()
    if after and after == this_pc() and after != before and "since" not in values:
        merged["since"] = _utc_iso(now())
    _write_atomic(data_dir / SETTINGS_FILE, json.dumps(merged, ensure_ascii=False, indent=1))
    return merged


def this_pc():
    return os.environ.get("COMPUTERNAME", "").upper()


def is_processor(data_dir=DIR):
    """True when this PC is the one named in settings (case-insensitive; an unset name matches nobody)."""
    name = (settings(data_dir)["processor"] or "").strip().upper()
    return bool(name) and name == this_pc() and common.production_allowed()[0]


def work_dir(vod):
    return temp_dir("streams", vod)


def variant_tag(version):
    """'A ' / 'B ' before a version's file when it is one of an A/B pair, else ''."""
    return f"{version['variant'].upper()} " if version.get("variant") in ("a", "b") else ""


def variant_pick(item):
    """'picked B (hook, zooms)' of a clip / inbox entry that has an A/B pick, else ''."""
    pick = item.get("pick")
    if not isinstance(pick, dict) or pick.get("chosen") not in ("a", "b"):
        return ""
    cats = ", ".join(str(c) for c in pick.get("differs") or [])
    return f"picked {pick['chosen'].upper()}" + (f" ({cats})" if cats else "")


def variants_tag(feedback):
    """' [variant b]' / ' [variant a, b]' after a retry feedback that names the variants to make again, else ''."""
    names = [str(v) for v in feedback.get("variants") or [] if v in ("a", "b")]
    return f" [variant {', '.join(names)}]" if names else ""
