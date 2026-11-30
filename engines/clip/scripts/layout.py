"""ffmpeg filter chains that turn one source segment into a 1080x1920 vertical frame.

Layouts:
  stacked  stream clip: facecam on top, gameplay below (needs notes/stream-layout.md)
  full     fill the frame (vertical clips, or a horizontal clip cropped to 9:16)
  fit      whole frame centered on a blurred copy of itself
  auto     stacked if notes/stream-layout.md has a profile for the clip's shape, else full
           (vertical) or fit (horizontal)

Announcement shorts: talking_head (webcam/phone recording -> 1080x1920) and logo_slam (a logo
slams onto a frame).
"""
import sys

from common import FPS, H, W, read_layout

ZOOM_RAMP = 0.12  # seconds for the punch-in to reach full zoom
PUNCH = 1.08      # talking-head punch-in
# logo slam keys: (seconds after the logo appears, scale, degrees counter-clockwise like ASS frz);
# the same motion as the twitch.tv outro slam in captions.py
SLAM_KEYS = [(0.0, 2.6, -8), (0.12, 0.92, 3), (0.2, 1.04, -1.5), (0.28, 1.0, 0)]
SLAM_BLUR = 25    # gblur sigma on the background while the logo shows (bg="blur")


def even(n):
    return int(round(n / 2)) * 2


def fill(w, h, fx=0.5, fy=0.5):
    """Scale to cover w x h, then crop; fx/fy pick which part survives (0=left/top)."""
    return (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}:(iw-ow)*{fx}:(ih-oh)*{fy}")


def _lerp(points, x="it"):
    """Piecewise-linear expression in x (default `it`) through [(t, v), ...]; holds the end values outside."""
    expr = f"{points[-1][1]}"
    for (t0, v0), (t1, v1) in reversed(list(zip(points, points[1:]))):
        expr = f"if(lt({x},{t1:.3f}),{v0}+({v1}-{v0})*({x}-{t0:.3f})/{t1 - t0:.3f},{expr})"
    return f"if(lt({x},{points[0][0]:.3f}),{points[0][1]},{expr})"


def _focus(events, axis):
    """Zoom centre (0-1) on one axis: follows an event's path while it's active, else 0.5."""
    expr = "0.5"
    for e in events:
        if e.get("path"):
            pts = sorted((p[0], p[axis]) for p in e["path"])
            expr = f"if(between(it,{e['t']:.3f},{e['t'] + e['dur']:.3f}),{_lerp(pts)},{expr})"
    return expr


def zoompan(events, w, h):
    """Punch-in zoom. events: [{"t": local seconds, "dur", "amount", "path"?}].

    "path" is [[local t, fx, fy], ...]: the zoom centre (0-1 of the frame) follows it, clamped so
    the view never leaves the frame."""
    if not events:
        return ""
    terms = "+".join(
        f"{e['amount']}*clip((it-{e['t']:.3f})/{ZOOM_RAMP},0,1)*lt(it,{e['t'] + e['dur']:.3f})"
        for e in events)
    x = f"clip(({_focus(events, 1)})*iw-iw/zoom/2,0,iw-iw/zoom)"
    y = f"clip(({_focus(events, 2)})*ih-ih/zoom/2,0,ih-ih/zoom)"
    return f",zoompan=z='1+{terms}':d=1:x='{x}':y='{y}':s={w}x{h}:fps={FPS}"


def _scaled(rect, info, layout):
    """Layout rects are measured on layout['source_size']; rescale to this clip's size."""
    sw, sh = layout.get("source_size", [info["width"], info["height"]])
    sx, sy = info["width"] / sw, info["height"] / sh
    x, y, w, h = rect
    x, y = max(0, round(x * sx)), max(0, round(y * sy))
    w = min(round(w * sx), info["width"] - x)
    h = min(round(h * sy), info["height"] - y)
    return [x, y, w, h]


FRIEND_SOURCE = [1920, 1080]   # a friend's layout numbers are measured on this frame size
FRIEND_FACE_HEIGHT = 640       # output px of the facecam part when the friend's row gives none


def _box(text):
    try:
        nums = [int(round(float(v))) for v in text.split(",")]
    except (AttributeError, ValueError):
        return None
    return nums if len(nums) == 4 else None


def friend_layout(row):
    """A stacked profile (like read_layout's) from a friend's row in notes/friends.md, or None when facecam or
    gameplay is empty or unreadable. Cells: facecam/gameplay "x,y,w,h", hide boxes split by ";", face_height."""
    if not row:
        return None
    face, game = _box(row.get("facecam")), _box(row.get("gameplay"))
    if not face or not game:
        return None
    hides = [b for b in (_box(h) for h in (row.get("hide") or "").split(";") if h.strip()) if b]
    try:
        fh = int(row.get("face_height") or FRIEND_FACE_HEIGHT)
    except ValueError:
        fh = FRIEND_FACE_HEIGHT
    return {"source_size": list(FRIEND_SOURCE), "facecam": face, "gameplay": game, "hide": hides,
            "face_height": fh, "game_focus_x": 0.5}


def chat_box(seg):
    """A segment's "chat" as the in-game chat source box [x, y, w, h], or None. A list of objects is the chat
    pop-ups of render.py ({"text", "at", ...}), not a box."""
    c = seg.get("chat")
    return c if isinstance(c, (list, tuple)) and len(c) == 4 and all(isinstance(v, (int, float)) for v in c) else None


def resolve_mode(seg, info):
    """auto: stacked when stream-layout.md has a profile for this clip's shape, else full/fit."""
    mode = seg.get("layout", "auto")
    if mode == "auto":
        mode = "stacked" if read_layout(info) else "full" if info["vertical"] else "fit"
    return mode


def segment_video(idx, info, seg, out, layout=None):
    """Filter chain for input #idx -> labeled vertical segment [out]. A given `layout` (a friend's POV) is used
    instead of notes/stream-layout.md and always stacks."""
    if layout:
        mode = "stacked"
    else:
        mode = resolve_mode(seg, info)
        layout = read_layout(info)
    if mode in ("stacked", "facecam") and not layout:
        sys.exit("Stacked layout needs facecam/gameplay numbers for this clip shape in "
                 "notes/stream-layout.md (or use \"layout\": \"full\"/\"fit\" for this segment).")
    b = float(seg.get("brighten", 0) or 0)
    eq = f",eq=brightness={b:.3f}:gamma={1 + 2 * b:.3f}" if b else ""
    zooms = [{"t": z["at"] - seg["start"], "dur": z.get("dur", 1.5), "amount": z.get("amount", 0.15),
              "target": z.get("target", "face"),
              "path": [[p[0] - seg["start"], p[1], p[2]] for p in z.get("path", [])]}
             for z in seg.get("zoom", [])]

    p = f"s{idx}"
    parts = [f"[{idx}:v]setpts=PTS-STARTPTS,fps={FPS}[{p}h0]"]
    cur = f"{p}h0"

    hides = list(seg.get("hide", []))
    if mode == "stacked":
        hides += [_scaled(r, info, layout) for r in layout.get("hide", [])]
    for k, (x, y, w, h) in enumerate(hides, 1):
        nxt = f"{p}h{k}"
        parts.append(f"[{cur}]split[{nxt}a][{nxt}b];[{nxt}b]crop={w}:{h}:{x}:{y},gblur=sigma=30[{nxt}c];"
                     f"[{nxt}a][{nxt}c]overlay={x}:{y}[{nxt}]")
        cur = nxt

    tail = ",setsar=1,format=yuv420p"
    if seg.get("tease"):  # flash-forward: black and white, a bit darker
        tail = ",hue=s=0,eq=brightness=-0.04:contrast=1.05" + tail
    if mode == "stacked":
        fh = even(seg.get("face_height", layout.get("face_height", 768)))
        gh = H - fh
        fx, fy, fw, fhh = _scaled(seg.get("facecam", layout["facecam"]), info, layout)
        gx, gy, gw, ghh = _scaled(seg.get("gameplay", layout["gameplay"]), info, layout)
        focus = seg.get("focus_x", layout.get("game_focus_x", 0.5))
        face_z = [z for z in zooms if z["target"] not in ("full", "game")]
        game_z = [z for z in zooms if z["target"] == "game"]
        full_z = [z for z in zooms if z["target"] == "full"]
        chat = chat_box(seg)
        parts.append(f"[{cur}]split=3[{p}f][{p}g][{p}c0]" if chat else f"[{cur}]split[{p}f][{p}g]")
        parts.append(f"[{p}f]crop={fw}:{fhh}:{fx}:{fy},{fill(W, fh)}{zoompan(face_z, W, fh)}[{p}fp]")
        parts.append(f"[{p}g]crop={gw}:{ghh}:{gx}:{gy},{fill(W, gh, focus)}{eq}{zoompan(game_z, W, gh)}[{p}gp]")
        if chat:  # a source box (the in-game chat) laid over the frame, clear of the TikTok UI
            cx, cy, cw, ch = _scaled(chat, info, layout)
            ow = even(seg.get("chat_width", W))
            parts.append(f"[{p}fp][{p}gp]vstack{zoompan(full_z, W, H)}[{p}st]")
            parts.append(f"[{p}c0]crop={cw}:{ch}:{cx}:{cy},scale={ow}:-2:flags=lanczos{eq}[{p}ch]")
            parts.append(f"[{p}st][{p}ch]overlay=(W-w)/2:{int(seg.get('chat_y', 1000))}{tail}[{out}]")
        else:
            parts.append(f"[{p}fp][{p}gp]vstack{zoompan(full_z, W, H)}{tail}[{out}]")
    elif mode == "full":
        focus = seg.get("focus_x", 0.5)
        parts.append(f"[{cur}]{fill(W, H, focus)}{eq}{zoompan(zooms, W, H)}{tail}[{out}]")
    elif mode == "fit":
        parts.append(f"[{cur}]split[{p}bg0][{p}fg0]")
        parts.append(f"[{p}bg0]{fill(W, H)},gblur=sigma=40,eq=brightness=-0.12[{p}bg]")
        parts.append(f"[{p}fg0]scale={W}:-2:flags=lanczos{eq}[{p}fg]")
        parts.append(f"[{p}bg][{p}fg]overlay=(W-w)/2:(H-h)/2{zoompan(zooms, W, H)}{tail}[{out}]")
    elif mode == "facecam":  # all focus on me: only the facecam, centred, over a blurred copy of itself
        fx, fy, fw, fhh = _scaled(seg.get("facecam", layout["facecam"]), info, layout)
        cw = even(seg.get("facecam_width", W))
        parts.append(f"[{cur}]crop={fw}:{fhh}:{fx}:{fy}{eq},split[{p}bg0][{p}fg0]")
        parts.append(f"[{p}bg0]{fill(W, H)},gblur=sigma=40,eq=brightness=-0.12[{p}bg]")
        parts.append(f"[{p}fg0]scale={cw}:-2:flags=lanczos[{p}fg]")
        parts.append(f"[{p}bg][{p}fg]overlay=(W-w)/2:(H-h)/2{zoompan(zooms, W, H)}{tail}[{out}]")
    else:
        sys.exit(f"Unknown layout '{mode}' (use auto, stacked, full, fit or facecam).")
    return ";".join(parts)


def outro_crop(crop, seg, info):
    """9:16 source box [x, y, w, h] for the outro freeze: centred on the facecam for stacked clips,
    else the middle of the frame. A plan "crop" wins."""
    if crop:
        return [int(v) for v in crop]
    layout = read_layout(info)
    if resolve_mode(seg, info) in ("stacked", "facecam") and layout:
        x, y, w, h = _scaled(seg.get("facecam", layout["facecam"]), info, layout)
        cx = x + w / 2
    else:
        y, h, cx = 0, info["height"], info["width"] / 2
    cw = min(even(h * W / H), info["width"])
    return [round(min(max(cx - cw / 2, 0), info["width"] - cw)), y, cw, h]


def outro_video(idx, crop, dur, out):
    """Input #idx's first frame, cropped to the face, held fullscreen for dur seconds -> [out]."""
    x, y, w, h = crop
    n = max(round(dur * FPS), 1)
    return (f"[{idx}:v]trim=end_frame=1,crop={w}:{h}:{x}:{y},{fill(W, H)},loop=loop={n - 1}:size=1,"
            f"setpts=N/{FPS}/TB,setsar=1,format=yuv420p[{out}]")


def talking_head(idx, info, focus_x, punch, out, zoom=None):
    """Recording #idx -> 1080x1920 @ 30 fps [out]. A horizontal one is cropped around focus_x (0-1),
    a vertical one centred; punch zooms in to PUNCH around the frame centre. zoom ({"from", "to", "fx",
    "fy", "dur"}) replaces the punch with a slow eased push from "from" to "to" over dur seconds,
    centred on (fx, fy); zoompan runs on a 2x frame so the slow move doesn't shake."""
    fx = 0.5 if info["vertical"] else focus_x
    zoom = dynamic_zoom(zoom) if zoom else (
        f",scale=trunc(iw*{PUNCH}/2)*2:trunc(ih*{PUNCH}/2)*2:flags=lanczos,crop={W}:{H}" if punch else "")
    return f"[{idx}:v]setpts=PTS-STARTPTS,fps={FPS},{fill(W, H, fx)}{zoom},setsar=1,format=yuv420p[{out}]"


def dynamic_zoom(z):
    p = f"clip(it/{max(z['dur'], 0.1):.3f},0,1)"
    zexpr = f"{z['from']}+({z['to']}-{z['from']})*{p}*{p}*(3-2*{p})"  # smoothstep: eases in and out
    x = f"clip({z['fx']}*iw-iw/zoom/2,0,iw-iw/zoom)"
    y = f"clip({z['fy']}*ih-ih/zoom/2,0,ih-ih/zoom)"
    return (f",scale={2 * W}:{2 * H}:flags=lanczos,"
            f"zoompan=z='{zexpr}':d=1:x='{x}':y='{y}':s={W}x{H}:fps={FPS}")


def logo_slam(base, logo, dur, width, y, bg, out, start=0.0):
    """Slam logo [logo] (RGBA) onto [base] -> [out]: width px wide at 100%, centred on (W/2, y).

    start is the output time of the logo's first frame (its pts already start there); the animation
    runs from it: 260% and tilted -> 92% -> 104% -> 100% in 280 ms (SLAM_KEYS), shown for dur
    seconds. bg="blur" blurs the base meanwhile ("none" leaves it). Outside that window the base
    passes through unchanged."""
    if bg not in ("blur", "none", "", None):
        sys.exit(f"Unknown logo background '{bg}' (use blur or none).")
    rel = f"(t-{start:.3f})"
    size = _lerp([(k[0], k[1]) for k in SLAM_KEYS], rel)
    angle = _lerp([(k[0], k[2]) for k in SLAM_KEYS], rel)
    window = f"between(t,{start:.3f},{start + dur:.3f})"
    parts = []
    if bg == "blur":
        parts.append(f"[{base}]gblur=sigma={SLAM_BLUR}:enable='{window}'[{out}bg]")
        base = f"{out}bg"
    # rotate (clockwise in ffmpeg, hence the minus) on a fixed canvas big enough for any angle,
    # then resize per frame (eval=frame)
    parts.append(f"[{logo}]fps={FPS},trim=end={start + dur:.3f},scale={width}:-1:flags=lanczos,"
                 f"rotate=a='-({angle})*PI/180':ow='hypot(iw,ih)':oh=ow:c=none,"
                 f"scale=w='iw*({size})':h=-1:eval=frame[{out}lg]")
    parts.append(f"[{base}][{out}lg]overlay=x=(W-w)/2:y={y}-h/2:eval=frame:eof_action=pass:"
                 f"enable='{window}',setsar=1,format=yuv420p[{out}]")
    return ";".join(parts)
