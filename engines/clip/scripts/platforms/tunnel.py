"""One video behind a temporary public URL (Instagram fetches a Trial Reel by video_url).

Serves a temp copy of the one file on 127.0.0.1 and exposes it through a cloudflared quick tunnel
(no account needed). Both processes and the copy are gone when the `with` ends.
"""
import contextlib
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import common
from platforms.base import PlatformError


class TunnelError(PlatformError):
    """The public link could not be made: the upload is tried again at the next run."""


TUNNEL_MISSING = ("cloudflared not found: put cloudflared.exe in "
                  r"%USERPROFILE%\.cache\clipeditor\tools\cloudflared.exe (or on PATH)")
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
TRIES, TRY_WAIT = 20, 3
FIRST_WAIT = 10   # a lookup before Cloudflare made the address is cached by Windows as "does not exist" for minutes


def find_cloudflared():
    home = os.environ.get("USERPROFILE")
    if home:
        exe = Path(home) / ".cache" / "clipeditor" / "tools" / "cloudflared.exe"
        if exe.exists():
            return exe
    found = shutil.which("cloudflared")
    return Path(found) if found else None


def _head_ok(url):
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _read_url(proc, timeout):
    """First trycloudflare URL in the process output; None on timeout; PlatformError if the process ended."""
    lines = queue.Queue()

    def pump():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        try:
            line = lines.get(timeout=left)
        except queue.Empty:
            return None
        if line is None:
            try:
                code = proc.wait(timeout=2)
            except Exception:
                code = None
            raise TunnelError("The tunnel process exited before it gave a public address"
                                + (f" (exit code {code})" if code is not None else ""))
        m = URL_RE.search(line)
        if m:
            return m.group(0)


def _stop(proc):
    """Terminate, wait for the exit (kill as fallback) and close the pipe, so Windows releases the files."""
    try:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    except Exception:
        pass
    try:
        proc.stdout.close()
    except Exception:
        pass


@contextlib.contextmanager
def serve_file(path, cloudflared=None, popen=subprocess.Popen, ready_timeout=60, check=_head_ok,
               sleep=time.sleep):
    cloudflared = cloudflared or find_cloudflared()
    if not cloudflared:
        raise TunnelError(TUNNEL_MISSING)
    path = Path(path)
    folder = common.TEMP / "tunnel" / uuid.uuid4().hex
    procs = []
    try:
        folder.mkdir(parents=True)
        shutil.copy2(path, folder / path.name)
        port = _free_port()
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}   # no console windows
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **hidden}
        procs.append(popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
                            "--directory", str(folder)], **quiet))
        cf = popen([str(cloudflared), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **hidden)
        procs.append(cf)
        base = _read_url(cf, ready_timeout)
        if not base:
            raise TunnelError(f"The tunnel gave no public address within {ready_timeout} s")
        url = f"{base}/{urllib.parse.quote(path.name)}"
        sleep(FIRST_WAIT)
        for i in range(TRIES):
            if check(url):
                break
            if i < TRIES - 1:
                sleep(TRY_WAIT)
        else:
            raise TunnelError("The tunnel address never became reachable")
        yield url
    finally:
        for p in reversed(procs):
            _stop(p)
        shutil.rmtree(folder, ignore_errors=True)
