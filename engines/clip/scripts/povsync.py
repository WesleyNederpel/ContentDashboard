"""povsync: find where my clip sits in a friend's recording, on speech.

Both recordings are reduced to speech-band energy envelopes (100 values per s); their onsets (frame-to-frame
change) are cross-correlated.

Why two voices: a voice reaches its own speaker's recording first and the other recording a Discord delay `d`
later. Their voice is in their file at `tau + X` and in mine at `tau + d`, so aligning on it gives the lag `X - d`;
my voice gives `X + d`. The mean of the two is the true offset `X`, and their difference (2d, a few tenths of a
second) is a check: lags far apart, or in the wrong order, mean one of them locked onto something else.
"""
import subprocess

import numpy as np

from common import FFMPEG

BAND = (300, 3000)   # Hz: the speech band
RATE = 100           # envelope values per second
SR = 16000           # sample rate the audio is read at
SYNC_SURE = 5.0      # confidence from which a sync counts as sure (robust z-score of the best peak)
MAX_SPLIT = 1.0      # s: my lag minus theirs (twice the Discord delay) may be at most this
PEAK_GAP = 0.5       # s: the runner-up peak for the confidence is at least this far from the best one


def load_band(path):
    """The file's audio as 16 kHz mono float32, band-passed to speech; empty when it has no audio."""
    cmd = [str(FFMPEG), "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR),
           "-af", f"highpass=f={BAND[0]},lowpass=f={BAND[1]}", "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").lower()
        if "does not contain any stream" in err or "matches no streams" in err or "no audio" in err:
            return np.zeros(0, dtype=np.float32)
        raise RuntimeError(f"ffmpeg could not read the audio of {path}: {err.strip().splitlines()[-1:]}")
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def envelope(samples, sr=SR):
    """One value per 10 ms: RMS in dB, minus its centred 1 s moving mean, floored at 0, z-scored.
    All zeros for constant or empty input."""
    hop = sr // RATE
    n = len(samples) // hop
    if n == 0:
        return np.zeros(0)
    frames = np.asarray(samples[:n * hop], dtype=np.float64).reshape(n, hop)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-5)
    k = RATE
    pad = np.pad(db, (k // 2, k - 1 - k // 2), mode="edge")
    mean = np.convolve(pad, np.ones(k) / k, mode="valid")
    x = np.maximum(db - mean, 0)
    sd = x.std()
    if sd < 1e-9:
        return np.zeros(n)
    return (x - x.mean()) / sd


def masked(env, lines, rate=RATE):
    """A copy of env with every frame outside the (start, end) lines (s) set to 0."""
    keep = np.zeros(len(env), dtype=bool)
    for a, b in lines:
        keep[max(0, int(round(a * rate))):max(0, int(round(b * rate)))] = True
    out = np.array(env, dtype=np.float64, copy=True)
    out[~keep] = 0
    return out


def onsets(env):
    """The envelope's frame-to-frame change: where sounds start and stop. Correlating on this instead of the level
    gives a sharp peak (syllable-long level bumps make neighbouring lags look alike)."""
    env = np.asarray(env, dtype=np.float64)
    return np.r_[0.0, np.diff(env)] if len(env) else env


def best_lag(mine, theirs, lo, hi, rate=RATE, keep=None):
    """(the lag in s where mine[t] best matches theirs[t + lag], confidence). Only frames in `keep` count
    (default: where mine is not 0). Score = normalised correlation over the overlap. Confidence = how far the best
    score stands above the best one more than PEAK_GAP away, in standard deviations of all scores."""
    mine = np.asarray(mine, dtype=np.float64)
    theirs = np.asarray(theirs, dtype=np.float64)
    idx = np.nonzero(mine != 0 if keep is None else keep)[0]
    scores, ks = [], []
    for k in range(int(np.floor(lo * rate)), int(np.ceil(hi * rate)) + 1):
        t = idx[(idx + k >= 0) & (idx + k < len(theirs))]
        if len(t) < 2:
            continue
        a, b = mine[t], theirs[t + k]
        a, b = a - a.mean(), b - b.mean()
        den = np.sqrt((a * a).sum() * (b * b).sum())
        scores.append(float((a * b).sum() / den) if den > 1e-12 else 0.0)
        ks.append(k)
    if not scores:
        return lo, 0.0
    s = np.array(scores)
    i = int(s.argmax())
    gap = int(PEAK_GAP * rate)
    rest = np.r_[s[:max(0, i - gap)], s[i + gap + 1:]]
    runner_up = rest.max() if len(rest) else float(np.median(s))
    return ks[i] / rate, float((s[i] - runner_up) / (s.std() + 1e-6))


def _keep(n, lines, rate=RATE):
    return masked(np.ones(n), lines, rate) != 0


def sync(mine_env, theirs_env, my_lines, their_lines, expected, pad=10):
    """Where second 0 of my clip is in their recording, searched within expected +- pad (s).
    {offset, confidence, method, lags: {me, them}, sure}. Correlates on onsets (see `onsets`)."""
    lo, hi = expected - pad, expected + pad
    mine, theirs = onsets(mine_env), onsets(theirs_env)
    n = len(mine)

    def lag(lines):
        return best_lag(mine, theirs, lo, hi, keep=_keep(n, lines) if lines is not None else np.ones(n, bool))

    if my_lines and their_lines:
        (me, c_me), (them, c_them) = lag(my_lines), lag(their_lines)
        conf = min(c_me, c_them)
        return {"offset": round((me + them) / 2, 3), "confidence": round(conf, 2), "method": "two voices",
                "lags": {"me": me, "them": them},
                "sure": conf >= SYNC_SURE and -0.05 <= me - them <= MAX_SPLIT}
    if my_lines or their_lines:
        mine_only = bool(my_lines)
        found, conf = lag(my_lines or their_lines)
        return {"offset": found, "confidence": round(conf, 2),
                "method": "one voice (mine)" if mine_only else "one voice (theirs)",
                "lags": {"me": found if mine_only else None, "them": None if mine_only else found},
                "sure": conf >= SYNC_SURE}
    found, conf = lag(None)
    return {"offset": found, "confidence": round(conf, 2), "method": "whole clip",
            "lags": {"me": None, "them": None}, "sure": conf >= SYNC_SURE}
