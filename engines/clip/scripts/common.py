"""Shared helpers for the ClipEditor pipeline: project paths, ffmpeg, probing, layout config.

All project paths are derived from this file's location, so the project works from any
folder on any PC. Intermediate files go to %LOCALAPPDATA%\\ClipEditor\\temp (never the
synced project folder).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MACHINE_FILE = Path.home() / ".claude" / "machine.json"   # unsynced, written by ~/claude-config (role: home|laptop)


def production_allowed(machine_file=None):
    """(ok, why): may this PC publish or run production automation? Only the PC whose role is "home". A missing,
    unreadable or malformed machine.json refuses too. Read on every call, so a long-running process follows a
    change. Same rule as ~/claude-config/scripts/guard.js --role home."""
    f = Path(machine_file) if machine_file is not None else MACHINE_FILE
    try:
        role = json.loads(f.read_text(encoding="utf-8-sig")).get("role")
    except (OSError, ValueError, AttributeError):
        return False, f"no readable {f}: run ~/claude-config/scripts/claude-config.ps1 first"
    if role != "home":
        return False, f'this PC has role "{role}"; publishing and production work run on the home PC only'
    return True, ""


# Two roots. CODE is the folder holding scripts/ and dashboard/ (this file's grandparent). DATA is where the
# user's data lives (data/, inbox/, output/, notes/, sfx/, overlays/, fonts/, share/): env CLIPEDITOR_DATA when
# set, else CODE, so the old single-folder layout keeps working. ROOT stays as an alias of DATA for those paths.
CODE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["CLIPEDITOR_DATA"]).resolve() if os.environ.get("CLIPEDITOR_DATA") else CODE
ROOT = DATA
NOTES = ROOT / "notes"
CLIP_NOTES = NOTES / "clips"
FONTS = ROOT / "fonts"
INBOX = ROOT / "inbox"
OUTPUT = ROOT / "output"
SFX = ROOT / "sfx"
MUSIC = ROOT / "music"
OVERLAYS = ROOT / "overlays"
LAYOUT_NOTE = NOTES / "stream-layout.md"
SFX_NOTE = NOTES / "sfx-library.md"
MUSIC_NOTE = NOTES / "music-library.md"

_local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
TEMP = Path(_local) / "ClipEditor" / "temp"
# Standalone tools (TwitchDownloaderCLI). Under the user profile, not %LOCALAPPDATA%: the desktop
# app virtualises LOCALAPPDATA writes, so the user's own Python would not see a tool placed there.
# Same parent as the speaker model (scripts/voice.py MODELS).
TOOLS = Path.home() / ".cache" / "clipeditor" / "tools"
CHAT_TOOL = "TwitchDownloaderCLI.exe"


def find_chat_tool():
    """TwitchDownloaderCLI (chat replay; Twitch has no official API for it): in TOOLS first, then on PATH."""
    local = TOOLS / CHAT_TOOL
    if local.is_file():
        return local
    found = shutil.which(CHAT_TOOL) or shutil.which("TwitchDownloaderCLI")
    return Path(found) if found else None

# Export target
W, H, FPS = 1080, 1920, 30
TARGET_LUFS = -14.0
TARGET_TP = -1.5

CAPTION_FONT_FILE = FONTS / "Anton-Regular.ttf"
CAPTION_FONT_NAME = "Anton"

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".ts", ".flv", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
STILL_EXTS = {".png", ".jpg", ".jpeg", ".webp"}  # single-frame images: probe() gives them no duration


def temp_dir(*parts):
    d = TEMP.joinpath(*parts)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _find_tool(name):
    found = shutil.which(name)
    if found:
        return found
    # winget puts its aliases here; a fresh install isn't on PATH until the shell restarts
    link = Path(_local) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    if link.exists():
        return str(link)
    sys.exit(f"{name} not found. Install it with:  winget install Gyan.FFmpeg")


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")


def resolve(p):
    """Project-relative (or absolute) path -> absolute Path."""
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def rel(p):
    """Absolute path -> project-relative string with forward slashes (for notes/logs)."""
    p = Path(p).resolve()
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def filter_path(p):
    """Quote a file path for use as a filter option value inside a filtergraph."""
    s = Path(p).resolve().as_posix()
    if "'" in s:
        sys.exit(f"Path contains an apostrophe, which ffmpeg filters can't take: {s}")
    return "'" + s.replace(":", r"\:") + "'"


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # Windows: no console window for a console child


def console_python(exe=None):
    """python.exe next to this interpreter (also when this is pythonw.exe), else the interpreter itself.

    Background scripts must run on this, started with CREATE_NO_WINDOW: the console interpreter gets a hidden
    console that its ffmpeg children share. Started on pythonw.exe (the dashboard's interpreter) a script has no
    console, so every uncaptured ffmpeg it runs opens its own console window and steals the focus."""
    exe = Path(exe or sys.executable)
    c = exe.with_name("python.exe")
    return str(c if c.exists() else exe)


def child_env(**extra):
    """The environment of a Python child process: ours, plus no bytecode (a child never writes __pycache__ into
    the code folder, which the app ships read-only), plus `extra`."""
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **extra}


def run(cmd, capture=False, cwd=None):
    """Run a command; on failure print the tail of stderr and exit.

    A captured run gets no console window: under the dashboard (pythonw, no console) each ffprobe would
    otherwise flash a terminal. An uncaptured run keeps the caller's console for its progress output."""
    res = subprocess.run(
        [str(c) for c in cmd], cwd=cwd, text=True, encoding="utf-8", errors="replace",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        creationflags=NO_WINDOW if capture else 0,
    )
    if res.returncode != 0:
        if capture and res.stderr:
            print("\n".join(res.stderr.strip().splitlines()[-25:]), file=sys.stderr)
        sys.exit(f"Command failed ({res.returncode}): {Path(str(cmd[0])).name} ...")
    return res


def has_alpha(pix_fmt):
    """True for pixel formats with an alpha channel: rgba, argb, bgra, yuva420p, ya8, gbrap ..."""
    return bool(pix_fmt) and bool(re.match(r"(yuva|gbra|ya\d|.*(rgba|argb|bgra|abgr))", pix_fmt))


def probe(path):
    """Basic stream info for a media file. Still images (png/jpg/webp) have "duration" None."""
    res = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format",
               "-show_streams", path], capture=True)
    info = json.loads(res.stdout)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    out = {"duration": float(info["format"].get("duration", 0) or 0), "has_audio": a is not None,
           "has_video": v is not None}
    if v:
        w, h = int(v["width"]), int(v["height"])
        rot = 0
        for sd in v.get("side_data_list", []):
            rot = int(sd.get("rotation", 0) or 0)
        if abs(rot) in (90, 270):
            w, h = h, w
        num, den = (v.get("avg_frame_rate") or "0/1").split("/")
        pix_fmt = v.get("pix_fmt") or ""
        out.update(width=w, height=h, fps=float(num) / float(den) if float(den) else 0.0,
                   vertical=h > w, pix_fmt=pix_fmt,
                   alpha=has_alpha(pix_fmt) or (v.get("tags") or {}).get("alpha_mode") == "1")  # vp9 webm
        if Path(str(path)).suffix.lower() in STILL_EXTS:
            out["duration"] = None
    return out


def fmt_time(t):
    m, s = divmod(max(t, 0), 60)
    return f"{int(m):02d}:{s:05.2f}"


def read_layout(info):
    """Layout profile for a clip, from the ```json block in notes/stream-layout.md.

    "vertical" is Twitch's own vertical export (camera on top, gameplay below), "horizontal" a
    normal 16:9 stream clip. None if that profile isn't measured or the aspect ratio differs.
    """
    if not LAYOUT_NOTE.exists():
        return None
    m = re.search(r"```json\s*\n(.*?)\n```", LAYOUT_NOTE.read_text(encoding="utf-8"), re.S)
    if not m:
        return None
    p = json.loads(m.group(1)).get("profiles", {}).get("vertical" if info["vertical"] else "horizontal")
    if not p or not p.get("facecam") or not p.get("gameplay"):
        return None
    sw, sh = p["source_size"]
    return p if abs(info["width"] / info["height"] - sw / sh) < 0.02 else None


def load_plan(path):
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    if not plan.get("segments"):
        sys.exit("Plan has no segments.")
    return plan


class NotHomePC(RuntimeError):
    """Publishing or production work was asked for on a PC whose role is not "home"."""


def require_home(what):
    """Raise NotHomePC unless production_allowed(). For library code: a thread or a request handler survives it."""
    ok, why = production_allowed()
    if not ok:
        raise NotHomePC(f"{what}: refused: {why}")
