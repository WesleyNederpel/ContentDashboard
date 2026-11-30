"""Announcement shorts: me talking to the camera with promo material cut in. Plan format:
notes/announcements-design.md

    python scripts/announce.py PLAN.json --dry    # print the cut plan only (transcribes for captions)
    python scripts/announce.py PLAN.json          # render output/<name>.mp4 + log note in notes/clips/
    python scripts/announce.py PLAN.json --preview  # dashboard job: temp\\previews\\<name>-v<n>.mp4 + stub note

The voice segments (kept sentences, any recordings) are the spine. Cutaways, logo slams and SFX are
pinned to a voice segment by "on" (its "id" or 1-based number) and "at" (source time in that
segment's recording, default the segment start), so re-trimming one sentence moves only its own
material. An optional "tail" (clip segments as in render.py) follows the voice, then the end card.

Graph: talking head per voice segment (punch-in on every other one, or a slow dynamic zoom) + tail -> concat -> cutaways ->
logo slams -> tail overlays -> end card (last frame blurred, colour kept) -> .ass captions; audio: voice
chain, cutaway sound and SFX with ducking, two-pass loudness (finish.py).
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

from captions import OUTRO_HIT, caption_words, chunk, mark_big, write_ass
from common import (CAPTION_FONT_FILE, CLIP_NOTES, FONTS, INBOX, OUTPUT, STILL_EXTS, H, filter_path, fmt_time,
                    probe, rel, resolve, temp_dir)
from finish import export, mix_audio, next_output, render_master
from layout import PUNCH, SLAM_KEYS, logo_slam, resolve_mode, segment_video, talking_head
from render import build_timeline, collect_events, export_to, folder_size, preview_paths, slug
from transcribe import transcribe

MAX_TOTAL = 35            # seconds; a longer announcement gets a warning
CAPTION_Y = 1300          # captions over my chest; the clip default (1000) lands on my mouth (plan caption_y wins)
CUTAWAY_DUR = 2.0
CUTAWAY_LAYOUT = "full"  # not "auto": that turns any 1080x1920 file into "stacked"; plans ask for "stacked" on Twitch clips
LOGO_DUR, LOGO_WIDTH, LOGO_Y, LOGO_BG = 1.6, 900, 760, "blur"
LOGO_HIT = SLAM_KEYS[1][0]  # the logo lands (260% -> 92%) this long after it appears; the hit SFX goes there
LOGO_SFX, LOGO_SFX_DB = "sfx/Hit_5.wav", -6
BIG_SFX, BIG_SFX_DB = "sfx/pop.mp3", -12
SFX_DB = -4               # default gain of an SFX entry, as in render.py
CARD_DUR, CARD_SOUND, CARD_SOUND_DB = 1.5, "sfx/whoosh.mp3", -4
CARD_TEXT = "twitch.tv/WesleyNederpel"
CARD_Y = 960  # the end card's twitch.tv slam: the middle of the screen (my feedback 2026-11-17), not the clip outro's lower third
ZOOM_TO, ZOOM_FY = 1.15, 0.5  # dynamic zoom: default end size; it pushes straight into the middle (2026-11-17)
CARD_BLUR = 30  # the end card's frozen last frame: gblur sigma (blurred only, not greyed: my feedback 2026-11-17)
FADE = 0.015              # audio fade at every cut
SLACK = 1e-6


def load(path):
    """Read and validate an announcement plan; exits with a message when it is unusable."""
    p = Path(path)
    if not p.exists():
        sys.exit(f"Plan not found: {path}")
    try:
        plan = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"{p.name} is not valid JSON: {e}")
    if plan.get("type") != "announcement":
        sys.exit(f'{p.name}: "type" must be "announcement" (got {plan.get("type")!r}); clip plans go to render.py.')
    if not plan.get("voice"):
        sys.exit(f"{p.name}: the plan has no voice segments.")
    for key in ("voice", "cutaways", "logos", "sfx", "tail", "commands"):
        if not isinstance(plan.get(key, []), list):
            sys.exit(f'{p.name}: "{key}" must be a list.')

    seen = {}
    for n, v in enumerate(plan["voice"], 1):
        for k in ("src", "start", "end"):
            if k not in v:
                sys.exit(f'voice {n}: missing "{k}".')
        if v.get("id") is not None:
            if v["id"] in seen:
                sys.exit(f'voice {n}: duplicate id "{v["id"]}" (voice {seen[v["id"]]} has it too).')
            seen[v["id"]] = n
    for what, key, items in (("cutaway", "src", plan.get("cutaways", [])), ("logo", "file", plan.get("logos", [])),
                             ("sfx", "file", plan.get("sfx", []))):
        for n, item in enumerate(items, 1):
            if key not in item:
                sys.exit(f'{what} {n}: missing "{key}".')

    files = [(f"voice {n}", v["src"]) for n, v in enumerate(plan["voice"], 1)]
    files += [(f"cutaway {n}", c["src"]) for n, c in enumerate(plan.get("cutaways", []), 1)]
    files += [(f"logo {n}", lg["file"]) for n, lg in enumerate(plan.get("logos", []), 1)]
    files += [(f"sfx {n}", e["file"]) for n, e in enumerate(plan.get("sfx", []), 1)]
    for n, seg in enumerate(plan.get("tail", []), 1):
        files += [(f"tail {n}", seg.get("src", ""))]
        files += [(f"tail {n} sfx", e["file"]) for e in seg.get("sfx", [])]
    card = plan.get("end_card")
    if isinstance(card, dict) and card.get("sound"):
        files.append(("end_card", card["sound"]))
    missing = [f"{label}: {f}" for label, f in files if not f or not resolve(f).exists()]
    if missing:
        sys.exit("File not found:\n  " + "\n  ".join(missing))
    return plan


def voice_timeline(plan):
    """The kept sentences in order -> ([entry], total seconds). seg is the voice dict (with the clamped
    start/end), so captions.caption_words works on it unchanged."""
    timeline, off = [], 0.0
    for i, seg in enumerate(plan["voice"]):
        path = resolve(seg["src"])
        info = probe(path)
        start = float(seg["start"])
        end = float(seg["end"])
        if info["duration"]:
            end = min(end, info["duration"])
        if end - start <= 0.05:
            sys.exit(f"Voice {i + 1}: empty range {start:g}-{end:g} in {seg['src']}")
        seg = {**seg, "start": start, "end": end}
        timeline.append({"i": i, "id": seg.get("id"), "src": rel(path), "path": path, "info": info,
                         "start": start, "end": end, "offset": off, "dur": end - start, "seg": seg})
        off += end - start
    return timeline, off


def tail_timeline(plan, first, offset):
    """Optional tail: clip segments in render.py's format, numbered on from the voice and starting at
    output time offset."""
    if not plan.get("tail"):
        return [], 0.0
    timeline, dur = build_timeline({"segments": plan["tail"]})
    for t in timeline:
        t["i"] += first
        t["offset"] += offset
    return timeline, dur


def find_segment(timeline, on, what):
    """Voice entry for an id or a 1-based number."""
    if on is None or isinstance(on, bool):
        sys.exit(f'{what}: needs "on", a voice segment id or number.')
    for t in timeline:
        if t["id"] is not None and t["id"] == on:
            return t
    n = on if isinstance(on, int) else int(on) if str(on).isdigit() else 0
    if 1 <= n <= len(timeline):
        return timeline[n - 1]
    ids = ", ".join(str(t["id"]) for t in timeline if t["id"] is not None)
    sys.exit(f'{what}: no voice segment "{on}" (ids: {ids or "none"}; numbers 1-{len(timeline)}).')


def to_out(timeline, on, at=None, what="anchor"):
    """Source time `at` (default: the segment's start) in voice segment `on` -> output time."""
    t = find_segment(timeline, on, what)
    at = t["start"] if at is None else float(at)
    if not t["start"] - SLACK <= at < t["end"]:
        sys.exit(f"{what}: at {at:g} is outside voice segment {on} ({t['start']:g}-{t['end']:g})")
    return t["offset"] + at - t["start"]


def end_card(plan, start):
    """Calm end card after everything else (plan "end_card": false skips it)."""
    c = plan.get("end_card", {})
    if c is False:
        return None
    c = c if isinstance(c, dict) else {}
    return {"start": start, "dur": float(c.get("dur", CARD_DUR)), "sound": c.get("sound", CARD_SOUND),
            "gain_db": c.get("gain_db", CARD_SOUND_DB), "y": int(c.get("y", CARD_Y))}


def place(plan, timeline, words=(), tail=(), card=None):
    """Plan anchors -> output time. Returns cutaways, logos, sfx (sorted), big (the big-word items of
    words), plus the tail's zooms and overlays. words: caption words after captions.mark_big, for
    the big-word pops; tail/card add their own events."""
    cutaways, logos, sfx = [], [], []
    for n, c in enumerate(plan.get("cutaways", []), 1):
        info = probe(resolve(c["src"]))
        cutaways.append({**c, "n": n, "path": resolve(c["src"]), "info": info, "dur": float(c.get("dur", CUTAWAY_DUR)),
                         "out": to_out(timeline, c.get("on"), c.get("at"), f"cutaway {n}"),
                         "from": float(c.get("from", 0)),
                         "layout": resolve_mode({"layout": c.get("layout", CUTAWAY_LAYOUT)}, info)})
    for n, lg in enumerate(plan.get("logos", []), 1):
        logos.append({**lg, "n": n, "path": resolve(lg["file"]), "info": probe(resolve(lg["file"])),
                      "dur": float(lg.get("dur", LOGO_DUR)), "width": lg.get("width", LOGO_WIDTH),
                      "y": lg.get("y", LOGO_Y), "bg": lg.get("bg", LOGO_BG),
                      "out": to_out(timeline, lg.get("on"), lg.get("at"), f"logo {n}")})
    for n, e in enumerate(plan.get("sfx", []), 1):
        out = to_out(timeline, e["on"], e.get("at"), f"sfx {n}") if e.get("on") is not None else float(e["at"])
        sfx.append({**e, "out": out, "gain_db": e.get("gain_db", SFX_DB)})

    big = [w for w in words if w.get("big")]
    if plan.get("auto_sfx", True):
        # a logo's own "sfx" (null = none) and "sfx_db" replace the default hit
        sfx += [{"file": lg.get("sfx", LOGO_SFX), "gain_db": lg.get("sfx_db", LOGO_SFX_DB),
                 "out": lg["out"] + LOGO_HIT, "auto": "logo hit"}
                for lg in logos if lg.get("sfx", LOGO_SFX)]
        sfx += [{"file": BIG_SFX, "gain_db": BIG_SFX_DB, "out": w["start"], "auto": "big word"} for w in big]
    tail_sfx, zooms, overlays = collect_events({}, list(tail))
    sfx += [{**e, "gain_db": e.get("gain_db", SFX_DB)} for e in tail_sfx]
    if card and card["sound"]:
        sfx.append({"file": card["sound"], "gain_db": card["gain_db"], "out": card["start"] + OUTRO_HIT,
                    "auto": "end card"})
    return {"cutaways": cutaways, "logos": logos, "sfx": sorted(sfx, key=lambda e: e["out"]), "big": big,
            "zooms": zooms, "overlays": overlays}


def build_captions(plan, timeline):
    """Caption words in output time for the voice + tail timeline: (raw words, words with big items merged)."""
    transcripts = {}
    if plan.get("captions", True):
        for src in sorted({t["src"] for t in timeline
                           if t["seg"].get("captions", not t["seg"].get("tease")) is not False
                           and not t["seg"].get("words")}):
            transcripts[src] = transcribe(src, plan.get("language", "nl"))
    words = caption_words(plan, timeline, transcripts)
    return words, mark_big(words, plan.get("big", []))


def unmatched_big(plan, marked):
    heard = {w["word"] for w in marked if w.get("big")}
    return [f'Big word "{p}" is never spoken in the captions.' for p in plan.get("big", []) if p not in heard]


def caption_opts(plan):
    """write_ass options: the plan, with the announcement caption height unless the plan sets its own."""
    return {**plan, "caption_y": plan.get("caption_y", CAPTION_Y)}


def warnings_for(plan, timeline, placed, total):
    """timeline: the voice segments. total includes tail and end card."""
    warn = []
    if total > MAX_TOTAL:
        warn.append(f"Total {total:.1f}s is over {MAX_TOTAL}s.")
    if plan.get("caption_y", CAPTION_Y) > H * 0.8:
        warn.append("caption_y is in the bottom 20% (TikTok UI).")
    voice_end = timeline[-1]["offset"] + timeline[-1]["dur"]
    for t in timeline:
        z = seg_zoom(t)
        if z and not (1.0 <= z["from"] <= 1.5 and 1.0 <= z["to"] <= 1.5):
            warn.append(f"Voice {t['i'] + 1}: zoom must stay between 1.0 and 1.5.")
        if not t["info"]["has_audio"]:
            warn.append(f"Voice {t['i'] + 1}: {t['src']} has no audio.")
    cutaways = sorted(placed["cutaways"], key=lambda c: c["out"])
    for c, nxt in zip(cutaways, cutaways[1:] + [None]):
        name = Path(c["src"]).name
        if c["out"] + c["dur"] > voice_end + SLACK:
            warn.append(f"Cutaway {c['n']} ({name}) runs past the end of the voice.")
        if c["info"]["duration"] is not None and c["from"] + c["dur"] > c["info"]["duration"] + 0.05:
            warn.append(f"Cutaway {c['n']} ({name}) needs {c['from'] + c['dur']:.1f}s but the file is "
                        f"{c['info']['duration']:.1f}s.")
        if "gain_db" in c and not c["info"]["has_audio"]:
            warn.append(f"Cutaway {c['n']} ({name}) has gain_db but no audio.")
        if nxt and c["out"] + c["dur"] > nxt["out"] + SLACK:
            warn.append(f"Cutaways {c['n']} and {nxt['n']} overlap.")
    for lg in placed["logos"]:
        name = Path(lg["file"]).name
        if not lg["info"].get("alpha"):
            warn.append(f"Logo {lg['n']} ({name}) has no alpha channel: slammed in it would be a box over the "
                        "picture. Use it as a cutaway instead, or pick a PNG/.mov with alpha.")
        if lg["out"] + lg["dur"] > voice_end + SLACK:
            warn.append(f"Logo {lg['n']} ({name}) runs past the end of the voice.")
    for c in plan.get("commands", []):
        if not c.get("done"):
            warn.append(f"Command \"{c.get('said', '')}\" has no \"done\": say what the plan does with it.")
    for e in placed["sfx"]:
        if not resolve(e["file"]).exists():
            warn.append(f"Missing file: {e['file']}")
        if not 0 <= e["out"] < total:
            warn.append(f"{e['file']} at {e['out']:.2f}s is outside the video.")
    return warn


def _name(src):
    """File name for a table cell (the folder is always inbox/ or sfx/)."""
    return Path(str(src)).name[-28:]


def _caps(chunks, i):
    return " | ".join(("[BIG] " + c[0]["word"]) if c[0].get("big") else " ".join(w["word"] for w in c)
                      for c in chunks if c[0]["seg"] == i)


def print_plan(plan, timeline, tail, placed, chunks, voice_total, total, card, warnings):
    """The cut plan: what the video does, in output time. Nothing is rendered from this."""
    print(f"\nCUT PLAN: {plan.get('name', '')}  (announcement)")
    if plan.get("big"):
        print(f"Big words: {', '.join(plan['big'])}  (key colour {plan.get('key_color', '#FFE600')})")
    print(f"Captions at y {caption_opts(plan)['caption_y']}")
    print(f"\n{'#':>3}  {'id':<10} {'output':<18} {'source':<28} {'source time':<17} what")
    for t in timeline:
        print(f"{t['i'] + 1:>3}  {str(t['id'] or '')[:10]:<10} "
              f"{fmt_time(t['offset'])}-{fmt_time(t['offset'] + t['dur'])}  {_name(t['src']):<28} "
              f"{fmt_time(t['start'])}-{fmt_time(t['end'])}  {t['seg'].get('note', '')}")
        z = seg_zoom(t)
        if z:
            print(f"       dynamic zoom {z['from']:.2f} -> {z['to']:.2f} (centre {z['fx']}, {z['fy']})")
        caps = _caps(chunks, t["i"])
        if caps:
            print("       captions: " + caps)

    commands = plan.get("commands", [])
    print("\nCOMMANDS (found in the recordings, never in the video)" if commands
          else "\nCOMMANDS: none in the plan")
    for c in commands:
        print(f"  {_name(c.get('src', '')):<28} {fmt_time(float(c.get('at', 0)))}  \"{c.get('said', '')}\""
              f"  -> {c.get('done') or '(not noted)'}")

    for c in sorted(placed["cutaways"], key=lambda c: c["out"]):
        audio = f"audio {c['gain_db']} dB" if "gain_db" in c else "muted"
        print(f"CUT   {fmt_time(c['out'])}-{fmt_time(c['out'] + c['dur'])}  cutaway {c['n']} on "
              f"{c.get('on')} @ {c.get('at', 'start')}  {_name(c['src'])} from {fmt_time(c['from'])}  "
              f"{c['layout']}, {audio}")
    for lg in sorted(placed["logos"], key=lambda lg: lg["out"]):
        alpha = "alpha" if lg["info"].get("alpha") else "NO ALPHA"
        print(f"LOGO  {fmt_time(lg['out'])}-{fmt_time(lg['out'] + lg['dur'])}  logo {lg['n']} on "
              f"{lg.get('on')} @ {lg.get('at', 'start')}  {_name(lg['file'])} ({alpha})  "
              f"{lg['width']}px at y {lg['y']}, bg {lg['bg'] or 'none'}")
    for w in placed["big"]:
        print(f"BIG   {fmt_time(w['start'])}-{fmt_time(w['end'])}  {w['word']}")
    for e in placed["sfx"]:
        print(f"SFX   {fmt_time(e['out'])}  {e['file']} ({e['gain_db']} dB)" + (f"  [{e['auto']}]" if e.get("auto") else ""))

    if tail:
        print(f"\nTAIL  {fmt_time(voice_total)}-{fmt_time(voice_total + sum(t['dur'] for t in tail))}")
        for k, t in enumerate(tail, 1):
            print(f"  T{k}  {fmt_time(t['offset'])}-{fmt_time(t['offset'] + t['dur'])}  {_name(t['src']):<28} "
                  f"{fmt_time(t['start'])}-{fmt_time(t['end'])}  {resolve_mode(t['seg'], t['info'])}"
                  f"  {t['seg'].get('note', '')}")
            caps = _caps(chunks, t["i"])
            if caps:
                print("       captions: " + caps)
    for z in placed["zooms"]:
        print(f"ZOOM  {fmt_time(z['out'])}  +{int(z.get('amount', 0.15) * 100)}% for {z.get('dur', 1.5)}s"
              f" ({z.get('target', 'face')})")
    for o in placed["overlays"]:
        print(f"OVER  {fmt_time(o['out'])}  {o['file']} for {o.get('dur', 1.5)}s")
    if card:
        print(f"END   {fmt_time(card['start'])}-{fmt_time(card['start'] + card['dur'])}  last frame blurred, "
              f"{CARD_TEXT} slams in" + (f", {card['sound']}" if card["sound"] else ""))
    tail_dur = sum(t["dur"] for t in tail)
    print(f"\nTotal: {total:.1f}s  (voice {voice_total:.1f}s + tail {tail_dur:.1f}s + end card "
          f"{card['dur'] if card else 0:.1f}s)")
    for w in warnings:
        print(f"WARNING: {w}")


def media_input(path, dur, start=None):
    """ffmpeg input args for dur seconds of a file: a still image loops, a gif plays on, a video starts at
    start (source seconds)."""
    ext = Path(str(path)).suffix.lower()
    if ext in STILL_EXTS:
        return ["-loop", "1", "-t", f"{dur:.3f}", "-i", path]
    if ext == ".gif":
        return ["-ignore_loop", "0", "-t", f"{dur:.3f}", "-i", path]
    return (["-ss", f"{start:.3f}"] if start else []) + ["-t", f"{dur:.3f}", "-i", path]


def segment_audio(t):
    """Voice/tail segment #i's audio -> [a{i}]: the first audio stream (OBS records the same track three
    times), short fades at the cuts; silence when the file has none."""
    i, d = t["i"], t["dur"]
    if not t["info"]["has_audio"]:
        return f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f}[a{i}]"
    g = float(t["seg"].get("gain_db", 0) or 0)
    vol = f"volume={g}dB," if g else ""
    return (f"[{i}:a:0]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,{vol}"
            f"afade=t=in:d={FADE},afade=t=out:st={max(d - FADE, 0):.3f}:d={FADE}[a{i}]")


def cover(k, item, cur, out):
    """Input #k (a cutaway: item with "from", "dur", "out", "layout", "info") laid out by segment_video and
    shown over [cur] from output time item["out"] for item["dur"] seconds -> [out]."""
    o, d = item["out"], item["dur"]
    seg = {**item, "start": item["from"], "end": item["from"] + d}
    return (f"{segment_video(k, item['info'], seg, out + 'v')};"
            f"[{out}v]setpts=PTS-STARTPTS+{o:.3f}/TB[{out}p];"
            f"[{cur}][{out}p]overlay=eof_action=pass:enable='between(t,{o:.3f},{o + d:.3f})'[{out}]")


def seg_zoom(t):
    """A voice segment's "zoom" (dynamic zoom: a slow eased push over the whole segment) with its length,
    or None. {"to": 1.15} by default starts from where the segment would sit anyway (1.08 on punch-in
    segments); "from", "fx", "fy" (zoom centre, 0-1; default the middle, 0.5, 0.5) are optional."""
    z = t["seg"].get("zoom")
    if not z:
        return None
    z = {"to": ZOOM_TO} if z is True else dict(z)
    return {"from": float(z.get("from", PUNCH if t["i"] % 2 == 1 else 1.0)), "to": float(z.get("to", ZOOM_TO)),
            "fx": float(z.get("fx", 0.5)), "fy": float(z.get("fy", ZOOM_FY)), "dur": t["dur"]}


def build_graph(plan, timeline, tail, total, placed, ass_path):
    """ffmpeg inputs + filter graph for the whole announcement -> (inputs, graph text with [vout]/[aout]).
    timeline: voice segments; tail: tail segments (input numbers follow the voice); placed: place()."""
    segs = timeline + list(tail)
    inputs, graph = [], []
    for t in segs:
        inputs += ["-ss", f"{t['start']:.3f}", "-t", f"{t['dur']:.3f}", "-i", t["path"]]
    focus = float((plan.get("camera") or {}).get("focus_x", 0.5))
    graph += [talking_head(t["i"], t["info"], focus, t["i"] % 2 == 1, f"v{t['i']}",
                          zoom=seg_zoom(t)) for t in timeline]
    graph += [segment_video(t["i"], t["info"], t["seg"], f"v{t['i']}") for t in tail]
    graph += [segment_audio(t) for t in segs]
    n = len(segs)
    graph.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")

    cur, k, sfx = "vc", n, list(placed["sfx"])
    for c in placed["cutaways"]:
        inputs += media_input(c["path"], c["dur"], c["from"])
        graph.append(cover(k, c, cur, f"cw{c['n']}"))
        if "gain_db" in c and c["info"]["has_audio"]:  # its own sound, quietly under the voice
            sfx.append({"file": c["src"], "skip": c["from"], "dur": c["dur"], "out": c["out"],
                        "gain_db": c["gain_db"]})
        cur, k = f"cw{c['n']}", k + 1
    for lg in placed["logos"]:
        ln = lg["n"]
        if lg["info"].get("alpha"):
            inputs += media_input(lg["path"], lg["dur"])
            graph.append(f"[{k}:v]format=rgba,scale={lg['width']}:-1,"
                         f"setpts=PTS-STARTPTS+{lg['out']:.3f}/TB[lg{ln}]")
            graph.append(logo_slam(cur, f"lg{ln}", lg["dur"], lg["width"], lg["y"], lg["bg"], f"vl{ln}",
                                   start=lg["out"]))
            cur = f"vl{ln}"
        else:  # no alpha: slammed in it would be a box, so it shows like a cutaway (warned in the cut plan)
            item = {**lg, "from": float(lg.get("from", 0)),
                    "layout": resolve_mode({"layout": lg.get("layout", CUTAWAY_LAYOUT)}, lg["info"])}
            inputs += media_input(lg["path"], lg["dur"], item["from"])
            graph.append(cover(k, item, cur, f"lc{ln}"))
            cur = f"lc{ln}"
        k += 1
    for j, o in enumerate(placed["overlays"]):  # the tail's overlays, as in render.py
        d = float(o.get("dur", 1.5))
        inputs += media_input(resolve(o["file"]), d)
        key = f"colorkey={o['key']}:0.3:0.1," if o.get("key") else ""
        x = o.get("x", "(main_w-overlay_w)/2")
        y = o.get("y", "(main_h-overlay_h)/2")
        graph.append(f"[{k}:v]{key}scale={o.get('width', 600)}:-2,format=rgba,"
                     f"setpts=PTS-STARTPTS+{o['out']:.3f}/TB[ov{j}]")
        graph.append(f"[{cur}][ov{j}]overlay=x={x}:y={y}:eof_action=pass:"
                     f"enable='between(t,{o['out']:.3f},{o['out'] + d:.3f})'[vo{j}]")
        cur, k = f"vo{j}", k + 1

    card = end_card(plan, sum(t["dur"] for t in segs))
    if card:  # hold the last frame, blurred (colour kept), under the twitch.tv slam (that is in the .ass)
        s = f"{card['start']:.3f}"
        graph.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={card['dur']:.3f},"
                     f"gblur=sigma={CARD_BLUR}:enable='gte(t,{s})'[vend]")
        cur = "vend"
    graph.append(f"[{cur}]ass=filename={filter_path(ass_path)}:fontsdir={filter_path(FONTS)},format=yuv420p[vout]")
    graph.append(f"[ac]apad=whole_dur={total:.3f}[acp]")
    mix_audio(graph, inputs, sorted(sfx, key=lambda e: e["out"]), k, total, "acp")
    return inputs, ";\n".join(graph)


def write_log(plan, timeline, tail, total, out, check, placed, card, note=None):
    """notes/clips/<name>.md (or `note`, a preview's stub): what went where, for feedback. A second render of the
    same note appends."""
    note = Path(note) if note else CLIP_NOTES / f"{plan['name']}.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today().isoformat()
    span = lambda a, d: f"{fmt_time(a)}-{fmt_time(a + d)}"  # noqa: E731
    rows = [f"| {t['i'] + 1} | {span(t['offset'], t['dur'])} | `{t['src']}` | {span(t['start'], t['dur'])} | "
            f"{t['seg'].get('note', '')} |" for t in timeline]
    rows += [f"| T{k} | {span(t['offset'], t['dur'])} | `{t['src']}` | {span(t['start'], t['dur'])} | "
             f"tail {t['seg'].get('note', '')} |" for k, t in enumerate(tail, 1)]
    if card:
        rows.append(f"| end | {span(card['start'], card['dur'])} | last frame | | blurred, {CARD_TEXT} |")
    cuts = "\n".join(f"- {span(c['out'], c['dur'])} `{rel(c['path'])}` from {fmt_time(c['from'])}, {c['layout']}, "
                     + (f"audio {c['gain_db']} dB" if "gain_db" in c else "muted")
                     + f" (on {c.get('on')} @ {c.get('at', 'start')})" for c in placed["cutaways"]) or "- none"
    logos = "\n".join(f"- {span(lg['out'], lg['dur'])} `{rel(lg['path'])}` {lg['width']}px at y {lg['y']}, "
                      f"bg {lg['bg'] or 'none'}"
                      + ("" if lg["info"].get("alpha") else ", no alpha: shown as a cutaway")
                      for lg in placed["logos"]) or "- none"
    commands = "\n".join(f"- `{c.get('src', '')}` {fmt_time(float(c.get('at', 0)))} \"{c.get('said', '')}\" -> "
                         f"{c.get('done') or '(not noted)'}" for c in plan.get("commands", [])) or "- none"
    sfx = "\n".join(f"- {fmt_time(e['out'])} `{e['file']}` ({e['gain_db']} dB)"
                    + (f" [{e['auto']}]" if e.get("auto") else "") for e in placed["sfx"]) or "- none"
    big = "\n".join(f"- {fmt_time(w['start'])} {w['word']}" for w in placed["big"]) or "- none"
    render = (f"## Render {today}\n\n- Output: `{rel(out)}`\n- Duration {check['duration']:.1f}s, "
              f"{check['width']}x{check['height']} @ {check['fps']:.0f} fps, "
              f"{check['lufs']} LUFS, peak {check['peak']} dBFS\n\n"
              f"### Plan\n\n```json\n{json.dumps(plan, ensure_ascii=False, indent=2)}\n```\n")
    if note.exists():
        with note.open("a", encoding="utf-8") as f:
            f.write("\n" + render)
        return note
    sources = sorted({t["src"] for t in timeline + list(tail)} | {rel(c["path"]) for c in placed["cutaways"]}
                     | {rel(lg["path"]) for lg in placed["logos"]})
    table = "\n".join(rows)
    note.write_text(f"""---
type: announcement
date: {today}
output: "{rel(out)}"
sources: [{", ".join(json.dumps(s) for s in sources)}]
duration: {total:.1f}
tags: [clip, announcement]
---
# {plan['name']}

Design: [[announcements-design]] · Rules: [[playbook]] · Lessons: [[lessons-learned]] · SFX: [[sfx-library]]

## Voice
| # | Output | Source | Source time | Note |
|---|---|---|---|---|
{table}

## Cutaways
{cuts}

## Logos
{logos}

## Commands
{commands}

## SFX
{sfx}

## Big words
{big}

## Feedback
- (to fill in)

{render}""", encoding="utf-8")
    return note


def deliver(master, name, preview=False, overwrite=False, export=export):
    """(out, stub | None, check): the next temp/previews/<name>-v<n>.mp4 and its stub with `preview`, else
    output/<name>.mp4 as today."""
    if preview:
        out, stub = preview_paths(name, temp_dir("previews"))
        return out, stub, export_to(master, out, export=export)
    out = next_output(name, overwrite)
    return out, None, export(master, out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    ap.add_argument("--dry", action="store_true", help="print the cut plan, don't render")
    ap.add_argument("--no-log", action="store_true", help="don't write a note in notes/clips/")
    ap.add_argument("--overwrite", action="store_true", help="replace output/<name>.mp4 if it exists")
    ap.add_argument("--preview", action="store_true",
                    help="render temp/previews/<name>-v<n>.mp4 + a log stub there (dashboard job), not output/")
    args = ap.parse_args()
    if args.preview and args.overwrite:
        ap.error("--preview cannot be combined with --overwrite")

    plan = load(args.plan)
    plan["name"] = slug(plan.get("name") or f"{datetime.date.today()}-announcement")
    timeline, voice_total = voice_timeline(plan)
    tail, tail_total = tail_timeline(plan, len(timeline), voice_total)
    card = end_card(plan, voice_total + tail_total)
    total = voice_total + tail_total + (card["dur"] if card else 0)

    words, marked = build_captions(plan, timeline + tail)
    placed = place(plan, timeline, marked, tail, card)
    warnings = warnings_for(plan, timeline, placed, total) + unmatched_big(plan, marked)
    print_plan(plan, timeline, tail, placed, chunk(marked), voice_total, total, card, warnings)
    if args.dry:
        return
    if not CAPTION_FONT_FILE.exists():
        sys.exit(f"Caption font missing: {rel(CAPTION_FONT_FILE)}")

    work = temp_dir("announce", plan["name"])
    ass = work / "captions.ass"
    write_ass(ass, words, total, plan.get("hook"), caption_opts(plan), {"start": card["start"], "y": card["y"]} if card else None)
    inputs, graph = build_graph(plan, timeline, tail, total, placed, ass)
    (work / "graph.txt").write_text(graph, encoding="utf-8")

    master = work / "master.mkv"
    render_master(inputs, work / "graph.txt", total, master)
    out, stub, check = deliver(master, plan["name"], args.preview, args.overwrite)

    print(f"\nDone: {rel(out)}  ({check['width']}x{check['height']}, {check['fps']:.0f} fps, "
          f"{check['duration']:.1f}s, {check['lufs']} LUFS, peak {check['peak']} dBFS)")
    if args.preview:   # the version stub next to the mp4; the dashboard reads the last line
        write_log(plan, timeline, tail, total, out, check, placed, card, note=stub)
        print(f"Preview: {out.name}")
        return
    if not args.no_log:
        print(f"Log note: {rel(write_log(plan, timeline, tail, total, out, check, placed, card))}")
    print(f"Reminder: inbox/ holds {folder_size(INBOX):.0f} MB and output/ {folder_size(OUTPUT):.0f} MB "
          "on OneDrive. Clear what you've posted.")


if __name__ == "__main__":
    main()
