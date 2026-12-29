"""Set flow (dj/setflow.py): one song once, a shaped peak, the tempo line, long enough plays, the ending."""
import random
import sqlite3

import pytest

from dj import critic, planner, setflow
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
    assert 2 <= moments.count("top") <= 4 and "breath" in moments      # a hot hour: tops of 3 records at most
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
    setflow.set_pace(ev)
    setflow.shape_peaks(ev, planner.play_target)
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
    assert all(p.get("thin") for p in ev["phases"])
    hard = [p.get("play_scale", 1) for p in ev["phases"] if p.get("moment") != "breath"]
    assert max(hard) <= setflow.STRETCH_MAX_HARD      # a hard crate keeps its pace as far as it can
    aims = [p["bpm_aim"] for p in ev["phases"]]
    assert aims == sorted(aims) and aims[-1] - aims[0] > 20
    shape = {"Deep House": (12, 118, 124, -9, 0.4), "Techno": (60, 134, 146, -8, 0.9)}
    ev, pool = _shaped("1 h deep house", _real_pool(5, shape))
    assert all(p.get("play_scale", 1) > 1 for p in ev["phases"] if not p.get("hard"))


def test_borrowed_records_keep_the_tempo():
    bpm = lambda t: t["bpm"]
    seq = [{"bpm": b} for b in (190, 195, 200)]
    more = [{"bpm": b} for b in (197, 202, 191, 200)]
    assert [t["bpm"] for t in setflow.fitting(seq, more, bpm)] == [197, 202]
    assert setflow.fitting(seq, [{"bpm": 133}], bpm) == []          # a drain, not a 266 a third up
    assert setflow.fitting(seq, [{"bpm": 230}], bpm) == []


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


# ── round 3: ranked energy, arc rules, key guard ─────────────────────────
def test_energy_is_ranked_inside_each_playlist():
    pool = [{"track_id": i, "playlist": "Old harcore", "energy01": 0.3 + i * 0.01} for i in range(10)]
    pool += [{"track_id": 100 + i, "playlist": "Techno", "energy01": 0.7 + i * 0.02} for i in range(10)]
    setflow.mark_heat(pool)
    assert pool[9]["heat"] == 1.0 and pool[0]["heat"] == 0.0          # the hottest hardcore record ranks top
    assert pool[19]["heat"] == 1.0 and setflow.rank(pool[5]) == pytest.approx(5 / 9, abs=1e-3)


def test_far_key_clash():
    from dj import rulebook
    assert rulebook.far_key_clash("9A", "5A") and rulebook.far_key_clash("11A", "4A")
    assert not rulebook.far_key_clash("8A", "8B") and not rulebook.far_key_clash("8A", "10A")
    assert not rulebook.far_key_clash("12A", "2B") and not rulebook.far_key_clash(None, "4A")


def _built(ranks, moments, bpm=145.0):
    phases = []
    for m in moments:                       # one phase per run of the same moment, 2 minutes a record
        if phases and phases[-1]["moment"] == m:
            phases[-1]["minutes"] += 2
        else:
            phases.append({"name": "peak", "moment": m, "minutes": 2})
    seq = [{"heat": r, "bpm_work": bpm, "bpm": bpm, "camelot": "8A"} for r in ranks]
    tracks = [{"set_time": 120.0 * i + 1} for i in range(len(seq))]
    return {"phases": phases}, seq, tracks


def test_arc_rules_and_their_repair():
    bpm = lambda t: t["bpm_work"]
    ev, seq, tracks = _built([0.9, 0.3, 0.8, 0.5, 0.95, 0.2], ["lift", "top", "breath", "top", "final", "final"])
    res = setflow.arc_faults(ev, seq, tracks, bpm)
    assert res["top_beats_lift"] == [0, 2] and res["breath_cooler"] == [0, 1] and res["final_rises"] == [0, 1]
    fixed = setflow.arc_repair(ev, seq, tracks, bpm, lambda a, b: False)
    res = setflow.arc_faults(ev, fixed, tracks, bpm)
    assert all(p == c for p, c in res.values()), res
    assert sorted(t["heat"] for t in fixed) == sorted(t["heat"] for t in seq)


def test_arc_repair_adds_far_key_clashes_only_for_the_arc_and_no_big_tempo_step():
    bpm = lambda t: t["bpm_work"]
    ev, seq, tracks = _built([0.9, 0.3, 0.8], ["lift", "top", "breath"])
    seq[0]["bpm_work"] = 160.0                      # the hot lift record is out of the top's tempo block
    out = setflow.arc_repair(ev, seq, tracks, bpm, lambda a, b: False) or seq
    assert out[0] is seq[0]                         # it stays in the lift: no 10 % tempo jump for the arc
    ev, seq, tracks = _built([0.5, 0.3, 0.8], ["lift", "top", "breath"])
    keys = ["8A", "8A", "2A"]
    for t, k in zip(seq, keys):
        t["camelot"] = k
    from dj import rulebook
    clash = lambda a, b: rulebook.far_key_clash(a["camelot"], b["camelot"])
    out = setflow.arc_repair(ev, seq, tracks, bpm, clash) or seq
    count = lambda q: sum(clash(a, b) for a, b in zip(q, q[1:]))
    assert count(out) <= count(seq) + setflow.ARC_CLASH_SLACK      # a clash more only to clear arc faults
    assert setflow._fault_count(setflow.arc_faults(ev, out, tracks, bpm)) < setflow._fault_count(setflow.arc_faults(ev, seq, tracks, bpm))
    ev, seq, tracks = _built([0.3, 0.5, 0.2], ["lift", "top", "breath"])    # nothing to clear: no clash added
    for t, k in zip(seq, ["8A", "8A", "2A"]):
        t["camelot"] = k
    out = setflow.arc_repair(ev, seq, tracks, bpm, clash) or seq
    assert count(out) <= count(seq)


def test_arc_repair_re_picks_a_record_when_no_swap_can_help():
    bpm = lambda t: t["bpm_work"]
    ev, seq, tracks = _built([0.9, 0.3, 0.4], ["lift", "top", "top"])
    seq[0]["bpm_work"] = 150.0                      # the hot lift record sits a block below the top
    for i, t in enumerate(seq):
        t["_song"] = i
    calm = {"heat": 0.1, "bpm_work": 150.0, "bpm": 150.0, "camelot": "8A", "_song": "calm"}
    half = {"heat": 0.99, "bpm_work": 145.0, "bpm": 72.5, "camelot": "8A", "_song": "half"}
    assert setflow.arc_repair(ev, seq, tracks, bpm, lambda a, b: False) is None
    out = setflow.arc_repair(ev, seq, tracks, bpm, lambda a, b: False, spares=[half, calm], fits=lambda t, i: True)
    assert out[0] is calm and half not in out       # a calmer lift record; never a half-time one in the top
    assert setflow.arc_repair(ev, seq, tracks, bpm, lambda a, b: False, spares=[calm], fits=lambda t, i: False) is None


def test_half_time_records_in_the_peak_are_found():
    ev, seq, tracks = _built([0.5, 0.6, 0.7], ["breath", "top", "final"], bpm=190.0)
    seq[0]["bpm"] = seq[2]["bpm"] = 95.0
    assert setflow.half_time_in_peak(ev, seq, tracks, lambda t: t["bpm_work"]) == [2]


def test_a_far_key_clash_is_never_blended(tmp_path):
    from tests.test_dj_planner import _make_library
    from dj import rulebook
    lib, store = _make_library(tmp_path, per_playlist=40)
    for text in ("1 h techno go loco", "house night 90 minutes"):
        res = planner.plan(text, lib, store, llm=False, seed=3)
        tr = res["tracks"]
        for a, b in zip(tr, tr[1:]):
            if rulebook.far_key_clash(a.get("camelot"), b.get("camelot")):
                assert a["transition"]["technique"] in rulebook.NO_GRID, (text, a["transition"]["technique"])


# ── round 3b: the gate on the finished plan, hot breaths, tempo steps, pace ──
def test_hardcore_heat_climbs_with_the_tempo():
    pool = [{"track_id": i, "playlist": "Old harcore", "bpm": 160 + 4 * i, "energy01": 0.6 - 0.03 * i} for i in range(10)]
    setflow.mark_heat(pool, lambda t: t["bpm"])
    assert pool[-1]["heat"] >= 0.5                      # the coldest record by energy alone (0.0), but the fastest
    assert sum(t["heat"] for t in pool[-3:]) > sum(t["heat"] for t in pool[:3]) - 0.5
    techno = [{"track_id": i, "playlist": "Techno", "bpm": 140 + i, "energy01": 0.9 - 0.05 * i} for i in range(10)]
    setflow.mark_heat(techno, lambda t: t["bpm"])
    assert techno[0]["heat"] == 1.0                     # other styles: energy only


def test_a_hot_set_breathes_one_record_and_steps_into_every_top():
    ev, pool = _shaped("1 h techno go loco", _real_pool())
    breaths = [p for p in ev["phases"] if p.get("moment") == "breath"]
    assert breaths and all(p["minutes"] * 60 <= planner.play_target(p) for p in breaths)   # one record
    aims = [p["bpm_aim"] for p in ev["phases"] if p.get("moment") in ("lift", "top", "final")]
    assert all(b >= a for a, b in zip(aims, aims[1:])) and aims[-1] > aims[0]


def test_hard_techno_plays_at_its_own_pace():
    ev = {"phases": [{"name": "peak", "hard": True, "genres": ["Hard techno", "Shranz"], "play_scale": 1.0},
                     {"name": "peak", "hard": True, "genres": ["Old harcore"]}]}
    setflow.set_pace(ev)
    setflow.set_pace(ev)                                # once only
    assert ev["phases"][0]["play_scale"] == setflow.PACE["hard_techno"]
    assert ev["phases"][1].get("play_scale", 1.0) == 1.0


def test_the_finished_plan_passes_the_arc_gate(tmp_path):
    """The arc gate runs last: the plan plan() returns is a fixed point of it (no repair the
    gate would still accept), and its arc faults are what the gate measured."""
    from tests.test_dj_planner import _make_library
    from dj import rulebook
    lib, store = _make_library(tmp_path, per_playlist=40)
    pool = planner.load_pool(lib, store)
    setflow.mark_songs(pool)
    setflow.mark_heat(pool, planner.work_bpm)
    by_id = {t["track_id"]: t for t in pool}
    res = planner.plan("house night 90 minutes", lib, store, llm=False, seed=2)   # the repair path (not a hot club set)
    ev, tracks = res["event"], res["tracks"]
    assert not any("slot" in t for t in tracks)
    seq = [by_id[t["track_id"]] for t in tracks]
    clash = lambda a, b: rulebook.far_key_clash(a.get("camelot"), b.get("camelot"))
    before = setflow.fault_count(setflow.arc_faults(ev, seq, tracks, planner.work_bpm))
    seq2, tracks2 = planner._arc_gate(ev, seq, tracks, None, 2, 0.0, pool, [], by_id, clash)
    assert setflow.fault_count(setflow.arc_faults(ev, seq2, tracks2, planner.work_bpm)) == before


# ── round 5: a hot club set by construction; its rules are hard checks ──────
def test_slot_template():
    for n in range(10, 45):
        for warm in (True, False):
            t = setflow.slot_template(n, warm)
            names = [m for m, _ in t]
            assert names[-1] == "final" and dict(t)["final"] == 2 and names.count("top") >= 2
            assert all(2 <= k <= 3 for m, k in t if m == "top") and all(k == 1 for m, k in t if m == "breath")
            assert ("warm-up" in names) == warm and 2 <= dict(t)["lift"] <= 3


@pytest.mark.parametrize("text", ["1 h techno go loco", "1 h gabber go loco", "techno peak 1 h"])
def test_a_hot_club_set_keeps_every_slot_rule(tmp_path, text):
    from tests.test_dj_planner import _make_library
    lib, store = _make_library(tmp_path, per_playlist=60)
    pool = planner.load_pool(lib, store)
    setflow.mark_songs(pool)
    setflow.mark_heat(pool, planner.work_bpm)
    by_id = {t["track_id"]: t for t in pool}
    for seed in (1, 2, 3):
        res = planner.plan(text, lib, store, llm=False, seed=seed)
        tracks = res["tracks"]
        if not all("slot" in t for t in tracks):
            assert "go loco" not in text                  # a go loco hour is always built by construction
            continue
        records = [by_id[t["track_id"]] for t in tracks]
        hm = {t["track_id"]: t["slot_heat"] for t in tracks}
        got = setflow.slot_faults(records, [t["slot"] for t in tracks], planner.work_bpm, lambda r: hm[r["track_id"]],
                                  res["event"]["_slot_rules"]["breath_depth"])
        assert all(p == c for p, c in got.values()), (text, seed, got)
        assert len({setflow.core_title(r) for r in records}) == len(tracks)       # no song twice, no two versions
        if "go loco" in text:
            assert tracks[0]["slot_heat"] >= setflow.GO_LOCO_FIRST and tracks[0]["slot"] == "lift"   # opens hot
            first_top = next(t for t in tracks if t["slot"] == "top")
            assert float(first_top["set_time"]) <= setflow.GO_LOCO_FIRST_TOP, first_top["set_time"]       # top by minute 5


def test_the_slot_rules_fail_a_set_that_breaks_them():
    rec = lambda heat, bpm, raw=0.7: {"heat": heat, "bpm": bpm, "energy01": raw}
    bpm = lambda t: t["bpm"]
    good = [rec(0.1, 140), rec(0.2, 140), rec(0.5, 142), rec(0.6, 142), rec(0.3, 142), rec(0.6, 144), rec(0.7, 144),
            rec(0.8, 146), rec(0.9, 146)]
    slots = ["lift", "lift", "top", "top", "breath", "top", "top", "final", "final"]
    assert all(p == c for p, c in setflow.slot_faults(good, slots, bpm).values())
    broken = {
        "top_size": (good[:4] + [rec(0.65, 142), rec(0.7, 142)] + good[4:], slots[:4] + ["top", "top"] + slots[4:]),
        "breath_one": (good[:5] + [rec(0.3, 142)] + good[5:], slots[:5] + ["breath"] + slots[5:]),
        "no_tempo_drop": (good[:5] + [rec(0.6, 140)] + good[6:], slots),
        "final_hot_last": (good[:7] + [rec(0.9, 146), rec(0.8, 146)], slots),
        "last_energy": (good[:8] + [rec(0.9, 146, raw=0.3)], slots),
        "tops_build": (good[:2] + [good[3], good[2]] + good[4:], slots),
    }
    for rule, (records, sl) in broken.items():
        got = setflow.slot_faults(records, sl, bpm)
        assert got[rule][0] < got[rule][1], rule


def test_a_thin_hot_crate_makes_a_shorter_set_not_a_broken_one(tmp_path):
    from tests.test_dj_planner import _make_library
    lib, store = _make_library(tmp_path, per_playlist=14)
    pool = planner.load_pool(lib, store)
    setflow.mark_songs(pool)
    setflow.mark_heat(pool, planner.work_bpm)
    by_id = {t["track_id"]: t for t in pool}
    res = planner.plan("1 h techno go loco", lib, store, llm=False, seed=1)
    tracks = res["tracks"]
    assert tracks and all("slot" in t for t in tracks)
    hm = {t["track_id"]: t["slot_heat"] for t in tracks}
    got = setflow.slot_faults([by_id[t["track_id"]] for t in tracks], [t["slot"] for t in tracks], planner.work_bpm,
                              lambda r: hm[r["track_id"]])
    assert all(p == c for p, c in got.values()), got
    assert any("small crate" in n for n in res["event"].get("_slot_notes") or [])


def test_two_versions_of_one_song_are_one_song():
    pool = [{"track_id": 1, "title": "The Enemy Between My Ears", "artist": "Sons Of Charlie"},
            {"track_id": 2, "title": "THE ENEMY BETWEEN MY EARS - HYPERTECHNO", "artist": "HYPERAVE, BASSTON"},
            {"track_id": 3, "title": "Sons Of Charlie - Techno", "artist": "Sons Of Charlie"},
            {"track_id": 4, "title": "Rotterdam", "artist": "Per Pleks"},
            {"track_id": 5, "title": "Rotterdam", "artist": "Somebody Else"}]
    setflow.mark_songs(pool)
    assert pool[0]["_song"] == pool[1]["_song"]
    assert setflow.core_title(pool[2]) == "techno"            # a title that is only a genre word stays the title
    assert pool[3]["_song"] != pool[4]["_song"]               # a short common title by two acts: two songs


def test_the_template_varies_its_tops():
    import random
    seen = set()
    for seed in range(8):
        t = setflow.slot_template(26, False, random.Random(seed))
        sizes = [k for m, k in t if m == "top"]
        assert not any(sizes[i] == sizes[i + 1] == sizes[i + 2] for i in range(len(sizes) - 2)), sizes
        seen.add(tuple(sizes))
    assert len(seen) > 1


def test_a_breath_is_not_a_hole_and_a_stall_is_measured():
    rec = lambda heat, bpm: {"heat": heat, "bpm": bpm, "energy01": 0.7}
    slots = ["lift", "lift", "top", "top", "breath", "top", "top", "final", "final"]
    deep = [rec(0.1, 140), rec(0.2, 140), rec(0.8, 142), rec(0.9, 142), rec(0.3, 142), rec(0.8, 144), rec(0.9, 144),
            rec(0.9, 146), rec(0.95, 146)]
    got = setflow.slot_faults(deep, slots, lambda t: t["bpm"])
    assert got["breath_depth"] == [0, 1]                    # 0.85 -> 0.3: a hole, not a breath
    assert setflow.tempo_stall([0, 300, 600, 900], [145, 145.4, 145, 148], end=1200) == 900
    assert setflow.tempo_stall([0, 300, 600], [140, 142, 144], end=900) == 300
    assert setflow._stall_count([148, 150, 150, 150.5, 152, 152]) == 3      # records in a row on one tempo


def test_a_level_fault_is_read_from_the_critic_notes():
    from dj import critic
    assert critic.level_noted(["level step +4.9 dB in one beat"]) and critic.level_noted(["hole of 2 beat(s)"])
    assert not critic.level_noted(["mix ends where the outgoing's section ends"]) and not critic.level_noted(None)


# ── a hot hour fills the hour with real plays (no record stretched past its outro) ──
HOT_CRATES = {"Techno": (70, 134, 152), "Hard Techno": (70, 148, 162), "Hardcore": (37, 150, 200)}   # hardcore: the real 37


def _hot_library(tmp_path, crates=HOT_CRATES):
    """library.db and dj.db with hot crates whose records have phrases every 8 bars and
    4-6.5 minute lengths (so a play target cuts them, as the real analysis does)."""
    from dj.store import Store
    rng = random.Random(11)
    lib = tmp_path / "library.db"
    conn = sqlite3.connect(lib)
    conn.executescript("""
        CREATE TABLE tracks (id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, title TEXT, artist TEXT,
                             duration INTEGER, size INTEGER, mtime REAL);
        CREATE TABLE playlists (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, folder TEXT);
        CREATE TABLE playlist_tracks (playlist_id INTEGER, track_id INTEGER, position INTEGER);
    """)
    store = Store(str(tmp_path / "dj" / "dj.db"))
    tid = 0
    for pid, (name, (n, lo, hi)) in enumerate(crates.items(), 1):
        conn.execute("INSERT INTO playlists VALUES (?, ?, 'folder', ?)", (pid, name, name))
        for i in range(n):
            tid += 1
            bpm = round(lo + (hi - lo) * (i + rng.random()) / n, 2)
            bar = 240.0 / bpm
            duration = rng.uniform(240, 390)
            phrases = [round(0.5 + k * 8 * bar, 3) for k in range(int((duration - 1) / bar) // 8 + 1)]
            mix_out = [p for p in phrases if p <= duration - 8 * bar][-1]
            conn.execute("INSERT INTO tracks VALUES (?, '/r', ?, ?, ?, ?, 10, 1.0)",
                         (tid, f"{name}/{i}.mp3", f"{name} record {i}", f"{name[:4]} act {i}", int(duration)))
            conn.execute("INSERT INTO playlist_tracks VALUES (?, ?, ?)", (pid, tid, i))
            store.save({"id": tid, "root": "/r", "relpath": f"{name}/{i}.mp3", "size": 10, "mtime": 1.0}, {
                "version": 1, "duration": round(duration, 2), "bpm": bpm, "camelot": rng.choice(["8A", "9A", "8B", "7A", "10A"]),
                "key": "A", "scale": "minor", "energy": round(-8 + rng.uniform(-3, 3), 2),
                "danceability": rng.uniform(1.0, 1.8), "replay_gain": -6.0, "mix_in": 0.5, "mix_out": mix_out,
                "intro_end": round(0.5 + 16 * bar, 3), "outro_start": mix_out, "bar_seconds": round(bar, 3),
                "phrases": phrases, "downbeat_confidence": 0.9, "beats": [], "downbeats": [],
                "grid_lock": "beat", "grid_error_ms": 1.0})
    conn.commit()
    conn.close()
    return str(lib), store.path


def _set_seconds(tracks):
    last = tracks[-1]
    return float(last["set_time"]) + float(last["mix_out"]) - float(last["play_from"])


def _head_then_full(text, lib, store, seed):
    """What the player asks: a 3-record head plan first, then the whole set with the head's
    event as `previous` and its first record playing."""
    import json
    head = planner.plan(text, lib, store, llm=False, seed=seed, head=3)
    previous = json.loads(json.dumps(head["event"]))          # as it comes back from dj_plans
    return planner.plan(text, lib, store, llm=False, seed=seed, previous=previous,
                        played=[head["tracks"][0]["track_id"]])


@pytest.mark.parametrize("text,style,crate", [("techno set 1h go loco", "techno", "Techno"),
                                              ("hard techno set 1h go loco", "hard_techno", "Hard Techno"),
                                              ("hardcore set 1h go loco", "hardcore", "Hardcore")])
def test_a_go_loco_hour_fills_the_hour_with_real_plays(tmp_path, text, style, crate, clean_set):
    lib, store = _hot_library(tmp_path, {crate: HOT_CRATES[crate]})
    pool = {t["track_id"]: t for t in planner.load_pool(lib, store)}
    counts = []
    for seed in (1, 2, 3):
        res = _head_then_full(text, lib, store, seed)
        tracks = res["tracks"]
        assert all("slot" in t for t in tracks)
        assert setflow.style_of(max(res["event"]["phases"], key=lambda p: p["energy"])) == style
        # every record plays inside itself: never past its analysed outro, nothing looped on
        for t in tracks:
            assert float(t["mix_out"]) <= float(pool[t["track_id"]]["mix_out"]) + 1e-6
        counts.append(len(tracks))
        got = _set_seconds(tracks) / 60
        if style == "hardcore":
            # 37 records: the set may end short (setflow.SHORT_OK and the small-crate note), never on repeats
            assert len({t["track_id"] for t in tracks}) == len(tracks)
            assert got >= 40, got
        else:
            assert 54 <= got <= 66, (seed, got, len(tracks))
    # the same words, another night's luck: about the same set (a re-plan that read one cut moment as the
    # whole peak swung a techno hour between 5 and 21 records)
    assert min(counts) >= 0.65 * max(counts), counts


def test_a_replan_starts_from_the_request_not_the_cut_moments(tmp_path, clean_set):
    lib, store = _hot_library(tmp_path)
    head = planner.plan("techno set 1h go loco", lib, store, llm=False, seed=2, head=3)
    asked = planner.as_asked(head["event"])
    assert [p.get("moment") for p in asked["phases"]] == [p.get("moment") for p in head["event"]["_base"]["phases"]]
    assert not any(k in asked for k in planner.PLANNED_KEYS)
    assert all(not p.get("moment") for p in asked["phases"])            # the parsed phases, no slot moments
    old = {k: v for k, v in head["event"].items() if k != "_base"}      # a plan saved before "_base" existed
    assert planner.as_asked(old) is None


def test_pool_can_keep_vocal_styles_to_measured_tracks(tmp_path, monkeypatch, clean_set):
    # DJ_POOL_VOCALS_MEASURED: a hip hop record only with its whole-track vocal curve; techno is never asked
    lib, store = _hot_library(tmp_path, {"Hiphop_and_Rap": (10, 88, 98), "Techno": (6, 134, 152)})
    every = planner.load_pool(lib, store)
    hh = [t["track_id"] for t in every if planner.track_style(t) in critic.VOCAL_GENRES]
    assert len(hh) == 10
    sung = set(hh[:4])
    monkeypatch.setattr(planner.vocal, "load_curves",
                        lambda path: {i: [{"whole": True, "beats": [0.0, 1.0], "vocal": [1, 0]}] for i in sung})
    assert len(planner.load_pool(lib, store)) == len(every)                 # off by default
    kept = planner.load_pool(lib, store, vocals_measured=True)
    assert {t["track_id"] for t in kept if planner.track_style(t) in critic.VOCAL_GENRES} == sung
    assert len(kept) == len(every) - 6
    monkeypatch.setenv("DJ_POOL_VOCALS_MEASURED", "on")
    assert len(planner.load_pool(lib, store)) == len(kept)


def test_a_clean_set_is_blends_only_with_nothing_performed_on_top(tmp_path, monkeypatch):
    # DJ_SET_STYLE=clean (the listener 2026-12-24): no layers, tricks, effects or jumps; smooth moves wherever one fits
    lib, store = _hot_library(tmp_path, {"Techno": HOT_CRATES["Techno"]})
    show = planner.plan("techno set 1h", lib, store, llm=False, seed=3)
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    clean = planner.plan("techno set 1h", lib, store, llm=False, seed=3)
    assert "perform" not in clean
    smooth = set(planner.BEAT_MATCHED) - {"chop"} | set(critic.BREAKDOWN_MOVES)
    techs = [t["transition"]["technique"] for t in clean["tracks"][:-1]]
    for t in clean["tracks"]:
        assert not t.get("jumps") and not t.get("tricks")
        tr = t.get("transition") or {}
        assert not tr.get("layers") and not tr.get("effects") and not tr.get("explore")
    assert sum(t in smooth for t in techs) >= 0.8 * len(techs), techs
    assert len(clean["tracks"]) >= 0.7 * len(show["tracks"])
    assert 50 <= _set_seconds(clean["tracks"]) / 60 <= 70


def test_a_clean_set_blends_only_club_tracks_with_a_locked_grid(tmp_path, monkeypatch):
    # v9: a clean set beat-matches every pair, so a club track without a grid locked onto its kicks stays out
    # (2568 -> 2553 flammed by 53 ms on 2026-12-24; disco, pop and hip hop records flammed 9-16 ms on 2026-12-26, so
    # every beat-matched style is under the rule, TIGHT_GRID_STYLES); the show sets and the full-song styles keep theirs
    lib, store = _hot_library(tmp_path, {"Techno": (8, 134, 152), "Jazz": (4, 88, 98)})
    every = planner.load_pool(lib, store)
    club = [t["track_id"] for t in every if planner.track_style(t) in planner.TIGHT_GRID_STYLES]
    song = [t["track_id"] for t in every if planner.track_style(t) not in planner.TIGHT_GRID_STYLES]
    assert "hiphop" in planner.TIGHT_GRID_STYLES and "disco" in planner.TIGHT_GRID_STYLES and "jazz" not in planner.TIGHT_GRID_STYLES
    assert len(club) == 8 and len(song) == 4
    conn = sqlite3.connect(store)
    for tid in (club[0], song[0]):
        conn.execute("UPDATE analysis SET data = json_set(data, '$.grid_lock', NULL) WHERE track_id = ?", (tid,))
    conn.execute("UPDATE analysis SET data = json_set(data, '$.grid_error_ms', 8.2) WHERE track_id = ?", (club[1],))
    conn.execute("UPDATE analysis SET data = json_set(data, '$.grid_error_ms', ?) WHERE track_id = ?",
                 (planner.CLEAN_GRID_MS, club[2]))
    conn.commit()
    conn.close()
    assert len(planner.load_pool(lib, store)) == len(every)
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    assert {t["track_id"] for t in planner.load_pool(lib, store)} == set(club[2:]) | set(song)



def test_a_fresh_pool_rests_what_was_heard_and_listed(tmp_path, monkeypatch):
    # DJ_POOL_FRESH (the listener 2026-12-24: "it always makes the same playlist"): heard and listed records rest,
    # the rest is drawn at random, a style never drops under FRESH_MIN_POOL, this set's own records stay
    import json as _json, time as _time
    lib, store = _hot_library(tmp_path, {"Techno": (140, 132, 140), "House": (20, 120, 128)})
    pool = planner.load_pool(lib, store)
    techno = [t["track_id"] for t in pool if planner.track_style(t) == "techno"]
    house = [t["track_id"] for t in pool if planner.track_style(t) == "house"]
    assert len(techno) == 140 and len(house) == 20
    now = _time.time()
    conn = sqlite3.connect(store)
    conn.execute("CREATE TABLE IF NOT EXISTS dj_events (id INTEGER PRIMARY KEY, received_at REAL, plan_id TEXT, type TEXT, "
                 "track_id INTEGER, next_track_id INTEGER, position REAL, value TEXT, technique TEXT, bars INTEGER, at REAL)")
    conn.execute("CREATE TABLE IF NOT EXISTS dj_plans (plan_id TEXT, created_at REAL, request TEXT, plan TEXT)")
    for k, tid in enumerate(techno[:10]):                       # heard yesterday
        conn.execute("INSERT INTO dj_events (received_at, type, track_id) VALUES (?, 'track_start', ?)", (now - 86400 - k, tid))
    conn.execute("INSERT INTO dj_events (received_at, type, track_id) VALUES (?, 'track_start', ?)", (now - 30 * 86400, techno[10]))
    for at, ids in ((now - 3600, techno[20:30]), (now - 20, techno[30:35]), (now - 3 * 86400, techno[35:40]),
                    (now - 1800, [techno[139]] + techno[40:45])):
        conn.execute("INSERT INTO dj_plans VALUES (?, ?, '{}', ?)", (f"p{at}", at, _json.dumps({"tracks": [{"track_id": i} for i in ids]})))
    conn.commit()
    conn.close()
    recent = planner.recent_tracks(store, now)
    assert set(recent) == set(techno[:10]) | set(techno[20:30]) | {techno[139]} | set(techno[40:45])   # month-old, a moment ago, 3 days: no
    assert set(planner.recent_tracks(store, now, own={techno[139]})) == set(techno[:10]) | set(techno[20:30])   # this set's own plan
    assert recent[techno[20]] > recent[techno[29]]                            # a listed set's opener counts as the latest
    floor = round(140 * planner.FRESH_MIN_SHARE)                              # 119: a style keeps 85 % of itself
    fresh = planner.freshen(pool, recent, {techno[0]}, random.Random(4))
    ids = [t["track_id"] for t in fresh]
    assert ids == sorted(ids, key=[t["track_id"] for t in pool].index)
    got = set(ids)
    # 114 rested: the 5 longest rested of the heard ones come back, the later heard and all listed ones rest
    assert len(got & set(techno)) == 1 + floor and set(techno[5:10]) <= got and techno[0] in got
    assert not got & (set(techno[1:5]) | set(techno[20:30]) | set(techno[40:45]) | {techno[139]})
    assert set(house) <= got                                                  # a small crate is left whole
    a, b = ({t["track_id"] for t in planner.freshen(pool, {}, set(), random.Random(k))} for k in (4, 5))
    assert len(a & set(techno)) == floor and a != b                           # nothing to rest: a random 119 of the 140
    few = planner.freshen(pool, {i: now - k for k, i in enumerate(techno[:100])}, set(), random.Random(1))
    back = {t["track_id"] for t in few} & set(techno[:100])
    assert len(back) == floor - 40 and back == set(techno[21:100])            # 40 rested: the longest rested come back
    assert planner.plan("techno set 30 min", lib, store, llm=False, seed=2)["tracks"] == planner.plan("techno set 30 min", lib, store, llm=False, seed=2)["tracks"]
    monkeypatch.setenv("DJ_POOL_FRESH", "on")
    a = [t["track_id"] for t in planner.plan("techno set 30 min", lib, store, llm=False)["tracks"]]
    assert not set(a) & (set(techno[1:5]) | set(techno[20:30]) | set(techno[40:45]))


def test_a_clean_set_plays_half_of_a_long_record_before_it_mixes_out(tmp_path, monkeypatch):
    # The listener 2026-12-24: "some songs are like 9 min in total, so 3 min for some of these songs": in a clean set a
    # club record plays CLEAN_PLAY_SHARE of itself (CLEAN_PLAY_MAX at most) before a mix out of it may start, and
    # LONG_PLAY_SHARE of itself (LONG_PLAY_MAX at most) by default (v10: 0.55 / 300 s and 0.6 / 330 s, the
    # set-programming research); the show sets and the fastest style keep MIN_MIX_SECONDS
    lib, store = _hot_library(tmp_path, {"Techno": (4, 134, 136)})
    track = dict(planner.load_pool(lib, store)[0])
    bar = float(track["bar_seconds"])
    whole = 600.0
    track.update(mix_in=0.0, mix_out=whole, duration=whole + 20, intro_end=16 * bar, _mix_points={},
                 phrases=[round(k * 16 * bar, 3) for k in range(1, int(whole / (16 * bar)))])
    phase = {"name": "peak", "energy": 0.8}
    assert planner.play_floor(track) == planner.MIN_MIX_SECONDS
    show = planner._mix_points(dict(track, _mix_points={}), phase)
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    assert planner.play_floor(track) == pytest.approx(planner.CLEAN_PLAY_MAX)
    assert planner.play_floor(dict(track, mix_out=300.0)) == pytest.approx(planner.CLEAN_PLAY_SHARE * 300.0)
    clean = planner._mix_points(dict(track, _mix_points={}), phase)
    assert clean[1] - clean[0] >= min(planner.LONG_PLAY_MAX, planner.LONG_PLAY_SHARE * whole) - 16 * bar > show[1] - show[0]
    starts = planner.mix_starts(track, clean[1], bar, play_from=0.0)
    assert starts[0] == clean[1] and min(starts) >= planner.CLEAN_PLAY_MAX
    monkeypatch.setattr(planner, "track_style", lambda t: "hardcore")
    assert planner.play_floor(track) == planner.MIN_MIX_SECONDS


def test_a_clean_blend_that_faults_plays_on_before_it_goes_early(monkeypatch):
    # a fault at the planned mix-out: the record's next phrases are tried first, then a start before play_floor
    # (marked "early"); when nothing blends the first answer stands
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    out = {"track_id": 1, "playlist": "Techno", "bpm": 135.0, "mix_in": 0.0, "mix_out": 400.0, "duration": 420.0,
           "phrases": [100.0, 200.0, 228.0, 256.0, 284.0, 312.0, 340.0]}
    inc = {"track_id": 2, "playlist": "Techno", "bpm": 135.0}
    fault = [critic.CLEAN_EXIT_NOTE]
    calls = []

    def chooser(good):
        def choose(o, i, *a, mix_out=None, **k):
            calls.append((mix_out, planner._FLOOR_OFF[0]))
            ok = good(mix_out, planner._FLOOR_OFF[0])
            return {"technique": "bass_swap" if ok else "echo_throw", "start": mix_out,
                    "critic": {"score": 0.5, "notes": [] if ok else list(fault)}}
        return choose

    monkeypatch.setattr(planner, "_choose_transition", chooser(lambda m, off: True))
    assert planner.choose_transition(out, inc, mix_out=200.0)["start"] == 200.0 and len(calls) == 1
    calls.clear()
    monkeypatch.setattr(planner, "_choose_transition", chooser(lambda m, off: m == 256.0))
    later = planner.choose_transition(out, inc, mix_out=200.0)
    assert later["start"] == 256.0 and "early" not in later and [c[0] for c in calls] == [200.0, 228.0, 256.0]
    calls.clear()
    monkeypatch.setattr(planner, "_choose_transition", chooser(lambda m, off: off))
    early = planner.choose_transition(out, inc, mix_out=200.0)
    assert early["early"] is True and early["technique"] == "bass_swap"
    assert len(calls) == 2 + planner.CLEAN_LATER_PHRASES and planner._FLOOR_OFF[0] is False
    calls.clear()
    monkeypatch.setattr(planner, "_choose_transition", chooser(lambda m, off: False))
    kept = planner.choose_transition(out, inc, mix_out=200.0)
    assert kept["technique"] == "echo_throw" and kept["start"] == 200.0 and "early" not in kept


def test_fits_borrowed_is_fitting_s_rule_for_one_record():
    bpm = lambda t: t["bpm"]
    seq = [{"bpm": 196}, {"bpm": 200}, {"bpm": 198}]
    assert setflow.fits_borrowed(seq, {"bpm": 197}, bpm)            # within BORROW_SAG under the 200 reached
    assert setflow.fits_borrowed(seq, {"bpm": 203}, bpm)            # within BLOCK_STEP over the last (198)
    assert not setflow.fits_borrowed(seq, {"bpm": 190}, bpm)        # sags under the tempo reached
    assert not setflow.fits_borrowed(seq, {"bpm": 230}, bpm)        # a jump
    assert not setflow.fits_borrowed(seq, {"bpm": 133}, bpm)        # read as a drain, not as a 266 a third up
    assert setflow.fits_borrowed([], {"bpm": 133}, bpm)             # nothing to keep the tempo of
    # the same verdicts fitting() gives record by record
    assert [t["bpm"] for t in setflow.fitting(seq, [{"bpm": 197}, {"bpm": 203}, {"bpm": 190}], bpm)] == [197, 203]
