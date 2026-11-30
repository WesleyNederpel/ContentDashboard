"""Golden test: render.build_graph must keep producing the same ffmpeg inputs + filter graph.

    python -m unittest discover -s tests -v
    GOLDEN=1 python -m unittest tests.test_render_graph      # rewrite tests/golden/render_graph.txt

The golden depends on output/2026-10-30-early-bleep.mp4 (at least 14.6 s long) and overlays/LightGlare.mov.
"""
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import render  # noqa: E402
from captions import OUTRO_HIT  # noqa: E402
from common import ROOT  # noqa: E402

GOLDEN = HERE / "golden" / "render_graph.txt"
SOURCE = "output/2026-10-30-early-bleep.mp4"
PLAN = {
    "name": "golden",
    "hook": "Golden *test*",
    "hook_color": "#FF2D2D",
    "segments": [
        {"src": SOURCE, "start": 13.1, "end": 14.6, "tease": True, "layout": "full",
         "sfx": [{"file": "sfx/metallic-riser.mp3", "at": 13.1, "skip": 0.21, "gain_db": -16}]},
        {"src": SOURCE, "start": 0.2, "end": 6.0, "layout": "full",
         "zoom": [{"at": 3.0, "dur": 1.5, "amount": 0.15}]},
    ],
    "outro": {"at": 7.65, "crop": [360, 0, 360, 640]},
}


def graph_text():
    """Same steps as render.main up to build_graph, as one comparable string (machine paths masked)."""
    timeline, total = render.build_timeline(PLAN)
    outro = render.build_outro(PLAN, timeline, total)
    sfx, _zooms, overlays = render.collect_events(PLAN, timeline)
    total += outro["dur"]
    sfx = sorted(sfx + [{"file": outro["sound"], "out": outro["start"] + OUTRO_HIT,
                         "gain_db": outro["gain_db"]}], key=lambda e: e["out"])
    inputs, graph = render.build_graph(PLAN, timeline, total, Path("captions.ass"), sfx, overlays, outro)
    text = "\n".join(map(str, inputs)) + "\n----\n" + graph
    text = text.replace("\\:", ":").replace("\\", "/")  # filter_path escapes the drive colon
    for base in (ROOT.as_posix(), Path.cwd().resolve().as_posix()):
        text = text.replace(base, "<ROOT>")
    return text


@unittest.skipUnless((ROOT / SOURCE).exists(), f"{SOURCE} missing")
class RenderGraph(unittest.TestCase):
    def test_graph_unchanged(self):
        text = graph_text()
        if os.environ.get("GOLDEN"):
            GOLDEN.parent.mkdir(exist_ok=True)
            GOLDEN.write_text(text, encoding="utf-8", newline="\n")
        self.assertEqual(text, GOLDEN.read_text(encoding="utf-8"))

    def test_cover_swaps_frame_one_at_the_end(self):
        timeline, total = render.build_timeline(PLAN)
        cover, _ = render.cover_time(PLAN, timeline, total)
        self.assertAlmostEqual(cover, 2.5)
        sfx, _zooms, overlays = render.collect_events(PLAN, timeline)
        _inputs, graph = render.build_graph(PLAN, timeline, total, Path("captions.ass"), sfx, overlays, cover=cover)
        self.assertIn("format=yuv420p[vfin]", graph)
        self.assertIn("[cvc]trim=start_frame=75:end_frame=76", graph)
        self.assertIn("[cvf][cvr]concat=n=2:v=1:a=0[vout]", graph)
        self.assertEqual(graph.count("[vout]"), 1)

    def test_flashback_ripples_on_both_cuts(self):
        """A tease in the middle of a plan (a flashback) gets a ripple, not the foreshadowing glare,
        on the cut into it and out of it."""
        plan = {"name": "flashback", "segments": [
            {"src": SOURCE, "start": 0.2, "end": 3.2, "layout": "full"},
            {"src": SOURCE, "start": 13.1, "end": 14.6, "tease": True, "layout": "full"},
            {"src": SOURCE, "start": 3.2, "end": 6.0, "layout": "full"}]}
        timeline, total = render.build_timeline(plan)
        sfx, _zooms, overlays = render.collect_events(plan, timeline)
        inputs, graph = render.build_graph(plan, timeline, total, Path("captions.ass"), sfx, overlays)
        self.assertNotIn("blend=all_mode=screen", graph)
        self.assertNotIn(render.resolve(render.GLARE), inputs)
        self.assertEqual(graph.count("geq="), 2)
        r = render.RIPPLE
        self.assertIn(f"trim=start={3.0 - r:.3f}:end={3.0 + r:.3f}", graph)  # into the flashback
        self.assertIn(f"trim=start={4.5 - r:.3f}:end={4.5 + r:.3f}", graph)  # back out of it


if __name__ == "__main__":
    unittest.main()
