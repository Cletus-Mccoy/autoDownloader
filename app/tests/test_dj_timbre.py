"""The sound of a record (dj/timbre.py) and what a jump in sound costs the order search."""
import json
import random

import numpy as np
import pytest

from dj import planner, setflow, timbre
from tests.test_dj_planner import _real_pool

SR = timbre.SR


def _wall(seconds=20, seed=1):
    """A squashed, noisy groove: a kick under clipped broadband noise, no room between the hits."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    kick = np.sin(2 * np.pi * 55 * t) * (0.6 + 0.4 * (np.mod(t, 0.42) < 0.25))
    return np.clip(1.5 * (0.6 * kick + 0.5 * rng.standard_normal(t.size)), -0.7, 0.7).astype(np.float32)


def _clean(seconds=20, seed=2):
    """A clean, roomy groove: a short kick every beat and a quiet hat, silence between."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    phase = np.mod(t, 0.42)
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-phase / 0.05)
    hat = 0.05 * rng.standard_normal(t.size) * np.exp(-np.mod(t + 0.21, 0.42) / 0.01)
    return (0.8 * kick + hat).astype(np.float32)


def test_features_tell_a_wall_from_a_clean_kick():
    wall, clean = timbre.features(_wall(), SR, 143), timbre.features(_clean(), SR, 143)
    assert set(timbre.NAMES) == set(wall)
    assert wall["dyn_db"] < clean["dyn_db"] - 6            # no room between the hits
    assert wall["duty"] > clean["duty"] and wall["low_duty"] > clean["low_duty"]
    assert wall["flat_db"] > clean["flat_db"] + 2          # noise fills the middle of the spectrum
    assert wall["crest_db"] < clean["crest_db"] and wall["kurt"] < clean["kurt"]
    assert wall["mid_db"] > clean["mid_db"] and wall["tilt_db_oct"] > clean["tilt_db_oct"]
    assert timbre.features(np.zeros(SR * 20, dtype=np.float32)) is None      # silence: nothing to measure
    assert timbre.features(_wall(2)) is None                                 # too short


def test_the_curve_has_a_slice_every_30_seconds():
    audio = np.concatenate([_clean(60), _wall(60), _wall(10)])
    got = timbre.curve(audio, SR, 143)
    assert [s["t"] for s in got] == [0.0, 30.0, 60.0, 90.0]                  # the 10 s rest is left out
    assert got[0]["dyn_db"] > got[2]["dyn_db"] + 6


# ── synthetic measurements for a pool ────────────────────────────────────
HEAVY = {"rms_db": -5.0, "crest_db": 6.5, "kurt": 2.1, "dyn_db": 4.0, "duty": 0.93, "bass_db": -4.0, "lowmid_db": -8.0,
         "mid_db": -10.0, "himid_db": -15.0, "high_db": -17.0, "tilt_db_oct": -0.8, "centroid_oct": 2.4, "flat_db": -5.0,
         "low_mod_db": 4.0, "low_duty": 0.85, "flux_hi": 0.30}
LIGHT = {"rms_db": -5.0, "crest_db": 8.8, "kurt": 2.9, "dyn_db": 13.5, "duty": 0.55, "bass_db": -3.0, "lowmid_db": -11.0,
         "mid_db": -18.0, "himid_db": -22.0, "high_db": -21.0, "tilt_db_oct": -2.6, "centroid_oct": 1.2, "flat_db": -12.0,
         "low_mod_db": 16.0, "low_duty": 0.45, "flux_hi": 0.37}


def _sound(u):
    """A feature set between LIGHT (u = 0) and HEAVY (u = 1)."""
    return {n: LIGHT[n] + u * (HEAVY[n] - LIGHT[n]) for n in HEAVY}


def _slices(us, rng, noise=0.02):
    """One slice per entry of `us` (0 light .. 1 heavy), each a little off."""
    return {"slices": [{"t": 30.0 * k, **_sound(u + rng.uniform(-noise, noise))} for k, u in enumerate(us)]}


def _tagged(pool, seed=5, fixed=None):
    """The pool with measured timbre: every record one sound from light to heavy, a crate's whole range
    (`fixed`: {track_id: [u per slice]} for the records a test is about). Returns {track_id: u}."""
    rng = random.Random(seed)
    us, rows = {}, {}
    for t in pool:
        us[t["track_id"]] = u = rng.random()
        rows[t["track_id"]] = _slices((fixed or {}).get(t["track_id"]) or [u] * max(2, int(t["duration"] // 30)), rng)
    assert timbre.attach(pool, rows) == len(pool)
    return us


def test_distance_is_small_between_alike_records_and_a_jump_between_heavy_and_light():
    pool = _real_pool(shape={"Techno": (60, 138, 150, -8, 1.0)})
    us = _tagged(pool)
    order = sorted(pool, key=lambda t: us[t["track_id"]])
    light, light2, heavy2, heavy = order[0], order[1], order[-2], order[-1]
    assert timbre.distance(heavy, heavy2) < 0.3 and timbre.distance(light, light2) < 0.3
    assert timbre.distance(heavy, light) > 2 * timbre.JUMP
    assert timbre.cost(heavy, heavy2) == 0.0                                # inside FREE: nothing to pay
    # two random records sit 1.0 apart (the unit is the crate's median pair)
    rng = random.Random(1)
    pairs = [timbre.distance(*rng.sample(pool, 2)) for _ in range(400)]
    assert sorted(pairs)[200] == pytest.approx(1.0, abs=0.2)
    # heavy -> light loses heaviness and costs more than light -> heavy (a build)
    assert timbre.drop(heavy, light) > 2 * timbre.FALL and timbre.drop(light, heavy) == 0.0
    assert timbre.COST_MAX >= timbre.cost(heavy, light) > 3.0 > timbre.cost(light, heavy, weight=0.5) > 0.75
    assert timbre.cost(order[40], order[20]) > timbre.cost(order[20], order[40]) > 0.0        # down costs more than up
    hs = [t["timbre"]["heavy"] for t in order]
    assert hs[0] < -1.0 and hs[-1] > 1.0 and sum(1 for x, y in zip(hs, hs[1:]) if y < x - 0.3) == 0
    assert timbre.cost(heavy, {"track_id": 0}) == 0.0 and timbre.distance(heavy, {"track_id": 0}) is None


def test_a_record_that_changes_is_compared_where_it_is_mixed():
    """Dark and bare for its first two minutes, a wall after: out at the end it is heavy, in at the start light."""
    pool = _real_pool(shape={"Techno": (60, 140, 146, -8, 1.0)})
    turn, light, heavy = pool[0], pool[1], pool[2]
    turn.update(duration=300.0, mix_in=0.5, mix_out=290.0)
    _tagged(pool, fixed={turn["track_id"]: [0.05] * 4 + [0.95] * 6, light["track_id"]: [0.05] * 8, heavy["track_id"]: [0.95] * 8})
    assert timbre.distance(turn, heavy) < 0.4 < timbre.JUMP < timbre.distance(turn, light)      # going out: a wall
    assert timbre.distance(light, turn) < 0.4 < timbre.JUMP < timbre.distance(heavy, turn)      # coming in: light
    assert timbre.distance(turn, light, mix_out=110.0) < 0.4                # mixed out early: still its light part
    assert timbre.distance(heavy, turn, entry=150.0) < 0.4                  # entered late: its wall
    assert timbre.drop(turn, light) > timbre.FALL and timbre.drop(turn, light, mix_out=110.0) < 0.3


def test_a_breakdown_is_not_the_sound_of_a_record():
    rng = random.Random(4)
    rows = {k: _slices([rng.random()] * 8, rng) for k in range(1, 61)}
    rows[1] = _slices([0.9] * 6, rng)
    rows[1]["slices"] += [{"t": 180.0, **dict(_sound(0.0), rms_db=-25.0)}, {"t": 210.0, **dict(_sound(0.0), rms_db=-25.0)}]
    rows[2] = _slices([0.9] * 8, rng)
    pool = [{"track_id": k, "mix_in": 0.0, "mix_out": 240.0, "duration": 240.0} for k in rows]
    timbre.attach(pool, rows)
    assert len(pool[0]["timbre"]["t"]) == 6                                 # the quiet slices are no groove
    assert timbre.distance(pool[0], pool[1]) < 0.4                          # its last groove before the mix-out counts


def test_the_sidecar_file_is_read_onto_the_pool(tmp_path, monkeypatch):
    rng = random.Random(6)
    pool = _real_pool(shape={"Techno": (12, 140, 146, -8, 1.0)})
    doc = {"version": timbre.VERSION, "tracks": {str(t["track_id"]): _slices([rng.random()] * 6, rng) for t in pool[:10]}}
    path = tmp_path / "timbre.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("DJ_TIMBRE_FILE", str(path))
    assert timbre.attach(pool, family=planner.sound_family) == 10 and "timbre" not in pool[11]
    assert pool[0]["timbre"]["family"] == "hard club"
    path.write_text(json.dumps(dict(doc, version=timbre.VERSION + 1)))     # another version: not read
    assert timbre.load() == {}
    monkeypatch.setenv("DJ_TIMBRE_FILE", str(tmp_path / "none.json"))
    assert timbre.load() == {} and timbre.attach([{"track_id": 1}]) == 0


# ── the order search ─────────────────────────────────────────────────────
def test_mix_score_pays_for_a_jump_in_sound_but_not_for_a_wanted_genre_change(monkeypatch):
    pool = _real_pool(shape={"Techno": (60, 138, 150, -8, 1.0)})
    us = _tagged(pool)
    order = sorted(pool, key=lambda t: us[t["track_id"]])
    a, same = order[-1], order[-2]
    other = dict(same, track_id=9000, timbre=order[0]["timbre"])           # the same record, but it sounds light
    learner = planner.NeutralLearner()
    lost = planner.mix_score(a, same, learner) - planner.mix_score(a, other, learner)
    assert lost == pytest.approx(timbre.cost(a, other)) and lost > 1.5
    assert planner.mix_score(a, same, learner, switching=True) == planner.mix_score(a, other, learner, switching=True)
    monkeypatch.setenv("DJ_TIMBRE_WEIGHT", "0")
    assert planner.mix_score(a, same, learner) == planner.mix_score(a, other, learner)


def _steps(seq):
    return [timbre.distance(a, b) for a, b in zip(seq, seq[1:])]


def test_the_order_keeps_records_that_sound_alike_together(monkeypatch):
    monkeypatch.setattr(planner, "REFINE_SECONDS", 60.0)       # the polish runs to its end: the same order every run
    plain, sound, jumps, falls = [], [], [0, 0], [0, 0]
    for seed in (3, 4, 5):
        pool = _real_pool()
        names = sorted({t["playlist"] for t in pool})
        ev = planner.keyword_event("techno set 2h", names, bpms=planner.library_bpms(pool))
        before = planner.order_tracks(ev, pool, None, random.Random(seed))
        _tagged(pool, seed=seed)
        monkeypatch.setenv("DJ_TIMBRE_WEIGHT", "0")
        off = planner.order_tracks(ev, pool, None, random.Random(seed))
        assert [t["track_id"] for t in off] == [t["track_id"] for t in before]      # weight 0: the order as before
        monkeypatch.delenv("DJ_TIMBRE_WEIGHT")
        after = planner.order_tracks(ev, pool, None, random.Random(seed))
        assert len(after) >= len(before) - 2                                         # the set is as long
        plain.append(sum(_steps(before)) / (len(before) - 1))
        sound.append(sum(_steps(after)) / (len(after) - 1))
        for k, seq in enumerate((before, after)):
            jumps[k] += sum(1 for d in _steps(seq) if d >= timbre.JUMP)
            falls[k] += sum(1 for a, b in zip(seq, seq[1:]) if timbre.drop(a, b) >= timbre.FALL)
        # ... and the tempo flows as well as before: no more big steps than the plain order had
        big = lambda seq: sum(1 for x, y in zip(seq, seq[1:]) if planner.tempo_gap(planner.work_bpm(x), planner.work_bpm(y)) > 4.5)
        assert big(after) <= big(before) + 1
    assert sum(plain) / 3 > 0.8                        # unmeasured: neighbours are as far apart as any two records
    assert sum(sound) / 3 < 0.75 * sum(plain) / 3      # measured: clearly closer
    assert jumps[1] <= jumps[0] / 2 and falls[1] <= falls[0] / 2, (jumps, falls)      # measured here: 40 -> 15, 7 -> 2


def test_a_hot_set_trades_a_record_that_sounds_unlike_its_neighbours():
    """Eight heavy records and one light one in the middle of a top: an unused heavy record of the same tempo
    and heat takes its place; the opener's and the anthem's places are kept, and so is every slot rule."""
    pool = _real_pool(shape={"Techno": (60, 145, 145.5, -8, 1.0)})
    abc = "abcdefghijklmnopqrstuvwxyz"
    for i, t in enumerate(pool):
        t.update(camelot="8A", title=abc[i % 26] * 5 + abc[i // 26] * 3)       # sixty songs, not one
    setflow.mark_songs(pool)
    seq, spares = pool[:9], pool[9:]
    odd = seq[4]
    _tagged(pool, fixed={**{t["track_id"]: [0.9] * 8 for t in seq + spares[:3]}, odd["track_id"]: [0.1] * 8})
    slots = ["lift", "lift", "top", "top", "top", "breath", "top", "final", "final"]
    heat = {t["track_id"]: h for t, h in zip(seq, (0.5, 0.55, 0.6, 0.7, 0.8, 0.4, 0.8, 0.85, 0.9))}
    heat_of = lambda t: heat.get(t["track_id"], 0.78)
    event = {"phases": [{"name": "peak", "energy": 0.9, "genres": ["Techno"]}]}
    sound = lambda a, b: planner.sound_cost(a, b)
    assert sound(seq[3], odd) >= planner.HOT_SOUND_MEND
    got = planner._hot_sound(event, seq, slots, pool, heat_of, sound)
    assert [t["track_id"] for t in got[:4] + got[5:]] == [t["track_id"] for t in seq[:4] + seq[5:]]
    assert got[4] in spares[:3] and max(sound(a, b) for a, b in zip(got, got[1:])) < planner.HOT_SOUND_MEND
    # no spare that sounds closer: the order stays as built
    assert planner._hot_sound(event, seq, slots, seq + spares[3:], lambda t: heat.get(t["track_id"], 0.1), sound) == seq
    # ... and the anthem is never traded, however it sounds
    last = seq[:8] + [odd]
    assert planner._hot_sound(event, last, slots, pool, heat_of, sound)[-1] is odd


# ── the fill tool ────────────────────────────────────────────────────────
def test_the_fill_measures_in_portions_and_skips_what_is_done(tmp_path, monkeypatch):
    import sqlite3
    from dj.tools import timbre_fill
    pool = [{"track_id": k, "bpm": 140.0, "playlist": "Techno", "title": f"t{k}", "artist": "a"} for k in range(1, 8)]
    store = tmp_path / "dj.db"
    con = sqlite3.connect(store)
    con.execute("CREATE TABLE analysis (track_id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, size INTEGER)")
    con.executemany("INSERT INTO analysis VALUES (?, ?, ?, ?)", [(t["track_id"], str(tmp_path), f"{t['track_id']}.mp3", 100) for t in pool])
    con.commit()
    con.close()
    for t in pool:
        (tmp_path / f"{t['track_id']}.mp3").write_bytes(b"")
    asked = []

    def measure(path, bpm=None):
        asked.append(path)
        if path.endswith("/3.mp3"):
            raise ValueError("not audio")
        return {"slices": [{"t": 0.0, **_sound(0.5)}]}
    monkeypatch.setattr(timbre_fill.planner, "load_pool", lambda *a, **k: pool)
    monkeypatch.setattr(timbre_fill.timbre, "measure", measure)
    out = tmp_path / "timbre.json"
    args = ["--library", "x", "--store", str(store), "--out", str(out), "--no-cooldown"]
    assert timbre_fill.main(args + ["--limit", "4"]) == 0
    assert len(asked) == 4 and sorted(timbre.load(str(out))) == [1, 2, 4]           # 3 failed: no measurement stored
    assert timbre_fill.main(args) == 0
    assert sorted(timbre.load(str(out))) == [1, 2, 4, 5, 6, 7] and len(asked) == 7  # the rest, and not 3 again
    con = sqlite3.connect(store)
    con.execute("UPDATE analysis SET size = 200 WHERE track_id = 5")                # the file changed: measured again
    con.commit()
    con.close()
    asked.clear()
    assert timbre_fill.main(args) == 0 and sorted(a[-5:] for a in asked) == ["5.mp3"]
    # a failure rests until the file changes or a month has passed; a file that is not there is not a failure
    later = timbre_fill.failures.time.time() + 31 * 86400
    (tmp_path / "6.mp3").unlink()
    con = sqlite3.connect(store)
    con.execute("UPDATE analysis SET size = 300 WHERE track_id = 6")
    con.execute("DELETE FROM analysis WHERE track_id = 7")                          # gone from the store since the pool was read
    con.commit()
    con.close()
    asked.clear()
    monkeypatch.setattr(timbre_fill.failures.time, "time", lambda: later)
    assert timbre_fill.main(args) == 0 and [a[-5:] for a in asked] == ["3.mp3"]
    assert set(timbre_fill.read(str(out))["failed"]) == {"3"}
