"""Twitch-style chat pop-up ("Chatter: <message>") drawn locally, for the plan's "chat" key.
Design: notes/chat-bubble-design.md.

    python scripts/chatbubble.py "me vader helpt HAHAHAHAH"     # makes the PNG, prints its path and size

The text width is measured from the font's own metrics (a small TrueType reader: cmap format 4, hmtx, head),
so the bubble fits the text; one ffmpeg call then draws it: a dark colour source of that size, "Chatter" in
Twitch purple and ": <message>" in white (two drawtext reading text files, so no escaping), rounded corners
through geq alpha. A message too long for one line wraps onto more lines (at spaces; a word longer than a line
by characters), the next lines starting under "Chatter" as in Twitch chat: nothing is ever cut off (my feedback,
2026-11-28). The PNG is made at output size (100 px tall for one line, LINE_H more per extra line) and cached in
temp/chat/ by a hash of text, font and size. The name is always "Chatter", never the viewer's.
"""
import hashlib
import json
import os
import struct
import subprocess  # noqa: F401  (tests patch chatbubble.subprocess.run; common.run uses the same module)
import sys
from pathlib import Path

import common
from common import FFMPEG, FONTS, filter_path

NAME = "Chatter"              # never the viewer's real name (my rule, 2026-11-22)
MAX_WIDTH = 780               # px at output size: centred, so it ends at x 930, left of TikTok's buttons
HEIGHT = 100                  # px at output size, one line
FONT_SIZE = 34
LINE_H = 46                   # px per line
PAD_V = (HEIGHT - LINE_H) // 2
PAD_L, PAD_R = 40, 34
RADIUS = 36                   # corner radius, px
BG, NAME_COLOR, TEXT_COLOR = "0x18181b", "0x9146ff", "0xffffff"
VERSION = 2                   # part of the cache key: bump when the look changes


def font_path():
    """Segoe UI Bold from the Windows fonts folder (through %WINDIR%), else the caption font in fonts/."""
    windir = os.environ.get("WINDIR")
    if windir:
        p = Path(windir) / "Fonts" / "segoeuib.ttf"
        if p.is_file():
            return p
    return FONTS / "Anton-Regular.ttf"


class Font:
    """Advance widths of a TrueType font: cmap (format 4, BMP) + hmtx + head unitsPerEm. No kerning."""

    def __init__(self, path):
        data = Path(path).read_bytes()
        n = struct.unpack_from(">H", data, 4)[0]
        tables = {}
        for i in range(n):
            tag, _, off, length = struct.unpack_from(">4sLLL", data, 12 + 16 * i)
            tables[tag.decode("latin-1")] = (off, length)
        self.units_per_em = struct.unpack_from(">H", data, tables["head"][0] + 18)[0]
        n_metrics = struct.unpack_from(">H", data, tables["hhea"][0] + 34)[0]
        hmtx = tables["hmtx"][0]
        self._adv = [struct.unpack_from(">H", data, hmtx + 4 * i)[0] for i in range(n_metrics)]
        self._map = self._cmap4(data, tables["cmap"][0])
        self._cache = {}

    @staticmethod
    def _cmap4(data, base):
        """{codepoint: glyph} from the first format-4 subtable (Windows Unicode BMP preferred)."""
        count = struct.unpack_from(">H", data, base + 2)[0]
        subs = []
        for i in range(count):
            pid, eid, off = struct.unpack_from(">HHL", data, base + 4 + 8 * i)
            if struct.unpack_from(">H", data, base + off)[0] == 4:
                subs.append(((pid, eid) != (3, 1), base + off))
        if not subs:
            raise ValueError("font has no cmap format 4 table")
        t = sorted(subs)[0][1]
        seg2 = struct.unpack_from(">H", data, t + 6)[0]
        segs = seg2 // 2
        ends = struct.unpack_from(f">{segs}H", data, t + 14)
        starts = struct.unpack_from(f">{segs}H", data, t + 16 + seg2)
        deltas = struct.unpack_from(f">{segs}h", data, t + 16 + 2 * seg2)
        ro_base = t + 16 + 3 * seg2
        ranges = struct.unpack_from(f">{segs}H", data, ro_base)
        out = {}
        for i in range(segs):
            if starts[i] == 0xFFFF:
                continue
            for c in range(starts[i], ends[i] + 1):
                if ranges[i] == 0:
                    g = (c + deltas[i]) & 0xFFFF
                else:
                    at = ro_base + 2 * i + ranges[i] + 2 * (c - starts[i])
                    g = struct.unpack_from(">H", data, at)[0]
                    g = (g + deltas[i]) & 0xFFFF if g else 0
                if g:
                    out[c] = g
        return out

    def has(self, ch):
        return ord(ch) in self._map

    def advance(self, ch):
        """Advance width in font units (a character the font lacks counts as glyph 0, .notdef)."""
        g = self._map.get(ord(ch), 0)
        return self._adv[min(g, len(self._adv) - 1)]

    def width(self, text, size):
        return sum(self.advance(ch) for ch in text) * size / self.units_per_em


def _font(path):
    path = Path(path)
    key = str(path)
    if key not in _FONTS:
        _FONTS[key] = Font(path)
    return _FONTS[key]


_FONTS = {}


def _wrap(font, words, first_room, room):
    """Greedy word wrap: the first line has first_room (after "Chatter: "), the others room."""
    lines, cur = [], ""
    for w in words:
        limit = first_room if not lines else room
        if cur and font.width(f"{cur} {w}", FONT_SIZE) <= limit:
            cur = f"{cur} {w}"
            continue
        if cur:
            lines.append(cur)
            cur, limit = "", room
        while font.width(w, FONT_SIZE) > limit:   # a word longer than a line: break it by characters
            n = len(w)
            while n > 1 and font.width(w[:n], FONT_SIZE) > limit:
                n -= 1
            lines.append(w[:n])
            w, limit = w[n:], room
        cur = w
    lines.append(cur)
    return lines


def fit(text, max_width=MAX_WIDTH):
    """The bubble's layout without drawing it: {"name", "text" (the whole message), "lines" (the message
    wrapped; the first line follows "Chatter: "), "width", "height", "font"}. Nothing is cut off."""
    full = " ".join(str(text).split())
    path = font_path()
    font = _font(path)
    room = max_width - PAD_L - PAD_R
    lines = _wrap(font, full.split(" ") if full else [""], room - font.width(NAME + ": ", FONT_SIZE), room)
    widths = [font.width(f"{NAME}: {lines[0]}", FONT_SIZE)] + [font.width(x, FONT_SIZE) for x in lines[1:]]
    width = PAD_L + max(widths) + PAD_R
    return {"name": NAME, "text": full, "lines": lines, "width": int(round(width)),
            "height": 2 * PAD_V + LINE_H * len(lines), "font": path}


def _key(f):
    raw = json.dumps([VERSION, f["lines"], str(f["font"]), FONT_SIZE, f["width"]], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _corners(w, h, r):
    """geq alpha: opaque inside a rounded rectangle, anti-aliased edge."""
    dx = f"max(0,max({r}-X-0.5,X+0.5-{w - r}))"
    dy = f"max(0,max({r}-Y-0.5,Y+0.5-{h - r}))"
    return f"255*clip({r}+0.5-hypot({dx},{dy}),0,1)"


def command(f, name_file, line_files, out):
    """The one ffmpeg call that draws bubble layout `f` into `out` (PNG with alpha): the name, then one
    drawtext per message line (line_files[0] holds ": <first line>")."""
    font = _font(f["font"])
    base = lambda i: round(PAD_V + i * LINE_H + LINE_H / 2 + 0.36 * FONT_SIZE)  # noqa: E731  capitals centred
    opts = f"fontfile={filter_path(f['font'])}:expansion=none:fontsize={FONT_SIZE}:y_align=baseline"
    parts = [f"drawtext={opts}:y={base(0)}:textfile={filter_path(name_file)}:fontcolor={NAME_COLOR}:x={PAD_L}"]
    for i, lf in enumerate(line_files):
        x = f"{PAD_L + font.width(NAME, FONT_SIZE):.1f}" if i == 0 else f"{PAD_L}"
        parts.append(f"drawtext={opts}:y={base(i)}:textfile={filter_path(lf)}:fontcolor={TEXT_COLOR}:x={x}")
    graph = (f"color=c={BG}:s={f['width']}x{f['height']}:d=1,format=rgba,{','.join(parts)},"
             f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{_corners(f['width'], f['height'], RADIUS)}'")
    return [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", graph, "-frames:v", "1", "-pix_fmt", "rgba",
            "-c:v", "png", str(out)]


def bubble(text, max_width=MAX_WIDTH):
    """fit() plus "file": the PNG (made once, then taken from the cache in temp/chat/)."""
    f = fit(text, max_width)
    d = common.temp_dir("chat")
    key = _key(f)
    out = d / f"{key}.png"
    if not out.is_file():
        name_file = d / f"{key}-name.txt"
        name_file.write_text(f["name"], encoding="utf-8")
        line_files = []
        for i, line in enumerate(f["lines"]):
            lf = d / f"{key}-msg{i}.txt"
            lf.write_text(f": {line}" if i == 0 else line, encoding="utf-8")
            line_files.append(lf)
        part = d / f"{key}.part.png"
        common.run(command(f, name_file, line_files, part), capture=True)
        os.replace(part, out)
    return {**f, "file": out}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args:
        sys.exit(__doc__)
    b = bubble(" ".join(args))
    print(f"{b['file']}  {b['width']}x{b['height']}  {len(b['lines'])} line(s)")


if __name__ == "__main__":
    main()
