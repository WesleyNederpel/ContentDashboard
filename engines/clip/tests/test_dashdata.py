"""dashdata: the dashboard's video list, read from the log notes in notes/clips/."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashdata  # noqa: E402

FRONT = """---
type: {type}
date: {date}
output: "output/{name}.mp4"
sources: ["inbox/a.mp4", "inbox/b … #x.mp4"]
hook: "Mijn fail is nu een *easter egg*"
duration: 25.0
status: {status}
tags: [clip]
---
# {name}
"""
PLAN = '\n### Plan\n\n```json\n{json}\n```\n'


class DashData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.write("two_renders", "2026-11-02", "approved",
                   PLAN.format(json='{"segments": [{"src": "a", "start": 0, "end": 3.0}]}')
                   + PLAN.format(json='{"segments": [{"src": "a", "start": 16.62, "end": 19.82}]}'))
        self.write("no_plan", "2026-10-29", "review", "\n## Feedback\n- none\n")
        self.write("broken_plan", "2026-10-30", "review", PLAN.format(json='{"segments": [ oops'))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, date, status, body, type_="clip-log"):
        (self.dir / f"{name}.md").write_text(
            FRONT.format(type=type_, date=date, name=name, status=status) + body, encoding="utf-8")

    def note(self, name):
        return self.dir / f"{name}.md"

    def test_parse_note_frontmatter_and_last_plan(self):
        v = dashdata.parse_note(self.note("two_renders"))
        self.assertEqual(v["status"], "approved")
        self.assertEqual(v["type"], "clip")
        self.assertEqual(v["sources"], ["inbox/a.mp4", "inbox/b … #x.mp4"])
        self.assertEqual(v["duration"], 25.0)
        self.assertEqual(v["plan"]["segments"][0]["end"], 19.82)
        self.assertIsNone(v["warning"])

    def test_duration_from_latest_render(self):
        """The frontmatter keeps the first render's duration; later renders append '- Duration X s'."""
        self.write("rerendered", "2026-11-02", "review",
                   "\n## Render 2026-11-02\n\n- Duration 27.2s, 1080x1920\n"
                   "\n## Render 2026-11-02\n\n- Duration 29.7s, 1080x1920\n")
        self.assertEqual(dashdata.parse_note(self.note("rerendered"))["duration"], 29.7)

    def test_non_utf8_note_listed_with_warning(self):
        (self.dir / "cp1252.md").write_bytes("---\ndate: 2026-11-01\nhook: \"café\"\n---\n".encode("cp1252"))
        v = next(v for v in dashdata.list_videos(self.dir) if v["name"] == "cp1252")
        self.assertIn("UTF-8", v["warning"])

    def test_bom_and_crlf_frontmatter(self):
        text = FRONT.format(type="clip-log", date="2026-11-01", name="crlf", status="approved").replace("\n", "\r\n")
        (self.dir / "crlf.md").write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        v = dashdata.parse_note(self.dir / "crlf.md")
        self.assertEqual((v["date"], v["status"]), ("2026-11-01", "approved"))

    def test_note_without_plan(self):
        v = dashdata.parse_note(self.note("no_plan"))
        self.assertIsNone(v["plan"])
        self.assertIsNone(dashdata.video_features(v["plan"]))
        self.assertIn("plan", v["warning"])

    def test_note_with_broken_plan(self):
        v = dashdata.parse_note(self.note("broken_plan"))
        self.assertIsNone(v["plan"])
        self.assertIn("plan", v["warning"])

    def test_plan_not_an_object_is_a_warning(self):
        """M5: valid JSON of the wrong shape is reported like broken JSON."""
        self.write("list_plan", "2026-11-02", "review", "\n### Plan\n\n```json\n[1, 2]\n```\n")
        v = dashdata.parse_note(self.note("list_plan"))
        self.assertIsNone(v["plan"])
        self.assertIn("plan", v["warning"])

    def test_features_odd_segments(self):
        f = dashdata.video_features({"segments": [3, {"sfx": "x", "zoom": None}, {"tease": True}], "sfx": 5})
        self.assertEqual((f["segments"], f["sfx"], f["zooms"], f["flashback"]), (2, 0, 0, True))
        self.assertEqual(dashdata.video_features({"segments": "x"})["segments"], 0)

    def test_features_tease_vs_flashback(self):
        f = dashdata.video_features({"segments": [{"src": "a"}, {"src": "b", "tease": True,
                                                                "sfx": [{"file": "y"}], "zoom": [{"at": 1}]}],
                                     "sfx": [{"file": "x"}], "outro": {"at": 1}, "hook": "H"})
        self.assertEqual((f["tease"], f["flashback"], f["sfx"], f["zooms"], f["outro"], f["segments"]),
                         (False, True, 2, 1, True, 2))
        self.assertFalse(dashdata.video_features({"segments": [], "outro": False})["outro"])

    def test_parse_note_reads_stream_and_candidate(self):
        (self.dir / "quoted.md").write_text('---\ntype: clip-log\nstream: "2000000001"\ncandidate: c07\n---\n',
                                           encoding="utf-8")
        v = dashdata.parse_note(self.dir / "quoted.md")
        self.assertEqual((v["stream"], v["candidate"]), ("2000000001", "c07"))
        (self.dir / "bare.md").write_text("---\ntype: clip-log\nstream: 2000000001\ncandidate: 7\n---\n",
                                         encoding="utf-8")   # a bare number is read as a float
        v = dashdata.parse_note(self.dir / "bare.md")
        self.assertEqual((v["stream"], v["candidate"]), ("2000000001", "7"))
        v = dashdata.parse_note(self.note("no_plan"))   # an ordinary clip has neither
        self.assertEqual((v["stream"], v["candidate"]), ("", ""))
        self.assertIn("stream", dashdata.list_videos(self.dir)[0])

    def test_list_videos_sorted_newest_first(self):
        names = [v["name"] for v in dashdata.list_videos(self.dir)]
        self.assertEqual(names, ["two_renders", "broken_plan", "no_plan"])
        self.assertIn("features", dashdata.list_videos(self.dir)[0])


if __name__ == "__main__":
    unittest.main()
