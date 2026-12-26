"""Performance tricks on a planned set (tricks.py): which tricks a style gets,
how often, where they sit on the transition, and never over the other track's vocal."""
import json
import random

from dj import planner, rulebook, tricks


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
    """the listener's "hiphop chillings afternoon": no scratch at all before. Now light ones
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
                # a bass swap: the incoming has no lows before the drop, the roll keeps its own
                assert t["hp_to"] == (0 if tr["technique"] == "bass_swap" else 2000)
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


def test_load_hooks_reads_the_stems_manifest_v1(tmp_path):
    (tmp_path / "hooks").mkdir()
    man = {"version": 1, "items": [
        {"track_id": 1, "kind": "hook", "start": 157.0, "end": 171.8, "bpm": 129.7, "key": "G major", "camelot": "9B", "usable": True, "file": "hooks/1.opus"},
        {"track_id": 2, "kind": "hook", "start": 10, "end": 20, "usable": False, "file": "hooks/2.opus"},
        {"track_id": 1, "kind": "oneshot", "start": 124.0, "end": 124.3, "file": "oneshots/1_0.opus"}],
        "vocal_activity": {"1": [{"start": 100, "end": 103, "beats": [100, 100.5, 101, 101.5, 102, 102.5], "vocal": [0, 0.6, 0.9, 0.2, 0.7, 0.8]}]}}
    (tmp_path / "hooks" / "manifest.json").write_text(json.dumps(man))
    hooks, vocals = tricks.load_hooks(str(tmp_path / "dj.db"))
    assert list(hooks) == [1] and len(hooks[1]) == 1                    # usable hooks only, no one-shots
    assert hooks[1][0]["file"] == "hooks/1.opus" and hooks[1][0]["camelot"] == "9B"
    assert vocals == {1: [(100.5, 101.5), (102.0, 103.0)]}             # beats at 0.5 and up, joined


def test_vocal_in_knows_and_does_not_know():
    t = {"track_id": 3}
    assert tricks.vocal_in(t, 0, 10) is None
    assert tricks.vocal_in(t, 0, 10, vocals={3: []}) is False
    assert tricks.vocal_in(t, 0, 10, vocals={3: [(9, 12)]}) is True
    assert tricks.vocal_in(t, 0, 10, hooks={3: [{"start": 20, "end": 22}]}) is False


# ── in-track tricks: the same placement step (place_tricks) ──
BAR = 240 / 128


def _track(track_id, playlist="Techno", bpm=128.0, n=240):
    """Groove with a 16-bar breakdown every 64 bars and a fill before each 16-bar phrase."""
    e = [0.3] * 16 + [1.0] * (n - 16)
    for k in range(16, n, 16):
        e[k - 1] = 0.4 if k % 64 else e[k - 1]
    for b in range(80, n - 16, 64):
        e[b:b + 16] = [0.25] * 16
    bar = 240 / bpm
    return {"track_id": track_id, "playlist": playlist, "bpm": bpm, "bar_seconds": bar, "bar_energy": e,
            "downbeats": [k * bar for k in range(n)], "mix_in": 0.0, "camelot": "8A", "title": "t",
            "artist": f"a{track_id}", "energy01": 0.7, "intro_end": 30.0}


def _set(playlist, energy, n_tracks=12, bpm=128.0, technique="bass_swap", hooks=None, vocals=None, seed=1):
    seq, tracks, clock = [], [], 0.0
    for i in range(n_tracks):
        t = _track(i + 1, playlist, bpm)
        seq.append(t)
        play_from, mix_out = 0.0, 200 * t["bar_seconds"]
        tracks.append({"track_id": t["track_id"], "set_time": clock, "play_from": play_from, "mix_out": mix_out,
                       "transition": {"technique": technique, "bars": 16, "tempo": bpm, "key_ok": True}
                       if i + 1 < n_tracks else None, "reasons": []})
        clock += mix_out - play_from
    event = {"phases": [{"name": "p", "minutes": clock / 60 + 1, "energy": energy}]}
    counts = tricks.place_tricks(event, seq, tracks, random.Random(seed), hooks or {}, vocals or {}, planner.phase_at)
    return tracks, {t["track_id"]: t for t in seq}, counts


def _all(tracks):
    return [(t["set_time"] + a["at"] - t["play_from"], a) for t in tracks for a in t["tricks"]]


def test_one_field_per_place_and_the_counts_match():
    tracks, _, counts = _set("Hiphop RnB Rap", 1.0, bpm=92.0, technique="cut")
    assert all("accents" not in t for t in tracks)
    assert counts["in_track"] == sum(len(t["tricks"]) for t in tracks) > 0
    assert counts["transition"] == sum(len((t["transition"] or {}).get("tricks") or []) for t in tracks)
    for _, a in _all(tracks):
        assert a["name"] in tricks.IN_TRACK and a["land"] > a["at"]


def test_techno_gets_throws_and_kills_on_phrase_ends_never_scratches():
    tracks, by_id, _ = _set("Techno", 0.9)
    found = _all(tracks)
    names = {a["name"] for _, a in found}
    assert found and "echo_throw" in names and not names & {"scratch_fill", "vocal_chop", "word_cut"}
    for t in tracks:
        for a in t["tricks"]:
            track = by_id[t["track_id"]]
            assert abs(a["at"] - (rulebook.bar_time(track, a["bar"]) + a["beat"] * track["bar_seconds"] / 4)) < 0.01
            if a["name"] == "echo_throw":
                assert a["beat"] == 3.0                         # the last beat of the bar before a change
            k = a["bar"]
            assert tricks.EDGE_BARS <= k <= 200 - tricks.TAIL_BARS


def test_spacing_same_family_never_twice_in_a_row_and_big_ones_apart():
    tracks, _, _ = _set("Hiphop RnB Rap", 1.0, bpm=92.0)
    found = sorted(_all(tracks), key=lambda f: f[0])
    assert any(a["name"] == "scratch_fill" for _, a in found)
    for (t0, a0), (t1, a1) in zip(found, found[1:]):
        assert tricks.family(a0["name"]) != tricks.family(a1["name"]) or t1 - t0 > 200 * 240 / 92
        assert t1 - t0 >= tricks.SMALL_GAP - 1e-6
    bigs = [t for t, a in found if a["big"]]
    assert all(b - a >= tricks.BIG_GAP - 1e-6 for a, b in zip(bigs, bigs[1:]))
    # a fill is a pattern or a routine [[name, beats], ...] (scratch.py, B7)
    assert all(({a["pattern"]} if isinstance(a["pattern"], str) else {p[0] for p in a["pattern"]}) <= set(tricks.SCRATCH_PATTERNS)
               for _, a in found if a["name"] == "scratch_fill")


def test_a_calm_phase_gets_fewer_and_gentler_tricks_than_the_peak():
    calm, _, _ = _set("Techno", 0.1)
    peak, _, _ = _set("Techno", 1.0)
    assert len(_all(calm)) < len(_all(peak))
    assert not {a["name"] for _, a in _all(calm)} & set(tricks.LOUD_TRICKS)


def test_styles_without_a_budget_play_none():
    tracks, _, _ = _set("Classical", 1.0)
    assert all(t["tricks"] == [] for t in tracks)


def test_an_echo_throw_exit_is_not_followed_by_an_echo_throw_trick():
    for seed in range(10):
        tracks, _, _ = _set("Techno", 1.0, n_tracks=2, technique="echo_throw", seed=seed)
        first = tracks[1]["tricks"][:1]
        assert not first or tricks.family(first[0]["name"]) != "echo"


def test_slip_tricks_never_cut_into_a_known_vocal():
    for seed in range(10):
        vocals = {i: [(0.0, 1000.0)] for i in range(1, 13)}
        tracks, _, _ = _set("Hiphop RnB Rap", 1.0, bpm=92.0, vocals=vocals, seed=seed)
        assert not any(a["name"] in tricks.SLIP for _, a in _all(tracks))


def test_word_cut_lands_on_a_hook():
    bar = 240 / 92.0
    hooks = {i: [{"track_id": i, "start": 100 * bar + 0.3, "end": 100 * bar + 2.0, "bpm": 92.0, "key": "8A",
                  "file": "h.wav"}] for i in range(1, 13)}
    cuts = []
    for seed in range(10):
        tracks, _, _ = _set("Hiphop RnB Rap", 1.0, bpm=92.0, hooks=hooks, seed=seed)
        cuts += [a for _, a in _all(tracks) if a["name"] == "word_cut"]
    assert cuts
    for a in cuts:
        assert a["hook"]["start"] == hooks[1][0]["start"] and a["at"] <= a["hook"]["start"]
        assert abs(a["at"] - round(a["at"] / bar) * bar) < 2e-3
