"""pov: a friend's view of my clip. The real moment of a Twitch clip, the friend's VOD that covers it, the
downloaded window and its sync (prepare, called by render's dry run)."""
import json
import os
import re
import subprocess
import time
from pathlib import Path

from common import probe, resolve, temp_dir
from platforms import twitch
from platforms.base import PlatformError, http_json
from povsync import SYNC_SURE
from speakers import ME

PAD = 10  # seconds of margin around the clip in the friend's VOD
PAD_APPROX = 60  # the margin when my clip's moment is estimated from its creation time: Twitch gave no VOD
                 # offset for any of my clips (seen 2026-11-24), and the estimate can be off by more than PAD
_DEFAULT = object()


class PovError(Exception):
    pass


_SLUG = r"[A-Za-z0-9_-]+"
_LINKS = (
    re.compile(rf"(?:https?://)?clips\.twitch\.tv/({_SLUG})/?(?:[?#].*)?"),
    re.compile(rf"(?:https?://)?(?:www\.|m\.)?twitch\.tv/[^/?#]+/clip/({_SLUG})/?(?:[?#].*)?"),
    re.compile(rf"({_SLUG})"),
)


def clip_id_from(text):
    """The clip slug from a clip link or a bare slug; anything else is a ValueError."""
    text = (text or "").strip()
    for pattern in _LINKS:
        m = pattern.fullmatch(text)
        if m:
            return m.group(1)
    raise ValueError(f"Not a Twitch clip link: {text!r}")


def _on_tokens():
    import vod
    return vod._on_tokens


def vod_time(text):
    """Seconds from a number or "h:mm:ss" / "m:ss"; ValueError otherwise."""
    if isinstance(text, (int, float)) and not isinstance(text, bool) and text == text and text >= 0:
        return float(text)
    if isinstance(text, str) and re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?", text.strip()):
        total = 0.0
        for part in text.strip().split(":"):
            total = total * 60 + float(part)
        return total
    raise ValueError(text)


def moment(creds, clip_id, http=http_json, now=time.time, on_tokens=_DEFAULT, given=None):
    """{clip, t (epoch s of the clip's first frame), duration, approx}. approx when Twitch has no vod_offset
    or VOD yet (a fresh clip): t is then the clip's creation time minus its length. `given` ({"vod", "at"},
    the plan's "clip_vod") is used instead of the estimate: a clip made from a VOD afterwards has no VOD on
    Twitch and was created long after the moment (seen 2026-11-25)."""
    if on_tokens is _DEFAULT:
        on_tokens = _on_tokens()
    c = twitch.clip(creds, clip_id, http, now, on_tokens)
    if not c:
        raise PovError(f"Twitch clip {clip_id} not found")
    if c["vod_offset"] is not None and c["video_id"]:
        v = twitch.video(creds, c["video_id"], http, now, on_tokens)
        if v:
            return {"clip": c["id"], "t": twitch._ts(v["created_at"]) + c["vod_offset"],
                    "duration": c["duration"], "approx": False}
    if given:
        v = twitch.video(creds, str(given["vod"]), http, now, on_tokens)
        if not v:
            raise PovError(f"clip_vod: VOD {given['vod']} not found")
        return {"clip": c["id"], "t": twitch._ts(v["created_at"]) + vod_time(given["at"]),
                "duration": c["duration"], "approx": False}
    return {"clip": c["id"], "t": twitch._ts(c["created_at"]) - c["duration"],
            "duration": c["duration"], "approx": True}


def find_vod(vods, t):
    """(the VOD that was running at epoch t, seconds into it) or None."""
    for v in vods:
        start = twitch._ts(v["created_at"])
        if start <= t <= start + v["duration"]:
            return v, t - start
    return None


def window(offset, clip_duration, vod_duration, pad=PAD):
    """The part of the friend's VOD to download, clamped to the VOD: (start, end) in seconds."""
    return max(0, offset - pad), min(vod_duration, offset + clip_duration + pad)


def paths(clip, friend, folder=None):
    """(the friend's downloaded window, its sync cache) for my clip: temp/pov/<clip>-<friend>.mp4 / .json."""
    folder = Path(folder) if folder else temp_dir("pov")
    stem = f"{clip}-{friend.lower()}"
    return folder / f"{stem}.mp4", folder / f"{stem}.json"


def fetch_window(vod_id, a, b, dest, run=subprocess.run):
    """Download a-b (s) of a VOD to `dest`; an existing `dest` is reused. The download goes to tmp/ first and
    moves only when complete, so a killed download never leaves a `dest`. Raises VodGone / DownloadError."""
    import fetch
    dest = Path(dest)
    if dest.is_file():
        return dest
    tmp = dest.parent / "tmp" / dest.name
    tmp.parent.mkdir(parents=True, exist_ok=True)
    fetch.download_section(vod_id, a, b, fetch.section_command(vod_id, a, b, tmp), tmp, run)
    os.replace(tmp, dest)
    return dest


# ---------------------------------------------------------------- putting it together (render's dry run)

def measure(clip_path, pov_path, my_lines, their_lines, expected, pad=PAD):
    """Sync my clip against the friend's downloaded window, searched within expected +- pad (see povsync.sync)."""
    import povsync
    mine = povsync.envelope(povsync.load_band(clip_path))
    theirs = povsync.envelope(povsync.load_band(pov_path))
    return povsync.sync(mine, theirs, my_lines, their_lines, expected, pad=pad)


def _keys():
    import vod
    return vod._twitch_keys()


def _uses(idx):
    nums = ", ".join(str(i + 1) for i in idx)
    return f"; segment {nums} uses my footage" if len(idx) == 1 else f"; segments {nums} use my footage"


def _hms(s):
    s = int(round(s))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def _utc(t):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t))


def pov_line(login, f):
    """The cut-plan line for one friend's POV."""
    head = f"POV   {login}  VOD {f['vod']} at {_hms(f['at'])}  offset {f['offset']:.2f} s"
    if f.get("manual"):
        text = f"{head}  manual"
    else:
        lags = [f"{key} {f['lags'][key]:.2f}" for key in ("me", "them") if (f.get("lags") or {}).get(key) is not None]
        text = f"{head}  confidence {f['confidence']:.1f}  {f['method']}" + (f" ({', '.join(lags)})" if lags else "")
    return text + (" (approximate moment)" if f.get("approx") else "")


def _lookup(friend, clip, keys, moment_of, http, run, mp4, now, on_tokens):
    """Find the friend's VOD at my clip's moment and download the window: {vod, at, path, window, approx}.
    Raises PovError with the cut-plan warning."""
    import vod as vodlib
    creds = keys()
    if not creds:
        raise PovError("POV needs the Twitch keys (dashboard settings, Twitch)")
    m = moment_of(creds)
    try:
        vods = twitch.latest_vods({**creds, "login": friend}, http, now, on_tokens, first=100)
    except PlatformError as e:
        if "not found" in str(e):
            raise PovError(f"POV {friend}: channel not found") from e
        raise PovError(f"POV {friend}: Twitch: {e}") from e
    hit = find_vod(vods, m["t"])
    if not hit:
        raise PovError(f"POV {friend}: no VOD at {_utc(m['t'])} (not streaming, deleted or not stored)")
    vod, at = hit
    pad = PAD_APPROX if m["approx"] else PAD
    a, b = window(at, m["duration"], vod["duration"], pad)
    try:
        fetch_window(vod["id"], a, b, mp4, run=run)
    except vodlib.VodGone as e:
        raise PovError(f"POV {friend}: VOD {vod['id']} is gone or sub-only") from e
    except vodlib.DownloadError as e:
        raise PovError(f"POV {friend}: download failed: {e}") from e
    return {"vod": vod["id"], "at": at, "path": str(mp4), "window": [a, b], "approx": m["approx"],
            "pad": pad}


SYNC_KEYS = ("offset", "confidence", "method", "lags", "sure")


def _measure_friend(friend, clip, src, found, keys, moment_of, http, run, measure, folder, now, on_tokens,
                    manual=None):
    """The friend's sync data {vod, at, path, window, approx, offset, confidence, method, lags, sure}.

    The cache next to the download keeps the lookup and the last measurement with what it was measured on (my
    source file and the speaker lines): a new source or new lines (a voice enrolled) measure again on the
    download that is already there. With a `manual` offset nothing is measured. Raises PovError with the cut-plan
    warning."""
    mp4, js = paths(clip, friend, folder)
    cache = {}
    if mp4.is_file() and js.is_file():
        try:
            cache = json.loads(js.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}   # a broken cache is looked up again
    base = {k: cache[k] for k in ("vod", "at", "path", "window", "approx", "pad") if k in cache}
    if len(base) < 6:
        base = _lookup(friend, clip, keys, moment_of, http, run, mp4, now, on_tokens)
        cache = dict(base)
        js.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    lines = (found or {}).get(src) or []
    mine = [(ln["start"], ln["end"]) for ln in lines if (ln.get("speaker") or "").lower() == ME]
    theirs = [(ln["start"], ln["end"]) for ln in lines if (ln.get("speaker") or "").lower() == friend]
    on = {"src": src, "mine": [list(p) for p in mine], "theirs": [list(p) for p in theirs]}
    sync = cache.get("sync") or {}
    if sync.get("on") == on and all(k in sync for k in SYNC_KEYS):
        return {**base, **{k: sync[k] for k in SYNC_KEYS}}
    if manual is not None:
        return {**base, "offset": manual, "confidence": None, "method": "manual",
                "lags": {"me": None, "them": None}, "sure": True}
    try:
        got = measure(resolve(src), mp4, mine, theirs, base["at"] - base["window"][0], pad=base["pad"])
    except (Exception, SystemExit) as e:
        raise PovError(f"POV {friend}: sync failed: {e}") from e
    result = {k: got[k] for k in SYNC_KEYS}
    cache["sync"] = {"on": on, **result}
    js.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return {**base, **result}


def _echo(friend, i, seg, segs, lines, delay):
    """A cut into their sound replays the end of my line that their stream heard `delay` s late: a warning with
    the first start where it is quiet. No warning after a segment that already plays their sound."""
    prev = segs[i - 1] if i else None
    if delay <= 0 or (prev and str(prev.get("pov") or "").strip().lower() == friend and prev.get("audio") == "pov"
                      and prev["src"] == seg["src"]):
        return []
    cut = seg["start"]
    late = [ln for ln in lines if (ln.get("speaker") or "").lower() == ME
            and ln["start"] < cut < ln["end"] + delay]
    if not late:
        return []
    ln = max(late, key=lambda x: x["end"])
    until = ln["end"] + delay
    return [f"POV {friend}: segment {i + 1} starts at {cut:.2f} while my line {ln['start']:.2f}-{ln['end']:.2f} is "
            f"still in their audio until {until:.2f}: start it at {until:.2f} or later, or it is heard twice"]


def prepare(plan, found=None, creds=None, http=http_json, run=subprocess.run, measure=measure, folder=None,
            probe=probe, now=time.time, on_tokens=_DEFAULT):
    """Find, download and sync the friends' POVs of a plan; call it after snapping (segment edges are final).

    {"friends": {login: {vod, at, path, offset, confidence, method, lags, sure, approx, manual, ...}},
     "segments": {i: {friend, path, offset, audio: "pov" | "mine"}}, "lines": [cut-plan lines], "warnings": [...]}
    `offset`: second 0 of my clip is at `offset` s in the downloaded file. A plan without "pov" costs nothing (no
    keys read, no Twitch call, no download). Every problem leaves those segments on my footage with a warning.
    """
    segs = plan.get("segments") or []
    out = {"friends": {}, "segments": {}, "lines": [], "warnings": []}
    for i, seg in enumerate(segs):
        if seg.get("audio") == "pov" and not seg.get("pov"):
            out["warnings"].append(f'POV: segment {i + 1} has "audio": "pov" without "pov": my audio is used')
    todo = [i for i, seg in enumerate(segs) if seg.get("pov")]
    if not todo:
        return out
    if on_tokens is _DEFAULT:
        on_tokens = _on_tokens()

    def fall_back(msg, idx):
        out["warnings"].append(msg + _uses(idx))

    try:
        clip = clip_id_from(plan.get("clip_url") or "")
    except ValueError:
        fall_back('POV needs "clip_url" (my Twitch clip link) at the top of the plan', todo)
        return out
    src = segs[todo[0]]["src"]
    by_friend = {}
    for i in todo:
        if segs[i]["src"] != src:
            fall_back(f"POV: segment {i + 1} is from another clip than clip_url's", [i])
        else:
            by_friend.setdefault(str(segs[i]["pov"]).strip().lower(), []).append(i)

    given = plan.get("clip_vod")
    if given is not None:
        try:
            if not (isinstance(given, dict) and str(given.get("vod") or "").strip().isdigit()):
                raise ValueError(given)
            given = {"vod": str(given["vod"]).strip(), "at": vod_time(given.get("at"))}
        except ValueError:
            fall_back('POV: "clip_vod" needs {"vod": "<id>", "at": <seconds or h:mm:ss>}, got '
                      f"{plan.get('clip_vod')!r}", todo)
            return out
    keys = (lambda: creds) if creds else _keys
    cached = {}

    def moment_of(c):   # one lookup of my clip for all friends
        if "m" not in cached:
            try:
                cached["m"] = moment(c, clip, http, now, on_tokens, given)
            except PovError as e:
                raise PovError(f"POV: {e}") from e
            except PlatformError as e:
                raise PovError(f"POV: Twitch: {e}") from e
        return cached["m"]

    manual = {}
    for k, v in (plan.get("pov_sync") or {}).items():
        login = str(k).strip().lower()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            manual[login] = float(v)
        else:
            out["warnings"].append(f'POV: "pov_sync" for {login} is not a number: {v!r}')
    for friend, idx in by_friend.items():
        try:
            data = _measure_friend(friend, clip, src, found, keys, moment_of, http, run, measure, folder, now,
                                   on_tokens, manual.get(friend))
        except PovError as e:
            fall_back(str(e), idx)
            continue
        f = {**data, "manual": friend in manual}
        if f["manual"]:
            f["offset"] = manual[friend]
        out["friends"][friend] = f
        out["lines"].append(pov_line(friend, f))
        if not f["manual"]:
            if not f["sure"]:
                lags = f.get("lags") or {}
                if f["confidence"] >= SYNC_SURE and lags.get("me") is not None and lags.get("them") is not None:
                    why = f"my and their lag are {abs(lags['me'] - lags['them']):.2f} s apart"
                else:
                    why = f"confidence {f['confidence']:.1f} < {SYNC_SURE}"
                out["warnings"].append(
                    f"POV {friend}: sync not sure ({why}, {f['method']}): "
                    f'check lips and voices in the preview, or set "pov_sync": {{"{friend}": {f["offset"]:.2f}}}')
            if f["method"].startswith("one voice"):
                out["warnings"].append(f"POV {friend}: synced on one voice only: may be off by the Discord delay "
                                       "(~0.1-0.3 s)")
        try:
            length = probe(f["path"])["duration"]
        except (Exception, SystemExit) as e:
            out["friends"].pop(friend)
            out["lines"].pop()
            fall_back(f"POV {friend}: cannot read the download: {e}", idx)
            continue
        lags = f.get("lags") or {}
        two = not f["manual"] and lags.get("me") is not None and lags.get("them") is not None
        for i in idx:
            seg = segs[i]
            theirs = seg.get("audio") == "pov"
            # their voice reaches my stream one Discord delay late: on their sound it must land where my
            # captions have it, so their sound syncs on their voice; the picture alone takes the middle
            off = lags["them"] if theirs and two else f["offset"]
            if seg["start"] + off >= 0 and seg["end"] + off <= length:
                out["segments"][i] = {"friend": friend, "path": f["path"], "offset": off,
                                      "audio": "pov" if theirs else "mine"}
                if theirs and two:
                    out["warnings"] += _echo(friend, i, seg, segs, (found or {}).get(src) or [],
                                             lags["me"] - lags["them"])
            else:
                fall_back(f"POV {friend}: segment {i + 1} ({seg['start']:.2f}-{seg['end']:.2f}) is outside the "
                          "downloaded part", [i])
    return out
