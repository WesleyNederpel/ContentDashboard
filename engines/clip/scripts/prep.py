"""Analyze clips before planning an edit: resolution, transcript, silences, loudest moments.

    python scripts/prep.py                  # every video in inbox/
    python scripts/prep.py "inbox/a.mp4" "inbox/b.mp4"

Writes a readable timeline per clip and one starter plan per clip to
%LOCALAPPDATA%\\ClipEditor\\temp\\plans\\draft-<clip>.json (clips are joined only when they belong together).

    python scripts/prep.py --announce "inbox/<name>" --voice "<rec1>" "<rec2>"

Announcement mode: a material table (every other file in the folder) with a contact sheet per video
in temp\\prep\\<name>\\, then per talking recording the sentences with take groups and spoken
commands, and a starter announcement plan in temp\\plans\\draft-announcement.json.
"""
import argparse
import json
import re
from pathlib import Path

import speakers
import voice
from common import (AUDIO_EXTS, FFMPEG, IMAGE_EXTS, INBOX, VIDEO_EXTS, fmt_time, probe, rel, resolve, run,
                    temp_dir)
from takes import command, group_takes, sentences
from transcribe import transcribe, words_of

PAUSE = 1.5  # seconds between two sentences that the listing calls a pause
SHEET_FRAMES = 6


def known_voices():
    """The saved voiceprints, or {} when there are none or the speaker model is missing."""
    known = speakers.voices(speakers.load_friends())
    return known if known and voice.available() else {}


def transcript_events(tr, found=None):
    """[(time, text)] per transcript segment; with identified lines (speakers.identify) one per line, the
    speaker after the timestamp: (name), or (name?) when it is a guess."""
    if not found:
        return [(s["start"], f"[{fmt_time(s['start'])} - {fmt_time(s['end'])}] {s['text']}")
                for s in tr["segments"]]
    return [(x["start"], f"[{fmt_time(x['start'])} - {fmt_time(x['end'])}] "
                         f"({x['speaker']}{'' if x['sure'] else '?'}) {x['text']}") for x in found]


def silences(path, noise_db=-35, min_dur=0.6):
    res = run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-map", "0:a", "-af",
               f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"], capture=True)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", res.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", res.stderr)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def loud_moments(path, top=5, window=0.5):
    """Loudest half-second windows: usually where the reaction is."""
    work = temp_dir("prep")
    out = work / "rms.txt"
    out.unlink(missing_ok=True)
    run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-map", "0:a", "-af",
         f"aresample=16000,asetnsamples=n={int(16000 * window)}:p=0,astats=metadata=1:reset=1,"
         "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=rms.txt", "-f", "null", "-"],
        capture=True, cwd=work)
    times, levels = [], []
    for line in out.read_text(encoding="utf-8").splitlines():
        if line.startswith("frame:"):
            times.append(float(re.search(r"pts_time:([\d.]+)", line).group(1)))
        elif "RMS_level=" in line:
            v = line.split("=")[1]
            levels.append(float(v) if v not in ("-inf", "inf", "nan") else -120.0)
    ranked = sorted(zip(levels, times), reverse=True)
    picked = []
    for lvl, t in ranked:
        if all(abs(t - p) > 2 for _, p in picked):
            picked.append((lvl, t))
        if len(picked) == top:
            break
    return sorted(picked, key=lambda x: x[1])


def _take_label(sent, groups):
    """'take k/n', '<- pick' and 'dropped (cut)' marks of a sentence (empty for a single kept take)."""
    g = next((g for g in groups if any(m is sent for m in g["sentences"])), None)
    if g is None:
        return ""
    k = next(i for i, m in enumerate(g["sentences"]) if m is sent)
    marks = [f"take {k + 1}/{len(g['sentences'])}"] if len(g["sentences"]) > 1 else []
    if g["pick"] is None:
        marks.append("dropped (cut)")
    elif g["pick"] == k and len(g["sentences"]) > 1:
        marks.append("<- pick")
    return "  ".join(marks)


def voice_lines(sents, groups):
    """One line per sentence (time, text, take marks or >> COMMAND (reason)), plus pauses between them."""
    lines, prev_end = [], None
    for s in sents:
        if prev_end is not None and s["start"] - prev_end >= PAUSE:
            lines.append(f"   ~ pause {s['start'] - prev_end:.1f}s")
        reason = command(s)
        mark = f">> COMMAND ({reason})" if reason else _take_label(s, groups)
        lines.append(f"[{fmt_time(s['start'])} - {fmt_time(s['end'])}] {s['text']}" + (f"   {mark}" if mark else ""))
        prev_end = s["end"]
    return lines


def draft_announcement(per_file, language):
    """Starter plan from [(src, sentences, groups)]: the picked takes as voice entries (recording order,
    then start) and every command sentence; B-roll, logos, SFX and big words are Claude's to add."""
    voice, commands = [], []
    for n, (src, sents, groups) in enumerate(per_file):
        for g in groups:
            if g["pick"] is None:
                continue
            s = g["sentences"][g["pick"]]
            note = f"take {g['pick'] + 1}/{len(g['sentences'])}: " if len(g["sentences"]) > 1 else ""
            voice.append((n, s["start"], {"src": src, "start": round(s["start"], 2), "end": round(s["end"], 2),
                                          "note": note + s["text"]}))
        commands += [{"at": round(s["start"], 2), "src": src, "said": s["text"], "done": ""}
                     for s in sents if command(s)]
    voice = [v for _, _, v in sorted(voice, key=lambda e: e[:2])]
    for i, v in enumerate(voice, 1):
        v["id"] = f"s{i}"
    return {"name": "", "type": "announcement", "language": language, "big": [],
            "voice": [{"id": v["id"], **{k: v[k] for k in ("src", "start", "end", "note")}} for v in voice],
            "commands": commands, "cutaways": [], "logos": [], "sfx": [], "tail": [], "end_card": {}}


def contact_sheet(path, info, sheet):
    """SHEET_FRAMES frames spread over the video (one seek each), tiled 3x2."""
    dur = info["duration"] or 1.0
    work = temp_dir("prep", "sheet")
    for f in work.glob("*.png"):
        f.unlink()
    for k in range(SHEET_FRAMES):
        run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{dur * (k + 0.5) / SHEET_FRAMES:.3f}",
             "-i", path, "-frames:v", "1", "-vf", "scale=-2:270", work / f"f{k}.png"])
    run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-i", work / "f%d.png",
         "-vf", "tile=3x2:padding=4", "-frames:v", "1", sheet])


def material(folder, voice):
    """Print the material table (every media file in `folder` except the voice recordings) and make a
    contact sheet per video."""
    skip = {resolve(v).resolve() for v in voice}
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.resolve() not in skip
                   and p.suffix.lower() in VIDEO_EXTS | IMAGE_EXTS | AUDIO_EXTS)
    sheets = temp_dir("prep", folder.name)
    print(f"\n=== Material in {rel(folder)} ({len(files)} files; contact sheets in {sheets})")
    print(f"{'name':<34} {'kind':<6} {'size':>10} {'fps':>4} {'length':>8} {'MB':>6}  audio alpha")
    for p in files:
        info = probe(p)
        kind = ("audio" if p.suffix.lower() in AUDIO_EXTS else
                "image" if p.suffix.lower() in IMAGE_EXTS else "video")
        size = f"{info['width']}x{info['height']}" if info.get("has_video") else "-"
        fps = f"{info['fps']:.0f}" if kind == "video" else "-"
        length = f"{info['duration']:.1f}s" if info["duration"] else "-"
        print(f"{p.name[:34]:<34} {kind:<6} {size:>10} {fps:>4} {length:>8} {p.stat().st_size / 1e6:>6.1f}  "
              f"{'yes' if info['has_audio'] else 'no':<5} {'yes' if info.get('alpha') else 'no'}")
        if kind == "video":
            contact_sheet(p, info, sheets / f"{p.stem}.png")


def announce(folder, voice, language):
    folder = resolve(folder)
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    material(folder, voice)
    per_file = []
    for v in voice:
        path = resolve(v)
        if not path.exists():
            raise SystemExit(f"Voice recording not found: {v}")
        sents = sentences(words_of(transcribe(path, language)), rel(path))
        groups = group_takes(sents)
        print(f"\n=== Voice {rel(path)}  ({probe(path)['duration']:.1f}s, {len(sents)} sentences)")
        print("\n".join(voice_lines(sents, groups)))
        per_file.append((rel(path), sents, groups))

    draft = temp_dir("plans") / "draft-announcement.json"
    draft.write_text(json.dumps(draft_announcement(per_file, language), ensure_ascii=False, indent=2),
                     encoding="utf-8")
    print(f"\nStarter announcement plan: {draft}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clips", nargs="*")
    ap.add_argument("--language", default="nl")
    ap.add_argument("--announce", metavar="DIR", help="announcement material folder (see above)")
    ap.add_argument("--voice", nargs="+", default=[], metavar="FILE", help="talking recordings (with --announce)")
    args = ap.parse_args()
    if args.announce:
        if not args.voice:
            raise SystemExit("--announce needs --voice with the talking recording(s).")
        announce(args.announce, args.voice, args.language)
        return
    clips = [resolve(c) for c in args.clips] or sorted(
        p for p in INBOX.iterdir() if p.suffix.lower() in VIDEO_EXTS)
    if not clips:
        raise SystemExit("No video files in inbox/.")

    known = known_voices()
    segments = []
    for path in clips:
        info = probe(path)
        kind = "vertical" if info["vertical"] else "horizontal"
        print(f"\n=== {rel(path)}  {info['width']}x{info['height']} {kind}, {info['fps']:.0f} fps, "
              f"{info['duration']:.1f}s, audio: {'yes' if info['has_audio'] else 'NO'}")
        events = []
        if info["has_audio"]:
            tr = transcribe(path, args.language)
            events += transcript_events(tr, speakers.identify(path, tr, known) if known else [])
            events += [(s, f"   ~ silence {fmt_time(s)} - {fmt_time(e) if e else 'end'}"
                           f"{f' ({e - s:.1f}s)' if e else ''}") for s, e in silences(path)]
            events += [(t, f"   ! loud {fmt_time(t)}  ({lvl:.0f} dB RMS)") for lvl, t in loud_moments(path)]
        for _, line in sorted(events, key=lambda e: e[0]):
            print(line)
        segments.append({"src": rel(path), "start": 0, "end": round(info["duration"], 2),
                         "layout": "auto", "note": ""})

    for name, plan in starter_plans(segments, args.language).items():
        draft = temp_dir("plans") / name
        draft.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        print(f"\nStarter plan: {draft}")


def starter_plans(segments, language):
    """{"draft-<clip>.json": plan} with one clip each: clips go into one video only when they belong together
    (the same moment), which Claude decides while planning, never by default."""
    out = {}
    for seg in segments:
        stem = re.sub(r"[^a-z0-9]+", "-", Path(seg["src"]).stem.lower()).strip("-")[:50] or "clip"
        out[f"draft-{stem}.json"] = {"name": "", "hook": "", "language": language, "segments": [seg]}
    return out


if __name__ == "__main__":
    main()
