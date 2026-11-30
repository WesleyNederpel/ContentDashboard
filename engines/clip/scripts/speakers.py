"""Who is speaking: transcript lines matched against saved voiceprints (see voice.py).

    python scripts/speakers.py enroll wesleynederpel "inbox/a.mp4" "inbox/b.mp4"   # save a voice from clips
    python scripts/speakers.py enroll pixelpaul42 "inbox/clip.mp4" --lines 12.4 17.0   # only those lines
    python scripts/speakers.py show "inbox/clip.mp4"                              # each line with its speaker

Voices live in data/voices/<name>.npy, the people (colour, voice file, layout) in notes/friends.md.
Nothing set up yet (no model, no voices): identify() returns [] and callers keep the yellow highlight.
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np

import voice
from common import NOTES, ROOT, fmt_time, resolve
from transcribe import transcribe

FRIENDS = NOTES / "friends.md"
VOICES = ROOT / "data" / "voices"
ME = "wesleynederpel"

GAP = 0.35        # a pause between words longer than this starts a new line
SHORT = 0.3       # a line shorter than this ("Ja", "Yo!") is never embedded: it takes the nearest line's speaker
MIN_LINE = 0.5    # shorter line audio is too little for a voiceprint
BORROW = 0.25     # so a line between SHORT and MIN_LINE borrows this much audio on each side
MATCH = 0.20      # cosine a line needs to its best known voice (real stream audio: same person 0.23-0.69, others ~0.17-0.20)
MARGIN = 0.05     # the best known voice must lead the second best by this much, else sure=False (name kept)
CLUSTER = 0.3     # unknown voices: a line joins the first unknown-k whose mean cosine is at least this
ENROLL_MIN = 1.0  # enroll uses only lines at least this long (when no --lines are given)
ENROLL_NEAR = 0.3  # --lines: a line counts when it starts within this many seconds of a given time
PALETTE = ["#4CFF4C", "#FF66CC", "#FFD400", "#B266FF"]  # for unknown voices and new friends
COLUMNS = ["name", "colour", "voice", "facecam", "gameplay", "hide", "face_height", "measured"]
SR = 16000


def lines_of(transcript):
    """Whisper segments split where the pause between two words is longer than GAP.

    Returns [{"start", "end", "text"}]. A segment stays whole (with its own text) unless it splits.
    """
    out = []
    for seg in transcript["segments"]:
        words = seg.get("words") or []
        if not words:
            out.append({"start": seg["start"], "end": seg["end"], "text": seg["text"].strip()})
            continue
        groups = [[words[0]]]
        for w in words[1:]:
            if round(w["start"] - groups[-1][-1]["end"], 3) > GAP:  # times are in ms: no float noise
                groups.append([])
            groups[-1].append(w)
        for g in groups:
            text = seg["text"].strip() if len(groups) == 1 else " ".join(w["word"] for w in g)
            out.append({"start": g[0]["start"], "end": g[-1]["end"], "text": text})
    return out


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(text):
    """(lines of the file, indexes of its table lines): the Markdown table rows, header first."""
    lines = text.splitlines()
    return lines, [i for i, line in enumerate(lines) if line.lstrip().startswith("|")]


def load_friends(path=FRIENDS):
    """{login (lower-case): {column: value}} from the Markdown table; empty cells are left out."""
    path = Path(path)
    if not path.exists():
        return {}
    lines, rows = _table(path.read_text(encoding="utf-8"))
    if not rows:
        return {}
    header = [c.lower() for c in _cells(lines[rows[0]])]
    friends = {}
    for i in rows[1:]:
        cells = _cells(lines[i])
        if all(re.fullmatch(r":?-+:?", c) for c in cells):  # the |---|---| line
            continue
        row = {col: cells[k] for k, col in enumerate(header) if k < len(cells) and cells[k]}
        if row.get("name"):
            row["name"] = row["name"].lower()
            friends[row["name"]] = row
    return friends


def colors(friends):
    """{login: "#RRGGBB"} for everyone with a colour."""
    return {name: row["colour"] for name, row in friends.items() if row.get("colour")}


def voices(friends, dir=VOICES):
    """{login: voiceprint} for the friends whose .npy file exists."""
    out = {}
    for name in friends:
        f = Path(dir) / f"{name}.npy"
        if f.exists():
            out[name] = np.load(f)
    return out


def _window(samples, line, borrow=True):
    """The line's audio, borrowing a little around it when short; None when it is too short to embed.

    Lines under SHORT never get a voiceprint. The borrowed window is clamped to the audio, so it can
    still end up under MIN_LINE (tiny audio) and is then skipped too.
    """
    a, b = line["start"], line["end"]
    if round(b - a, 3) < SHORT:
        return None
    if b - a < MIN_LINE and borrow:
        a, b = a - BORROW, b + BORROW
    a, b = max(a, 0.0), min(b, len(samples) / SR)
    i, j = round(a * SR), round(b * SR)
    if b - a < MIN_LINE - 1e-9 or j - i < voice.FRAME:  # the embedder refuses < 1 frame; never reach it
        return None
    return samples[i:j]


def _embed(embedder, samples, line, borrow=True):
    window = _window(samples, line, borrow)
    if window is None:
        return None
    try:
        return embedder.embed(window)
    except ValueError:  # audio too short for a frame
        return None


def identify(audio_path, transcript, known, embedder=None):
    """Speaker per transcript line: [{"start", "end", "text", "speaker", "sure", "score"}].

    Known voice when the best cosine is >= MATCH (sure=False when it leads the runner-up by less than
    MARGIN; no check with one known voice), else unknown-1, unknown-2 ... clustered within this audio. Lines too short to embed (under SHORT, or no usable window) take the speaker of the nearest embedded line (sure=False,
    score=0.0). [] when there is nothing to match against, or no line could be embedded.
    """
    if not known:
        return []
    if embedder is None:
        if not voice.available():
            return []
        embedder = voice.Embedder()
    samples = voice.load_audio(audio_path)
    lines = lines_of(transcript)

    out, clusters = [], []  # clusters[k] = voiceprints of "unknown-{k+1}"
    for line in lines:
        vec = _embed(embedder, samples, line)
        row = {**line, "speaker": None, "sure": False, "score": 0.0}
        if vec is not None:
            scores = {name: voice.cosine(vec, v) for name, v in known.items()}
            best = max(scores, key=scores.get)
            row["sure"] = True
            if scores[best] >= MATCH:
                row["speaker"], row["score"] = best, scores[best]
                if len(scores) > 1:
                    runner_up = max(v for n, v in scores.items() if n != best)
                    row["sure"] = scores[best] - runner_up >= MARGIN
            else:
                k = next((k for k, members in enumerate(clusters)
                          if np.mean([voice.cosine(vec, m) for m in members]) >= CLUSTER), None)
                if k is None:
                    clusters.append([])
                    k = len(clusters) - 1
                clusters[k].append(vec)
                row["speaker"], row["score"] = f"unknown-{k + 1}", scores[best]
        out.append(row)

    embedded = [r for r in out if r["speaker"]]
    for r in out:
        if not r["speaker"] and embedded:
            r["speaker"] = min(embedded, key=lambda e: max(0.0, e["start"] - r["end"], r["start"] - e["end"]))["speaker"]
    return [r for r in out if r["speaker"]]


def _write_row(name, colour, voice_file, path=None):
    """Add the person's row to friends.md, or fill the voice cell of the existing one."""
    path = Path(path or FRIENDS)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines, rows = _table(text)
    if not rows:  # no table yet: start one at the end
        head = "| " + " | ".join(COLUMNS) + " |"
        lines += ([""] if lines else []) + [head, "|" + "---|" * len(COLUMNS)]
        rows = [len(lines) - 2, len(lines) - 1]
    header = [c.lower() for c in _cells(lines[rows[0]])]

    def fmt(cells):
        return "|" + "|".join(f" {c} " if c else " " for c in cells) + "|"

    for i in rows[1:]:
        cells = _cells(lines[i])
        if cells[0].lower() == name:
            cells += [""] * (len(header) - len(cells))
            cells[header.index("voice")] = voice_file
            lines[i] = fmt(cells)
            break
    else:
        cells = [""] * len(header)
        cells[header.index("name")], cells[header.index("colour")] = name, colour
        cells[header.index("voice")] = voice_file
        lines.insert(rows[-1] + 1, fmt(cells))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def enroll(name, sources, lines=None, language="nl", embedder=None, transcript=None):
    """Save the mean voiceprint of a person's lines in `sources` to data/voices/<name>.npy.

    `sources` is a file or a list of files. Without `lines`: every line of at least ENROLL_MIN seconds
    in all of them. With `lines` (seconds, one file only): the lines that start within ENROLL_NEAR of
    one of those times. `transcript` (for tests): one transcript, or one per source. Adds the person
    to friends.md when missing.
    """
    name = name.lower()
    if isinstance(sources, (str, Path)):
        sources = [sources]
    if lines and len(sources) != 1:
        raise ValueError("--lines works with exactly one file")
    if embedder is None:
        if not voice.available():
            sys.exit(f"Speaker model missing: {voice.MODEL_FILE}")
        embedder = voice.Embedder()
    if transcript is None:
        transcripts = [transcribe(src, language) for src in sources]
    else:
        transcripts = [transcript] if isinstance(transcript, dict) else list(transcript)
        if len(transcripts) != len(sources):
            raise ValueError("one transcript per source")

    vecs = []
    for src, t in zip(sources, transcripts):
        chosen = lines_of(t)
        if lines:
            chosen = [l for l in chosen if any(abs(l["start"] - x) <= ENROLL_NEAR for x in lines)]
        else:
            chosen = [l for l in chosen if l["end"] - l["start"] >= ENROLL_MIN]
        samples = voice.load_audio(resolve(src))
        vecs += [v for v in (_embed(embedder, samples, l, borrow=bool(lines)) for l in chosen) if v is not None]
    if not vecs:
        raise ValueError(f"No usable lines to enroll {name} from {', '.join(str(x) for x in sources)}")
    mean = np.mean(vecs, axis=0)
    mean = (mean / np.linalg.norm(mean)).astype(np.float32)

    VOICES.mkdir(parents=True, exist_ok=True)
    out = VOICES / f"{name}.npy"
    np.save(out, mean)
    friends = load_friends(FRIENDS)
    used = {row["colour"].upper() for row in friends.values() if row.get("colour")}
    free = [c for c in PALETTE if c.upper() not in used]
    colour = friends.get(name, {}).get("colour") or (free[0] if free else PALETTE[len(friends) % len(PALETTE)])
    _write_row(name, colour, out.name, FRIENDS)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    en = sub.add_parser("enroll", help="save a voice from a clip")
    en.add_argument("name", help="Twitch login")
    en.add_argument("files", nargs="+", metavar="file", help="one or more clips of that person talking")
    en.add_argument("--lines", type=float, nargs="+", help="start times (s) of that person's lines (one file only)")
    en.add_argument("--language", default="nl")
    sh = sub.add_parser("show", help="print each line with its speaker")
    sh.add_argument("file")
    sh.add_argument("--language", default="nl")
    args = ap.parse_args()

    if args.cmd == "enroll":
        try:
            print(f"Saved {enroll(args.name, args.files, args.lines, args.language)}")
        except ValueError as e:
            sys.exit(str(e))
        return
    t = transcribe(args.file, args.language)
    known = voices(load_friends())
    found = identify(resolve(args.file), t, known)
    if not found:
        why = "no saved voices" if not known else "no speaker model" if not voice.available() else "no usable lines"
        print(f"({why}: nothing to match)")
        found = [{**l, "speaker": "-", "sure": True} for l in lines_of(t)]
    for l in found:
        print(f"[{fmt_time(l['start'])} - {fmt_time(l['end'])}] {l['speaker']}{'' if l['sure'] else '?'}: {l['text']}")


if __name__ == "__main__":
    main()
