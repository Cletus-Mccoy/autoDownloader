"""v8 polish (2026-12-23): a hip hop and rnb set cuts like a hip hop DJ, and a level fault is never played.

the listener heard rappers talking over each other and dry cuts that "cut the music away"; the tier-0 plan check
measured 70-80 % of the hip hop and rnb transitions cutting a line (the outgoing taken away mid-line or the
incoming coming in mid-line) and 5-7 dry cuts an hour. Two techno bass swaps kept a +20-26 dB bass step
because every placement in the mix-out window started in the outgoing's breakdown.
"""
import random

from dj import critic, fx, perform, planner, rulebook
from dj.tools import plan_check

BPM = 90.0
BAR = 240 / BPM
N = 120
ALL = range(N)


def _curve(sung_bars, n=N, bar=BAR):
    beats = [k * bar / 4 for k in range(4 * n)]
    return [{"start": 0.0, "end": beats[-1], "beats": beats,
             "vocal": [1.0 if (j // 4) in sung_bars else 0.0 for j in range(4 * n)], "whole": True}]


def _track(track_id, sung_bars, playlist="Hiphop and Rap", energy=None, curve=True, **extra):
    e = energy or [1.0] * N
    base = {"track_id": track_id, "bpm": BPM, "camelot": "8A", "downbeat_confidence": 0.9, "bar_seconds": BAR,
            "duration": N * BAR + 2, "mix_in": 0.0, "mix_out": (N - 8) * BAR, "intro_end": 0.0, "energy01": 0.5,
            "playlist": playlist, "artist": f"a{track_id}", "title": "t", "bar_energy": list(e),
            "downbeats": [k * BAR for k in range(N)], "phrases": [k * BAR for k in range(0, N, 8)],
            "last_beat": N * BAR, "vocal_curve": _curve(set(sung_bars)) if curve else []}
    return {**base, **extra}


def _plan_pair(out, inc, seed=0):
    return planner.choose_transition(out, inc, rng=random.Random(seed), explore_allowed=False,
                                     phase_energy=0.6, mix_out=out["mix_out"], play_from=0.0)


def _mid_line(out, inc, tr):
    return critic.line_faults(out, inc, tr["technique"], tr["bars"], tr["start"], tr["play_from"],
                              (tr.get("fx") or {}).get("swap_at", 0.5))


# ── the critic ──────────────────────────────────────────────────────────
def test_line_faults_match_the_plan_checks_mid_line_count():
    rap = _track(1, set(ALL) - set(range(64, 66)))          # a line ends at bar 64: two bars of beat
    inc = _track(2, ALL)
    assert critic.line_faults(rap, inc, "cut", 1, 60 * BAR, 0.0) == (True, False)
    assert critic.line_faults(rap, inc, "cut", 1, 64 * BAR, 0.0) == (False, False)
    assert critic.line_faults(rap, inc, "cut", 1, 64 * BAR, 20 * BAR) == (False, True)
    assert plan_check.incoming_mid_line(inc, 20 * BAR) and not plan_check.incoming_mid_line(rap, 65 * BAR)
    assert plan_check.outgoing_mid_line(rap, "cut", 1, 60 * BAR) and not plan_check.outgoing_mid_line(rap, "cut", 1, 64 * BAR)
    assert plan_check.outgoing_mid_line(rap, "echo_throw", 2, 61 * BAR)
    assert not plan_check.outgoing_mid_line(rap, "echo_throw", 2, 60 * BAR)
    # an echo exit carries the last word out on a phrase line; thrown mid-phrase it repeats half a sentence
    assert critic.line_faults(rap, inc, "echo_throw", 2, 61 * BAR, 0.0)[0] is True
    assert critic.line_faults(rap, inc, "echo_throw", 2, 60 * BAR, 0.0)[0] is False
    # not measured: nothing known, nothing faulted
    assert critic.line_faults(_track(3, ALL, curve=False), inc, "cut", 1, 60 * BAR, 0.0) == (False, False)


def test_a_hip_hop_cut_lands_only_after_the_line_into_the_start_of_one():
    rap = _track(1, set(ALL) - set(range(64, 66)))
    verse = _track(2, set(range(1, N)))                      # the rap starts on its second bar
    assert critic.vocal_switch_lands(rap, verse, "cut", 64 * BAR, 0.0)[0]
    assert critic.vocal_switch_lands(rap, verse, "cut", 60 * BAR, 0.0) == (False, "the outgoing's line is cut")
    assert critic.vocal_switch_lands(rap, verse, "cut", 64 * BAR, 20 * BAR) == (False, "the incoming comes in mid-line")
    assert critic.vocal_switch_lands(rap, verse, "cut", 64 * BAR + BAR / 2, 0.0) == (False, "not on a downbeat")
    # unmeasured: the 4-bar phrase lines
    a, b = _track(3, ALL, curve=False), _track(4, ALL, curve=False)
    assert critic.vocal_switch_lands(a, b, "cut", 64 * BAR, 8 * BAR)[0]
    assert not critic.vocal_switch_lands(a, b, "cut", 66 * BAR, 8 * BAR)[0]
    assert not critic.vocal_switch_lands(a, b, "cut", 64 * BAR, 6 * BAR)[0]


def test_the_critic_faults_a_hip_hop_cut_that_cuts_a_line(clean_set):
    rap = _track(1, set(ALL) - set(range(64, 66)))
    verse = _track(2, set(range(1, N)))
    bad, notes = critic.critique(rap, verse, "cut", 1, 60 * BAR, 0.0, style="hiphop")
    good, _ = critic.critique(rap, verse, "cut", 1, 64 * BAR, 0.0, style="hiphop")
    assert any("does not land" in n for n in notes) and bad <= good - critic.SWITCH_OFF
    assert "hiphop" in critic.VOCAL_SWITCH_STYLES and "techno" not in critic.VOCAL_SWITCH_STYLES


# ── the planner ─────────────────────────────────────────────────────────
def test_planner_never_cuts_a_line_where_the_line_ends_somewhere(clean_set):
    # the outgoing raps all through its mix-out window except two bars at bar 96 (a 4-bar line end)
    out = _track(1, set(ALL) - set(range(96, 98)), mix_out=104 * BAR)
    inc = _track(2, set(range(1, N)))
    for seed in range(6):
        tr = _plan_pair(out, inc, seed)
        assert _mid_line(out, inc, tr) == (False, False), tr
        assert not planner.vocal_clashed((tr.get("critic") or {}).get("notes")), tr
        if tr["technique"] in rulebook.HARD_SWITCHES:
            assert critic.vocal_switch_lands(out, inc, tr["technique"], tr["start"], tr["play_from"])[0], tr


def test_line_rule_moves_a_line_cut_and_keeps_the_clean_moves():
    v = {("blend", 4): (0.4, [critic.LINE_NOTES[0]]), ("bass_swap", 4): (0.1, [])}
    placed = {k: (0.0, 0.0, None) for k in v}
    none = lambda tech, bars: []
    no = lambda *a: False
    yes = lambda *a: True
    kept = planner._line_rule(list(v), placed, dict(v), [], none, no, yes, lambda tb, p: (0.0, []))
    assert kept == [("bass_swap", 4)]
    # a clean placement elsewhere: the move stays, at that placement
    moved_to = lambda tech, bars: [(50.0, 4.0, bars)]
    verdicts = dict(v)
    kept = planner._line_rule(list(v), placed, verdicts, [], moved_to, no, yes, lambda tb, p: (0.2, []))
    assert kept == [("blend", 4), ("bass_swap", 4)] and placed[("blend", 4)][:2] == (50.0, 4.0)
    # nothing clean at all: the ways out join, else the options stay
    only = {("blend", 4): v[("blend", 4)]}
    kept = planner._line_rule([("blend", 4)], {("blend", 4): (0.0, 0.0, None)}, dict(only), [("scratch_in", 1)],
                              lambda tech, bars: [(60.0, 0.0, bars)] if tech == "scratch_in" else [], no, yes,
                              lambda tb, p: (0.0, []))
    assert kept == [("scratch_in", 1)]
    kept = planner._line_rule([("blend", 4)], {("blend", 4): (0.0, 0.0, None)}, dict(only), [], none, no, yes,
                              lambda tb, p: (0.0, []))
    assert kept == [("blend", 4)]


def test_level_repair_looks_at_earlier_phrases_when_the_window_is_a_breakdown():
    faulted = (-2.0, ["level step +8.5 dB in one beat", "bass step +19.7 dB in one beat"])
    ranked = [("bass_swap", 8)]
    placed = {("bass_swap", 8): (140.0, 6.0, None)}
    verdicts = {("bass_swap", 8): faulted}

    def critique(key, p):
        return (0.1, []) if p[0] < 120 else faulted
    late = lambda tech, bars: [(140.0, 6.0, bars), (160.0, 6.0, bars)]
    early = lambda tech, bars: [(115.0, 40.0, bars)]
    lvl = lambda tech, bars, s, e: 0.0 if s < 120 else -1.0
    assert planner._level_repair(ranked, dict(placed), dict(verdicts), lvl, late, critique) == ("bass_swap", 8)
    got_placed = dict(placed)
    assert planner._level_repair(ranked, got_placed, dict(verdicts), lvl, late, critique,
                                 wide_places=early) == ("bass_swap", 8)
    assert got_placed[("bass_swap", 8)][:2] == (115.0, 40.0)


# ── the effects: no dry switch in any style ─────────────────────────────
def _hiphop_cut_set(n=12, phase_energy=0.85):
    seq, tracks, clock = [], [], 0.0
    for i in range(n):
        seq.append({"track_id": 700 + i, "title": f"T{i}", "artist": f"A{i}", "playlist": "Hiphop and Rap",
                    "bpm": BPM, "bar_seconds": BAR, "downbeats": [k * BAR for k in range(N)],
                    "beats": [k * BAR / 4 for k in range(4 * N)], "bar_energy": [1.0] * N, "duration": N * BAR,
                    "energy01": 0.6, "camelot": "8A", "intro_end": 0.0})
        play_from, mix_out = 0.0, 64 * BAR
        tracks.append({"track_id": 700 + i, "playlist": "Hiphop and Rap", "bpm": BPM, "set_time": round(clock, 1),
                       "play_from": play_from, "mix_out": mix_out, "reasons": [],
                       "transition": {"technique": "cut" if i % 3 == 1 else "blend", "bars": 1 if i % 3 == 1 else 4,
                                      "tempo": BPM, "key_ok": True, "explore": False}})
        clock += mix_out - play_from
    tracks[-1]["transition"] = None
    return seq, tracks, {"minutes": 30, "phases": [{"name": "p", "minutes": 30, "energy": phase_energy,
                                                    "hard": False, "genres": []}]}


def test_hip_hop_cuts_get_a_lead_in_too():
    seq, tracks, event = _hiphop_cut_set()
    perform.place(event, seq, tracks, 1, {}, {}, planner.phase_at)
    cuts = [t["transition"] for t in tracks[:-1] if t["transition"]["technique"] == "cut"]
    assert len(cuts) >= 3
    assert all(tr.get("effects") or tr.get("tricks") for tr in cuts), cuts
    ctx = perform.Context(event, seq, tracks, 1, {}, {}, planner.phase_at)
    assert not fx.judge(ctx)


def test_no_hard_switch_in_a_calm_phase():
    """A calm phase stays nearly dry (FX_RESTRAINT), so a hard switch there would be dry: the planner plays none."""
    rap = _track(1, set(ALL) - set(range(64, 66)), mix_out=64 * BAR)
    verse = _track(2, set(range(1, N)))
    for seed in range(4):
        tr = planner.choose_transition(rap, verse, rng=random.Random(seed), explore_allowed=False,
                                       phase_energy=0.2, mix_out=rap["mix_out"], play_from=0.0)
        assert tr["technique"] not in rulebook.HARD_SWITCHES, tr
