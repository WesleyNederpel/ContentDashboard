"""What every platform connector shares: the Post record, the error type and a small JSON HTTP helper."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass


@dataclass
class Post:
    platform: str
    post_id: str
    url: str
    caption: str
    posted_at: str          # ISO 8601, UTC ("2026-11-02T14:00:00Z")
    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None = None
    fetched_at: str = ""
    source: str = "api"     # "api" or "manual"
    duration: float | None = None   # seconds; None when the platform does not say

    def to_row(self):
        return asdict(self)


class PlatformError(Exception):
    """A platform call failed; reconnect=True means the login/key must be renewed by me."""

    def __init__(self, message, reconnect=False):
        super().__init__(message)
        self.reconnect = reconnect


def as_int(v):
    """Counts as int; None for missing/hidden. Accepts "1.234", "1,234", "12,5K", "2M"."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().replace(" ", "")
    if not s:
        return None
    m = re.fullmatch(r"([\d.,]+)([KkMm])", s)
    if m:
        return int(round(float(m.group(1).replace(",", ".")) * (1000 if m.group(2) in "Kk" else 1000000)))
    digits = re.sub(r"[.,]", "", s)
    return int(digits) if digits.isdigit() else None


def http_raw(method, url, data=None, headers=None, timeout=120):
    """One request with raw bytes: (status, headers, JSON body or {}). Errors as in http_json."""
    req = urllib.request.Request(url, data=data, headers=dict(headers or {}), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
            try:
                body = json.loads(text) if text.strip() else {}
            except ValueError:
                body = {}
            return resp.status, dict(resp.headers.items()), body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise PlatformError(f"HTTP {e.code}: {_message(body)}", reconnect=e.code in (401, 403)) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise PlatformError(f"request failed: {e}") from None


def _message(body):
    try:
        data = json.loads(body)
    except ValueError:
        return body[:200]
    err = data.get("error", data)
    if isinstance(err, dict):
        return err.get("message") or err.get("error_description") or json.dumps(err)[:200]
    return str(data.get("error_description") or err)[:200]


def http_json(method, url, params=None, data=None, form=False, headers=None, timeout=20):
    """One JSON request. HTTP 401/403 -> PlatformError(reconnect=True), other failures -> PlatformError."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body, hdrs = None, dict(headers or {})
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = json.dumps(data).encode()
            hdrs.setdefault("Content-Type", "application/json; charset=UTF-8")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        expired = re.search(r'"code"\s*:\s*190\b', body)  # Meta: HTTP 400 + OAuthException 190 = token expired
        raise PlatformError(f"HTTP {e.code}: {_message(body)}", reconnect=e.code in (401, 403) or bool(expired)) from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise PlatformError(f"request failed: {e}") from None
