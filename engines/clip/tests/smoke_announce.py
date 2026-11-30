"""Smoke test for announce.py rendering (manual, not part of unittest: needs the Bounty SMP files in inbox/).

    python tests/smoke_announce.py [--sheet PNG] [--move-to DIR]

Writes the plan to %LOCALAPPDATA%\\ClipEditor\\temp\\plans\\task6-smoke.json, renders it with --no-log, checks
exit 0, 1080x1920, 30 fps, duration = voice + end card (+-0.05 s) and -14 LUFS (+-0.5), makes a contact sheet
(a frame per segment, both logo slams at +0.05/+0.15/+0.3 s, the cutaway, the end card) and moves the
render out of output/ (default: temp/smoke/), so nothing stays in the synced folder.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from common import CAPTION_FONT_FILE, CODE, FFMPEG, OUTPUT, ROOT, filter_path, run, temp_dir  # noqa: E402
from finish import verify  # noqa: E402

REC1, REC2 = "inbox/2026-10-31 13-59-11.mp4", "inbox/2026-10-31 14-03-54.mp4"
PLAN = {
    "name": "task6-smoke",
    "type": "announcement",
    "language": "nl",
    "key_color": "#FF2D2D",
    "camera": {"focus_x": 0.47},
    "big": ["BOUNTY SMP"],
    "voice": [
        {"id": "intro", "src": REC1, "start": 18.3, "end": 25.3, "note": "take 2 of 'Bounty SMP...'"},
        {"id": "dates", "src": REC1, "start": 26.0, "end": 31.4, "note": "dates sentence"},
        {"id": "pickup", "src": REC2, "start": 14.3, "end": 19.4, "note": "pickup after the sentence"},
    ],
    "commands": [{"at": 22.0, "src": REC2, "said": "add this after the sentence",
                  "done": "pickup placed after 'dates'"}],
    "cutaways": [{"on": "intro", "at": 20.5, "dur": 2.0, "src": "inbox/TRAILER_CLEAN_VERTICAL.mp4", "from": 14.4,
                  "gain_db": -18}],
    "logos": [
        {"on": "intro", "at": 18.4, "dur": 1.6, "file": "inbox/Logo_3d_transparant.mov", "bg": "blur"},
        {"on": "dates", "at": 29.0, "dur": 1.6, "file": "inbox/BOUNTULOGO_02.png"},
    ],
    "tail": [],
    "end_card": {"dur": 1.5, "sound": "sfx/whoosh.mp3"},
}
VOICE = sum(v["end"] - v["start"] for v in PLAN["voice"])
CARD = PLAN["end_card"]["dur"]
# (output seconds, label) for the contact sheet
FRAMES = [(0.15, "mov slam +.05"), (0.25, "mov slam +.15"), (0.40, "mov slam +.3"), (1.90, "voice 1"),
          (3.20, "cutaway"), (8.50, "voice 2 punch"), (10.05, "png slam +.05"), (10.15, "png slam +.15"),
          (10.30, "png slam +.3"), (14.50, "voice 3"), (17.80, "end card"), (18.80, "end card late")]


def contact_sheet(video, sheet):
    work = temp_dir("smoke", "sheet")
    for f in work.glob("*.png"):
        f.unlink()
    font = filter_path(CAPTION_FONT_FILE)
    for k, (t, label) in enumerate(FRAMES):
        run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
             "-vf", f"scale=360:640,drawtext=fontfile={font}:text='{label}  {t:.2f}s':x=10:y=10:fontsize=30:"
                    "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6", work / f"f{k:02d}.png"])
    run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-i", work / "f%02d.png",
         "-vf", "tile=6x2:padding=6:color=white", "-frames:v", "1", sheet])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sheet", default=str(temp_dir("smoke") / "task6-sheet.png"))
    ap.add_argument("--move-to", default=str(temp_dir("smoke")))
    args = ap.parse_args()

    plan_file = temp_dir("plans") / "task6-smoke.json"
    plan_file.write_text(json.dumps(PLAN, ensure_ascii=False, indent=2), encoding="utf-8")
    res = subprocess.run([sys.executable, str(CODE / "scripts" / "announce.py"), str(plan_file), "--no-log",
                          "--overwrite"], cwd=ROOT)
    out = OUTPUT / f"{PLAN['name']}.mp4"
    fails = [] if res.returncode == 0 else [f"announce.py exited {res.returncode}"]
    if out.exists():
        c = verify(out)
        want = VOICE + CARD
        print(f"\nCheck: {c['width']}x{c['height']} @ {c['fps']:.2f} fps, {c['duration']:.3f}s (want {want:.3f}), "
              f"{c['lufs']} LUFS, peak {c['peak']} dBFS")
        if (c["width"], c["height"]) != (1080, 1920):
            fails.append("size")
        if abs(c["fps"] - 30) > 0.01:
            fails.append("fps")
        if abs(c["duration"] - want) > 0.05:
            fails.append("duration")
        if c["lufs"] is None or abs(c["lufs"] + 14) > 0.5:
            fails.append("loudness")
        contact_sheet(out, Path(args.sheet))
        print(f"Contact sheet: {args.sheet}")
        dest = Path(args.move_to) / out.name
        shutil.move(str(out), str(dest))
        print(f"Moved the render out of output/: {dest}")
    else:
        fails.append("no output file")
    print("SMOKE " + ("FAILED: " + ", ".join(fails) if fails else "OK"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
