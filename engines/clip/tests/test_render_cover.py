"""Cover frame: frame 1 is swapped for a colour frame after the opening tease (notes/cover-frame-design.md)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import render  # noqa: E402
from common import FFMPEG, FPS  # noqa: E402


def tl(*segs):
    """A timeline of (dur, tease) pairs, as build_timeline would make it."""
    out, off = [], 0.0
    for i, (dur, tease) in enumerate(segs):
        out.append({"i": i, "seg": {"tease": tease}, "offset": off, "dur": dur})
        off += dur
    return out, off


class CoverTime(unittest.TestCase):
    def test_default_after_opening_tease(self):
        t, total = tl((1.5, True), (4.5, False))
        self.assertEqual(render.cover_time({}, t, total), (2.5, []))

    def test_clamped_inside_first_segment(self):
        t, total = tl((1.5, True), (0.5, False), (3.0, False))
        self.assertAlmostEqual(render.cover_time({}, t, total)[0], 2.0 - 1 / FPS)

    def test_no_tease_no_cover(self):
        t, total = tl((3.0, False), (3.0, False))
        self.assertEqual(render.cover_time({}, t, total), (None, []))

    def test_tease_only_no_cover(self):
        t, total = tl((1.5, True))
        self.assertEqual(render.cover_time({}, t, total), (None, []))

    def test_flashback_is_not_opening(self):
        t, total = tl((3.0, False), (1.5, True), (3.0, False))
        self.assertEqual(render.cover_time({}, t, total), (None, []))

    def test_plan_cover_and_false(self):
        t, total = tl((1.5, True), (4.5, False))
        self.assertEqual(render.cover_time({"cover": 3.2}, t, total), (3.2, []))
        self.assertEqual(render.cover_time({"cover": False}, t, total), (None, []))

    def test_late_cover_clamped_with_warning(self):
        t, total = tl((1.5, True), (20.0, False))
        c, warn = render.cover_time({"cover": 12}, t, total)
        self.assertEqual(c, render.COVER_MAX)
        self.assertEqual(len(warn), 1)

    def test_cover_past_end_clamped(self):
        t, total = tl((1.5, True), (2.0, False))
        c, warn = render.cover_time({"cover": 5}, t, total)
        self.assertAlmostEqual(c, 3.5 - 1 / FPS)
        self.assertTrue(warn)


SWAP = "[vfin]split[cvm][cvc];[cvc]trim=start_frame={n}:end_frame={m},setpts=PTS-STARTPTS[cvf];" \
       "[cvm]trim=start_frame=1,setpts=PTS-STARTPTS[cvr];[cvf][cvr]concat=n=2:v=1:a=0[vout]"


class Swap(unittest.TestCase):
    def test_swap_keeps_length_and_puts_the_frame_first(self):
        """Real ffmpeg: 3 s of a counter (frame n is grey level n); after the swap frame 1 is frame 75 and the
        frame count is unchanged."""
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "o.mkv"
            graph = (f"color=c=black:s=64x64:r={FPS}:d=3,geq=lum='N':cb=128:cr=128,format=yuv420p[vfin];"
                     + SWAP.format(n=75, m=76))
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-filter_complex", graph, "-map", "[vout]",
                            "-r", str(FPS), "-c:v", "ffv1", str(out)], check=True)
            frames = subprocess.run([FFMPEG, "-loglevel", "error", "-i", str(out), "-vf",
                                     "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
                                     "-f", "null", "-"], capture_output=True, text=True, check=True).stdout
            levels = [float(x.split("=")[1]) for x in frames.splitlines() if "YAVG" in x]
        self.assertEqual(len(levels), 3 * FPS)
        self.assertAlmostEqual(levels[0], 75, delta=1)
        self.assertAlmostEqual(levels[1], 1, delta=1)
        self.assertAlmostEqual(levels[-1], 89, delta=1)


if __name__ == "__main__":
    unittest.main()
