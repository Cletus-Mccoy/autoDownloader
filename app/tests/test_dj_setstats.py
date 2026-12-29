"""Resident DJ, measuring a recorded set blind (dj/setstats.py): a synthetic set of three
tracks with a cut and a long bass swap; the track changes, the lengths, the technique, the
band hand-over, the tempo and the summary. Synthetic audio only."""
import numpy as np
import pytest

from dj import setstats

SR = setstats.SAMPLE_RATE
BPM = 120.0
BEAT = 60.0 / BPM
BAR = 4 * BEAT
BARS = 40                               # bars per track


def _track(seed, bars):
    """(low, mid, high) of one track: a kick and a bass note, a chord, noise hats."""
    rng = np.random.default_rng(seed)
    n = int(round(bars * BAR * SR))
    t = np.arange(n) / SR
    low = np.zeros(n)
    kick_hz = 50.0 + 9.0 * seed
    hit = np.arange(int(0.25 * SR)) / SR
    kick = np.sin(2 * np.pi * kick_hz * hit) * np.exp(-hit / 0.06)
    bass_hz = 70.0 + 13.0 * seed
    bass = 0.6 * np.sin(2 * np.pi * bass_hz * hit) * np.exp(-hit / 0.1)
    for k in range(bars * 4):
        i = int(round(k * BEAT * SR))
        low[i:i + len(kick)] += kick[:n - i]
        j = int(round((k + 0.5) * BEAT * SR))
        low[j:j + len(bass)] += bass[:max(0, n - j)]
    root = 220.0 * 2 ** ((3 * seed) % 12 / 12)
    mid = sum(0.2 * np.sin(2 * np.pi * root * r * t) for r in (1.0, 1.26 if seed % 2 else 1.19, 1.5, 2.0 + 0.1 * seed))
    noise = rng.standard_normal(n)
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    centre = 4000.0 + 1500.0 * seed
    spectrum *= np.exp(-0.5 * ((freqs - centre) / 800.0) ** 2)
    high = np.fft.irfft(spectrum, n)
    gate = ((t / BEAT) % 0.5) < 0.12
    high = 0.5 * high / np.abs(high).max() * gate
    return low, mid, high


def _ramp(n_bars, a, b):
    return np.repeat(np.linspace(a, b, n_bars), int(round(BAR * SR)))


@pytest.fixture(scope="module")
def synthetic():
    """A (0-40), a cut into B (40-80+16), a 16-bar bass swap into C (lows swap 8 bars in)."""
    a, b, c = (_track(seed, bars) for seed, bars in ((1, BARS), (2, BARS + 16), (4, BARS + 16)))
    bar = int(round(BAR * SR))
    total = (3 * BARS + 16) * bar
    out = np.zeros(total)
    out[:BARS * bar] += sum(a)[:BARS * bar]
    start_b, start_c = BARS * bar, (2 * BARS) * bar           # C enters under B's last 16 bars
    gain = {"low": np.ones((BARS + 16) * bar), "mid": np.ones((BARS + 16) * bar), "high": np.ones((BARS + 16) * bar)}
    gain["low"][(BARS + 8) * bar:] = 0.0                       # B's lows out on bar 8 of the mix
    gain["mid"][BARS * bar:] = _ramp(16, 1.0, 0.0)
    gain["high"][BARS * bar:] = _ramp(16, 1.0, 0.0)
    out[start_b:start_b + (BARS + 16) * bar] += b[0] * gain["low"] + b[1] * gain["mid"] + b[2] * gain["high"]
    gain_c = {"low": np.ones((BARS + 16) * bar), "mid": np.ones((BARS + 16) * bar), "high": np.ones((BARS + 16) * bar)}
    gain_c["low"][:8 * bar] = 0.0
    gain_c["mid"][:16 * bar] = _ramp(16, 0.0, 1.0)
    gain_c["high"][:16 * bar] = _ramp(16, 0.0, 1.0)
    out[start_c:start_c + (BARS + 16) * bar] += c[0] * gain_c["low"] + c[1] * gain_c["mid"] + c[2] * gain_c["high"]
    beats = np.arange(int(total / SR / BEAT)) * BEAT
    return (0.3 * out).astype(np.float32), beats


def _tracker(beats):
    return lambda signal: (beats.copy(), beats[::4].copy())


@pytest.fixture(scope="module")
def report(synthetic):
    signal, beats = synthetic
    return setstats.measure_set(signal, _tracker(beats), name="synthetic", style="test")


def test_band_edges_are_one_bin_wide_at_least():
    bins, centres = setstats.band_edges()
    assert len(centres) == setstats.N_BANDS and (np.diff(bins) >= 1).all()
    groups = setstats.band_groups(centres)
    assert all(len(groups[k]) >= 4 for k in ("low", "mid", "high"))


def test_two_gains_split_a_bar_into_both_tracks():
    out_ref, in_ref = np.array([4.0, 1.0, 0.0, 2.0]), np.array([0.0, 1.0, 3.0, 2.0])
    rows = np.stack([out_ref, in_ref, 0.5 * out_ref + 0.5 * in_ref, 0.2 * in_ref])
    a, c = setstats._two_gains(rows, out_ref, in_ref)
    assert np.allclose(a, [1, 0, 0.5, 0], atol=1e-9) and np.allclose(c, [0, 1, 0.5, 0.2], atol=1e-9)


def test_technique_names():
    assert setstats.technique({"bars": 1}) == "cut"
    assert setstats.technique({"bars": 16, "low": {"bars": 1, "out_gone": 8}, "high": {"out_gone": 9}}) == "bass_swap"
    assert setstats.technique({"bars": 16, "low": {"bars": 9, "out_gone": 12}, "high": {"out_gone": 4}}) == "filter"
    assert setstats.technique({"bars": 16, "low": {"bars": 9, "out_gone": 12}, "high": {"out_gone": 11}}) == "blend"


def test_the_set_is_read_bar_by_bar(report):
    assert report["bars"] == 3 * BARS + 16 - 1 or report["bars"] == 3 * BARS + 16
    assert abs(report["bpm"][1] - BPM) < 0.5
    assert report["changes_from"] == "blind"


def test_the_cut_is_found_and_called_a_cut(report):
    cut = min(report["transitions"], key=lambda t: abs(t["bar"] - BARS))
    assert abs(cut["bar"] - BARS) <= 1
    assert cut["technique"] == "cut" and cut["bars"] <= 2 and cut["measured"]
    assert cut["tempo_step_pct"] is not None and cut["tempo_step_pct"] < 0.5


def test_the_bass_swap_is_measured(report):
    swap = min(report["transitions"], key=lambda t: abs(t["bar"] - (2 * BARS + 8)))
    assert abs(swap["bar"] - (2 * BARS + 8)) <= 4
    assert swap["technique"] == "bass_swap", swap
    assert 5 <= swap["bars"] <= 18            # linear gains: the incoming passes 15% of the power bars in
    assert swap["low"]["bars"] <= setstats.SWAP_BARS
    assert abs(swap["start_bar"] + swap["low"]["swap"] - (2 * BARS + 8)) <= 1    # the lows change hands on bar 8


def test_known_changes_replace_the_search(synthetic):
    signal, beats = synthetic
    r = setstats.measure_set(signal, _tracker(beats), changes=[BARS * BAR, (2 * BARS + 8) * BAR])
    assert r["changes_from"] == "track list" and r["changes"] == 2
    assert [t["technique"] for t in r["transitions"]] == ["cut", "bass_swap"]


def test_summary_counts_only_measured_transitions(report):
    s = setstats.summary([report])
    assert s["sets"] == 1 and s["measured"] <= s["transitions"]
    assert abs(sum(s["technique"].values()) - 1.0) < 0.02
    assert abs(sum(s["length"].values()) - 1.0) < 0.02
    assert setstats.length_bucket(1) == "1" and setstats.length_bucket(20) == "17-32"


def test_phrase_and_key_helpers():
    assert setstats.on_phrase(16, 0) == (True, True) and setstats.on_phrase(17, 0) == (False, True)
    assert setstats.on_phrase(20, 0) == (False, False) and setstats.on_phrase(3, None) == (None, None)
    assert setstats.key_relation("8A", "8A") == "same" and setstats.key_relation("8A", "9A") == "adjacent"
    assert setstats.key_relation("8A", "8B") == "relative" and setstats.key_relation("8A", "2A") == "clash"
    a_minor = np.zeros(12)
    a_minor[[0, 3, 7]] = (3, 2, 2)            # A, C, E with pitch class 0 = A
    assert setstats.chroma_key(a_minor)[0] in ("8A", "8B")


def test_tempo_steps_find_a_jump():
    bpm = np.concatenate([np.full(20, 150.0), np.full(20, 165.0)])
    assert setstats.tempo_steps(bpm) == [20]
    assert setstats.tempo_steps(np.full(40, 150.0)) == []
