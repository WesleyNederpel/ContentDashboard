"""Tests run against a throw-away DATA root built from tests/fixtures/data (a font, two tiny sfx, the layout and
friends notes), never against real user data. An outside CLIPEDITOR_DATA is ignored (it could point at live data);
CLIPEDITOR_TEST_USE_ENV=1 opts in. test_roots.py checks the env behaviour in subprocesses that set it themselves."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

if os.environ.get("CLIPEDITOR_TEST_USE_ENV") != "1" or not os.environ.get("CLIPEDITOR_DATA"):
    _tmp = tempfile.mkdtemp(prefix="clipeditor-test-data-")
    shutil.copytree(Path(__file__).resolve().parent / "fixtures" / "data", _tmp, dirs_exist_ok=True)
    os.environ["CLIPEDITOR_DATA"] = _tmp
    atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
