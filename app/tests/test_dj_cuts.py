"""v8 hard switches (rulebook.HARD_SWITCHES, critic.switch_lands, fx lead-ins).

The listener 2026-12-23 stopped a go loco techno test: a drop-in 1837 -> 1828 ("transition just cut
away the music ?") and a cut 1828 -> 1316 ("full on cut away"). The drop-in replaced the
outgoing's own drop with a bar that was not the incoming's drop; the cut went from the
outgoing's outro into bar 0 of the incoming's intro. Both were picked because a cut or drop-in
was the only placement the heard-level check did not fault, plus the measured pro cut share
pulling towards one-bar moves. These tests pin the new rules."""
import random

from dj import critic, fx, perform, planner, rulebook

BPM = 128.0
BAR = 240 / BPM


def _track(track_id, energy, bpm=BPM, camelot="8A", playlist="Techno", **extra):
    bar = 240 / bpm
    n = len(energy)
    base = {"track_id": track_id, "bpm": bpm, "camelot": camelot, "downbeat_confidence": 0.9,
            "bar_seconds": bar, "duration": n * bar + 2, "mix_in": 0.0, "mix_out": (n - 8) * bar,
            "intro_end": 0.0, "energy01": 0.6, "playlist": playlist, "artist": f"a{track_id}", "title": "t",
            "bar_energy": list(energy), "downbeats": [k * bar for k in range(n)],
            "phrases": [k * bar for k in range(0, n, 8)], "last_beat": n * bar}
    return {**base, **extra}


def _out():
    """Groove from bar 16, a 16-bar breakdown at bars 144-159, groove again from 160."""
    e = [0.3] * 16 + [1.0] * 184
    e[144:160] = [0.25] * 16
    return e


def _in(quiet=16, n=200):
    return [0.25] * quiet + [1.0] * (n - quiet)


def test_a_cut_lands_only_from_a_phrase_end_into_the_incomings_drop():
    out, inc = _track(1, _out()), _track(2, _in(16))
    ok, why = critic.switch_lands(out, inc, "cut", 144 * BAR, 16 * BAR)     # outgoing falls into its breakdown
    assert ok, why
    ok, why = critic.switch_lands(out, inc, "cut", 112 * BAR, 16 * BAR)     # 16-bar line from its first drop
    assert ok, why
    assert critic.switch_lands(out, inc, "cut", 100 * BAR, 16 * BAR) == (False, "mid-phrase on the outgoing")
    assert critic.switch_lands(out, inc, "cut", 164 * BAR, 16 * BAR)[0] is False     # 4 bars after its re-drop
    # 1828 -> 1316: into bar 0 of the incoming, not its drop
    assert critic.switch_lands(out, inc, "cut", 144 * BAR, 0.0) == (False, "the incoming does not start on its drop")
    assert critic.switch_lands(out, inc, "cut", 144 * BAR + 0.3, 16 * BAR) == (False, "not on a downbeat")
    hot = _track(2, _in(16), energy01=0.95)
    assert critic.switch_lands(out, hot, "cut", 144 * BAR, 16 * BAR) == (False, "the energies do not match")
    bare = dict(inc)
    bare.pop("bar_energy")
    assert critic.switch_lands(out, bare, "cut", 144 * BAR, 16 * BAR)[0] is False   # nothing heard: no switch


def test_a_drop_in_lands_only_out_of_the_outgoings_breakdown():
    out, inc = _track(1, _out()), _track(2, _in(16))
    ok, why = critic.switch_lands(out, inc, "drop_in", 160 * BAR, 16 * BAR)   # where its breakdown would drop
    assert ok, why
    # 1837 -> 1828: the switch came where the outgoing still played its groove
    assert critic.switch_lands(out, inc, "drop_in", 140 * BAR, 16 * BAR) == (False, "the outgoing is not in its breakdown")


def test_the_critic_faults_a_switch_that_does_not_land_in_the_blend_styles_only(clean_set):
    out, inc = _track(1, _out()), _track(2, _in(16))
    bad, notes = critic.critique(out, inc, "cut", 1, 100 * BAR, 16 * BAR, style="techno")
    good, _ = critic.critique(out, inc, "cut", 1, 144 * BAR, 16 * BAR, style="techno")
    assert any("does not land" in n for n in notes) and bad <= good - critic.SWITCH_OFF
    _, hiphop = critic.critique(out, inc, "cut", 1, 100 * BAR, 16 * BAR, style="hiphop")
    assert not any("does not land" in n for n in hiphop)       # a cut on the one is the hip hop move itself


def test_no_dry_switch_that_does_not_land_in_hard_techno_or_techno(clean_set):
    """A clean set has no 30% cut accent and no cut in hard techno's own order: over many rolls of the dice a
    pair that cannot land a cut never gets one; where nothing beat-matched fits, an effect exit, or the
    breakdown swap the record's next phrases offer (planner._clean_transition): never a dry switch."""
    out, inc = _track(1, _out(), playlist="Techno"), _track(2, _in(16), playlist="Techno")
    for seed in range(20):
        for hard in (False, True):
            t = planner.choose_transition(out, inc, rng=random.Random(seed), explore_allowed=False, hard=hard,
                                          phase_energy=0.9, mix_out=100 * BAR)
            if t["technique"] in rulebook.HARD_SWITCHES:
                assert critic.switch_lands(out, inc, t["technique"], t["start"], t["play_from"])[0], (seed, hard, t)
    far = _track(2, _in(16), bpm=150.0, playlist="Techno")        # 17%: nothing can be beat-matched
    t = planner.choose_transition(out, far, rng=random.Random(1), explore_allowed=False, phase_energy=0.9,
                                  mix_out=100 * BAR)
    assert t["technique"] in rulebook.EXITS + ("breakdown_swap",), t


def test_hard_switches_are_rationed_per_hour_and_spaced(clean_set):
    out, inc = _track(1, _out(), playlist="Techno"), _track(2, _in(16), playlist="Techno")
    lands = dict(rng=random.Random(3), explore_allowed=False, phase_energy=0.9, mix_out=160 * BAR)
    full = ("cut",) * rulebook.HARD_SWITCH_HOUR_MAX
    for kw in ({"hour": full}, {"switch_ago": rulebook.HARD_SWITCH_GAP_S - 60}):
        t = planner.choose_transition(out, inc, **lands, **kw)
        assert t["technique"] not in rulebook.HARD_SWITCHES, (kw, t)
    assert rulebook.HARD_SWITCH_HOUR_MAX <= 2 and rulebook.HARD_SWITCH_GAP_S >= 20 * 60


def test_chops_only_in_hard_techno_and_rationed(clean_set):
    assert rulebook.CHOP_STYLES == ("hard_techno",)
    for style in rulebook.STYLES:
        if style not in rulebook.CHOP_STYLES:
            assert all(m.technique != "chop" for m in rulebook.style_of(style).moves), style
    out, inc = _track(1, _out(), playlist="Techno"), _track(2, _in(16), playlist="Techno")
    t = planner.choose_transition(out, inc, rng=random.Random(2), explore_allowed=False, hard=True,
                                  phase_energy=0.9, hour=("chop",) * rulebook.CHOP_HOUR_MAX)
    assert t["technique"] != "chop"


def test_the_measured_cut_share_is_no_longer_a_target():
    # a clean set, on purpose (v8): the 1-bar bucket was the pros' cut share (0.47-0.6); the default style keeps it
    for name, shares in planner.CLEAN_LENGTH_SHARES.items():
        assert shares[1] <= 0.15 and abs(sum(shares.values()) - 1.0) < 0.01, name
    assert planner.LENGTH_SHARES["techno"][1] == 0.47
    assert rulebook.pro_reference("techno")["cut"] == 0.47         # the measurement itself stays as data


def _cut_set(technique, n=24, bpm=140.0, every=11):
    """n tracks of 2.7 minutes, every `every`-th transition the switch, the rest 16-bar bass swaps: as
    often as v8's own rules allow (rulebook.HARD_SWITCH_HOUR_MAX)."""
    bar = 240.0 / bpm
    seq, tracks, clock = [], [], 0.0
    for i in range(n):
        e = [0.45] * 16 + [1.0] * 112
        e[96:112] = [0.3] * 16
        seq.append({"track_id": 500 + i, "title": f"T{i}", "artist": f"A{i}", "playlist": "Techno", "bpm": bpm,
                    "bar_seconds": bar, "downbeats": [k * bar for k in range(128)],
                    "beats": [k * bar / 4 for k in range(512)], "bar_energy": e, "duration": 128 * bar,
                    "energy01": 0.7, "camelot": "8A", "intro_end": 16 * bar})
        play_from, mix_out = 16 * bar, 112 * bar
        tracks.append({"track_id": 500 + i, "playlist": "Techno", "bpm": bpm, "set_time": round(clock, 1),
                       "play_from": play_from, "mix_out": mix_out, "reasons": [],
                       "transition": {"technique": technique if i % every == 1 else "bass_swap",
                                      "bars": 1 if i % every == 1 else 16, "tempo": bpm, "key_ok": True,
                                      "explore": False}})
        clock += mix_out - play_from
    tracks[-1]["transition"] = None
    return seq, tracks


def test_every_cut_and_drop_in_gets_a_lead_in():
    """fx.lead_ins: a switch is never dry (a cut recipe, or a transition trick already leading in)."""
    event = {"minutes": 66, "phases": [{"name": "peak", "minutes": 66, "energy": 0.85, "hard": False, "genres": []}]}
    for technique in rulebook.HARD_SWITCHES:
        seq, tracks = _cut_set(technique)
        perform.place(event, seq, tracks, 1, {}, {}, planner.phase_at)
        dry = [i for i, t in enumerate(tracks[:-1])
               if not ((t["transition"] or {}).get("effects") or (t["transition"] or {}).get("tricks"))
               and (t["transition"] or {}).get("technique") in rulebook.HARD_SWITCHES]
        assert sum(t["transition"]["technique"] == technique for t in tracks[:-1]) >= 2
        assert not dry, (technique, dry)
        ctx = perform.Context(event, seq, tracks, 1, {}, {}, planner.phase_at)
        assert not fx.judge(ctx), technique
        for t in tracks[:-1]:
            for e in (t["transition"] or {}).get("effects") or []:
                assert e["deck"] == "out" and e["anchor"] == "cut"      # it leads into the switch, on the outgoing
