"""Build the animated .ass subtitle file: hook text at the top + word-by-word captions.

Captions show 1-3 words at a time, white with a thick black outline, the current word
highlighted, popping in on each new chunk. Positions are in output pixels (1080x1920).
"""
import re

from common import CAPTION_FONT_NAME, H, W
from speakers import PALETTE
from transcribe import words_of

CAPTION_Y = 1000      # center of the caption line; keep it out of the bottom 20% (y > 1536)
CAPTION_SIZE = 115
HOOK_Y = 636          # centre of the hook line; puts the letters (cap top to baseline) centred on the seam at y 640
HOOK_SIZE = 130
HOOK_FONT = "Segoe UI"  # bold, soft shadow; a Windows system font, so nothing to put in fonts/
HIGHLIGHT = "&H0000E6FF&"  # #FFE600 yellow, ASS colors are &HBBGGRR
MAX_WORDS, MAX_CHARS, MAX_GAP = 3, 14, 0.35
OUTRO_TEXT = "twitch.tv/*WesleyNederpel*"  # *word* in OUTRO_COLOR
OUTRO_COLOR = "#9146FF"  # Twitch purple, the same on every clip
OUTRO_Y, OUTRO_SIZE = 1480, 96  # lower third, above the TikTok UI
OUTRO_IN = 0.15       # the text slams in this long after the freeze-frame starts
OUTRO_SLAM_MS = 120   # big -> normal size; the outro SFX lands at the end of it
OUTRO_HIT = OUTRO_IN + OUTRO_SLAM_MS / 1000
BIG_MAX_SIZE = 230    # big words (announcements): tilted, huge, in the key colour, replacing the caption chunk
BIG_WIDTH = 960       # the text is sized to fit this many px (1080 wide minus margin)
BIG_CHAR_W = 0.32     # Anton: average glyph width in em (caps and digits)
SPEAKER_NEAR = 0.3    # a plan's "speakers" time picks the line that starts within this many seconds of it


HOOK_MAX_LINES = 2    # my feedback (2026-11-06): never more than 2 lines; a longer hook gets a smaller font
HOOK_WIDTH = 900      # px per line: 1080 minus the 40 px margins, outline, shadow and slack for libass balancing
HOOK_EM_SCALE = 0.75  # calibrated on rendered hooks (2026-11-06: "Ik wilde alleen" = 644 px at size 130)
HOOK_MIN_SIZE = 60
# Segoe UI Bold advance widths in em (approximate; no font library here). Unlisted: by case.
_SEGOE_B = {" ": 0.27, "i": 0.28, "j": 0.28, "l": 0.28, "f": 0.36, "t": 0.38, "r": 0.40, "s": 0.46,
            "z": 0.48, "c": 0.49, "m": 0.93, "w": 0.82, "I": 0.32, "J": 0.42, "M": 0.87, "W": 0.99,
            ".": 0.26, ",": 0.26, "'": 0.24, "!": 0.32, "?": 0.48, ":": 0.26, "-": 0.38}


def _hook_width(text, size):
    em = sum(_SEGOE_B.get(ch, 0.68 if ch.isupper() else 0.60 if ch.isdigit() else 0.58) for ch in text)
    return em * size * HOOK_EM_SCALE


def hook_lines(hook, size, width=HOOK_WIDTH):
    """How many lines the hook wraps to at this font size (word wrap, *key* markers left out)."""
    lines, cur = 1, ""
    for word in hook.replace("*", "").split():
        test = f"{cur} {word}" if cur else word
        if cur and _hook_width(test, size) > width:
            lines, cur = lines + 1, word
        else:
            cur = test
    return lines


def hook_fit_size(hook, size=HOOK_SIZE, max_lines=HOOK_MAX_LINES):
    """The largest font size up to `size` at which the hook fits on max_lines lines."""
    while size > HOOK_MIN_SIZE and hook_lines(hook, size) > max_lines:
        size -= 2
    return size


def _ts(t):
    t = max(t, 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_color(hex_rgb):
    """'#FF2D2D' -> '&H002D2DFF&' (ASS is BGR)."""
    h = hex_rgb.lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", h):
        raise ValueError(f"hook_color must look like #RRGGBB, got {hex_rgb!r}")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def _clean(word):
    w = word.replace("{", "(").replace("}", ")").replace("\\", "")
    return w.strip(".,;:\"“”„").upper()


def _tokens(text):
    """'Bounty-SMP.' -> ['BOUNTY', 'SMP']: upper case, punctuation dropped, '-' splits a word in two."""
    return re.sub(r"[^\w\s-]", "", text.upper()).replace("-", " ").split()


def mark_big(words, phrases):
    """Merge consecutive words that spell one of the phrases into a single {"big": True, "word": phrase}
    item (start of the first word, end of the last). Whole words only; the longest phrase wins."""
    toks = [_tokens(x["word"]) for x in words]
    todo = sorted(((p, _tokens(p)) for p in phrases or [] if _tokens(p)), key=lambda p: -len(p[1]))
    out, i = [], 0
    while i < len(words):
        for phrase, want in todo:
            pos, j = 0, i
            while pos < len(want) and j < len(words) and toks[j] and want[pos:pos + len(toks[j])] == toks[j]:
                pos += len(toks[j])
                j += 1
            if pos == len(want):
                out.append({"start": words[i]["start"], "end": words[j - 1]["end"], "word": phrase,
                            "seg": words[i]["seg"], "big": True})
                i = j
                break
        else:
            out.append(words[i])
            i += 1
    return out


def _speaker_lines(lines, overrides):
    """The lines of one clip with a segment's "speakers" ({"12.4": "name"}) applied: the line starting
    within SPEAKER_NEAR of that source time gets the name (sure)."""
    lines = [dict(x) for x in lines]
    for at, name in (overrides or {}).items():
        near = [x for x in lines if abs(x["start"] - float(at)) <= SPEAKER_NEAR]
        if near:
            min(near, key=lambda x: abs(x["start"] - float(at))).update(speaker=name, sure=True)
    return lines


def caption_words(plan, timeline, transcripts, speakers=None):
    """Map transcript words into output time. Words whose middle falls outside a segment are dropped.
    A segment's "words" ([[source start, end, "word"], ...]) replace the transcript, e.g. for game
    dialogue Whisper misses (those words get no speaker, unless a fourth item names one).
    speakers: {src: [line, ...]} from speakers.identify; a transcript word gets "speaker" and "sure" of the
    line containing its middle (source time). A segment's "speakers" {"<source start>": "<name>"} overrides."""
    replace = {k.lower(): v for k, v in plan.get("replace", {}).items()}
    out = []
    for t in timeline:
        seg = t["seg"]
        if seg.get("captions", not seg.get("tease")) is False:
            continue
        lines = []
        if seg.get("words"):
            words = [{"start": float(x[0]), "end": float(x[1]), "word": x[2]}
                     | ({"speaker": x[3], "sure": True} if len(x) > 3 and x[3] else {}) for x in seg["words"]]
        elif t["src"] in transcripts:
            words = words_of(transcripts[t["src"]])
            lines = _speaker_lines((speakers or {}).get(t["src"], []), seg.get("speakers"))
        else:
            continue
        for w in words:
            mid = (w["start"] + w["end"]) / 2
            if not seg["start"] <= mid < seg["end"]:
                continue
            line = next((x for x in lines if x["start"] <= mid <= x["end"]), None)
            text = w["word"]
            key = text.lower().strip(".,!?…\"'")
            if key in replace:
                text = replace[key]
                if not text:
                    continue
            s = t["offset"] + max(w["start"], seg["start"]) - seg["start"]
            e = t["offset"] + min(w["end"], seg["end"]) - seg["start"]
            if text[:1] in ".," and text[1:2].isdigit() and out and out[-1]["seg"] == t["i"]:
                out[-1].update(word=out[-1]["word"] + text, end=e)  # Whisper splits "20.000" into "20" ".000"
                continue
            out.append({"start": s, "end": max(e, s + 0.08), "word": text, "seg": t["i"]})
            if w.get("speaker"):
                out[-1].update(speaker=w["speaker"], sure=w["sure"])
            elif line:
                out[-1].update(speaker=line["speaker"], sure=line["sure"])
    return out


def chunk(words):
    chunks, cur = [], []
    for w in words:
        if cur:
            prev = cur[-1]
            chars = sum(len(x["word"]) for x in cur) + len(w["word"])
            if (w.get("big") or prev.get("big") or len(cur) >= MAX_WORDS or chars > MAX_CHARS
                    or w["start"] - prev["end"] > MAX_GAP or w["seg"] != prev["seg"]
                    or w.get("speaker") != prev.get("speaker") or prev["word"][-1:] in ".!?,…"):
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def _speaker_colors(words, given):
    """{speaker: ASS colour} for the speakers in `words`: from `given` (name -> #RRGGBB), else (unknown-1 ...)
    the next PALETTE colour not used by `given`, in order of first appearance."""
    taken = {c.upper() for c in given.values()}
    free = [c for c in PALETTE if c.upper() not in taken] or PALETTE
    out, unknown = {}, 0
    for x in words:
        name = x.get("speaker")
        if not name or name in out:
            continue
        if name in given:
            out[name] = _ass_color(given[name])
        else:
            out[name] = _ass_color(free[unknown % len(free)])
            unknown += 1
    return out


def write_ass(path, words, total, hook=None, opts=None, outro=None):
    """outro: {"start", "y"?} from render.py / announce.py (y: the slam's centre, default OUTRO_Y); hook and captions stop there, the twitch.tv slam runs to the end.
    opts["speaker_colors"] ({name: "#RRGGBB"}): the active word takes its speaker's colour, else HIGHLIGHT."""
    opts = opts or {}
    cy = opts.get("caption_y", CAPTION_Y)
    hy = opts.get("hook_y", HOOK_Y)
    color = _ass_color(opts["hook_color"]) if opts.get("hook_color") else HIGHLIGHT
    key = lambda s, c=color: re.sub(r"\*([^*]+)\*", rf"{{\\c{c}}}\1{{\\c&H00FFFFFF&}}", s)  # noqa: E731
    clip_end = outro["start"] if outro else total
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{CAPTION_FONT_NAME},{opts.get('caption_size', CAPTION_SIZE)},&H00FFFFFF,&H00FFFFFF,"
        "&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,9,4,5,120,180,0,1",
        f"Style: Hook,{opts.get('hook_font', HOOK_FONT)},{opts.get('hook_size', HOOK_SIZE)},&H00FFFFFF,&H00FFFFFF,"
        "&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,3,4,5,40,40,0,1",
    ]
    if opts.get("big"):  # no margins: a big word is wider than the caption box and must not wrap
        lines.append(f"Style: Big,{CAPTION_FONT_NAME},{CAPTION_SIZE},&H00FFFFFF,&H00FFFFFF,"
                     "&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,13,6,5,0,0,0,1")
    lines += [
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook:
        end = min(opts.get("hook_dur") or clip_end, clip_end)
        text = key(hook.replace("{", "(").replace("}", ")").replace("\n", "\\N"))  # *word* -> key color
        size = opts.get("hook_size", HOOK_SIZE)
        fit = hook_fit_size(hook, size)
        fs = f"\\fs{fit}" if fit != size else ""   # a hook that already fits keeps its exact old line
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,"
                     f"{{\\pos({W // 2},{hy}){fs}\\blur2\\fscx70\\fscy70\\t(0,120,\\fscx100\\fscy100)}}{text}")
    if outro:  # slam from 260% with a small wobble that settles
        s = OUTRO_SLAM_MS
        slam = (f"\\fscx260\\fscy260\\frz-8\\t(0,{s},\\fscx92\\fscy92\\frz3)"
                f"\\t({s},{s + 80},\\fscx104\\fscy104\\frz-1.5)\\t({s + 80},{s + 160},\\fscx100\\fscy100\\frz0)")
        lines.append(f"Dialogue: 1,{_ts(outro['start'] + OUTRO_IN)},{_ts(total)},Hook,,0,0,0,,"
                     f"{{\\pos({W // 2},{outro.get('y', OUTRO_Y)})\\fs{OUTRO_SIZE}\\blur2{slam}}}{key(OUTRO_TEXT, _ass_color(OUTRO_COLOR))}")

    big_color = _ass_color(opts.get("key_color", "#FFE600"))
    chunks = chunk(mark_big(words, opts.get("big")) if opts.get("big") else words)
    spk = _speaker_colors(words, opts.get("speaker_colors") or {})
    for j, c in enumerate(chunks):
        nxt = chunks[j + 1][0]["start"] if j + 1 < len(chunks) else clip_end
        end = nxt if nxt - c[-1]["end"] < 0.6 else c[-1]["end"] + 0.3
        end = min(end, nxt, clip_end)
        if c[0].get("big"):  # one tilted key-colour line instead of the word-by-word caption
            text = _clean(c[0]["word"])
            size = min(BIG_MAX_SIZE, int(BIG_WIDTH / (BIG_CHAR_W * len(text))))
            if end > c[0]["start"]:
                lines.append(f"Dialogue: 0,{_ts(c[0]['start'])},{_ts(end)},Big,,0,0,0,,"
                             f"{{\\pos({W // 2},{cy})\\frz4\\c{big_color}\\fs{size}"
                             f"\\fscx70\\fscy70\\t(0,100,\\fscx100\\fscy100)}}{text}")
            continue
        for i, w in enumerate(c):
            s = c[0]["start"] if i == 0 else w["start"]
            e = c[i + 1]["start"] if i + 1 < len(c) else end
            if e <= s:
                continue
            text = " ".join(
                f"{{\\c{spk.get(x.get('speaker'), HIGHLIGHT)}}}{_clean(x['word'])}{{\\c&H00FFFFFF&}}"
                if k == i else _clean(x["word"])
                for k, x in enumerate(c))
            pop = "\\fscx80\\fscy80\\t(0,80,\\fscx100\\fscy100)" if i == 0 else ""
            lines.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Caption,,0,0,0,,{{\\pos({W // 2},{cy}){pop}}}{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return chunks
