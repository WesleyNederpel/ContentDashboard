"""Transcribe a clip with word timestamps (faster-whisper). Results are cached in temp.

    python scripts/transcribe.py "inbox/clip.mp4" [--language nl] [--model large-v3]
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

from common import FFMPEG, TEMP, fmt_time, probe, rel, resolve, temp_dir

DEFAULT_MODEL = "large-v3"
# Whisper invents these on silence/music/game audio
HALLUCINATIONS = re.compile(r"amara|ondertitel|bedankt voor het kijken|abonneer|thanks for watching", re.I)

_models = {}  # one model per process: creating a second one after a failed CUDA attempt hangs


def _cache_file(path, language, model):
    st = path.stat()
    key = f"{path.name}|{st.st_size}|{st.st_mtime_ns}|{language}|{model}"
    return temp_dir("transcripts") / f"{path.stem}-{hashlib.sha1(key.encode()).hexdigest()[:10]}.json"


def _load_audio(path):
    """16 kHz mono float32 via ffmpeg (faster-whisper's own PyAV decoder breaks on newer PyAV).

    Loudness-normalized: Twitch clip audio is quiet, and Whisper misses words in it otherwise.
    """
    res = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
                          "-af", "loudnorm=I=-16", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True)
    if res.returncode != 0:
        sys.exit(f"Could not decode audio of {path.name}: {res.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(res.stdout, dtype=np.float32)


def _add_cuda_dlls():
    """Windows: make pip's CUDA libraries (nvidia-cublas-cu12, in site-packages/nvidia/*/bin) findable.

    ctranslate2 only searches its own folder; it loads cuBLAS lazily, so PATH is needed too.
    """
    if sys.platform != "win32":
        return
    spec = importlib.util.find_spec("nvidia")
    for root in (spec.submodule_search_locations or []) if spec else []:
        for b in sorted(Path(root).glob("*/bin")):
            if str(b) in os.environ.get("PATH", "").split(os.pathsep):   # done for an earlier model
                continue
            os.add_dll_directory(str(b))
            os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


def _get_model(name):
    from faster_whisper import WhisperModel

    if name not in _models:
        try:
            _add_cuda_dlls()   # inside the try: a broken nvidia folder (OSError) falls back to the CPU too
            m = WhisperModel(name, device="cuda", compute_type="float16")
            list(m.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])  # CUDA errors surface here
            _models[name] = (m, "cuda")
        except Exception as e:  # missing CUDA/cuDNN DLLs, no GPU, out of memory...
            print(f"  GPU not usable ({str(e).splitlines()[0][:120]}), using CPU.", flush=True)
            _models[name] = (WhisperModel(name, device="cpu", compute_type="int8"), "cpu")
    return _models[name]


def _decode(m, audio, language, prompt, beam_size):
    # VAD skips game noise/music, which otherwise makes Whisper hallucinate or crash
    segments, info = m.transcribe(
        audio, language=language, word_timestamps=True, beam_size=beam_size, vad_filter=True,
        condition_on_previous_text=False, initial_prompt=prompt or None,
    )
    out = []
    for seg in segments:
        if HALLUCINATIONS.search(seg.text) or (seg.no_speech_prob > 0.6 and seg.avg_logprob < -1):
            continue
        words = [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip(),
                  "p": round(w.probability, 3)} for w in (seg.words or []) if w.word.strip()]
        out.append({"start": round(seg.start, 3), "end": round(seg.end, 3),
                    "text": seg.text.strip(), "words": words})
    return out, info


def transcribe(src, language="nl", model=DEFAULT_MODEL, prompt=None, force=False):
    """Return {"source", "language", "model", "device", "segments": [...]}, using the cache."""
    path = resolve(src)
    cache = _cache_file(path, language, model)
    if cache.exists() and not force:
        return json.loads(cache.read_text(encoding="utf-8"))

    print(f"Transcribing {path.name} ({language}, {model}) ...", flush=True)
    audio = _load_audio(path)
    m, device = _get_model(model)
    try:
        out, info = _decode(m, audio, language, prompt, beam_size=5)
    except IndexError:  # faster-whisper word-alignment bug on an empty segment; greedy decoding avoids it
        print("  word alignment failed, retrying with greedy decoding", flush=True)
        out, info = _decode(m, audio, language, prompt, beam_size=1)
    data = {"source": rel(path), "language": language, "model": model, "device": device,
            "duration": info.duration, "segments": out}
    cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def _load_chunk(path, start, length):
    """`length` seconds of audio from `start`, same format and loudnorm as _load_audio (never the whole file)."""
    res = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
                          "-i", str(path), "-map", "0:a:0", "-af", "loudnorm=I=-16", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f"Could not decode audio of {path.name} at {start:.0f}s: "
                           f"{res.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(res.stdout, dtype=np.float32)


def _decoder(m, language):
    """decode(samples, offset) for a loaded model: segments with absolute times (chunk times + offset)."""
    def decode(samples, offset):
        try:
            segs, _ = _decode(m, samples, language, None, beam_size=5)
        except IndexError:  # same faster-whisper word-alignment bug as in transcribe()
            segs, _ = _decode(m, samples, language, None, beam_size=1)
        for seg in segs:
            seg["start"] = round(seg["start"] + offset, 3)
            seg["end"] = round(seg["end"] + offset, 3)
            for w in seg["words"]:
                w["start"] = round(w["start"] + offset, 3)
                w["end"] = round(w["end"] + offset, 3)
        return segs
    return decode


def _cpu_decode(model, language):
    """Decode function on the CPU, for after the GPU ran out of memory mid-transcript."""
    from faster_whisper import WhisperModel

    if (model, "cpu") not in _models:
        _models[(model, "cpu")] = (WhisperModel(model, device="cpu", compute_type="int8"), "cpu")
    return _decoder(_models[(model, "cpu")][0], language)


def _is_gpu_oom(e):
    msg = str(e)
    return "out of memory" in msg.lower() or "CUDA" in msg


def transcribe_long(audio, out_dir, language="nl", model="large-v3-turbo", chunk=600, duration=None, decode=None):
    """Transcribe long audio in `chunk`-second pieces, resumable: same shape as transcribe(), absolute times.

    Chunk i covers [i*chunk, (i+1)*chunk) and is written to out_dir/chunks/NNNN.json as soon as it is decoded;
    a rerun skips the chunks already there. A segment cut by a chunk edge stays in the chunk it starts in.
    If the GPU runs out of memory, that chunk and the rest run on the CPU. `decode(samples, offset)` returns
    segments with absolute times (injectable for tests; default: the Whisper model + _decode).
    """
    audio, out_dir = Path(audio), Path(out_dir)
    chunks_dir = out_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    if duration is None:
        duration = probe(audio)["duration"]
    count = math.ceil(duration / chunk)

    device = "unknown" if decode else None  # None: the Whisper model is loaded when a chunk needs it
    data_chunks = []
    for i in range(count):
        f = chunks_dir / f"{i:04d}.json"
        if f.exists():
            data_chunks.append(json.loads(f.read_text(encoding="utf-8")))
            continue
        offset = i * chunk
        samples = _load_chunk(audio, offset, min(chunk, duration - offset))
        if decode is None:
            m, device = _get_model(model)
            decode = _decoder(m, language)
        segs = []
        if len(samples):
            try:
                segs = decode(samples, offset)
            except Exception as e:
                if device == "cpu" or not _is_gpu_oom(e):
                    raise
                print(f"  GPU out of memory at {fmt_time(offset)}, continuing on the CPU.", flush=True)
                decode, device = _cpu_decode(model, language), "cpu"
                segs = decode(samples, offset)
        part = {"device": device, "segments": segs}
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)  # a chunk file is either complete or absent, so resume can trust it
        data_chunks.append(part)

    devices = [c["device"] for c in data_chunks]
    data = {"source": rel(audio), "language": language, "model": model,
            "device": "cpu" if "cpu" in devices else (devices[0] if devices else device or "unknown"),
            "duration": duration, "segments": [s for c in data_chunks for s in c["segments"]]}
    (out_dir / "transcript.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def words_of(transcript):
    return [w for seg in transcript["segments"] for w in seg["words"]]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--language", default="nl")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--prompt", help="spelling hints, e.g. names or game terms")
    ap.add_argument("--force", action="store_true", help="ignore the cache")
    args = ap.parse_args()
    data = transcribe(args.clip, args.language, args.model, args.prompt, args.force)
    for seg in data["segments"]:
        print(f"[{fmt_time(seg['start'])} - {fmt_time(seg['end'])}] {seg['text']}")
    print(f"\n({data['device']}, cached in {TEMP / 'transcripts'})", file=sys.stderr)


if __name__ == "__main__":
    main()
