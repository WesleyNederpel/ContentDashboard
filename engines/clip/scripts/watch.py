"""Watcher: prints one line per piece of work waiting for the Claude session (run it under Monitor).

    python scripts/watch.py

Every POLL s it reads the stream states, the plans and the inbox, prints the new lines and writes the heartbeat
data/claude-beat.json ({"at": <epoch>}), which the dashboard reads as "Claude active". Lines:

    STREAM_READY <vod>                 intake finished (status candidates) on this PC: verdicts wanted
    CLIPS_FETCHED <vod> <cid>[,...]    fetched clips without a plan: edit them
    INBOX_NEW <file>                   a video in inbox/ that no plan or stream uses (size + mtime same on two polls)
    ANNOUNCE_NEW <name>                a folder inbox/<name>/ that no plan or inbox review uses (same on two polls)
    FEEDBACK <vod> <cid>               new feedback on a stream clip's preview
    FEEDBACK inbox <name>              new feedback on an inbox or announcement preview
    PLAYBOOK_WEEK <date>               the weekly playbook rewrite is due (Monday, or the first day after a missed
                                       one; first poll from 08:00 Dutch time, once per date per watcher run)
    LEARN_DAY <date>                   the daily learning report is due (first poll from 08:00 Dutch time, once per
                                       date per watcher run; printed after PLAYBOOK_WEEK, before POST_DAY)
    POST_DAY <date>                    browser posting is on and today's list is not approved yet (first poll from
                                       08:00 Dutch time, once per day per watcher run);
                                       not printed while the Discord bot reports `connected` (it asks there), nor
                                       until a bot in use has been down for 120 s (a reconnect blip is not down)
    POST_DUE <name> <platform>[,...]   a browser fallback post is due: publish it in Chrome now (each name at most
                                       once per 30 min)

What it reported lives in memory only: a restart reports all waiting work again.
"""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import inboxreview
import jobs
import playbook
import postqueue
import statsstore
import streams
import common
from common import INBOX, ROOT, TEMP, VIDEO_EXTS

DISCORD_STATUS = TEMP / "discord-status.json"    # written by the Discord bot (state + epoch of its last beat)
DISCORD_FRESH = 120                              # seconds: an older status no longer counts as connected


def discord_connected(now, path=None):
    """True while the Discord bot says `connected` and its last beat is under 120 s old. Anything unreadable: False."""
    try:
        s = json.loads(Path(path or DISCORD_STATUS).read_text(encoding="utf-8"))
        return s.get("state") == "connected" and 0 <= now - float(s.get("at")) < DISCORD_FRESH
    except Exception:   # noqa: BLE001 - no file, broken file, odd values: not connected
        return False


DISCORD_UNUSED = ("off", "not installed")       # states (or no status file) that mean nobody asks in Discord


def discord_unused(path=None):
    """True when Discord is not in use here (no status file, switched off, library missing): POST_DAY at once."""
    try:
        return json.loads(Path(path or DISCORD_STATUS).read_text(encoding="utf-8")).get("state") in DISCORD_UNUSED
    except FileNotFoundError:
        return True
    except Exception:   # noqa: BLE001 - a broken file: the bot exists, treat it as down (the grace period applies)
        return False

POLL = 5                                        # s between two polls
LEARN_FROM = 8 * 60                              # Dutch minutes after midnight: PLAYBOOK_WEEK / LEARN_DAY not earlier
POST_DAY_FROM = 8 * 60                           # Dutch minutes after midnight: POST_DAY is not printed earlier
POST_DUE_EVERY = 30 * 60                         # s between two POST_DUE lines for the same name
BEAT = ROOT / "data" / "claude-beat.json"        # the heartbeat the dashboard reads (Claude active < 30 s)
REVIEW_DIR = inboxreview.DIR
ANNOUNCE_KEYS = ("voice", "cutaways", "logos", "tail")
# a file still in the cloud (OneDrive Files On-Demand) reports its full size before it is downloaded
CLOUD_ATTRS = 0x1000 | 0x40000 | 0x400000      # FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS


def _read_json(path):
    """The file as a dict; {} when it is missing, unreadable or not a JSON object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _plans(plans):
    """Every plan in the plans dir (Claude's moments-<vod>.json verdict lists are not plans)."""
    try:
        files = sorted(Path(plans).glob("*.json"))
    except OSError:
        return []
    return [p for p in (_read_json(f) for f in files if not f.name.startswith("moments-")) if p]


def _review(review_dir):
    """The inbox-review entries the dashboard keeps (one file each; broken ones skipped)."""
    return inboxreview.load(review_dir)


def _rel(path, inbox):
    """A plan or state path as 'inbox/...' parts (lowercase), relative to the folder that holds inbox/."""
    if not isinstance(path, str) or not path.strip():
        return ()
    p = Path(path.replace("\\", "/"))
    if p.is_absolute():
        try:
            p = p.relative_to(Path(inbox).parent)
        except ValueError:
            return ()
    return tuple(part.lower() for part in p.parts if part not in ("", "."))


def _items(plan, key):
    value = plan.get(key)
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _segment_srcs(plan):
    return [s.get("src") for s in _items(plan, "segments")]


def _announce_paths(plan):
    """The src/file of an announcement plan's voice, cutaways, logos and tail."""
    return [item.get(k) for key in ANNOUNCE_KEYS for item in _items(plan, key) for k in ("src", "file")]


def _states(streams_dir):
    try:
        return streams.all_streams(Path(streams_dir))
    except OSError:
        return []


def _clips(state):
    clips = state.get("clips")
    return {cid: c for cid, c in clips.items() if isinstance(c, dict)} if isinstance(clips, dict) else {}


def new_inbox_files(inbox, plans, streams_dir, _states_list=None, review=None):
    """Top-level video files in inbox/ that no plan names as a segment src, no inbox-review entry lists in its
    files (the plan may be on the other PC: plans dirs do not sync) and no stream lists as a clip's inbox."""
    inbox = Path(inbox)
    used = {_rel(src, inbox) for plan in _plans(plans) for src in _segment_srcs(plan)}
    entries = review if isinstance(review, dict) else {}
    used |= {_rel(f, inbox) for e in entries.values() if isinstance(e, dict)
             for f in (e.get("files") if isinstance(e.get("files"), list) else [])}
    states = _states(streams_dir) if _states_list is None else _states_list
    used |= {_rel(c.get("inbox"), inbox) for s in states for c in _clips(s).values()}
    # fetch.py moves a clip in (and labels it) before it writes clips[cid]["inbox"]: its name says whose it is
    used |= {("inbox", f"{s.get('date')}-{s.get('vod')}-{c.get('id')}.mp4".lower()) for s in states
             for c in s.get("candidates") or [] if isinstance(c, dict) and c.get("id")}
    try:
        files = sorted(f for f in inbox.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS)
    except OSError:
        return []
    return [f.name for f in files if ("inbox", f.name.lower()) not in used]


def new_announce_folders(inbox, plans, review):
    """Top-level folders of inbox/ holding a file (any depth) that no plan uses and no inbox-review entry names."""
    inbox = Path(inbox)
    used = {parts[1] for plan in _plans(plans) for parts in map(lambda p: _rel(p, inbox), _announce_paths(plan))
            if len(parts) > 2 and parts[0] == "inbox"}
    entries = review if isinstance(review, dict) else {}
    used |= {parts[1] for e in entries.values() if isinstance(e, dict)
             for parts in [_rel(e.get("folder"), inbox)] if len(parts) == 2 and parts[0] == "inbox"}
    try:
        folders = sorted(d for d in inbox.iterdir() if d.is_dir())
    except OSError:
        return []
    return [d.name for d in folders if d.name.lower() not in used and _has_file(d)]


def _has_file(folder):
    try:
        return any(f.is_file() for f in Path(folder).rglob("*"))
    except OSError:
        return False


def _offline(st):
    """True for a file whose content is still in the cloud (its size says nothing about the copy being done)."""
    return bool(getattr(st, "st_file_attributes", 0) & CLOUD_ATTRS)


def _folder_size(folder):
    """(file count, total bytes, newest mtime) of every file under the folder, any depth; None while a file in
    it is still in the cloud."""
    count = total = newest = 0
    try:
        for f in Path(folder).rglob("*"):
            if f.is_file():
                st = f.stat()
                if _offline(st):
                    return None
                count, total, newest = count + 1, total + st.st_size, max(newest, st.st_mtime_ns)
    except OSError:
        return None
    return count, total, newest


def _file_size(path):
    """(size, mtime) of a file that has content; None for an empty or cloud-only file (nothing to report yet)."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return None if st.st_size == 0 or _offline(st) else (st.st_size, st.st_mtime_ns)


class Watcher:
    """One poll() per POLL s; remembers what it reported (memory only) and the sizes seen on the last poll."""

    def __init__(self, inbox=INBOX, plans=None, streams_dir=None, review_dir=REVIEW_DIR, beat=BEAT,
                 data_dir=None):
        self.inbox, self.plans = Path(inbox), Path(plans or jobs.plans_dir())
        self.streams_dir, self.review_dir, self.beat = Path(streams_dir or streams.DIR), Path(review_dir), Path(beat)
        self.data_dir = Path(data_dir) if data_dir is not None else Path(statsstore.DATA)   # the posting queue's folder
        self.ready, self.fetched, self.inbox_new, self.announced = set(), set(), set(), set()
        self.feedback = {}                # (vod, cid) or ("inbox", name) -> feedback count last reported
        self.sizes, self.folders = {}, {}  # what the last poll saw, for the stable-size check
        self.learning = set()             # ("week" | "daily", date) printed in this run
        self.post_day, self.post_due = set(), {}   # dates POST_DAY was printed; name -> epoch of its last POST_DUE
        self.discord_down = None                   # epoch the bot was first seen down (in use, not connected)

    def poll(self, now=None):
        """Write the heartbeat and return the new lines."""
        now = time.time() if now is None else now
        self._beat(now)
        states, review = _states(self.streams_dir), _review(self.review_dir)
        lines = self._streams(states) + self._inbox(states, review) + self._announce(review)
        return lines + self._inbox_feedback(review) + self._learning(now) + self._posting(now)

    def _beat(self, now):
        try:
            statsstore._write_atomic(self.beat, json.dumps({"at": now}))
        except OSError:
            pass

    def _streams(self, states):
        lines, here = [], streams.this_pc()
        for s in sorted(states, key=lambda s: str(s.get("vod"))):
            vod = str(s.get("vod"))
            processor = str(s.get("processor") or "").strip().upper()
            if s.get("status") == "candidates" and (not processor or processor == here) and vod not in self.ready:
                self.ready.add(vod)
                lines.append(f"STREAM_READY {vod}")
            clips = _clips(s)
            new = sorted(cid for cid, c in clips.items()
                         if c.get("state") == "fetched" and not c.get("plan") and (vod, cid) not in self.fetched)
            if new:
                self.fetched.update((vod, cid) for cid in new)
                lines.append(f"CLIPS_FETCHED {vod} {','.join(new)}")
            for cid, c in sorted(clips.items()):
                if c.get("state") == "feedback" and self._more_feedback((vod, cid), c):
                    lines.append(f"FEEDBACK {vod} {cid}")
        return lines

    def _more_feedback(self, key, entry):
        count = len(entry.get("feedback") or []) if isinstance(entry.get("feedback"), list) else 0
        if count <= self.feedback.get(key, 0):
            return False
        self.feedback[key] = count
        return True

    def _inbox(self, states, review=None):
        lines, sizes = [], {}
        for name in new_inbox_files(self.inbox, self.plans, self.streams_dir, _states_list=states, review=review):
            size = _file_size(self.inbox / name)
            if size is None:
                continue
            sizes[name] = size
            if name not in self.inbox_new and self.sizes.get(name) == size:
                self.inbox_new.add(name)
                lines.append(f"INBOX_NEW {name}")
        self.sizes = sizes
        return lines

    def _announce(self, review):
        lines, seen = [], {}
        for name in new_announce_folders(self.inbox, self.plans, review):
            sig = _folder_size(self.inbox / name)
            if sig is None:
                continue
            seen[name] = sig
            if name not in self.announced and self.folders.get(name) == sig:
                self.announced.add(name)
                lines.append(f"ANNOUNCE_NEW {name}")
        self.folders = seen
        return lines

    def _learning(self, now):
        """PLAYBOOK_WEEK then LEARN_DAY, from 08:00 Dutch time, until `learning.py done` records them in
        data/learning/state.json; each at most once per date per watcher run. A week is due when the last weekly
        run is before this week's Monday (a missed Monday runs on the first day after)."""
        dutch = postqueue.to_dutch(datetime.fromtimestamp(now, timezone.utc))
        if dutch.hour * 60 + dutch.minute < LEARN_FROM:
            return []
        today = dutch.date()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        today = today.isoformat()
        try:
            st = playbook.state(self.data_dir)
        except Exception:   # noqa: BLE001 - a broken state file must not stop the other checks
            return []
        week, daily = st.get("week"), st.get("daily")
        lines = []
        if (not isinstance(week, str) or week < monday) and ("week", today) not in self.learning:
            self.learning.add(("week", today))
            lines.append(f"PLAYBOOK_WEEK {today}")
        if daily != today and ("daily", today) not in self.learning:
            self.learning.add(("daily", today))
            lines.append(f"LEARN_DAY {today}")
        return lines

    def _posting(self, now):
        """POST_DAY (once per day, from 08:00 Dutch time, while the day list is unanswered) and POST_DUE (a browser
        fallback post is due; per name at most every 30 min). The queue is read fresh; a broken one prints nothing.
        The two are checked apart: a POST_DAY error never silences POST_DUE."""
        try:
            lines = self._post_day(postqueue.load(self.data_dir), now)
        except Exception:   # noqa: BLE001 - a broken queue file must not stop the other checks
            lines = []
        try:
            due = {}
            for name, platform in postqueue.browser_due_now(self.data_dir, lambda: now):
                due.setdefault(name, []).append(platform)
        except Exception:   # noqa: BLE001 - a broken queue file must not stop the other checks
            return lines
        for name, platforms in due.items():
            if now - self.post_due.get(name, -POST_DUE_EVERY) >= POST_DUE_EVERY:
                self.post_due[name] = now
                order = sorted(platforms, key=postqueue.BROWSER.index)
                lines.append(f"POST_DUE {name} {','.join(order)}")
        return lines

    def _post_day(self, q, now):
        dutch = postqueue.to_dutch(datetime.fromtimestamp(now, timezone.utc))
        today = dutch.date().isoformat()
        day = q.get("day") or {}
        answered = day.get("date") == today and bool(day.get("approved"))
        if (dutch.hour * 60 + dutch.minute < POST_DAY_FROM or today in self.post_day or answered
                or not postqueue.browser_on(q) or postqueue.per_day(q, now)["unposted"] <= 0):
            return []
        if discord_connected(now):   # Discord asks the morning list itself: one ask only
            self.discord_down = None
            return []
        if not discord_unused():     # the bot is in use but down: a reconnect blip lasts seconds, so wait it out
            self.discord_down = now if self.discord_down is None else self.discord_down
            if now - self.discord_down < DISCORD_FRESH:
                return []
        self.post_day.add(today)
        return [f"POST_DAY {today}"]

    def _inbox_feedback(self, review):
        return [f"FEEDBACK inbox {name}" for name, e in sorted(review.items())
                if isinstance(e, dict) and e.get("state") == "feedback" and self._more_feedback(("inbox", name), e)]


def main():
    common.require_home("watch")   # home PC only
    watcher = Watcher()
    while True:
        try:
            for line in watcher.poll():
                print(line, flush=True)
        except Exception as e:   # noqa: BLE001 - the watcher must outlive one bad poll
            print(f"watch: {e}", file=sys.stderr, flush=True)
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except common.NotHomePC as err:
        print(err, file=sys.stderr)
        sys.exit(3)
