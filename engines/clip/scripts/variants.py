"""A/B variants: compare two edit plans of one clip (A = <name>.json, B = <name>.b.json) and check the pair.
Design: notes/ab-variants-design.md."""
import json

CATEGORIES = ("hook", "cuts", "zooms")
IGNORED = ("variant", "variant_note")
CUT_KEYS = ("src", "start", "end", "tease", "snap")
TWIN_KEYS = ("src", "start", "end")
FILE_LISTS = ("sfx", "overlays")
TEXT_LISTS = ("chat",)   # chat pop-ups: like overlays, the text counts and the time does not


def base_name(plan_file):
    """'x.b.json' -> 'x', 'x.json' -> 'x'."""
    name = str(plan_file)
    if name.endswith(".json"):
        name = name[:-5]
    if name.endswith(".b"):
        name = name[:-2]
    return name


def _is_hook(key):
    return key == "hook" or key.startswith("hook_")


def _segments(plan):
    segs = plan.get("segments") if isinstance(plan, dict) else None
    return [s for s in segs or [] if isinstance(s, dict)]


def _files(items, field="file"):
    return sorted(str(i.get(field)) if isinstance(i, dict) else str(i) for i in items or [])


def _same(x, y):
    return json.dumps(x, sort_keys=True, default=str) == json.dumps(y, sort_keys=True, default=str)


def _twin_key(seg):
    return tuple(json.dumps(seg.get(k), default=str) for k in TWIN_KEYS)


def differs(a, b):
    """{"differs": the categories (CATEGORIES order) in which A and B differ, "also": sorted other keys that differ}."""
    a, b = a or {}, b or {}
    sa, sb = _segments(a), _segments(b)
    found = set()
    if any(not _same(a.get(k), b.get(k)) for k in set(a) | set(b) if _is_hook(k)):
        found.add("hook")
    if len(sa) != len(sb) or any(
            not _same([x.get(k) for k in CUT_KEYS], [y.get(k) for k in CUT_KEYS]) for x, y in zip(sa, sb)):
        found.add("cuts")
    if not _same([s.get("zoom") or [] for s in sa], [s.get("zoom") or [] for s in sb]):
        found.add("zooms")
    also = set()
    for k in set(a) | set(b):
        if _is_hook(k) or k in IGNORED or k == "segments":
            continue
        if k in FILE_LISTS:
            if _files(a.get(k)) != _files(b.get(k)):
                also.add(k)
        elif k in TEXT_LISTS:
            if _files(a.get(k), "text") != _files(b.get(k), "text"):
                also.add(k)
        elif not _same(a.get(k), b.get(k)):
            also.add(k)
    # other segment keys: only between segments with the same src/start/end
    pool = list(sb)
    for x in sa:
        twin = next((y for y in pool if _twin_key(y) == _twin_key(x)), None)
        if twin is None:
            continue
        pool.remove(twin)
        skip = set(CUT_KEYS) | {"zoom"}
        for k in set(x) | set(twin):
            if k not in skip and not _same(x.get(k), twin.get(k)):
                also.add(k)
    return {"differs": [c for c in CATEGORIES if c in found], "also": sorted(also)}


def summary(plan):
    """{"hook", "length" (seconds), "zooms" (count), "note"} of one plan, for the Review card."""
    segs = _segments(plan)
    length = sum(float(s.get("end") or 0) - float(s.get("start") or 0) for s in segs)
    zooms = sum(len(s.get("zoom") or []) for s in segs)
    return {"hook": str(plan.get("hook") or ""), "length": length, "zooms": zooms,
            "note": str(plan.get("variant_note") or "")}


def check_pair(a, b, trial_games):
    """Problems that make (a, b) not a valid A/B pair; an empty list when it is fine."""
    problems = []
    for p in (a, b):
        if p.get("type") in ("announcement", "long"):
            problems.append(f"a {p.get('type')} plan gets no A/B pair")
            break
    games = {str(g).strip().lower() for g in trial_games or []}
    for p in (a, b):
        post = p.get("post")
        game = str(post.get("game") or "").strip().lower() if isinstance(post, dict) else ""
        if game and game in games:
            problems.append(f"game {post.get('game')!r} is a Trial Reel game: no A/B pair")
            break
    for key in ("name", "stream", "candidate"):
        if a.get(key) != b.get(key):
            problems.append(f"A and B have a different {key} ({a.get(key)!r} vs {b.get(key)!r})")
    if a.get("variant") != "a" or b.get("variant") != "b":
        problems.append(f'A needs "variant": "a" and B "variant": "b" (got {a.get("variant")!r}, {b.get("variant")!r})')
    if not problems and not differs(a, b)["differs"]:
        problems.append("A and B do not differ in hook, cuts or zooms: nothing to compare")
    return problems
