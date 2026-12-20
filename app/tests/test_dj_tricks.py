"""Performance tricks on a planned set (tricks.py): which tricks a style gets,
how often, where they sit on the transition, and never over the other track's vocal."""
import json
import random

from dj import planner, tricks


def _seq(n, playlist, bpm=92.0, camelot="8A", energy=0.5, intro=40.0):
    return [{"track_id": i + 1, "bpm": bpm, "camelot": camelot, "energy01": energy, "bar_seconds": 240 / bpm,
             "intro_end": intro, "playlist": playlist, "title": "t", "artist": f"a{i}"} for i in range(n)]


def _plan(seq, technique="cut", bars=1, fx=None, spacing=200.0):
    """A built plan: every track plays 200 s from second 20, mixes out at 220."""
    out = []
    for i, t in enumerate(seq):
        tr = None
        if i + 1 < len(seq):
            tr = {"technique": technique(i) if callable(technique) else technique, "bars": bars, "tempo": t["bpm"],
                  "key_ok": True, "explore": False}
            if fx:
                tr["fx"] = dict(fx)
        out.append({"track_id": t["track_id"], "set_time": i * spacing, "play_from": 20.0, "mix_out": 220.0,
                    "transition": tr, "reasons": []})
    return out


def _event(energy, hard=False):
    return {"phases": [{"name": "p", "minutes": 600, "energy": energy, "hard": hard}]}


def _run(seq, plan, energy, seed=1, hooks=None, vocals=None, hard=False):
    added = tricks.add_tricks(_event(energy, hard), seq, plan, random.Random(seed), hooks or {}, vocals or {},
                              phase_at=planner.phase_at)
    return added, [((p["transition"] or {}).get("tricks") or [None])[0] for p in plan[:-1]]


def _gaps(found, name):
    """Longest run of transitions without `name`."""
    run = best = 0
    for t in found:
        run = 0 if t and t["name"] == name else run + 1
        best = max(best, run)
    return best


def test_drop_beats():
    assert tricks.drop_beat({"technique": "cut", "bars": 1}) == 0
    assert tricks.drop_beat({"technique": "echo_throw", "bars": 2}) == 8
    assert tricks.drop_beat({"technique": "scratch_in", "bars": 1}) == 4
    assert tricks.drop_beat({"technique": "bass_swap", "bars": 8}) == 16
    assert tricks.drop_beat({"technique": "bass_swap", "bars": 8, "fx": {"swap_at": 0.25}}) == 8
    assert tricks.drop_beat({"technique": "blend", "bars": 32}) is None


def test_chill_hiphop_set_scratches_lightly_and_regularly():
    """Rainer's "hiphop chillings afternoon": no scratch at all before. Now light ones
    (baby, forward, chirp, release; quiet), at least every 4 transitions."""
    for seed in range(20):
        seq = _seq(16, "Hiphop RnB Rap")
        plan = _plan(seq)
        _, found = _run(seq, plan, energy=0.3, seed=seed)
        scratches = [t for t in found if t and t["name"] == "scratch"]
        assert len(scratches) >= 3, seed
        assert _gaps(found, "scratch") <= 4, (seed, [t and t["name"] for t in found])
        for t in scratches:
            names = [t["pattern"]] if isinstance(t["pattern"], str) else [p[0] for p in t["pattern"]]
            assert set(names) <= {"baby", "forward", "chirp", "release"}, t
            assert t["level"] <= 0.55 and t["beats"] <= 4
            assert t["at_beat"] + t["beats"] == t["drop_beat"] == 0        # over the outgoing's last beats, into the cut
            assert t["deck"] == "in" and t["sample"]["find"][0] == 20.0
            assert "pattern" in t and t["bpm"] == 92.0


def test_party_hiphop_scratches_at_least_every_three_with_the_full_palette():
    names = set()
    for seed in range(30):
        seq = _seq(15, "Hiphop RnB Rap")
        plan = _plan(seq)
        _, found = _run(seq, plan, energy=0.6, seed=seed)
        assert _gaps(found, "scratch") <= 3, seed
        for i in range(1, len(found)):           # never the same trick twice in a row
            assert not (found[i] and found[i - 1] and found[i]["name"] == found[i - 1]["name"])
        for t in found:
            if t and t["name"] == "scratch":
                pats = [t["pattern"]] if isinstance(t["pattern"], str) else [p[0] for p in t["pattern"]]
                assert set(pats) <= set(tricks.SCRATCH_PATTERNS)
                names |= set(pats)
                if not isinstance(t["pattern"], str):
                    assert abs(sum(p[1] for p in t["pattern"]) - t["beats"]) < 1e-9
    assert {"transformer", "chirp", "baby", "forward", "tear", "flare"} <= names


def test_never_scratch_over_the_outgoing_vocal():
    seq = _seq(12, "Hiphop RnB Rap")
    plan = _plan(seq)
    # every outgoing sings over its last 10 seconds (mix out at 220)
    vocals = {t["track_id"]: [(210.0, 221.0)] for t in seq}
    _, found = _run(seq, plan, energy=0.6, vocals=vocals)
    assert not any(t and t["name"] == "scratch" for t in found)
    # a singer elsewhere does not stop it
    vocals = {t["track_id"]: [(60.0, 120.0)] for t in seq}
    _, found = _run(seq, _plan(seq), energy=0.6, vocals=vocals)
    assert any(t and t["name"] == "scratch" for t in found)


def test_scratch_in_gets_its_pattern_in_fx_not_a_second_scratch():
    seq = _seq(10, "Hiphop RnB Rap")
    plan = _plan(seq, technique="scratch_in", fx={"pattern": "baby", "beats": 1.0})
    _run(seq, plan, energy=0.6)
    with_fx = [p["transition"] for p in plan[:-1] if (p["transition"].get("fx") or {}).get("scratch_beats")]
    assert with_fx
    for tr in with_fx:
        assert not any(t["name"] == "scratch" for t in tr.get("tricks", []))
        assert tr["fx"]["scratch_beats"] == tr["fx"]["beats"] >= 2 and "pattern" in tr["fx"]


def test_hook_is_scratched_when_the_stems_pass_found_one():
    seq = _seq(10, "Hiphop RnB Rap")
    hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": 30.0, "end": 31.2, "bpm": 92.0, "key": "8A",
                              "file": f"{t['track_id']}.wav"}] for t in seq}
    _, found = _run(seq, _plan(seq), energy=0.6, hooks=hooks)
    scratches = [t for t in found if t and t["name"] == "scratch"]
    assert scratches and all(t["hook"]["track_id"] != 1 and "sample" not in t for t in scratches)


def test_techno_rolls_into_drops_only_where_there_is_one():
    rolls = 0
    for seed in range(40):
        seq = _seq(12, "Techno", bpm=132.0, energy=0.8)
        plan = _plan(seq, technique=lambda i: ("cut", "bass_swap", "blend")[i % 3], bars=16, spacing=360.0)
        _, found = _run(seq, plan, energy=0.85, seed=seed)
        for i, t in enumerate(found):
            if t and t["name"] == "loop_roll":
                rolls += 1
                tr = plan[i]["transition"]
                assert tr["technique"] in ("cut", "bass_swap")
                assert t["drop_beat"] == tricks.drop_beat(tr) and t["at_beat"] + t["beats"] == t["drop_beat"]
                assert t["beats"] in (4, 8, 16) and t["deck"] == "out"
                beat = 240 / 132.0 / 4
                assert abs(t["src_at"] - (220.0 + t["at_beat"] * beat)) < 1e-3
        # big tricks keep their distance
        times = [plan[i]["set_time"] for i, t in enumerate(found) if t and t["name"] in tricks.BIG]
        assert all(b - a >= tricks.BIG_GAP - 200 for a, b in zip(times, times[1:]))
    assert rolls >= 10
    # never in a calm phase
    seq = _seq(12, "Techno", bpm=132.0)
    _, found = _run(seq, _plan(seq, bars=16, technique="bass_swap"), energy=0.3)
    assert not any(t and t["name"] == "loop_roll" for t in found)


def test_deep_house_gets_no_roll_but_tech_house_does():
    def count(playlist):
        n = 0
        for seed in range(40):
            seq = _seq(10, playlist, bpm=124.0, energy=0.7)
            _, found = _run(seq, _plan(seq, technique="cut", spacing=400.0), energy=0.7, seed=seed)
            n += sum(1 for t in found if t and t["name"] == "loop_roll")
        return n
    assert count("Future deep and other house") == 0
    assert count("Tech house") > 0


def test_acapella_needs_a_matching_key_a_long_intro_and_no_singer():
    seq = _seq(10, "House music", bpm=124.0, energy=0.6, intro=120.0)
    hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": 100.0, "end": 108.0, "bpm": 124.0, "key": "8A",
                              "file": "h.wav"}] for t in seq}
    found_any = []
    for seed in range(40):
        plan = _plan(seq, technique="bass_swap", bars=16, spacing=400.0)
        _, found = _run(seq, plan, energy=0.6, seed=seed, hooks=hooks)
        for i, t in enumerate(found):
            if t and t["name"] == "acapella":
                found_any.append(t)
                assert t["at_beat"] == 64 and t["bars"] == 8 and t["deck"] == "out"
                assert t["hook"]["track_id"] == seq[i]["track_id"]
    assert found_any
    clash = [dict(t, camelot="3B") if t["track_id"] % 2 == 0 else t for t in seq]
    for seed in range(40):
        _, found = _run(clash, _plan(clash, technique="bass_swap", bars=16, spacing=400.0), energy=0.6, seed=seed,
                        hooks={k: [dict(h, key=None) for h in v] for k, v in hooks.items()})
        for i, t in enumerate(found):
            if t and t["name"] in ("acapella", "vocal_chop"):
                a, b = clash[i]["camelot"], clash[i + 1]["camelot"]
                assert a == b                     # 8A <-> 3B never gets a vocal on top
    # the incoming sings in its intro: no acapella over it
    singing = {t["track_id"]: [(20.0, 400.0)] for t in seq}
    for seed in range(20):
        _, found = _run(seq, _plan(seq, technique="bass_swap", bars=16, spacing=400.0), energy=0.6, seed=seed,
                        hooks=hooks, vocals=singing)
        assert not any(t and t["name"] in ("acapella", "vocal_chop") for t in found)


def test_vocal_chops_land_on_the_drop():
    seq = _seq(12, "Hiphop RnB Rap", energy=0.6)
    hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": 50.0, "end": 52.0, "bpm": 92.0, "key": "8A",
                              "file": "h.wav"}] for t in seq}
    chops = []
    for seed in range(60):
        _, found = _run(seq, _plan(seq, technique="bass_swap", bars=8), energy=0.6, seed=seed, hooks=hooks)
        chops += [t for t in found if t and t["name"] == "vocal_chop"]
    assert chops
    for t in chops:
        assert t["pattern"] in tricks.CHOP_PATTERNS and t["at_beat"] + t["beats"] == t["drop_beat"] == 16


def test_tricks_leave_gradual_transitions_and_full_songs_alone():
    seq = _seq(10, "Jazz", bpm=110.0)
    plan = _plan(seq, technique="segue", bars=0)
    added, found = _run(seq, plan, energy=0.6)
    assert added == 0 and not any(found)


def test_load_hooks_reads_both_manifest_shapes(tmp_path):
    store = tmp_path / "dj.db"
    assert tricks.load_hooks(str(store)) == ({}, {})
    (tmp_path / "hooks").mkdir()
    man = tmp_path / "hooks" / "manifest.json"
    man.write_text(json.dumps([{"track_id": 5, "start": 1, "end": 2.5, "bpm": 90, "key": "8A", "file": "5.wav"},
                               {"track_id": "x", "start": 1, "end": 2}, {"track_id": 6, "start": 3, "end": 2}]))
    hooks, vocals = tricks.load_hooks(str(store))
    assert list(hooks) == [5] and hooks[5][0]["file"] == "5.wav" and vocals == {}
    man.write_text(json.dumps({"hooks": [{"track_id": 7, "start": 1, "end": 2}], "vocals": {"7": [[10, 20]]}}))
    hooks, vocals = tricks.load_hooks(str(store))
    assert list(hooks) == [7] and vocals == {7: [(10.0, 20.0)]}
    man.write_text("{broken")
    assert tricks.load_hooks(str(store)) == ({}, {})


def test_vocal_in_knows_and_does_not_know():
    t = {"track_id": 3}
    assert tricks.vocal_in(t, 0, 10) is None
    assert tricks.vocal_in(t, 0, 10, vocals={3: []}) is False
    assert tricks.vocal_in(t, 0, 10, vocals={3: [(9, 12)]}) is True
    assert tricks.vocal_in(t, 0, 10, hooks={3: [{"start": 20, "end": 22}]}) is False


# ── in-track accents ──
def _full(n, playlist, bpm=124.0, energy_curve=None):
    """Tracks with a regular grid: downbeats every bar from 0, phrases every 8 bars,
    a bar energy curve (default: flat, then a drop at bar 48)."""
    bar = 240 / bpm
    seq = _seq(n, playlist, bpm=bpm)
    for t in seq:
        bars = int(400 / bar)
        energy = energy_curve or [0.5] * 40 + [0.3] * 8 + [1.0] * (bars - 48)
        t.update({"downbeats": [k * bar for k in range(bars)], "bar_energy": energy[:bars], "duration": 400.0,
                  "phrases": [k * 8 * bar for k in range(bars // 8)], "mix_in": 0.0})
    return seq


def _accents(seq, plan, energy, seed, hooks=None, vocals=None, hard=False):
    tricks.add_track_accents(_event(energy, hard), seq, plan, random.Random(seed), hooks or {}, vocals or {},
                             phase_at=planner.phase_at)
    return [p.get("tricks", []) for p in plan]


def _span_plan(seq, technique="bass_swap", bars=16):
    plan = _plan(seq, technique=technique, bars=bars, spacing=330.0)
    for p in plan:
        p["play_from"], p["mix_out"] = 10.0, 340.0
    return plan


def test_accents_sit_inside_the_track_on_phrase_ends_or_drops():
    seen = set()
    for style, playlist, bpm in (("hiphop", "Hiphop RnB Rap", 92.0), ("techno", "Techno", 132.0),
                                 ("house", "Tech house", 126.0), ("trance", "0 Euro dance trance 0", 138.0)):
        for seed in range(25):
            seq = _full(6, playlist, bpm=bpm)
            plan = _span_plan(seq)
            for i, found in enumerate(_accents(seq, plan, 0.7, seed)):
                t, bar = seq[i], 240 / bpm
                assert len(found) <= 2
                lo = 10.0 + ((16 if i else 0) + tricks.EDGE_BARS) * bar
                for a in found:
                    seen.add(a["name"])
                    assert a["name"] in tricks.IN_TRACK
                    assert lo - 1e-6 <= a["at"] and a["land"] <= 340.0 - tricks.EDGE_BARS * bar + 1e-6, (a, lo)
                    if a["name"] == "rewind":
                        assert a["restart"] < a["at"]
                    elif "hook" not in a:
                        assert abs(a["land"] - a["at"] - a["beats"] * bar / 4) < 1e-3
                        assert any(abs(a["land"] - p) < 1e-3 for p in t["phrases"])     # lands on a phrase start (drops are too)
                    if a["name"] in ("gater", "noise_riser", "ramp_delay", "pitch_roll"):
                        assert abs(a["land"] - 48 * bar) < 1e-3                         # the drop at bar 48
                for x, y in zip(found, found[1:]):
                    assert y["at"] - x["at"] >= tricks.MIN_APART_BARS * bar - 1e-6
    assert {"echo_throw", "scratch_fill", "bass_kill", "filter_dip", "gater", "noise_riser", "slicer"} <= seen, seen


def test_calm_phases_get_only_gentle_accents():
    for seed in range(30):
        seq = _full(6, "Hiphop RnB Rap", bpm=92.0)
        for found in _accents(seq, _span_plan(seq), 0.3, seed):
            assert len(found) <= 1
            assert all(a["name"] == "echo_throw" for a in found)


def test_slip_accents_never_cut_into_a_known_vocal():
    for seed in range(30):
        seq = _full(6, "Hiphop RnB Rap", bpm=92.0)
        vocals = {t["track_id"]: [(0.0, 400.0)] for t in seq}
        for found in _accents(seq, _span_plan(seq), 0.7, seed, vocals=vocals):
            assert not any(a["name"] in tricks.SLIP and a["name"] != "word_cut" for a in found)


def test_word_cut_lands_on_a_hook():
    hooks = {i: [{"track_id": i, "start": 120.3, "end": 122.0, "bpm": 92.0, "key": "8A", "file": "h.wav"}] for i in range(1, 7)}
    cuts = []
    for seed in range(60):
        seq = _full(6, "Hiphop RnB Rap", bpm=92.0)
        for found in _accents(seq, _span_plan(seq), 0.8, seed, hooks=hooks):
            cuts += [a for a in found if a["name"] == "word_cut"]
    assert cuts
    bar = 240 / 92.0
    for a in cuts:
        assert a["hook"]["start"] == 120.3 and a["at"] <= 120.3 and abs(a["at"] / bar - round(a["at"] / bar)) < 1e-6
