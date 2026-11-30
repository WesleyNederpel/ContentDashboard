"""Render a vertical TikTok/Reels video from an edit plan (JSON). Plan format: notes/pipeline.md

    python scripts/render.py PLAN.json --dry    # print the cut plan only (transcribes for captions and cuts)
    python scripts/render.py PLAN.json          # render output/<name>.mp4 + log note in notes/clips/
    python scripts/render.py PLAN.json --preview  # dashboard job: temp\\previews\\<name>-v<n>.mp4 + stub note

Before the cuts: segment edges snap to gaps between spoken lines (plan "snap": false turns it off), and when
voices are saved (scripts/speakers.py enroll) captions take the colour of whoever speaks.
Steps: cut + vertical layout per segment -> concat -> overlays -> .ass captions/hook ->
clip audio compress/level -> SFX mix with ducking -> two-pass loudness (-14 LUFS) -> H.264/AAC.
A segment with "pov": "<friend>" (and the plan's "clip_url") shows that friend's own stream at the same moment
(scripts/pov.py: found, downloaded and synced in the dry run, cached for the render).
Every video ends with an outro (face freeze-frame + twitch.tv slam) unless the plan says "outro": false.
"""
import argparse
import datetime
import json
import os
import re
import sys

import chatbubble
import pov as povlib
import speakers
import voice
from captions import CAPTION_Y, OUTRO_HIT, SPEAKER_NEAR, _speaker_lines, caption_words, chunk, write_ass
from common import (CAPTION_FONT_FILE, CLIP_NOTES, FONTS, FPS, INBOX, OUTPUT, TARGET_LUFS, H, IMAGE_EXTS, W,
                    filter_path, fmt_time, load_plan, probe, rel, resolve, temp_dir)
from finish import export, mix_audio, next_output, render_master
from layout import friend_layout, outro_crop, outro_video, resolve_mode, segment_video
from library import licence_ok, music_row
from snap import remap_output_time, snap_segments
from transcribe import transcribe, words_of

# "tease" segment: convolution reverb with a synthetic room (decaying pink noise, different per channel)
TEASE_ROOM = 1.6
TEASE_WET_DB = 27.5         # the normalized room comes out ~30 dB down; this puts it ~2 dB under the voice
TEASE_FADE = 0.25        # the voice fades out before the cut; the reverb keeps ringing into it
GLARE = "overlays/LightGlare.mov"  # flash over the cut out of a tease (screen blend), with its shimmer sound
GLARE_CUT = 0.20         # cut where the glare turns from orange to diffuse red (matches the reference video)
GLARE_GAIN_DB = -10
LEAK_IN, LEAK_HOLD, LEAK_OUT = 0.07, 0.10, 0.10  # generated fallback when GLARE is missing (cut at end of hold)
# flashback (a tease later in the plan): water ripple over the cuts into and out of it instead of the glare
RIPPLE = 0.40            # seconds on each side of the cut; the waves peak on the cut
RIPPLE_AMP = 0.022       # peak displacement, as a fraction of the frame width
RIPPLE_WAVE = 0.11       # distance between rings, as a fraction of the frame width
RIPPLE_SPEED = 2.5       # rings per second moving outward
OUTRO_DUR = 1.0          # end card after the clip: hard cut to a face freeze-frame + twitch.tv slam
OUTRO_SOUND = "sfx/bankzitters-fart.mp3"
OUTRO_GAIN_DB = 4        # that file is soft (max -11 dBFS); +4 puts its peaks near the voice peaks
OUTRO_AUDIO_FADE = 0.12  # clip audio fades out this fast under the cut into the outro
MUSIC_VOLUME = -18       # dB, relative to the track levelled to TARGET_LUFS (Ruling D10)
MUSIC_FADE_IN, MUSIC_FADE_OUT = 0.5, 1.0
# "chat": a Twitch-style chat pop-up (scripts/chatbubble.py), centred (my feedback, 2026-11-28; at most 780 wide, so
# it stays left of TikTok's buttons) with its bottom at y 1370, above the captions: a wrapped one grows upward
CHAT_X, CHAT_Y, CHAT_DUR = "(main_w-overlay_w)/2", "1370-overlay_h", 3.0
CHAT_MANY_LINES = 4           # more lines than this: a warning (never cut)
CHAT_SOUND = {"file": "sfx/pop.mp3", "skip": 0.25, "gain_db": -8}
# frame 1 becomes a colour frame from after the opening tease: TikTok and Instagram show frame 1 as the cover, and a
# black-and-white tease made the profile grid grey (the user, 2026-11-29; notes/cover-frame-design.md)
COVER_AFTER_TEASE = 1.0  # seconds into the first segment after the tease (clear of the glare cut)
COVER_MAX = 8.0          # a later cover is clamped: the swap buffers every frame up to it


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:50] or "clip"


def music_for(plan, total):
    """(music dict for finish.mix_audio | None, warnings) for the plan's "music": {"file", "start", "volume"}.
    A track without a licence in notes/music-library.md is refused (dry-run and render alike)."""
    m = plan.get("music")
    if not m:
        return None, []
    file = m["file"]
    if not licence_ok(file):
        sys.exit(f"{file} has no licence in notes/music-library.md: only tracks with a licence that allows "
                 "social media use without attribution may be used (add <file>.licence.txt, then run "
                 "python scripts/library.py --music)")
    start = float(m.get("start", 0) or 0)
    volume = float(m.get("volume", MUSIC_VOLUME))
    row = music_row(file)
    lufs = row.get("lufs") if row else None
    gain = volume + (TARGET_LUFS - float(lufs)) if lufs is not None else volume
    left = probe(resolve(file))["duration"] - start
    end = min(total, left)
    warn = []
    if left < total:
        warn.append(f"music ends at {left:.1f}s, before the video ends ({total:.1f}s): it fades out there")
    return {"file": file, "start": start, "gain_db": gain, "end": end,
            "fade_in": MUSIC_FADE_IN, "fade_out": MUSIC_FADE_OUT}, warn


def preview_paths(name, folder=None):
    """(mp4, log stub) of the next preview version of a clip: 1 + the highest n of any <name>-v<n>.mp4,
    .part.mp4 or .md in the folder, so a version is never reused or overwritten."""
    folder = folder or temp_dir("previews")
    seen = re.compile(rf"^{re.escape(name)}-v(\d+)\.(?:mp4|part\.mp4|md)$")
    n = 1 + max((int(m.group(1)) for p in folder.iterdir() if (m := seen.match(p.name))), default=0)
    return folder / f"{name}-v{n}.mp4", folder / f"{name}-v{n}.md"


def export_to(master, out, export=export):
    """export() into <out stem>.part.mp4, renamed to out on success; a failure leaves no part file."""
    part = out.with_name(out.stem + ".part.mp4")
    try:
        check = export(master, part)
        os.replace(part, out)
        return check
    except BaseException:   # also SystemExit from common.run
        part.unlink(missing_ok=True)
        raise


def build_timeline(plan):
    timeline, off = [], 0.0
    for i, seg in enumerate(plan["segments"]):
        path = resolve(seg["src"])
        if not path.exists():
            sys.exit(f"Segment {i + 1}: file not found: {seg['src']}")
        info = probe(path)
        end = min(float(seg["end"]), info["duration"])
        start = float(seg["start"])
        if end - start <= 0.05:
            sys.exit(f"Segment {i + 1}: empty range {start}-{end}")
        seg = {**seg, "start": start, "end": end}
        timeline.append({"i": i, "src": rel(path), "path": path, "info": info, "seg": seg,
                         "start": start, "end": end, "offset": off, "dur": end - start})
        off += end - start
    return timeline, off


def cover_time(plan, timeline, total):
    """(output second of the frame that replaces frame 1, or None; warnings). Plan "cover": seconds, or false for
    none; default: COVER_AFTER_TEASE into the segment after an opening tease, inside that segment; no opening
    tease: None (frame 1 is in colour already)."""
    c = plan.get("cover")
    if c is False:
        return None, []
    one = 1 / FPS
    if c is None:
        if len(timeline) < 2 or not timeline[0]["seg"].get("tease"):
            return None, []
        first = timeline[1]
        t = min(first["offset"] + COVER_AFTER_TEASE, first["offset"] + first["dur"] - one)
    else:
        t = float(c)
    warn = []
    if t > COVER_MAX:
        warn.append(f"cover at {t:.2f}s is later than {COVER_MAX:.0f}s: clamped to {COVER_MAX:.0f}s")
        t = COVER_MAX
    if t > total - one:
        warn.append(f"cover at {t:.2f}s is past the end: clamped to the last frame")
        t = total - one
    return (t if t >= one else None), warn


def build_outro(plan, timeline, start):
    """End card after the clip (plan "outro", on by default; false skips it). "at" is the source time
    of the face frame, default the clip's last frame. The frame always comes from this plan's own
    clips, so no two videos share an outro picture."""
    o = plan.get("outro", True)
    if o is False:
        return None
    o = o if isinstance(o, dict) else {}
    last = timeline[-1]
    path = resolve(o["src"]) if o.get("src") else last["path"]
    same = [t for t in timeline if t["path"] == path]
    if not same:
        sys.exit(f"Outro: {o['src']} is not one of this plan's clips; the face frame must come from the clip itself.")
    info = same[-1]["info"]
    at = float(o.get("at", same[-1]["end"] - 1 / FPS))
    if not 0 <= at < info["duration"]:
        sys.exit(f"Outro: frame at {at}s is outside {rel(path)} ({info['duration']:.1f}s)")
    return {"src": rel(path), "path": path, "info": info, "at": at, "picked": "at" in o,
            "crop": outro_crop(o.get("crop"), same[-1]["seg"], info),
            "start": start, "dur": float(o.get("dur", OUTRO_DUR)),
            "sound": o.get("sound", OUTRO_SOUND), "gain_db": o.get("gain_db", OUTRO_GAIN_DB)}


def pop_ups(entries):
    """The chat pop-up entries of a "chat" list: only objects (a segment's "chat": [x, y, w, h] is the in-game
    chat box of the stacked layout, layout.chat_box)."""
    return [c for c in entries or [] if isinstance(c, dict)] if isinstance(entries, list) else []


def chat_events(entries):
    """The "chat" entries -> (overlays, sfx) in plan form ("at" as given): the bubble PNG (made or taken from
    the cache) at its natural width, plus the pop sound unless "sound": false."""
    overlays, sfx = [], []
    for c in pop_ups(entries):
        b = chatbubble.bubble(c["text"], c.get("width", chatbubble.MAX_WIDTH))
        overlays.append({"file": str(b["file"]), "at": c["at"], "dur": float(c.get("dur", CHAT_DUR)),
                         "x": c.get("x", CHAT_X), "y": c.get("y", CHAT_Y), "width": b["width"],
                         "chat": b["text"], "lines": b["lines"]})
        if c.get("sound", True) is not False:
            sfx.append({**CHAT_SOUND, "at": c["at"], "auto": "chat pop"})
    return overlays, sfx


def collect_events(plan, timeline):
    """SFX/zoom/overlays: inside a segment 'at' is source time, at plan level it is output time. A "chat"
    entry becomes an overlay (the bubble) and an SFX (the pop)."""
    sfx, zooms, overlays = [], [], []
    for t in timeline:
        to_out = lambda at: t["offset"] + float(at) - t["start"]  # noqa: E731
        chat_o, chat_s = chat_events(t["seg"].get("chat"))
        sfx += [{**e, "out": to_out(e["at"]), "seg": t["i"]} for e in t["seg"].get("sfx", []) + chat_s]
        zooms += [{**z, "out": to_out(z["at"]), "seg": t["i"]} for z in t["seg"].get("zoom", [])]
        overlays += [{**o, "out": to_out(o["at"]), "seg": t["i"]} for o in t["seg"].get("overlays", []) + chat_o]
    chat_o, chat_s = chat_events(plan.get("chat"))
    sfx += [{**e, "out": float(e["at"])} for e in plan.get("sfx", []) + chat_s]
    overlays += [{**o, "out": float(o["at"])} for o in plan.get("overlays", []) + chat_o]
    key = lambda e: e["out"]  # noqa: E731
    return sorted(sfx, key=key), sorted(zooms, key=key), sorted(overlays, key=key)


def warnings_for(plan, timeline, total, sfx, zooms, overlays):
    warn = []
    if total > 20:
        warn.append(f"Total {total:.1f}s is over 20s: fine when every scene is needed, cut anything that isn't.")
    if plan.get("caption_y", CAPTION_Y) > H * 0.8:
        warn.append("caption_y is in the bottom 20% (TikTok UI).")
    for e in sfx + overlays:
        what = event_label(e)
        if not resolve(e["file"]).exists():
            warn.append(f"Missing file: {what}")
        if not 0 <= e["out"] < total:
            warn.append(f"{what} at {e['out']:.2f}s is outside the video.")
        if len(e.get("lines") or []) > CHAT_MANY_LINES:
            warn.append(f'chat: "{e["chat"]}" takes {len(e["lines"])} lines: check it does not cover the action')
    for z in zooms:
        t = timeline[z["seg"]]
        if not t["start"] <= z["at"] < t["end"]:
            warn.append(f"Zoom at {z['at']}s is outside segment {z['seg'] + 1}.")
    return warn


def event_label(e):
    """How the cut plan names an sfx/overlay/chat entry: its file, or chat "<text>"."""
    if "text" in e and "file" not in e:
        return f'chat "{e["text"]}"'
    if "chat" in e:
        return f'chat "{e["chat"]}"'
    return e["file"]


def normalize_sources(plan):
    """Every segment's "src" becomes the project-relative path of its file, so one file is one key
    (transcripts, speakers, snapping and captions all look sources up by it)."""
    for seg in plan["segments"]:
        seg["src"] = rel(resolve(seg["src"]))
    if isinstance(plan.get("outro"), dict) and plan["outro"].get("src"):  # compared with the segments' files
        plan["outro"]["src"] = rel(resolve(plan["outro"]["src"]))


def wants_transcript(plan, seg):
    """Captions need one (unless the segment brings its own words), and so does snapping a non-tease segment."""
    if seg.get("words"):
        return False
    captions = plan.get("captions", True) and seg.get("captions", not seg.get("tease")) is not False
    snap = plan.get("snap") is not False and not seg.get("tease") and seg.get("snap") is not False
    return bool(captions or snap)


def transcribe_sources(plan):
    """{src: transcript} for the sources that need one: not tease, with audio (cached as always)."""
    out, skip = {}, set()
    for seg in plan["segments"]:
        src = seg["src"]
        if src in out or src in skip or not wants_transcript(plan, seg):
            continue
        path = resolve(src)
        if not path.exists() or not probe(path)["has_audio"]:  # build_timeline reports a missing file
            skip.add(src)
            continue
        out[src] = transcribe(src, plan.get("language", "nl"))
    return out


def identify_speakers(transcripts):
    """({src: lines from speakers.identify}, {name: colour}), or (None, {}) when there are no saved voices
    or no speaker model: then captions, cut plan and snapping behave as before."""
    friends = speakers.load_friends()
    known = speakers.voices(friends)
    if not known or not voice.available():
        return None, {}
    found = {src: speakers.identify(resolve(src), tr, known) for src, tr in transcripts.items()}
    return found, speakers.colors(friends)


def unknown_voices(timeline, found):
    """Unknown voices heard in the parts of the sources the plan uses (a plan override that names a line
    counts): [{"name", "src", "count", "first"}] with the sure lines only, since enroll can only learn those."""
    seen = {}
    for t in timeline:
        for x in _speaker_lines((found or {}).get(t["src"], []), t["seg"].get("speakers")):
            if (x["speaker"].startswith("unknown-") and x["sure"]
                    and x["end"] > t["start"] and x["start"] < t["end"]):
                seen.setdefault((t["src"], x["speaker"]), set()).add(x["start"])
    return [{"name": name, "src": src, "count": len(starts), "first": min(starts), "starts": sorted(starts)}
            for (src, name), starts in seen.items()]


def align_to_snapped_cuts(plan, before, timeline):
    """Snapping moved segment edges: keep the plan-level times in output time (top-level "sfx" and
    "overlays"/"chat" "at", "hook_dur") on the cut or content they were placed on, in place. `before` is a copy of
    the segments from before snapping, `timeline` the one built after. Returns WARNING lines for sfx/overlays
    inside a segment (source time) that the new edges now leave outside it. Does nothing when no edge moved."""
    if all(float(b["start"]) == t["start"] and float(b["end"]) == t["end"] for b, t in zip(before, timeline)):
        return []
    old, _ = build_timeline({**plan, "segments": before})
    to_new = lambda at: remap_output_time(at, old, timeline)  # noqa: E731
    for key in ("sfx", "overlays", "chat"):
        if plan.get(key):
            plan[key] = [{**e, "at": to_new(e["at"])} if isinstance(e, dict) else e for e in plan[key]]
    if plan.get("hook_dur"):
        plan["hook_dur"] = to_new(plan["hook_dur"])
    warn = []
    for o, t in zip(old, timeline):
        for key in ("sfx", "overlays", "chat"):
            for e in pop_ups(t["seg"].get(key)) if key == "chat" else t["seg"].get(key, []):
                at = float(e["at"])
                if o["start"] <= at < o["end"] and not t["start"] <= at < t["end"]:
                    warn.append(f"WARNING: seg {t['i'] + 1} {event_label(e)} at {at:.2f}s is outside the segment "
                                f"after snapping ({t['start']:.2f}-{t['end']:.2f}), so it plays in another segment")
    return warn


def override_warnings(timeline, found):
    """A segment's "speakers" time that matches no identified line is ignored: say so."""
    out = []
    for t in timeline:
        lines = (found or {}).get(t["src"], [])
        for at in t["seg"].get("speakers") or {}:
            if not any(abs(x["start"] - float(at)) <= SPEAKER_NEAR for x in lines):
                out.append(f"WARNING: segment {t['i'] + 1} speakers override at {at} matches no line")
    return out


def speaker_tag(c):
    """'[name] ' before a caption chunk, '[name?] ' when the voice is a guess, '' without a speaker."""
    name = c[0].get("speaker")
    if not name:
        return ""
    return f"[{name}{'' if all(w.get('sure', True) for w in c) else '?'}] "


def print_plan(plan, timeline, total, chunks, sfx, zooms, overlays, outro=None, snaps=None, unknown=None,
               music=None, music_warnings=None, pov=None, cover=None, cover_warnings=None):
    """snaps: the cut-plan lines of snap.snap_segments (plus warnings); unknown: unknown_voices();
    music/music_warnings: music_for(); pov: pov.prepare() (segments carry t["pov"])."""
    print(f"\nCUT PLAN: {plan.get('name', '')}")
    print(f"Hook: \"{plan.get('hook', '')}\"\n")
    print(f"{'#':>2}  {'output':<17} {'source':<28} {'source time':<17} {'layout':<8} what")
    for t in timeline:
        print(f"{t['i'] + 1:>2}  {fmt_time(t['offset'])}-{fmt_time(t['offset'] + t['dur'])}  "
              f"{t['src'][-28:]:<28} {fmt_time(t['start'])}-{fmt_time(t['end'])}  "
              f"{resolve_mode(t['seg'], t['info']):<8} {t['seg'].get('note', '')}")
        if t.get("pov"):
            print(f"      POV {t['pov']['friend']} ({'their' if t['pov']['audio'] == 'pov' else 'my'} audio, "
                  f"offset {t['pov']['offset']:.2f} s)")
        if t["seg"].get("brighten"):
            print(f"      brighten {t['seg']['brighten']}")
        if t["seg"].get("tease"):
            print("      tease: black and white + reverb, no captions, "
                  + ("flashback: ripple on the cut into it and out of it" if t["offset"] > 0
                     else "light leak into the next segment"))
        caps = [speaker_tag(c) + " ".join(w["word"] for w in c) for c in chunks if c[0]["seg"] == t["i"]]
        if caps:
            print("      captions: " + " | ".join(caps))
    if outro:
        pick = "" if outro["picked"] else "  <- last frame; pick a funny face with \"outro\": {\"at\": ...}"
        print(f"OUT  {fmt_time(outro['start'])}-{fmt_time(total)}  {outro['src'][-28:]:<28} "
              f"{fmt_time(outro['at'])} frame   crop {outro['crop']}, twitch.tv slam{pick}")
    if cover is not None:
        print(f"COVER  {fmt_time(cover)}  frame 1 shows this frame (the TikTok/Instagram cover)")
    for w in cover_warnings or []:
        print(f"WARNING: {w}")
    for z in zooms:
        print(f"ZOOM  {fmt_time(z['out'])}  +{int(z.get('amount', 0.15) * 100)}% for {z.get('dur', 1.5)}s"
              f" ({z.get('target', 'face')})")
    for e in sfx:
        print(f"SFX   {fmt_time(e['out'])}  {e['file']} ({e.get('gain_db', -4)} dB)")
    for o in overlays:
        if "chat" in o:
            print(f"CHAT  {fmt_time(o['out'])}  \"{o['chat']}\" for {o['dur']:g}s")
        else:
            print(f"OVER  {fmt_time(o['out'])}  {o['file']} for {o.get('dur', 1.5)}s")
    if music:
        row = music_row(music["file"]) or {}
        print(f"MUSIC {music['file']} from {music['start']:g}s, {plan['music'].get('volume', MUSIC_VOLUME)} dB "
              f"({music['gain_db']:.1f} after levelling), licence: {row.get('licence', '')}")
    if plan.get("sound_tip"):
        print(f"SOUND TIP: {plan['sound_tip']}")
    snaps = snaps or []
    for x in snaps:
        if not x.startswith("WARNING"):
            print(f"SNAP  {x}")
    for x in (pov or {}).get("lines", []):
        print(x)
    for u in unknown or []:  # enroll builds the voiceprint from every line given: list all the sure ones
        lines = " ".join(f"{x:.1f}" for x in u.get("starts") or [u["first"]])
        print(f"VOICE  {u['name']} ({u['count']} line{'' if u['count'] == 1 else 's'}, "
              f"first at {fmt_time(u['first'])}): save with speakers.py enroll <name> \"{u['src']}\" "
              f"--lines {lines}")
    posts = post_lines(plan)
    for x in posts:
        if not x.startswith("WARNING"):
            print(x)
    print(f"\nTotal: {total:.1f}s")
    for x in posts:
        if x.startswith("WARNING"):
            print(x)
    for w in warnings_for(plan, timeline, total, sfx, zooms, overlays):
        print(f"WARNING: {w}")
    for w in music_warnings or []:
        print(f"WARNING: {w}")
    for w in (pov or {}).get("warnings", []):
        print(f"WARNING: {w}")
    for x in snaps:
        if x.startswith("WARNING"):
            print(x)


def post_lines(plan):
    """The plan's post block (caption, title, game for the posting queue) as cut-plan lines. Warnings only: the
    queue adds a missing #wesleynederpel or game tag itself and flags the caption for a check."""
    post = plan.get("post")
    if not isinstance(post, dict):
        return ["WARNING: post: no post block: the queue falls back to the hook"]
    out = []
    if post.get("caption"):
        out.append(f"POST  caption: {post['caption']}")
    own = post.get("captions") if isinstance(post.get("captions"), dict) else {}
    for platform, text in own.items():
        if platform in ("tiktok", "youtube", "instagram"):
            out.append(f"POST  {platform} caption: {text}")
        else:
            out.append(f"WARNING: post: captions.{platform} is no platform (tiktok, youtube, instagram)")
    head = [f"title: {post['title']}"] if post.get("title") else []
    if post.get("game"):
        head.append(f"game: {post['game']}")
    if head:
        out.append("POST  " + " | ".join(head))
    if "#wesleynederpel" not in str(post.get("caption") or "").lower().split():
        out.append("WARNING: post: the caption has no #wesleynederpel")
    if not post.get("game"):
        out.append("WARNING: post: no game (the queue adds the game hashtag from it)")
    return out


def tease_audio(i, d):
    """Input #i's audio, faded out before the cut and drowned in reverb -> [a{i}]."""
    room = TEASE_ROOM
    ir = "".join(f"anoisesrc=d={room}:c=pink:r=48000:seed={s},highpass=f=250,lowpass=f=4500,"
                 f"afade=t=out:d={room}:curve=exp[ir{i}{s}];" for s in (1, 2))
    return (f"{ir}[ir{i}1][ir{i}2]join=inputs=2:channel_layout=stereo[ir{i}];"
            f"[{i}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,"
            f"afade=t=out:st={max(d - TEASE_FADE, 0):.3f}:d={TEASE_FADE - 0.03:.3f},asplit[td{i}][tw{i}];"
            f"[tw{i}][ir{i}]afir=irnorm=1,volume={TEASE_WET_DB}dB[tr{i}];"
            f"[td{i}][tr{i}]amix=inputs=2:normalize=0:duration=first,atrim=0:{d:.3f},"
            f"afade=t=in:d=0.015,afade=t=out:st={max(d - 0.03, 0):.3f}:d=0.03[a{i}]")


def light_leak(cur, cut, out, glare_input=None):
    """Light flash screened over [cur], the cut hidden at its brightest. Uses overlays/LightGlare.mov
    (input #glare_input) when present, else a generated warm red-orange-yellow glow."""
    if glare_input is not None:
        start = max(cut - GLARE_CUT, 0)
        flash = f"[{glare_input}:v]fps={FPS},scale={W}:{H},setsar=1"
    else:
        start = max(cut - LEAK_IN - LEAK_HOLD, 0)
        d = LEAK_IN + LEAK_HOLD + LEAK_OUT
        flash = (f"gradients=s={W}x{H}:r={FPS}:d={d:.3f}:type=radial:nb_colors=3:speed=0.02:"
                 f"c0=0xFFF0B0:c1=0xFF8C1A:c2=0xD81000:x0={W // 4}:y0={H * 3 // 5}:x1={W}:y1=0,"
                 f"fade=t=in:d={LEAK_IN:.3f},fade=t=out:st={LEAK_IN + LEAK_HOLD:.3f}:d={LEAK_OUT:.3f}")
    return (f"{flash},tpad=start_duration={start:.3f}:stop_mode=add:stop_duration=600:color=black,"
            f"format=gbrp[{out}g];"
            f"[{cur}]format=gbrp[{out}v];[{out}v][{out}g]blend=all_mode=screen:shortest=1,format=yuv420p[{out}]")


def ripple(cur, cut, out):
    """Concentric water ripple over [cur] from cut-RIPPLE to cut+RIPPLE, strongest on the cut.
    Only that window goes through geq (slow); the rest is passed through untouched."""
    a, b = max(cut - RIPPLE, 0), cut + RIPPLE
    # st(0): distance to the centre; st(1): displacement per pixel of distance (envelope 0 -> 1 on the cut -> 0)
    expr = (f"st(0,hypot(X-W/2,Y-H/2)+1);"
            f"st(1,{RIPPLE_AMP}*W*sin(PI*T/{b - a:.3f})*sin(2*PI*(ld(0)/({RIPPLE_WAVE}*W)-{RIPPLE_SPEED}*T))/ld(0));"
            f"p(X+ld(1)*(X-W/2),Y+ld(1)*(Y-H/2))")
    head = f"[{out}a]trim=end={a:.3f},setpts=PTS-STARTPTS[{out}0];" if a > 0 else f"[{out}a]nullsink;"
    parts = f"[{out}0][{out}1][{out}2]concat=n=3" if a > 0 else f"[{out}1][{out}2]concat=n=2"
    return (f"[{cur}]split=3[{out}a][{out}b][{out}c];{head}"
            f"[{out}b]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,"
            f"geq=lum='{expr}':cb='{expr}':cr='{expr}'[{out}1];"
            f"[{out}c]trim=start={b:.3f},setpts=PTS-STARTPTS[{out}2];"
            f"{parts}:v=1:a=0[{out}]")


POV_SEG_KEYS = ("facecam", "gameplay", "hide", "chat", "face_height", "focus_x")  # my clip's boxes, not theirs


def pov_inputs(timeline, outro):
    """{timeline index: ffmpeg input number} for the POV segments: right after the segments and the outro."""
    first = len(timeline) + (1 if outro else 0)
    return {t["i"]: first + j for j, t in enumerate(x for x in timeline if x.get("pov"))}


def build_graph(plan, timeline, total, ass_path, sfx, overlays, outro=None, music=None, cover=None):
    inputs = []
    for t in timeline:
        inputs += ["-ss", f"{t['start']:.3f}", "-t", f"{t['dur']:.3f}", "-i", t["path"]]
    povs = pov_inputs(timeline, outro)
    graph = []
    for t in timeline:
        if t["i"] in povs:   # the friend's view: their file, their stacked layout, my segment's other settings
            seg = {k: v for k, v in t["seg"].items() if k not in POV_SEG_KEYS}
            graph.append(segment_video(povs[t["i"]], t["pov"]["info"], seg, f"v{t['i']}", layout=t["pov"]["layout"]))
        else:
            graph.append(segment_video(t["i"], t["info"], t["seg"], f"v{t['i']}"))
    for t in timeline:
        i, d = t["i"], t["dur"]
        fo = OUTRO_AUDIO_FADE if outro and t is timeline[-1] else 0.015
        g = float(t["seg"].get("gain_db", 0) or 0)  # e.g. lift quiet game dialogue before the voice chain
        vol = f"volume={g}dB," if g else ""
        their = t["i"] in povs and t["pov"]["audio"] == "pov" and t["pov"]["info"]["has_audio"]
        if their:
            graph.append(f"[{povs[i]}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,{vol}"
                         f"afade=t=in:d=0.015,afade=t=out:st={max(d - fo, 0):.3f}:d={fo:.3f}[a{i}]")
        elif t["info"]["has_audio"] and t["seg"].get("tease"):
            graph.append(tease_audio(i, d))
        elif t["info"]["has_audio"]:
            graph.append(f"[{i}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,{vol}"
                         f"afade=t=in:d=0.015,afade=t=out:st={max(d - fo, 0):.3f}:d={fo:.3f}[a{i}]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f}[a{i}]")
    n = len(timeline)
    if outro:  # one more concat segment: the freeze-frame, silent (its sound is an SFX)
        inputs += ["-ss", f"{outro['at']:.3f}", "-t", "0.5", "-i", outro["path"]]
        graph.append(outro_video(n, outro["crop"], outro["dur"], f"v{n}"))
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={outro['dur']:.3f}[a{n}]")
        n += 1
    for t in timeline:
        if t["i"] in povs:
            inputs += ["-ss", f"{t['start'] + t['pov']['offset']:.3f}", "-t", f"{t['dur']:.3f}", "-i", t["pov"]["path"]]
    graph.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")

    cur, k = "vc", n + len(povs)
    glare = resolve(GLARE)
    # glare over the cut out of an opening tease (foreshadowing); a tease later in the plan is a flashback
    # and gets a ripple on the cut into it and out of it
    flashbacks = [t for t in timeline if t["seg"].get("tease") and t["offset"] > 0]
    ripples = [(t["offset"], f"rpi{t['i']}") for t in flashbacks]
    ripples += [(t["offset"] + t["dur"], f"rp{t['i']}") for t in flashbacks if t is not timeline[-1]]
    for cut, label in sorted(ripples):
        graph.append(ripple(cur, cut, label))
        cur = label
    leaks = [(t["offset"] + t["dur"], f"lk{t['i']}") for t in timeline[:-1]
             if t["seg"].get("tease") and t not in flashbacks]
    for cut, label in sorted(leaks):
        if glare.exists():
            inputs += ["-i", glare]
            graph.append(light_leak(cur, cut, label, k))
            sfx = sfx + [{"file": GLARE, "out": max(cut - GLARE_CUT, 0), "gain_db": GLARE_GAIN_DB}]
            k += 1
        else:
            graph.append(light_leak(cur, cut, label))
        cur = label
    for j, o in enumerate(overlays):
        f = resolve(o["file"])
        d = float(o.get("dur", 1.5))
        if f.suffix.lower() == ".gif":
            inputs += ["-ignore_loop", "0", "-t", f"{d:.3f}", "-i", f]
        elif f.suffix.lower() in IMAGE_EXTS:
            inputs += ["-loop", "1", "-t", f"{d:.3f}", "-i", f]
        else:
            inputs += ["-t", f"{d:.3f}", "-i", f]
        key = f"colorkey={o['key']}:0.3:0.1," if o.get("key") else ""
        x = o.get("x", "(main_w-overlay_w)/2")
        y = o.get("y", "(main_h-overlay_h)/2")
        graph.append(f"[{k}:v]{key}scale={o.get('width', 600)}:-2,format=rgba,"
                     f"setpts=PTS-STARTPTS+{o['out']:.3f}/TB[ov{j}]")
        graph.append(f"[{cur}][ov{j}]overlay=x={x}:y={y}:eof_action=pass:"
                     f"enable='between(t,{o['out']:.3f},{o['out'] + d:.3f})'[vo{j}]")
        cur, k = f"vo{j}", k + 1

    fade = float(plan.get("fade_out", 0) or 0)
    vfade = f",fade=t=out:st={total - fade:.3f}:d={fade:.3f}" if fade else ""
    afade = f",afade=t=out:st={total - fade:.3f}:d={fade:.3f}" if fade else ""
    graph.append(f"[{cur}]ass=filename={filter_path(ass_path)}:fontsdir={filter_path(FONTS)}"
                 f"{vfade},format=yuv420p[{'vfin' if cover is not None else 'vout'}]")
    if cover is not None:   # frame 1 = the frame at `cover`; the rest from frame 2, so the length stays the same
        n = round(cover * FPS)
        graph.append(f"[vfin]split[cvm][cvc];[cvc]trim=start_frame={n}:end_frame={n + 1},setpts=PTS-STARTPTS[cvf];"
                     f"[cvm]trim=start_frame=1,setpts=PTS-STARTPTS[cvr];[cvf][cvr]concat=n=2:v=1:a=0[vout]")

    mix_audio(graph, inputs, sfx, k, total, "ac", afade, music)
    return inputs, ";\n".join(graph)


def write_log(plan, timeline, total, out, check, sfx, zooms, outro=None, note=None, cover=None):
    note = note or CLIP_NOTES / f"{plan['name']}.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today().isoformat()
    cuts = "\n".join(
        f"| {t['i'] + 1} | {fmt_time(t['offset'])}-{fmt_time(t['offset'] + t['dur'])} | `{t['src']}` | "
        f"{fmt_time(t['start'])}-{fmt_time(t['end'])} | {t['seg'].get('note', '')} |" for t in timeline)
    if outro:
        cuts += (f"\n| outro | {fmt_time(outro['start'])}-{fmt_time(total)} | `{outro['src']}` | "
                 f"{fmt_time(outro['at'])} | face freeze, crop {outro['crop']} |")
    sfx_lines = "\n".join(f"- {fmt_time(e['out'])} `{e['file']}` ({e.get('gain_db', -4)} dB)"
                          for e in sfx) or "- none"
    zoom_lines = "\n".join(f"- {fmt_time(z['out'])} +{int(z.get('amount', 0.15) * 100)}%"
                           for z in zooms) or "- none"
    render = (f"## Render {today}\n\n- Output: `{rel(out)}`\n- Duration {check['duration']:.1f}s, "
              f"{check['width']}x{check['height']} @ {check['fps']:.0f} fps, "
              f"{check['lufs']} LUFS, peak {check['peak']} dBFS\n\n"
              f"### Plan\n\n```json\n{json.dumps(plan, ensure_ascii=False, indent=2)}\n```\n")
    if note.exists():
        with note.open("a", encoding="utf-8") as f:
            f.write("\n" + render)
        return note
    sources = sorted({t["src"] for t in timeline})
    origin = ""   # a stream clip's origin, for the stream state and the estimate check (stream quoted: Part C)
    if plan.get("stream"):
        origin += f"stream: {json.dumps(str(plan['stream']))}\n"
    if plan.get("candidate"):
        origin += f"candidate: {plan['candidate']}\n"
    if plan.get("sound_tip"):
        origin += f"sound_tip: {json.dumps(plan['sound_tip'], ensure_ascii=False)}\n"
    note.write_text(f"""---
type: clip-log
date: {today}
output: {json.dumps(rel(out))}
sources: [{", ".join(json.dumps(s) for s in sources)}]
hook: {json.dumps(plan.get('hook', ''), ensure_ascii=False)}
duration: {total:.1f}
{f"cover: {cover:.2f}{chr(10)}" if cover is not None else ""}{origin}tags: [clip]
---
# {plan['name']}

Rules: [[playbook]] · Lessons: [[lessons-learned]] · SFX: [[sfx-library]]

## Hook
{plan.get('hook', '')}

## Cuts
| # | Output | Source | Source time | What |
|---|---|---|---|---|
{cuts}

## SFX
{sfx_lines}

## Zooms
{zoom_lines}

## Feedback
- (to fill in)

{render}""", encoding="utf-8")
    return note


def attach_pov(timeline, pov):
    """Put pov.prepare's covered segments on the timeline (t["pov"]); {friend: file} for friends without a
    stacked layout in notes/friends.md."""
    if not pov["segments"]:
        return {}
    friends = speakers.load_friends()
    missing = {}
    for i, p in sorted(pov["segments"].items()):
        layout = friend_layout(friends.get(p["friend"]))
        if not layout:
            missing.setdefault(p["friend"], p["path"])
        timeline[i]["pov"] = {**p, "info": probe(p["path"]), "layout": layout}
    return missing


def folder_size(d):
    return sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / 1e6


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

    plan = load_plan(args.plan)
    plan["name"] = slug(plan.get("name") or f"{datetime.date.today()}-{plan.get('hook', 'clip')}")
    if not CAPTION_FONT_FILE.exists():
        sys.exit(f"Caption font missing: {rel(CAPTION_FONT_FILE)}")
    normalize_sources(plan)
    transcripts = transcribe_sources(plan)
    found, colors = identify_speakers(transcripts)
    before = [dict(seg) for seg in plan["segments"]]
    snaps = snap_segments(plan["segments"], {src: words_of(tr) for src, tr in transcripts.items()}, found,
                          enabled=plan.get("snap") is not False)
    timeline, total = build_timeline(plan)
    snaps += align_to_snapped_cuts(plan, before, timeline)  # top-level sfx/overlays/hook_dur stay on their cuts
    pov = povlib.prepare(plan, found)   # after snapping: the segment edges are final
    no_layout = attach_pov(timeline, pov)
    outro = build_outro(plan, timeline, total)
    sfx, zooms, overlays = collect_events(plan, timeline)
    if outro:
        total += outro["dur"]
        if outro["sound"]:
            sfx = sorted(sfx + [{"file": outro["sound"], "out": outro["start"] + OUTRO_HIT,
                                 "gain_db": outro["gain_db"]}], key=lambda e: e["out"])

    # transcripts may exist for snapping only: plan-level "captions": false means no captions at all
    captions_on = plan.get("captions", True)
    words = caption_words(plan, timeline, transcripts if captions_on else {}, found if captions_on else None)
    music, music_warn = music_for(plan, total)
    cover, cover_warn = cover_time(plan, timeline, total)
    print_plan(plan, timeline, total, chunk(words), sfx, zooms, overlays, outro,
               snaps + override_warnings(timeline, found), unknown_voices(timeline, found), music, music_warn, pov,
               cover, cover_warn)
    if no_layout:
        friend, path = next(iter(no_layout.items()))
        sys.exit(f"{friend} has no stacked layout in notes/friends.md: measure it with "
                 f"python scripts/preview.py \"{path}\" --t 5 --grid --friend {friend}")
    if args.dry:
        return

    work = temp_dir("render", plan["name"])
    ass = work / "captions.ass"
    write_ass(ass, words, total, plan.get("hook"), {**plan, "speaker_colors": colors}, outro)
    inputs, graph = build_graph(plan, timeline, total, ass, sfx, overlays, outro, music, cover)
    (work / "graph.txt").write_text(graph, encoding="utf-8")

    master = work / "master.mkv"
    render_master(inputs, work / "graph.txt", total, master)
    if args.preview:
        out, stub = preview_paths(plan["name"])
        check = export_to(master, out)
    else:
        out = next_output(plan["name"], args.overwrite)
        check = export(master, out)

    print(f"\nDone: {rel(out)}  ({check['width']}x{check['height']}, {check['fps']:.0f} fps, "
          f"{check['duration']:.1f}s, {check['lufs']} LUFS, peak {check['peak']} dBFS)")
    if args.preview:   # the version stub next to the mp4; the dashboard reads the last line
        write_log(plan, timeline, total, out, check, sfx, zooms, outro, note=stub, cover=cover)
        print(f"Preview: {out.name}")
        return
    if not args.no_log:
        print(f"Log note: {rel(write_log(plan, timeline, total, out, check, sfx, zooms, outro, cover=cover))}")
    print(f"Reminder: inbox/ holds {folder_size(INBOX):.0f} MB and output/ {folder_size(OUTPUT):.0f} MB "
          "on OneDrive. Clear what you've posted.")


if __name__ == "__main__":
    main()
