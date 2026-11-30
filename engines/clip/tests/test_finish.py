"""finish.mix_audio: SFX 'dur' trims after the skip; without it the graph text is unchanged."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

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


if __name__ == "__main__":
    unittest.main()
