"""Voiceprint tests: Kaldi-style fbank, the embedder (with a fake ONNX session) and cosine.

    python -m unittest tests.test_voice -v

No model file needed and nothing is downloaded: the embedder gets a fake session.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import transcribe  # noqa: E402
import voice  # noqa: E402


class FakeIO:
    def __init__(self, name):
        self.name = name


class FakeSession:
    """Stands in for onnxruntime.InferenceSession: records the call, returns a fixed embedding."""

    def __init__(self, out):
        self.out = np.asarray(out, dtype=np.float32)
        self.calls = []

    def get_inputs(self):
        return [FakeIO("feats")]

    def get_outputs(self):
        return [FakeIO("embs")]

    def run(self, output_names, feed):
        self.calls.append((output_names, feed))
        return [self.out]


def tone(seconds, freq=440.0, sr=16000):
    t = np.arange(int(seconds * sr)) / sr
    return (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class Fbank(unittest.TestCase):
    def test_fbank_frames_and_bins(self):
        self.assertEqual(voice.fbank(tone(1.0)).shape, (98, 80))

    def test_fbank_short_audio_is_empty(self):
        self.assertEqual(voice.fbank(np.zeros(300, dtype=np.float32)).shape, (0, 80))

    def test_fbank_cmn_zero_mean(self):
        feats = voice.fbank(tone(1.0))
        self.assertTrue(np.allclose(feats.mean(axis=0), 0, atol=1e-4))

    def test_fbank_silence_finite(self):
        feats = voice.fbank(np.zeros(16000, dtype=np.float32))
        self.assertEqual(feats.shape, (98, 80))
        self.assertTrue(np.isfinite(feats).all())


class Embed(unittest.TestCase):
    def test_embed_normalised_with_fake_session(self):
        out = np.zeros((1, 256))
        out[0, 0], out[0, 1] = 3, 4
        session = FakeSession(out)
        vec = voice.Embedder(session=session).embed(tone(1.0))
        self.assertEqual(vec.shape, (256,))
        self.assertAlmostEqual(float(np.linalg.norm(vec)), 1.0, places=5)
        self.assertAlmostEqual(float(vec[0]), 0.6, places=5)
        feed = session.calls[0][1]
        self.assertEqual(list(feed), ["feats"])  # input name comes from the session
        self.assertEqual(feed["feats"].shape, (1, 98, 80))
        self.assertEqual(feed["feats"].dtype, np.float32)

    def test_embed_too_short_raises(self):
        with self.assertRaises(ValueError):
            voice.Embedder(session=FakeSession(np.ones((1, 4)))).embed(np.zeros(100, dtype=np.float32))


class Misc(unittest.TestCase):
    def test_cosine(self):
        a, b = np.array([1.0, 0.0]), np.array([0.0, 2.0])
        self.assertAlmostEqual(voice.cosine(a, a), 1.0)
        self.assertAlmostEqual(voice.cosine(a, b), 0.0)
        self.assertAlmostEqual(voice.cosine(a, -a), -1.0)
        self.assertAlmostEqual(voice.cosine(a, np.array([3.0, 3.0])), 2 ** -0.5)

    def test_cosine_zero_vector(self):
        self.assertEqual(voice.cosine(np.zeros(3), np.ones(3)), 0.0)

    def test_paths_and_reexport(self):
        self.assertEqual(voice.MODEL_FILE.name, "voxceleb_resnet34_LM.onnx")
        self.assertEqual(voice.MODEL_FILE.parent, voice.MODELS)
        self.assertEqual(voice.MODELS, Path.home() / ".cache" / "clipeditor" / "models")
        self.assertIs(voice.load_audio, transcribe._load_audio)

    def test_available_follows_model_file(self):
        self.assertEqual(voice.available(), voice.MODEL_FILE.exists())


if __name__ == "__main__":
    unittest.main()
