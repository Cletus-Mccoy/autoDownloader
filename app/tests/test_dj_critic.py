"""The transition critic (dj/critic.py) and the breakdown moves it places."""
import pytest
import random

from dj import critic, learning, levels, planner, rulebook

BPM = 128.0
BAR = 240 / BPM


def _track(track_id, energy, bpm=BPM, camelot="8A", playlist="Techno", **extra):
    """A track with one downbeat per energy value (as the v2 analysis builds it),
    phrases every 8 bars, regular beats."""
    bar = 240 / bpm
    n = len(energy)
    base = {"track_id": track_id, "bpm": bpm, "camelot": camelot, "downbeat_confidence": 0.9,
            "bar_seconds": bar, "duration": n * bar + 2, "mix_in": 0.0, "mix_out": (n - 8) * bar,
            "intro_end": 0.0, "energy01": 0.6, "playlist": playlist, "artist": f"a{track_id}", "title": "t",
            "bar_energy": list(energy), "downbeats": [k * bar for k in range(n)],
            "phrases": [k * bar for k in range(0, n, 8)], "last_beat": n * bar}
    return {**base, **extra}


def _techno_out(breakdown=(144, 160)):
    """Groove from bar 16, one 16-bar breakdown, 200 bars."""
    e = [0.3] * 16 + [1.0] * 184
    a, b = breakdown
    e[a:b] = [0.25] * (b - a)
    return e


def _with_intro(quiet_bars=16, n=200):
    return [0.25] * quiet_bars + [1.0] * (n - quiet_bars)


class Rng(random.Random):
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


def test_sections_find_drops_breakdowns_and_fills():
    e = _techno_out()
    e[79] = 0.4                                         # a fill before bar 80
    s = critic.sections(_track(1, e))
    assert 16 in s["rises"] and 160 in s["rises"] and 144 in s["falls"] and 79 in s["fills"]
    assert critic.quiet_runs(_track(1, e)) == [(0, 16), (144, 160)]


def test_a_loud_snare_roll_bar_does_not_move_the_drop_a_bar_early():
    e = [0.3] * 16 + [1.0] * 32 + [0.3] * 16 + [1.0] * 32 + [0.3] * 16 + [1.0] * 88
    e[111] = 1.0                                       # the last bar of the build is loud
    s = critic.sections(_track(1, e))
    assert 112 in s["rises"] and 111 not in s["rises"]


def test_no_bar_energy_no_verdict():
    out = _track(1, [1.0] * 100)
    out.pop("bar_energy")
    assert critic.critique(out, _track(2, [1.0] * 100), "blend", 16, 100.0, 0.0) == (0.0, [])


def test_leaving_right_after_the_drop_is_a_fault():
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(8))
    early, notes = critic.critique(out, inc, "bass_swap", 8, 161 * BAR, 0.0)
    assert early < 0 and any("after its drop" in n for n in notes)
    later, _ = critic.critique(out, inc, "bass_swap", 8, 176 * BAR, 0.0)
    assert later > early


def test_the_incoming_drop_should_land_on_the_one(monkeypatch):
    # only the drop's place here: a blend over a quiet intro also dips in level (tested below)
    monkeypatch.setattr(critic, "level_faults", lambda *a, **k: [])
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(16))
    on_one, notes = critic.critique(out, inc, "blend", 8, 120 * BAR, 8 * BAR)       # drop at bar 8 of 8
    assert any("on the one" in n for n in notes)
    off, notes_off = critic.critique(out, inc, "blend", 8, 120 * BAR, 11 * BAR)    # drop at bar 5 of 8
    assert off < on_one and any("off the outgoing's phrase" in n for n in notes_off)


def test_a_hole_and_no_groove_after_the_mix():
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(32))
    score, notes = critic.critique(out, inc, "blend", 16, 136 * BAR, 0.0)   # into the breakdown, quiet intro
    assert score <= -0.5 and any("hole" in n for n in notes) and any("still quiet" in n for n in notes)


def test_a_hole_and_no_groove_after_the_mix_in_a_clean_set(clean_set):
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(32))
    score, notes = critic.critique(out, inc, "blend", 16, 136 * BAR, 0.0)   # into the breakdown, quiet intro
    assert score <= -0.5 and any("still quiet" in n for n in notes)
    # v8 techswap: as lagscope's mix_holes, the outgoing's own breakdown excuses the quiet there (the DJ follows it);
    # a full outgoing left for the same quiet intro is a hole
    assert not any(n.startswith("hole") for n in notes)
    score, notes = critic.critique(out, inc, "blend", 16, 112 * BAR, 0.0)
    assert any(n.startswith("hole") for n in notes) and any("still quiet" in n for n in notes)


def test_a_blend_that_takes_the_outgoing_away_at_full_energy_is_heard():
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(8))
    _, notes = critic.critique(out, inc, "bass_swap", 16, 100 * BAR, 0.0)
    assert any("full energy" in n for n in notes)
    _, notes = critic.critique(out, inc, "bass_swap", 16, 128 * BAR, 0.0)    # ends where the breakdown starts
    assert not any("full energy" in n for n in notes)


def test_vocal_over_vocal_in_hip_hop():
    out = _track(1, [1.0] * 120, bpm=90.0, playlist="Hiphop", intro_end=0.0, outro_start=110 * 240 / 90)
    inc = _track(2, [1.0] * 120, bpm=90.0, playlist="Hiphop", intro_end=0.0)
    long, notes = critic.critique(out, inc, "blend", 8, 60 * 240 / 90, 0.0, style="hiphop")
    assert any("vocal over vocal" in n for n in notes)
    cut, _ = critic.critique(out, inc, "cut", 1, 60 * 240 / 90, 0.0, style="hiphop")
    assert cut > long
    house, _ = critic.critique(out, inc, "blend", 8, 60 * 240 / 90, 0.0, style="house")
    assert house > long


def test_vocal_over_vocal_in_hip_hop_in_a_clean_set(clean_set):
    out = _track(1, [1.0] * 120, bpm=90.0, playlist="Hiphop", intro_end=0.0, outro_start=110 * 240 / 90)
    inc = _track(2, [1.0] * 120, bpm=90.0, playlist="Hiphop", intro_end=0.0)
    long, notes = critic.critique(out, inc, "blend", 8, 60 * 240 / 90, 0.0, style="hiphop")
    assert any("vocal over vocal" in n for n in notes)
    cut, _ = critic.critique(out, inc, "cut", 1, 60 * 240 / 90, 0.0, style="hiphop")
    assert cut > long
    house, hn = critic.critique(out, inc, "blend", 8, 60 * 240 / 90, 0.0, style="house")
    # (these flat test tracks have no breakdown: the v9 structure rule's note is not what is compared here)
    assert house + critic.LEVEL_STEP * any(n.startswith(critic.MID_GROOVE_NOTE) for n in hn) > long


def test_choose_transition_drops_in_where_the_outgoing_breakdown_would_drop():
    out = _track(1, _techno_out((144, 160)))          # analysed mix-out at bar 192, planned at 144
    inc = _track(2, _with_intro(16), camelot="9A")
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0), mix_out=144 * BAR, play_from=0.0)
    assert t["technique"] == "drop_in"
    assert abs(t["start"] - 160 * BAR) < 0.01 and abs(t["play_from"] - 16 * BAR) < 0.01
    assert t["bars"] == 1 and t["tempo"] == BPM and t["critic"]["score"] > 0
    other = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99), mix_out=144 * BAR,
                                      play_from=0.0)                 # not every time: then a blend may lead
    assert other["technique"] in planner.SMOOTH


def test_breakdown_swap_crosses_two_beatless_parts():
    out = _track(1, _techno_out((140, 160)), mix_out=144 * BAR)
    e = _with_intro(0)
    e[64:80] = [0.2] * 16                                   # the incoming's own breakdown
    inc = _track(2, e, bpm=130.0, camelot="8A")
    spots = critic.breakdown_spots(out, inc, 120 * BAR, 170 * BAR, 0.0, 150.0)
    assert "breakdown_swap" in spots
    start, entry, bars = spots["breakdown_swap"]
    assert abs(start - 144 * BAR) < 0.01 and abs(entry - 64 * 240 / 130) < 0.01 and bars == 4
    score, notes = critic.critique(out, inc, "breakdown_swap", 4, start, entry)
    assert score > 0 and "no beat to match" in notes[0]


def test_the_critic_moves_a_mix_off_a_fresh_drop():
    # mix_out a bar after the re-entry: the rules alone start there, the critic does not
    out = _track(1, _techno_out((120, 136)), mix_out=160 * BAR)
    inc = _track(2, _with_intro(8), camelot="8A")
    keep = planner.CRITIC_WEIGHT
    try:
        planner.CRITIC_WEIGHT = 0.0
        rules = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99), mix_out=137 * BAR,
                                          play_from=0.0)
    finally:
        planner.CRITIC_WEIGHT = keep
    judged = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99), mix_out=137 * BAR,
                                       play_from=0.0)
    s_rules = critic.critique(out, inc, rules["technique"], rules["bars"], rules["start"], rules["play_from"])[0]
    assert judged.get("critic", {}).get("score", 0.0) >= s_rules
    assert not any("after its drop" in n for n in judged.get("critic", {}).get("notes", []))


def test_mix_points_never_leave_a_few_bars_after_a_drop():
    t = _track(1, _techno_out((112, 128)), mix_out=190 * BAR)
    _, out = planner.mix_points(t, {"energy": 0.5})
    k = rulebook.bar_index(t, out)
    assert not 0 < k - 128 < 8


def test_the_breakdown_moves_are_registered():
    for t in critic.BREAKDOWN_MOVES:
        assert t in planner.TECHNIQUES and t in learning.TECHNIQUES and learning.TECHNIQUE_BASE[t] == "cut"
        assert t in rulebook.NO_GRID and t in planner.SMOOTH
    assert {"drop_in", "breakdown_swap"} <= rulebook.allowed("techno", rulebook.Situation())
    assert rulebook.breakdown_moves("hiphop", rulebook.Situation()) == []
    # they never take a place in the style's beat-matched order
    assert all(t not in critic.BREAKDOWN_MOVES for t, _ in rulebook.moves("house", rulebook.Situation()))


def test_hip_hop_tracks_play_their_best_part_not_the_whole_song():
    e = [0.3] * 8 + [1.0] * 192
    hiphop = _track(1, e, bpm=90.0, playlist="Hiphop", mix_out=190 * 240 / 90, intro_end=8 * 240 / 90)
    techno = _track(1, e, bpm=90.0, playlist="Techno", mix_out=190 * 240 / 90, intro_end=8 * 240 / 90)
    assert planner.mix_points(hiphop, {"energy": 0.8})[1] < planner.mix_points(techno, {"energy": 0.8})[1]
    assert rulebook.moves("hiphop", rulebook.Situation())[0] == ("blend", 4)


def test_a_stretched_beat_match_is_faulted_and_32_bar_starts_preferred():
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(8), bpm=136.0)
    _, notes = critic.critique(out, inc, "bass_swap", 8, 176 * BAR, 0.0)
    assert any("stretched" in n for n in notes)
    _, notes = critic.critique(out, _track(2, _with_intro(8)), "bass_swap", 8, 112 * BAR, 0.0)
    assert any("32-bar count" in n for n in notes)            # bar 112 = 3 x 32 after the drop at 16


def test_never_the_same_move_three_times_in_a_row():
    out = _track(1, _techno_out((144, 160)))
    inc = _track(2, _with_intro(16), camelot="9A")
    first = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0), mix_out=144 * BAR,
                                      play_from=0.0)
    assert first["technique"] == "drop_in"
    third = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0), mix_out=144 * BAR,
                                      play_from=0.0, recent=("drop_in", "drop_in"))
    assert third["technique"] != "drop_in"


def test_the_order_search_pays_for_what_the_critic_still_faults():
    cache = {}
    out, inc = _track(1, _techno_out()), _track(2, _with_intro(16), camelot="9A")
    phase = {"name": "peak", "energy": 0.8}
    technique, verdict = planner._pair_choice(cache, out, inc, phase)
    cost = planner._pair_cost(cache, out, inc, phase)
    assert cost == (0.0 if technique in planner.SMOOTH else planner.UNMATCHED) \
        + planner.PAIR_CRITIC * max(0.0, -verdict)


# ── the heard level (dj/levels.py: lagscope's level checks on the modelled master) ──
def _kinds(out, inc, technique, bars, start, entry, swap_at=0.5):
    return {k for k, _ in critic.level_faults(out, inc, technique, bars, start, entry, swap_at)}


def test_a_groove_to_groove_swap_or_blend_has_no_level_fault():
    out, inc = _track(1, [1.0] * 200), _track(2, [1.0] * 200)
    assert _kinds(out, inc, "bass_swap", 16, 150 * BAR, 16 * BAR) == set()
    assert _kinds(out, inc, "blend", 16, 150 * BAR, 16 * BAR) == set()


def test_a_chop_into_a_quiet_intro_is_a_step_and_a_hole():
    out, inc = _track(1, [1.0] * 200), _track(2, _with_intro(16))
    kinds = _kinds(out, inc, "chop", 8, 150 * BAR, 0.0)
    assert "step" in kinds and "hole" in kinds
    assert _kinds(out, inc, "chop", 8, 150 * BAR, 16 * BAR) == set()     # into the groove: fine


def test_a_quiet_bar_after_the_mix_is_a_hole():
    e = [1.0] * 200
    e[16:18] = [0.2, 0.2]                               # the incoming's own break right after a 16-bar mix
    out, inc = _track(1, [1.0] * 200), _track(2, e)
    assert "hole" in _kinds(out, inc, "bass_swap", 16, 150 * BAR, 0.0)


def test_a_cut_may_step_a_drop_in_only_up():
    out = _track(1, [1.0] * 150 + [0.3] * 50)            # outgoing in its breakdown
    inc = _track(2, _with_intro(16))
    assert "step" not in _kinds(out, inc, "cut", 1, 160 * BAR, 16 * BAR)
    assert "step" not in _kinds(out, inc, "drop_in", 1, 160 * BAR, 16 * BAR)
    loud, quiet = _track(1, [1.0] * 200), _track(2, [0.3] * 200)
    assert "step" in _kinds(loud, quiet, "drop_in", 1, 150 * BAR, 0.0)


def test_lagscope_hears_a_fill_right_before_the_mix():
    e = [1.0] * 200
    e[149] = 0.4                                         # a break bar, then the bar the mix starts on
    out, inc = _track(1, e), _track(2, [1.0] * 200)
    assert "step" in _kinds(out, inc, "bass_swap", 16, 150 * BAR, 16 * BAR)
    assert "step" not in _kinds(out, inc, "bass_swap", 16, 152 * BAR, 16 * BAR)


def test_the_measured_bands_beat_the_bar_energy_guess():
    out, inc = _track(1, [1.0] * 200), _track(2, [1.0] * 200)
    n = 200 * 4
    for t in (out, inc):
        t["energy"] = -8.0
        t["beats"] = [k * BAR / 4 for k in range(n)]
        t["beat_k_db"], t["beat_low_db"] = [-9.0] * n, [-12.0] * n
    assert _kinds(out, inc, "bass_swap", 16, 150 * BAR, 16 * BAR) == set()
    for k in range(600 + 20, 600 + 24):                  # the outgoing's bass stops for a beat in the mix
        out["beat_low_db"][k] = -40.0
    out.pop("_powers", None)
    assert "bass" in _kinds(out, inc, "bass_swap", 16, 150 * BAR, 16 * BAR)


def test_a_bassline_on_every_other_beat_is_the_music_not_a_step():
    out, inc = _track(1, [1.0] * 200), _track(2, [1.0] * 200)
    n = 200 * 4
    for t in (out, inc):
        t["energy"] = -8.0
        t["beats"] = [k * BAR / 4 for k in range(n)]
        t["beat_k_db"] = [-9.0] * n
        t["beat_low_db"] = [-12.0 if k % 2 == 0 else -40.0 for k in range(n)]
    assert _kinds(out, inc, "blend", 16, 150 * BAR, 16 * BAR) == set()
    raw = levels.checks(out, inc, "blend", 16, 150 * BAR, 16 * BAR, raw=True)
    assert "bass" in raw["faults"]          # lagscope hears the pattern as steps


def test_the_loop_model_plays_the_bars_the_engine_loops():
    """dj_core.js: a loop is the loop_bars bars ending one bar before the mix, played on from its second bar,
    so its first bar is heard after loop_bars - 1 bars. The model read the bar between the loop and the mix
    there instead (tier 1 goloco-s2:1, 2026-12-23: the engine played a quiet first bar the model never saw)."""
    n = 200 * 4
    def banded(tid):
        t = _track(tid, [1.0] * 200)
        t["energy"] = -8.0
        t["beats"] = [k * BAR / 4 for k in range(n)]
        t["beat_k_db"], t["beat_low_db"] = [-9.0] * n, [-12.0] * n
        return t
    ko = 150
    for technique, lb in (("loop_bass", 8), ("loop_blend", 4)):    # heard while the outgoing is still full up
        out, inc = banded(1), banded(2)
        for k in range((ko - lb - 1) * 4, (ko - lb) * 4):     # the loop's first bar is quiet
            out["beat_k_db"][k], out["beat_low_db"][k] = -40.0, -40.0
        m = levels.master(out, inc, technique, 16, ko * BAR, 16 * BAR, loop_bars=lb, raw=True)[0]
        k = levels.PRE + 4 * (lb - 1)                   # mix beat where the loop's first bar comes back
        assert m[k:k + 4].max() < m[k - 4:k].min() - 1.0, (technique, m[k - 4:k + 8])
        assert m[k + 4:k + 8].min() > m[k:k + 4].max() + 1.0      # and the bar after it is the groove again


def test_a_loop_is_judged_on_what_it_replays_not_on_the_track_played_on(clean_set):
    """lagscope counts a step as the mix's when the outgoing played on would not make it: a loop's own short
    stop is heard again out of place (tier 1 hardtechno-s2:17, goloco-s2:1: -3 and -6 dB, the model's
    steady levels called them the music). A bassline on every other beat stays the music in a loop too."""
    n = 200 * 4
    def banded(tid, low=lambda k: -12.0):
        t = _track(tid, [1.0] * 200)
        t["energy"] = -8.0
        t["beats"] = [k * BAR / 4 for k in range(n)]
        t["beat_k_db"], t["beat_low_db"] = [-9.0] * n, [low(k) for k in range(n)]
        return t
    ko = 150
    out, inc = banded(1), banded(2)
    assert levels.checks(out, inc, "loop_bass", 16, ko * BAR, 16 * BAR, loop_bars=8)["faults"] == []
    k = (ko - 7) * 4 + 1                                 # one beat of the loop's bars stops (heard 6 bars into the mix)
    out["beat_k_db"][k], out["beat_low_db"][k] = -30.0, -40.0
    out.pop("_powers", None)
    r = levels.checks(out, inc, "loop_bass", 16, ko * BAR, 16 * BAR, loop_bars=8)
    assert {"step", "bass"} <= set(r["faults"]), r
    assert "level step" in " ".join(t for _, t in critic.level_faults(out, inc, "loop_bass", 16, ko * BAR, 16 * BAR, loop_bars=8))
    out = banded(1, low=lambda k: -12.0 if k % 2 == 0 else -40.0)
    inc = banded(2, low=lambda k: -12.0 if k % 2 == 0 else -40.0)
    assert levels.checks(out, inc, "loop_blend", 16, ko * BAR, 16 * BAR, loop_bars=8)["faults"] == []


def test_a_level_fault_lowers_the_verdict():
    out, inc = _track(1, [1.0] * 200), _track(2, _with_intro(16))
    bad, notes = critic.critique(out, inc, "chop", 8, 150 * BAR, 0.0)
    good, _ = critic.critique(out, inc, "chop", 8, 150 * BAR, 16 * BAR)
    assert bad < good and any("level step" in n for n in notes)


def test_the_bass_swap_moves_to_where_the_outgoing_kick_goes():
    e = [1.0] * 200
    e[155:170] = [0.3] * 15
    out, inc = _track(1, e), _track(2, [1.0] * 200)
    assert abs(critic.swap_point(out, inc, 16, 150 * BAR, 16 * BAR) - 5 / 16) < 1e-6


def test_a_breakdown_swap_hands_the_lows_over():
    """A trance breakdown keeps its bassline: an equal-power crossfade alone played both basslines
    full for 4-6 beats (826 -> 937, 961 -> 1128) and, into a breakdown without bass, dropped the
    outgoing's last bass beat 16 dB at once (950 -> 1076). The lows now hand over on their own:
    no clash, no bass step."""
    n = 200 * 4
    def bassy(tid, low_db):
        t = _track(tid, [1.0] * 200, playlist="Trance")
        t["energy"] = -8.0
        t["beats"] = [k * BAR / 4 for k in range(n)]
        t["beat_k_db"], t["beat_low_db"] = [-9.0] * n, [low_db] * n
        return t
    for bars in (2, 4):
        res = levels.checks(bassy(1, -12.0), bassy(2, -12.0), "breakdown_swap", bars, 150 * BAR, 16 * BAR, raw=True)
        assert res["clash"] == 0 and "clash" not in res["faults"], res
        res = levels.checks(bassy(1, -12.0), bassy(2, -40.0), "breakdown_swap", bars, 150 * BAR, 16 * BAR, raw=True)
        assert "bass" not in res["faults"]
    out, inn = levels.curves("breakdown_swap", 4)
    assert out["low"][0][1] == 0.0 and inn["low"][0][1] == levels.KILL_DB and inn["low"][-1][1] == 0.0


def _measured(energy_bars, k_db=-9.0, low_db=-12.0):
    """A track with measured per-beat bands (4 beats a bar), flat unless changed."""
    t = _track(len(energy_bars), energy_bars)
    n = len(energy_bars) * 4
    t["energy"] = -8.0
    t["beats"] = [k * BAR / 4 for k in range(n)]
    t["beat_k_db"], t["beat_low_db"] = [k_db] * n, [low_db] * n
    return t


def test_a_chop_stay_on_the_decks_own_one_beat_stop_is_a_dip(clean_set):
    # v6 run, chop 1834 -> 1348: the outgoing's last one-beat stay fell on its own stop
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    start = 150 * BAR
    res = levels.checks(out, inc, "chop", 8, start, 16 * BAR, chop="quick")
    assert "dip" not in res["faults"]
    k = 600 + 31                                          # the quick pattern's last stay is the outgoing's, on beat 31
    out["beat_k_db"][k], out["beat_low_db"][k] = -22.0, -40.0
    out.pop("_powers", None)
    res = levels.checks(out, inc, "chop", 8, start, 16 * BAR, chop="quick")
    assert "dip" in res["faults"] and res["dip"] == [31]
    # the outgoing's stop on a beat the incoming has (quick: in 24-25, out 26-27, in 28, out 29, in 30, out 31): no dip
    out["beat_k_db"][k], out["beat_low_db"][k] = -9.0, -12.0
    out["beat_k_db"][600 + 28], out["beat_low_db"][600 + 28] = -22.0, -40.0
    out.pop("_powers", None)
    assert "dip" not in levels.checks(out, inc, "chop", 8, start, 16 * BAR, chop="quick")["faults"]


def test_a_drop_in_one_beat_before_the_incoming_drop_is_a_dip(clean_set):
    # v6 run, drop_in 1804 -> 1313: the outgoing full, the incoming entered on its quiet beat before the drop
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    for k in range(64 - 8, 64):                           # the incoming's build, quiet, then its drop on beat 64
        inc["beat_k_db"][k], inc["beat_low_db"][k] = -22.0, -38.0
    assert "dip" in levels.checks(out, inc, "drop_in", 1, 150 * BAR, 63 * BAR / 4)["faults"]
    assert "dip" not in levels.checks(out, inc, "drop_in", 1, 150 * BAR, 64 * BAR / 4)["faults"]


def test_a_drop_in_from_a_quiet_breakdown_onto_a_breath_is_no_dip():
    # the outgoing in its breakdown: a quiet first beat of the incoming is no dip the switch made
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    for k in range(560, 660):
        out["beat_k_db"][k], out["beat_low_db"][k] = -24.0, -45.0
    for k in range(64 - 8, 64):
        inc["beat_k_db"][k], inc["beat_low_db"][k] = -22.0, -38.0
    assert "dip" not in levels.checks(out, inc, "drop_in", 1, 150 * BAR, 63 * BAR / 4)["faults"]


def test_an_fx_exit_hears_the_incoming_from_its_entry_on_the_drop():
    # v8 exits: dj_core.js transitionWindow runs an FX technique's incoming muted from `bars` bars before the drop,
    # so the drop plays its play_from. Hip hop 1517 -> 1618: an echo throw onto the record's quiet first bar was
    # modelled 2 bars later (clean) and measured a 4-beat hole.
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    for k in range(16 * 4, 17 * 4):                       # the incoming's quiet first bar, from its entry
        inc["beat_k_db"][k], inc["beat_low_db"][k] = -24.0, -40.0
    res = levels.checks(out, inc, "echo_throw", 2, 150 * BAR, 16 * BAR)
    assert {"step", "hole"} <= set(res["faults"])
    assert "hole" not in levels.checks(out, inc, "echo_throw", 2, 150 * BAR, 17 * BAR)["faults"]
    # a blend still hears its incoming from the entry at the mix start: the quiet bar is under the fade-in
    assert "hole" not in levels.checks(out, inc, "blend", 8, 150 * BAR, 16 * BAR)["faults"]


def test_an_fx_exit_onto_a_quiet_first_beat_is_a_bass_fault(clean_set):
    # hip hop 1584 -> 2453: a spinback onto a record whose first beat has no bass; steady() smooths one beat away,
    # the switch (lagscope's mix-made rule on the measured beats) does not
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    inc["beat_low_db"][64] = -45.0
    res = levels.checks(out, inc, "spinback", 1, 150 * BAR, 16 * BAR)
    assert res["switch"][1] < -levels.BASS_STEP_DB and "bass" in res["faults"]


def test_an_fx_exit_lands_on_the_incomings_full_level(clean_set):
    # v8 exits, hip hop 1627 -> 1661: the incoming's bass came in one beat after its entry and the outgoing's last
    # beat was its own bass dip, so beat against beat made no step; on the drop the bass fell 11.6 dB (lagscope)
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    i0 = levels.beat_index(out, 150 * BAR) + levels.mix_beats("scratch_in", 1) - 1
    out["beat_low_db"][i0] = -45.0
    inc["beat_low_db"][64] = -45.0
    res = levels.checks(out, inc, "scratch_in", 1, 150 * BAR, 16 * BAR)
    assert res["switch"][1] < -levels.BASS_STEP_DB and "bass" in res["faults"]
    inc["beat_low_db"][64] = inc["beat_low_db"][65]           # the bass on the one: lands
    inc.pop("_powers", None)
    res = levels.checks(out, inc, "scratch_in", 1, 150 * BAR, 16 * BAR)
    assert "bass" not in res["faults"]


def test_an_fx_exit_may_rise_onto_the_drop(clean_set):
    # the incoming hits fuller than the thrown-out outgoing: the drop, not a fault (lagscope FX_EXITS); a fall is
    out, inc = _measured([1.0] * 200, low_db=-24.0), _measured([1.0] * 200, low_db=-6.0)
    res = levels.checks(out, inc, "echo_throw", 2, 150 * BAR, 16 * BAR)
    assert res["switch"][1] > levels.BASS_STEP_DB and "bass" not in res["faults"]
    res = levels.checks(inc, out, "echo_throw", 2, 150 * BAR, 16 * BAR)
    assert "bass" in res["faults"]


def test_the_groove_starts_where_the_bassline_does(clean_set):
    # v8 exits, hip hop 1616: an intro as loud as the verse but without its bass was taken for the groove, and an FX
    # exit dropped onto it (-11.5 dB bass on the one); the groove entry is the first bar with the bassline
    t = _measured([1.0] * 200)
    for k in range(0, 3 * 4):
        t["beat_low_db"][k] = -30.0
    assert planner._groove_start(t, 0.0, 1e9) == pytest.approx(3 * BAR)
    full = _measured([1.0] * 200)
    assert planner._groove_start(full, 0.0, 1e9) is None        # in the groove from the start


def test_a_hot_master_is_trimmed_down_to_the_target():
    """v8 techswap: the trim floor was -15 dB; a master whose loud part is -2.5 dB played 2.5 dB over the target
    (go loco 1914, a 2.6 dB drop on its bass swap into 2571). dj_core.js trimGain has the same floor."""
    assert levels.trim_db({"energy": -2.5}) == pytest.approx(levels.LOUD_TARGET_DB + 2.5)
    assert levels.trim_db({"energy": 40.0}) == levels.TRIM_LO == -20.0


def test_the_incomings_own_stop_after_the_outgoing_left_is_a_hole(clean_set):
    """v8 techswap, go loco 1325 -> 1321 (16-bar bass swap): the incoming's own 3-beat stop, 9 dB under its level,
    came as the outgoing faded out; lagscope measured a hole, the model's old compressor curve shrank the dip to
    -6.5 dB. Holes are measured as the limiter master plays them, and the outgoing's own break still excuses one."""
    start = 150 * BAR
    out, inc = _measured([1.0] * 200), _measured([1.0] * 200)
    ki = levels.beat_index(inc, 16 * BAR)
    for k in range(ki + 60, ki + 63):
        inc["beat_k_db"][k], inc["beat_low_db"][k] = -18.0, -21.0
    r = levels.checks(out, inc, "bass_swap", 16, start, 16 * BAR)
    assert "hole" in r["faults"] and r["hole"] >= 1
    ko = levels.beat_index(out, start)
    for k in range(ko + 58, ko + 70):                    # the outgoing breaks there by itself too: the DJ follows it
        out["beat_k_db"][k], out["beat_low_db"][k] = -20.0, -23.0
    out.pop("_powers", None), out.pop("_steady", None), out.pop("_full_k", None)
    assert "hole" not in levels.checks(out, inc, "bass_swap", 16, start, 16 * BAR)["faults"]


def test_a_track_is_not_taken_away_mid_groove(clean_set):
    # v9 structure (the listener 2026-12-24): groove until bar 96, breakdown 96-112, groove again
    e = [0.4] * 8 + [1.0] * 88 + [0.2] * 16 + [1.0] * 48
    out = _track(1, e)
    inc = _track(2, _with_intro(16), camelot="9A")
    assert critic.mid_groove(out, 72) and critic.mid_groove(out, 88)       # full before and after
    assert not critic.mid_groove(out, 96) and not critic.mid_groove(out, 95)   # where it falls into its breakdown
    e2 = list(e); e2[87] = 0.4                                             # a fill bar is not a section end
    assert critic.mid_groove(_track(3, e2), 88)
    mid, notes = critic.critique(out, inc, "bass_swap", 8, 56 * BAR, 0.0, style="techno")
    assert any(n.startswith(critic.MID_GROOVE_NOTE) for n in notes) and critic.level_noted(notes)
    # v10: a 16-bar EQ blend thins the outgoing away under the incoming: leaving mid-groove is noted, not a fault
    # (an incoming with its groove from bar 0, so no level step of its own)
    full = _track(4, [1.0] * 200, camelot="9A")
    mid16, notes = critic.critique(out, full, "bass_swap", 16, 56 * BAR, 0.0, style="techno")
    assert any(n.startswith("outgoing leaves mid-groove under a 16-bar blend") for n in notes) and not critic.level_noted(notes)
    end, notes = critic.critique(out, full, "bass_swap", 16, 80 * BAR, 0.0, style="techno")
    assert not any("mid-groove" in n for n in notes) and end > mid16
    end, notes = critic.critique(out, inc, "bass_swap", 16, 80 * BAR, 0.0, style="techno")
    assert any("drop swap" in n for n in notes)                            # the incoming's drop lands on bar 16 too
    throw, notes = critic.critique(out, inc, "echo_throw", 2, 70 * BAR, 16 * BAR, style="techno")
    assert any(n.startswith(critic.MID_GROOVE_NOTE) for n in notes)        # an effect exit is no excuse
    _, notes = critic.critique(out, inc, "echo_throw", 2, 70 * BAR, 16 * BAR, style="hiphop")
    assert not any(n.startswith(critic.MID_GROOVE_NOTE) for n in notes)    # vocal styles: the line rules instead


def test_the_planner_ends_a_blend_where_the_outgoing_breaks_down(clean_set):
    e = [0.4] * 8 + [1.0] * 88 + [0.2] * 16 + [1.0] * 48 + [0.3] * 16
    out = _track(1, e)
    inc = _track(2, _with_intro(16), camelot="9A")
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99), mix_out=72 * BAR, play_from=0.0)
    notes = (t.get("critic") or {}).get("notes") or []
    assert not any(n.startswith(critic.MID_GROOVE_NOTE) for n in notes), (t, notes)
    k_leave = round(t["start"] / BAR) + (t["bars"] if t["technique"] in planner.BEAT_MATCHED else 0)
    assert not critic.mid_groove(out, k_leave), t
