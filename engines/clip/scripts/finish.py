"""Shared finishing steps for render.py and the announcement renderer: voice chain, SFX mix with
ducking, master render, two-pass loudness (-14 LUFS), H.264/AAC export and verification."""
import json
import re

from common import (FFMPEG, FPS, OUTPUT, TARGET_LUFS, TARGET_TP, probe, resolve, run)

DUCK = "threshold=0.05:ratio=1.3:attack=5:release=250"  # ~4-5 dB dip under a typical SFX
MUSIC_DUCK = "threshold=0.05:ratio=8:attack=20:release=400"  # the music bed dips hard under the voice
VOICE = ("highpass=f=70,acompressor=threshold=0.063:ratio=3:attack=5:release=120:makeup=2,"
         "dynaudnorm=f=200:g=11:p=0.9:m=8")


def mix_audio(graph, inputs, sfx, k, total, voice="ac", afade="", music=None):
    """Append the voice chain on [voice], the music bed, the SFX inputs/bus with ducking and the final [aout]
    to graph. sfx: [{"file", "out" (output seconds), "gain_db", "skip", "dur"}]; k: next free input index.
    music: render.music_for's dict; its input goes first (index k), the SFX follow.
    Returns the next free input index."""
    graph.append(f"[{voice}]{VOICE}[voice]")
    base = "voice"
    if music:
        inputs += ["-i", resolve(music["file"])]
        end = float(music["end"])
        # padded AND trimmed to exactly the voice's length: a bus longer or shorter than the voice makes
        # sidechaincompress/amix spin or drop the audio (same as the SFX bus below)
        graph.append(f"[{k}:a]atrim=start={float(music['start']):.3f},asetpts=PTS-STARTPTS,"
                     f"aformat=sample_rates=48000:channel_layouts=stereo,volume={music['gain_db']:.2f}dB,"
                     f"afade=t=in:d={music['fade_in']},afade=t=out:st={max(end - music['fade_out'], 0):.3f}:"
                     f"d={music['fade_out']},apad=whole_dur={total:.3f},atrim=0:{total:.3f}[mus]")
        graph.append("[voice]asplit=2[vkey][vbed]")
        graph.append(f"[mus][vkey]sidechaincompress={MUSIC_DUCK}[musd]")
        graph.append("[vbed][musd]amix=inputs=2:normalize=0:duration=first[bed]")
        base = "bed"
        k += 1
    if sfx:
        labels = []
        for j, e in enumerate(sfx):
            skip = float(e.get("skip", 0) or 0)  # cut this much off the start (e.g. to end a riser on a cut)
            trim = f"atrim=start={skip:.3f},asetpts=PTS-STARTPTS," if skip else ""
            if e.get("dur"):  # keep only this many seconds after the skip
                trim += f"atrim=end={float(e['dur']):.3f},asetpts=PTS-STARTPTS,"
            inputs += ["-i", resolve(e["file"])]
            ms = int(round(e["out"] * 1000))
            # pad every SFX to the full length: if the first amix input ends before the others,
            # sidechaincompress stops early and the whole video loses its audio after that point
            # asetpts after adelay: ffmpeg 9 leaves frames without timestamps when the input was skipped
            # into, and the atrim on the bus then drops most of the audio
            graph.append(f"[{k}:a]{trim}aformat=sample_rates=48000:channel_layouts=stereo,"
                         f"volume={e.get('gain_db', -4)}dB,adelay=delays={ms}:all=1,asetpts=N/SR/TB,"
                         f"apad=whole_dur={total:.3f}[sx{j}]")
            labels.append(f"[sx{j}]")
            k += 1
        mix = f"amix=inputs={len(labels)}:normalize=0:duration=longest," if len(labels) > 1 else ""
        # the SFX bus must be exactly as long as the voice, or sidechaincompress/amix spin forever
        graph.append("".join(labels) + f"{mix}apad=whole_dur={total:.3f},atrim=0:{total:.3f},"
                     "asplit=2[sfxsc][sfxmix]")
        graph.append(f"[{base}][sfxsc]sidechaincompress={DUCK}[duck]")
        graph.append(f"[duck][sfxmix]amix=inputs=2:normalize=0:duration=first{afade}[aout]")
    else:
        graph.append(f"[{base}]anull{afade}[aout]")
    return k


def render_master(inputs, graph_file, total, master):
    """ffmpeg: inputs + filter graph file -> lossless-audio master (.mkv) with [vout]/[aout]."""
    print("\nRendering video ...", flush=True)
    run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-stats", *inputs,
         "-/filter_complex", graph_file, "-map", "[vout]", "-map", "[aout]",
         "-map_chapters", "-1",  # an SFX file's chapters would become a text track in the mp4
         "-t", f"{total:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "slow", "-crf", "18",
         "-profile:v", "high", "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-colorspace", "bt709", "-c:a", "pcm_f32le", "-ar", "48000", master])


def next_output(name, overwrite):
    """output/<name>.mp4, or <name>-v2, -v3 ... if it exists (unless overwrite)."""
    OUTPUT.mkdir(exist_ok=True)
    out = OUTPUT / f"{name}.mp4"
    n = 2
    while out.exists() and not overwrite:
        out = OUTPUT / f"{name}-v{n}.mp4"
        n += 1
    return out


def loudness(path):
    res = run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-map", "0:a", "-af",
               f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA=11:print_format=json", "-f", "null", "-"],
              capture=True)
    err = res.stderr
    return json.loads(err[err.rindex("{"):err.rindex("}") + 1])


def verify(path):
    res = run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-map", "0:a", "-af", "ebur128=peak=true",
               "-f", "null", "-"], capture=True)
    summary = res.stderr[res.stderr.rfind("Summary:"):]
    lufs = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    peak = re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)
    info = probe(path)
    return {"lufs": float(lufs.group(1)) if lufs else None, "peak": float(peak.group(1)) if peak else None,
            **{k: info.get(k) for k in ("width", "height", "fps", "duration")}}


PEAK_MARGIN = 0.3   # dB below TARGET_TP aimed for on the second encode


def export(master, out, bitrate="192k"):
    """Two-pass loudnorm to -14 LUFS, AAC, faststart; returns verify(out).

    Quiet sources (VOD audio at about -30 LUFS) need so much gain that loudnorm compresses, and the AAC encode of
    that dense signal overshoots the true peak by up to ~2.5 dB (+0.8 dBFS on a long video). So the result is
    measured and, when over TARGET_TP, encoded once more with loudnorm's TP lowered by the overshoot."""
    print("Normalizing loudness ...", flush=True)
    m = loudness(master)
    silent = m["input_i"] in ("-inf", "inf")
    tp = TARGET_TP
    for attempt in range(2):
        af = "anull" if silent else (
            f"loudnorm=I={TARGET_LUFS}:TP={tp:.1f}:LRA=11:measured_I={m['input_i']}:"
            f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
            f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
        run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-i", master, "-map", "0:v", "-map", "0:a",
             "-c:v", "copy", "-af", f"{af},aresample=48000", "-c:a", "aac", "-b:a", bitrate, "-ar", "48000",
             "-movflags", "+faststart", out])
        check = verify(out)
        peak = check.get("peak")
        if silent or attempt or peak is None or peak <= TARGET_TP + 0.1:
            return check
        tp -= peak - TARGET_TP + PEAK_MARGIN
        print(f"True peak {peak} dBFS is over {TARGET_TP}: encoding again with loudnorm TP={tp:.1f}", flush=True)
    return check
