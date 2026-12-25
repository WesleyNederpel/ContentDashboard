"""Tests run against a throw-away DATA root built from tests/fixtures/data (a font, two tiny sfx, the layout and
friends notes), never against real user data. An outside CLIPEDITOR_DATA is ignored (it could point at live data);
CLIPEDITOR_TEST_USE_ENV=1 opts in. test_roots.py checks the env behaviour in subprocesses that set it themselves."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

if os.environ.get("CLIPEDITOR_TEST_USE_ENV") != "1" or not os.environ.get("CLIPEDITOR_DATA"):
    _tmp = tempfile.mkdtemp(prefix="clipeditor-test-data-")
    shutil.copytree(Path(__file__).resolve().parent / "fixtures" / "data", _tmp, dirs_exist_ok=True)
    os.environ["CLIPEDITOR_DATA"] = _tmp
    atexit.register(shutil.rmtree, _tmp, ignore_errors=True)

# The home-only rule reads ~/.claude/machine.json: give the tests their own "home" one (test_home_only.py
# overrides it), so they pass on either PC.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import common  # noqa: E402  (after CLIPEDITOR_DATA is set)

_machine = Path(tempfile.mkdtemp(prefix="clipeditor-test-machine-")) / "machine.json"
_machine.write_text('{"role": "home"}', encoding="utf-8")
atexit.register(shutil.rmtree, _machine.parent, ignore_errors=True)
common.MACHINE_FILE = _machine
