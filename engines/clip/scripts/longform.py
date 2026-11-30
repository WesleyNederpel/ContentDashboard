"""Long (16:9) YouTube videos from VOD stretches: plan checks, source downloads, timeline, words, chapters.

    python scripts/longform.py check "<plan>"   # problems + size of the sources still missing
    python scripts/longform.py fetch "<plan>"   # download the missing sources (allowed from a Claude session)

A long plan ("type": "long", design notes/long-form-design.md, format "Long videos" in notes/pipeline.md) names its
"sources" (VOD stretches, VOD seconds) and its "segments" in VOD time. Sources live outside OneDrive and outside
%LOCALAPPDATA% (which the Claude app keeps to itself): <LONG_ROOT>/<name>/src/<vod>-<int(start)>.mp4.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

LONG_ROOT = Path.home() / "Videos" / "ClipEditor" / "long"
FINAL_DIR = Path.home() / "OneDrive" / "ClipEditor Long"
MB_PER_MIN = 57          # 1080p Twitch source, measured on the GTA VI compilations (2026-11-22)
CARD_DUR = (1.5, 2.5)
CARD_DEFAULT = 2.0


class LongError(Exception):
    pass


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def is_card(seg):
    return isinstance(seg, dict) and "card" in seg


def validate(plan):
    """Problems with a long plan, one sentence each ([] = fine)."""
    problems = []
    if plan.get("type") != "long":
        problems.append('"type" must be "long"')
    if not str(plan.get("name") or "").strip():
        problems.append('"name" is missing')
    sources = plan.get("sources")
    good = []
    if not isinstance(sources, list) or not sources:
        problems.append('"sources" must be a list of {"vod", "start", "end"}')
        sources = []
    for i, s in enumerate(sources, 1):
        if not (isinstance(s, dict) and str(s.get("vod") or "").isdigit() and _num(s.get("start"))
                and _num(s.get("end")) and 0 <= s["start"] < s["end"]):
            problems.append(f"source {i} needs a vod (digits) and 0 <= start < end")
            continue
        good.append((i, str(s["vod"]), float(s["start"]), float(s["end"])))
    for a in good:
        for b in good:
            if a[0] < b[0] and a[1] == b[1] and a[2] < b[3] and b[2] < a[3]:
                problems.append(f"sources {a[0]} and {b[0]} overlap (both VOD {a[1]}): merge them")
    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        problems.append('"segments" is empty')
        segments = []
    for i, seg in enumerate(segments, 1):
        if is_card(seg):
            d = seg.get("dur", CARD_DEFAULT)
            if not _num(d) or not CARD_DUR[0] <= d <= CARD_DUR[1]:
                problems.append(f"segment {i} (card): dur must be {CARD_DUR[0]}-{CARD_DUR[1]} s")
            continue
        if not isinstance(seg, dict) or not str(seg.get("vod") or "").isdigit():
            problems.append(f"segment {i} has no vod")
            continue
        if not (_num(seg.get("start")) and _num(seg.get("end")) and seg["start"] < seg["end"]):
            problems.append(f"segment {i} needs start < end (VOD seconds)")
            continue
        if source_of(plan, seg) is None:
            problems.append(f"segment {i} (VOD {seg['vod']} {seg['start']}-{seg['end']}) is not inside one source "
                            f"of that VOD")
    if segments and all(is_card(s) for s in segments):
        problems.append("the plan has only cards")
    return problems


def source_of(plan, seg):
    """The source that holds the whole segment, or None."""
    for s in plan.get("sources") or []:
        if (isinstance(s, dict) and str(s.get("vod")) == str(seg.get("vod")) and _num(s.get("start"))
                and _num(s.get("end")) and s["start"] <= seg["start"] and seg["end"] <= s["end"]):
            return s
    return None


def video_dir(plan, long_root):
    return Path(long_root) / str(plan["name"])


def source_file(plan, src, long_root):
    return video_dir(plan, long_root) / "src" / f"{src['vod']}-{int(src['start'])}.mp4"


def missing(plan, long_root):
    """Sources not downloaded yet, or whose file is shorter than the stretch (a stretch widened at its end keeps
    its file name, so the name alone can't tell). A file that can't be probed counts as present."""
    import fetch as fetchlib   # its probe and SHORT_BY tolerance
    todo = []
    for s in plan.get("sources") or []:
        f = source_file(plan, s, long_root)
        if not f.is_file():
            todo.append(s)
            continue
        try:
            dur = float(fetchlib.probe(f)["duration"])
        except Exception:
            continue
        if dur < float(s["end"]) - float(s["start"]) - fetchlib.SHORT_BY:
            todo.append(s)
    return todo


def size_mb(sources):
    return sum((float(s["end"]) - float(s["start"])) / 60 for s in sources) * MB_PER_MIN


def load(plan_path):
    try:
        return json.loads(Path(plan_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise LongError(f"cannot read the plan {plan_path}: {e}") from e


def fetch(plan_path, long_root, run=subprocess.run, disk_usage=shutil.disk_usage):
    """Download every source the plan names that isn't there yet. Files in src/ the plan no longer names are removed
    first (a changed stretch); refused when the drive has less than 2x the missing sources' estimated size free."""
    import fetch as fetchlib   # its section command and whole-file check
    plan = load(plan_path)
    problems = validate(plan)
    if problems:
        raise LongError("the plan has problems:\n  " + "\n  ".join(problems))
    src_dir = video_dir(plan, long_root) / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    named = {source_file(plan, s, long_root).name for s in plan["sources"]}
    for f in src_dir.glob("*.mp4"):
        if f.name not in named:
            f.unlink()
    todo = missing(plan, long_root)
    need = 2 * size_mb(todo) / 1024
    free = disk_usage(src_dir).free / 1024 ** 3
    if todo and free < need:
        raise LongError(f"not enough disk space: the sources need {need:.1f} GB free (2x their size), "
                        f"the drive has {free:.1f} GB")
    part = src_dir / ".part"
    part.mkdir(exist_ok=True)
    got = []
    for s in todo:
        dest = source_file(plan, s, long_root)
        tmp = part / dest.name
        a, b = float(s["start"]), float(s["end"])
        print(f"Downloading VOD {s['vod']} {a:.0f}-{b:.0f} s -> {dest.name}", flush=True)
        try:
            fetchlib.download_section(s["vod"], a, b, fetchlib.section_command(s["vod"], a, b, tmp), tmp, run)
        except Exception as e:   # VodGone / DownloadError: say which source
            raise LongError(f"source VOD {s['vod']} {a:.0f}-{b:.0f}: {e}") from e
        os.replace(tmp, dest)
        got.append(dest)
    shutil.rmtree(part, ignore_errors=True)
    return got


FPS = 30


def timeline(plan, long_root, probe=None):
    """One item per segment, like render.build_timeline's, with FILE times (file time = VOD time - base).

    Items: i, src, path, info, seg, start, end, offset, dur, vod, base, card. A card shows the next segment's
    first frame (path/start of that segment, dur = the card's dur); a card at the end uses the previous segment's
    last frame. A source not downloaded yet gets info {"missing": True, "duration": <stretch length>}.
    Returns (items, total output seconds without the end screen)."""
    if probe is None:
        import common
        probe = common.probe
    infos = {}

    def info_of(path, src):
        if path not in infos:
            infos[path] = (probe(path) if path.is_file()
                           else {"missing": True, "duration": float(src["end"]) - float(src["start"]),
                                 "width": 1920, "height": 1080, "fps": 60.0, "has_audio": True})
        return infos[path]

    items = []
    for i, seg in enumerate(plan["segments"]):
        if is_card(seg):
            items.append({"i": i, "seg": dict(seg), "card": str(seg["card"]),
                          "dur": float(seg.get("dur", CARD_DEFAULT))})
            continue
        src = source_of(plan, seg)
        if src is None:
            raise LongError(f"segment {i + 1} is not inside one source (run the check)")
        path = source_file(plan, src, long_root)
        info = info_of(path, src)
        base = float(src["start"])
        start, end = float(seg["start"]) - base, min(float(seg["end"]) - base, info["duration"])
        if end - start <= 0.05:
            raise LongError(f"segment {i + 1}: empty range {start:.2f}-{end:.2f} in {path.name}")
        items.append({"i": i, "src": str(path), "path": path, "info": info, "seg": dict(seg), "start": start,
                      "end": end, "dur": end - start, "vod": str(seg["vod"]), "base": base, "card": None})
    _fill_cards(items)
    return items, _retime(items)


def _fill_cards(items):
    for k, t in enumerate(items):
        if t["card"] is None:
            continue
        nxt = next((u for u in items[k + 1:] if u["card"] is None), None)
        prev = next((u for u in reversed(items[:k]) if u["card"] is None), None)
        frame = nxt or prev
        at = frame["start"] if nxt else max(frame["start"], frame["end"] - 1 / FPS)
        t.update({"src": frame["src"], "path": frame["path"], "info": frame["info"], "start": at, "end": at,
                  "vod": frame["vod"], "base": frame["base"]})


def _retime(items):
    off = 0.0
    for t in items:
        if t["card"] is None:
            t["dur"] = t["end"] - t["start"]
        t["offset"] = off
        off += t["dur"]
    return off


def stream_words(vod, a, b, work=None):
    """The words of stream `vod` whose middle lies in [a, b) (VOD seconds), shifted to file time (-a). The
    transcript exists only on the PC that processed the stream; elsewhere LongError names that."""
    if work is None:
        import streams
        work = streams.work_dir
    f = Path(work(str(vod))) / "transcript" / "transcript.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        segments = data["segments"]
    except (OSError, ValueError, KeyError, TypeError):
        pc = os.environ.get("COMPUTERNAME", "?")
        raise LongError(f"the transcript of stream {vod} is not on this PC ({pc}): make the long video on the PC "
                        f"that processed the stream") from None
    out = []
    for n, s in enumerate(segments):
        for w in s.get("words") or []:
            mid = (float(w["start"]) + float(w["end"])) / 2
            if a <= mid < b:   # "line": the transcript segment it came from (key-line captions group by it)
                out.append({**w, "start": float(w["start"]) - a, "end": float(w["end"]) - a, "line": n})
    return out


def snap(plan, items, words_by_src):
    """snap.snap_segments on the segments (file time); cards never move but follow the frame they show.
    Moved edges are written back to the items (and their seg, in VOD time); offsets are recomputed.
    Returns the cut-plan lines ("seg 3 start 5.00 -> 5.15", numbered as the plan's segments)."""
    import snap as snaplib
    segs = []
    for t in items:
        if t["card"] is not None:
            segs.append({"src": f"card:{t['i']}", "start": 0.0, "end": t["dur"], "snap": False})
        else:
            segs.append({"src": t["src"], "start": t["start"], "end": t["end"],
                         **({"snap": False} if t["seg"].get("snap") is False else {})})
    lines = snaplib.snap_segments(segs, words_by_src, enabled=plan.get("snap", True) is not False)
    for t, s in zip(items, segs):
        if t["card"] is None:
            t["start"], t["end"] = s["start"], s["end"]
            t["seg"]["start"], t["seg"]["end"] = s["start"] + t["base"], s["end"] + t["base"]
    _fill_cards(items)
    _retime(items)
    return lines


def chapters(items):
    """[(output s, title)]: the first item always (its note, or "Intro"), then every 'Chapter: ' note."""
    out = []
    for t in items:
        note = str(t["seg"].get("note") or "").strip()
        if not out:
            title = note[len("Chapter:"):].strip() if note.startswith("Chapter:") else note
            out.append((t["offset"], title or "Intro"))
        elif note.startswith("Chapter:") and note[len("Chapter:"):].strip():
            out.append((t["offset"], note[len("Chapter:"):].strip()))
    return out


def chapter_text(chs):
    """YouTube chapter lines: 0:00 Intro (m:ss, h:mm:ss from one hour)."""
    lines = []
    for at, title in chs:
        s = int(at)
        h, m, sec = s // 3600, s % 3600 // 60, s % 60
        stamp = f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
        lines.append(f"{stamp} {title}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["check", "fetch"])
    ap.add_argument("plan")
    args = ap.parse_args(argv)
    try:
        plan = load(args.plan)
        if args.command == "check":
            problems = validate(plan)
            for p in problems:
                print(f"PROBLEM: {p}")
            if not problems:
                todo = missing(plan, LONG_ROOT)
                print(f"OK. Missing sources: {len(todo)} ({size_mb(todo) / 1024:.1f} GB)")
            return 1 if problems else 0
        got = fetch(args.plan, LONG_ROOT)
        print(f"Done: {len(got)} source(s) downloaded into {video_dir(plan, LONG_ROOT) / 'src'}")
        return 0
    except LongError as e:
        print(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
