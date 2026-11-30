"""plans.py put: hand a plan to the running dashboard, which writes it into the real plans folder."""
import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
import plans  # noqa: E402

PLAN = {"name": "t", "segments": [{"src": "sfx/pop.mp3", "start": 0, "end": 1}]}


class Fake:
    """A scripted http seam: answers in order, remembers the calls."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, body=None, headers=None):
        self.calls.append((method, url, body, headers))
        return self.answers.pop(0)


class Plans(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.running = lambda port: True
        real = plans.dashboard.is_running
        plans.dashboard.is_running = lambda port=0: self.running(port)
        self.addCleanup(setattr, plans.dashboard, "is_running", real)

    def plan_file(self, name="my plan.json", text=None):
        p = self.dir / name
        p.write_text(text if text is not None else json.dumps(PLAN), encoding="utf-8")
        return p

    def test_put_posts_with_guard_headers(self):
        http = Fake((200, {"ok": True, "can_render": False}))
        p = self.plan_file("my plan.json")
        self.assertEqual(plans.put(p, port=4321, http=http), "my plan.json")
        method, url, body, headers = http.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "http://127.0.0.1:4321/api/plans/" + quote("my plan.json"))
        self.assertIn("my%20plan.json", url)
        self.assertEqual(json.loads(body), {"text": p.read_text(encoding="utf-8")})
        self.assertEqual(headers["Host"], "localhost:4321")
        self.assertEqual(headers["X-ClipEditor"], "1")
        self.assertEqual(headers["Content-Type"], "application/json")

    def test_put_dashboard_not_running_says_so(self):
        self.running = lambda port: False
        http = Fake()
        with self.assertRaises(plans.PlansError) as cm:
            plans.put(self.plan_file(), http=http)
        self.assertIn("The dashboard is not running", str(cm.exception))
        self.assertIn("Start it (Start menu", str(cm.exception))
        self.assertEqual(http.calls, [])

    def test_put_reports_server_error(self):
        http = Fake((400, {"error": "'segments' is missing or empty"}))
        with self.assertRaises(plans.PlansError) as cm:
            plans.put(self.plan_file(), http=http)
        self.assertEqual(str(cm.exception), "'segments' is missing or empty")

    def test_put_bad_name_refused_before_posting(self):
        http = Fake()
        with self.assertRaises(plans.PlansError) as cm:
            plans.put(self.plan_file("plan.txt"), http=http)
        self.assertIn("plan.txt", str(cm.exception))
        self.assertEqual(http.calls, [])

    def test_dry_prints_lines_and_returns_code(self):
        http = Fake((200, {"id": 7}),
                    (200, {"state": "running", "code": None, "lines": ["a"]}),
                    (200, {"state": "done", "code": 0, "lines": ["CUT 0-1", "HOOK x"]}))
        out = io.StringIO()
        with redirect_stdout(out):
            code = plans.dry("my plan.json", port=4321, http=http, poll=0)
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().splitlines(), ["CUT 0-1", "HOOK x"])
        self.assertEqual(http.calls[0][1], "http://127.0.0.1:4321/api/jobs")
        self.assertEqual(json.loads(http.calls[0][2]), {"kind": "dry", "plan": "my plan.json"})
        self.assertEqual(http.calls[1][1], "http://127.0.0.1:4321/api/jobs/7")

    def test_dry_failed_returns_code(self):
        http = Fake((200, {"id": 1}), (200, {"state": "failed", "code": 2, "lines": ["boom"]}))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(plans.dry("x.json", http=http, poll=0), 2)

    def test_put_preview_only_after_good_dry(self):
        good = Fake((200, {"ok": True}), (200, {"id": 7}), (200, {"state": "done", "code": 0, "lines": ["CUT"]}),
                    (200, {"id": 8}))
        out = io.StringIO()
        with redirect_stdout(out):
            code = plans.handoff(self.plan_file("p.json"), True, True, port=4321, http=good, poll=0)
        self.assertEqual(code, 0)
        method, url, body, _ = good.calls[-1]
        self.assertEqual((method, url), ("POST", "http://127.0.0.1:4321/api/jobs"))
        self.assertEqual(json.loads(body), {"kind": "preview", "plan": "p.json"})
        self.assertIn("8", out.getvalue().splitlines()[-1])
        self.assertIn("Review", out.getvalue().splitlines()[-1])
        self.assertNotIn("Streams tab", out.getvalue())
        bad = Fake((200, {"ok": True}), (200, {"id": 7}), (200, {"state": "failed", "code": 2, "lines": ["boom"]}))
        with redirect_stdout(io.StringIO()):
            code = plans.handoff(self.plan_file("p.json"), True, True, port=4321, http=bad, poll=0)
        self.assertEqual(code, 1)
        self.assertEqual(len(bad.calls), 3)   # put, dry submit, dry poll: no preview job
        self.assertNotIn("preview", [json.loads(c[2] or b"{}").get("kind") for c in bad.calls])

    def test_put_preview_prints_the_servers_error_and_exits_nonzero(self):
        """Review I1: a 404 on the preview submit is not 'the preview shows in the Streams tab'."""
        bad = Fake((200, {"ok": True}), (200, {"id": 7}), (200, {"state": "done", "code": 0, "lines": []}),
                   (404, {"error": "no clip c9 in stream 123"}))
        out, err = io.StringIO(), io.StringIO()
        real = plans.handoff
        # main() calls handoff with the real http; give it the fake one
        with redirect_stdout(out), redirect_stderr(err), \
                mock.patch.object(plans, "handoff", lambda *a: real(*a, port=4321, http=bad, poll=0)), \
                mock.patch.object(sys, "argv", ["plans.py", "put", str(self.plan_file("p.json")), "--preview"]):
            with self.assertRaises(SystemExit) as cm:
                plans.main()
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("no clip c9 in stream 123", err.getvalue())
        self.assertNotIn("Streams tab", out.getvalue())

    def test_preview_refused_by_the_dashboard_raises(self):
        http = Fake((409, {"error": "dry-run this version of the plan first"}))
        with self.assertRaises(plans.PlansError) as cm:
            plans.preview("p.json", port=4321, http=http)
        self.assertIn("dry-run this version", str(cm.exception))

    def test_put_end_to_end(self):
        """A real dashboard on a free port with a temp plans folder: the file lands there, nowhere else."""
        app = dashboard.App(port=0)
        real = self.dir / "real"
        real.mkdir()
        app.plans_dir = real
        httpd = dashboard.make_server(port=0, app=app)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        p = self.plan_file("e2e plan.json")
        self.assertEqual(plans.put(p, port=httpd.server_port), "e2e plan.json")
        self.assertEqual(json.loads((real / "e2e plan.json").read_text(encoding="utf-8")), PLAN)
        with self.assertRaises(plans.PlansError):
            plans.put(self.plan_file("bad.json", "{oops"), port=httpd.server_port)
        self.assertFalse((real / "bad.json").exists())


SEG = {"src": "inbox/c.mp4", "start": 0, "end": 5}


def pair_plans(hook_b="Wat nu", game="Marvel Rivals", **b_extra):
    a = {"name": "x", "stream": "1", "candidate": "c1", "variant": "a", "hook": "Kijk dit",
         "post": {"game": game}, "segments": [dict(SEG)]}
    b = json.loads(json.dumps(a))
    b["variant"], b["hook"] = "b", hook_b
    b.update(b_extra)
    return a, b


class PairFake:
    """http seam for a pair: records the POSTs (path, kind/plan) and answers by URL."""

    def __init__(self, dry_codes=None):
        self.posts, self.jobs, self.dry_codes = [], {}, dict(dry_codes or {})
        self.bodies = []

    def __call__(self, method, url, body=None, headers=None):
        path = url.split("127.0.0.1:4321", 1)[1]
        if method == "GET":
            return 200, self.jobs[int(path.rsplit("/", 1)[1])]
        data = json.loads(body)
        self.bodies.append(data)
        self.posts.append((path, data.get("kind"), data.get("plan")))
        if path.startswith("/api/plans/"):
            return 200, {"ok": True}
        jid = len(self.posts)
        if data["kind"] == "dry":
            code = self.dry_codes.get(data["plan"], 0)
            self.jobs[jid] = {"state": "done" if code == 0 else "failed", "code": code,
                              "lines": ["CUT " + data["plan"]]}
        return 200, {"id": jid}


class Pair(Plans):
    def write_pair(self, a_name="x.json", b_name="x.b.json", **kw):
        a, b = pair_plans(**kw)
        return (self.plan_file(a_name, json.dumps(a)), self.plan_file(b_name, json.dumps(b)))

    def run_pair(self, a, b, http, preview=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = plans.handoff_pair(a, b, preview, port=4321, http=http, poll=0, trial_games=["GTA 6"])
        return code, out.getvalue(), err.getvalue()

    def test_pair_refused_before_anything_is_sent(self):
        a, b = self.write_pair(game="GTA 6")
        http = PairFake()
        code, _, err = self.run_pair(a, b, http)
        self.assertEqual(code, 1)
        self.assertIn("Trial Reel game", err)
        self.assertEqual(http.posts, [])

    def test_pair_puts_both_dries_both_then_previews_a_then_b(self):
        a, b = self.write_pair()
        http = PairFake()
        code, out, _ = self.run_pair(a, b, http)
        self.assertEqual(code, 0)
        self.assertEqual(http.posts, [
            ("/api/plans/x.json", None, None), ("/api/plans/x.b.json", None, None),
            ("/api/jobs", "dry", "x.json"), ("/api/jobs", "dry", "x.b.json"),
            ("/api/jobs", "preview", "x.json"), ("/api/jobs", "preview", "x.b.json")])
        lines = out.splitlines()
        self.assertLess(lines.index("VARIANT differs: hook"), lines.index("CUT x.json"))
        self.assertFalse([l for l in lines if l.startswith("WARNING")])

    def test_pair_previews_carry_the_pair_flag(self):
        """Finding 4: A and B's preview requests say "pair": true (the dashboard starts a round only then)."""
        a, b = self.write_pair()
        http = PairFake()
        self.assertEqual(self.run_pair(a, b, http)[0], 0)
        previews = [d for d in http.bodies if d.get("kind") == "preview"]
        self.assertEqual([(d["plan"], d.get("pair")) for d in previews], [("x.json", True), ("x.b.json", True)])
        self.assertFalse([d for d in http.bodies if d.get("kind") == "dry" and "pair" in d])

    def test_single_preview_has_no_pair_flag(self):
        http = Fake((200, {"id": 8}))
        plans.preview("p.json", port=4321, http=http)
        self.assertEqual(json.loads(http.calls[0][2]), {"kind": "preview", "plan": "p.json"})

    def test_pair_half_synced_queue_is_one_sentence(self):
        """Finding 6: trial_settings raising (a half-synced queue.json) is a PlansError, exit 1, no traceback."""
        a, b = self.write_pair()
        http = PairFake()
        with mock.patch.object(plans.postqueue, "trial_settings", side_effect=ValueError("Expecting value")):
            with self.assertRaises(plans.PlansError) as cm:
                with redirect_stdout(io.StringIO()):
                    plans.handoff_pair(a, b, True, port=4321, http=http, poll=0)
        self.assertIn("queue", str(cm.exception))
        self.assertEqual(len(str(cm.exception).splitlines()), 1)
        self.assertEqual(http.posts, [])
        err = io.StringIO()
        with mock.patch.object(plans.postqueue, "trial_settings", side_effect=OSError("locked")), \
                redirect_stdout(io.StringIO()), redirect_stderr(err), \
                mock.patch.object(sys, "argv", ["plans.py", "put", str(a), "--pair", str(b)]):
            with self.assertRaises(SystemExit) as cm2:
                plans.main()
        self.assertEqual(cm2.exception.code, 1)
        self.assertNotIn("Traceback", err.getvalue())

    def test_pair_prints_also_differs_warning(self):
        a, b = self.write_pair(sfx=[{"file": "sfx/pop.mp3", "at": 1}])
        code, out, _ = self.run_pair(a, b, PairFake())
        self.assertEqual(code, 0)
        self.assertIn("WARNING: variant: also differs: sfx", out.splitlines())

    def test_pair_no_preview_when_a_dry_fails(self):
        a, b = self.write_pair()
        http = PairFake(dry_codes={"x.b.json": 1})
        code, _, _ = self.run_pair(a, b, http)
        self.assertEqual(code, 1)
        self.assertNotIn("preview", [p[1] for p in http.posts])

    def test_pair_without_preview_only_dries(self):
        a, b = self.write_pair()
        http = PairFake()
        self.assertEqual(self.run_pair(a, b, http, preview=False)[0], 0)
        self.assertEqual([p[1] for p in http.posts], [None, None, "dry", "dry"])

    def test_b_file_must_be_named_after_a(self):
        a, b = self.write_pair(b_name="y.json")
        http = PairFake()
        code, _, err = self.run_pair(a, b, http)
        self.assertEqual(code, 1)
        self.assertIn("B must be named x.b.json", err)
        self.assertEqual(http.posts, [])

    def test_swapped_pair_refused(self):
        a, b = self.write_pair()
        http = PairFake()
        code, _, err = self.run_pair(b, a, http)
        self.assertEqual(code, 1)
        self.assertIn("A must not end in .b.json", err)
        self.assertEqual(http.posts, [])

    def test_pair_from_the_command_line(self):
        a, b = self.write_pair()
        real = plans.handoff_pair
        with mock.patch.object(plans, "handoff_pair", lambda *x: real(*x, port=4321, http=PairFake(), poll=0,
                                                                      trial_games=[])),                 redirect_stdout(io.StringIO()),                 mock.patch.object(sys, "argv", ["plans.py", "put", str(a), "--pair", str(b), "--preview"]):
            with self.assertRaises(SystemExit) as cm:
                plans.main()
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
