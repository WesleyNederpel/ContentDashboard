"""Read a failed test run on stdin and print its failures as one GitHub error annotation.

Annotations show on the run page and in the public check-runs API without signing in, unlike the step logs.
Usage (CI, after a failed test step): <test command> 2>&1 | python .github/show-failures.py "<title>"
"""
import sys

sys.stdin.reconfigure(encoding="utf-8", errors="replace")  # Windows pipes default to cp1252; node prints ✖
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
title = sys.argv[1] if len(sys.argv) > 1 else "tests"
lines = sys.stdin.read().splitlines()


def part():
    # node --test (spec reporter): the summary at the end
    for i, line in enumerate(lines):
        if "failing tests:" in line:
            return lines[i:]
    # unittest: from the first failure block to the "Ran N tests" line
    start = next((i for i, l in enumerate(lines) if l.startswith(("FAIL:", "ERROR:"))), None)
    if start is not None:
        end = next((i for i in range(start, len(lines)) if lines[i].startswith("Ran ")), len(lines))
        return lines[max(start - 1, 0):end + 3]
    return lines[-80:]


text = "\n".join(part()).strip() or "(no output)"
if len(text) > 12000:
    text = text[:12000] + "\n... (cut)"
text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
print(f"::error title=Failing {title}::{text}")
