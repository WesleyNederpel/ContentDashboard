"""The posting queue: approved videos go to TikTok (inbox draft), YouTube (private upload) and Instagram (Reel), 2 a day.

Design: notes/auto-posting-design.md. data/queue.json (synced):
    {"slots": ["12:30", "16:00", "19:30", "21:00"], "jitter_min": 20, "moves": [...], "entries": [entry, ...]}
entry: {"name", "output", "added_at", "slot", "slot_day", "slot_at", "caption", "captions", "title", "description", "tags",
        "game", "check_caption", "youtube": {"state", ...}, "tiktok": {"state", ...}, "instagram": {"state", ...}}
        + "batch": true (a batch entry: its Instagram goes out as a Trial Reel at a batch slot; YouTube/TikTok take a
        normal slot right away) + "instagram_reel": true (an announcement: its Instagram is a normal Reel). Every
        other entry's Instagram goes out as a Trial Reel at its normal slot (2026-11-27, the user's rule). No winner system since 2026-11-27: Instagram's own graduation (SS_PERFORMANCE) decides whether a
        Trial Reel reaches the feed; we never post a second copy. Queue level "instagram_last_at": the last Instagram post of any kind.
States per platform: queued -> uploading -> waiting_tap -> live, or failed (with "error"). Instagram needs no tap:
queued -> uploading -> live (a Reel; linked in statsstore at once). An old entry that was already live on YouTube or
TikTok when Instagram arrived has instagram "skipped" (never sent). "trial_batch": {"on", "slots", "jitter_min", "next_at", "paused",
"done_at" (unused), "last_at"} is the Instagram Trial Reel batch (one Trial Reel per batch slot, at least MIN_GAP after
any Instagram post; normal entries keep posting YouTube/TikTok, their Instagram waits while the batch is on). "trial": {"views", "hours", "games"} holds the
Trial Reel settings of stream clips (trials.py): only "games" is used (which games go out as a Trial Reel while
still in Review); "views"/"hours" belonged to the 72 h judging, removed 2026-11-27.
Times in data are UTC ISO ("2026-11-24T11:30:00Z"); slots are Dutch time (no tz database on this PC: the EU rule).

    python scripts/postqueue.py run                          # send what is due, check what went live
    python scripts/postqueue.py slots [--apply 12:30 13:00]   # the slot review
    python scripts/postqueue.py test-upload youtube|tiktok|instagram|instagram-trial "<file>"
    python scripts/postqueue.py batch [on|off|migrate]        # the Trial Reel batch: show / switch / mark batch entries
    python scripts/postqueue.py trial [--views N] [--hours H]  # show / change the Trial Reel settings
    python scripts/postqueue.py post-now <name> [--game "GTA 6"]   # queue + upload now, home PC only
Browser posting (notes/browser-posting-design.md; Claude schedules TikTok/YouTube in Chrome):
    python scripts/postqueue.py today                         # the morning list: slot, name, platforms, caption
    python scripts/postqueue.py approve-day <date> <name>...  # the user's yes; prints the final times
    python scripts/postqueue.py scheduled <name> tiktok|youtube --at <utc> [--id <id>]   # scheduled in Chrome (--id needed for YouTube)
    python scripts/postqueue.py posted <name> tiktok|youtube --url <url> [--id <id>]     # published at once (live)
    python scripts/postqueue.py browser-failed <name> <platform> "<sentence>"            # Chrome could not do it
    python scripts/postqueue.py browser-due <name> <platform> "<sentence>"   # a later try can fix it: publish at the slot
    python scripts/postqueue.py browser-file <name>           # the file to upload (a copy in temp when over 9.5 MB)
    python scripts/postqueue.py browser on|off [--tiktok <handle>] [--youtube <channel>]   # switch; prints the settings
"""
import common
import calendar
import json
import random
import re
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import statsstore

DATA_FILE = "queue.json"
DEFAULT = {"slots": ["12:30", "16:00", "19:30", "21:00"], "jitter_min": 20, "moves": [], "entries": [], "instagram_last_at": None,
           "trial": {"views": 500, "hours": 72, "games": ["GTA 6"]},
           "trial_batch": {"on": False, "slots": ["08:30", "10:30", "12:30", "14:30", "16:30", "18:30", "20:30",
                                                  "22:30"],   # 8 a day, 2 h apart (MIN_GAP), outside NIGHT
                           "jitter_min": 20, "next_at": None, "paused": None, "done_at": None, "last_at": None},
           # browser mode (notes/browser-posting-design.md): Claude schedules TikTok/YouTube in Chrome, not the API
           "browser_posting": {"on": False, "tiktok": "@wesleynederpel", "youtube": "Wesley Nederpel",
                               "after_go": "due"},   # "due": the yes marks clips due at their slots; "schedule": Chrome schedules them
           "streams": {"days": ["wed", "sun"], "at": "20:00"},
           "slot_order": ["12:30", "19:30", "16:00", "21:00"]}
PLATFORMS = ("youtube", "tiktok", "instagram")
TRIAL_PART = "instagram_trial"   # an announcement's second Instagram post (a Trial Reel); not a platform of its own
BROWSER = ("tiktok", "youtube")   # in browser mode these are never sent by send_due (Chrome posts them)
EDITABLE = ("caption", "captions", "title", "description", "tags", "game")
LIVE_GIVE_UP = 3 * 3600   # a scheduled post that is not live this long after its time failed
MIN_LEAD = 600          # a slot must be at least 10 min away to be given out
MIN_GAP = 2 * 3600      # Instagram posts (Trial Reel, Reel, feed post) at least 2 h apart
NIGHT = ("23:00", "08:00")   # no Instagram post between these, Dutch time (the user's rule, 2026-11-26)
TAG = "#wesleynederpel"
EXTRA_TAGS = ("#streamer", "#twitch")


# --- Dutch time -------------------------------------------------------------------------------------------------
def _last_sunday(year, month):
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def dutch_offset(utc):
    """UTC+2 from the last Sunday of March 01:00 UTC to the last Sunday of October 01:00 UTC, else UTC+1."""
    y = utc.year
    start = datetime.combine(_last_sunday(y, 3), datetime.min.time(), timezone.utc) + timedelta(hours=1)
    end = datetime.combine(_last_sunday(y, 10), datetime.min.time(), timezone.utc) + timedelta(hours=1)
    return timedelta(hours=2 if start <= utc < end else 1)


def to_dutch(utc):
    """Naive Dutch wall-clock time for an aware UTC datetime."""
    return (utc + dutch_offset(utc)).replace(tzinfo=None)


def slot_utc(day, hhmm):
    """The UTC moment of Dutch wall-clock time hhmm on day."""
    h, m = (int(x) for x in hhmm.split(":"))
    wall = datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc)
    summer = wall - timedelta(hours=2)
    return summer if dutch_offset(summer) == timedelta(hours=2) else wall - timedelta(hours=1)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def _ts_dt(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


# --- the file ---------------------------------------------------------------------------------------------------
def _path(data_dir):
    return Path(data_dir if data_dir is not None else statsstore.DATA) / DATA_FILE


def load(data_dir=None):
    p = _path(data_dir)
    q = json.loads(json.dumps(DEFAULT))
    if p.exists():
        q.update(json.loads(p.read_text(encoding="utf-8") or "{}"))
    q["trial"] = {**DEFAULT["trial"], **(q.get("trial") or {})}
    q["trial_batch"] = {**DEFAULT["trial_batch"], **(q.get("trial_batch") or {})}
    for key in ("browser_posting", "streams"):
        q[key] = {**DEFAULT[key], **(q.get(key) or {})}
    q["slot_order"] = list(q.get("slot_order") or DEFAULT["slot_order"])
    for e in q["entries"]:   # entries from before Instagram: not live elsewhere yet -> it goes too, else skipped
        if "instagram" not in e:
            live = any(e.get(p, {}).get("state") == "live" for p in ("youtube", "tiktok"))
            e["instagram"] = {"state": "skipped" if live else "queued"}
    return q


def browser_on(q):
    """Browser mode is on: TikTok/YouTube are scheduled in Chrome, Instagram goes by its own `instagram_at`."""
    return bool((q.get("browser_posting") or {}).get("on"))


def trial_settings(data_dir=None):
    return load(data_dir)["trial"]


def set_trial(views=None, hours=None, data_dir=None):
    q = load(data_dir)
    for key, val in (("views", views), ("hours", hours)):
        if val is not None:
            if int(val) <= 0:
                raise ValueError(f"{key} must be more than 0")
            q["trial"][key] = int(val)
    save(q, data_dir)
    return q["trial"]


def save(q, data_dir=None):
    statsstore._write_atomic(_path(data_dir), json.dumps(q, indent=1, ensure_ascii=False) + "\n")


def _find(q, name):
    for e in q["entries"]:
        if e["name"] == name:
            return e
    raise KeyError(f"{name} is not in the queue")


def _parts(e):
    """The parts of e that get posted: the platforms, plus `instagram_trial` on an announcement."""
    return PLATFORMS + ((TRIAL_PART,) if TRIAL_PART in e else ())


def _all_queued(e):
    """Nothing sent yet (a skipped platform, an old entry that was live before Instagram, is not 'being posted')."""
    return all(e.get(p, {}).get("state") in ("queued", "skipped") for p in _parts(e))


# --- captions ---------------------------------------------------------------------------------------------------
def game_tag(game):
    t = re.sub(r"[^0-9a-z]", "", (game or "").lower())
    return "#" + t if t else ""


def caption_of(e, platform):
    """The caption for one platform: the entry's own caption for it (post.captions), else the shared caption."""
    return (e.get("captions") or {}).get(platform) or e.get("caption") or ""


def _tagged(text, game):
    """text with #wesleynederpel and the game hashtag added when it lacks them."""
    words = text.lower().split()
    return " ".join([text] + [t for t in (TAG, game_tag(game)) if t and t not in words]).strip()


def caption_for(post, hook):
    """Caption, title, description, tags and game from the plan's post block; the hook when there is none.
    post.captions {platform: text} (optional, 2026-11-27): a caption of its own for tiktok, youtube or instagram,
    tagged like the shared one; a platform without one uses the shared caption (caption_of). YouTube's own caption
    becomes the description (an explicit description wins); the title never changes with it."""
    post = dict(post or {})
    plain = re.sub(r"\*", "", hook or "").strip()
    caption = (post.get("caption") or plain).strip()
    bare = lambda s: re.sub(r"#\S+|[^0-9a-z]", "", (s or "").lower())   # noqa: E731
    copied = bool(bare(plain)) and bare(plain) in (bare(caption), bare(post.get("title")))
    check = not post.get("caption") or not post.get("game") or copied   # the hook again: my feedback 2026-11-24
    words = caption.lower().split()
    gt = game_tag(post.get("game"))
    add = [t for t in ((TAG, gt) + (EXTRA_TAGS if not post.get("caption") else ())) if t and t not in words]
    caption = " ".join([caption] + add).strip()
    own = re.sub(r"#\S+", "", post.get("caption") or "").strip()   # a caption of its own beats the hook as title
    title = (post.get("title") or own or plain or caption.split("#")[0]).strip()
    tags = post.get("tags") or [t.lstrip("#") for t in caption.split() if t.startswith("#")]
    own_captions = post.get("captions") if isinstance(post.get("captions"), dict) else {}
    captions = {p: _tagged(str(own_captions[p]).strip(), post.get("game")) for p in PLATFORMS
                if str(own_captions.get(p) or "").strip()}
    check = check or (bool(bare(plain)) and any(bare(plain) == bare(c) for c in captions.values()))
    return {"caption": caption, "captions": captions, "title": title,
            "description": post.get("description") or captions.get("youtube") or caption, "tags": tags,
            "game": post.get("game") or "", "check_caption": check}


# --- slots ------------------------------------------------------------------------------------------------------
def next_slot(q, now):
    """(hhmm, slot_day 'YYYY-MM-DD', base UTC datetime): the earliest slot >= now + 10 min that is still free."""
    taken = {(e.get("slot_day"), e.get("slot")) for e in q["entries"] if e.get("slot_at")}
    taken |= {(e.get("ig_slot_day"), e.get("ig_slot")) for e in q["entries"] if e.get("instagram_at")}
    now_dt = _ts_dt(now)
    day = to_dutch(now_dt).date()
    for _ in range(3650):
        for hhmm in sorted(q["slots"]):
            base = slot_utc(day, hhmm)
            if (base - now_dt).total_seconds() >= MIN_LEAD and (day.isoformat(), hhmm) not in taken:
                return hhmm, day.isoformat(), base
        day += timedelta(days=1)
    raise RuntimeError("no free slot")


def _jittered(base, jitter_min, rand):
    minutes = round((rand() * 2 - 1) * jitter_min / 5) * 5
    t = base + timedelta(minutes=minutes)
    day = to_dutch(base).date()
    lo, hi = slot_utc(day, "00:00"), slot_utc(day, "23:55")
    return min(max(t, lo), hi)


def is_night(dt):
    """True during NIGHT (Dutch time): no Instagram post then. dt is an aware UTC datetime."""
    d = to_dutch(dt)
    m = d.hour * 60 + d.minute
    return m >= _mins(NIGHT[0]) or m < _mins(NIGHT[1])


def _batch_next(tb, now, rand):
    """The next batch slot at least MIN_LEAD after now (a missed slot is never made up), jittered, moved to MIN_GAP
    after the last post (last_at) when it would be earlier, and never at night. ISO UTC."""
    now_dt = _ts_dt(now)
    lead = now_dt + timedelta(seconds=MIN_LEAD)
    gap = parse(tb["last_at"]) + timedelta(seconds=MIN_GAP) if tb.get("last_at") else None
    day = to_dutch(now_dt).date()
    for _ in range(3650):
        opens, closes = slot_utc(day, NIGHT[1]), slot_utc(day, NIGHT[0]) - timedelta(minutes=5)
        for hhmm in sorted(tb["slots"], key=_mins):
            base = slot_utc(day, hhmm)
            if (base - now_dt).total_seconds() < MIN_LEAD or is_night(base):
                continue
            t = min(max(_jittered(base, tb["jitter_min"], rand), opens), closes)   # jitter never reaches the night
            t = max(t, lead, gap or t)   # never before now + MIN_LEAD, nor within MIN_GAP of the last post
            if not is_night(t):
                return iso(t)
        day += timedelta(days=1)
    raise RuntimeError("no free batch slot")


def _gap_base(q):
    """The trial_batch dict with last_at = the later of the batch's last post and the last Instagram post of any kind."""
    tb = q["trial_batch"]
    later = max([x for x in (tb.get("last_at"), q.get("instagram_last_at")) if x], default=None)
    return {**tb, "last_at": later}


def set_batch(on, data_dir=None, now=time.time, rand=random.random):
    """Switch the Trial Reel batch on (next_at = the next batch slot, a pause cleared) or off (the Instagram posts
    that waited for it get new normal slots). -> the batch state."""
    q = load(data_dir)
    tb = q["trial_batch"]
    tb["on"] = bool(on)
    if on:
        tb["next_at"], tb["paused"] = _batch_next(_gap_base(q), now(), rand), None
    else:
        reslot_waiting_instagram(q, now(), rand)
    save(q, data_dir)
    return tb


def slot_entry(q, e, now, rand):
    """Give e the next free normal slot (the back of the line), jittered as add does."""
    if browser_on(q) and e.get("slot_at") is None:
        return   # browser mode: no normal slot (it would take one from the queue); Instagram goes by instagram_at
    hhmm, day, base = next_slot(q, now)
    e["slot"], e["slot_day"], e["slot_at"] = hhmm, day, iso(_jittered(base, q["jitter_min"], rand))
    _set_wait(e, None)


def reslot_waiting_instagram(q, now, rand):
    """After the batch: every entry whose only queued posts are Instagram ones (its slot has passed while the batch
    held them) gets a fresh slot, in queue order, one per slot: never a burst of overdue posts. Browser mode: the
    day-list slot stays (Chrome's parts hold that time); only `instagram_at` moves. -> their names."""
    names, browser = [], browser_on(q)
    for e in q["entries"]:
        queued = [p for p in _posts(e) if e.get(p, {}).get("state") == "queued"]
        due = _due_at(e, "instagram") if browser else e.get("slot_at")
        if queued and all(p in INSTAGRAM for p in queued) and due and parse(due).timestamp() <= now:
            if browser:
                e.update(_instagram_slot(q, now, rand))
                _set_wait(e, None)
            else:
                slot_entry(q, e, now, rand)
            names.append(e["name"])
    return names


def is_batch(e):
    """A batch entry: it goes out as an Instagram Trial Reel; YouTube and TikTok go at its normal slot."""
    return bool(e.get("batch"))


INSTAGRAM = ("instagram", "instagram_trial")   # the posts that count as Instagram (hold while the batch is on, MIN_GAP)
WAIT_BATCH = "waits for the Trial Reel batch"


def _posts(e):
    """The posts the normal loop sends for e: a batch entry's own `instagram` belongs to the batch."""
    return [p for p in _parts(e) if not (p == "instagram" and is_batch(e))]


def _left_to_post(e):
    """Whether a post the normal loop would send is still queued."""
    return any(e.get(p, {}).get("state") == "queued" for p in _posts(e))


def batch_left(q):
    """Names, in queue order, of the batch entries the batch can still post: Instagram queued, caption not flagged."""
    return [e["name"] for e in q["entries"]
            if is_batch(e) and e.get("instagram", {}).get("state") == "queued" and not _held(e, "instagram")]


def migrate_batch(data_dir=None):
    """Mark the entries the running batch already works on (Instagram queued or failed, or a Trial Reel) as batch
    entries; they keep their normal slot. Idempotent; trial_batch and every instagram dict stay as they are.
    -> the names marked."""
    q, marked = load(data_dir), []
    for e in q["entries"]:
        ig = e.get("instagram", {})
        if not (ig.get("state") in ("queued", "failed") or ig.get("trial")):
            continue
        if not is_batch(e):
            e["batch"] = True
            marked.append(e["name"])
    save(q, data_dir)
    return marked


def _instagram_slot(q, now, rand):
    """The browser-mode Instagram time: the next free slot, jittered, with the slot it counts against."""
    hhmm, day, base = next_slot(q, now)
    return {"instagram_at": iso(_jittered(base, q["jitter_min"], rand)), "ig_slot": hhmm, "ig_slot_day": day}


def set_browser(on, tiktok=None, youtube=None, data_dir=None, now=time.time, rand=random.random):
    """Switch browser posting on/off (notes/browser-posting-design.md, "Switching on and off"); -> browser_posting.
    On: parts already sent (waiting_tap) stay as they are; an entry with an unsent TikTok/YouTube part loses a future
    slot and, with Instagram still queued, gets its own instagram_at. Off: scheduled parts stay scheduled (never
    re-sent), browser_due parts go back to queued, entries with something queued but no slot get a normal slot, and
    the day list goes. Switching to the state it already has changes nothing."""
    q = load(data_dir)
    bp = q["browser_posting"]
    was, t = bool(bp.get("on")), now()
    bp["on"] = bool(on)
    if tiktok:
        bp["tiktok"] = tiktok
    if youtube:
        bp["youtube"] = youtube
    if bool(on) and not was:
        for e in q["entries"]:
            if not any(e.get(p, {}).get("state") == "queued" for p in BROWSER):
                continue
            if e.get("slot_at") and parse(e["slot_at"]).timestamp() > t:
                e["slot"] = e["slot_day"] = e["slot_at"] = None
            if e.get("instagram", {}).get("state") == "queued" and not e.get("instagram_at"):
                e.update(_instagram_slot(q, t, rand))
    elif not on and was:
        for e in q["entries"]:
            for p in BROWSER:
                if e.get(p, {}).get("state") == "browser_due":
                    e[p] = {"state": "queued"}
            if e.get("slot_at") is None and _left_to_post(e):
                slot_entry(q, e, t, rand)
        q.pop("day", None)
    save(q, data_dir)
    return bp


def add(name, post, data_dir=None, now=time.time, rand=random.random, hook="", instagram_skip=None, batch=False,
        instagram_reel=False):
    """Queue a video at the next free slot; an entry that exists already is returned unchanged. instagram_skip (a
    reason): Instagram starts as skipped (e.g. the clip already went out as a Trial Reel). batch: a batch entry
    (its Instagram goes as a Trial Reel at a batch slot), with a normal slot for YouTube/TikTok like any entry.
    instagram_reel (an announcement): its Instagram is a normal Reel, and it gets a second Instagram part
    (`instagram_trial`, a Trial Reel, sent after MIN_GAP); every other entry's only Instagram post is a Trial Reel."""
    q = load(data_dir)
    try:
        return _find(q, name)
    except KeyError:
        pass
    if browser_on(q):   # no TikTok/YouTube slot: Chrome schedules those; Instagram has its own due time
        slot = {"slot": None, "slot_day": None, "slot_at": None, **_instagram_slot(q, now(), rand)}
    else:
        hhmm, day, base = next_slot(q, now())
        slot_at = iso(_jittered(base, q["jitter_min"], rand))
        slot = {"slot": hhmm, "slot_day": day, "slot_at": slot_at}
    e = {"name": name, "output": f"output/{name}.mp4", "added_at": iso(_ts_dt(now())), **slot,
         **caption_for(post, hook),
         "youtube": {"state": "queued"}, "tiktok": {"state": "queued"},
         "instagram": {"state": "skipped", "reason": instagram_skip} if instagram_skip else {"state": "queued"}}
    if batch:
        e["batch"] = True
    if instagram_reel:
        e["instagram_reel"] = True
        e[TRIAL_PART] = {"state": "queued"}
    q["entries"].append(e)
    save(q, data_dir)
    return e


def edit(name, fields, data_dir=None):
    """Caption, title, ... while nothing is sent, or while Instagram (public, the last to go) still waits."""
    q = load(data_dir)
    e = _find(q, name)
    if not (_all_queued(e) or e.get("instagram", {}).get("state") == "queued"):
        raise ValueError(f"{name} is already being posted: it can't be changed any more")
    e.update({k: v for k, v in fields.items() if k in EDITABLE})
    if "captions" in fields:   # empty = the shared caption again; only the three platforms, only text
        own = fields["captions"] if isinstance(fields["captions"], dict) else {}
        e["captions"] = {p: own[p].strip() for p in PLATFORMS if isinstance(own.get(p), str) and own[p].strip()}
    if "caption" in fields or "captions" in fields or "game" in fields:
        texts = [e["caption"]] + list((e.get("captions") or {}).values())
        e["check_caption"] = any(TAG not in t.lower().split() for t in texts) or not e.get("game")
    save(q, data_dir)
    return e


def remove(name, data_dir=None):
    q = load(data_dir)
    e = _find(q, name)
    if not _all_queued(e):
        raise ValueError(f"{name} is already being posted: it can't be removed from the queue")
    q["entries"].remove(e)
    save(q, data_dir)


def retry(name, platform, data_dir=None):
    q = load(data_dir)
    e = _find(q, name)
    if e.get(platform, {}).get("state") == "failed":
        e[platform] = {"state": "queued"}
    save(q, data_dir)
    return e


# --- uploading --------------------------------------------------------------------------------------------------
def default_uploaders(creds_mod=None):
    """{platform: fn(path, entry) -> dict}: the real connectors with the logins from secrets.json."""
    import credentials
    creds_mod = creds_mod or credentials

    def youtube(path, e):
        from platforms import youtube_upload
        return youtube_upload.upload(creds_mod.get("youtube"), path, e.get("title"), e.get("description"),
                                     e.get("tags"), on_tokens=lambda t: creds_mod.put("youtube", **t))

    def tiktok(path, e):
        from platforms import tiktok_upload
        return tiktok_upload.upload(creds_mod.get("tiktok"), path, on_tokens=lambda t: creds_mod.put("tiktok", **t))

    def instagram(path, e, trial=False):
        from platforms import instagram_upload
        return instagram_upload.upload(creds_mod.get("instagram"), path, caption_of(e, "instagram") or e.get("description") or "",
                                       trial=trial)

    return {"youtube": youtube, "tiktok": tiktok, "instagram": instagram,
            "instagram-trial": lambda path, e: instagram(path, e, trial=True)}


LOCK_STALE = 3600        # a lock older than an hour was left by a crashed run (an upload takes minutes)
STUCK = 3600             # an upload "uploading" for an hour was interrupted
WAIT_SYNC = "waiting for the file to sync"
LOGIN_EXPIRED = "Instagram login expired: reconnect in Settings"
WAIT_CAPTION = "check the caption first"   # a flagged caption: Instagram posts in public, so it waits for my edit
OFFLINE_ATTRS = 0x1000 | 0x400000   # FILE_ATTRIBUTE_OFFLINE | RECALL_ON_DATA_ACCESS: OneDrive online-only


def file_ready(path):
    """The video exists here with its bytes (not an online-only OneDrive placeholder)."""
    try:
        st = Path(path).stat()
    except OSError:
        return False
    return st.st_size > 0 and not (getattr(st, "st_file_attributes", 0) & OFFLINE_ATTRS)


def _lock(lock_file, now):
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if now - lock_file.stat().st_mtime > LOCK_STALE:
            lock_file.unlink()
    except OSError:
        pass
    try:
        lock_file.open("x").close()
        return True
    except FileExistsError:
        return False


def _error_text(e):
    if getattr(e, "reconnect", False):
        return f"log in again in Settings ({e})"
    return str(e) or e.__class__.__name__


def _default_lock():
    from common import TEMP
    return TEMP / "post.lock"


def send_due(data_dir=None, now=time.time, uploaders=None, is_processor=None, root=None, lock_file=None):
    """Upload at most one due video (both platforms). Processor PC only. -> the lines it did."""
    common.require_home("post")   # home PC only
    if is_processor is None:
        import streams
        is_processor = streams.is_processor
    if not is_processor():
        return []
    root = Path(root) if root is not None else statsstore.ROOT
    lock_file = Path(lock_file) if lock_file is not None else _default_lock()
    t = now()
    if not _lock(lock_file, time.time()):
        return ["post: another run is busy"]
    try:
        return _send_one(data_dir, t, uploaders, root)
    finally:
        lock_file.unlink(missing_ok=True)


def _sendable(q, e):
    """The queued posts send_due may send for e: never TikTok/YouTube in browser mode (Chrome posts those)."""
    skip = BROWSER if browser_on(q) else ()
    return [p for p in _posts(e) if p not in skip and e.get(p, {}).get("state") == "queued"]


def _due_at(e, p):
    """When platform p of e is due: Instagram by `instagram_at` (else the slot), the rest by `slot_at`."""
    return (e.get("instagram_at") or e.get("slot_at")) if p in INSTAGRAM else e.get("slot_at")


def _is_due(q, e, t):
    return any(_due_at(e, p) and parse(_due_at(e, p)).timestamp() <= t for p in _sendable(q, e))


def _held(e, p):
    """Instagram posts in public at once: a flagged caption (the hook, no game) waits until I edit it."""
    return p in INSTAGRAM and bool(e.get("check_caption"))


def _update(data_dir, name, change):
    """Reload the queue, apply change(entry) to the fresh entry and save at once: the dashboard (add, edit,
    remove, retry) may have changed queue.json during an upload. The fresh entry, or None when it is gone."""
    q = load(data_dir)
    try:
        e = _find(q, name)
    except KeyError:
        return None
    change(e)
    save(q, data_dir)
    return e


def _mark_instagram(data_dir, t):
    """Remember the time of the last Instagram post of any kind (MIN_GAP counts from it)."""
    q = load(data_dir)
    q["instagram_last_at"] = iso(_ts_dt(t))
    save(q, data_dir)


def _set_wait(e, wait):
    if wait:
        e["wait"] = wait
    else:
        e.pop("wait", None)


def _send_one(data_dir, t, uploaders, root, only=None):
    q, lines, changed = load(data_dir), [], False
    for e in q["entries"]:   # uploads that never finished (PC off, crash) go to failed: Retry sends them again
        for p in _parts(e):
            st = e.get(p, {})
            if st.get("state") == "uploading" and t - parse(st.get("started", "1970-01-01T00:00:00Z")).timestamp() > STUCK:
                e[p] = {"state": "failed", "error": "the upload was interrupted: press Retry"}
                lines.append(f"post: {e['name']} {p} upload interrupted")
                changed = True
    if q["trial_batch"]["on"] and only is None:   # the batch's Trial Reel first; the normal loop runs after it
        if changed:
            save(q, data_dir)
            changed = False
        lines += _send_batch(data_dir, t, uploaders, root)
        q = load(data_dir)
    batch_on = q["trial_batch"]["on"]
    last = q.get("instagram_last_at")
    gap_hold = (bool(last) and t < parse(last).timestamp() + MIN_GAP) or is_night(_ts_dt(t))   # Instagram waits
    due = sorted((e for e in q["entries"]
                  if (only is None or e["name"] == only)
                  and _is_due(q, e, t)),
                 key=lambda e: e.get("instagram_at") or e["slot_at"])
    for e in due:
        path = root / e["output"]
        if not file_ready(path):
            if e.get("wait") != WAIT_SYNC:
                e["wait"], changed = WAIT_SYNC, True
                lines.append(f"post: {e['name']} {WAIT_SYNC}")
            continue
        queued = _sendable(q, e)
        todo = [p for p in queued if not _held(e, p) and not (p in INSTAGRAM and (batch_on or gap_hold))
                and _due_at(e, p) and parse(_due_at(e, p)).timestamp() <= t
                and not (p == TRIAL_PART and "instagram" in queued)]   # the Reel goes first
        if any(_held(e, p) for p in queued):
            wait = WAIT_CAPTION
        else:   # Instagram waits for the batch (or the 2 h gap, silently); YouTube/TikTok of the entry still go
            wait = WAIT_BATCH if batch_on and any(p in INSTAGRAM for p in queued) else None
        if wait and e.get("wait") != wait:
            lines.append(f"post: {e['name']} instagram: {wait}")
        if not todo:   # only Instagram left and it is held: the next video goes
            if e.get("wait") != wait:
                _set_wait(e, wait)
                changed = True
            continue
        if changed:
            save(q, data_dir)
        name, started = e["name"], iso(_ts_dt(t))

        def mark(fresh):
            _set_wait(fresh, wait)
            for p in todo:
                fresh[p] = {"state": "uploading", "started": started}
        e = _update(data_dir, name, mark) or e
        ups = uploaders or default_uploaders()
        for p in todo:
            trial = p == TRIAL_PART or (p == "instagram" and not e.get("instagram_reel"))   # a Reel only for an announcement's first post
            try:
                res = ups["instagram-trial" if trial else p](path, e)
            except Exception as err:   # one platform failing never stops the other
                if trial and _trial_wait(err):   # Meta refuses Trial Reels / no public link: try again next run
                    _update(data_dir, name, lambda fresh, p=p: fresh.__setitem__(p, {"state": "queued"}))
                    lines.append(f"post: {name} {p} waits: {_error_text(err)}")
                    continue
                st = {"state": "failed", "error": _error_text(err)}
                _update(data_dir, name, lambda fresh, p=p, st=st: fresh.__setitem__(p, st))
                lines.append(f"post: {name} {p} failed: {st['error']}")
                continue
            if p in INSTAGRAM:   # a Reel needs no tap
                st = {"state": "live", "uploaded_at": iso(_ts_dt(t)), "live_at": iso(_ts_dt(t)), **res,
                      **({"trial": True, "trial_ok": bool(res.get("trial_ok"))} if trial else {})}
                _update(data_dir, name, lambda fresh, p=p, st=st: fresh.__setitem__(p, st))
                _mark_instagram(data_dir, t)
                if p in ("instagram", TRIAL_PART):
                    statsstore.link(name, p, res["id"], res.get("url", ""), _dir(data_dir), auto=True)
                lines.append(f"post: {name} {p} live")
                continue
            st = {"state": "waiting_tap", "uploaded_at": iso(_ts_dt(t)), **res}
            _update(data_dir, name, lambda fresh, p=p, st=st: fresh.__setitem__(p, st))
            if p == "youtube":
                statsstore.link(name, "youtube", res["id"], res.get("url", ""), _dir(data_dir), auto=True)
            lines.append(f"post: {name} {p} uploaded, waiting for my tap")
        return lines
    if changed:
        save(q, data_dir)
    return lines


def _trial_wait(err):
    """A Trial Reel upload error that is not the video's fault (Meta refuses Trial Reels, no tunnel link)."""
    from platforms.instagram_upload import TrialLocked
    from platforms.tunnel import TunnelError
    return isinstance(err, (TrialLocked, TunnelError))


def _send_batch(data_dir, t, uploaders, root):
    """One Trial Reel when the batch's next_at has come: the first entry in batch_left. Never a burst: next_at then
    moves to the next slot after now."""
    q = load(data_dir)
    tb = q["trial_batch"]
    if tb["paused"]:
        return []
    left = batch_left(q)
    if not left:
        tb["on"] = False
        reslot_waiting_instagram(q, t, random.random)
        save(q, data_dir)
        return ["post: trial batch off: no Instagram video left"]
    if not tb["next_at"] or parse(tb["next_at"]).timestamp() > t or is_night(_ts_dt(t)):
        return []   # a slot missed overnight goes at the first run after NIGHT ends
    lines, e = [], None
    for n in left:   # a file still syncing waits; the next ready video goes in its place
        cand = _find(q, n)
        if file_ready(root / cand["output"]):
            e = cand
            break
        if cand.get("wait") != WAIT_SYNC:
            cand["wait"] = WAIT_SYNC
            lines.append(f"post: {n} {WAIT_SYNC}")
    if lines:
        save(q, data_dir)
    if e is None:
        return lines
    name, path = e["name"], root / e["output"]
    started = iso(_ts_dt(t))
    kept = {"retried": True} if e.get("instagram", {}).get("retried") else {}   # its one automatic retry is used

    def mark(fresh):
        _set_wait(fresh, None)
        fresh["instagram"] = {"state": "uploading", "started": started, **kept}
    e = _update(data_dir, name, mark) or e

    def settle(entry_state, posted=False, **batch):   # the entry's Instagram state and the batch state, on a fresh queue
        fresh = load(data_dir)
        if posted:
            fresh["instagram_last_at"] = started
        if entry_state is not None:
            try:
                _find(fresh, name)["instagram"] = entry_state
            except KeyError:
                pass
        fresh["trial_batch"].update(batch)
        save(fresh, data_dir)

    ups = uploaders or default_uploaders()
    try:
        res = ups["instagram-trial"](path, e)
    except Exception as err:
        from platforms.instagram_upload import TrialLocked
        from platforms.tunnel import TunnelError
        text = _error_text(err)
        if isinstance(err, TrialLocked):   # Meta refuses Trial Reels (again): wait, the video is not at fault
            settle({"state": "queued", **kept}, paused=text)
            return lines + [f"post: {name} trial batch paused: {text}"]
        if getattr(err, "reconnect", False):   # an expired login: every next slot would fail the same way
            settle({"state": "queued", **kept}, paused=LOGIN_EXPIRED)
            return lines + [f"post: {name} trial batch paused: {LOGIN_EXPIRED}"]
        if isinstance(err, TunnelError):   # no public link: try again next run
            settle({"state": "queued", **kept})
            return lines + [f"post: {name} instagram back to queued: {text}"]
        if not kept:   # the first failure: one more try at the next slot (this slot is used)
            settle({"state": "queued", "retried": True}, next_at=_batch_next(_gap_base(q), t, random.random))
            return lines + [f"post: {name} instagram trial failed, retry next slot"]
        settle({"state": "failed", "error": text}, next_at=_batch_next(_gap_base(q), t, random.random))   # the slot is used
        return lines + [f"post: {name} instagram failed: {text}"]
    ok = bool(res.get("trial_ok"))
    live = {"state": "live", "trial": True, "trial_ok": ok, "id": res.get("id"), "url": res.get("url", ""),
            "uploaded_at": started, "live_at": started}
    batch = {"last_at": started, "next_at": _batch_next({**tb, "last_at": started}, t, random.random)}
    if not ok:   # every next one would come out normal too
        batch["paused"] = "came out as a normal Reel"
    settle(live, posted=True, **batch)
    statsstore.link(name, "instagram", res["id"], res.get("url", ""), _dir(data_dir), auto=True)
    lines.append(f"post: {name} instagram trial live")
    if not ok:
        lines.append(f"post: {name} came out as a normal Reel: trial batch paused")
    return lines


def post_now(name, game=None, data_dir=None, now=time.time, uploaders=None, root=None, notes_dir=None,
             lock_file=None):
    """Queue output/<name>.mp4 (if it isn't yet) and upload it right away (home PC only, no processor check):
    for a post I want out now, whether or not this PC is the processor. YouTube private, TikTok inbox draft as usual."""
    common.require_home("post-now")   # home PC only
    root = Path(root) if root is not None else statsstore.ROOT
    notes_dir = Path(notes_dir) if notes_dir is not None else root / "notes" / "clips"
    if not (root / "output" / f"{name}.mp4").is_file():
        raise FileNotFoundError(f"output/{name}.mp4 does not exist")
    post, hook = {}, ""
    if (notes_dir / f"{name}.md").is_file():
        import dashdata
        note = dashdata.parse_note(notes_dir / f"{name}.md")
        post, hook = dict(dashdata.note_post(note) or {}), note["hook"]
    if game:
        post["game"] = game
    add(name, post, data_dir, now=now, hook=hook)
    t = now()
    q = load(data_dir)
    e = _find(q, name)
    if _all_queued(e):
        e["slot_at"] = iso(_ts_dt(t))
        if browser_on(q):   # Instagram is due by instagram_at there
            e["instagram_at"] = e["slot_at"]
        save(q, data_dir)
    lock_file = Path(lock_file) if lock_file is not None else _default_lock()
    if not _lock(lock_file, time.time()):
        return ["post: another run is busy"]
    try:
        return _send_one(data_dir, t, uploaders, root, only=name)
    finally:
        lock_file.unlink(missing_ok=True)


def _dir(data_dir):
    return Path(data_dir if data_dir is not None else statsstore.DATA)


def _default_tiktok_status():
    import credentials
    from platforms import tiktok_upload
    return lambda pid: tiktok_upload.status(credentials.get("tiktok"), pid,
                                            on_tokens=lambda tk: credentials.put("tiktok", **tk))


def _go_live(e, platform, url, post_id, live_at, data_dir):
    """Link the post in statsstore (first: a failure leaves the entry unchanged), then mark the part live."""
    statsstore.link(e["name"], platform, post_id, url, _dir(data_dir), auto=True)
    e[platform] = {"state": "live", "url": url, "id": post_id, "live_at": live_at}


def _hhmm_nl(dt):
    return to_dutch(dt).strftime("%H:%M")


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def _find_tiktok_row(e, st, rows, taken):
    """The TikTok row of a post Chrome scheduled: by its id when known, else not linked yet, posted within 30 min of
    the scheduled time and with the first 40 caption characters it was scheduled with (else the entry's caption)."""
    if st.get("id"):
        return next((r for r in rows if r.get("platform") == "tiktok" and r.get("post_id") == st["id"]
                     and ("tiktok", r["post_id"]) not in taken), None)
    start, at_ = st.get("caption40") or _norm(caption_of(e, "tiktok"))[:40], parse(st["at"])   # caption40: since 2026-11-27
    for r in rows:
        if r.get("platform") != "tiktok" or ("tiktok", r.get("post_id")) in taken or not r.get("posted_at"):
            continue
        if abs((parse(r["posted_at"]) - at_).total_seconds()) <= 1800 and start and _norm(r.get("caption")).startswith(start):
            return r
    return None


def _check_scheduled(e, p, rows, taken, now, data_dir):
    st = e[p]
    if p == "youtube":
        seen = sorted(r["fetched_at"] for r in rows if r.get("platform") == "youtube" and r.get("post_id") == st.get("id"))
        row = {"post_id": st.get("id"), "url": f"https://youtube.com/shorts/{st.get('id')}", "posted_at": seen[0]} if seen and st.get("id") else None
    else:
        row = _find_tiktok_row(e, st, rows, taken)
    if row:
        _go_live(e, p, row.get("url") or "", row["post_id"], row.get("posted_at") or iso(_ts_dt(now())), data_dir)
        return f"post: {e['name']} {p} live"
    deadline = parse(st["at"]) + timedelta(seconds=LIVE_GIVE_UP)
    if _ts_dt(now()) > deadline:
        e[p] = {"state": "failed", "error": f"scheduled for {_hhmm_nl(parse(st['at']))}, not live by {_hhmm_nl(deadline)}"}
        return f"post: {e['name']} {p} failed: {e[p]['error']}"
    return None


def check_live(data_dir=None, now=time.time, tiktok_status=None, rows=None):
    """waiting_tap -> live: TikTok by its publish status, YouTube once its video shows in the (public) stats.
    Browser mode: a `scheduled` part goes live when its post shows in the stats (YouTube by id, TikTok by id or by
    time + caption) and fails when it is still not live LIVE_GIVE_UP after its scheduled time."""
    q, lines, changed = load(data_dir), [], False
    waiting = [(e, p) for e in q["entries"] for p in PLATFORMS if e.get(p, {}).get("state") == "waiting_tap"]
    scheduled = [(e, p) for e in q["entries"] for p in BROWSER if e.get(p, {}).get("state") == "scheduled"]
    if not waiting and not scheduled:
        return lines
    rows = statsstore.read_rows(_dir(data_dir)) if rows is None else rows
    status_fn = tiktok_status or (_default_tiktok_status() if waiting else None)
    links = statsstore.load_links(_dir(data_dir)) if scheduled else {}
    taken = statsstore.linked_post_ids(links) if scheduled else set()
    for e, p in scheduled:
        own = {(pl, v["id"]) for pl, v in links.get(e["name"], {}).items() if isinstance(v, dict) and "id" in v}
        line = _check_scheduled(e, p, rows, taken - own, now, data_dir)
        if line:
            lines.append(line)
            changed = True
            if e[p].get("state") == "live":
                taken.add((p, e[p]["id"]))
    for e, p in waiting:
        st = e[p]
        if p == "youtube":
            seen = sorted(r["fetched_at"] for r in rows if r.get("platform") == "youtube" and r.get("post_id") == st.get("id"))
            if seen:
                st.update(state="live", live_at=seen[0])
                lines.append(f"post: {e['name']} youtube live")
                changed = True
            continue
        try:
            s = status_fn(st.get("publish_id"))
        except Exception as err:
            lines.append(f"post: {e['name']} tiktok status: {err}")
            continue
        if s["status"] == "FAILED":
            e[p] = {"state": "failed", "error": f"TikTok refused the draft ({s.get('error') or 'no reason given'})"}
            lines.append(f"post: {e['name']} tiktok failed: {e[p]['error']}")
            changed = True
        elif s["status"] == "PUBLISH_COMPLETE" and s.get("post_id"):
            row = next((r for r in rows if r.get("platform") == "tiktok" and r.get("post_id") == s["post_id"]), {})
            st.update(state="live", post_id=s["post_id"], url=row.get("url", ""),
                      live_at=row.get("posted_at") or iso(_ts_dt(now())))
            statsstore.link(e["name"], "tiktok", s["post_id"], st["url"], _dir(data_dir), auto=True)
            lines.append(f"post: {e['name']} tiktok live")
            changed = True
    if changed:
        save(q, data_dir)
    return lines


def browser_due_now(data_dir=None, now=time.time):
    """(name, platform) of the `browser_due` parts whose slot has passed today, not at night: Chrome publishes them
    now. One from an earlier day waits for today's list (plan_day puts it back in the queue): it needs a new yes."""
    t, out = _ts_dt(now()), []
    if is_night(t):
        return out
    today = to_dutch(t).date()
    for e in load(data_dir)["entries"]:
        if e.get("slot_at") and parse(e["slot_at"]) <= t and not _stale_due(e, today):
            out += [(e["name"], p) for p in BROWSER if e.get(p, {}).get("state") == "browser_due"]
    return out


def slot_held(data_dir=None, now=time.time, rand=random.random):
    """A batch entry held without a normal slot (from before 2026-11-27, when YouTube/TikTok waited for the Trial
    Reel's verdict) gets one at the back of the line, one per slot, while it has something left to post. The Trial
    Reel itself is never judged: Instagram decides. -> the lines it did."""
    q, lines, changed = load(data_dir), [], False
    if browser_on(q):
        return lines   # browser mode: such entries have no normal slot by design
    for e in q["entries"]:
        if is_batch(e) and e.get("slot_at") is None and _left_to_post(e):
            slot_entry(q, e, now(), rand)
            lines.append(f"post: {e['name']} slot {e['slot_day']} {e['slot']}")
            changed = True
    if changed:
        save(q, data_dir)
    return lines


def run(data_dir=None, is_processor=None):
    """The scheduled run (every 15 min): send what is due, see what went live, slot held batch entries, then the
    stream-clip Trial Reels (trials.py). Processor PC only."""
    common.require_home("post")   # home PC only
    if is_processor is None:
        import streams
        is_processor = streams.is_processor
    if not is_processor():
        return []

    def trial_reels(data_dir):
        import trials   # late: trials imports this module
        return trials.run(data_dir=data_dir)

    lines = []
    for name, step in (("send_due", lambda: send_due(data_dir, is_processor=is_processor)),
                       ("check_live", lambda: check_live(data_dir)),
                       ("slot_held", lambda: slot_held(data_dir)), ("trials", lambda: trial_reels(data_dir))):
        try:
            lines += step()
        except Exception as e:   # never fails the scheduled run
            lines.append(f"post: {name}: {e}")
    return lines


def test_upload(platform, path, uploaders=None):
    """One upload of any file, to check a login and what the platform does with it."""
    common.require_home("test-upload")   # home PC only
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found")
    ups = uploaders or default_uploaders()
    return ups[platform](path, {"title": "ClipEditor test", "description": "test upload", "tags": []})


# --- slots that learn -------------------------------------------------------------------------------------------
REVIEW_DAYS = 14        # a slot review at most every two weeks
MIN_N = 10              # posts on a slot before a move is proposed
NEAR_MIN = 90           # a post counts for a slot when it went live within 90 min of it
STEP_MIN = 30           # a proposed move


def day3_views(rows, platform, post_id, live_at):
    """The views of the row fetched closest to 72 h after live_at, within 60-96 h; None without one."""
    t0, best = parse(live_at), None
    for r in rows:
        if r.get("platform") != platform or r.get("post_id") != post_id or r.get("views") is None:
            continue
        h = (parse(r["fetched_at"]) - t0).total_seconds() / 3600
        if 60 <= h <= 96 and (best is None or abs(h - 72) < best[0]):
            best = (abs(h - 72), r["views"])
    return best[1] if best else None


def _mins(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"{hhmm} is not a time")
    return h * 60 + m


def _hhmm(mins):
    mins %= 24 * 60
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _post_id(st):
    return st.get("id") or st.get("post_id")


def _slot_since(q, slot):
    """When the slot got its current time (its last move), or None."""
    return max((m["at"] for m in q.get("moves") or [] if m.get("to") == slot), default=None)


def _winner(posts):
    """('earlier' | 'later' | None, median ratio before, median ratio after) for [(offset, ratio)]."""
    early = [r for off, r in posts if off < 0]
    late = [r for off, r in posts if off > 0]
    if not early or not late:
        return None, None, None
    e, l = statistics.median(early), statistics.median(late)
    return ("later" if l > e else "earlier" if e > l else None), e, l


def slot_report(data_dir=None, now=time.time, rows=None):
    """Per slot and platform: n, the median ratio (day-3 views / the median of the same posts) of posts live
    before and after the slot time, whether the better side wins in both halves (by live time), a proposed move."""
    q = load(data_dir)
    rows = statsstore.read_rows(_dir(data_dir)) if rows is None else rows
    out = []
    for slot in q["slots"]:
        since = _slot_since(q, slot)
        for p in PLATFORMS:
            posts = []
            for e in q["entries"]:
                st = e.get(p) or {}
                if st.get("state") != "live" or not st.get("live_at") or (since and st["live_at"] < since):
                    continue
                d = to_dutch(parse(st["live_at"]))
                off = d.hour * 60 + d.minute - _mins(slot)
                if abs(off) > NEAR_MIN:
                    continue
                v = day3_views(rows, p, _post_id(st), st["live_at"])
                if v is not None:
                    posts.append((st["live_at"], off, v))
            posts.sort()
            med = statistics.median([v for _, _, v in posts]) if posts else 0
            ratios = [(off, v / med if med else 0.0) for _, off, v in posts]
            better, early, late = _winner(ratios)
            half = len(ratios) // 2
            holds = bool(better) and _winner(ratios[:half])[0] == better == _winner(ratios[half:])[0]
            propose = None
            if len(posts) >= MIN_N and holds:
                propose = _hhmm(_mins(slot) + (STEP_MIN if better == "later" else -STEP_MIN))
            out.append({"slot": slot, "platform": p, "n": len(posts), "earlier": early, "later": late,
                        "holds": holds, "propose": propose})
    return out


def mark_reviewed(data_dir=None, now=time.time):
    q = load(data_dir)
    q["reviewed_at"] = iso(_ts_dt(now()))
    save(q, data_dir)


def review_due(data_dir=None, now=time.time, rows=None):
    """14+ days since the last review (or move, or the first entry) and a slot with 10+ counted posts."""
    q = load(data_dir)
    marks = [m for m in [q.get("reviewed_at")] + [m.get("at") for m in q.get("moves") or []] if m]
    if not marks:
        marks = [e["added_at"] for e in q["entries"] if e.get("added_at")]
        marks = [min(marks)] if marks else []
    if not marks or (_ts_dt(now()) - parse(max(marks))).days < REVIEW_DAYS:
        return False
    return any(r["n"] >= MIN_N for r in slot_report(data_dir, now, rows))


def apply_move(old, new, data_dir=None, now=time.time, rand=random.random, rows=None):
    """Move slot old to new: recorded in moves (with n); future entries still queued on old get a new time.
    Returns the line Claude writes into the style guide."""
    q = load(data_dir)
    if old not in q["slots"]:
        raise ValueError(f"{old} is not a slot (slots: {', '.join(q['slots'])})")
    _mins(new)   # a bad time raises here, before anything changes
    n = max((r["n"] for r in slot_report(data_dir, now, rows) if r["slot"] == old), default=0)
    t = iso(_ts_dt(now()))
    q["slots"] = sorted(new if s == old else s for s in q["slots"])
    q["moves"].append({"at": t, "from": old, "to": new, "n": n})
    q["reviewed_at"] = t
    moved = 0
    for e in q["entries"]:
        if e.get("slot") == old and _all_queued(e) and e.get("slot_at") and e["slot_at"] > t:
            day = date.fromisoformat(e["slot_day"])
            e["slot"], e["slot_at"] = new, iso(_jittered(slot_utc(day, new), q["jitter_min"], rand))
            moved += 1
    save(q, data_dir)
    side = "later" if _mins(new) > _mins(old) else "earlier"
    return (f"- {t[:10]}: posting slot {old} -> {new} (Dutch time; n={n} posts since its last move, the {side} "
            f"side won in both halves); {moved} queued video(s) moved")


def slots_cli(argv, data_dir=None):
    if argv[:1] == ["--apply"] and len(argv) == 3:
        print(apply_move(argv[1], argv[2], data_dir))
        print('Put this line in notes/playbook.md under "What the numbers say".')
        return 0
    if argv:
        print(__doc__)
        return 2
    report = slot_report(data_dir)

    def num(x):
        return "-" if x is None else f"{x:.2f}"

    for r in report:
        print(f"{r['slot']} {r['platform']:<7} n={r['n']:<3} earlier {num(r['earlier'])} later {num(r['later'])}"
              f"{'  holds' if r['holds'] else ''}")
    props = [r for r in report if r["propose"]]
    for r in props:
        print(f"PROPOSE {r['slot']} -> {r['propose']} ({r['platform']}, n={r['n']}): "
              f"python scripts/postqueue.py slots --apply {r['slot']} {r['propose']}")
    if not props:
        print(f"no move: a slot needs {MIN_N}+ posts and the same side winning in both halves")
    mark_reviewed(data_dir)
    return 0


# --- browser posting: clips a day and the morning list ---------------------------------------------------------------
BROWSER_LEAD = 1800     # a Chrome slot must be at least 30 min away to be given out
MAX_PER_DAY = 4
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _stale_due(e, today):
    """A `browser_due` part of e whose slot day (Dutch) is before `today` (a date): its day passed unposted."""
    if not any(e.get(p, {}).get("state") == "browser_due" for p in BROWSER):
        return False
    return not e.get("slot_at") or to_dutch(parse(e["slot_at"])).date() < today


def _unposted(q, today=None):
    """Entries still to schedule in Chrome: TikTok or YouTube queued (or, given `today`, a browser_due part whose
    day passed: plan_day puts it back in the queue), caption not flagged."""
    return [e for e in q["entries"]
            if not e.get("check_caption") and (any(e.get(p, {}).get("state") == "queued" for p in BROWSER)
                                               or (today is not None and _stale_due(e, today)))]


def next_stream(q, now):
    """Dutch date of the next stream start at or after now."""
    st = q["streams"]
    days = {WEEKDAYS.index(d) for d in st["days"] if d in WEEKDAYS}
    d = to_dutch(_ts_dt(now))
    for i in range(8):
        day = d.date() + timedelta(days=i)
        if day.weekday() in days and (i > 0 or d.hour * 60 + d.minute < _mins(st["at"])):
            return day
    raise RuntimeError("no stream day set")


def per_day(q, now):
    """How many clips today: spread the unposted ones over the days up to the next stream, at most MAX_PER_DAY."""
    today = to_dutch(_ts_dt(now)).date()
    stream = next_stream(q, now)
    left = (stream - today).days + 1
    n = len(_unposted(q, today))
    return {"n": min(MAX_PER_DAY, -(-n // left)), "unposted": n, "days_left": left, "stream": stream.isoformat()}


def day_why(pd):
    """The one-line reason for today's count, from per_day(): "7 unposted, 4 days to Sunday: 2 a day"."""
    stream = date.fromisoformat(pd["stream"])
    return f"{pd['unposted']} unposted, {pd['days_left']} days to {stream.strftime('%A')}: {pd['n']} a day"


def _day_slots(q, today, now, rand, count):
    """Today's next `count` slots of slot_order that are at least BROWSER_LEAD away (jittered, never at night)."""
    now_dt, out = _ts_dt(now), []
    for hhmm in q["slot_order"]:
        if len(out) == count:
            break
        base = slot_utc(today, hhmm)
        if (base - now_dt).total_seconds() < BROWSER_LEAD:
            continue
        t = max(_jittered(base, q["jitter_min"], rand), now_dt + timedelta(seconds=BROWSER_LEAD))
        if not is_night(t):
            out.append((hhmm, iso(t)))
    return out


def _day_clips(q, names):
    clips = []
    for name in names:
        e = _find(q, name)
        clips.append({"name": name, "slot": e.get("slot"), "slot_at": e.get("slot_at"),
                      "platforms": [p for p in BROWSER if e.get(p, {}).get("state") == "queued"],
                      "caption": caption_of(e, "tiktok")})
    return clips


def _left_out(q):
    return [{"name": e["name"], "reason": "caption flagged"} for e in q["entries"]
            if e.get("check_caption") and any(e.get(p, {}).get("state") == "queued" for p in BROWSER)]


def _browser_needed(q):
    if not browser_on(q):
        raise ValueError("browser posting is off: switch it on in Settings first")


def plan_day(data_dir=None, now=time.time, rand=random.random):
    """Today's list for Chrome: the N oldest unposted clips, each with the next free slot of today. The same list
    all day; a day nobody answered gives its slots back. A browser_due part whose day passed unposted goes back to
    queued (slot cleared): it is on today's list and needs today's yes."""
    q = load(data_dir)
    _browser_needed(q)
    t = now()
    today = to_dutch(_ts_dt(t)).date().isoformat()
    day = q.get("day") or {}
    if day.get("date") == today:
        return {"date": today, "n": day.get("n", len(day["names"])), "why": day.get("why", ""),
                "clips": _day_clips(q, day["names"]), "left_out": _left_out(q)}
    for e in q["entries"]:
        if _stale_due(e, date.fromisoformat(today)):
            for p in BROWSER:
                if e.get(p, {}).get("state") == "browser_due":
                    e[p] = {"state": "queued"}
            e["slot"] = e["slot_day"] = e["slot_at"] = None
    for name in day.get("names", []):   # the old list was never answered: its slots are free again
        try:
            e = _find(q, name)
        except KeyError:
            continue
        if name not in day.get("approved", []) and all(e.get(p, {}).get("state") == "queued" for p in BROWSER):
            e["slot"] = e["slot_day"] = e["slot_at"] = None
    pd = per_day(q, t)
    unposted = sorted(_unposted(q), key=lambda e: e.get("added_at") or "")
    carried = [e for n in day.get("carry", []) for e in unposted if e["name"] == n]   # the user already said yes
    pool = (carried + [e for e in unposted if e not in carried])[:max(pd["n"], len(carried))]
    slots = _day_slots(q, to_dutch(_ts_dt(t)).date(), t, rand, len(pool))
    names, left = [], _left_out(q)
    for e, slot in zip(pool, slots):
        e["slot"], e["slot_day"], e["slot_at"] = slot[0], today, slot[1]
        names.append(e["name"])
    left += [{"name": e["name"], "reason": "no slot left today"} for e in pool[len(slots):]]
    why = day_why(pd)
    q["day"] = {"date": today, "names": names, "approved": [n for n in names if n in day.get("carry", [])],
                "n": pd["n"], "why": why}
    again = [n for n in day.get("carry", []) if n not in names and n in {e["name"] for e in unposted}]
    if again:   # still no slot: it stays carried
        q["day"]["carry"] = again
    save(q, data_dir)
    return {"date": today, "n": pd["n"], "why": why, "clips": _day_clips(q, names), "left_out": left}


def day_lines(d):
    """The lines `today` prints for a plan_day result: one per clip, one per left-out clip, then why."""
    lines = [f"{c['slot']}  {c['name']}  {'+'.join(c['platforms'])}  {c['caption'][:60]}" for c in d["clips"]]
    lines += [f"left out: {x['name']} ({x['reason']})" for x in d["left_out"]]
    return lines + [d["why"]]


def today_cli(data_dir=None, now=time.time):
    try:
        d = plan_day(data_dir, now=now)
    except (ValueError, KeyError, RuntimeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    for line in day_lines(d):
        print(line)
    return 0


def _today(now):
    return to_dutch(_ts_dt(now())).date()


def _approved(q, name):
    day = q.get("day") or {}
    return name in day.get("approved", []) or name in day.get("carry", [])


def approve_day(day, names, data_dir=None, now=time.time, rand=random.random):
    """The user's yes for today's list. Only names on that day's list; a clip whose slot is less than BROWSER_LEAD
    away (or passed) moves to the next free slot of today in fill order, or is carried to tomorrow's first slot
    (q["day"]["carry"]; tomorrow's plan_day lists it first and counts it approved). -> [{"name", "slot", "slot_at"}]
    in the order of `names` (slot/slot_at None for a carried clip)."""
    q = load(data_dir)
    _browser_needed(q)
    t = now()
    today = _today(lambda: t)
    if date.fromisoformat(day) < today:
        raise ValueError(f"{day} is over")
    if day != today.isoformat():
        raise ValueError(f"{day} is not today ({today.isoformat()})")
    lst = q.get("day") or {}
    if lst.get("date") != day:
        raise ValueError(f"there is no list for {day}: run today first")
    for name in names:
        if name not in lst.get("names", []):
            raise ValueError(f"{name} is not on the list of {day}")
    names = list(dict.fromkeys(names))
    now_dt = _ts_dt(t)

    def late(e):   # a clip Chrome already took (a part no longer queued) keeps its slot: its part holds the time
        if any(e.get(p, {}).get("state") != "queued" for p in BROWSER):
            return False
        return not e.get("slot_at") or (parse(e["slot_at"]) - now_dt).total_seconds() < BROWSER_LEAD

    moving = [n for n in names if late(_find(q, n))]
    taken = {_find(q, n).get("slot") for n in lst["names"] if n not in moving and _find(q, n).get("slot")}
    free = [s for s in _day_slots(q, today, t, rand, len(q["slot_order"])) if s[0] not in taken]
    carry = list(lst.get("carry", []))
    for n in moving:
        e = _find(q, n)
        if free:
            e["slot"], e["slot_day"], e["slot_at"] = free[0][0], day, free[0][1]
            taken.add(free.pop(0)[0])
        else:
            e["slot"] = e["slot_day"] = e["slot_at"] = None
            if n not in carry:
                carry.append(n)
    approved = list(lst.get("approved", []))
    for n in names:
        if n not in moving or _find(q, n).get("slot_at"):
            if n not in approved:
                approved.append(n)
            if n in carry:
                carry.remove(n)
    lst["approved"] = approved
    lst["answered"] = True   # the dashboard refuses a second Go on this flag (a carry-seeded `approved` is no answer)
    if carry:
        lst["carry"] = carry
    else:
        lst.pop("carry", None)
    if q["browser_posting"].get("after_go", "due") != "schedule":   # the yes = published by hand at the slot
        for n in names:
            e = _find(q, n)
            if e.get("slot_at"):
                for p in BROWSER:
                    if e.get(p, {}).get("state") == "queued":
                        e[p] = {"state": "browser_due", "reason": "publish at the slot"}
    save(q, data_dir)
    return [{"name": n, "slot": _find(q, n).get("slot"), "slot_at": _find(q, n).get("slot_at")} for n in names]


OPEN = ("queued", "browser_due")   # the part states Chrome may still schedule or mark due


def _part_change(name, platform, change, data_dir, need_approval, allowed=None):
    """Set e[platform] = change(e). `allowed`: the states the part may be in (a scheduled part set due again would be
    posted twice)."""
    if platform not in BROWSER:
        raise ValueError(f"{platform} is not scheduled in Chrome (only {' and '.join(BROWSER)})")
    q = load(data_dir)
    e = _find(q, name)
    state = e.get(platform, {}).get("state")
    if allowed is not None and state not in allowed:
        raise ValueError(f"{platform} of {name} is already {state}")
    if need_approval and not _approved(q, name):
        raise ValueError(f"{name} is not approved for today")
    e[platform] = change(e)
    save(q, data_dir)
    return e


def mark_scheduled(name, platform, at, post_id=None, data_dir=None):
    """Chrome scheduled the video at `at` (UTC ISO): must be the entry's slot, give or take a minute. YouTube needs
    its id (the live check finds it by id only); an id-less TikTok keeps the first 40 caption characters it was
    scheduled with, so a later caption edit cannot break the live check's match."""
    if platform == "youtube" and not post_id:
        raise ValueError("youtube needs the video id (--id): the live check finds it by id")

    def change(e):
        if not e.get("slot_at") or abs((parse(at) - parse(e["slot_at"])).total_seconds()) > 60:
            raise ValueError(f"{at} is not the slot of {name} ({e.get('slot_at')})")
        part = {"state": "scheduled", "at": at, "id": post_id}
        if platform == "tiktok":
            part["caption40"] = _norm(caption_of(e, "tiktok"))[:40]
        return part
    return _part_change(name, platform, change, data_dir, True, allowed=OPEN)


def _youtube_id(url):
    m = re.search(r"(?:youtu\.be/|[?&]v=|/shorts/|/video/)([\w-]{6,})", str(url))
    return m.group(1) if m else None


def mark_posted(name, platform, url, post_id=None, data_dir=None, now=time.time):
    """Chrome published the video right away (the browser_due fallback): live, and linked in statsstore."""
    if platform not in BROWSER:
        raise ValueError(f"{platform} is not posted in Chrome (only {' and '.join(BROWSER)})")
    if platform == "youtube" and not post_id:
        post_id = _youtube_id(url)
    if not post_id:
        raise ValueError(f"{platform} needs the post id (--id): the live check and the stats link use it")
    q = load(data_dir)
    e = _find(q, name)
    if not _approved(q, name) and e.get(platform, {}).get("state") not in ("browser_due", "scheduled"):
        raise ValueError(f"{name} is not approved for today")
    _go_live(e, platform, url, post_id, iso(_ts_dt(now())), data_dir)
    save(q, data_dir)


def browser_failed(name, platform, reason, data_dir=None):
    """Chrome could not do it and no later try will help: failed, with one sentence."""
    return _part_change(name, platform, lambda e: {"state": "failed", "error": reason}, data_dir, False,
                        allowed=OPEN + ("scheduled",))   # a live part set failed would be retried: posted twice


def browser_due(name, platform, reason, data_dir=None):
    """Scheduling failed for a reason a later try can fix: the part is published at its slot instead."""
    return _part_change(name, platform, lambda e: {"state": "browser_due", "reason": reason}, data_dir, True,
                        allowed=OPEN)


def browser_file(name, root=None, limit=9_500_000, temp=None):
    """The file Chrome uploads: the output itself when it is at most `limit` bytes (the Chrome upload tool refuses
    10 MB), else a re-encoded copy in temp (H.264, same size and fps, audio copied), never a change to output/."""
    common.require_home("browser posting")   # home PC only
    root = Path(root) if root is not None else common.ROOT
    src = root / "output" / f"{name}.mp4"
    if not src.is_file():
        raise FileNotFoundError(f"{src} does not exist")
    return small_copy(src, limit, Path(temp) if temp is not None else common.TEMP / "browser")


SMALL_COPY_MIN_VIDEO = 30_000   # bits/s: small_copy never encodes the video below this (a longer clip ends too big)


def small_copy(src, limit=9_500_000, temp=None):
    """`src` itself when it is at most `limit` bytes, else a re-encoded copy in `temp` (default
    common.TEMP / "browser"; H.264, same size and fps, audio copied), never a change to the source."""
    import common
    src = Path(src)
    if src.stat().st_size <= limit:
        return src
    out = Path(temp) if temp is not None else common.TEMP / "browser"
    out = out / src.name
    if out.is_file() and out.stat().st_mtime_ns > src.stat().st_mtime_ns and out.stat().st_size <= limit:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    info = common.probe(src)
    audio = 0
    if info["has_audio"]:
        res = common.run([common.FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=bit_rate",
                          "-of", "csv=p=0", src], capture=True)
        audio = int(res.stdout.strip().split()[0]) if res.stdout.strip()[:1].isdigit() else 128_000
    video = max(int(limit * 8 * 0.95 / max(info["duration"], 1) - audio), SMALL_COPY_MIN_VIDEO)
    part = out.with_name(f"{src.stem}.part.mp4")   # an interrupted encode must never be reused as the cached file
    part.unlink(missing_ok=True)
    out.unlink(missing_ok=True)
    try:
        common.run([common.FFMPEG, "-y", "-v", "error", "-i", src, "-c:v", "libx264", "-b:v", str(video),
                    "-maxrate", str(video), "-bufsize", str(video * 2), "-pix_fmt", "yuv420p", "-c:a", "copy",
                    "-movflags", "+faststart", part])
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    part.replace(out)
    if out.stat().st_size > limit:
        raise RuntimeError(f"the re-encoded {src.stem} is {out.stat().st_size} bytes, over the limit of {limit}")
    return out


def main_browser(argv, data_dir=None, now=time.time):
    """The browser-posting commands. None when argv is not one of them, else the exit code."""
    cmd, args = (argv[0] if argv else None), argv[1:]
    try:
        if cmd == "approve-day" and len(args) >= 2:
            for g in approve_day(args[0], args[1:], data_dir, now=now):
                print(f"{g['slot'] or 'tomorrow'}  {g['name']}  {g['slot_at'] or 'carried to tomorrow'}")
        elif cmd == "scheduled" and len(args) in (4, 6) and args[2] == "--at" and args[4:5] in ([], ["--id"]):
            mark_scheduled(args[0], args[1], args[3], post_id=args[5] if len(args) == 6 else None, data_dir=data_dir)
            print(f"{args[0]} {args[1]}: scheduled at {args[3]}")
        elif cmd == "posted" and len(args) in (4, 6) and args[2] == "--url" and args[4:5] in ([], ["--id"]):
            mark_posted(args[0], args[1], args[3], post_id=args[5] if len(args) == 6 else None, data_dir=data_dir,
                        now=now)
            print(f"{args[0]} {args[1]}: live")
        elif cmd == "browser-failed" and len(args) == 3:
            browser_failed(*args, data_dir=data_dir)
            print(f"{args[0]} {args[1]}: failed")
        elif cmd == "browser-due" and len(args) == 3:
            browser_due(*args, data_dir=data_dir)
            print(f"{args[0]} {args[1]}: due at its slot")
        elif cmd == "browser" and args[:1] in (["on"], ["off"]) and len(args) % 2 == 1 and set(args[1::2]) <= {"--tiktok", "--youtube"}:
            opts = dict(zip(args[1::2], args[2::2]))
            print(json.dumps(set_browser(args[0] == "on", opts.get("--tiktok"), opts.get("--youtube"), data_dir,
                                         now=now)))
        elif cmd == "browser-file" and len(args) == 1:
            print(browser_file(args[0]))
        else:
            return None
    except common.NotHomePC:
        raise   # the entry point's refusal (exit 3), not an ordinary error
    except (ValueError, KeyError, FileNotFoundError, RuntimeError) as err:
        print(f"error: {err.args[0] if err.args else err}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["run"]:
        for line in run():
            print(line)
        return 0
    if argv[:1] == ["post-now"] and len(argv) in (2, 4) and (len(argv) == 2 or argv[2] == "--game"):
        for line in post_now(argv[1], game=argv[3] if len(argv) == 4 else None):
            print(line)
        e = _find(load(), argv[1])
        print(f"caption: {e['caption']}")
        return 0
    if argv == ["today"]:
        return today_cli()
    code = main_browser(argv)
    if code is not None:
        return code
    if argv[:1] == ["slots"]:
        return slots_cli(argv[1:])
    if argv[:1] == ["batch"] and len(argv) in (1, 2) and argv[1:] in ([], ["on"], ["off"], ["migrate"]):
        if argv[1:] == ["migrate"]:
            print("marked: " + (", ".join(migrate_batch()) or "none"))
            return 0
        if argv[1:] in (["on"], ["off"]):
            set_batch(argv[1] == "on")
        q = load()
        tb = q["trial_batch"]
        print(f"batch: {'on' if tb['on'] else 'off'}, next {tb['next_at']}, left {len(batch_left(q))}, "
              f"paused: {tb['paused'] or 'no'}")
        return 0
    if argv[:1] == ["trial"]:
        opts = dict(zip(argv[1::2], argv[2::2]))
        if len(argv) % 2 == 0 or not set(opts) <= {"--views", "--hours"}:
            print(__doc__)
            return 2
        print(json.dumps(set_trial(opts.get("--views"), opts.get("--hours")) if opts else trial_settings()))
        return 0
    if len(argv) == 3 and argv[0] == "test-upload" and argv[1] in PLATFORMS + ("instagram-trial",):
        print(json.dumps(test_upload(argv[1], argv[2])))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except common.NotHomePC as err:
        print(err, file=sys.stderr)
        sys.exit(3)
