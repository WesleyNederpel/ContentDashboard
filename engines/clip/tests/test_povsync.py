"""povsync: speech-band envelopes and the two-voice sync (synthetic audio, no files)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import povsync  # noqa: E402

SR = povsync.SR
X = 10.37     # true offset: my clip's second 0 is second X in their file
D = 0.15      # Discord delay


def bursts(rng, length, start=0.5):
    """Speech-like bursts: (start, end) pairs of 0.2-0.8 s with 0.3-1.2 s gaps."""
    out, t = [], start
    while True:
        dur = rng.uniform(0.2, 0.8)
        if t + dur > length - 0.5:
            return out
        out.append((t, t + dur))
        t += dur + rng.uniform(0.3, 1.2)


def voice(rng, spans, length):
    """Speech-like noise on the given spans, silence elsewhere: each span is a run of syllables of 0.08-0.25 s
    with their own loudness, as words are (flat noise has no inner structure to sync on)."""
    x = np.zeros(int(length * SR), dtype=np.float32)
    for a, b in spans:
        t = a
        while t < b:
            dur = min(rng.uniform(0.08, 0.25), b - t)
            i, j = int(t * SR), int((t + dur) * SR)
            x[i:j] = rng.normal(0, 0.3 * rng.uniform(0.15, 1.0), j - i)
            t += dur
    return x


def shifted(x, by, length):
    """x placed `by` seconds later in a buffer of `length` s."""
    out = np.zeros(int(length * SR), dtype=np.float32)
    k = int(round(by * SR))
    n = min(len(x), len(out) - k)
    out[k:k + n] = x[:n]
    return out


class Scene:
    """My clip (20 s) and their recording (40 s): me + them in both, with the Discord delay on the far voice."""

    def __init__(self, seed=7, their_noise_only=False):
        rng = np.random.default_rng(seed)
        mine_len, their_len = 20.0, 40.0
        # Disjoint turns: me on even bursts, them on odd ones.
        turns = bursts(rng, 30.0)
        self.me_spans = turns[0::2]
        self.them_spans = turns[1::2]
        me = voice(rng, self.me_spans, 30.0)
        them = voice(rng, self.them_spans, 30.0)
        floor = lambda n: rng.normal(0, 0.003, int(n * SR)).astype(np.float32)  # noqa: E731
        self.mine = (me[:int(mine_len * SR)] + shifted(them, D, mine_len) + floor(mine_len))
        if their_noise_only:
            other = voice(rng, bursts(rng, their_len), their_len)
            self.theirs = other + floor(their_len)
        else:
            self.theirs = shifted(them, X, their_len) + shifted(me, X + D, their_len) + floor(their_len)
        self.my_lines = [(a, b) for a, b in self.me_spans if b < mine_len]
        self.their_lines = [(a + D, b + D) for a, b in self.them_spans if b + D < mine_len]

    def envs(self):
        return povsync.envelope(self.mine), povsync.envelope(self.theirs)


class Envelope(unittest.TestCase):
    def test_envelope_rate_and_constant_input(self):
        rng = np.random.default_rng(1)
        env = povsync.envelope(rng.normal(0, 0.1, SR).astype(np.float32))
        self.assertEqual(len(env), 100)
        for x in (np.zeros(SR, dtype=np.float32), np.full(SR, 0.2, dtype=np.float32), np.zeros(0, np.float32)):
            env = povsync.envelope(x)
            self.assertTrue(np.all(np.isfinite(env)))
            self.assertTrue(np.all(env == 0))

    def test_masked_zeroes_outside_lines(self):
        env = np.ones(300)
        m = povsync.masked(env, [(0.5, 1.0), (2.0, 2.2)])
        self.assertEqual(m[:50].sum(), 0)
        self.assertTrue(np.all(m[50:100] == 1))
        self.assertEqual(m[100:200].sum(), 0)
        self.assertTrue(np.all(m[200:220] == 1))
        self.assertEqual(env.sum(), 300)   # a copy


class Lag(unittest.TestCase):
    def test_best_lag_known_shift(self):
        s = Scene()
        mine, theirs = s.envs()
        on = povsync.onsets(mine)
        keep = povsync.masked(the_ones(len(on)), s.my_lines) != 0
        lag, conf = povsync.best_lag(on, povsync.onsets(theirs), 0.37, 20.37, keep=keep)
        self.assertAlmostEqual(lag, X + D, delta=0.02)
        self.assertGreater(conf, povsync.SYNC_SURE)

    def test_best_lag_nothing_overlaps(self):
        self.assertEqual(povsync.best_lag(np.zeros(100), np.ones(100), 2.0, 3.0), (2.0, 0.0))


class Sync(unittest.TestCase):
    def test_sync_two_voices_averages_discord_delay(self):
        s = Scene()
        r = povsync.sync(*s.envs(), s.my_lines, s.their_lines, expected=X - 1.2)
        self.assertEqual(r["method"], "two voices")
        self.assertAlmostEqual(r["offset"], X, delta=0.02)
        self.assertAlmostEqual(r["lags"]["me"], X + D, delta=0.02)
        self.assertAlmostEqual(r["lags"]["them"], X - D, delta=0.02)
        self.assertTrue(r["sure"])

    def test_sync_one_voice_is_biased_and_flagged(self):
        s = Scene()
        r = povsync.sync(*s.envs(), s.my_lines, [], expected=X)
        self.assertEqual(r["method"], "one voice (mine)")
        self.assertAlmostEqual(r["offset"], X + D, delta=0.02)
        self.assertEqual(r["lags"], {"me": r["offset"], "them": None})
        r = povsync.sync(*s.envs(), [], s.their_lines, expected=X)
        self.assertEqual(r["method"], "one voice (theirs)")
        self.assertAlmostEqual(r["offset"], X - D, delta=0.02)

    def test_sync_noise_only_is_unsure(self):
        s = Scene(their_noise_only=True)
        r = povsync.sync(*s.envs(), s.my_lines, s.their_lines, expected=X)
        self.assertFalse(r["sure"])
        r = povsync.sync(*s.envs(), [], [], expected=X)
        self.assertFalse(r["sure"])

    def test_sync_lags_too_far_apart_unsure(self):
        s = Scene()
        mine, _ = s.envs()
        r = povsync.sync(mine, _split(s), s.my_lines, s.their_lines, expected=X)
        self.assertGreater(abs(r["lags"]["me"] - r["lags"]["them"]), 1.5)
        self.assertFalse(r["sure"])

    def test_sync_whole_clip_without_lines(self):
        s = Scene()
        r = povsync.sync(*s.envs(), [], [], expected=X)
        self.assertEqual(r["method"], "whole clip")
        self.assertEqual(r["lags"], {"me": None, "them": None})
        self.assertLess(abs(r["offset"] - X), 0.2)


def the_ones(n):
    return np.ones(n)


def _split(scene):
    """Their recording's envelope with their voice 2 s later than my voice's position implies."""
    rng = np.random.default_rng(3)
    floor = rng.normal(0, 0.003, int(40 * SR)).astype(np.float32)
    me = voice(rng, scene.me_spans, 30.0)
    them = voice(rng, scene.them_spans, 30.0)
    audio = shifted(them, X + 2.0, 40.0) + shifted(me, X + D, 40.0) + floor
    return povsync.envelope(audio)


if __name__ == "__main__":
    unittest.main()
