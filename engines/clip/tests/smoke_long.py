"""Smoke test for longrender.py (manual, not part of unittest: renders for real, about a minute).

    python tests/smoke_long.py [--sheet PNG]

Generates two 15 s 1920x1080 sources with tone audio and a fake stream transcript in a temp folder, renders a long
preview of 2 segments + a card + a 15 s end screen, and checks exit 0, 1920x1080, 30 fps, the length (+-0.1 s) and
-14 LUFS (+-1). --sheet writes a contact sheet (caption, card, end-screen fade, end screen) for a visual check.
Nothing is written to the project folder.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import longrender  # noqa: E402
from common import FFMPEG  # noqa: E402
from finish import verify  # noqa: E402

PLAN = {
    "type": "long", "name": "smoke-long", "language": "nl",
    "sources": [{"vod": "111", "start": 1000, "end": 1015}, {"vod": "222", "start": 50, "end": 65}],
    "segments": [
        {"vod": "111", "start": 1001, "end": 1009, "note": "cold open", "captions": True},
        {"card": "GTA VI - dag 1", "dur": 2.0},
        {"vod": "222", "start": 52, "end": 60, "note": "Chapter: Eerste missie", "captions": [54.0],
         "zoom": [{"at": 56.0, "dur": 1.5, "amount": 0.15, "target": "full"}]},
    ],
    "end_screen": {"dur": 15},
    "post": {"title": "Smoke", "description": "test", "game": "GTA VI", "chapters": True},
}
TOTAL = 8 + 2 + 8 + 15


def make_source(path, freq):
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=15",
                    "-f", "lavfi", "-i", f"sine=f={freq}:d=15", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(path)], check=True)


def words(a, texts):
    return [{"start": a + k * 0.5, "end": a + k * 0.5 + 0.4, "word": w} for k, w in enumerate(texts)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = d / "long" / PLAN["name"] / "src"
        src.mkdir(parents=True)
        make_source(src / "111-1000.mp4", 330)
        make_source(src / "222-50.mp4", 550)
        for vod, segs in {"111": [(1002.0, ["Dit", "is", "de", "bus."])],
                          "222": [(54.0, ["Kijk", "uit!"]), (57.0, ["Niet", "deze."])]}.items():
            t = d / "work" / vod / "transcript"
            t.mkdir(parents=True)
            (t / "transcript.json").write_text(json.dumps({"segments": [
                {"start": a, "end": a + 2, "text": " ".join(ws), "words": words(a, ws)} for a, ws in segs]}),
                encoding="utf-8")
        plan = d / "plan.json"
        plan.write_text(json.dumps(PLAN), encoding="utf-8")
        previews = d / "previews"
        code = longrender.main([str(plan), "--preview"], long_root=d / "long", work=lambda vod: d / "work" / vod,
                               previews=previews)
        out = previews / "smoke-long-v1.mp4"
        ok = code == 0 and out.is_file()
        if not ok:
            print(f"FAIL: exit {code}, preview exists: {out.is_file()}")
            return 1
        c = verify(out)
        print(f"RESULT: {c['width']}x{c['height']} {c['fps']:.0f} fps {c['duration']:.2f}s {c['lufs']} LUFS "
              f"peak {c['peak']}  ({out.stat().st_size / 1e6:.1f} MB)")
        checks = [(c["width"], c["height"]) == (1920, 1080), round(c["fps"]) == 30,
                  abs(c["duration"] - TOTAL) <= 0.1, c["lufs"] is not None and abs(c["lufs"] + 14) <= 1]
        if args.sheet:
            times = [3.0, 9.0, 13.0, 18.1, 18.3, 25.0]
            sel = "+".join(f"between(t,{t},{t + 0.03})" for t in times)
            subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(out), "-vf",
                            f"select='{sel}',scale=640:-2,tile=1x{len(times)}", "-frames:v", "1", args.sheet],
                           check=True)
            print(f"Sheet: {args.sheet}")
        print("OK" if all(checks) else f"FAIL: checks {checks}")
        return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
