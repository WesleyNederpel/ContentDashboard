"""Render a long (16:9) video plan: 1920x1080 picture, key-line captions, cards, end screen, cut plan, preview.

    python scripts/longrender.py "<plan>" --dry       # check + cut plan (no render)
    python scripts/longrender.py "<plan>" --preview   # the preview (a dashboard job)

There is no final render: a long video reaches OneDrive\\ClipEditor Long only through Approve in Review.
Times in the plan are VOD seconds; longform.timeline turns them into file times of the downloaded sources.
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

import longform
from captions import HIGHLIGHT, _clean, _speaker_colors, _speaker_lines, _ts, chunk
from common import CAPTION_FONT_FILE, CAPTION_FONT_NAME, FPS, FONTS, filter_path, resolve, temp_dir
from finish import mix_audio
from layout import _scaled, fill, zoompan

LW, LH = 1920, 1080
HIDE = []   # nothing blurred by default (my call of 2026-11-25); a segment's own "hide" still blurs boxes
HIDE_SOURCE = [1920, 1080]
AUDIO_BITRATE = "384k"   # YouTube's stereo upload rate; 192k AAC overshoots the true peak on compressed VOD audio
DIM = 0.65              # cards and end screen: 0.35 darker
BLUR = 30
END_FADE = 0.5


def _local_zooms(item):
    """The segment's zoom events with "at" (VOD seconds) made local to the trimmed input."""
    s0 = item["start"] + item["base"]
    return [{"t": float(z["at"]) - s0, "dur": z.get("dur", 1.5), "amount": z.get("amount", 0.15),
             "path": [[p[0] - s0, p[1], p[2]] for p in z.get("path", [])]}
            for z in item["seg"].get("zoom", [])]


def hide_boxes(item):
    """The boxes to blur on this segment, in source pixels: its own "hide", else HIDE rescaled."""
    if "hide" in item["seg"]:
        return [list(r) for r in item["seg"]["hide"]]
    return [_scaled(r, item["info"], {"source_size": HIDE_SOURCE}) for r in HIDE]


def _blur_boxes(parts, p, cur, hides):
    for k, (x, y, w, h) in enumerate(hides, 1):
        nxt = f"{p}h{k}"
        parts.append(f"[{cur}]split[{nxt}a][{nxt}b];[{nxt}b]crop={w}:{h}:{x}:{y},boxblur=20[{nxt}c];"
                     f"[{nxt}a][{nxt}c]overlay={x}:{y}[{nxt}]")
        cur = nxt
    return cur


def long_video(idx, item, out):
    """Input #idx (trimmed to the segment) -> [out]: 1920x1080 @ 30 fps, hide boxes blurred, brighten, zooms."""
    seg = item["seg"]
    p = f"l{idx}"
    parts = [f"[{idx}:v]setpts=PTS-STARTPTS,fps={FPS}[{p}h0]"]
    cur = _blur_boxes(parts, p, f"{p}h0", hide_boxes(item))
    b = float(seg.get("brighten", 0) or 0)
    eq = f",eq=brightness={b:.3f}:gamma={1 + 2 * b:.3f}" if b else ""
    parts.append(f"[{cur}]{fill(LW, LH, seg.get('focus_x', 0.5))}{eq}{zoompan(_local_zooms(item), LW, LH)}"
                 f",setsar=1,format=yuv420p[{out}]")
    return ";".join(parts)


def _dim():
    return f"gblur=sigma={BLUR},colorchannelmixer=rr={DIM}:gg={DIM}:bb={DIM}"


def card_video(idx, text, dur, out):
    """Input #idx's first frame, blurred and darker, held dur seconds -> [out] (the text comes from the ASS)."""
    n = max(round(dur * FPS), 1)
    return (f"[{idx}:v]trim=end_frame=1,{fill(LW, LH)},{_dim()},loop=loop={n - 1}:size=1,"
            f"setpts=N/{FPS}/TB,setsar=1,format=yuv420p[{out}]")


def end_video(idx, dur, out, hides=()):
    """Input #idx's frame (hide boxes blurred) held dur seconds, cross-fading in END_FADE s from sharp into
    blurred and darker."""
    n = max(round(dur * FPS), 1)
    f = max(round(END_FADE * FPS), 1)
    p = f"e{idx}"
    parts = [f"[{idx}:v]trim=end_frame=1[{p}h0]"]
    cur = _blur_boxes(parts, p, f"{p}h0", hides)
    # the blurred freeze for the whole screen; the sharp frame on top for END_FADE only, fading out (cheap: no
    # per-frame blend over the full 15-20 s)
    parts.append(f"[{cur}]{fill(LW, LH)},setsar=1,split[{p}a][{p}b];"
                 f"[{p}b]{_dim()},loop=loop={n - 1}:size=1,setpts=N/{FPS}/TB,format=yuv420p[{p}bg];"
                 f"[{p}a]loop=loop={f - 1}:size=1,setpts=N/{FPS}/TB,format=yuva420p,"
                 f"fade=t=out:st=0:d={END_FADE}:alpha=1[{p}fg];"
                 f"[{p}bg][{p}fg]overlay=eof_action=pass,setsar=1,format=yuv420p[{out}]")
    return ";".join(parts)


def _audio(k, t):
    d = t["dur"]
    if t["card"] is not None or not t["info"].get("has_audio"):
        return f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f}[a{k}]"
    g = float(t["seg"].get("gain_db", 0) or 0)
    vol = f"volume={g}dB," if g else ""
    return (f"[{k}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,{vol}"
            f"afade=t=in:d=0.015,afade=t=out:st={max(d - 0.015, 0):.3f}:d=0.015[a{k}]")


def build_graph(plan, items, total, ass_path, sfx, end, music=None):
    """(ffmpeg inputs, filter graph) for the whole video. total = output length INCLUDING the end screen;
    end = {"path", "at" (file time of the frame), "dur"} or None; sfx in output seconds."""
    inputs, graph = [], []
    for k, t in enumerate(items):
        if t["card"] is not None:
            inputs += ["-ss", f"{t['start']:.3f}", "-t", "0.5", "-i", t["path"]]
            graph.append(card_video(k, t["card"], t["dur"], f"v{k}"))
        else:
            inputs += ["-ss", f"{t['start']:.3f}", "-t", f"{t['dur']:.3f}", "-i", t["path"]]
            graph.append(long_video(k, t, f"v{k}"))
        graph.append(_audio(k, t))
    n = len(items)
    if end:
        inputs += ["-ss", f"{end['at']:.3f}", "-t", "0.5", "-i", end["path"]]
        graph.append(end_video(n, end["dur"], f"v{n}", end.get("hides", ())))
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={end['dur']:.3f}[a{n}]")
        n += 1
    graph.append("".join(f"[v{k}][a{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")
    graph.append(f"[vc]ass=filename={filter_path(ass_path)}:fontsdir={filter_path(FONTS)},format=yuv420p[vout]")
    mix_audio(graph, inputs, sfx, n, total, "ac", "", music)
    return inputs, ";\n".join(graph)


CAPTION_SIZE, CAPTION_Y = 72, 930
CARD_SIZE = 110
WHOOSH, WHOOSH_DB = "sfx/whoosh.mp3", -8
END_DEFAULT, END_RANGE = 18.0, (15.0, 20.0)
LENGTH = (8 * 60, 20 * 60)
KEY_NEAR = 0.3     # a listed caption time picks the line that starts within this many seconds of it


def hms(t):
    s = int(round(max(t, 0)))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _transcript(words):
    """A transcript-like dict (one segment per original line) for speakers.lines_of / identify."""
    segs = {}
    for w in words:
        segs.setdefault(w.get("line", 0), []).append(w)
    return {"segments": [{"start": ws[0]["start"], "end": ws[-1]["end"], "text": " ".join(x["word"] for x in ws),
                          "words": ws} for _, ws in sorted(segs.items())]}


def key_words(plan, items, words_by_src, found):
    """Caption words in output time, only for segments with "captions": true (all) or a list of VOD times (the
    lines starting within KEY_NEAR of one). plan "replace" applies; found: {src: speaker lines} or None."""
    import speakers as spk
    replace = {k.lower(): v for k, v in (plan.get("replace") or {}).items()}
    out = []
    for t in items:
        cap = t["seg"].get("captions")
        if t["card"] is not None or not cap or t["src"] not in words_by_src:
            continue
        words = [w for w in words_by_src[t["src"]] if t["start"] <= (w["start"] + w["end"]) / 2 < t["end"]]
        if isinstance(cap, list):
            lines = spk.lines_of(_transcript(words))
            keep = []
            for at in cap:
                ft = float(at) - t["base"]
                near = [x for x in lines if abs(x["start"] - ft) <= KEY_NEAR]
                if near:
                    keep.append(min(near, key=lambda x: abs(x["start"] - ft)))
            words = [w for w in words if any(x["start"] <= (w["start"] + w["end"]) / 2 <= x["end"] for x in keep)]
        overrides = {str(float(k) - t["base"]): v for k, v in (t["seg"].get("speakers") or {}).items()}
        lines = _speaker_lines((found or {}).get(t["src"], []), overrides)
        for w in words:
            text = w["word"].strip()
            key = text.lower().strip(".,!?…\"'")
            if key in replace:
                text = replace[key]
                if not text:
                    continue
            s0 = t["offset"] + max(w["start"], t["start"]) - t["start"]
            e0 = t["offset"] + min(w["end"], t["end"]) - t["start"]
            row = {"start": s0, "end": max(e0, s0 + 0.08), "word": text, "seg": t["i"]}
            mid = (w["start"] + w["end"]) / 2
            line = next((x for x in lines if x["start"] <= mid <= x["end"]), None)
            if line and line.get("speaker"):
                row.update(speaker=line["speaker"], sure=line.get("sure", True))
            out.append(row)
    return out


def write_long_ass(path, words, cards, total, colors):
    """Captions (Anton 72, centre y 930) and one centred card line per (start, dur, text). Returns the chunks."""
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {LW}", f"PlayResY: {LH}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{CAPTION_FONT_NAME},{CAPTION_SIZE},&H00FFFFFF,&H00FFFFFF,"
        "&H00000000,&H96000000,0,0,0,0,100,100,1,0,1,6,3,5,200,200,0,1",
        f"Style: Card,{CAPTION_FONT_NAME},{CARD_SIZE},&H00FFFFFF,&H00FFFFFF,"
        "&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,7,4,5,100,100,0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for start, dur, text in cards:
        lines.append(f"Dialogue: 1,{_ts(start)},{_ts(start + dur)},Card,,0,0,0,,"
                     f"{{\\pos({LW // 2},{LH // 2})\\fad(150,150)\\fscx85\\fscy85\\t(0,150,\\fscx100\\fscy100)}}"
                     f"{_clean(text)}")
    chunks = chunk(words)
    spk = _speaker_colors(words, colors or {})
    for j, c in enumerate(chunks):
        nxt = chunks[j + 1][0]["start"] if j + 1 < len(chunks) else total
        end = min(nxt if nxt - c[-1]["end"] < 0.6 else c[-1]["end"] + 0.3, nxt, total)
        for i, w in enumerate(c):
            s0 = c[0]["start"] if i == 0 else w["start"]
            e0 = c[i + 1]["start"] if i + 1 < len(c) else end
            if e0 <= s0:
                continue
            text = " ".join(f"{{\\c{spk.get(x.get('speaker'), HIGHLIGHT)}}}{_clean(x['word'])}{{\\c&H00FFFFFF&}}"
                            if k == i else _clean(x["word"]) for k, x in enumerate(c))
            lines.append(f"Dialogue: 0,{_ts(s0)},{_ts(e0)},Caption,,0,0,0,,{{\\pos({LW // 2},{CAPTION_Y})}}{text}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return chunks


def end_screen(plan, items):
    """({"path", "at", "dur", "src"} | None, warnings): the last frame of the last segment."""
    e = plan.get("end_screen", {"dur": END_DEFAULT})
    if e is False or e is None:
        return None, []
    e = e if isinstance(e, dict) else {}
    dur, warn = float(e.get("dur", END_DEFAULT)), []
    if not END_RANGE[0] <= dur <= END_RANGE[1]:
        warn.append(f"end screen {dur:g} s is outside {END_RANGE[0]:g}-{END_RANGE[1]:g} s (YouTube needs 5-20 s)")
    last = next(t for t in reversed(items) if t["card"] is None)
    return {"path": last["path"], "at": max(last["start"], last["end"] - 1 / FPS), "dur": dur,
            "src": last["src"], "hides": hide_boxes(last)}, warn


def collect_sfx(items):
    """The segments' "sfx" (at = VOD seconds) and a whoosh on every card, in output seconds."""
    out = []
    for t in items:
        if t["card"] is not None:
            if resolve(WHOOSH).exists():
                out.append({"file": WHOOSH, "out": t["offset"], "gain_db": WHOOSH_DB})
            continue
        for e in t["seg"].get("sfx", []):
            at = float(e["at"]) - t["base"]
            if t["start"] <= at <= t["end"]:
                out.append({**e, "out": t["offset"] + at - t["start"]})
    return sorted(out, key=lambda e: e["out"])


def length_warnings(total):
    if total < LENGTH[0]:
        return [f"{hms(total)} is under {LENGTH[0] // 60} min"]
    if total > LENGTH[1]:
        return [f"{hms(total)} is over {LENGTH[1] // 60} min"]
    return []


def print_plan(plan, items, total, chunks, chapters, warnings, sfx=(), snaps=(), missing=(), end=None):
    print(f"\nCUT PLAN (long): {plan.get('name', '')}\n")
    print(f"{'#':>2}  {'output':<15} {'VOD':<11} {'VOD time':<17} what")
    for t in items:
        span = f"{hms(t['offset'])}-{hms(t['offset'] + t['dur'])}"
        if t["card"] is not None:
            print(f"{t['i'] + 1:>2}  {span:<15} {'card':<11} {t['dur']:.1f} s{'':<12} \"{t['card']}\"")
            continue
        a, b = t["start"] + t["base"], t["end"] + t["base"]
        print(f"{t['i'] + 1:>2}  {span:<15} {t['vod']:<11} {hms(a) + '-' + hms(b):<17} {t['seg'].get('note', '')}")
        for z in t["seg"].get("zoom", []):
            print(f"      zoom {hms(float(z['at']) - t['base'] - t['start'] + t['offset'])} "
                  f"+{int(z.get('amount', 0.15) * 100)}%")
        caps = [" ".join(w["word"] for w in c) for c in chunks if c[0]["seg"] == t["i"]]
        if caps:
            print("      captions: " + " | ".join(caps))
    if end:
        print(f"END  {hms(total - end['dur'])}-{hms(total)}  end screen {end['dur']:g} s (last frame, blurred)")
    for e in sfx:
        print(f"SFX   {hms(e['out'])}  {e['file']} ({e.get('gain_db', -4)} dB)")
    for x in snaps:
        if not x.startswith("WARNING"):
            print(f"SNAP  {x}")
    print("CHAPTERS")
    print(longform.chapter_text(chapters))
    post = plan.get("post") if isinstance(plan.get("post"), dict) else {}
    if post.get("title"):
        print(f"POST  title: {post['title']}")
    if post.get("game"):
        print(f"POST  game: {post['game']}")
    print(f"\nLENGTH {hms(total)}")
    for w in warnings:
        print(f"WARNING: {w}")
    for x in snaps:
        if x.startswith("WARNING"):
            print(x)
    for s in missing:
        print(f"MISSING: source VOD {s['vod']} {s['start']}-{s['end']} (not downloaded)")


def _identify(words_by_src):
    """({src: speaker lines}, {name: colour}) or (None, {}) without voices or model (captions stay yellow)."""
    try:
        import speakers
        import voice
        friends = speakers.load_friends()
        known = speakers.voices(friends)
        if not known or not voice.available():
            return None, {}
        found = {src: speakers.identify(Path(src), _transcript(ws), known) for src, ws in words_by_src.items()}
        return found, speakers.colors(friends)
    except Exception as e:   # never block a preview on speaker colours
        print(f"WARNING: speakers skipped ({e})")
        return None, {}


def write_stub(plan, stub, out, check, items, total, chs):
    post = plan.get("post") if isinstance(plan.get("post"), dict) else {}
    desc = post.get("description", "")
    if post.get("chapters", True):
        desc = (desc + "\n\n" if desc else "") + longform.chapter_text(chs)
    rows = "\n".join(
        f"| {t['i'] + 1} | {hms(t['offset'])} | "
        + (f"card \"{t['card']}\"" if t["card"] is not None
           else f"VOD {t['vod']} {hms(t['start'] + t['base'])}-{hms(t['end'] + t['base'])}")
        + f" | {t['seg'].get('note', '')} |" for t in items)
    sources = sorted({t["src"] for t in items})
    today = datetime.date.today().isoformat()
    stub.write_text(f"""---
type: long
date: {today}
output: {json.dumps(Path(out).name)}
sources: [{", ".join(json.dumps(s) for s in sources)}]
duration: {total:.1f}
tags: [clip, long]
---
# {plan['name']}

Rules: [[playbook]] · Design: [[long-form-design]]

## Post
- Title: {post.get('title', '')}
- Game: {post.get('game', '')}

```text
{desc}
```

## Cuts
| # | Output | What | Note |
|---|---|---|---|
{rows}

## Feedback
- (to fill in)

## Render {today}

- Duration {check['duration']:.1f}s, {check['width']}x{check['height']} @ {check['fps']:.0f} fps, {check['lufs']} LUFS, peak {check['peak']} dBFS

### Plan

```json
{json.dumps(plan, ensure_ascii=False, indent=2)}
```
""", encoding="utf-8")


def main(argv=None, long_root=None, work=None, previews=None, probe=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry", action="store_true", help="check the plan and print the cut plan")
    mode.add_argument("--preview", action="store_true", help="render temp/previews/<name>-v<n>.mp4 (dashboard job)")
    args = ap.parse_args(argv)
    long_root = Path(long_root) if long_root is not None else longform.LONG_ROOT
    try:
        plan = longform.load(args.plan)
        problems = longform.validate(plan)
        if problems:
            for x in problems:
                print(f"PROBLEM: {x}")
            return 1
        missing = longform.missing(plan, long_root)
        if args.preview and missing:
            print(f"ERROR: {len(missing)} source(s) not downloaded: run python scripts/longform.py fetch "
                  f"\"{args.plan}\"")
            return 1
        items, _ = longform.timeline(plan, long_root, **({"probe": probe} if probe else {}))
        words_by_src = {}
        for s in plan["sources"]:
            src = str(longform.source_file(plan, s, long_root))
            if any(t["card"] is None and t["src"] == src for t in items):
                words_by_src[src] = longform.stream_words(s["vod"], float(s["start"]), float(s["end"]),
                                                          **({"work": work} if work else {}))
        snaps = longform.snap(plan, items, words_by_src)
        found, colors = (None, {}) if missing else _identify(words_by_src)
        words = key_words(plan, items, words_by_src, found)
        end, warns = end_screen(plan, items)
        total = sum(t["dur"] for t in items) + (end["dur"] if end else 0)
        sfx = collect_sfx(items)
        chs = longform.chapters(items)
        warns += length_warnings(total)
        from render import music_for
        music, mwarn = music_for(plan, total)
        warns += mwarn
        print_plan(plan, items, total, chunk(words), chs, warns, sfx, snaps, missing, end)
        if args.dry:
            if missing:
                print(f"MISSING: run python scripts/longform.py fetch \"{args.plan}\"")
            return 0

        from functools import partial

        from finish import export, render_master
        from render import export_to, preview_paths
        if not CAPTION_FONT_FILE.exists():
            print(f"ERROR: caption font missing: {CAPTION_FONT_FILE}")
            return 1
        wd = temp_dir("render", plan["name"])
        ass = wd / "captions.ass"
        cards = [(t["offset"], t["dur"], t["card"]) for t in items if t["card"] is not None]
        write_long_ass(ass, words, cards, total, colors)
        inputs, graph = build_graph(plan, items, total, ass, sfx, end, music)
        (wd / "graph.txt").write_text(graph, encoding="utf-8")
        master = wd / "master.mkv"
        render_master(inputs, wd / "graph.txt", total, master)
        folder = Path(previews) if previews is not None else None
        if folder is not None:
            folder.mkdir(parents=True, exist_ok=True)
        out, stub = preview_paths(plan["name"], folder)
        check = export_to(master, out, export=partial(export, bitrate=AUDIO_BITRATE))
        master.unlink(missing_ok=True)
        write_stub(plan, stub, out, check, items, total, chs)
        print(f"\nDone: {out.name}  ({check['width']}x{check['height']}, {check['fps']:.0f} fps, "
              f"{check['duration']:.1f}s, {check['lufs']} LUFS, peak {check['peak']} dBFS)")
        print(f"Preview: {out.name}")
        return 0
    except longform.LongError as e:
        print(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
