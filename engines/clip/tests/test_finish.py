"""finish.mix_audio: SFX 'dur' trims after the skip; without it the graph text is unchanged."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from common import FFMPEG  # noqa: E402
from finish import mix_audio  # noqa: E402


def mixed(sfx):
    graph, inputs = [], []
    k = mix_audio(graph, inputs, sfx, 3, 10.0)
    return k, inputs, "\n".join(graph)


class MixAudio(unittest.TestCase):
    def test_no_sfx(self):
        k, inputs, g = mixed([])
        self.assertEqual((k, inputs), (3, []))
        self.assertIn("[voice]anull[aout]", g)

    def test_skip_and_dur(self):
        e = {"file": "sfx/whoosh.mp3", "out": 1.0, "skip": 0.2, "dur": 0.5}
        k, inputs, g = mixed([e])
        self.assertEqual(k, 4)
        self.assertIn("[3:a]atrim=start=0.200,asetpts=PTS-STARTPTS,atrim=end=0.500,asetpts=PTS-STARTPTS,aformat", g)

    def test_dur_absent_is_unchanged(self):
        _, _, g = mixed([{"file": "sfx/whoosh.mp3", "out": 1.0, "skip": 0.2}])
        self.assertIn("[3:a]atrim=start=0.200,asetpts=PTS-STARTPTS,aformat", g)
        _, _, g = mixed([{"file": "sfx/whoosh.mp3", "out": 1.0}])
        self.assertIn("[3:a]aformat", g)


class MixAudioRender(unittest.TestCase):
    def test_trimmed_and_delayed_sfx_keeps_full_length(self):
        # ffmpeg 9: adelay after a trim emits frames without timestamps, which cut the SFX bus
        # (and so the whole video's audio) short.
        total = 21.81
        with tempfile.TemporaryDirectory() as d:
            voice, long_sfx, short_sfx = (str(Path(d) / n) for n in ("voice.wav", "long.wav", "short.wav"))
            for path, sec in ((voice, total), (long_sfx, 5.0), (short_sfx, 0.5)):
                subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", f"sine=r=48000:d={sec}",
                                "-ac", "2", path], check=True, timeout=60)
            graph, inputs = [], ["-i", voice]
            mix_audio(graph, inputs, [{"file": long_sfx, "out": 9.4, "skip": 0.12, "dur": 4.31},
                                      {"file": short_sfx, "out": 18.71}], 1, total, voice="0:a")
            out = subprocess.run([FFMPEG, "-v", "error", *inputs, "-filter_complex", ";".join(graph),
                                  "-map", "[aout]", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
                                 check=True, capture_output=True, timeout=60).stdout
        self.assertAlmostEqual(len(out) / 4 / 48000, total, delta=0.05)


if __name__ == "__main__":
    unittest.main()
