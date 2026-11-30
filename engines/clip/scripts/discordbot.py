"""The Discord review bot (design: notes/discord-review-design.md): a thin adapter around discordsync.py.

Runs inside the dashboard process on the processor PC only. A daemon thread runs the discord.py client; every 10 s
`tick()` polls the dashboard's own HTTP API (/api/review, /api/activity, /api/claude, /api/posting/day), lets
discordsync.sync decide what to post, edit or close, carries out at most MAX_SENDS new messages (the rest on later
ticks) and saves the bookkeeping in data/discord.json when it changed. A PC that is no longer the processor skips
the sync. A button or modal (`handle`) is answered at once (refusal, modal or defer), then sent to the same
dashboard route the Review card uses, and the result or the dashboard's error sentence comes back as a follow-up.

`discord` is imported only inside functions: without the library this module still imports, and `status()` says
`not installed`. Every decision lives in plain methods that the tests drive with fake client/interaction objects;
only `_DiscordUI` and `_discord_client` touch the real library.
"""
import asyncio
import functools
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import common
import credentials
import discordsync
import postqueue
import statsstore
import streams

LIMIT = 9_500_000                 # bytes per attached video
POLL = 10                         # seconds between ticks
DAY_EVERY = 300                   # GET /api/posting/day at most this often (ruling B), from 08:00 Dutch time
RETRY_AFTER = 60                  # seconds before a failed connection or op is tried again (ops: doubling)
MAX_BACKOFF = 30 * 60
MAX_SENDS = 3                     # new messages / replies per tick (each may upload or re-encode a video)
BOOK_TRIES = 3                    # reads of an unreadable discord.json before the bot refuses to sync
LOG = common.TEMP / "discord.log"   # under pythonw --background stderr goes nowhere
LOG_MAX = 1_000_000               # bytes; a bigger log moves to discord.log.1
NOT_PROCESSOR = "not the processor PC"
BOOK_BAD = "discord.json unreadable"
BOOK_BAD_TEXT = "data/discord.json is unreadable; review on the dashboard until it is fixed (see discord.log)."
FAILED_TEXT = "Something went wrong; see discord.log in the ClipEditor temp folder."
NOT_OWNER = "Only Wesley can review here."
TOO_BIG = "too big for Discord: watch it on the dashboard"
UNKNOWN = "This clip is no longer known here: review it on the dashboard."
TEST_TEXT = "ClipEditor test message: the review bot is connected and can post here."
# the buttons that open a text box first: (title, [(field id, label, required)])
MODALS = {"fb": ("Feedback", [("text", "Feedback", True)]),
          "fbb": ("Feedback on both", [("text", "Feedback for both", True)]),
          "rj": ("Reject", [("text", "Reason (optional)", False)]),
          "pf": ("Pick + feedback", [("feedback", "Feedback", True), ("why", "Why this one? (optional)", False)])}
ENDS_ITEM = ("ap", "rj", "pk", "pf")


def have_library():
    try:
        import discord  # noqa: F401
    except ImportError:
        return False
    return True


def clip(text, n):
    """text cut to at most n characters (Discord limits: 2000 message, 100 thread name, 80 label)."""
    text = str(text or "")
    return text if len(text) <= n else text[:n - 1] + "…"


def fit(body, line):
    """body cut so that a new last line fits in one Discord message, then the line."""
    return discordsync.with_line(body, line)


def too_large(e):
    """True for Discord refusing an upload by size (HTTP 413 / code 40005), not for any other send error."""
    return getattr(e, "status", None) == 413 or getattr(e, "code", None) == 40005


def rows(buttons):
    """Buttons wrapped into action rows of at most 5; a select menu takes a row of its own."""
    out, row = [], []
    for b in buttons:
        if b.get("style") == "select":
            if row:
                out.append(row)
                row = []
            out.append([b])
        else:
            if len(row) == 5:
                out.append(row)
                row = []
            row.append(b)
    if row:
        out.append(row)
    return out[:5]


def modal_values(data):
    """{field id: value} of a modal submit (action rows, or labels holding one component)."""
    out = {}

    def walk(c):
        if isinstance(c, dict):
            if "value" in c and "custom_id" in c:
                out[c["custom_id"]] = c["value"]
            for k in ("components", "component"):
                v = c.get(k)
                for x in (v if isinstance(v, list) else [v] if v else []):
                    walk(x)
    walk(data)
    return out


def _log(msg):
    """One line to stderr (when there is one) and to LOG (capped at LOG_MAX: the old file moves to .1)."""
    if sys.stderr is not None:
        print(f"discord: {msg}", file=sys.stderr, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.is_file() and LOG.stat().st_size > LOG_MAX:
            LOG.replace(LOG.with_name(LOG.name + ".1"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except OSError:
        pass


def _duration(path):
    """The video's length in seconds, or None when ffprobe cannot tell."""
    try:
        return float(common.probe(path)["duration"])
    except Exception:  # noqa: BLE001 - unknown: small_copy is tried
        return None


def copy_hopeless(duration, limit=LIMIT):
    """True when no small copy can fit: the bitrate it needs is below small_copy's floor (128 kb/s audio assumed)."""
    return bool(duration) and limit * 8 * 0.95 / duration - 128_000 < postqueue.SMALL_COPY_MIN_VIDEO


class Bot:
    def __init__(self, app, client_factory=None, http=None, ui=None, settings=None, now=time.time,
                 status_path=None, temp_dir=None):
        self.app = app
        self.client_factory = client_factory or _discord_client
        self.http = http or self._http
        self.ui = ui or _DiscordUI()
        self.settings = settings or (lambda: dict(credentials.get("discord")))
        self.now = now
        self.status_path = Path(status_path) if status_path else common.TEMP / "discord-status.json"
        self.temp_dir = Path(temp_dir) if temp_dir else common.TEMP / "discord"
        self.book_path = Path(app.data_dir) / "discord.json"
        self.book = self._load_book()
        self.client = self.channel = self._loop = self._thread = None
        self._state = "off"
        self._stop = threading.Event()
        self._claude = {"active": True}       # last known; None would start the reminder clock
        self._day, self._day_at = None, None
        self._lock_pair = None
        self._backoff = {}                    # retry key -> (not before, delay): failed ops (in memory)

    # ---- status ---------------------------------------------------------------------------------------------
    def status(self):
        if not streams.is_processor():
            return NOT_PROCESSOR
        if not have_library():
            return "not installed"
        if not self.settings().get("on"):
            return "off"
        return self._state

    def _set_state(self, state):
        self._state = state
        self._write_status()

    def _write_status(self):
        try:
            statsstore._write_atomic(self.status_path, json.dumps({"state": self._state, "at": self.now()}))
        except OSError as e:
            _log(f"could not write {self.status_path.name}: {e}")

    # ---- bookkeeping ----------------------------------------------------------------------------------------
    def _load_book(self, tries=BOOK_TRIES):
        """The bookkeeping; {} when there is none yet (first run); None when the file is there but unreadable after
        `tries` reads (OneDrive syncing it, a broken file): the bot then never syncs over it."""
        for i in range(tries):
            try:
                book = json.loads(self.book_path.read_text(encoding="utf-8"))
                if not isinstance(book, dict):
                    raise ValueError("not a JSON object")
                return book
            except FileNotFoundError:
                return {}
            except (OSError, ValueError) as e:
                err = e
            if i < tries - 1:
                time.sleep(0.5)
        _log(f"discord.json unreadable, not syncing until it can be read: {err}")
        return None

    def _save_book(self):
        statsstore._write_atomic(self.book_path, json.dumps(self.book, ensure_ascii=False, indent=1))

    def _lock(self):
        """One asyncio.Lock per running loop: ticks and interactions never change the bookkeeping at once."""
        loop = asyncio.get_running_loop()
        if not self._lock_pair or self._lock_pair[0] is not loop:
            self._lock_pair = (loop, asyncio.Lock())
        return self._lock_pair[1]

    # ---- the dashboard --------------------------------------------------------------------------------------
    def _http(self, method, path, body=None):
        """(status, json) from the dashboard on 127.0.0.1; an HTTP error status is returned, not raised."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{self.app.port}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json", "X-ClipEditor": "1"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    async def _call(self, method, path, body=None):
        return await asyncio.get_running_loop().run_in_executor(None, self.http, method, path, body)

    async def _get(self, path):
        status, data = await self._call("GET", path)
        if status != 200:
            raise RuntimeError(f"GET {path}: {status}")
        return data

    async def _day_list(self, now):
        if postqueue.to_dutch(datetime.fromtimestamp(now, timezone.utc)).hour < discordsync.DAY_FROM_HOUR:
            return None
        if self._day_at is not None and now - self._day_at < DAY_EVERY:
            return self._day
        self._day_at = now
        try:
            status, data = await self._call("GET", "/api/posting/day")
        except Exception as e:  # noqa: BLE001 - keep the last list until the next try
            _log(f"posting day: {e}")
            return self._day
        self._day = data if status == 200 else None   # 409 = no list today
        return self._day

    # ---- the poll -------------------------------------------------------------------------------------------
    async def tick(self):
        """One poll: sync, carry out the operations, save the bookkeeping, write the status file (at the start, before
        each operation and at the end: watch.py counts the bot as connected only while it is fresh). Never raises
        (an exception would stop the discord.ext.tasks loop)."""
        self._write_status()
        try:
            await self._tick()
        except Exception as e:  # noqa: BLE001
            _log(f"tick: {e!r}")
        self._write_status()

    async def _tick(self):
        if not streams.is_processor():                    # the processor switch moved: the other PC syncs now
            self._state = NOT_PROCESSOR
            return
        if self.channel is None:
            return
        if self._state == NOT_PROCESSOR:                  # the other PC may have posted meanwhile: its book counts
            self._state = "connected"
            self.book = self._load_book(tries=1)
        if self.book is None:                             # unreadable at start: one more read per tick
            self.book = self._load_book(tries=1)
            if self.book is None:
                self._state = BOOK_BAD
                return
        if self._state == BOOK_BAD:
            self._state = "connected"
        now = self.now()
        try:
            review, activity = await self._get("/api/review"), await self._get("/api/activity")
        except Exception as e:  # noqa: BLE001 - never sync on a failed read: it would close every message
            _log(f"dashboard not answering: {e}")
            return
        try:
            self._claude = await self._get("/api/claude")
        except Exception as e:  # noqa: BLE001 - the last known state
            _log(f"claude: {e}")
        day = await self._day_list(now)
        async with self._lock():
            before = json.dumps(self.book, sort_keys=True)
            ops, book = discordsync.sync(self.book, review, activity, self._claude, day, now)
            sends, copies = 0, 0
            for op in ops:
                self._write_status()
                if op["op"] in ("new", "reply") and not self._backed_off(self._retry_key(op)):
                    copy = self._needs_copy(op)
                    if sends >= MAX_SENDS or (copy and copies):   # the next tick: sync emits it again, nothing twice
                        self._later(op, book)
                        continue
                    sends, copies = sends + 1, copies + copy
                await self._run_op(op, book)
            self.book = book
            if json.dumps(book, sort_keys=True) != before:   # data/discord.json syncs: no rewrite every 10 s
                self._save_book()

    async def _channel_of(self, entry):
        tid = entry.get("thread") if entry else None
        if not tid:
            return self.channel
        return self.client.get_channel(tid) or await self.client.fetch_channel(tid)

    def _needs_copy(self, op):
        """True when this message may re-encode a preview (one such op per tick: a click waits on the tick's lock)."""
        if op.get("long"):
            return False
        for name in op.get("files") or []:
            p = Path(self.app.previews_dir) / name
            if p.is_file() and p.stat().st_size > LIMIT:
                return True
        return False

    async def _attach(self, names, long=False):
        """(paths to attach, True when one was too big even after the small copy). No small copy for a long video
        or a clip too long for any bitrate small_copy allows: those say TOO_BIG at once."""
        paths, too_big = [], False
        for name in names or []:
            p = Path(self.app.previews_dir) / name
            if not p.is_file():
                continue
            if p.stat().st_size <= LIMIT:
                paths.append(p)
                continue
            if long or copy_hopeless(await asyncio.get_running_loop().run_in_executor(None, _duration, p)):
                too_big = True
                continue
            job = functools.partial(postqueue.small_copy, p, LIMIT, temp=self.temp_dir)
            try:
                fut = asyncio.get_running_loop().run_in_executor(None, job)
                while not (await asyncio.wait({fut}, timeout=30))[0]:
                    self._write_status()                  # a long encode keeps the heartbeat fresh
                paths.append(fut.result())
            except Exception as e:  # noqa: BLE001 - ffmpeg failed or the copy is still too big
                _log(f"small copy of {name}: {e}")
                too_big = True
        return paths, too_big

    async def _send(self, channel, text, files, buttons, reply_to=None):
        """Send a message; with `reply_to` (a message id in `channel`) as a reply that pings nobody. A deleted
        `reply_to` still sends: the reference has fail_if_not_exists=False."""
        view = self.ui.view(buttons)
        kw = {"reference": self.ui.reference(channel.id, reply_to), "allowed_mentions": self.ui.no_ping()}             if reply_to else {}
        if files:
            try:
                return await channel.send(content=clip(text, 2000), files=[self.ui.file(p) for p in files], view=view,
                                          **kw)
            except Exception as e:
                if not too_large(e):
                    raise                                 # the retry / backoff path, never a post without video
                _log(f"upload refused as too large: {e}")
                text = fit(text, TOO_BIG)
        return await channel.send(content=clip(text, 2000), files=None, view=view, **kw)

    def _retry_key(self, op):
        if op["op"] in ("new", "reply", "edit") and op.get("key"):
            return op["key"]
        return f"day/{op['day']}" if op["op"] == "post" and op.get("day") else None

    def _backed_off(self, rkey):
        b = self._backoff.get(rkey) if rkey else None
        return b is not None and self.now() < b[0]

    def _fail(self, rkey, kind, e):
        """Back off this key: 60 s, doubling up to 30 min; one log line per step."""
        delay = min(self._backoff[rkey][1] * 2, MAX_BACKOFF) if rkey in self._backoff else RETRY_AFTER
        self._backoff[rkey] = (self.now() + delay, delay)
        _log(f"{kind} {rkey} failed, next try in {delay} s: {e!r}")

    async def _run_op(self, op, book):
        """Carry out one op. A failed first message or reply is sent again (sig "" makes the next sync emit a
        reply) after a backoff; a failed day list is posted again after its backoff."""
        kind, rkey = op["op"], self._retry_key(op)
        # not yet: undo what sync assumed was done (an edit with text, e.g. "Handled on the dashboard", still goes)
        if self._backed_off(rkey) and not (kind == "edit" and op.get("text") is not None):
            self._postpone(op, book)
            return
        try:
            await self._do_op(op, book)
            if kind != "edit":                            # a strip edit before a reply proves nothing
                self._backoff.pop(rkey, None)
        except Exception as e:  # noqa: BLE001 - one failed op must not lose the others
            if kind in ("new", "reply") or (kind == "post" and op.get("day")):
                self._fail(rkey, kind, e)
                self._postpone(op, book)
            else:
                _log(f"{kind} failed: {e!r}")

    @staticmethod
    def _later(op, book):
        """Leave a new message for a later tick: a new item is forgotten (the next sync makes it new again), a reply
        gets sig "" (the next sync replies again)."""
        if op["op"] == "new":
            book["items"].pop(op["key"], None)
        else:
            book["items"][op["key"]]["sig"] = ""

    @staticmethod
    def _postpone(op, book):
        if op["op"] in ("new", "reply"):
            book["items"][op["key"]]["sig"] = ""
        elif op["op"] == "post" and op.get("day"):
            book["days"].pop(op["day"], None)

    async def _do_op(self, op, book):
        kind = op["op"]
        if kind in ("new", "reply"):
            entry = book["items"][op["key"]]
            if kind == "new":
                entry["title"] = op["title"]
            files, too_big = await self._attach(op.get("files"), op.get("long"))
            text = fit(op["text"], TOO_BIG) if too_big else op["text"]
            # a new version replies to the previous message, unless that one sits in an old thread (before
            # 2026-11-29) or never got sent: then a plain message in the channel
            reply_to = entry.get("message") if kind == "reply" and not entry.get("thread") else None
            msg = await self._send(self.channel, text, files, op["buttons"], reply_to)
            entry["thread"], entry["message"] = None, msg.id   # from now on the item lives in the channel
        elif kind == "edit":
            entry = book["days"][op["day"]] if op.get("day") else book["items"][op["key"]]
            if not entry.get("message"):
                return
            target = self.channel if op.get("day") else await self._channel_of(entry)
            kw = {"view": self.ui.view(op["buttons"])}
            if op["text"] is not None:
                kw["content"] = clip(op["text"], 2000)
            await target.get_partial_message(entry["message"]).edit(**kw)
        elif kind == "post":
            msg = await self._send(self.channel, op["text"], [], op["buttons"])
            if op.get("day"):
                book["days"][op["day"]]["message"] = msg.id

    # ---- buttons and modals ---------------------------------------------------------------------------------
    async def handle(self, interaction):
        """Answer a button, select or modal submit: refuse, open a modal, or defer and report the result."""
        data = getattr(interaction, "data", None) or {}
        cid = str(data.get("custom_id") or "")
        try:
            action, short, version = discordsync.parse_custom_id(cid)
        except ValueError:
            return                                        # not one of ours
        if not streams.is_processor():                    # both PCs' bots may get the click: the processor's answers
            return
        if str(interaction.user.id) != str(self.settings().get("user_id") or ""):
            await interaction.response.send_message(NOT_OWNER, ephemeral=True)
            return
        submitted = "components" in data
        if action in MODALS and not submitted:
            title, fields = MODALS[action]
            await interaction.response.send_modal(self.ui.modal(cid, title, fields))
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self._lock():
            try:
                text = await self._act(action, short, version, modal_values(data), data.get("values") or [],
                                       interaction.message)
            except Exception as e:  # noqa: BLE001 - never a silent click
                _log(f"{action} failed: {e!r}")
                text = FAILED_TEXT
        await interaction.followup.send(clip(text, 2000), ephemeral=True)

    async def _edit_clicked(self, msg, **kw):
        if msg is None:
            return
        try:
            await msg.edit(**kw)
        except Exception as e:  # noqa: BLE001 - the answer still goes out
            _log(f"edit after click failed: {e!r}")

    async def _act(self, action, short, version, fields, values, msg):
        """Carry out one click; returns the sentence for the user and updates the clicked message."""
        if self.book is None:
            return BOOK_BAD_TEXT
        if action == "lo":
            entry = (self.book.get("days") or {}).get(short)
            if entry is None:
                await self._edit_clicked(msg, view=None)
                return "This day list is no longer known: answer it on the dashboard or in chat."
            names = [entry["names"][int(v)] if str(v).isdigit() and int(v) < len(entry["names"]) else v
                     for v in values]
            self.book, op = discordsync.leave_out(self.book, short, names)
            self._save_book()
            await self._edit_clicked(msg, content=clip(op["text"], 2000), view=self.ui.view(op["buttons"]))
            left = self.book["days"][short]["leave_out"]
            return f"Left out: {', '.join(left)}. Press Go for the rest." if left else "Nothing left out."
        key = short if action in ("go", "sr") else discordsync.resolve(self.book, short)
        day = (self.book.get("days") or {}).get(short) if action == "go" else None
        if day is not None and all(n in day["leave_out"] for n in day["names"]):
            return discordsync.NOTHING_LEFT                # the message stays open: undo a leave-out, then Go
        if key is None:
            await self._edit_clicked(msg, view=None)
            return UNKNOWN
        try:
            method, path, body = discordsync.request(action, key, version, fields, self.book)
        except ValueError as e:
            await self._edit_clicked(msg, view=None)
            return str(e)
        try:
            status, data = await self._call(method, path, body)
        except Exception as e:  # noqa: BLE001 - the dashboard is down: keep the buttons for another try
            _log(f"{method} {path}: {e!r}")
            return "The dashboard did not answer."
        finally:
            if action == "go":                            # answered or refused: read the list again next tick
                self._day_at = None
        if status >= 300:
            error = data.get("error") if isinstance(data, dict) and data.get("error") else \
                f"The dashboard answered {status}."
            if status in (404, 409):                      # stale: handled elsewhere or an old version
                await self._edit_clicked(msg, view=None)
            return error
        text = self._done(action, version, fields, data)
        if action in ENDS_ITEM and key in (self.book.get("items") or {}):
            self.book["items"][key].update(closed=True, at=self.now())
        if action == "go" and key in (self.book.get("days") or {}):
            self.book["days"][key]["sig"] = "answered"
        self._save_book()
        await self._edit_clicked(msg, content=fit(msg.content, text) if msg else clip(text, 2000), view=None)
        return text

    def _done(self, action, version, fields, data):
        if action == "go":
            parts = [f"{c['name']} at {c['slot']}" if c.get("slot") else f"{c['name']}: no free slot today"
                     for c in (data or {}).get("clips", [])]
            text = f"Go: {'; '.join(parts) or 'nothing to post'}."
            if not self._claude.get("active"):
                text += " Posting needs an open Claude session on the home PC (the dashboard says Waiting for Claude)."
            return text
        text = {"ap": f"Approved v{version}.", "pk": f"Picked v{version}.",
                "pf": f"Picked v{version}, feedback sent.", "rj": "Rejected.", "rt": "Retry started.",
                "sr": "Retry started.", "fb": f"Feedback sent: {fields.get('text', '')}",
                "fbb": f"Feedback on both sent: {fields.get('text', '')}"}[action]
        approve = (data or {}).get("approve") if isinstance(data, dict) else None
        note = approve.get("note") if isinstance(approve, dict) else None   # inbox files an open plan still uses
        return f"{text} {note}" if note else text

    # ---- lifecycle ------------------------------------------------------------------------------------------
    async def on_ready(self):
        try:
            cid = int(self.settings().get("channel_id") or 0)
            self.channel = self.client.get_channel(cid) or await self.client.fetch_channel(cid)
        except Exception as e:  # noqa: BLE001 - NotFound, Forbidden, a bad id
            _log(f"channel: {e!r}")
            self.channel = None
            self._set_state("channel not found")
            return
        self._set_state("connected")

    def stopping(self):
        """True while an old client thread is still shutting down after stop(): start() would refuse."""
        return self._thread is not None and self._thread.is_alive() and self._stop.is_set()

    def start(self):
        if not streams.is_processor() or not have_library():
            return
        if self._thread is not None and self._thread.is_alive():
            if self._stop.is_set():                       # an old client is still shutting down: never two at once
                _log("the previous client is still stopping; switch Discord on again in a moment")
            return
        self._stop.clear()
        self.book = self._load_book()                     # the copy read at dashboard start may be old by now
        self._set_state("connecting")
        self._thread = threading.Thread(target=self.run_client, name="discord", daemon=True)
        self._thread.start()

    def run_client(self):
        """The thread body: run the client until stop(); a wrong token ends it, other failures are retried."""
        asyncio.run(self._main())

    async def _main(self):
        loop = self._loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            client = self.client = self.client_factory(self)
            try:
                await client.start(self.settings().get("token") or "")
                break                                     # closed by stop()
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "LoginFailure":
                    self._set_state("token wrong")
                    break
                _log(f"connection failed: {e!r}")
                self._set_state("connecting")
            finally:
                try:
                    await client.close()
                except Exception:  # noqa: BLE001
                    pass
            for _ in range(RETRY_AFTER):
                if self._stop.is_set():
                    break
                await asyncio.sleep(1)
        if self._loop is loop:                            # never clear the fields of a newer client
            self.client = self.channel = self._loop = None

    def stop(self):
        self._stop.set()
        loop, client = self._loop, self.client
        if loop is not None and client is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(client.close(), loop).result(timeout=10)
            except Exception as e:  # noqa: BLE001
                _log(f"close: {e!r}")
        if self._thread is not None:
            self._thread.join(timeout=10)
            if self._thread.is_alive():                   # kept: start() refuses until it has really ended
                _log("the client thread did not stop within 10 s")
            else:
                self._thread = None
        self._set_state("off")

    def test_message(self):
        """None when the test message was sent, else the sentence for the dashboard's 409."""
        status = self.status()
        if status != "connected" or self._loop is None or self.channel is None:
            return f"The bot is not connected ({status})."
        try:
            asyncio.run_coroutine_threadsafe(self.channel.send(content=TEST_TEXT), self._loop).result(timeout=15)
        except Exception as e:  # noqa: BLE001
            return f"Could not send the test message: {e}"
        return None


# ---- the thin layer over discord.py --------------------------------------------------------------------------

class _DiscordUI:
    def view(self, buttons):
        if not buttons:
            return None
        import discord
        view = discord.ui.View(timeout=None)
        for r, row in enumerate(rows(buttons)):
            for b in row:
                if b.get("style") == "select":
                    opts = [discord.SelectOption(label=clip(n, 100), value=str(i))
                            for i, n in enumerate(b["options"][:25])]
                    view.add_item(discord.ui.Select(custom_id=b["custom_id"], placeholder=clip(b["label"], 150),
                                                    min_values=0, max_values=len(opts), options=opts, row=r))
                else:
                    view.add_item(discord.ui.Button(label=clip(b["label"], 80), custom_id=b["custom_id"], row=r,
                                                    style=getattr(discord.ButtonStyle, b.get("style") or "secondary",
                                                                  discord.ButtonStyle.secondary)))
        return view

    def modal(self, custom_id, title, fields):
        import discord
        m = discord.ui.Modal(title=clip(title, 45), custom_id=custom_id, timeout=None)
        for fid, label, required in fields:
            m.add_item(discord.ui.TextInput(label=clip(label, 45), custom_id=fid, required=required,
                                            style=discord.TextStyle.paragraph, max_length=1000))
        return m

    def file(self, path):
        import discord
        return discord.File(str(path))

    def reference(self, channel_id, mid):
        import discord
        return discord.MessageReference(message_id=mid, channel_id=channel_id, fail_if_not_exists=False)

    def no_ping(self):
        import discord
        return discord.AllowedMentions(replied_user=False)


def _discord_client(bot):
    import discord
    from discord.ext import tasks

    class Client(discord.Client):
        async def setup_hook(self):
            self.poll.start()

        async def on_ready(self):
            await bot.on_ready()

        async def on_resumed(self):
            if bot.channel is not None:
                bot._set_state("connected")

        async def on_disconnect(self):
            if bot._state == "connected":
                bot._set_state("connecting")

        async def on_interaction(self, interaction):
            if interaction.type in (discord.InteractionType.component, discord.InteractionType.modal_submit):
                await bot.handle(interaction)

        @tasks.loop(seconds=POLL)
        async def poll(self):
            await bot.tick()

        @poll.before_loop
        async def _ready(self):
            await self.wait_until_ready()

    return Client(intents=discord.Intents.default())
