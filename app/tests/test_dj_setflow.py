"""Set flow (dj/setflow.py): one song once, a shaped peak, the tempo line, long enough plays, the ending."""
import random

import pytest

from dj import planner, setflow
from tests.test_dj_planner import _real_pool


# ── one song plays once ──────────────────────────────────────────────────
def _t(tid, title, artist, playlist="Techno"):
    return {"track_id": tid, "title": title, "artist": artist, "playlist": playlist}


def test_same_song_as_upload_remix_or_second_playlist_is_one_song():
    pool = [
        _t(1, "Buckshot Roulette - General Release (Bloody Boy Remix)", "Bloody Boy"),
        _t(2, "Buckshot Roulette OST - General Release (extended)", "abfs", "Unnamed"),
        _t(3, "Euphoria (Gabber Extended)", "raevr", "Gabber"),
        _t(4, "Euphoria (Gabber Extended)", "raevr", "Old harcore"),
        _t(5, "Odymel - Euphoria", "Holy Hills TV", "Euro"),           # another song of that name
        _t(6, "Michael Katana - Help Me [TG004]", "HATE Lab"),
        _t(7, "Help Me", "Michael Katana"),
        _t(8, "PEUGEOT!!! (Old Version) - DECATROL", "DECATROL", "Rally"),
        _t(9, "MIATA! (Old Version) - DECATROL", "DECATROL", "Rally"),   # "Title - Artist": two songs
        _t(10, "Club Riot", "David Löhlein"),
        _t(11, "Riot", "Someone Else"),
        _t(12, "", "X"), _t(13, "", "X"),
    ]
    setflow.mark_songs(pool)
    key = {t["track_id"]: planner._song(t) for t in pool}
    assert key[1] == key[2] and key[3] == key[4] and key[6] == key[7]
    assert key[5] != key[3] and key[8] != key[9] and key[10] != key[11] and key[12] != key[13]


def test_a_played_song_never_comes_back_as_another_file():
    pool = _real_pool()
    names = sorted({t["playlist"] for t in pool})
    ev = planner.keyword_event("techno set 2h", names, bpms=planner.library_bpms(pool))
    first = planner.order_tracks(ev, pool, None, random.Random(3))
    twins = [dict(t, track_id=200000 + k, title=f"{t['artist']} - {t['title']} (Extended Mix)", artist="Uploader")
             for k, t in enumerate(first[:8])]
    for t in pool + twins:
        t.pop("_song", None)
    pool2 = pool + twins
    again = planner.order_tracks(ev, pool2, None, random.Random(4), exclude=[t["track_id"] for t in first[:8]])
    played = {planner._song(t) for t in first[:8]}
    assert not played & {planner._song(t) for t in again}


# ── the peak has a shape ─────────────────────────────────────────────────
def _hour(text="1 h techno go loco", pool=None):
    pool = pool or _real_pool()
    names = sorted({t["playlist"] for t in pool})
    ev = planner.keyword_event(text, names, bpms=planner.library_bpms(pool))
    return ev, pool


def test_an_hour_peak_gets_a_lift_tops_a_breath_and_a_final_lift():
    ev, _ = _hour()
    minutes = ev["minutes"]
    setflow.shape_peaks(ev)
    moments = [m for m, _ in setflow.moments(ev)]
    assert moments[0] == "lift" and moments[-1] == "final"
    assert 2 <= moments.count("top") <= 3 and "breath" in moments
    assert sum(p["minutes"] for p in ev["phases"]) == pytest.approx(minutes, abs=0.05)
    top = [p["energy"] for p in ev["phases"] if p.get("moment") == "top"]
    breath = [p["energy"] for p in ev["phases"] if p.get("moment") == "breath"]
    assert min(top) > max(breath)
    setflow.shape_peaks(ev)                       # twice is once
    assert [m for m, _ in setflow.moments(ev)] == moments


def test_longer_sets_get_more_top_moments():
    tops = lambda m: [x for x, _ in setflow._moments(m)].count("top")
    assert tops(48) <= tops(100) < tops(200)


def test_calm_and_short_peaks_keep_one_level():
    ev = {"phases": [{"name": "warm-up", "minutes": 30, "energy": 0.3}, {"name": "peak", "minutes": 20, "energy": 0.9},
                     {"name": "peak", "minutes": 60, "energy": 0.5}]}
    setflow.shape_peaks(ev)
    assert not setflow.moments(ev)


# ── the tempo line ───────────────────────────────────────────────────────
def _shaped(text, pool):
    ev, pool = _hour(text, pool)
    planner.mark_hard_phases(ev, text)
    setflow.shape_peaks(ev)
    setflow.stretch_plays(ev, pool, planner.playable_seconds, planner._in_crate)
    setflow.aim_tempos(ev, pool, planner._in_crate, planner.work_bpm)
    return ev, pool


def test_tempo_climbs_in_small_steps_and_does_not_sag_in_a_go_loco_hour():
    for seed in (1, 2, 3):
        ev, pool = _shaped("1 h techno go loco", _real_pool())
        aims = [p["bpm_aim"] for p in ev["phases"] if p.get("bpm_aim")]
        assert aims == sorted(aims)                         # the aims climb or hold
        seq = planner.order_tracks(ev, pool, None, random.Random(seed))
        bpms = [planner.work_bpm(t) for t in seq]
        steps = [abs(planner.tempo_gap(a, b)) for a, b in zip(bpms, bpms[1:])]
        assert max(steps) <= 6.0
        half = len(bpms) // 2
        assert sum(bpms[half:]) / len(bpms[half:]) >= sum(bpms[:half]) / half - 0.5


def test_flow_cost_sag_floor_rush_and_jump():
    bpm = lambda t: t["bpm"]
    top = {"moment": "top", "bpm": [165, 195], "bpm_aim": 180.0, "aimed": True}
    seq = [{"bpm": 178}, {"bpm": 182}, {"bpm": 184}]
    assert setflow.flow_cost(seq, {"bpm": 185}, top, bpm) == 0.0
    assert setflow.flow_cost(seq, {"bpm": 176}, top, bpm) > 1.0           # a sag after reaching 184
    assert setflow.flow_cost(seq, {"bpm": 150}, top, bpm) > setflow.flow_cost(seq, {"bpm": 176}, top, bpm)
    lift = dict(top, moment="lift", bpm_aim=170.0)
    assert setflow.flow_cost(seq, {"bpm": 200}, lift, bpm) > 1.0          # rushing past the aim, in a jump
    assert setflow.flow_cost([], {"bpm": 150}, top, bpm) == 0.0
    assert setflow.flow_cost(seq, {"bpm": 150}, {"name": "warm-up"}, bpm) == 0.0   # unshaped sets: nothing


def test_a_thin_crate_plays_longer_and_through_its_tempos_in_order():
    shape = {"Gabber": (26, 150, 200, -6, 0.9), "Techno": (60, 134, 146, -8, 0.9)}
    ev, pool = _shaped("1 h gabber go loco", _real_pool(5, shape))
    assert all(p.get("play_scale", 1) > 1 for p in ev["phases"])
    aims = [p["bpm_aim"] for p in ev["phases"]]
    assert aims == sorted(aims) and aims[-1] - aims[0] > 20


# ── every record plays long enough ───────────────────────────────────────
def test_a_late_entry_picks_its_mix_out_again():
    pool = _real_pool()
    phase = {"name": "peak", "energy": 0.9, "hard": False}
    t = max(pool, key=lambda x: x["mix_out"] - x["mix_in"])
    play_from, mix_out = planner.mix_points(t, phase)
    late = mix_out - 10.0
    pf, mo = setflow.points_from(t, phase, late, mix_out, planner._mix_points, 60.0)
    assert pf == late and (mo - pf >= 60.0 or mo >= t["mix_out"] - 1e-6)
    assert setflow.points_from(t, phase, play_from, mix_out, planner._mix_points, 60.0) == (play_from, mix_out)


def test_no_record_plays_under_a_minute_and_none_twice_in_a_planned_hour(tmp_path):
    from tests.test_dj_planner import _make_library
    lib, store = _make_library(tmp_path, per_playlist=40)
    for text in ("1 h techno go loco", "1 h gabber"):
        res = planner.plan(text, lib, store, llm=False, seed=2)
        tracks = res["tracks"]
        st = [t["set_time"] for t in tracks]
        assert st == sorted(st)
        ids = [t["track_id"] for t in tracks]
        assert len(ids) == len(set(ids))
        for a, b in zip(tracks, tracks[1:]):
            if not ((a.get("transition") or {}).get("fx") or {}).get("chop"):     # a quick-cut tease may be short
                assert b["set_time"] - a["set_time"] >= 55, (text, a["title"])


# ── the ending ───────────────────────────────────────────────────────────
def test_weak_ending_spots_a_drain_only_in_a_shaped_set():
    ev = {"minutes": 60, "phases": [{"name": "peak", "moment": "final", "minutes": 60}]}
    tracks = [{"set_time": 60.0 * i} for i in range(10)]
    bpms = [150, 152, 154, 156, 158, 160, 160, 160, 160, 150]
    heat = lambda i: 0.8
    assert setflow.weak_ending(ev, tracks, heat, lambda i: bpms[i])
    assert not setflow.weak_ending(ev, tracks, heat, lambda i: (bpms[:-1] + [160])[i])
    assert not setflow.weak_ending({"minutes": 60, "phases": [{"name": "peak"}]}, tracks, heat, lambda i: bpms[i])


def test_the_last_record_rides_out():
    ev = {"phases": [{"moment": "final"}]}
    entry = {"mix_out": 100.0, "transition": None}
    setflow.ride_out(ev, entry, {"mix_out": 240.0})
    assert entry["mix_out"] == 240.0


def test_slower_leftovers_at_the_end_move_into_the_climb():
    ev = {"phases": [{"name": "peak", "moment": "final"}]}
    seq = [{"bpm": b} for b in (150, 160, 170, 180, 185, 190, 195, 200, 200, 200, 192, 181)]
    out = setflow.tuck_tail(ev, seq, lambda t: t["bpm"])
    bpms = [t["bpm"] for t in out]
    assert bpms[-3:] == [200, 200, 200] and sorted(bpms) == sorted(t["bpm"] for t in seq)
    assert bpms == sorted(bpms)
    assert setflow.tuck_tail(ev, out, lambda t: t["bpm"]) is None
    assert setflow.tuck_tail({"phases": [{"name": "peak"}]}, seq, lambda t: t["bpm"]) is None


def test_each_tempo_block_goes_calm_to_hot_and_half_time_first():
    ev = {"phases": [{"name": "peak", "moment": "top"}]}
    mk = lambda b, e, raw=None: {"bpm_work": b, "bpm": raw or b, "energy01": e, "camelot": "8A"}
    seq = [mk(150, 0.5), mk(160, 0.9), mk(160, 0.4), mk(160, 0.6, raw=80), mk(165, 0.8), mk(165, 0.3), mk(165, 0.5, raw=82.5)]
    out = setflow.ripen(ev, seq, lambda t: t["bpm_work"], lambda a, b: 0.0)
    assert [t["energy01"] for t in out] == [0.5, 0.6, 0.4, 0.9, 0.5, 0.3, 0.8]
    assert setflow.ripen({"phases": [{"name": "peak"}]}, seq, lambda t: t["bpm_work"], lambda a, b: 0.0) is None


def test_a_half_time_record_costs_in_a_top_and_ends_no_set():
    bpm = lambda t: t["bpm_work"]
    top = {"moment": "top", "bpm": [165, 205], "bpm_aim": 195.0, "aimed": True}
    seq = [{"bpm_work": 195, "bpm": 195}]
    half = {"bpm_work": 196, "bpm": 98}
    assert setflow.flow_cost(seq, half, top, bpm) > setflow.flow_cost(seq, {"bpm_work": 196, "bpm": 196}, top, bpm)
    assert setflow.flow_cost(seq, half, dict(top, moment="breath"), bpm) < setflow.flow_cost(seq, half, top, bpm)


def test_a_big_record_that_landed_in_a_breath_trades_with_a_calm_top_record():
    ev = {"phases": [{"name": "peak", "moment": "top", "minutes": 4}, {"name": "peak", "moment": "breath", "minutes": 4},
                     {"name": "peak", "moment": "top", "minutes": 4}]}
    mk = lambda e, at: {"bpm_work": 145, "energy01": e, "camelot": "8A", "set_time": at}
    seq = [mk(0.8, 0), mk(0.6, 120), mk(0.9, 250), mk(0.7, 400), mk(0.85, 500)]
    out = setflow.fit_moments(ev, seq, seq, lambda t: t["bpm_work"], lambda a, b: 0.0)
    assert out[2]["energy01"] == 0.6 and out[1]["energy01"] == 0.9
    assert setflow.fit_moments({"phases": [{"name": "peak"}]}, seq, seq, lambda t: t["bpm_work"], lambda a, b: 0.0) is None
