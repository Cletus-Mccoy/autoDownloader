"""Resident DJ, learning from mixes (dj/sets.py): fingerprints that survive a
tempo change, finding library tracks in a synthetic mix (bass swap, crossfade,
+3% with key lock, -2.4% without, a silent gap), the transition labels, the
evidence handed to the learner, and the command. Synthetic audio only."""
import os

import numpy as np
import pytest

import dj_sets
from dj import sets
from dj.learning import Learner, validate_event
from dj.store import Store

SR = 8000
P = sets.Params(sample_rate=SR, n_fft=512, hop=256, fmin=150.0, fmax=3000.0, peaks_per_second=12)
NOW = 1_800_000_000.0
BEATS = 96
BAR = 1.5                               # 160 bpm, the tempo of the mix

# id: (seed, original bpm, Camelot)
LIBRARY = {1: (1, 160.0, "8A"), 2: (2, 155.0, "9A"), 3: (3, 164.0, "3B"), 4: (4, 160.0, "3B"),
           5: (5, 158.0, "5A")}        # 5 is not in the mix
SPEED_B = 160.0 / 155.0                 # played 3.2% faster, key lock (re-rendered at the same pitch)
SPEED_C = 160.0 / 164.0                 # played 2.4% slower, pitch moves with it (resampled)


# ── synthetic music ──────────────────────────────────────────────────────
def _layer(events, seconds):
    """Decaying harmonic notes: (start, Hz, amplitude, decay seconds, partials)."""
    out = np.zeros(int(round(seconds * SR)))
    for start, freq, amp, decay, partials in events:
        i0 = int(round(start * SR))
        if i0 >= len(out):
            continue
        n = min(len(out) - i0, int(decay * 5 * SR))
        t = np.arange(n) / SR
        env = np.exp(-t / decay) * np.minimum(1.0, t / 0.003)
        note = sum(np.sin(2 * np.pi * freq * h * t) / h for h in range(1, partials + 1))
        out[i0:i0 + n] += amp * env * note
    return out


def _track(seed, bpm, stretch=1.0):
    """(low, high): kick + bass line under 200 Hz, a melody in eighth notes above.
    The same seed gives the same notes; stretch > 1 plays them faster at the same pitch."""
    rng = np.random.default_rng(seed)
    kick = 45.0 + 6.0 * (seed % 5)
    bass = 55.0 * 2 ** (rng.integers(0, 12, size=BEATS) / 12)
    melody = 330.0 * 2 ** (rng.integers(0, 24, size=2 * BEATS) / 12)
    rests = rng.random(2 * BEATS) < 0.2
    beat = 60.0 / (bpm * stretch)
    low = [(j * beat, kick, 0.6, 0.08, 1) for j in range(BEATS)]
    low += [(j * beat + beat / 2, bass[j], 0.4, 0.15, 1) for j in range(BEATS)]
    high = [(k * beat / 2, melody[k], 0.3, 0.12, 3) for k in range(2 * BEATS) if not rests[k]]
    return _layer(low, BEATS * beat), _layer(high, BEATS * beat)


def _analysis(track_id):
    _, bpm, code = LIBRARY[track_id]
    bar = 240.0 / bpm
    downbeats = [round(i * bar, 4) for i in range(BEATS // 4)]
    return {"bpm": bpm, "bar_seconds": round(bar, 4), "camelot": code, "downbeats": downbeats,
            "phrases": downbeats[::8], "duration": BEATS * 60.0 / bpm}


def _add(mix, layer, t0, t1, speed, track_at, gain):
    """Mix layer in from mix time t0 to t1, at track time speed * (t - t0) + track_at."""
    i0 = int(round(t0 * SR))
    t = np.arange(i0, int(round(t1 * SR))) / SR
    tau = speed * (t - t0) + track_at
    mix[i0:i0 + len(t)] += gain(t) * np.interp(tau * SR, np.arange(len(layer)), layer, left=0.0, right=0.0)


def _fade_out(t0, t1):
    return lambda t: np.cos(np.pi / 2 * np.clip((t - t0) / (t1 - t0), 0, 1))


def _fade_in(t0, t1):
    return lambda t: np.sin(np.pi / 2 * np.clip((t - t0) / (t1 - t0), 0, 1))


def _mix(tracks):
    """75 s at 160 bpm (bar = 1.5 s):
      0-33   track 1; from 24 track 2 comes in without bass, at 28.5 the basses swap
             (track 1's low cut, track 2's low in), track 1's top fades out by 33: 6 bars, bass swap
      24-51  track 2 (re-rendered 3.2% faster, same pitch), cue at its beat 8
      45-51  4-bar equal-power crossfade into track 3 (resampled 2.4% slower)
      60     track 3 stops dead, 3 s of silence (2 bars)
      63-75  track 4 from 6 s in: a cut
    """
    mix = np.zeros(int(75 * SR))
    a_low, a_high = tracks[1]
    _add(mix, a_low, 0, 33, 1.0, 0.0, lambda t: (t < 28.5).astype(float))
    _add(mix, a_high, 0, 33, 1.0, 0.0, _fade_out(24, 33))
    b_low, b_high = _track(2, 155.0, stretch=SPEED_B)
    out_b = _fade_out(45, 51)
    _add(mix, b_low, 24, 51, 1.0, 3.0, lambda t: (t >= 28.5) * out_b(t))
    _add(mix, b_high, 24, 51, 1.0, 3.0, out_b)
    c_low, c_high = tracks[3]
    _add(mix, c_low + c_high, 45, 60, SPEED_C, 0.0, _fade_in(45, 51))
    d_low, d_high = tracks[4]
    _add(mix, d_low + d_high, 63, 75, 1.0, 6.0, lambda t: np.ones_like(t))
    return mix.astype(np.float32)


@pytest.fixture(scope="module")
def world():
    tracks = {i: _track(seed, bpm) for i, (seed, bpm, _) in LIBRARY.items()}
    signals = {i: (low + high).astype(np.float32) for i, (low, high) in tracks.items()}
    index = sets.FingerprintIndex(P)
    for track_id, signal in signals.items():
        index.add(track_id, signal, {"size": 1, "mtime": 1.0})
    mix = _mix(tracks)
    analyses = {i: _analysis(i) for i in LIBRARY}
    report = sets.analyse_mix(index, mix, signals.get, analyses, name="Synthetic mix")
    return {"signals": signals, "index": index, "mix": mix, "analyses": analyses, "report": report}


# ── fingerprints ─────────────────────────────────────────────────────────
def test_a_track_is_found_after_a_small_tempo_change_with_and_without_key_lock():
    low, high = _track(1, 160.0)
    o_low, o_high = _track(9, 160.0)
    index = sets.FingerprintIndex(P)
    index.add(1, low + high)
    index.add(9, o_low + o_high)
    s_low, s_high = _track(1, 160.0, stretch=1.03)                     # key lock: same pitch, 3% faster
    signal = low + high                                                # varispeed: 3% slower, pitch too
    resampled = np.interp(np.arange(0, len(signal), 0.97), np.arange(len(signal)), signal)
    for audio, speed, pitch in ((s_low + s_high, 1.03, 1.0), (resampled, 0.97, 0.97)):
        hashes, frames, bins = sets.fingerprint(audio, P)
        found = sets.find_segments(index, hashes, frames, bins)
        assert [s["track_id"] for s in found] == [1]
        assert found[0]["speed"] == pytest.approx(speed, abs=0.004)
        assert found[0]["pitch"] == pytest.approx(pitch, abs=0.01)
        assert found[0]["end"] - found[0]["start"] > 25


def test_trimming_a_run_shorter_than_two_seconds_leaves_it_alone():
    # agreeing hashes inside two density bins: there are no ends to trim, and it must not fail
    times = np.array([10.0, 10.2, 10.5, 10.9, 11.3])
    assert list(sets._trim(times)) == list(times)
    assert list(sets._trim(np.array([3.0, 3.1, 3.2, 3.3]))) == [3.0, 3.1, 3.2, 3.3]


def test_lookup_skips_hashes_that_are_too_common():
    index = sets.FingerprintIndex(P)
    index._hash = np.array([5, 5, 5, 7], dtype=np.uint32)
    index._track = np.array([1, 2, 3, 4], dtype=np.int32)
    index._time = np.array([10, 11, 12, 13], dtype=np.int32)
    index._bin = np.array([20, 21, 22, 23], dtype=np.float32)
    qi, track, t, _ = index.lookup(np.array([7, 5, 9], dtype=np.uint32), max_per_hash=2)
    assert qi.tolist() == [0] and track.tolist() == [4] and t.tolist() == [13]
    qi, track, _, _ = index.lookup(np.array([5, 7], dtype=np.uint32))
    assert qi.tolist() == [0, 0, 0, 1] and sorted(track.tolist()) == [1, 2, 3, 4]


def test_index_save_load_and_incremental_updates(tmp_path, world):
    index = sets.FingerprintIndex(P)
    index.add(1, world["signals"][1], {"size": 10, "mtime": 2.0})
    index.add(2, world["signals"][2], {"size": 11, "mtime": 3.0})
    index.save(str(tmp_path))
    loaded = sets.FingerprintIndex.load(str(tmp_path))
    assert loaded.params == P and set(loaded.tracks) == {1, 2} and len(loaded) == len(index)
    assert not loaded.needs({"id": 1, "size": 10, "mtime": 2.0})
    assert loaded.needs({"id": 1, "size": 10, "mtime": 9.0}) and loaded.needs({"id": 3, "size": 1, "mtime": 1})
    hashes = sets.fingerprint(world["signals"][2], P)[0]
    assert set(loaded.lookup(hashes)[1].tolist()) >= {2}
    assert loaded.prune([2]) == 1 and set(loaded.tracks) == {2}
    assert set(loaded.lookup(hashes)[1].tolist()) == {2}
    with pytest.raises(ValueError):
        sets.FingerprintIndex.load(str(tmp_path), sets.Params())
    assert len(sets.FingerprintIndex.load(str(tmp_path / "nothing"))) == 0


# ── the synthetic mix ────────────────────────────────────────────────────
def test_finds_the_right_tracks_in_order(world):
    found = world["report"]["tracks"]
    assert [s["track_id"] for s in found] == [1, 2, 3, 4]          # 5 is in the library, not in the mix
    assert all(s["confidence"] >= sets.MIN_CONFIDENCE for s in found)
    starts = {s["track_id"]: s["start"] for s in found}
    assert starts[1] < 2 and abs(starts[2] - 24) < 3 and abs(starts[3] - 45) < 4 and abs(starts[4] - 63) < 2


def test_measures_tempo_change_and_key_lock(world):
    seg = {s["track_id"]: s for s in world["report"]["tracks"]}
    assert seg[1]["speed"] == pytest.approx(1.0, abs=0.004)
    assert seg[2]["speed"] == pytest.approx(SPEED_B, abs=0.004)
    assert seg[3]["speed"] == pytest.approx(SPEED_C, abs=0.004)
    assert seg[2]["pitch"] == pytest.approx(1.0, abs=0.01)          # key lock: pitch stays
    assert seg[3]["pitch"] == pytest.approx(SPEED_C, abs=0.01)      # varispeed: pitch moves along
    # where in track 2 the mix picked it up: its beat 8 (3 s at the mix tempo)
    assert seg[2]["offset"] + seg[2]["speed"] * 24.0 == pytest.approx(3.0 * SPEED_B, abs=0.15)


def test_bass_swap_transition(world):
    tr = world["report"]["transitions"][0]
    assert (tr["from"], tr["to"]) == (1, 2)
    assert tr["technique"] == "bass_swap" and tr["learner_technique"] == "bass_swap"
    assert abs(tr["overlap_bars"] - 6) <= 1
    assert abs(tr["in_at"] - 24.0) <= BAR
    assert tr["low_overlap_bars"] <= 1
    assert tr["tempo_ratio"] == pytest.approx(1.0, abs=0.01)        # beat-matched: 155 bpm x 1.032 = 160
    assert tr["key_compatible"] is True                             # 8A -> 9A
    assert tr["play_from"] == pytest.approx(3.0 * SPEED_B, abs=0.5)


def test_crossfade_transition(world):
    tr = world["report"]["transitions"][1]
    assert (tr["from"], tr["to"]) == (2, 3)
    assert tr["technique"] == "short_blend" and tr["learner_technique"] == "blend"
    assert abs(tr["overlap_bars"] - 4) <= 1
    assert tr["key_compatible"] is False                            # 9A -> 3B
    assert tr["key_shift_to"] == 0                                  # -0.4 semitone is still the same key
    assert tr["bpm_gap_pct"] == pytest.approx(100 * 9 / 155, abs=0.01)


def test_cut_after_silence(world):
    tr = world["report"]["transitions"][2]
    assert (tr["from"], tr["to"]) == (3, 4)
    assert tr["technique"] == "cut" and tr["overlap_seconds"] == 0
    assert tr["gap_seconds"] == pytest.approx(3.0, abs=0.75)


def test_unrelated_audio_matches_nothing(world):
    index = sets.FingerprintIndex(P)
    for track_id in (1, 2, 3, 4):
        index.add(track_id, world["signals"][track_id])
    report = sets.analyse_mix(index, world["signals"][5], None, None)
    assert report["tracks"] == [] and report["transitions"] == []


def test_without_source_audio_the_technique_stays_unknown(world):
    found = world["report"]["tracks"]
    spec = sets.spectrogram(world["mix"], P)
    tr = sets.analyse_transition(spec, found[0], found[1], None, None, world["analyses"][1], world["analyses"][2], P)
    assert tr["technique"] == "unknown" and tr["learner_technique"] is None
    assert tr["confidence"] < min(found[0]["confidence"], found[1]["confidence"])


# ── small pieces ─────────────────────────────────────────────────────────
def test_two_gains_is_a_non_negative_least_squares():
    rng = np.random.default_rng(0)
    a, b = rng.random(200), rng.random(200)
    assert sets.two_gains(2 * a + 0.5 * b, a, b) == pytest.approx((2.0, 0.5))
    ga, gb = sets.two_gains(a - 0.3 * b, a, b)
    assert ga > 0 and gb == 0.0
    assert sets.two_gains(a, a, np.zeros(200)) == pytest.approx((1.0, 0.0))


def test_camelot_shift_and_phrase_sizes():
    assert sets.camelot_shift("8A", 1) == "3A"
    assert sets.camelot_shift("8B", -1) == "1B"
    assert sets.camelot_shift("8A", 0) == "8A" and sets.camelot_shift(None, 2) is None
    assert sets._key_shift(0.5) == 0 and sets._key_shift(-1.02) == -1
    assert sets._nearest_phrase_bars(0.4) == 0 and sets._nearest_phrase_bars(5.8) == 8
    assert sets._nearest_phrase_bars(30) == 32


def test_technique_rules():
    low_swap = {"overlap": 0.3, "b_start": 30.0, "a_end": 30.3, "rise": 0.0, "fall": 0.0}
    assert sets._technique(1.0, 24, 25, None, 2.0) == "cut"
    assert sets._technique(12.0, 24, 36, low_swap, 2.0) == "bass_swap"
    assert sets._technique(12.0, 24, 36, {**low_swap, "overlap": 8.0}, 2.0) == "short_blend"
    assert sets._technique(12.0, 24, 36, {**low_swap, "rise": 6.0}, 2.0) == "short_blend"
    assert sets._technique(40.0, 0, 40, None, 2.0) == "long_blend"


def test_slug():
    assert sets.slug("DJ Someone @ Club, 2026/12!") == "dj-someone-club-2026-12"
    assert sets.slug("***") == "mix"


# ── evidence for the learner ─────────────────────────────────────────────
def test_evidence_items_from_the_report(world):
    items = sets.evidence_items(world["report"], {1: "House", 2: "House", 3: "Disco"}, at=NOW)
    pairs = [i for i in items if i["kind"] == "pair"]
    assert [p["key"] for p in pairs] == ["1>2", "2>3", "3>4"]
    assert all(0 < p["weight"] <= sets.W_MIX_PAIR and p["value"] == 1.0 for p in pairs)
    techniques = [i["key"] for i in items if i["kind"] == "technique"]
    assert "bass_swap" in techniques and "cut" in techniques
    assert any(k.startswith("bass_swap|gap:") and k.count("|") == 2 for k in techniques)
    lengths = {i["key"]: i["value"] for i in items if i["kind"] == "length"}
    assert lengths["House|160-170|bass_swap"] == pytest.approx(6, abs=1)
    assert lengths["Disco|160-170|cut"] == 0.0
    weak = {**world["report"], "transitions": [{**t, "confidence": 0.1} for t in world["report"]["transitions"]]}
    assert sets.evidence_items(weak, at=NOW) == []


def test_mix_evidence_counts_less_than_what_the_user_says(tmp_path, world):
    path = str(tmp_path / "dj.db")
    learner = Learner(path)
    items = sets.evidence_items(world["report"], {1: "House", 2: "House", 3: "Disco"}, at=NOW)
    assert learner.add_external_evidence("mix:synthetic-mix", items, now=NOW) == len(items)
    learner = Learner(path)
    learner.rebuild(now=NOW)
    from_mix = learner.pair_score(1, 2)
    assert 0 < from_mix < 0.2 and learner.pair_score(2, 1) == 0.0
    assert learner.technique_score("bass_swap") > 0
    # scanning the same mix again replaces, it does not add up
    learner.add_external_evidence("mix:synthetic-mix", items, now=NOW)
    learner = Learner(path)
    learner.rebuild(now=NOW)
    assert learner.pair_score(1, 2) == from_mix
    # one "bad" from the user outweighs the mix
    event, error = validate_event({"type": "feedback", "track_id": 1, "next_track_id": 2, "value": "bad",
                                   "at": NOW - 10}, now=NOW)
    assert error is None
    learner.add_events([event])
    assert Learner(path).pair_score(1, 2) < 0
    lengths = learner.transition_lengths("House", 160)
    assert lengths["level"] == "all" and lengths["count"] == 3
    exact = learner.transition_lengths("House", 160, min_count=1)
    assert exact["level"] == "playlist+bpm" and exact["techniques"] == {"bass_swap": 1.0}


# ── the command ──────────────────────────────────────────────────────────
def test_command_indexes_and_scans_with_injected_audio(tmp_path, world):
    root = tmp_path / "music"
    root.mkdir()
    tracks, audio = [], {}
    for track_id in LIBRARY:
        f = root / f"{track_id}.flac"
        f.write_bytes(b"")
        audio[os.path.realpath(f)] = world["signals"][track_id]
        tracks.append({"id": track_id, "root": str(root), "relpath": f.name, "size": 1, "mtime": 1.0,
                       "duration": 37.0, "title": f"Track {track_id}", "artist": "Synth"})
    mix_file = tmp_path / "mix.m4a"
    mix_file.write_bytes(b"")
    audio[os.path.realpath(mix_file)] = world["mix"]

    def load(path):
        return audio[os.path.realpath(path)]

    index = sets.FingerprintIndex(P)
    result = dj_sets.index_library(tracks, index, load, limit=0, out=lambda *_: None)
    assert result == {"done": 5, "failed": 0, "left": 0}
    assert dj_sets.index_library(tracks, index, load, out=lambda *_: None)["done"] == 0     # nothing changed
    # an empty or shrunken library (library.db missing, rescan running) never wipes the index
    dj_sets.index_library([], index, load, out=lambda *_: None)
    assert set(index.tracks) == set(LIBRARY)
    dj_sets.index_library(tracks[:2], index, load, out=lambda *_: None)
    assert set(index.tracks) == set(LIBRARY)
    assert not dj_sets.safe_to_prune(tracks[:2], index) and dj_sets.safe_to_prune(tracks, index)

    db = str(tmp_path / "dj" / "dj.db")
    store = Store(db)
    for track in tracks:
        store.save(track, {"version": 1, **world["analyses"][track["id"]]})
    learner = Learner(db)
    lines = []
    report = dj_sets.scan(str(mix_file), index, load, tracks, store=store, learner=learner,
                          genres={1: "House"}, name="Synthetic Mix", reports_dir=str(tmp_path / "reports"),
                          out=lines.append)
    assert [s["track_id"] for s in report["tracks"]] == [1, 2, 3, 4]
    assert os.path.exists(tmp_path / "reports" / "synthetic-mix.json")
    assert report["transitions"][0]["technique"] == "bass_swap"
    assert learner.external_sources() == {"mix:synthetic-mix": len(sets.evidence_items(report, {1: "House"}))}
    assert any("bass_swap" in line for line in lines)


def test_the_outgoing_track_ends_before_a_silence():
    on = np.array([1, 1, 1, 0, 0, 1, 1, 0], dtype=bool)
    assert sets._last_run_end(on, before=5) == 2           # the blip at the new track's entry is not the old one
    assert sets._last_run_end(on, before=6) == 6           # a run that started earlier may overlap the entry
    assert sets._last_run_end(np.array([0, 0, 1, 1], dtype=bool), before=1) == 3
