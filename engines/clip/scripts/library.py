"""Sync the table in notes/sfx-library.md with the files in sfx/ and overlays/.

    python scripts/library.py            # sfx + overlays
    python scripts/library.py --music    # music/<mood>/ tracks -> notes/music-library.md

Keeps the "Use for" text you wrote, adds new files with a guessed use marked (?),
and marks files that disappeared as (removed). For music, the licence comes from the
<file>.licence.txt next to a track (first line) or from the note's own cell.
"""
import argparse
import codecs
import re
import sys

from common import (AUDIO_EXTS, IMAGE_EXTS, MUSIC, MUSIC_NOTE, OVERLAYS, SFX, SFX_NOTE, VIDEO_EXTS, probe,
                    rel, resolve)
from finish import loudness

START, END = "<!-- sfx-table:start -->", "<!-- sfx-table:end -->"
MUSIC_START, MUSIC_END = "<!-- music-table:start -->", "<!-- music-table:end -->"
MUSIC_HEAD = """---
type: library
project: ClipEditor
tags: [music]
---
# Music library

Every track in `music/<mood>/`, made by `python scripts/library.py --music`. A track needs a licence
(a `<file>.licence.txt` next to it, or type it in the Licence cell: your text is kept); without one it is
refused at render time. Mood folders and sources: [[music-guide]].

"""
GUESSES = [
    (r"fart", "silly / embarrassing moment, awkward silence"),
    (r"slip|cartoon", "someone falls, slips or messes up (cartoon fail)"),
    (r"riser", "build-up right before the payoff"),
    (r"fahh", "shocked 'FAHH' meme: big fail or unbelievable moment"),
    (r"ja ho+ maar", "Dutch 'ja hoor maar': sarcastic disbelief"),
    (r"sin se[nñ]al|signal", "'sin señal' meme: brain lag, lost connection, confusion"),
    (r"tokyo|drift", "smooth move / slick play (Tokyo Drift music)"),
    (r"tuco|get out", "'get out' meme: kicking someone out, rage"),
    (r"register|cash|ching|money", "win, profit, cha-ching"),
    (r"mouse|click", "UI click, selecting something"),
    (r"page|flip", "transition, 'next chapter'"),
    (r"slice|slash|sword", "fast cut, slash transition"),
    (r"^pop|pop$", "text or emoji popping in"),
    (r"film burn|burn", "transition (film burn overlay)"),
    (r"glare|light|leak|flare", "light flash transition / dramatic moment"),
    (r"sus|rock", "suspicious moment (The Rock eyebrow)"),
    (r"whoosh to hit", "whoosh into impact: transition onto the punchline"),
    (r"boom|vine|bass|impact|hit", "punchline / impact moment"),
    (r"bruh|huh|what|wtf", "disbelief, a dumb play"),
    (r"air ?horn|hype|mlg|wow", "hype moment, clutch play"),
    (r"laugh|lol|haha|giggle", "something funny happens"),
    (r"scratch|rewind|freeze", "freeze-frame / rewind before the payoff"),
    (r"whoosh|swoosh|swish|transition", "transition between cuts"),
    (r"ding|correct|bell|coin", "success, a good play"),
    (r"buzzer|wrong|error|fail|nope", "fail, wrong call"),
    (r"trombone|sad|violin|cry", "sad fail / defeat"),
    (r"damage|oof|ouch|bonk|punch", "getting hit or roasted"),
    (r"drum ?roll|suspense|tension|build", "build-up before the payoff"),
    (r"scream|jumpscare|ahh", "jumpscare, panic"),
    (r"fart|squeak|boing|cartoon", "silly / goofy moment"),
    (r"camera|shutter|click", "screenshot moment, zoom-in"),
    (r"emoji|skull|cry|laugh", "reaction overlay"),
]


def guess(name):
    stem = re.sub(r"[_\-.]+", " ", name.lower())
    for pattern, use in GUESSES:
        if re.search(pattern, stem):
            return f"{use} (?)"
    return "? (listen and fill in)"


def existing_rows(text):
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = cells[3]
    return rows


def music_rows(folder=MUSIC, note=MUSIC_NOTE):
    """One dict per audio file under folder/<mood>/: file, mood, length (s), lufs (float | None), licence."""
    old = {r["file"]: r for r in parse_music_note(note)}
    rows = []
    for f in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS):
        path = rel(f)
        sidecar = f.with_name(f.name + ".licence.txt")
        licence = ""
        if sidecar.is_file():
            try:
                lines = _read_text(sidecar).strip().splitlines()
                licence = lines[0].strip() if lines else ""
            except (OSError, UnicodeError) as e:
                print(f"warning: cannot read {rel(sidecar)}: {e}", file=sys.stderr)
        if not licence and path in old and "(removed)" not in old[path]["licence"]:
            licence = old[path]["licence"]
        try:
            level = loudness(f)["input_i"]
            lufs = None if level in ("-inf", "inf") else float(level)
            length = round(probe(f)["duration"], 1)
        except (Exception, SystemExit) as e:   # a corrupt audio file must not stop the sync of the others
            print(f"warning: skipped {path}: cannot measure it ({e})", file=sys.stderr)
            continue
        rows.append({"file": path, "mood": f.relative_to(folder).parts[0], "length": length,
                     "lufs": lufs, "licence": licence})
    return rows


def _read_text(path):
    """Text of a small file, by BOM: UTF-16 LE/BE (PowerShell 5.1 `>`), UTF-8 with or without BOM."""
    raw = path.read_bytes()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def parse_music_note(note=MUSIC_NOTE):
    """The table rows of the music note as dicts (same keys as music_rows); [] when there is no note."""
    if not note.is_file():
        return []
    text = note.read_text(encoding="utf-8")
    if MUSIC_START not in text or MUSIC_END not in text:
        return []
    rows = []
    for line in text.split(MUSIC_START)[1].split(MUSIC_END)[0].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`"):
            length, lufs = cells[2].rstrip("s"), cells[3]
            rows.append({"file": cells[0].strip("`"), "mood": cells[1],
                         "length": float(length) if length else None,
                         "lufs": float(lufs) if lufs else None, "licence": cells[4]})
    return rows


def write_music_note(rows, note=MUSIC_NOTE):
    """Rewrite the table in the music note (creating the note when missing); gone files get (removed)."""
    lines = []
    seen = {r["file"] for r in rows}
    for r in rows:
        length = "" if r["length"] is None else f"{r['length']:.1f}s"
        lufs = "" if r["lufs"] is None else f"{r['lufs']:.1f}"
        lines.append(f"| `{r['file']}` | {r['mood']} | {length} | {lufs} | {r['licence'].replace('|', '/')} |")
    for r in parse_music_note(note):
        if r["file"] not in seen:
            licence = r["licence"] if r["licence"].endswith("(removed)") else f"{r['licence']} (removed)".strip()
            lines.append(f"| `{r['file']}` | {r['mood']} | | | {licence} |")
    table = "\n".join(["| File | Mood | Length | LUFS | Licence |", "|---|---|---|---|---|", *lines])
    text = note.read_text(encoding="utf-8") if note.is_file() else ""
    if MUSIC_START in text and MUSIC_END in text:
        before, rest = text.split(MUSIC_START, 1)
        after = rest.split(MUSIC_END, 1)[1]
    else:
        before, after = MUSIC_HEAD, "\n"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(f"{before}{MUSIC_START}\n{table}\n{MUSIC_END}{after}", encoding="utf-8")


def music_row(file, note=MUSIC_NOTE):
    """The note's row for a track, whatever the spelling of the path; None when it is not listed."""
    want = rel(resolve(file))
    return next((r for r in parse_music_note(note) if r["file"] == want), None)


def licence_ok(file, note=MUSIC_NOTE):
    """True when the track's licence cell is filled in (and the file was not removed)."""
    row = music_row(file, note)
    licence = row["licence"].strip() if row else ""
    return bool(licence) and not licence.endswith("(removed)")


def sync_music():
    rows = music_rows()
    write_music_note(rows)
    missing = [r["file"] for r in rows if not r["licence"]]
    print(f"{rel(MUSIC_NOTE)}: {len(rows)} tracks")
    for path in missing:
        print(f"  no licence: {path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sync the sfx/overlay or music library notes.")
    ap.add_argument("--music", action="store_true", help="sync music/ into notes/music-library.md instead")
    if ap.parse_args(argv).music:
        return sync_music()
    sync_sfx()


def sync_sfx():
    text = SFX_NOTE.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit(f"{rel(SFX_NOTE)} is missing the {START} / {END} markers.")
    old = existing_rows(text.split(START)[1].split(END)[0])

    rows, seen = [], set()
    for folder in (SFX, OVERLAYS):
        for f in sorted(p for p in folder.rglob("*") if p.is_file()):
            ext = f.suffix.lower()
            if ext not in AUDIO_EXTS | VIDEO_EXTS | IMAGE_EXTS:
                continue
            path = rel(f)
            seen.add(path)
            kind = "sound" if ext in AUDIO_EXTS else "image" if ext in IMAGE_EXTS - {".gif"} else "video"
            length = "" if kind == "image" else f"{probe(f)['duration']:.1f}s"
            use = old.get(path) or guess(f.name)
            rows.append(f"| `{path}` | {kind} | {length} | {use} |")
    for path, use in old.items():
        if path not in seen and "(removed)" not in use:
            rows.append(f"| `{path}` | | | {use} (removed) |")

    table = "\n".join(["| File | Type | Length | Use for |", "|---|---|---|---|", *rows])
    before, rest = text.split(START, 1)
    after = rest.split(END, 1)[1]
    SFX_NOTE.write_text(f"{before}{START}\n{table}\n{END}{after}", encoding="utf-8")
    print(f"{rel(SFX_NOTE)}: {len(rows)} files ({len(seen) - len(old.keys() & seen)} new)")


if __name__ == "__main__":
    main()
