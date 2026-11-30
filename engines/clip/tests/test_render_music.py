"""Music in the mix (finish.mix_audio), render.music_for, preview paths/export and the log note's stream keys."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import finish  # noqa: E402
import render  # noqa: E402
from common import FFMPEG, probe, resolve, run  # noqa: E402

MUSIC = {"file": "music/chill/a.mp3", "start": 0.0, "gain_db": -18.0, "end": 12.3, "fade_in": 0.5, "fade_out": 1.0}


class MusicGraph(unittest.TestCase):
    def test_music_graph_has_sidechain_and_fades(self):
        graph, inputs = [], ["-i", "clip.mp4"]
        sfx = [{"file": "sfx/pop.mp3", "out": 1.0}]
        nxt = finish.mix_audio(graph, inputs, sfx, 1, 18.0, music=MUSIC)
        self.assertEqual(nxt, 3)
        self.assertEqual(inputs, ["-i", "clip.mp4", "-i", resolve(MUSIC["file"]), "-i", resolve("sfx/pop.mp3")])
        text = ";".join(graph)
        self.assertIn("[1:a]atrim=start=0.000,asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,"
                      "volume=-18.00dB,afade=t=in:d=0.5,afade=t=out:st=11.300:d=1.0,"
                      "apad=whole_dur=18.000,atrim=0:18.000[mus]", text)
        self.assertIn("[2:a]", text)  # the SFX follow the music
        self.assertIn("[voice]asplit=2[vkey][vbed]", text)
        self.assertIn("[mus][vkey]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=400[musd]", text)
        self.assertIn("[vbed][musd]amix=inputs=2:normalize=0:duration=first[bed]", text)
        self.assertIn("[bed][sfxsc]sidechaincompress", text)  # the SFX duck the bed and stay on top
        self.assertTrue(graph[-1].endswith("[aout]"))

    def test_without_music_the_graph_is_unchanged(self):
        graph = []
        self.assertEqual(finish.mix_audio(graph, [], [], 1, 5.0), 1)
        self.assertEqual(graph[-1], "[voice]anull[aout]")
        self.assertNotIn("mus", ";".join(graph))

    def test_music_without_sfx_ends_on_the_bed(self):
        graph = []
        finish.mix_audio(graph, [], [], 1, 5.0, music=MUSIC)
        self.assertEqual(graph[-1], "[bed]anull[aout]")

    def test_music_longer_than_clip_renders(self):
        """A real 2 s render: a 10 s track under a 2 s clip must finish, 2 s long, with audio (Review Focus 3)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            clip, track = tmp / "clip.mp4", tmp / "track.wav"
            run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=f=300:d=2", "-shortest", clip])
            run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=500:d=10", track])
            graph = ["[0:v]null[vout]", "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[ac]"]
            inputs = ["-i", clip]
            music = {"file": str(track), "start": 0.0, "gain_db": -18.0, "end": 2.0, "fade_in": 0.5, "fade_out": 1.0}
            finish.mix_audio(graph, inputs, [], 1, 2.0, "ac", music=music)
            (tmp / "g.txt").write_text(";\n".join(graph), encoding="utf-8")
            finish.render_master(inputs, tmp / "g.txt", 2.0, tmp / "m.mkv")
            check = finish.export(tmp / "m.mkv", tmp / "out.mp4")
            self.assertAlmostEqual(check["duration"], 2.0, delta=0.2)
            self.assertTrue(probe(tmp / "out.mp4")["has_audio"])
            self.assertIsNotNone(check["lufs"])


class MusicFor(unittest.TestCase):
    def setUp(self):
        self.row = {"file": "music/chill/a.mp3", "mood": "chill", "length": 30.0, "lufs": None, "licence": "CC0"}
        for name, value in (("licence_ok", lambda f: True), ("music_row", lambda f: self.row),
                            ("probe", lambda f: {"duration": 30.0})):
            p = mock.patch.object(render, name, value)
            p.start()
            self.addCleanup(p.stop)

    def plan(self, **music):
        return {"music": {"file": "music/chill/a.mp3", **music}}

    def test_no_music(self):
        self.assertEqual(render.music_for({}, 10.0), (None, []))

    def test_defaults_and_end(self):
        music, warn = render.music_for(self.plan(), 18.0)
        self.assertEqual(music, {"file": "music/chill/a.mp3", "start": 0.0, "gain_db": -18.0, "end": 18.0,
                                 "fade_in": 0.5, "fade_out": 1.0})
        self.assertEqual(warn, [])

    def test_short_music_fades_at_its_end_and_warns(self):
        with mock.patch.object(render, "probe", lambda f: {"duration": 12.3}):
            music, warn = render.music_for(self.plan(), 18.0)
        self.assertEqual(music["end"], 12.3)
        self.assertEqual(warn, ["music ends at 12.3s, before the video ends (18.0s): it fades out there"])
        graph = []
        finish.mix_audio(graph, [], [], 1, 18.0, music=music)
        self.assertIn("afade=t=out:st=11.300:d=1.0,apad=whole_dur=18.000,atrim=0:18.000[mus]", ";".join(graph))

    def test_start_shortens_the_track(self):
        with mock.patch.object(render, "probe", lambda f: {"duration": 20.0}):
            music, warn = render.music_for(self.plan(start=10), 18.0)
        self.assertEqual((music["start"], music["end"]), (10.0, 10.0))
        self.assertEqual(len(warn), 1)

    def test_print_plan_lists_music_tip_and_warning(self):
        import io
        from contextlib import redirect_stdout
        plan = {"name": "t", "segments": [], "music": {"file": "music/chill/a.mp3", "volume": -20},
                "sound_tip": "use the cat meme sound"}
        music = {**MUSIC, "gain_db": -17.5}
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(render, "music_row", lambda f: self.row):
            render.print_plan(plan, [], 18.0, [], [], [], [], music=music, music_warnings=["music ends at 12.3s"])
        lines = out.getvalue().splitlines()
        self.assertIn("MUSIC music/chill/a.mp3 from 0s, -20 dB (-17.5 after levelling), licence: CC0", lines)
        self.assertIn("SOUND TIP: use the cat meme sound", lines)
        self.assertIn("WARNING: music ends at 12.3s", lines)

    def test_no_licence_refuses(self):
        with mock.patch.object(render, "licence_ok", lambda f: False):
            with self.assertRaises(SystemExit) as cm:
                render.music_for(self.plan(), 10.0)
        self.assertIn("music/chill/a.mp3 has no licence in notes/music-library.md", str(cm.exception))

    def test_music_level_uses_library_lufs(self):
        self.row["lufs"] = -20.0   # 6 dB quieter than the target: volume -18 is relative to -14 LUFS
        music, _ = render.music_for(self.plan(), 10.0)
        self.assertEqual(music["gain_db"], -12.0)
        self.row["lufs"] = -10.0
        music, _ = render.music_for(self.plan(volume=-20), 10.0)
        self.assertEqual(music["gain_db"], -24.0)
        self.row["lufs"] = None    # unknown: the raw gain
        music, _ = render.music_for(self.plan(volume=-20), 10.0)
        self.assertEqual(music["gain_db"], -20.0)


class Previews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_preview_paths_and_versions(self):
        mp4, md = render.preview_paths("clip", self.dir)
        self.assertEqual((mp4, md), (self.dir / "clip-v1.mp4", self.dir / "clip-v1.md"))
        (self.dir / "clip-v1.mp4").write_bytes(b"x")
        (self.dir / "clip-v3.part.mp4").write_bytes(b"x")
        (self.dir / "clip-v2.md").write_text("x")
        (self.dir / "other-clip-v9.mp4").write_bytes(b"x")   # another clip's previews do not count
        (self.dir / "clip-v7.txt").write_text("x")
        mp4, md = render.preview_paths("clip", self.dir)
        self.assertEqual((mp4.name, md.name), ("clip-v4.mp4", "clip-v4.md"))

    def test_preview_export_failure_leaves_no_file(self):
        out = self.dir / "clip-v1.mp4"

        def broken(master, target):
            Path(target).write_bytes(b"half")
            raise SystemExit("Command failed (1): ffmpeg ...")
        with self.assertRaises(SystemExit):
            render.export_to(self.dir / "m.mkv", out, export=broken)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_export_to_renames_on_success(self):
        out = self.dir / "clip-v1.mp4"

        def fine(master, target):
            Path(target).write_bytes(b"ok")
            return {"duration": 2.0}
        self.assertEqual(render.export_to(self.dir / "m.mkv", out, export=fine), {"duration": 2.0})
        self.assertEqual([p.name for p in self.dir.iterdir()], ["clip-v1.mp4"])

    def test_preview_note_frontmatter(self):
        timeline = [{"i": 0, "src": "inbox/a.mp4", "offset": 0.0, "dur": 2.0, "start": 1.0, "end": 3.0, "seg": {}}]
        check = {"duration": 2.0, "width": 1080, "height": 1920, "fps": 30, "lufs": -14.0, "peak": -1.6}
        plan = {"name": "clip", "hook": "h", "segments": [], "stream": "2917756468", "candidate": "c3",
                "sound_tip": 'try "that" sound'}
        note = self.dir / "clip-v1.md"
        out = self.dir / "clip-v1.mp4"
        render.write_log(plan, timeline, 2.0, out, check, [], [], note=note)
        head = note.read_text(encoding="utf-8").split("---")[1]
        self.assertIn('stream: "2917756468"\n', head)
        self.assertIn("candidate: c3\n", head)
        self.assertIn("sound_tip: " + json.dumps('try "that" sound') + "\n", head)
        self.assertIn("output: ", head)
        plain = self.dir / "plain.md"
        render.write_log({"name": "p", "segments": []}, timeline, 2.0, out, check, [], [], note=plain)
        head = plain.read_text(encoding="utf-8").split("---")[1]
        for key in ("stream:", "candidate:", "sound_tip:"):
            self.assertNotIn(key, head)


if __name__ == "__main__":
    unittest.main()
