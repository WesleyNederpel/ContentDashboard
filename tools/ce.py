"""ce.py <script[.py]> [args]: run a ClipEditor script of the installed app, inside this process.

Usage: python [-u] ce.py prep.py   (or pythonw). Scripts come from ..\\engines\\clip\\scripts next to this folder.
CLIPEDITOR_DATA comes only from clipData in %APPDATA%\\WesleyNederpel Stream App\\settings.json (an inherited one is
overwritten). Python 3.12 only. No subprocess: killing this process kills the script (no orphaned watchers).
"""
import json
import os
import runpy
import sys
from pathlib import Path

APP_NAME = "WesleyNederpel Stream App"


def fail(message: str) -> "None":
    line = "ce: " + message
    if sys.stderr is not None:
        print(line, file=sys.stderr)
    else:  # pythonw: nobody sees stderr, keep a trace
        try:
            log = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "StreamApp" / "logs" / "ce.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    sys.exit(2)


def clip_data() -> str:
    path = Path(os.environ.get("APPDATA", "")) / APP_NAME / "settings.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig")).get("clipData")
    except (OSError, ValueError, AttributeError):
        value = None
    if not isinstance(value, str) or not value.strip():
        fail(f'no clipData in "{path}". Set the ClipEditor data folder there first.')
    return value


def main() -> None:
    if len(sys.argv) < 2 or not sys.argv[1]:
        fail("usage: ce.py <script[.py]> [arguments]")
    name = sys.argv[1]
    if not name.lower().endswith(".py"):
        name += ".py"
    if name != Path(name).name or name.startswith(".") or name in ("", ".py"):
        fail(f'"{sys.argv[1]}" must be a plain script file name (no path)')
    code = Path(__file__).resolve().parent.parent / "engines" / "clip"
    scripts = code / "scripts"
    script = scripts / name
    if not script.is_file():
        fail(f'no script "{name}" in "{scripts}"')
    if sys.version_info[:2] != (3, 12):
        fail("Python 3.12 is needed but this is " + ".".join(map(str, sys.version_info[:3])))
    os.environ["CLIPEDITOR_DATA"] = clip_data()
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONUNBUFFERED"] = "1"
    sys.dont_write_bytecode = True
    sys.argv = [str(script), *sys.argv[2:]]
    sys.path[0] = str(scripts)
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
