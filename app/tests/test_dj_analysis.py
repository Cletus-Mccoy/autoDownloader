"""Resident DJ track analysis: the beat-grid logic on made-up numbers, then a
synthetic track through essentia, the store, the batch runner, the nightly
step and the read-only API."""
import importlib
import json
import sys

import numpy as np
import pytest

from dj import analysis, beats as djbeats
from dj.analysis import (build_grid, camelot, camelot_compatible, downbeat_indices, frame_rms,
                         pick_phrase_offset, sections, tempo_from_beats)
from dj.store import Store


# ── Camelot ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key, scale, code", [
    ("C", "major", "8B"), ("A", "minor", "8A"), ("B", "major", "1B"), ("Ab", "minor", "1A"),
    ("G#", "minor", "1A"), ("Db", "major", "3B"), ("F#", "minor", "11A"), ("E", "major", "12B"),
])
def test_camelot_codes(key, scale, code):
    assert camelot(key, scale) == code


def test_camelot_unknown_is_none():
    assert camelot("H", "major") is None and camelot("", "minor") is None


def test_camelot_neighbours_mix_and_others_do_not():
    assert camelot_compatible("8A", "8A")
    assert camelot_compatible("8A", "9A") and camelot_compatible("12B", "1B")
    assert camelot_compatible("8A", "8B")
    assert not camelot_compatible("8A", "10A")
    assert not camelot_compatible("8A", "9B")
    assert not camelot_compatible(None, "8A")


# ── beat grid ────────────────────────────────────────────────────────────
def _beats(n, bpm=128.0, start=0.3):
    return start + np.arange(n) * 60.0 / bpm


def _track(phase=2, n_bars=96, intro=16, outro=16, phrase_offset=0):
    """Beats, downbeats (starting at beat `phase`) and per-beat energy for a
    track with a quiet intro and outro and a new part every 8 bars."""
    n = phase + n_bars * 4
    beats = _beats(n)
    downbeats = beats[phase::4][:n_bars]
    bar_level = np.full(n_bars, 1.0)
    bar_level[:intro] = 0.3
    bar_level[n_bars - outro:] = 0.3
    for b in range(n_bars):
        bar_level[b] *= 1.0 + 0.15 * (((b - phrase_offset) // 8) % 2)
    energy = np.full(n, 0.3)
    for b in range(n_bars):
        energy[phase + 4 * b: phase + 4 * b + 4] = bar_level[b]
    return beats, downbeats, energy


def test_tempo_from_beats_is_finer_than_the_frame_grid():
    beats = np.round(_beats(200, bpm=124.0) * 50) / 50       # the tracker's 20 ms frames
    assert tempo_from_beats(beats) == pytest.approx(124.0, abs=0.3)
    assert tempo_from_beats([0.0, 0.5, 1.0]) == pytest.approx(120.0)
    assert tempo_from_beats([1.0]) == 0.0


def test_downbeat_indices_and_regularity():
    beats = _beats(40)
    idx, regular = downbeat_indices(beats, beats[1::4] + 0.004)
    assert list(idx[:3]) == [1, 5, 9] and regular == 1.0
    odd = np.concatenate([beats[0:12:4], beats[11:40:3]])     # a meter change
    assert downbeat_indices(beats, odd)[1] < 0.5
    assert downbeat_indices(beats, [])[1] == 0.0


# ── beat repair and regular 4/4 bars ────────────────────────────────────
def test_repair_drops_made_up_beats_and_fills_missed_ones():
    clean = list(_beats(64))
    messy = clean[:10] + [clean[10] + 0.12] + clean[10:30] + clean[31:]     # a hi-hat beat in, a beat missed
    fixed = analysis.repair_beats(sorted(messy))
    assert len(fixed) == len(clean)
    assert np.allclose(fixed, clean, atol=0.01)
    assert analysis.repair_beats(clean) == pytest.approx(clean)


def _downbeat_steps(idx):
    return set(np.diff(idx).tolist())


def test_noisy_model_downbeats_become_every_fourth_beat():
    beats = _beats(256)
    rng = np.random.default_rng(1)
    true = list(range(2, 256, 4))
    noise = sorted(set(rng.choice(256, 40, replace=False).tolist()))
    model = sorted(set([i for i in true if rng.random() < 0.7] + noise))  # 30% missed, 40 made up
    idx, trust = analysis.regular_downbeat_indices(beats, beats[model])
    assert list(idx) == true
    assert _downbeat_steps(idx) == {4}
    assert 0.5 < trust < 0.9
    assert downbeat_indices(beats, beats[model])[1] < 0.5                 # the old measure: untrusted


def test_the_real_messy_techno_pattern():
    # Model downbeats (beat indices) of a real techno track (1311, confidence 0.28): runs of
    # clean bars, runs on every second beat, and a few strays.
    model = [1, 5, 9, 13, 17, 21, 25, 29, 33, 37, 41, 45, 49, 53, 57, 58, 61, 62, 65, 66, 69, 70, 74, 78, 82, 86, 90,
             94, 98, 102, 106, 110, 114, 118, 119, 122, 123, 126, 127, 131, 135, 137, 138, 139, 141, 143, 144, 145,
             148, 149, 152, 153, 157, 161, 165, 169, 173, 177, 181, 185, 189, 193, 197, 201, 205, 207, 209, 211, 213,
             215, 217, 219, 221, 223, 225, 227, 229, 231, 233, 237, 245, 248, 249, 252, 256, 257, 260, 264, 268, 272,
             276, 277, 280, 281, 284, 285, 288, 289, 290, 292, 293, 296, 297, 300, 301, 304, 305, 308, 309, 312, 313]
    beats = _beats(320)
    idx, trust = analysis.regular_downbeat_indices(beats, beats[model])
    _, old = downbeat_indices(beats, beats[model])
    assert old < 0.5 and trust > 0.6
    steps = np.diff(idx)
    assert np.mean(steps == 4) > 0.95                                     # bars, not 3.1 beats per downbeat
    changes = [k for k in range(1, len(steps)) if steps[k] != 4]
    assert all(b - a >= analysis.SEGMENT_BARS - 1 for a, b in zip(changes, changes[1:]))


def test_a_real_phase_shift_is_followed_but_not_more_than_every_8_bars():
    beats = _beats(256)
    model = list(range(0, 128, 4)) + list(range(129, 256, 4))             # a beat dropped in a breakdown at 128
    idx, trust = analysis.regular_downbeat_indices(beats, beats[model])
    assert list(idx[:32]) == list(range(0, 128, 4)) and list(idx[-31:]) == list(range(133, 256, 4))
    assert trust == 1.0
    blip = list(range(0, 256, 4))
    blip[20:22] = [81, 85]                                                # two odd downbeats: noise, not a shift
    idx, _ = analysis.regular_downbeat_indices(beats, beats[blip])
    assert list(idx) == list(range(0, 256, 4))


def test_energy_lifts_decide_when_the_model_has_no_downbeats():
    beats, _, energy = _track(phase=3, n_bars=64, intro=16, outro=8)
    idx, trust = analysis.regular_downbeat_indices(beats, [], energy)
    assert idx[0] % 4 == 3 and trust == 0.0


def test_a_waltz_keeps_the_model_bars():
    beats = _beats(240)
    model = beats[0::3]
    idx, regular = analysis.regular_downbeat_indices(beats, model)
    assert _downbeat_steps(idx) == {3}
    assert regular < 0.5                     # not trusted for mixing with 4/4 tracks (the old measure)


def test_build_grid_repairs_and_regularises_a_messy_grid():
    beats, downbeats, energy = _track(phase=1, n_bars=96, intro=16, outro=16)
    model = np.concatenate([downbeats[:40], beats[162:200:2], downbeats[50:]])   # 19 bars of a lost model
    split = np.sort(np.append(beats, beats[100] + 0.1))                   # and one split beat
    energy_split = np.insert(energy, 101, energy[100])
    grid = build_grid(split, model, energy_split, float(beats[-1] + 0.5))
    assert len(grid["beats"]) == len(beats)
    assert grid["downbeats"] == [round(float(b), 4) for b in beats[1::4]]
    assert grid["intro_end"] == round(float(beats[1 + 16 * 4]), 4)
    assert grid["downbeat_confidence"] > 0.8


def _clicks(times, sr=44100, duration=None):
    duration = duration or float(max(times)) + 1.0
    audio = np.zeros(int(sr * duration))
    for t in times:
        i = int(round(t * sr))
        audio[i:i + 300] += np.exp(-np.arange(min(300, len(audio) - i)) / 60.0)
    return audio


@pytest.mark.parametrize("offset_ms", [-25, -12, 0, 9, 17, 28])
def test_refine_beats_finds_a_known_offset(offset_ms):
    grid = _beats(128)                                  # the model's 20 ms-frame beats
    onsets = analysis.onset_envelope(_clicks(grid + offset_ms / 1000.0))
    refined = analysis.refine_beats(grid, onsets)
    assert np.abs(refined - (grid + offset_ms / 1000.0)).max() < 0.002
    framed = analysis.refine_beats(np.round(grid * 50) / 50, onsets)       # the 20 ms frame jitter stays per beat
    assert abs(np.mean(framed - grid) * 1000 - offset_ms) <= 2


def test_refine_beats_follows_a_slow_drift_and_leaves_no_onsets_alone():
    grid = _beats(256)
    drift = np.linspace(-0.015, 0.02, len(grid))          # the real onsets drift 35 ms over the track
    refined = analysis.refine_beats(grid, analysis.onset_envelope(_clicks(grid + drift)))
    assert np.abs(refined - (grid + drift)).max() < 0.008
    quiet = analysis.refine_beats(grid, (1000.0, np.zeros(int(grid[-1] * 1000) + 100)))
    assert np.allclose(quiet, grid)


def test_build_grid_stores_refined_beats_and_downbeats():
    beats, downbeats, energy = _track(phase=0, n_bars=64, intro=8, outro=8)
    onsets = analysis.onset_envelope(_clicks(beats + 0.018))
    grid = build_grid(beats, downbeats, energy, float(beats[-1] + 0.5), onsets=onsets)
    assert np.abs(np.array(grid["beats"]) - (beats + 0.018)).max() < 0.004
    assert grid["downbeats"][0] == pytest.approx(beats[0] + 0.018, abs=0.004)


# ── kick-locked grid ─────────────────────────────────────────────────────
SR = 44100


def _kick(sr=SR, hard=False):
    """A dance-music kick: a pitch sweep (909-ish) or a distorted long one. Its
    first sample is where it starts: the moment a beat should stand for."""
    t = np.arange(int(0.25 * sr)) / sr
    f = (45 + 150 * np.exp(-t / 0.02)) if hard else (50 + 110 * np.exp(-t / 0.03))
    y = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t / (0.2 if hard else 0.12))
    return np.tanh(3 * y) / np.tanh(3) if hard else y


def _kick_track(times, duration, hard=False, seed=3, kicks_from=None):
    """Kicks starting at `times` (sub-sample), offbeat hats, a bass line and noise.
    kicks_from: a mask of which beats get a kick (a breakdown leaves some out)."""
    rng = np.random.default_rng(seed)
    n = int(duration * SR)
    audio = 0.01 * rng.standard_normal(n)
    k = _kick(hard=hard)
    for j, tk in enumerate(times):
        if kicks_from is not None and not kicks_from[j]:
            continue
        s = tk * SR
        i, frac = int(np.floor(s)), s - np.floor(s)
        kk = (1 - frac) * k + frac * np.concatenate([[0.0], k[:-1]])     # sub-sample start
        m = min(len(kk), n - i)
        audio[i:i + m] += 0.7 * kk[:m]
    beat = float(np.median(np.diff(times)))
    for tk in times:
        h = int((tk + beat / 2) * SR)
        if h + 2000 < n:
            audio[h:h + 2000] += 0.08 * rng.standard_normal(2000) * np.exp(-np.arange(2000) / 300)
    t = np.arange(n) / SR
    last = np.asarray(times)[np.clip(np.searchsorted(times, t) - 1, 0, len(times) - 1)]
    audio += 0.1 * np.sin(2 * np.pi * 55 * t) * (((t - last) / beat % 1.0) > 0.4)    # an offbeat bass, on the beats
    return audio


def _tracker_beats(true, seed=5, bias=0.012):
    """What Beat This gives: the beats on its 20 ms frames (10 ms steps after its
    peak merging), a constant offset and some extra jitter."""
    rng = np.random.default_rng(seed)
    return np.round((true + bias + rng.uniform(-0.006, 0.006, len(true))) * 100) / 100


@pytest.mark.parametrize("hard", [False, True])
def test_lock_grid_lands_on_sub_sample_kicks(hard):
    rng = np.random.default_rng(11)
    true = 0.4 + np.arange(200) * 60 / 128.0 + rng.uniform(0, 1 / SR)
    audio = _kick_track(true, true[-1] + 1.0, hard=hard)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    err = (grid - true) * 1000
    assert np.percentile(np.abs(err), 95) < 1.5
    assert np.percentile(np.abs(err - np.median(err)), 95) < 0.3        # no jitter left
    assert info["grid_confidence"] > 0.9 and info["grid_error_ms"] < 1.0


def test_lock_grid_on_a_distorted_sidechained_kick_with_the_tempo_off():
    # hard techno: a distorted long kick, a loud bass ducked by it that swells
    # back over 80 ms, and a tracker grid whose tempo is 0.3% off within each
    # 8 bars (a 40 ms ramp, then back), as v2's windows were
    rng = np.random.default_rng(2)
    true = 0.5 + np.arange(480) * 60 / 145.0
    duration = true[-1] + 1.0
    audio = _kick_track(true, duration, hard=True)
    t = np.arange(len(audio)) / SR
    since = t - true[np.clip(np.searchsorted(true, t) - 1, 0, len(true) - 1)]
    audio += 0.5 * np.sin(2 * np.pi * 49 * t) * (1 - np.exp(-np.maximum(since, 0) / 0.08))
    audio += 0.02 * rng.standard_normal(len(audio))
    ramp = 0.003 * (np.arange(len(true)) % 32) * 60 / 145.0
    tracker = _tracker_beats(true + ramp - 0.02)
    grid, info = analysis.lock_grid(tracker, audio)
    err = (grid - true) * 1000
    assert np.percentile(np.abs(err), 95) < 2.0
    assert abs(np.median(err[:64]) - np.median(err[-64:])) < 0.5          # no drift
    assert grid is not None and info["grid_error_ms"] < 1.0
    assert analysis.tempo_from_beats(grid) == pytest.approx(145.0, abs=0.01)


def test_a_lock_that_does_not_settle_is_marked_ambiguous(monkeypatch):
    """The lock is a fixed point: fitted again beat by beat it stays (grid_ambiguous_ms None). A grid
    that moves ~87 ms on the next fit (two hits a beat, the fit taking one, then the other) is kept
    but marked: no confidence, its error at least the move."""
    true = 0.4 + np.arange(200) * 60 / 150.0
    audio = _kick_track(true, true[-1] + 1.0)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    assert info["grid_ambiguous_ms"] is None and info["grid_confidence"] > 0.9
    assert analysis.settle_ms(grid, audio) < 0.5
    monkeypatch.setattr(analysis, "settle_ms", lambda *a, **k: 86.9)
    flipped, info = analysis.lock_grid(_tracker_beats(true), audio)
    assert np.allclose(flipped, grid)
    assert info["grid_ambiguous_ms"] == 86.9 and info["grid_confidence"] == 0.0 and info["grid_error_ms"] >= 86.9


def test_a_layered_kick_is_placed_on_its_click():
    # a click, and the sub body 12 ms later: the beat is the click
    true = 0.4 + np.arange(200) * 60 / 130.0
    audio = _kick_track(true + 0.012, true[-1] + 1.0)
    click = 0.5 * np.random.default_rng(4).standard_normal(300) * np.exp(-np.arange(300) / 100)   # one sample, every kick
    for tk in true:
        i = int(round(tk * SR))
        audio[i:i + 300] += click
    grid, _info = analysis.lock_grid(_tracker_beats(true), audio)
    assert abs(np.median(grid - true)) * 1000 < 1.5


def test_lock_grid_follows_a_wandering_tempo_and_removes_the_frame_jitter():
    # tempo swings 124 -> 127 -> 124 bpm over the track, like a live-played or old disco record
    n = 640
    period = 60 / (125.5 + 1.5 * np.sin(np.linspace(0, 2 * np.pi, n)))
    true = 0.5 + np.concatenate([[0.0], np.cumsum(period[:-1])])
    audio = _kick_track(true, true[-1] + 1.0)
    tracker = _tracker_beats(true)
    grid, info = analysis.lock_grid(tracker, audio)
    err = np.abs(grid - true) * 1000
    assert np.abs(tracker - true).max() * 1000 > 15          # the tracker's grid is off by far more
    assert np.percentile(err, 95) < 1.5 and err.max() < 3.0
    assert info["grid_confidence"] > 0.9 and info["grid_error_ms"] < 1.5
    # no slow drift: the first and the last minute sit equally on the kicks
    assert abs(np.median((grid - true)[:120]) - np.median((grid - true)[-120:])) * 1000 < 0.5


def test_lock_grid_bridges_a_breakdown_without_kicks():
    true = 0.5 + np.arange(384) * 60 / 126.0
    played = np.ones(len(true), dtype=bool)
    played[160:224] = False                                   # 16 bars without a kick (hats and bass go on)
    audio = _kick_track(true, true[-1] + 1.0, kicks_from=played)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    err = np.abs(grid - true) * 1000
    assert np.percentile(err[played], 95) < 1.5
    assert err[~played].max() < 6.0


def test_an_intro_without_kicks_goes_on_at_the_tracks_tempo_not_the_trackers():
    # an intro of 32 beats without the kick, where the tracker drifted to a
    # slower tempo: the grid carries the track's own tempo into it, and the
    # first kicks after it are not bent towards the tracker
    true = 0.5 + np.arange(320) * 0.4
    played = np.arange(len(true)) >= 32
    audio = _kick_track(true, true[-1] + 1.0, kicks_from=played)
    tracker = _tracker_beats(true)
    tracker[:32] = tracker[32] - (32 - np.arange(32)) * 0.405        # 148.1 bpm guesses
    grid, info = analysis.lock_grid(tracker, audio)
    err = np.abs(grid - true) * 1000
    assert np.percentile(err[32:], 99) < 1.0
    assert err[:32].max() < 2.0
    assert info["grid_error_ms"] < 1.0 and info["grid_off_spans"] == []


def test_local_error_shows_a_stretch_on_its_own_timing():
    residual = np.full(320, 0.0001)
    residual[::3] = np.nan
    residual[40:60] = 0.012                   # 20 beats 12 ms off, too few for the 90th percentile
    assert np.nanpercentile(np.abs(residual), 90) * 1000 < 0.2
    assert analysis.local_error_ms(residual) == pytest.approx(12.0, abs=0.5)
    assert analysis.local_error_ms(np.full(320, np.nan)) == 0.0
    times = np.arange(320) * 0.5
    spans = analysis.off_spans(times, residual)
    assert len(spans) == 1
    start, end, ms = spans[0]
    assert start <= times[40] and end >= times[59] and end - start < 20 and ms == pytest.approx(-12.0, abs=0.5)
    assert analysis.off_spans(times, np.full(320, 0.0001)) == []


def test_the_attack_does_not_depend_on_where_the_tracker_put_the_beat():
    # a clear kick, then a softer hit of its own 60 ms later (a second
    # resting point for the attack): started from beats on the soft hit, on
    # the kick or before it, the attack lands on the kick every time
    true = 0.5 + np.arange(256) * 60 / 144.0
    audio = _kick_track(true, true[-1] + 1.0, hard=True)
    soft = 0.35 * _kick(hard=True)
    for tk in true + 0.06:
        i = int(tk * SR)
        m = min(len(soft), len(audio) - i)
        audio[i:i + m] += soft[:m]
    for start in (true + 0.06, true + 0.035, true, true - 0.02):
        att, spread = analysis._settled_attack(audio, start, SR)
        assert att is not None
        assert abs((start[0] + att) - true[0]) * 1000 < 2.0, start[0] - true[0]


def _boom_bap(true, seed=11):
    """Hip hop bars on the beats `true` (4 per bar): a soft kick on 1 and on
    the swung 'and' of 2, a loud snare on 2 and 4, swung hats, a sample loop."""
    rng = np.random.default_rng(seed)
    n = int((true[-1] + 1.0) * SR)
    audio = 0.01 * rng.standard_normal(n)
    kick = 0.3 * _kick()
    snare = rng.standard_normal(5000) * np.exp(-np.arange(5000) / 900) * 0.5
    hat = rng.standard_normal(1500) * np.exp(-np.arange(1500) / 200) * 0.06
    beat = float(np.median(np.diff(true)))
    def put(sound, t):
        i = int(round(t * SR))
        m = min(len(sound), n - i)
        if i >= 0 and m > 0:
            audio[i:i + m] += sound[:m]
    for b in range(0, len(true) - 3, 4):
        t1, t2, t3, t4 = true[b:b + 4]
        put(kick, t1)
        put(kick, t2 + 0.62 * beat)                     # the swung 'and' of 2
        put(snare, t2)
        put(snare, t4)
        for t in (t1, t2, t3, t4):
            put(hat, t)
            put(hat, t + 0.62 * beat)
    t = np.arange(n) / SR
    audio += 0.05 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * t / (4 * beat)))
    return audio


def test_lock_grid_locks_hip_hop_on_its_bars():
    true = 0.4 + np.arange(256) * 60 / 90.0
    audio = _boom_bap(true)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    assert grid is not None, info
    err = np.abs(grid - true) * 1000
    assert np.percentile(err, 95) < 2.0
    assert info["grid_error_ms"] < 2.0 and info["grid_confidence"] >= 0.45
    # the bar template on its own also puts every quarter on the grid
    fit = analysis.fit_to_sound(_tracker_beats(true), audio, SR, group=analysis.BAR_GROUP)
    bars = fit["beat_grid"] + fit["attack"]
    assert np.percentile(np.abs(bars - true) * 1000, 95) < 2.0
    assert np.mean(np.isfinite(fit["residual"])) > 0.9


def test_bar_lock_refuses_beats_that_drift_inside_the_bar():
    # a live drummer whose quarters wander 8-15 ms inside each bar: no bar
    # template fits every bar, and no grid is claimed
    true = 0.4 + np.arange(256) * 60 / 90.0
    rng = np.random.default_rng(2)
    played = true + rng.normal(0, 0.012, len(true))
    audio = _boom_bap(played)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    assert grid is None or info["grid_error_ms"] > 3.0


def test_a_grid_folded_from_the_onsets_ignores_the_trackers_slips():
    # soft house kicks at a steady 124 bpm; the tracker's beats sit on 20 ms
    # frames, jitter by up to 40 ms and slip by 120 ms for whole stretches
    true = 0.37 + np.arange(400) * 60 / 124.0
    audio = _kick_track(true, true[-1] + 1.0)
    rng = np.random.default_rng(8)
    rough = true + rng.uniform(-0.04, 0.04, len(true))
    rough[60:110] += 0.12
    rough[250:300] -= 0.12
    rough = np.sort(np.round(rough / 0.02) * 0.02)
    straight = analysis.straight_beats(rough, audio)
    assert straight is not None
    k = np.clip(np.searchsorted(true, straight), 1, len(true) - 1)
    assert np.percentile(np.minimum(np.abs(straight - true[k]), np.abs(straight - true[k - 1])), 95) * 1000 < 5.0
    grid, info = analysis.lock_grid(rough, audio)
    assert grid is not None, info
    near = true[np.clip(np.searchsorted(true, grid), 1, len(true) - 1)]
    prev = true[np.clip(np.searchsorted(true, grid) - 1, 0, len(true) - 1)]
    err = np.minimum(np.abs(grid - near), np.abs(grid - prev)) * 1000
    assert np.percentile(err, 95) < 1.5 and info["grid_error_ms"] < 2.0


def test_a_loosely_played_track_is_on_its_kicks_or_says_it_may_not_be():
    # kicks scattered 2.5 ms around a steady grid (a played drum machine):
    # either the grid sits on them or its error says it may not
    true = 0.5 + np.arange(320) * 60 / 124.0
    rng = np.random.default_rng(6)
    audio = _kick_track(true + rng.normal(0, 0.0025, len(true)), true[-1] + 1.0)
    grid, info = analysis.lock_grid(_tracker_beats(true), audio)
    assert grid is None or np.median(np.abs(grid - true)) * 1000 < 2.0 or info["grid_error_ms"] > 3.0
    if grid is not None and info["grid_error_ms"] <= 3.0:
        assert np.median(np.abs(grid - true)) * 1000 < 2.0


def test_no_straight_grid_without_a_steady_pulse():
    rng = np.random.default_rng(1)
    audio = 0.1 * rng.standard_normal(SR * 60)
    assert analysis.straight_beats(0.5 + np.arange(100) * 0.5, audio) is None


def test_lock_grid_gives_up_without_a_beat():
    t = np.arange(int(60 * SR)) / SR
    pad = 0.2 * np.sin(2 * np.pi * 220 * t) + 0.01 * np.random.default_rng(1).standard_normal(len(t))
    grid, info = analysis.lock_grid(_beats(120, bpm=120), pad)
    assert grid is None and info["grid_confidence"] == 0.0


def test_kicktime_grid_offsets_measure_bias_jitter_and_drift():
    from dj import kicktime
    true = 0.5 + np.arange(400) * 60 / 140.0
    audio = _kick_track(true, true[-1] + 1.0, hard=True)
    late = true + 0.010 + np.random.default_rng(3).uniform(-0.004, 0.004, len(true))
    got = kicktime.grid_offsets(audio, late)
    assert got["median_ms"] == pytest.approx(10.0, abs=1.5) and 3.0 < got["iqr_ms"] < 5.0
    assert abs(got["drift_ms_per_min"]) < 0.5
    slow = true[0] + (true - true[0]) * 1.003                 # tempo 0.3% off: the grid drifts late
    real = kicktime.real_beats(audio, true)
    drift = kicktime.grid_offsets(audio, slow, real=real)
    assert drift["drift_ms_per_8_bars"] == pytest.approx(0.003 * 32 * 60 / 140.0 * 1000, rel=0.15)


def test_kicktime_measures_hip_hop_bar_by_bar():
    # beats that differ (soft kick, swung kick, loud snare) match only as whole
    # bars: kicktime then measures the bar starts, as lock_grid locks them
    from dj import kicktime
    true = 0.4 + np.arange(256) * 60 / 90.0
    audio = _boom_bap(true)
    late = true + 0.004
    got = kicktime.grid_offsets(audio, late)
    assert got is not None and abs(got["median_ms"] - 4.0) < 1.0
    tpl = kicktime.track_template(audio, true)
    assert tpl is not None and tpl["group"] == analysis.BAR_GROUP


def test_kicktime_finds_each_decks_beats_in_a_mix_with_its_own_template():
    from dj import kicktime
    a = 0.5 + np.arange(240) * 60 / 140.0
    b = a + 0.015                                             # deck B 15 ms late: a flam
    track_a = _kick_track(a, a[-1] + 1.0, hard=True, seed=1)
    track_b = _kick_track(b, b[-1] + 1.0, hard=False, seed=2)
    n = min(len(track_a), len(track_b))
    mix = 0.6 * track_a[:n] + 0.6 * track_b[:n]
    ta = kicktime.track_template(track_a, a)
    tb = kicktime.track_template(track_b, b)
    got_a, _ = kicktime.find_beats(mix, SR, ta, a[10:200])
    got_b, _ = kicktime.find_beats(mix, SR, tb, a[10:200])     # expected on A's grid: B is found 15 ms late
    flam = np.nanmedian(got_b - got_a) * 1000
    assert flam == pytest.approx(15.0, abs=1.5)


def test_build_grid_with_audio_puts_beats_and_downbeats_on_the_kicks():
    beats, downbeats, energy = _track(phase=0, n_bars=64, intro=8, outro=8)
    audio = _kick_track(beats + 0.0071, float(beats[-1] + 1.0))
    grid = build_grid(_tracker_beats(beats), downbeats, energy, float(beats[-1] + 1.0), audio=audio)
    want = beats + 0.0071
    assert np.abs(np.array(grid["beats"]) - want).max() < 0.002
    assert grid["downbeats"][0] == pytest.approx(want[0], abs=0.002)
    assert grid["grid_confidence"] > 0.9 and grid["grid_error_ms"] < 2.0
    assert grid["bpm"] == pytest.approx(128, abs=0.01)


def test_build_grid_without_audio_reports_no_grid_confidence():
    beats, downbeats, energy = _track(phase=0, n_bars=32, intro=4, outro=4)
    grid = build_grid(beats, downbeats, energy, float(beats[-1] + 0.5))
    assert grid["grid_confidence"] is None and grid["grid_error_ms"] is None


def test_regrid_relocks_a_stored_v2_analysis_without_the_tracker():
    beats, downbeats, energy = _track(phase=0, n_bars=48, intro=8, outro=8)
    duration = float(beats[-1] + 1.0)
    v2 = build_grid(_tracker_beats(beats), downbeats, energy, duration)       # what v2 stored
    v2.update(version=2, key="A", camelot="8A")
    audio = _kick_track(beats + 0.004, duration)
    out = analysis.regrid(v2, audio)
    want = beats + 0.004
    assert out["version"] == analysis.ANALYSIS_VERSION and out["camelot"] == "8A"
    assert np.abs(np.array(out["beats"]) - want).max() < 0.002
    assert np.abs(np.array(out["downbeats"]) - want[::4][:len(out["downbeats"])]).max() < 0.002
    assert out["mix_out"] in out["downbeats"] and out["intro_end"] in out["downbeats"]
    assert out["grid_confidence"] > 0.9 and out["bpm"] == pytest.approx(128, abs=0.01)


def test_phrase_offset_follows_the_8_bar_changes():
    for offset in (0, 3, 5):
        levels = np.array([1.0 + 0.5 * (((b - offset) // 8) % 2) for b in range(64)])
        found, confidence = pick_phrase_offset(levels)
        assert found == offset
        assert confidence >= 0.4     # a clean 8-bar pattern measures 0.5


def test_phrase_offset_flat_track_has_no_confidence():
    assert pick_phrase_offset(np.ones(64))[1] == 0.0


def test_sections_find_intro_and_outro_on_phrase_starts():
    levels = np.array([0.2] * 16 + [1.0] * 64 + [0.2] * 16)
    phrase_bars = list(range(0, 96, 8))
    assert sections(levels, phrase_bars) == (16, 80)


def test_sections_loud_from_start_to_end():
    levels = np.ones(32)
    assert sections(levels, [0, 8, 16, 24]) == (0, 24)


def test_build_grid_on_a_whole_track():
    beats, downbeats, energy = _track(phase=1, n_bars=96, intro=16, outro=16)
    duration = float(beats[-1] + 0.5)
    grid = build_grid(beats, downbeats, energy, duration)
    assert grid["downbeats"][0] == round(float(beats[1]), 4)
    assert len(grid["downbeats"]) == 96
    assert grid["downbeat_confidence"] == 1.0
    assert grid["bpm"] == pytest.approx(128, abs=0.1)
    assert grid["phrase_offset"] == 0
    bar = 4 * 60.0 / 128
    assert grid["bar_seconds"] == pytest.approx(bar, abs=0.01)
    assert grid["intro_end"] == pytest.approx(beats[1] + 16 * bar, abs=0.01)
    assert grid["outro_start"] == pytest.approx(beats[1] + 80 * bar, abs=0.01)
    assert grid["mix_in"] == grid["downbeats"][0]
    # at least 8 bars left after the mix-out point to blend over
    assert (duration - grid["mix_out"]) >= 8 * bar - 0.01
    assert max(grid["bar_energy"]) <= 1.2 and min(grid["bar_energy"]) >= 0
    json.dumps(grid)    # stored as JSON


def test_build_grid_finds_a_phrase_grid_that_starts_late():
    beats, downbeats, energy = _track(phase=0, n_bars=64, intro=0, outro=0, phrase_offset=3)
    grid = build_grid(beats, downbeats, energy, float(beats[-1] + 0.5))
    assert grid["phrase_offset"] == 3
    assert grid["phrases"][0] == grid["downbeats"][0]          # bar 0 stays usable
    assert grid["phrases"][1] == grid["downbeats"][3]


def test_mix_out_moves_back_when_the_outro_is_too_short():
    beats, downbeats, energy = _track(phase=0, n_bars=64, intro=8, outro=0)
    grid = build_grid(beats, downbeats, energy, float(beats[-1] + 0.5))
    bar = 4 * 60.0 / 128
    assert grid["mix_out"] <= beats[0] + 56 * bar + 0.01


def test_build_grid_without_beats_does_not_crash():
    grid = build_grid([], [], [], 10.0)
    assert grid["downbeats"] == [] and grid["mix_out"] == 0.0


def test_frame_rms_follows_loudness():
    sr = 44100
    t = np.arange(sr * 2) / sr
    audio = np.where(t < 1, 0.05, 0.5) * np.sin(2 * np.pi * 220 * t)
    times, rms = frame_rms(audio.astype(np.float32), sr)
    assert rms[np.argmin(np.abs(times - 1.5))] > 5 * rms[np.argmin(np.abs(times - 0.5))]


# ── beat_this plumbing (no model needed) ─────────────────────────────────
def test_split_and_aggregate_cover_every_frame_once_keep_first():
    for frames in (900, 1500, 4321):
        spect = np.zeros((frames, 128), dtype=np.float32)
        chunks, starts = djbeats.split_piece(spect)
        assert all(c.shape == (djbeats.CHUNK, 128) for c in chunks)
        # each window predicts its own index everywhere
        preds = [(np.full(djbeats.CHUNK, float(i)), np.full(djbeats.CHUNK, float(i))) for i in range(len(chunks))]
        beat, down = djbeats.aggregate(preds, starts, frames)
        assert len(beat) == frames and (beat > -1000).all()
        assert beat[0] == 0.0                                  # the first window wins its overlap
        if len(chunks) > 1:
            assert beat[-1] == len(chunks) - 1


def test_peaks_need_a_local_max_above_zero_and_merge_neighbours():
    logits = np.full(100, -5.0)
    logits[[10, 30, 31, 60]] = [2.0, 1.0, 1.0, -0.5]
    logits[12] = 1.0                                            # within ±3 of a higher peak: dropped
    assert list(djbeats._peaks(logits)) == [10, 30, 31]
    assert list(djbeats.deduplicate([10, 30, 31])) == [10, 30.5]


def test_postprocess_snaps_downbeats_to_beats():
    beat = np.full(200, -5.0)
    beat[[25, 50, 75, 100, 125]] = 3.0
    down = np.full(200, -5.0)
    down[[26, 124]] = 3.0
    beats, downs = djbeats.postprocess(beat, down)
    assert list(beats) == [0.5, 1.0, 1.5, 2.0, 2.5]
    assert list(downs) == [0.5, 2.5]


def test_log_mel_frame_count_matches_beat_this():
    fb = np.ones((djbeats.N_FFT // 2 + 1, 128), dtype=np.float32)
    spect = djbeats.log_mel(np.zeros(22050 * 3, dtype=np.float32), fb)
    assert spect.shape == (1 + 22050 * 3 // djbeats.HOP, 128)    # 50 fps, centre padding
    assert (spect == 0).all()


def test_ensure_model_refuses_a_wrong_file(tmp_path, monkeypatch):
    for name in djbeats.FILES:
        (tmp_path / name).write_bytes(b"not the model")
    with pytest.raises(RuntimeError, match="sha256"):
        djbeats.ensure_model(str(tmp_path))
    assert not (tmp_path / "beat_this.onnx").exists()


# ── a synthetic track through essentia (the image has it) ────────────────
def _synth_track(bpm=120.0, bars=48, first_beat=0.5, sr=44100):
    """Kick on every beat (harder on the one), off-beat hats, an A minor pad
    from bar 8, and a bass line from bar 16: a tiny house track."""
    beat = 60.0 / bpm
    duration = first_beat + bars * 4 * beat + 1.0
    t = np.arange(int(sr * duration)) / sr
    audio = np.zeros(len(t))
    rng = np.random.default_rng(1)
    for i in range(bars * 4):
        hit = first_beat + i * beat
        idx = (t >= hit) & (t < hit + 0.15)
        gain = 1.0 if i % 4 == 0 else 0.7
        audio[idx] += gain * np.sin(2 * np.pi * 55 * (t[idx] - hit)) * np.exp(-25 * (t[idx] - hit))
        hat = (t >= hit + beat / 2) & (t < hit + beat / 2 + 0.03)
        audio[hat] += 0.08 * rng.standard_normal(hat.sum())
    pad = t >= first_beat + 8 * 4 * beat
    for freq in (220.0, 261.63, 329.63):          # A3 C4 E4
        audio[pad] += 0.08 * np.sin(2 * np.pi * freq * t[pad])
    bass = t >= first_beat + 16 * 4 * beat
    audio[bass] += 0.15 * np.sin(2 * np.pi * 110 * t[bass])
    return (audio / np.abs(audio).max() * 0.9).astype(np.float32)


def test_essentia_analysis_of_a_synthetic_track():
    pytest.importorskip("essentia.standard", reason="essentia is only in the image")
    seen = {}

    def tracker(signal):            # stands in for Beat This!: the grid the track was built on
        seen["rate_len"] = len(signal)
        grid = 0.5 + np.arange(48 * 4) * 0.5
        return grid, grid[::4]

    audio = _synth_track()
    result = analysis.analyze_signal(audio, tracker, 44100)
    assert abs(seen["rate_len"] - len(audio) / 2) < 50          # the tracker gets 22050 Hz
    assert result["bpm"] == pytest.approx(120, abs=0.1)
    assert result["camelot"] in ("8A", "8B")      # A minor, or its relative C major
    assert result["bar_seconds"] == pytest.approx(2.0, abs=0.01)
    assert result["downbeats"][0] == pytest.approx(0.5, abs=0.005)    # on the measured onset (the kick attack)
    assert result["intro_end"] in result["phrases"]              # sections sit on phrase starts
    assert result["mix_out"] > result["mix_in"]
    assert result["version"] == analysis.ANALYSIS_VERSION
    json.dumps(result)


def test_essentia_bar_one_from_the_bass_when_the_model_gives_no_downbeats():
    pytest.importorskip("essentia.standard", reason="essentia is only in the image")

    def tracker(signal):            # beats only, and the first one a pickup (half a bar early)
        grid = 0.5 + np.arange(-2, 48 * 4) * 0.5
        return grid[grid >= 0], np.array([])

    result = analysis.analyze_signal(_synth_track(), tracker, 44100)
    assert result["downbeats"][0] == pytest.approx(0.5, abs=0.005) and result["bar_seconds"] == pytest.approx(2.0, abs=0.01)


def test_low_band_lifts_vote_when_given():
    beats, _, energy = _track(phase=0, n_bars=64, intro=16, outro=8)
    duration = float(beats[-1] + 0.5)
    times = np.arange(0, duration, 0.02)
    low = np.full(len(times), 0.1)
    for b in range(16, 64, 8):                       # the bass comes back on beat 2 of every 8th bar
        start = beats[4 * b + 2]
        low[(times >= start) & (times < start + 8)] = 1.0
    grid = build_grid(beats, [], energy, duration, low_frames=(times, low))
    assert grid["downbeats"][0] == round(float(beats[2]), 4)


def test_real_beat_this_model_when_present():
    """Runs only where the model was downloaded (DJ_BEAT_THIS_DIR), e.g. the live container."""
    import os
    directory = os.getenv("DJ_BEAT_THIS_DIR")
    if not directory or not os.path.exists(os.path.join(directory, "beat_this.onnx")):
        pytest.skip("no Beat This! model here")
    pytest.importorskip("onnxruntime")
    tracker = djbeats.BeatThis(directory)
    beats, downs = tracker(_synth_track(sr=22050)[: 22050 * 60])
    assert tempo_from_beats(beats) == pytest.approx(120, abs=1)
    assert len(downs) >= 5


# ── store ────────────────────────────────────────────────────────────────
def _row(track_id=1, size=100, mtime=1.0):
    return {"id": track_id, "root": "/r", "relpath": f"{track_id}.mp3", "size": size, "mtime": mtime,
            "duration": 200, "title": "T", "artist": "A"}


RESULT = {"version": analysis.ANALYSIS_VERSION, "bpm": 124.0, "camelot": "8A", "key": "A", "scale": "minor",
          "duration": 200.0, "energy": -9.0, "downbeat_confidence": 0.8, "beats": [0.5, 1.0]}


def test_store_saves_and_skips_until_the_file_or_version_changes(tmp_path):
    store = Store(str(tmp_path / "dj" / "dj.db"))
    assert store.needs(_row())
    store.save(_row(), RESULT)
    assert not store.needs(_row())
    assert store.needs(_row(size=101))
    assert store.needs(_row(), version=analysis.ANALYSIS_VERSION + 1)
    got = store.get(1)
    assert got["bpm"] == 124.0 and got["beats"] == [0.5, 1.0] and got["track_id"] == 1
    assert store.summaries([1])[0]["camelot"] == "8A"
    assert store.summaries([]) == []
    assert store.get(2) is None


def test_store_remembers_failures_and_clears_them_on_success(tmp_path):
    store = Store(str(tmp_path / "dj.db"))
    store.fail(_row(), "broken")
    assert not store.needs(_row())
    assert store.stats()["failed"] == 1
    store.save(_row(), RESULT)
    assert store.stats() == {"analyzed": 1, "current": 1, "failed": 0, "version": analysis.ANALYSIS_VERSION}


def test_store_retries_a_failure_once_after_some_days(tmp_path):
    from dj import store as store_mod
    store = Store(str(tmp_path / "dj.db"))
    day = 86400
    store.fail(_row(), "mount was gone", now=1000.0)
    assert not store.needs(_row(), now=1000.0 + day)
    later = 1000.0 + store_mod.RETRY_AFTER_DAYS * day + 1
    assert store.needs(_row(), now=later)                          # one more try
    store.fail(_row(), "still broken", now=later)
    assert not store.needs(_row(), now=later + 100 * day)          # then left alone
    assert store.needs(_row(size=101), now=later + 1)              # until the file changes
    store.fail(_row(size=101), "new file, new count", now=later + 1)
    assert store.needs(_row(size=101), now=later + 1 + store_mod.RETRY_AFTER_DAYS * day + 1)


def test_store_adds_the_attempts_column_to_an_older_db(tmp_path):
    import sqlite3
    path = str(tmp_path / "dj.db")
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE failures (track_id INTEGER PRIMARY KEY, size INTEGER NOT NULL, "
                  "mtime REAL NOT NULL, version INTEGER NOT NULL, error TEXT NOT NULL, at REAL NOT NULL)")
        c.execute("INSERT INTO failures VALUES (1, 100, 1.0, ?, 'old', 5.0)", (analysis.ANALYSIS_VERSION,))
    store = Store(path)
    assert not store.needs(_row(), now=10.0)
    assert store.needs(_row(), now=5.0 + 8 * 86400)


def test_checker_reads_the_tables_once_for_a_whole_run(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "dj.db"))
    store.save(_row(1), RESULT)
    store.fail(_row(2), "x")
    opened = []
    real = store._conn
    monkeypatch.setattr(store, "_conn", lambda: opened.append(1) or real())
    needs = store.checker()
    assert [needs(_row(i)) for i in (1, 2, 3)] == [False, False, True]
    assert len(opened) == 1


def test_store_prune_drops_tracks_that_left(tmp_path):
    store = Store(str(tmp_path / "dj.db"))
    store.save(_row(1), RESULT)
    store.save(_row(2), RESULT)
    store.fail(_row(3), "x")
    assert store.prune([1]) == 1
    assert [s["track_id"] for s in store.summaries()] == [1]
    assert store.stats()["failed"] == 0


# ── batch runner ─────────────────────────────────────────────────────────
def test_run_analyses_what_needs_it_and_survives_a_bad_file(tmp_path):
    import dj_analyze

    root = tmp_path / "music"
    root.mkdir()
    tracks = []
    for i in range(1, 5):
        (root / f"{i}.mp3").write_bytes(b"x")
        tracks.append({**_row(i), "root": str(root)})
    tracks.append({**_row(5), "root": str(root), "relpath": "../outside.mp3"})
    tracks.append({**_row(6), "root": str(root), "duration": 3600})      # a DJ mix: skipped
    store = Store(str(tmp_path / "dj.db"))
    calls = []

    def fake(path):
        calls.append(path)
        if path.endswith("3.mp3"):
            raise ValueError("cannot decode")
        return RESULT

    lines = []
    result = dj_analyze.run(tracks, store, analyze=fake, limit=10, out=lines.append)
    assert result == {"done": 3, "failed": 2, "skipped_long": 1, "left": 0}
    assert len(calls) == 4                       # the escaping path never reaches the analyser
    again = dj_analyze.run(tracks, store, analyze=fake, limit=10, out=lines.append)
    assert again["done"] == 0 and again["failed"] == 0
    forced = dj_analyze.run(tracks, store, analyze=fake, track_ids=[1], force=True, out=lines.append)
    assert forced["done"] == 1


def test_run_regrids_a_v2_analysis_of_the_same_file(tmp_path):
    import dj_analyze

    root = tmp_path / "music"
    root.mkdir()
    for i in (1, 2):
        (root / f"{i}.mp3").write_bytes(b"x")
    tracks = [{**_row(1), "root": str(root)}, {**_row(2), "root": str(root)}]
    store = Store(str(tmp_path / "dj.db"))
    store.save(tracks[0], {**RESULT, "version": 2})
    store.save({**tracks[1], "size": 99}, {**RESULT, "version": 2})          # the file changed since

    class Fake:
        def __init__(self):
            self.full, self.regrids = [], []

        def __call__(self, path):
            self.full.append(path)
            return RESULT

        def regrid(self, path, data):
            self.regrids.append((path, data["version"]))
            return {**data, "version": analysis.ANALYSIS_VERSION}

    fake = Fake()
    result = dj_analyze.run(tracks, store, analyze=fake, limit=10, out=lambda *_: None)
    assert result["done"] == 2
    assert fake.regrids == [(str(root / "1.mp3"), 2)] and fake.full == [str(root / "2.mp3")]
    assert store.get(1)["version"] == analysis.ANALYSIS_VERSION


def test_prune_refuses_an_empty_or_shrunken_library(tmp_path):
    import dj_analyze

    store = Store(str(tmp_path / "dj.db"))
    for i in range(1, 11):
        store.save(_row(i), RESULT)
    assert not dj_analyze.safe_to_prune([], store)
    assert not dj_analyze.safe_to_prune([_row(i) for i in range(1, 6)], store)    # half gone: suspicious
    assert dj_analyze.safe_to_prune([_row(i) for i in range(1, 10)], store)       # one gone: normal
    root = tmp_path / "m"
    root.mkdir()
    dj_analyze.run([], store, analyze=lambda p: RESULT, out=lambda *_: None)
    assert store.stats()["analyzed"] == 10


def test_scheduler_step_gives_up_after_its_timeout(tmp_path, monkeypatch):
    sched = _scheduler(monkeypatch)
    log = open(tmp_path / "log.txt", "w+")
    assert sched._step("slow", [sys.executable, "-c", "import time; time.sleep(5)"], log, timeout=1) is False
    log.seek(0)
    assert "stopped after 1 s" in log.read()


def test_run_respects_the_limit(tmp_path):
    import dj_analyze

    root = tmp_path / "m"
    root.mkdir()
    tracks = []
    for i in range(1, 6):
        (root / f"{i}.mp3").write_bytes(b"x")
        tracks.append({**_row(i), "root": str(root)})
    store = Store(str(tmp_path / "dj.db"))
    result = dj_analyze.run(tracks, store, analyze=lambda p: RESULT, limit=2, out=lambda *_: None)
    assert result["done"] == 2 and result["left"] == 3


def test_library_tracks_reads_the_index_without_writing(tmp_path):
    import sqlite3
    import dj_analyze

    db = tmp_path / "library.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE tracks (id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, title TEXT, artist TEXT,"
                 " duration INTEGER, size INTEGER, mtime REAL)")
    conn.execute("INSERT INTO tracks VALUES (1, '/r', 'a.mp3', 'T', 'A', 200, 10, 1.0)")
    conn.commit()
    conn.close()
    before = db.stat().st_mtime
    rows = dj_analyze.library_tracks(str(db))
    assert rows[0]["relpath"] == "a.mp3"
    assert db.stat().st_mtime == before
    assert dj_analyze.library_tracks(str(tmp_path / "missing.db")) == []


# ── nightly step ─────────────────────────────────────────────────────────
def _scheduler(monkeypatch, mode=None, limit=None):
    for key, value in (("DJ_ANALYZE_NIGHTLY", mode), ("DJ_ANALYZE_NIGHTLY_LIMIT", limit)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    import scheduler
    return importlib.reload(scheduler)


def test_nightly_dj_analysis_off_by_default_and_capped_when_on(monkeypatch):
    assert _scheduler(monkeypatch).dj_analyze_argv() is None
    assert _scheduler(monkeypatch, "maybe").dj_analyze_argv() is None
    argv = _scheduler(monkeypatch, "On", "30").dj_analyze_argv()
    assert argv == [sys.executable, "/app/scripts/dj_analyze.py", "--limit", "30"]
    assert _scheduler(monkeypatch, "on").dj_analyze_argv()[-1] == "100"


def test_nightly_measuring_only_for_clean_sets_with_the_analysis_on(monkeypatch):
    monkeypatch.delenv("DJ_SET_STYLE", raising=False)
    assert _scheduler(monkeypatch, "on").dj_measure_argv() is None
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    assert _scheduler(monkeypatch).dj_measure_argv() is None
    assert _scheduler(monkeypatch, "on").dj_measure_argv()[1:] == ["/app/scripts/dj_measure.py", "--limit", "1000"]


def test_measuring_without_an_analysis_says_so(tmp_path, capsys):
    import dj_measure
    assert dj_measure.main(["--data-dir", str(tmp_path)]) == 1
    assert "dj_analyze.py first" in capsys.readouterr().out


# ── API ──────────────────────────────────────────────────────────────────
def test_dj_api_reads_the_store(client, monkeypatch, tmp_path):
    import app as flask_module
    from scripts.dj.store import Store as AppStore

    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    store = AppStore(str(tmp_path / "dj" / "dj.db"))
    store.save(_row(7), RESULT)

    status = client.get("/api/dj/status").get_json()
    assert status["analyzed"] == 1
    assert client.get("/api/dj/tracks").get_json()[0]["track_id"] == 7
    assert client.get("/api/dj/tracks?ids=7,8").get_json()[0]["bpm"] == 124.0
    assert client.get("/api/dj/tracks?ids=x").status_code == 400
    full = client.get("/api/dj/tracks/7").get_json()
    assert full["beats"] == [0.5, 1.0]
    assert client.get("/api/dj/tracks/99").status_code == 404
