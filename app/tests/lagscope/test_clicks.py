"""The click detector (analyze.clicks) at 44.1 kHz: a hat the deck itself plays is
no click, however far into the recording; a spike only the master has is one,
at its own time. A "1 ms" frame is 44 samples there (0.998 ms): the old code
put frame i at i ms, looked for the deck's own hat up to tens of ms away and
called every bright hat a click (149 in the rated phase)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "audit"))
import analyze  # noqa: E402

SR = 44100


class Rec:
    def __init__(self, taps):
        self.taps = taps            # name -> (signal, sr, start s)

    def tap(self, name, t0, t1):
        x, sr, start = self.taps[name]
        i0, i1 = max(0, int((t0 - start) * sr)), max(0, int((t1 - start) * sr))
        return x[i0:i1], sr, start + i0 / sr


def _deck(seconds, hats):
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.002, int(seconds * SR))      # quiet bright floor
    for t in hats:
        i = int(t * SR)
        x[i:i + 30] += 0.3 * np.hanning(30) * np.sin(np.arange(30) * 1.14)   # a short 8 kHz hit
    return x


def _halved(x):
    n = len(x) // 2
    return (x[:2 * n:2] + x[1:2 * n:2]) / 2


def test_the_decks_own_hats_are_no_clicks_late_in_the_recording():
    hats = np.arange(20.0, 40.0, 0.4)                 # 20-40 s in: the old code looked 46-92 ms off
    a = _deck(45, hats)
    b = np.zeros_like(a)
    rec = Rec({"master": (a, SR, 0.0), "rawA": (_halved(a), SR / 2, 0.0), "rawB": (_halved(b), SR / 2, 0.0)})
    assert analyze.clicks(rec, 18, 42) == []


def test_a_spike_only_the_master_has_is_one_click_at_its_time():
    a = _deck(45, [])
    m = a.copy()
    i = int(30.0 * SR)
    m[i:i + 3] += [0.4, -0.4, 0.2]
    rec = Rec({"master": (m, SR, 0.0), "rawA": (_halved(a), SR / 2, 0.0), "rawB": (_halved(np.zeros_like(a)), SR / 2, 0.0)})
    found = analyze.clicks(rec, 18, 42)
    assert len(found) == 1 and abs(found[0] - 30.0) < 0.002


def test_a_hat_heard_through_the_masters_latency_is_no_click():
    # the master behind the deck by a lookahead (the old compressor: 6 ms)
    hats = np.arange(20.0, 40.0, 0.4)
    a = _deck(45, hats)
    d = int(0.006 * SR)
    m = np.concatenate([np.zeros(d), a[:-d]])
    rec = Rec({"master": (m, SR, 0.0), "rawA": (_halved(a), SR / 2, 0.0), "rawB": (_halved(np.zeros_like(a)), SR / 2, 0.0)})
    assert analyze.clicks(rec, 18, 42) == []
