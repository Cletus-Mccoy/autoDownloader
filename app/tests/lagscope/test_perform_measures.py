"""perform_measures on synthetic signals: an echo repeat off by a known amount, gate edges off by a known
amount, a tail that ends, clipping counts, the plan summary. Runs with pytest or as a plain script."""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perform_measures as pm  # noqa: E402

SR = 24000.0
BS = 0.5                     # 120 BPM


class FakeBase:
    def __init__(self, taps, dur):
        self.taps = taps
        self.t = np.arange(0, dur, 0.05)

    def series(self, name):
        if name == "t":
            return self.t
        if name.startswith("fader"):
            return np.zeros(len(self.t))
        return np.full(len(self.t), np.nan)


def _bursts(n, starts, ms=8, seed=1):
    x = np.zeros(n)
    rng = np.random.default_rng(seed)
    w = int(SR * ms / 1000)
    for s in starts:
        i = int(round(s * SR))
        if 0 <= i < n - w:
            x[i:i + w] += rng.standard_normal(w) * np.hanning(w)
    return x


def _rec(typ, t0, beats, tail, p):
    return {"deck": "A", "type": typ, "unit": "beat", "t0": t0, "t1": t0 + beats * BS, "tailEnd": t0 + (beats + tail) * BS,
            "beats": beats, "tail": tail, "beatSec": BS, "p": p, "dropped": False}


def test_echo_repeat_error():
    dur, t0, err = 20.0, 4.0, 0.0006
    n = int(dur * SR)
    beats = np.arange(t0, t0 + 4 * BS, BS) + 0.13            # off-beat hits so a whole-beat lag is not a match
    xin = _bursts(n, beats)
    d = 0.75 * BS + err
    wet = np.zeros(n)
    k = int(round(d * SR))
    wet[k:] = 0.5 * xin[:-k]
    wet[int((t0 + 6 * BS) * SR):] = 0                         # the tail ends after 2 beats
    master = xin + wet
    B = FakeBase({"fxinA": (xin, SR, 0.0), "fxoutA": (xin + wet, SR, 0.0), "master": (master, SR, 0.0)}, dur)
    raw = {"fx": [_rec("echo", t0, 4, 2, {"beat": 0.75})], "windows": []}
    r = pm.fx_measures(B, raw, {})[0]
    assert abs(r["repeat_error_ms"] - err * 1000) < 0.1, r
    assert r["tail_after_end_db"] < -60, r


def test_gate_edges():
    dur, t0, shift = 12.0, 2.0, 0.0003
    n = int(dur * SR)
    tt = np.arange(n) / SR
    xin = np.random.default_rng(2).standard_normal(n) * 0.3
    step, duty = 0.25 * BS, 0.5
    ph = ((tt - t0 - shift) / step) % 1.0
    g = np.where((tt >= t0) & (tt < t0 + 4 * BS), (ph < duty).astype(float), 1.0)
    xout = xin * g
    B = FakeBase({"fxinA": (xin, SR, 0.0), "fxoutA": (xout, SR, 0.0), "master": (xout, SR, 0.0)}, dur)
    raw = {"fx": [_rec("gate", t0, 4, 0, {"step": 0.25, "duty": duty})], "windows": []}
    r = pm.fx_measures(B, raw, {})[0]
    ge = r["gate_edges"]
    assert ge["n"] >= 20, ge
    assert abs(ge["median_ms"] - shift * 1000) < 0.4 and ge["max_abs_ms"] < 1.0, ge


def test_clipping():
    raw = {"peaks": {"out": [0, 0.5, 2048, 1.0, 4096, 0.2], "masterIn": [0, 0.95]}}
    c = pm.clipping(raw)
    assert c["out"]["over_0999"] == 1 and c["masterIn"]["over_minus1dbfs"] == 1


def test_perform_summary():
    plan = {"minutes": 30, "tracks": [
        {"track_id": 1, "effects": [{"type": "echo"}], "layers": [{"id": "L1", "role": "tool", "at": 10, "until": 40},
                                                                  {"id": "L2", "role": "acapella", "at": 20, "until": 50}],
         "key_shift": 1, "transition": {"style": "techno", "technique": "echo_out", "shape": "double_drop",
                                        "effects": [{"type": "echo"}, {"type": "reverb"}],
                                        "tricks": [{"name": "scratch"}]}},
        {"track_id": 2, "jumps": [{"at": 1, "to": 0}], "transition": {"style": "techno"}}]}
    s = pm.perform_summary({"plansSeen": [{"plan": plan}]})
    assert s["hours"] == 0.5 and s["double_drops"] == 1 and s["scratches"] == 1 and s["key_shifts"] == 1 and s["jumps"] == 1
    assert s["per_hour"]["echo"] == 6.0 and s["per_hour"]["four_deck"] == 2.0, s["per_hour"]
    assert s["effect_repeats_in_a_row"] == 1


def test_pitch_at():
    raw = {"pitch": [[1.0, "A", 1], [5.0, "A", 2], [3.0, "B", -1]]}
    assert pm.pitch_at(raw, "A", 4.0) == 1 and pm.pitch_at(raw, "A", 6.0) == 2 and pm.pitch_at(raw, "B", 2.0) == 0


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("perform_measures tests ok")
