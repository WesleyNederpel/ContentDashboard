"""layout.talking_head and layout.logo_slam: filter strings, plus small real ffmpeg renders in temp."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from common import FFMPEG, FFPROBE, temp_dir  # noqa: E402
from layout import logo_slam, talking_head  # noqa: E402

HORIZONTAL = {"width": 1920, "height": 1080, "fps": 60.0, "vertical": False}
VERTICAL = {"width": 720, "height": 1280, "fps": 25.0, "vertical": True}
TMP = temp_dir("tests", "layout")


def ffmpeg(*args):
    return subprocess.run([FFMPEG, "-v", "error", "-y", *map(str, args)], capture_output=True)


def frame_at(inputs, graph, label, t):
    """One rgb24 frame (1080x1920) of [label] at output time t, as bytes."""
    res = ffmpeg(*inputs, "-filter_complex", graph, "-map", f"[{label}]", "-ss", t,
                 "-frames:v", 1, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:")
    if res.returncode:
        raise AssertionError(res.stderr.decode(errors="replace")[-2000:])
    return res.stdout


def pixel(frame, x, y):
    i = (y * 1080 + x) * 3
    return tuple(frame[i:i + 3])


def is_red(p):
    return p[0] > 180 and p[1] < 80 and p[2] < 80


def is_gray(p):
    return all(90 < c < 170 for c in p) and max(p) - min(p) < 20


class TalkingHead(unittest.TestCase):
    def test_talking_head_horizontal_crop(self):
        g = talking_head(0, HORIZONTAL, 0.47, False, "v0")
        self.assertTrue(g.startswith("[0:v]"))
        self.assertIn("crop=1080:1920", g)
        self.assertIn("(iw-ow)*0.47", g)
        self.assertTrue(g.endswith(",setsar=1,format=yuv420p[v0]"))
        self.assertNotIn("1.08", g)

    def test_vertical_ignores_focus(self):
        g = talking_head(2, VERTICAL, 0.47, False, "v2")
        self.assertIn("crop=1080:1920:(iw-ow)*0.5:", g)
        self.assertNotIn("0.47", g)

    def test_punch(self):
        self.assertIn("1.08", talking_head(0, HORIZONTAL, 0.47, True, "v0"))

    def test_facecam_layout(self):
        import layout
        info = {"width": 1920, "height": 1080, "vertical": False}
        prof = {"facecam": [0, 0, 640, 360], "gameplay": [0, 0, 1920, 1080]}
        old = layout.read_layout
        layout.read_layout = lambda i: prof
        try:
            g = layout.segment_video(0, info, {"layout": "facecam", "start": 0, "facecam_width": 1000}, "v0")
        finally:
            layout.read_layout = old
        self.assertIn("crop=640:360:0:0", g)
        self.assertIn("gblur=sigma=40", g)
        self.assertIn("scale=1000:-2", g)
        self.assertTrue(g.endswith("[v0]"))

    def test_outro_crop_facecam_layout_centres_on_face(self):
        # a plan whose outro segment uses the facecam-only layout must still freeze on my face,
        # not on the middle of the gameplay (bug seen on 2026-11-15-pickaxe)
        import layout
        info = {"width": 1920, "height": 1080, "vertical": False}
        prof = {"facecam": [0, 100, 640, 360], "gameplay": [0, 0, 1920, 1080]}
        old = layout.read_layout
        layout.read_layout = lambda i: prof
        try:
            stacked = layout.outro_crop(None, {"layout": "stacked"}, info)
            face = layout.outro_crop(None, {"layout": "facecam"}, info)
        finally:
            layout.read_layout = old
        self.assertEqual(face, stacked)

    def test_dynamic_zoom(self):
        g = talking_head(0, HORIZONTAL, 0.47, True, "v0",
                         zoom={"from": 1.08, "to": 1.15, "fx": 0.5, "fy": 0.35, "dur": 4.0})
        self.assertIn("zoompan=z='1.08+(1.15-1.08)*", g)
        self.assertIn("clip(it/4.000,0,1)", g)
        self.assertIn("s=1080x1920", g)
        self.assertNotIn("crop=1080:1920:(iw-ow)*0.5", g.split("zoompan")[1])

    def test_output_is_1080x1920_30fps_yuv420p(self):
        cases = [("testsrc2=s=1920x1080:r=60:d=0.5", HORIZONTAL, False),
                 ("testsrc2=s=1920x1080:r=60:d=0.5", HORIZONTAL, True),
                 ("testsrc2=s=720x1280:r=25:d=0.5", VERTICAL, True)]
        for k, (src, info, punch) in enumerate(cases):
            with self.subTest(src=src, punch=punch):
                out = TMP / f"talking_head_{k}.mp4"
                res = ffmpeg("-f", "lavfi", "-i", src, "-filter_complex",
                             talking_head(0, info, 0.47, punch, "v"), "-map", "[v]",
                             "-c:v", "libx264", "-preset", "ultrafast", out)
                self.assertEqual(res.returncode, 0, res.stderr.decode(errors="replace")[-2000:])
                s = json.loads(subprocess.run(
                    [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=width,height,r_frame_rate,pix_fmt,sample_aspect_ratio", "-of", "json", out],
                    capture_output=True, text=True).stdout)["streams"][0]
                self.assertEqual((s["width"], s["height"], s["r_frame_rate"], s["pix_fmt"]),
                                 (1080, 1920, "30/1", "yuv420p"))
                self.assertIn(s.get("sample_aspect_ratio", "1:1"), ("1:1", "N/A"))


class LogoSlam(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.png = TMP / "red_logo.png"
        res = ffmpeg("-f", "lavfi", "-i", "color=red@1:s=400x200,format=rgba", "-frames:v", 1, cls.png)
        assert res.returncode == 0, res.stderr

    def inputs(self):
        return ["-f", "lavfi", "-i", "color=gray:s=1080x1920:r=30:d=2", "-loop", 1, "-t", 2, "-i", self.png]

    def test_one_output_label(self):
        g = logo_slam("vb", "lg", 1.0, 400, 760, "blur", "vo")
        self.assertTrue(g.endswith("[vo]"))
        self.assertEqual(g.count("[vo]"), 1)
        for part in ("eval=frame", "c=none", "gblur=sigma=25", "eof_action=pass", "2.6", "0.92", "1.04"):
            self.assertIn(part, g)
        self.assertNotIn("gblur", logo_slam("vb", "lg", 1.0, 400, 760, "none", "vo"))

    def test_logo_slam_renders(self):
        graph = (f"[0:v]format=yuv420p[vb];[1:v]format=rgba,setpts=PTS-STARTPTS[lg];"
                 + logo_slam("vb", "lg", 1.5, 400, 760, "none", "vo"))
        f = frame_at(self.inputs(), graph, "vo", 0.5)
        self.assertTrue(is_red(pixel(f, 540, 760)), pixel(f, 540, 760))
        self.assertTrue(is_red(pixel(f, 540, 760 - 80)))
        self.assertTrue(is_red(pixel(f, 540, 760 + 80)))
        self.assertTrue(is_gray(pixel(f, 540, 400)), pixel(f, 540, 400))  # logo is 200 tall at 100%
        self.assertTrue(is_gray(pixel(f, 540, 1100)), pixel(f, 540, 1100))

    def test_starts_big_and_tilted_like_outro(self):
        """First frame: 260% (400 -> 1040 wide) and tilted clockwise like ASS \\frz-8 (right end lower)."""
        bar = TMP / "red_bar.png"
        ffmpeg("-f", "lavfi", "-i", "color=red@1:s=400x40,format=rgba", "-frames:v", 1, bar)
        inputs = ["-f", "lavfi", "-i", "color=gray:s=1080x1920:r=30:d=1", "-loop", 1, "-t", 1, "-i", bar]
        graph = ("[0:v]format=yuv420p[vb];[1:v]format=rgba,setpts=PTS-STARTPTS[lg];"
                 + logo_slam("vb", "lg", 1.0, 400, 760, "none", "vo"))
        f = frame_at(inputs, graph, "vo", 0)
        top = {x: min(y for y in range(500, 1020) if is_red(pixel(f, x, y))) for x in (60, 540, 1020)}
        self.assertLess(top[60], top[540])
        self.assertLess(top[540], top[1020])

    def test_starts_at_logo_pts_and_base_passes_through(self):
        start, dur = 0.6, 0.8
        graph = (f"[0:v]format=yuv420p[vb];[1:v]format=rgba,setpts=PTS-STARTPTS+{start}/TB[lg];"
                 + logo_slam("vb", "lg", dur, 400, 760, "blur", "vo", start=start))
        before = frame_at(self.inputs(), graph, "vo", 0.3)
        self.assertTrue(is_gray(pixel(before, 540, 760)), pixel(before, 540, 760))
        early = frame_at(self.inputs(), graph, "vo", start + 0.05)  # still big: 2.6 -> 0.92 over 120 ms
        self.assertTrue(is_red(pixel(early, 540, 760 + 150)), pixel(early, 540, 760 + 150))
        settled = frame_at(self.inputs(), graph, "vo", start + 0.5)
        self.assertTrue(is_red(pixel(settled, 540, 760)), pixel(settled, 540, 760))
        self.assertTrue(is_gray(pixel(settled, 540, 760 + 150)), pixel(settled, 540, 760 + 150))
        after = frame_at(self.inputs(), graph, "vo", start + dur + 0.2)
        self.assertTrue(is_gray(pixel(after, 540, 760)), pixel(after, 540, 760))


class FriendLayout(unittest.TestCase):
    ROW = {"name": "vriend", "facecam": "1500,40,400,300", "gameplay": "0, 0, 1920, 1080",
           "hide": "1425,0,495,160; 1740,970,180,80", "face_height": "600"}

    def test_friend_layout_from_row(self):
        import layout
        prof = layout.friend_layout(self.ROW)
        self.assertEqual(prof, {"source_size": [1920, 1080], "facecam": [1500, 40, 400, 300],
                                "gameplay": [0, 0, 1920, 1080], "hide": [[1425, 0, 495, 160], [1740, 970, 180, 80]],
                                "face_height": 600, "game_focus_x": 0.5})
        prof = layout.friend_layout({"name": "x", "facecam": "1,2,3,4", "gameplay": "5,6,7,8"})
        self.assertEqual((prof["hide"], prof["face_height"]), ([], 640))

    def test_friend_layout_missing_cells_is_none(self):
        import layout
        self.assertIsNone(layout.friend_layout({"name": "x"}))
        self.assertIsNone(layout.friend_layout({"name": "x", "facecam": "40,425", "gameplay": "0,0,1920,1080"}))
        self.assertIsNone(layout.friend_layout({"name": "x", "facecam": "1,2,3,4", "gameplay": "a,b,c,d"}))
        self.assertIsNone(layout.friend_layout(None))

    def test_segment_video_with_given_layout(self):
        import layout
        prof = layout.friend_layout(self.ROW)
        info = {"width": 1280, "height": 720, "fps": 30.0, "vertical": False}
        old = layout.read_layout
        layout.read_layout = lambda i: None   # no profile of my own for this shape: the given one is used
        try:
            g = layout.segment_video(3, info, {"start": 0, "end": 2, "layout": "auto"}, "v1", layout=prof)
        finally:
            layout.read_layout = old
        self.assertTrue(g.startswith("[3:v]"))
        self.assertIn("crop=267:200:1000:27", g)    # facecam 1500,40,400,300 scaled by 2/3
        self.assertIn("crop=1280:720:0:0", g)       # gameplay
        self.assertIn("crop=330:107:950:0", g)      # first hide box
        self.assertIn("vstack", g)
        self.assertIn("scale=1080:600", g)          # face_height

    def test_segment_video_without_layout_unchanged(self):
        import layout
        info = {"width": 1920, "height": 1080, "fps": 30.0, "vertical": False}
        seg = {"start": 0, "end": 2, "layout": "fit"}
        self.assertEqual(layout.segment_video(0, info, seg, "v0"), layout.segment_video(0, info, seg, "v0", layout=None))
        self.assertIn("gblur=sigma=40", layout.segment_video(0, info, seg, "v0"))


if __name__ == "__main__":
    unittest.main()


class ChatInset(unittest.TestCase):
    """segment "chat": a source box (e.g. the in-game chat) laid over the stacked frame, higher up."""
    SRC = "color=gray:s=1920x1080:r=30:d=1,drawbox=x=0:y=700:w=600:h=300:color=red:t=fill"

    def frame(self, seg):
        from layout import segment_video
        seg = {"start": 0, "end": 1, "layout": "stacked", **seg}
        return frame_at(["-f", "lavfi", "-i", self.SRC], segment_video(0, HORIZONTAL, seg, "v"), "v", 0.5)

    def test_without_chat_the_box_is_not_there(self):
        self.assertTrue(is_gray(pixel(self.frame({}), 540, 1300)))

    def test_chat_box_lands_at_chat_y_full_width(self):
        f = self.frame({"chat": [0, 700, 600, 300], "chat_y": 1100})
        for x, y in [(20, 1110), (540, 1300), (1060, 1620)]:
            self.assertTrue(is_red(pixel(f, x, y)), (x, y, pixel(f, x, y)))
        self.assertTrue(is_gray(pixel(f, 540, 1080)))   # above it: gameplay
        self.assertTrue(is_gray(pixel(f, 540, 1700)))   # below it (300*1080/600 = 540 tall)

    def test_chat_width_is_centred(self):
        f = self.frame({"chat": [0, 700, 600, 300], "chat_y": 1100, "chat_width": 600})
        self.assertTrue(is_red(pixel(f, 540, 1200)))
        self.assertTrue(is_gray(pixel(f, 200, 1200)))
