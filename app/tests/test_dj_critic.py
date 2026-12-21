"""The transition critic (dj/critic.py) and the breakdown moves it places."""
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
