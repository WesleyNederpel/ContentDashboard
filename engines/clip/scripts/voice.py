"""Voiceprints: audio -> 80-bin fbank (Kaldi style, numpy) -> speaker embedding (WeSpeaker ResNet34, ONNX).

    import voice
    vec = voice.Embedder().embed(voice.load_audio(path)[a:b])   # 256 floats, length 1
    voice.cosine(vec, other)                                    # 1.0 = same voice

The model lives outside the synced project folder (it is ~25 MB); voice.available() says if it is there.
"""
from pathlib import Path

import numpy as np

from transcribe import _load_audio

MODELS = Path.home() / ".cache" / "clipeditor" / "models"
MODEL_FILE = MODELS / "voxceleb_resnet34_LM.onnx"

FRAME, SHIFT, NFFT, BINS = 400, 160, 512, 80  # 25 ms frames every 10 ms at 16 kHz
LOW_HZ, HIGH_HZ, PREEMPH = 20.0, 8000.0, 0.97
EPS = float(np.finfo(np.float32).eps)
POVEY = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FRAME) / (FRAME - 1))) ** 0.85  # Hann ** 0.85

load_audio = _load_audio  # 16 kHz mono float32


def _mel(hz):
    return 1127.0 * np.log1p(np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_bank(sr):
    """(80, 257) triangular filters, like Kaldi: the triangles are laid out in mel, evaluated per FFT bin."""
    bin_mel = _mel(np.arange(NFFT // 2 + 1) * sr / NFFT)
    edges = np.linspace(_mel(LOW_HZ), _mel(min(HIGH_HZ, sr / 2)), BINS + 2)
    left, centre, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    up = (bin_mel - left) / (centre - left)
    down = (right - bin_mel) / (right - centre)
    return np.maximum(0.0, np.minimum(up, down))


_banks = {}


def fbank(samples, sr=16000):
    """(frames, 80) log-mel filterbank of float samples in -1..1; (0, 80) when shorter than one frame."""
    x = np.asarray(samples, dtype=np.float64) * 32768.0
    n = 1 + (len(x) - FRAME) // SHIFT if len(x) >= FRAME else 0
    if n == 0:
        return np.zeros((0, BINS), dtype=np.float32)
    idx = np.arange(FRAME)[None, :] + SHIFT * np.arange(n)[:, None]
    frames = x[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)  # per-frame DC removal
    prev = np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)  # first sample is its own predecessor
    frames = frames - PREEMPH * prev
    frames = frames * POVEY[None, :]
    power = np.abs(np.fft.rfft(frames, n=NFFT, axis=1)) ** 2
    if sr not in _banks:
        _banks[sr] = _mel_bank(sr)
    feats = np.log(np.maximum(power @ _banks[sr].T, EPS))
    feats -= feats.mean(axis=0, keepdims=True)  # cepstral mean normalisation over the whole clip
    return feats.astype(np.float32)


class Embedder:
    def __init__(self, model=MODEL_FILE, session=None):
        if session is None:
            import onnxruntime
            session = onnxruntime.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self.session = session
        self.input = session.get_inputs()[0].name
        self.output = session.get_outputs()[0].name

    def embed(self, samples):
        """1-D unit-length voiceprint of the samples (16 kHz mono float32)."""
        feats = fbank(samples)
        if not len(feats):
            raise ValueError("audio is shorter than one 25 ms frame")
        out = self.session.run([self.output], {self.input: feats[None, :, :]})[0]
        vec = np.asarray(out, dtype=np.float64).reshape(-1)
        norm = np.linalg.norm(vec)
        return (vec / norm if norm else vec).astype(np.float32)


def available():
    return MODEL_FILE.exists()


def cosine(a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / denom) if denom else 0.0
