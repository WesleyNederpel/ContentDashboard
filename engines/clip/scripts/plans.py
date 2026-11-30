"""Hand an edit plan to the running dashboard (the Claude app keeps new files under %LOCALAPPDATA% to itself).

    python scripts/plans.py put "<plan.json>" [--dry] [--preview]
    python scripts/plans.py put "<A.json>" --pair "<A.b.json>" [--preview]

--pair hands over two complete plans of one clip (A and B, notes/ab-variants-design.md): both are checked first,
put, dry-run, and with --preview previewed (A, then B).
The dashboard process writes the plan into the real temp plans folder, so it shows up in the Plans list;
--dry also runs the dry-run through the dashboard, which unlocks Render for that plan version;
--preview dry-runs and, when that succeeds, starts the preview render as a dashboard job (it does not wait).
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import dashboard
import jobs
import postqueue
import statsstore
import variants


class PlansError(Exception):
    pass


def _http(method, url, body=None, headers=None):
    """(status, parsed JSON answer); 4xx/5xx answers come back as values, an unreachable server raises."""
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except OSError as e:
        raise PlansError(f"could not reach the dashboard: {e}")
    try:
        return status, json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        return status, {}


def _post(http, port, path, payload):
    headers = {"Host": f"localhost:{port}", "X-ClipEditor": "1", "Content-Type": "application/json"}
    return http("POST", f"http://127.0.0.1:{port}{path}", json.dumps(payload).encode("utf-8"), headers)


def put(path, port=dashboard.PORT, http=_http):
    path = Path(path)
    name = path.name
    if not jobs.PLAN_NAME.match(name) or ".." in name:
        raise PlansError(f"bad plan name {name!r}: use letters, digits, spaces, . _ - and end in .json")
    text = path.read_text(encoding="utf-8")
    if not dashboard.is_running(port):
        raise PlansError("The dashboard is not running, so the plan only exists for this session (the Claude app "
                         "keeps new files under %LOCALAPPDATA% to itself). Start it (Start menu → ClipEditor) "
                         "and run put again.")
    status, answer = _post(http, port, "/api/plans/" + urllib.parse.quote(name), {"text": text})
    if status >= 400:
        raise PlansError(answer.get("error") or f"the dashboard answered {status}")
    return name


def dry(name, port=dashboard.PORT, http=_http, poll=1.0, timeout=900):
    status, answer = _post(http, port, "/api/jobs", {"kind": "dry", "plan": name})
    if status >= 400:
        raise PlansError(answer.get("error") or f"the dashboard answered {status}")
    end = time.time() + timeout
    while True:
        status, job = http("GET", f"http://127.0.0.1:{port}/api/jobs/{answer['id']}", None,
                           {"Host": f"localhost:{port}"})
        if status >= 400:
            raise PlansError(job.get("error") or f"the dashboard answered {status}")
        if job.get("state") in ("done", "failed"):
            for line in job.get("lines", []):
                print(line)
            return job.get("code") if job.get("code") is not None else 1
        if time.time() > end:
            raise PlansError("the dry-run did not finish in time")
        time.sleep(poll)


def preview(name, port=dashboard.PORT, http=_http, pair=False):
    """Submit the dashboard's preview job for a plan that was just dry-run; returns the job id. pair=True (only from
    handoff_pair) says "pair": true: the dashboard starts a new A/B round for an A only with that flag."""
    payload = {"kind": "preview", "plan": name}
    if pair:
        payload["pair"] = True
    status, answer = _post(http, port, "/api/jobs", payload)
    if status >= 400:
        raise PlansError(answer.get("error") or f"the dashboard answered {status}")
    return answer["id"]


def handoff(path, want_dry, want_preview, port=dashboard.PORT, http=_http, poll=1.0):
    """put, then --dry, then --preview (only after a dry-run that exited 0); the exit code."""
    name = put(path, port, http)
    print(f"saved {name} in the dashboard")
    if want_dry or want_preview:
        if dry(name, port, http, poll) != 0:
            return 1
    if want_preview:
        job = preview(name, port, http)
        print(f"preview job {job} started: the preview shows in Review when it is done")
    return 0


def handoff_pair(path_a, path_b, want_preview, port=dashboard.PORT, http=_http, poll=1.0, trial_games=None):
    """Hand over an A/B pair: checks first (nothing is sent when one fails), put both, dry both, preview A then B."""
    path_a, path_b = Path(path_a), Path(path_b)
    problems = []
    if path_a.name.endswith(".b.json"):
        problems.append(f"A must not end in .b.json ({path_a.name}): the pair is put as A --pair B")
    elif not path_b.name.endswith(".b.json") or variants.base_name(path_b.name) != variants.base_name(path_a.name):
        problems.append(f"B must be named {variants.base_name(path_a.name)}.b.json (got {path_b.name})")
    plan_a = plan_b = None
    if not problems:
        try:
            plan_a = json.loads(path_a.read_text(encoding="utf-8"))
            plan_b = json.loads(path_b.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            problems.append(f"cannot read the plans: {e}")
        else:
            if not isinstance(plan_a, dict) or not isinstance(plan_b, dict):
                problems.append("both plans must be JSON objects")
    if not problems:
        if trial_games is None:
            try:
                trial_games = postqueue.trial_settings(statsstore.DATA)["games"]
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise PlansError(f"could not read the posting queue's Trial Reel games (data/queue.json, maybe "
                                 f"still syncing): {e}; try again in a minute.")
        problems = variants.check_pair(plan_a, plan_b, trial_games)
    if problems:
        for line in problems:
            print(line, file=sys.stderr)
        return 1
    diff = variants.differs(plan_a, plan_b)
    name_a, name_b = put(path_a, port, http), put(path_b, port, http)
    print(f"saved {name_a} and {name_b} in the dashboard")
    print("VARIANT differs: " + ", ".join(diff["differs"]))
    if diff["also"]:
        print("WARNING: variant: also differs: " + ", ".join(diff["also"]))
    for name in (name_a, name_b):
        if dry(name, port, http, poll) != 0:
            return 1
    if want_preview:
        for name in (name_a, name_b):
            job = preview(name, port, http, pair=True)
            print(f"preview job {job} started for {name}: the preview shows in Review when it is done")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("put", help="send a plan to the dashboard")
    p.add_argument("plan")
    p.add_argument("--dry", action="store_true", help="then dry-run it through the dashboard")
    p.add_argument("--preview", action="store_true", help="dry-run, then render a preview (dashboard job)")
    p.add_argument("--pair", metavar="B", help="the plan is A; this is B (<name>.b.json): hand over both as an A/B pair")
    args = ap.parse_args()
    try:
        if args.pair:
            sys.exit(handoff_pair(args.plan, args.pair, args.preview))
        sys.exit(handoff(args.plan, args.dry, args.preview))
    except PlansError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
