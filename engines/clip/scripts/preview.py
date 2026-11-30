"""Preview frames for checking the stream layout and caption placement.

    python scripts/preview.py "inbox/clip.mp4" --t 12            # source frame + vertical frame
    python scripts/preview.py "inbox/clip.mp4" --t 12 --grid     # source frame with a 100 px grid
    python scripts/preview.py "<pov file>" --t 5 --grid --friend <login>   # a friend's POV: their row in
                                                                 # notes/friends.md instead of stream-layout.md

Writes PNGs to %LOCALAPPDATA%\\ClipEditor\\temp\\preview:
  <clip>-source.png    raw frame; facecam (green), gameplay (blue), hidden areas (red)
  <clip>-vertical.png  the 1080x1920 result with sample caption + hook and the TikTok
                       UI zones shaded red (bottom 20%, right-hand buttons)
"""
import argparse
import json

from captions import write_ass
from common import FFMPEG, FONTS, H, W, filter_path, probe, read_layout, resolve, run, temp_dir
from layout import _scaled, friend_layout, segment_video
from speakers import load_friends

UI_ZONES = [(0, int(H * 0.8), W, H - int(H * 0.8)), (W - 150, int(H * 0.45), 150, int(H * 0.35))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--t", type=float, default=5.0, help="time in seconds")
    ap.add_argument("--layout", default="auto", help="auto, stacked, full or fit")
    ap.add_argument("--grid", action="store_true", help="draw a 100 px grid on the source frame")
    ap.add_argument("--friend", help="a friend's Twitch login: use their stacked layout from notes/friends.md")
    ap.add_argument("--seg", default="{}", help='segment overrides as JSON, e.g. \'{"gameplay": [216, 605, 864, 1025]}\'')
    args = ap.parse_args()

    path = resolve(args.clip)
    info = probe(path)
    work = temp_dir("preview")
    friend = None
    if args.friend:
        friend = friend_layout(load_friends().get(args.friend.lower()))
        if not friend:
            print(f"{args.friend} has no stacked layout in notes/friends.md yet: measure it on the grid "
                  "(facecam and gameplay as x,y,w,h on a 1920x1080 frame)")
    layout = friend if args.friend else read_layout(info)   # never my boxes on a friend's footage
    overrides = json.loads(args.seg)

    boxes = []
    if layout:
        boxes += [(_scaled(overrides.get("facecam", layout["facecam"]), info, layout), "green")]
        boxes += [(_scaled(overrides.get("gameplay", layout["gameplay"]), info, layout), "blue")]
        boxes += [(_scaled(r, info, layout), "red") for r in layout.get("hide", [])]
    draw = [f"drawbox={x}:{y}:{w}:{h}:color={c}@0.9:t=4" for (x, y, w, h), c in boxes]
    if args.grid:
        draw = ["drawgrid=w=100:h=100:t=1:c=yellow@0.6", "drawgrid=w=500:h=500:t=3:c=red@0.8"] + draw
    src_png = work / f"{path.stem}-source.png"
    run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{args.t:.3f}", "-i", path,
         "-frames:v", "1", "-vf", ",".join(draw) or "null", src_png])
    print(src_png)
    if args.grid:
        return

    ass = work / "sample.ass"
    words = [{"start": 0, "end": 0.5, "word": "ZO", "seg": 0}, {"start": 0.5, "end": 1, "word": "GEK", "seg": 0},
             {"start": 1, "end": 2, "word": "JOH!", "seg": 0}]
    write_ass(ass, words, 2.0, "Hook tekst komt hier")
    seg = {"src": args.clip, "start": args.t, "end": args.t + 1, "layout": args.layout, **overrides}
    zones = ",".join(f"drawbox={x}:{y}:{w}:{h}:color=red@0.25:t=fill" for x, y, w, h in UI_ZONES)
    graph = (segment_video(0, info, seg, "v0", layout=friend) +
             f";[v0]ass=filename={filter_path(ass)}:fontsdir={filter_path(FONTS)},{zones}[out]")
    # 0.6s into the sample captions so the middle word is highlighted
    vert_png = work / f"{path.stem}-vertical.png"
    run([FFMPEG, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{args.t:.3f}", "-t", "1", "-i", path,
         "-filter_complex", graph, "-map", "[out]", "-ss", "0.6", "-frames:v", "1", vert_png])
    print(vert_png)


if __name__ == "__main__":
    main()
