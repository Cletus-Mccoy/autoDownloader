"""v8 vocals: the measured vocal curve (dj/vocal.py) and the rule that two vocals are never
heard together at full level (critic.vocal_checks, planner._vocal_rule)."""
import random

from dj import critic, planner, tricks, vocal

BPM = 90.0
BAR = 240 / BPM
N = 120


def _curve(sung_bars, n=N, bar=BAR, whole=True):
    """A whole-track curve: 4 beats a bar, presence 1.0 on the bars in `sung_bars`."""
    beats = [k * bar / 4 for k in range(4 * n)]
    return [{"start": 0.0, "end": beats[-1], "beats": beats,
             "vocal": [1.0 if (j // 4) in sung_bars else 0.0 for j in range(4 * n)], "whole": whole}]


def _track(track_id, sung_bars, playlist="Hiphop and Rap", energy=None, **extra):
    """A hip hop record at 90 BPM: groove throughout, phrases every 8 bars, vocals on `sung_bars`."""
    e = energy or [1.0] * N
    base = {"track_id": track_id, "bpm": BPM, "camelot": "8A", "downbeat_confidence": 0.9, "bar_seconds": BAR,
            "duration": N * BAR + 2, "mix_in": 0.0, "mix_out": (N - 8) * BAR, "intro_end": 0.0, "energy01": 0.5,
            "playlist": playlist, "artist": f"a{track_id}", "title": "t", "bar_energy": list(e),
            "downbeats": [k * BAR for k in range(N)], "phrases": [k * BAR for k in range(0, N, 8)],
            "last_beat": N * BAR, "vocal_curve": _curve(set(sung_bars))}
    return {**base, **extra}


ALL = range(N)


# ── the curve ───────────────────────────────────────────────────────────
def test_presence_curve_tells_a_vocal_from_stem_leakage():
    sung = [(-14.0, -17.0)] * 8                    # the vocal stem is a real share of the mix
    leak = [(-14.0, -38.0)] * 8                    # Spleeter's hat and snare leakage
    curve = vocal.presence_curve(sung + leak + sung)
    assert min(curve[:7]) >= vocal.ON and max(curve[9:15]) < 0.1 and min(curve[17:]) >= vocal.ON


def test_presence_curve_one_stray_beat_does_not_count():
    levels = [(-14.0, -40.0)] * 5 + [(-14.0, -15.0)] + [(-14.0, -40.0)] * 5 + [(-14.0, -15.0)] * 12
    assert vocal.presence_curve(levels)[5] < vocal.ON


def test_sung_at_knows_only_where_it_measured():
    t = {"vocal_curve": [{"start": 10.0, "end": 20.0, "beats": [10.0 + k * 0.5 for k in range(21)],
                          "vocal": [1.0] * 10 + [0.0] * 11}]}
    assert vocal.sung_at(t, 11.0) is True and vocal.sung_at(t, 17.0) is False
    assert vocal.sung_at(t, 5.0) is None and vocal.sung_at(t, 40.0) is None
    assert not vocal.measured(t) and vocal.measured({"vocal_curve": _curve({1})})
    assert vocal.sung_share(t, 10.0, 15.0, 0.5) == 1.0 and vocal.sung_share(t, 5.0, 15.0, 0.5) is None


def test_vocal_in_outside_the_measured_windows_is_unknown():
    """Before v8 a track with three measured hook windows read as instrumental everywhere else."""
    t = {"track_id": 5, "vocal_curve": [{"start": 10.0, "end": 20.0, "beats": [10.0 + k * 0.5 for k in range(21)],
                                         "vocal": [0.0] * 21}]}
    assert tricks.vocal_in(t, 12.0, 14.0) is False
    assert tricks.vocal_in(t, 60.0, 62.0) is None
    assert tricks.vocal_in({"track_id": 6, "vocal_curve": _curve({20})}, 20 * BAR, 21 * BAR) is True


# ── the critic ──────────────────────────────────────────────────────────
def test_two_rappers_in_a_blend_are_a_clash_in_every_genre(clean_set):
    out, inc = _track(1, ALL), _track(2, ALL)
    for style in ("hiphop", "house", "techno", "trance"):
        score, notes = critic.critique(out, inc, "blend", 4, 64 * BAR, 0.0, style=style)
        assert any(n.startswith("vocal over vocal") and n.endswith("(measured)") for n in notes), style
        assert score <= -critic.VOCAL_CLASH + 0.5
    clash, known, total = critic.vocal_overlap(out, inc, "blend", 4, 64 * BAR, 0.0)
    # v10 EQ blend (critic._gains): the incoming's vocal is heard under the outgoing (EQ_UNDER) through the first
    # half and the outgoing's for the bar after the swap: 3 of the 4 bars (was the two middle bars of an equal-power fade)
    assert known == total == 16 and clash == 12


def test_no_clash_when_the_incoming_raps_after_the_switch(clean_set):
    out = _track(1, set(ALL) - set(range(64, 72)))          # 8 bars of beat after the hook
    inc = _track(2, set(range(4, N)))                         # 4 bars of beat before the verse
    score, notes = critic.critique(out, inc, "blend", 4, 64 * BAR, 0.0, style="hiphop")
    assert not any(n.startswith("vocal over vocal") for n in notes)
    assert critic.vocal_overlap(out, inc, "blend", 4, 64 * BAR, 0.0)[0] == 0


def test_a_cut_mid_line_costs_and_a_cut_after_the_line_is_a_hand_off(clean_set):
    rap = _track(1, set(ALL) - set(range(64, 66)))          # a line ends at bar 64, two bars of beat
    inc = _track(2, set(range(0, N)))
    mid, notes_mid = critic.critique(rap, inc, "cut", 1, 60 * BAR + BAR / 2 * 0, 0.0, style="hiphop")
    assert any("mid-line" in n for n in notes_mid)
    inc_late = _track(3, set(range(1, N)))                     # the incoming raps from its second bar
    after, notes_after = critic.critique(rap, inc_late, "cut", 1, 64 * BAR, 0.0, style="hiphop")
    assert any("hand" in n or "starts after the switch" in n for n in notes_after)
    assert after > mid


def test_without_curves_the_old_guess_stays():
    out = _track(1, ALL, outro_start=110 * BAR)
    inc = _track(2, ALL)
    out["vocal_curve"] = inc["vocal_curve"] = []
    _, notes = critic.critique(out, inc, "blend", 8, 60 * BAR, 0.0, style="hiphop")
    assert any(n.startswith("vocal over vocal") and "bars" in n for n in notes)
    _, notes = critic.critique(out, inc, "blend", 8, 60 * BAR, 0.0, style="house")
    assert not any(n.startswith("vocal over vocal") for n in notes)


def test_a_clash_on_the_measured_hook_beats_counts_without_a_whole_curve(clean_set):
    # v8 exits, hip hop 1673 -> 1674: the outgoing has only hook windows (no whole-track curve), 11 of its 16 known
    # mix beats sung over the incoming's rap: a measured clash, not only the old guess's price
    out, inc = _track(1, ALL), _track(2, ALL)
    out["vocal_curve"] = _curve(set(range(56, 70)), whole=False)
    assert not vocal.measured(out) and vocal.measured(inc)
    _, notes = critic.critique(out, inc, "blend", 4, 60 * BAR, 0.0, style="hiphop")
    assert planner.vocal_clashed(notes)
    out["vocal_curve"] = _curve(set(), whole=False)            # known beats, nobody sings on them: no clash
    _, notes = critic.critique(out, inc, "blend", 4, 60 * BAR, 0.0, style="hiphop")
    assert not planner.vocal_clashed(notes)


def test_instrumentals_never_clash():
    out, inc = _track(1, (), playlist="House"), _track(2, ALL, playlist="House")
    _, notes = critic.critique(out, inc, "blend", 16, 64 * BAR, 0.0, style="house")
    assert not any(n.startswith("vocal over vocal") for n in notes)


# ── the planner: a hard rule ────────────────────────────────────────────
def _plan_pair(out, inc, seed=0):
    return planner.choose_transition(out, inc, rng=random.Random(seed), explore_allowed=False,
                                     phase_energy=0.5, mix_out=out["mix_out"], play_from=0.0)


def _heard_clash(out, inc, tr):
    return critic.vocal_overlap(out, inc, tr["technique"], tr["bars"], tr["start"], tr["play_from"],
                                (tr.get("fx") or {}).get("swap_at", 0.5))[0]


def test_planner_never_blends_two_rappers(clean_set):
    for seed in range(6):
        out, inc = _track(1, ALL), _track(2, ALL)
        tr = _plan_pair(out, inc, seed)
        assert _heard_clash(out, inc, tr) < critic.VOCAL_CLASH_BEATS, tr
        assert not planner.vocal_clashed((tr.get("critic") or {}).get("notes")), tr


def test_planner_finds_the_vocal_gap_for_a_blend(clean_set):
    # the outgoing has 8 bars of beat from bar 96 (after a hook), the incoming a 4-bar intro: a 4-bar mix fits there
    out = _track(1, set(ALL) - set(range(96, 104)), mix_out=104 * BAR)
    inc = _track(2, set(range(4, N)))
    for seed in range(4):
        tr = _plan_pair(out, inc, seed)
        assert _heard_clash(out, inc, tr) < critic.VOCAL_CLASH_BEATS, tr


def test_vocal_way_out_prefers_the_end_of_a_line():
    t = _track(1, set(ALL) - set(range(64, 72)))
    # sung through from bar 0 to 64, then quiet: bar 64 ends a whole section of lyrics (2026-12-25: VOCAL_SECTION_END,
    # was the line end); bar 40 is on the 8-bar count from the first sung bar, the one after a hook: a way out too;
    # bar 42 is inside a verse (sung on both sides, off the count): never
    assert planner._vocal_way_out(t, 64 * BAR, BAR) == planner.VOCAL_SECTION_END
    assert planner._vocal_way_out(t, 40 * BAR, BAR) == planner.VOCAL_SECTION_END
    assert planner._vocal_way_out(t, 42 * BAR, BAR) == -planner.VOCAL_MID_LINE
    assert planner._vocal_way_out({"vocal_curve": []}, 40 * BAR, BAR) == 0.0


def test_vocal_rule_keeps_the_clean_moves_and_adds_ways_out():
    v = {("blend", 4): (-2.5, ["vocal over vocal for 8 beats (measured)"]), ("bass_swap", 4): (0.1, [])}
    placed = {k: (0.0, 0.0, None) for k in v}
    assert planner._vocal_rule(list(v), placed, v, "hiphop", None, None, None) == [("bass_swap", 4)]
    only = {("blend", 4): v[("blend", 4)]}
    added = []

    def place(tech, bars, into):
        into.setdefault((tech, bars), (0.0, 0.0, None))
        added.append(tech)
    sit = planner.rulebook.Situation(gap=0, direct=0, key="ok", conf=0.9, tags=frozenset())
    kept = planner._vocal_rule([("blend", 4)], dict(placed), dict(only), "hiphop", sit, place, lambda tb: (0.0, []))
    assert kept and ("blend", 4) not in kept and all(k[0] in planner.NO_GRID for k in kept)


def test_an_echo_of_the_last_word_over_the_next_rap_costs(clean_set):
    out = _track(1, set(range(0, 64)))                       # the rap ends at bar 64
    sings, waits = _track(2, ALL), _track(3, set(range(2, N)))
    over, notes = critic.critique(out, sings, "echo_throw", 2, 64 * BAR - BAR / 4, 0.0, style="hiphop")
    assert any("echo of the last word" in n for n in notes)
    clear, notes = critic.critique(out, waits, "echo_throw", 2, 64 * BAR - BAR / 4, 0.0, style="hiphop")
    assert not any("echo of the last word" in n for n in notes) and clear > over


def test_vocal_ends_are_the_downbeats_after_a_line():
    t = _track(1, set(ALL) - set(range(64, 66)) - set(range(90, 92)))
    ends = planner._vocal_ends(t, 40 * BAR, 100 * BAR)
    assert 64 * BAR in [round(x, 6) for x in ends] or any(abs(x - 64 * BAR) < 1e-6 for x in ends)
    assert not any(abs(x - 90 * BAR) < 1e-6 for x in ends)      # off the 4-bar grid
    assert planner._vocal_ends(_track(2, ALL, playlist="Techno"), 40 * BAR, 100 * BAR) == []


def test_presence_curve_past_the_audio_end_is_silence():
    nan = float("nan")
    assert vocal.presence_curve([(-14.0, -15.0)] * 4 + [(nan, nan)] * 3)[-1] == 0.0
