"""The viral study: popular Twitch-stream-clip Shorts, measured to learn what works (notes/viral-study.md).

    python scripts/study.py find "<query>" [--limit 25]    Shorts of the last 12 months, most views first
    python scripts/study.py measure <url> [<url> ...]       one line per URL (failures too)

measure downloads into %LOCALAPPDATA%\\ClipEditor\\temp\\study\\ (never the synced folder), measures length, cut
times (ffmpeg scene detection), time to the first cut, loudness, the words of the first 5 s and a contact
sheet (temp\\study\\sheets\\<id>.jpg), appends the numbers to data/study.jsonl and deletes the download.
Nothing from these videos ever goes into a video of mine.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import uuid

import credentials
from common import FFMPEG, ROOT, temp_dir
from platforms.base import PlatformError, as_int, http_json
from platforms.youtube import API, SHORT_MAX, iso_duration_seconds

SCENE = 0.3          # ffmpeg scene-change score that counts as a cut
FIRST_WORDS = 5.0    # seconds of speech kept as the hook text
DATA = ROOT / "data"


class StudyError(Exception):
    pass


def find(query, creds, http=http_json, now=time.time, limit=25):
    key = (creds or {}).get("api_key")
    if not key:
        raise StudyError("no YouTube API key: fill it in on the dashboard's Settings")
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() - 365 * 86400))
    try:
        found = http("GET", API + "search", params={
            "part": "snippet", "q": query, "type": "video", "videoDuration": "short", "order": "viewCount",
            "publishedAfter": after, "maxResults": limit, "key": key})
        ids = [i["id"]["videoId"] for i in found.get("items", []) if i.get("id", {}).get("videoId")]
        if not ids:
            return []
        details = http("GET", API + "videos", params={"part": "statistics,contentDetails,snippet",
                                                      "id": ",".join(ids), "key": key})
    except PlatformError as e:
        raise StudyError(f"YouTube search failed: {e}") from None
    out = []
    for v in details.get("items", []):
        seconds = iso_duration_seconds(v.get("contentDetails", {}).get("duration"))
        if not seconds or seconds > SHORT_MAX:
            continue
        st, sn = v.get("statistics", {}), v.get("snippet", {})
        out.append({"id": v["id"], "url": f"https://www.youtube.com/shorts/{v['id']}", "title": sn.get("title", ""),
                    "channel": sn.get("channelTitle", ""), "views": as_int(st.get("viewCount")),
                    "likes": as_int(st.get("likeCount")), "duration": seconds,
                    "published": (sn.get("publishedAt") or "")[:10]})
    return sorted(out, key=lambda v: -(v["views"] or 0))


def _run(run, cmd):
    return run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _transcribe_words(path):
    import transcribe   # late: faster-whisper is heavy
    try:
        data = transcribe.transcribe(path, language=None)
    except SystemExit:   # no audio track: transcribe exits instead of raising
        return []
    return transcribe.words_of(data)


def measure(url, run=subprocess.run, out_dir=None, data_dir=None, words=None):
    """Measure one video; -> the row appended to data/study.jsonl. Raises StudyError; never leaves the download."""
    out_dir = out_dir or temp_dir("study")
    sheets = out_dir / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    dl = out_dir / f"dl-{uuid.uuid4().hex[:8]}"
    dl.mkdir(parents=True, exist_ok=True)
    try:
        got = _run(run, [sys.executable, "-m", "yt_dlp", "-f", "bv*[height<=1280]+ba/b",   # 720p vertical, merged
                         "--ffmpeg-location", str(FFMPEG), "--merge-output-format", "mp4", "--no-playlist",
                         "-j", "--no-simulate", "-o", str(dl / "%(id)s.%(ext)s"), url])
        if got.returncode != 0:
            raise StudyError(f"download failed: {(got.stderr or '').strip().splitlines()[-1:] or ['?']}")
        try:
            info = json.loads(got.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise StudyError("yt-dlp gave no video info") from None
        files = [p for p in dl.iterdir() if p.is_file() and not p.name.endswith(".part")]
        if not files:
            raise StudyError("yt-dlp finished but wrote no file")
        video = files[0]
        scenes = _run(run, [FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-vf",
                            f"select='gt(scene,{SCENE})',showinfo", "-an", "-f", "null", "-"])
        cuts = [round(float(t), 2) for t in re.findall(r"pts_time:([\d.]+)", scenes.stderr or "")]
        loud = _run(run, [FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-af",
                          "loudnorm=print_format=json", "-vn", "-f", "null", "-"])
        m = re.search(r'"input_i"\s*:\s*"(-?[\d.]+|-inf)"', loud.stderr or "")
        lufs = float(m.group(1)) if m and m.group(1) != "-inf" else None
        sheet = sheets / f"{info.get('id', video.stem)}.jpg"
        _run(run, [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-vf",
                   "fps=2,scale=320:-1,tile=6x5", "-frames:v", "1", str(sheet)])
        spoken = (words or _transcribe_words)(video)
        duration = float(info.get("duration") or 0) or None
        row = {"url": url, "id": info.get("id"), "title": info.get("title", ""),
               "channel": info.get("channel") or info.get("uploader", ""), "views": info.get("view_count"),
               "duration": duration, "cuts": cuts, "first_cut": cuts[0] if cuts else None,
               "cuts_per_10s": round(len(cuts) / duration * 10, 2) if duration else None, "lufs": lufs,
               "first_words": " ".join(w["word"].strip() for w in spoken if w["start"] < FIRST_WORDS),
               "sheet": sheet.name, "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    finally:
        shutil.rmtree(dl, ignore_errors=True)
    data_dir = data_dir or DATA
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / "study.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("find", help="search Shorts of the last 12 months, most views first")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=25)
    p = sub.add_parser("measure", help="download, measure and delete each URL")
    p.add_argument("urls", nargs="+")
    args = ap.parse_args(argv)
    if args.cmd == "find":
        try:
            found = find(args.query, credentials.get("youtube"), limit=args.limit)
        except StudyError as e:
            print(f"error: {e}")
            return 1
        for v in found:
            print(f"{v['views'] or 0:>11,}  {v['duration']:>3}s  {v['published']}  {v['url']}  "
                  f"{v['channel']}: {v['title']}")
        return 0
    failed = 0
    for url in args.urls:
        try:
            r = measure(url)
        except Exception as e:   # one bad URL never stops the others
            failed += 1
            print(f"FAILED {url}: {e}")
            continue
        first = "-" if r["first_cut"] is None else f"{r['first_cut']}s"
        print(f"ok {r['id']}  {r['duration']}s  {len(r['cuts'])} cuts (first {first}, "
              f"{r['cuts_per_10s']}/10s)  {r['lufs']} LUFS  \"{r['first_words'][:60]}\"  "
              f"sheet {temp_dir('study') / 'sheets' / r['sheet']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
