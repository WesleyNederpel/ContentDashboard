"""What to post, edit and close in Discord (design: notes/discord-review-design.md).

Pure logic: no network, no Discord, no file I/O. The bot (discordbot.py) feeds it what the dashboard serves
(/api/review, /api/activity, /api/claude, /api/posting/day), carries out the operations it returns, fills
`thread` / `message` (and a day's `message`) in the bookkeeping, and saves it in data/discord.json.

Operations (`sync` returns them in the order to carry out):
  {"op": "new", "key", "title", "text", "file", "files", "buttons"}  a new item: its first message in the channel
  {"op": "reply", "key", "text", "file", "files", "buttons"}            a new version, in the item's thread
  {"op": "edit", "key" | "day", "text", "buttons"}                      text None = keep the text, strip the buttons
  {"op": "post", "text", "buttons"[, "day"]}                            channel message (day: remember its id)
`file` / `files` are preview names relative to the previews folder (None / [] when not on this PC).
A button is {"label", "custom_id", "style"}; the day's select is {"style": "select", "options": [...], ...}.
"""
import copy
import hashlib
import re
from datetime import date as Date, datetime, timedelta, timezone
from urllib.parse import quote

import postqueue

REMIND_AFTER = 30 * 60
DAY_FROM_HOUR = 8   # Dutch time
NO_FILE = "preview not on this PC"
HANDLED = "Handled on the dashboard"
ANSWERED = "Answered in chat"
GONE_AFTER = 2          # polls an item must be missing from /api/review before its message says HANDLED
KEEP_DAYS = 14          # closed items and day lists older than this leave the bookkeeping
STREAM_GONE_AFTER = 6   # polls a stream must be missing from /api/activity before the bookkeeping forgets it
NOTHING_LEFT = "Nothing left to post today."
# a local path (C:\..., C:/..., /c/..., \\server\...): a folder may hold spaces (then no dot), the last part not
_PATH = re.compile(r'(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\|/[A-Za-z]/)(?:(?:[^\s\\/:*?"<>|]+|[^\\/\r\n:*?"<>|.]+)[\\/])*'
                   r'[^\s\\/:*?"<>|]*')


def no_paths(text):
    """text with every local path replaced by <path> (a Windows path names the user)."""
    return _PATH.sub("<path>", str(text))


def with_line(body, line, n=2000):
    """body cut so that a new last line fits in one Discord message (n characters), then the line."""
    body = str(body or "")
    room = n - len(line) - 1
    return f"{body if len(body) <= room else body[:room - 1] + '…'}\n{line}"


# ---- ids ----------------------------------------------------------------------------------------------------

def item_key(item):
    return f"stream/{item['vod']}/{item['cid']}" if item.get("kind") == "stream" else f"inbox/{item['name']}"


def short_id(key):
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def custom_id(action, key, version=None):
    return f"ce|{action}|{short_id(key)}|{'-' if version is None else version}"


def parse_custom_id(cid):
    """(action, short id, version): version is an int, None for `-`, or the text of an `sr` id (fetch / intake)."""
    parts = str(cid).split("|")
    if len(parts) != 4 or parts[0] != "ce":
        raise ValueError(f"not a ClipEditor id: {cid!r}")
    v = parts[3]
    return parts[1], parts[2], None if v == "-" else int(v) if v.lstrip("-").isdigit() else v


def resolve(book, short):
    """The item key behind a short id (None when unknown)."""
    for key, entry in (book.get("items") or {}).items():
        if entry.get("id") == short:
            return key
    return None


# ---- buttons ------------------------------------------------------------------------------------------------

def _btn(label, action, key, version=None, style="secondary"):
    return {"label": label, "custom_id": custom_id(action, key, version), "style": style}


def buttons(item):
    """The buttons of an item, by the Review card's rules (dashboard/app.js, card and pairCard)."""
    key, st, p = item_key(item), str(item.get("state") or ""), item.get("pair")
    failed = st.startswith("preview failed")
    if not p:
        if st == "preview":
            out = [_btn(f"Approve v{item['version']}", "ap", key, item["version"], "success")] if item.get("file") else []
            return out + [_btn("Feedback", "fb", key, item.get("version")),
                          _btn("Reject", "rj", key, item.get("version"), "danger")]
        return [_btn("Retry", "rt", key, style="primary")] if failed else []
    can_pick = st == "preview" and bool(p.get("a")) and bool(p.get("b")) and not p["pending"] and not p["failed"]
    out, retry = [], False
    for side in ("a", "b"):
        s, up = p.get(side), side.upper()
        if failed and p["failed"] and side in p["failed"] and not retry:
            out.append(_btn("Retry", "rt", key, style="primary"))
            retry = True
        elif can_pick and s.get("file"):
            out += [_btn(f"Pick {up}", "pk", key, s["v"], "primary"), _btn(f"Pick {up} + feedback", "pf", key, s["v"])]
        elif failed and s and s.get("file") and side not in p["failed"] and not p["pending"]:
            out.append(_btn(f"Approve v{s['v']}", "ap", key, s["v"], "success"))
    if st == "preview":
        if item.get("version"):
            out.append(_btn("Feedback on both", "fbb", key, item["version"]))
        out.append(_btn("Reject", "rj", key, item.get("version"), "danger"))
    return out


# ---- texts --------------------------------------------------------------------------------------------------

def _sig(item):
    p = item.get("pair") or {}
    # the free-text state goes last: it may contain "|" (split with maxsplit 4)
    return "|".join([str(item.get("version")), str(p.get("round", "")), ",".join(p.get("pending") or []),
                     ",".join(p.get("failed") or []), str(item.get("state"))])


def _files(item):
    p = item.get("pair")
    names = [s["file"] for s in (p.get("a"), p.get("b")) if s and s.get("file")] if p else [item.get("file")]
    return [n for n in names if n]


def _text(item):
    st, p = str(item.get("state") or ""), item.get("pair")
    kind = "stream clip" if item.get("kind") == "stream" else "long video" if item.get("long") else "inbox"
    lines = [f"**{item['title']}**"]
    if p:
        lines.append(f"A/B pair, round {p['round']} · {kind}")
        for side in ("a", "b"):
            s = p.get(side)
            lines.append(f"{side.upper()} v{s['v']}" + (f" · {s['note']}" if s.get("note") else "") if s
                         else f"No {side.upper()} yet.")
            if s and not s.get("file"):
                lines[-1] += f" ({NO_FILE})"
    else:
        lines.append(f"v{item['version']} · {kind}" if item.get("version") else f"first version · {kind}")
        if item.get("version") and not item.get("file"):
            lines.append(NO_FILE)
    if st in ("rendering", "feedback"):
        lines.append("Claude is making a new version.")
    elif st.startswith("preview failed"):
        lines.append(f"The preview failed: {no_paths(st.partition(':')[2].strip().rstrip('.')) or 'unknown error'}.")
    lines += [ln for ln in str(item.get("cut_plan") or "").splitlines() if ln.startswith("POST")]
    return "\n".join(lines)


def _day_text(entry, date):
    out = [f"Posts for {date}:"]
    names = entry["names"]
    for i, line in enumerate(entry["lines"]):
        out.append(f"~~{line}~~" if i < len(names) and names[i] in entry["leave_out"] else line)
    return "\n".join(out)


def _day_buttons(date, names, left_out=()):
    """Go (only while something is left to post) and the Leave out select."""
    go = [{"label": "Go", "custom_id": f"ce|go|{date}|-", "style": "success"}] \
        if any(n not in left_out for n in names) else []
    return go + [{"label": "Leave out…", "custom_id": f"ce|lo|{date}|-", "style": "select", "options": list(names)}]


def leave_out(book, date, names):
    """(new bookkeeping, an `edit` op for the day message with those clips struck through). Never calls the dashboard."""
    book = copy.deepcopy(book)
    entry = book["days"][date]
    entry["leave_out"] = [n for n in names if n in entry["names"]]
    return book, {"op": "edit", "day": date, "text": _day_text(entry, date),
                  "buttons": _day_buttons(date, entry["names"], entry["leave_out"])}


# ---- dashboard requests -------------------------------------------------------------------------------------

def request(action, key, version, fields, book):
    """(method, path, body) for the dashboard. `key` is an item key; for `sr` the vod and for `go` the date
    (the id's own slot); `version` for `sr` is `fetch` or `intake`."""
    fields = fields or {}
    if action == "sr":
        return ("POST", f"/api/streams/{key}/fetch", {}) if version == "fetch" \
            else ("POST", "/api/streams/process", {"vod": key})
    if action == "go":
        entry = (book.get("days") or {}).get(key)
        if entry is None:
            raise ValueError("This day list is no longer known: answer it on the dashboard or in chat.")
        names = [n for n in entry["names"] if n not in entry["leave_out"]]
        if not names:
            raise ValueError(NOTHING_LEFT)
        return "POST", "/api/posting/day/approve", {"date": key, "names": names}
    if action == "lo":
        raise ValueError("lo only changes the bookkeeping: use leave_out()")
    if key.startswith("stream/"):
        _, vod, cid = key.split("/", 2)
        base = f"/api/streams/{vod}/clips/{cid}"
    else:
        base = f"/api/inbox-clips/{quote(key.split('/', 1)[1], safe='')}"
    text = fields.get("text") or ""
    body = {"ap": {"version": version}, "pk": {"version": version}, "rt": {}, "rj": {"reason": text},
            "fb": {"version": version, "text": text},
            "fbb": {"version": version, "text": "(on both) " + text},
            "pf": {"version": version, "why": fields.get("why") or "", "feedback": fields.get("feedback") or ""}}
    path = {"ap": "approve", "fb": "feedback", "fbb": "feedback", "rj": "reject", "pk": "pick", "pf": "pick",
            "rt": "retry"}
    if action not in path:
        raise ValueError(f"unknown action {action!r}")
    return "POST", f"{base}/{path[action]}", body[action]


# ---- sync ---------------------------------------------------------------------------------------------------

def _sync_items(book, review, ops, now):
    """`closed`: False (open), "gone" (missing from Review for GONE_AFTER polls in a row: reopened when it comes back),
    or True (the bot closed it after a Discord click: it stays closed, also on a review read just before the click)."""
    seen = set()
    for item in review:
        key = item_key(item)
        seen.add(key)
        sig, entry = _sig(item), book["items"].get(key)
        msg = {"key": key, "text": _text(item), "file": (_files(item) or [None])[0], "files": _files(item),
               "buttons": buttons(item), "long": bool(item.get("long"))}
        if entry is None:
            ops.append({"op": "new", "title": item["title"], **msg})
            book["items"][key] = {"id": short_id(key), "thread": None, "message": None, "sig": sig, "closed": False,
                                  "text": msg["text"], "miss": 0, "at": now}
            continue
        entry["miss"] = 0
        if entry["sig"] != sig or entry.get("closed") == "gone":
            old, new = entry["sig"].split("|", 4), sig.split("|", 4)
            if old[:2] != new[:2]:   # a new version or round: its own message
                if entry["sig"]:     # "" = a reply the bot left for later: the old buttons are gone already
                    ops.append({"op": "edit", "key": key, "text": None, "buttons": []})
                ops.append({"op": "reply", **msg})
            else:                    # changed, or back after it was closed as gone: text and buttons again
                ops.append({"op": "edit", "key": key, "text": msg["text"], "buttons": msg["buttons"]})
            entry.update(sig=sig, closed=False, text=msg["text"], at=now)
    for key, entry in book["items"].items():
        if key in seen or entry["closed"]:
            continue
        entry["miss"] = entry.get("miss", 0) + 1
        if entry["miss"] >= GONE_AFTER:   # one missed poll may be a half-synced file
            text = with_line(entry["text"], HANDLED) if entry.get("text") else HANDLED
            ops.append({"op": "edit", "key": key, "text": text, "buttons": []})
            entry.update(closed="gone", at=now)


def _sync_activity(book, activity, ops, first):
    for r in activity:
        if r.get("kind") != "stream":
            continue
        rid, step, err = r["id"], r.get("step"), no_paths(r["error"]) if r.get("error") else None
        known = rid in book["streams"]
        if not first:
            if step == "fetch" and book["streams"].get(rid) != "fetch" and not err:
                n = f"{r['kept']} " if r.get("kept") else ""
                ops.append({"op": "post", "text": f"{_stream_name(r)}: {n}moments kept, fetching clips", "buttons": []})
            elif not known:
                ops.append({"op": "post", "text": f"{_stream_name(r)} found, processing", "buttons": []})
            if err and book["errors"].get(rid) != err:
                btn = [{"label": "Retry", "custom_id": f"ce|sr|{rid}|{r['retry']}", "style": "primary"}] \
                    if r.get("retry") in ("fetch", "intake") else []
                ops.append({"op": "post", "text": err, "buttons": btn})
        book["streams"][rid] = step
        if err:
            book["errors"][rid] = err
        else:
            book["errors"].pop(rid, None)


def _stream_name(r):
    """'Stream <date> <title>' (no date when the row has none), never 'Stream Stream ...'."""
    title = no_paths(r.get("title") or r["id"])
    name = f"{r['date']} {title}" if r.get("date") else title
    return name if title.lower().startswith("stream") and not r.get("date") else f"Stream {name}"


def _prune(book, activity, now):
    """Keep the bookkeeping bounded: closed items untouched for KEEP_DAYS, day lists older than KEEP_DAYS, and the
    steps and errors of streams missing from the Activity screen for STREAM_GONE_AFTER polls leave it."""
    for key, e in list(book["items"].items()):
        if e["closed"] and now - e.setdefault("at", now) > KEEP_DAYS * 86400:
            del book["items"][key]
    today = postqueue.to_dutch(datetime.fromtimestamp(now, timezone.utc)).date()
    for d in list(book["days"]):
        try:
            old = Date.fromisoformat(d) < today - timedelta(days=KEEP_DAYS)
        except ValueError:
            old = True
        if old:
            del book["days"][d]
    ids = {r["id"] for r in activity if r.get("kind") == "stream"}
    miss = book["stream_miss"]   # a half-synced state file drops a stream for a poll: only a lasting absence counts
    for rid in list(book["streams"]):
        miss[rid] = 0 if rid in ids else miss.get(rid, 0) + 1
    gone = {rid for rid, n in miss.items() if n >= STREAM_GONE_AFTER or rid not in book["streams"]}
    for k in ("streams", "errors", "stream_miss"):
        book[k] = {rid: v for rid, v in book[k].items() if rid not in gone}


def _sync_day(book, day, now, ops):
    if not day:
        return
    date = day["date"]
    entry = book["days"].get(date)
    if day.get("approved"):
        if entry and entry["sig"] not in ("answered", "closed"):
            ops.append({"op": "edit", "day": date, "text": ANSWERED, "buttons": []})
            entry["sig"] = "closed"
        return
    dutch = postqueue.to_dutch(datetime.fromtimestamp(now, timezone.utc))
    if entry is None and day["clips"] and dutch.hour >= DAY_FROM_HOUR:
        entry = book["days"][date] = {"message": None, "sig": "open", "leave_out": [],
                                      "names": [c["name"] for c in day["clips"]],
                                      "lines": postqueue.day_lines(day), "why": day.get("why", "")}
        ops.append({"op": "post", "day": date, "text": _day_text(entry, date),
                    "buttons": _day_buttons(date, entry["names"])})


def _sync_reminder(book, activity, day, claude, now, ops):
    if claude.get("active"):
        book["waiting_since"], book["reminded"] = None, False
        return
    what = [str(r.get("title") or r["id"]) for r in activity if r.get("waiting_claude")]
    due = (day or {}).get("due") or []
    if due:
        what.append(f"{len(due)} post{'s' if len(due) != 1 else ''} due")
    if not what:
        book["waiting_since"] = None
        return
    if book["waiting_since"] is None:
        book["waiting_since"] = now
    if now - book["waiting_since"] >= REMIND_AFTER and not book["reminded"]:
        ops.append({"op": "post", "buttons": [], "text": f"Claude is not active and work is waiting "
                    f"({', '.join(what)}) for 30+ min. Open a session on the home PC."})
        book["reminded"] = True


def sync(book, review, activity, claude, day, now):
    """(operations, new bookkeeping). The first sync (`started` false) posts the open Review items and records
    activity silently."""
    book = copy.deepcopy(book) if book else {}
    for k, v in (("items", {}), ("days", {}), ("streams", {}), ("errors", {}), ("stream_miss", {}),
                 ("waiting_since", None), ("reminded", False), ("started", False)):
        book.setdefault(k, v)
    first, ops = not book["started"], []
    _sync_items(book, review, ops, now)
    _sync_activity(book, activity, ops, first)
    _sync_day(book, day, now, ops)
    _sync_reminder(book, activity, day, claude or {}, now, ops)
    _prune(book, activity, now)
    book["started"] = True
    return ops, book
