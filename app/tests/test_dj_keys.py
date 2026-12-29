"""keys.py (dj-perform-contract.md sections 3, 4.1 and 4.4, B6): key shifts that fix a clash, the
limits, energy key lifts (<= 2 an hour, at lifts, short mixes only), tempo ramps between styles,
acapella candidates and layers, and the check."""

from scripts.dj import keys, perform, planner, rulebook


def _seq_track(i, bpm, n_bars=128, breakdown=None):
    bar = 240.0 / bpm
    energy = [1.0] * n_bars
    if breakdown:                       # quiet bars [a, b): a breakdown, the drop at b
        a, b = breakdown
        for k in range(a, b):
            energy[k] = 0.2
    return {"track_id": i, "title": f"T{i}", "artist": "A", "bpm": bpm, "bar_seconds": bar,
            "downbeats": [k * bar for k in range(n_bars)], "bar_energy": energy}


def _set(keys_, styles, techs, bars=32, bpms=None, energy=0.9, breakdowns=None):
    """A plan of len(keys_) tracks: playlist per style, transitions techs[i] of `bars` bars."""
    n = len(keys_)
    bpms = bpms or [126.0] * n
    seq, tracks, clock = [], [], 0.0
    for i in range(n):
        s = _seq_track(i + 1, bpms[i], breakdown=(breakdowns or {}).get(i))
        s["playlist"] = styles[i]
        seq.append(s)
        bar = s["bar_seconds"]
        tr = None
        if i < n - 1:
            tr = {"technique": techs[i], "bars": bars if techs[i] not in rulebook.NO_GRID else 1,
                  "tempo": bpms[i], "key_ok": True}
        play_from, mix_out = 8 * bar, 110 * bar
        tracks.append({"track_id": i + 1, "playlist": styles[i], "bpm": bpms[i], "camelot": keys_[i], "bar_seconds": bar,
                       "set_time": round(clock, 1), "play_from": play_from, "mix_out": mix_out, "transition": tr})
        clock += mix_out - play_from
    energies = energy if isinstance(energy, list) else [energy] * n

    def phase_at(event, seconds):
        k = max(j for j in range(n) if tracks[j]["set_time"] <= seconds + 1e-6)
        return {"name": "peak" if energies[k] >= 0.75 else "warmup", "energy": energies[k], "hard": False}
    return seq, tracks, phase_at


def _ctx(seq, tracks, phase_at):
    return perform.Context({"x": 1}, seq, tracks, 7, {}, {}, phase_at)


# ── the wheel ────────────────────────────────────────────────────────────
def test_camelot_after():
    assert keys.camelot_after("8A", 1) == "3A"        # a semitone up = 7 steps
    assert keys.camelot_after("8A", -1) == "1A"
    assert keys.camelot_after("8A", 2) == "10A"       # a whole tone up = +2, the energy boost
    assert keys.camelot_after("12B", 1) == "7B"
    assert keys.camelot_after("8A", 0) == "8A"
    assert keys.camelot_after("x", 1) is None and keys.camelot_after("8A", 0.5) is None


def test_shift_fixes_clash():
    # 1A is a semitone below 8A: a clash; shifted up one it is 8A, the same key
    assert rulebook.key_class("8A", "1A") == "clash"
    assert keys.shift_for("8A", "1A") == 1
    assert rulebook.key_relation("8A", keys.camelot_after("1A", 1)) == "same"
    # 3A, a semitone above, is "near" (the boost move): one down makes it the same key
    assert keys.shift_for("8A", "3A") == -1
    # 2A (a tritone): one semitone up reaches 9A, adjacent
    assert keys.shift_for("8A", "2A") == 1
    # in a set: a 32-bar blend between 8A and 1A gets the incoming shifted +1, heard in 8A
    seq, tracks, pa = _set(["8A", "1A", "10A"], ["techno"] * 3, ["blend", "blend"])
    counts = keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == 1 and tracks[1]["key_heard"] == "8A"
    assert tracks[0]["transition"]["key_fix"] == {"st": 1, "from": "clash", "to": "same"}
    assert "key_shift" not in tracks[2]          # 10A after a heard 8A: a +2, not a clash, and out of reach
    assert counts["shift"] == 1
    # a "near" pair is fixed only under the longest blends (32 bars), not under 16
    seq, tracks, pa = _set(["8A", "3A"], ["techno"] * 2, ["blend"], bars=32)
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == -1
    seq, tracks, pa = _set(["8A", "3A"], ["techno"] * 2, ["blend"], bars=16)
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "key_shift" not in tracks[1]


def test_shift_fixes_clash_in_a_clean_set(clean_set):
    # 1A is a semitone below 8A: a clash; shifted up one it is 8A, the same key
    assert rulebook.key_class("8A", "1A") == "clash"
    assert keys.shift_for("8A", "1A") == 1
    assert rulebook.key_relation("8A", keys.camelot_after("1A", 1)) == "same"
    # 3A, a semitone above, is a clash too (v10; the "boost" is a performed move): one down makes it the same key
    assert keys.shift_for("8A", "3A") == -1
    # 2A (a tritone): one semitone up reaches 9A, adjacent
    assert keys.shift_for("8A", "2A") == 1
    # in a set: a 32-bar blend between 8A and 1A gets the incoming shifted +1, heard in 8A
    seq, tracks, pa = _set(["8A", "1A", "10A"], ["techno"] * 3, ["blend", "blend"])
    counts = keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == 1 and tracks[1]["key_heard"] == "8A"
    assert tracks[0]["transition"]["key_fix"] == {"st": 1, "from": "clash", "to": "same"}
    assert "key_shift" not in tracks[2]          # 10A after a heard 8A: a +2, not a clash, and out of reach
    assert counts["shift"] == 1
    # v10: 3A, a semitone above 8A, is a clash on the wheel too (+7; the "energy boost" is a performed move, not a
    # blend): fixed under a 16-bar blend as well, one down makes it the same key
    seq, tracks, pa = _set(["8A", "3A"], ["techno"] * 2, ["blend"], bars=32)
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == -1
    seq, tracks, pa = _set(["8A", "3A"], ["techno"] * 2, ["blend"], bars=16)
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == -1
    # a "near" pair (10A, two steps up: a whole tone) has no semitone shift that reaches 8A: left alone
    seq, tracks, pa = _set(["8A", "10A"], ["techno"] * 2, ["blend"], bars=32)
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "key_shift" not in tracks[1]


def test_shift_limits():
    # nothing to fix: compatible keys are never shifted
    seq, tracks, pa = _set(["8A", "9A", "8B"], ["techno"] * 3, ["blend", "blend"])
    assert keys.plan_keys(_ctx(seq, tracks, pa)) == {}
    assert not any("key_shift" in t for t in tracks)
    # a clash three semitones away (5A): one semitone does not fix it -> no shift (a tritone, 2A, it does)
    assert keys.shift_for("8A", "5A") is None and keys.shift_for("8A", "2A") == 1
    seq, tracks, pa = _set(["8A", "5A"], ["techno"] * 2, ["blend"])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "key_shift" not in tracks[1]
    # a short overlap or a cut: a clash there is no clash to fix
    for tech, bars in (("blend", 8), ("cut", 1), ("breakdown_swap", 4)):
        seq, tracks, pa = _set(["8A", "1A"], ["techno"] * 2, [tech], bars=bars)
        keys.plan_keys(_ctx(seq, tracks, pa))
        assert "key_shift" not in tracks[1], tech
    # stretched more than 6%: never shifted
    seq, tracks, pa = _set(["8A", "1A"], ["techno"] * 2, ["blend"], bpms=[126.0, 136.0])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "key_shift" not in tracks[1]
    # styles with no beat-matched overlap are never shifted
    seq, tracks, pa = _set(["8A", "1A"], ["jazz"] * 2, ["blend"])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "key_shift" not in tracks[1]
    # the check removes what breaks the limits: 2 st, a shift on the first track, a 7% stretch
    seq, tracks, pa = _set(["8A", "3A", "3A"], ["techno"] * 3, ["blend", "blend"], bpms=[126.0, 126.0, 135.0])
    tracks[0]["key_shift"] = 1
    tracks[1]["key_shift"] = 2
    tracks[2]["key_shift"] = 1
    tracks[1]["transition"]["tempo"] = 126.0
    notes = keys.check(_ctx(seq, tracks, pa))
    assert not any("key_shift" in t for t in tracks)
    assert len([n for n in notes if n.startswith("KEY_SHIFT")]) == 3


def test_energy_boost_limits():
    # house at a rising peak, cuts between same-key tracks: lifts a semitone up, <= 2 an hour, 20 min apart
    n = 12
    seq, tracks, pa = _set(["8A"] * n, ["house"] * n, ["cut"] * (n - 1), energy=[0.6 + 0.03 * i for i in range(n)])
    counts = keys.plan_keys(_ctx(seq, tracks, pa))
    lifted = [t for t in tracks if t.get("key_shift") == 1]
    assert lifted and counts["lift"] == len(lifted)
    times = sorted(t["set_time"] for t in lifted)
    for a in times:
        assert sum(1 for b in times if a <= b < a + 3600) <= keys.ENERGY_BOOST_PER_HOUR
    assert all(b - a >= keys.ENERGY_MIN_GAP_S for a, b in zip(times, times[1:]))
    assert all(t["key_heard"] == "3A" for t in lifted)
    assert keys.check(_ctx(seq, tracks, pa)) == []
    # never inside a long blend, never in techno, never in a calm phase
    for styles, techs, energy in ((["house"] * 4, ["blend"] * 3, 0.95), (["techno"] * 4, ["cut"] * 3, 0.95),
                                  (["house"] * 4, ["cut"] * 3, 0.5)):
        seq, tracks, pa = _set(["8A"] * 4, styles, techs, bars=16, energy=[energy - 0.1, energy, energy + 0.05, energy + 0.1])
        keys.plan_keys(_ctx(seq, tracks, pa))
        assert not any(t.get("key_shift") for t in tracks), (styles, techs, energy)


def test_planner_boosts_count_in_the_hour():
    # the planner already chose two +2 lifts at short mixes within the hour: no lift of ours on top
    seq, tracks, pa = _set(["8A", "10A", "12A", "12A", "12A"], ["house"] * 5, ["cut"] * 4,
                           energy=[0.8, 0.85, 0.9, 0.95, 1.0])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert not any(t.get("key_shift") for t in tracks)


def test_key_move_on_the_drop_after_a_breakdown():
    # a trance track at a peak with a breakdown at bars 48-64: a +1 move on bar 64's downbeat
    seq, tracks, pa = _set(["5A", "5A"], ["trance"] * 2, ["cut"], energy=[0.9, 0.7], breakdowns={0: (48, 64)})
    ctx = _ctx(seq, tracks, pa)
    counts = keys.plan_keys(ctx)
    moves = tracks[0].get("key_moves")
    assert counts.get("move") == 1 and moves and moves[0]["st"] == 1
    assert abs(moves[0]["at"] - seq[0]["downbeats"][64]) < 1e-3
    assert tracks[0]["key_heard"] == "12A"
    assert any(s.kind == "key_move" for s in ctx.ledger.spans)
    assert keys.check(ctx) == []
    # the check drops a move off the downbeat
    tracks[0]["key_moves"][0]["at"] += 0.2
    assert any(n.startswith("KEY_MOVE") for n in keys.check(ctx)) and "key_moves" not in tracks[0]


def test_tempo_ramp_between_styles():
    # house 124 -> techno 130 mixed at 124: the incoming goes home in 8 one-bar nudges, <= 2% a bar
    seq, tracks, pa = _set(["8A", "8A"], ["house", "techno"], ["blend"], bars=16, bpms=[124.0, 130.0])
    keys.plan_keys(_ctx(seq, tracks, pa))
    ramp = tracks[0]["transition"]["tempo_ramp"]
    assert ramp["bars"] == 8 and ramp["pct_per_bar"] <= keys.TEMPO_RAMP_PCT_SOLO and ramp["to"] == 130.0
    # same style, a cut, a small stretch, a hard-style jump over 3%: no ramp
    assert keys.tempo_ramp(124, 125, 124, "blend") is None
    assert keys.tempo_ramp(124, 130, 124, "cut") is None
    assert keys.tempo_ramp(140, 150, 145, "blend", hard=True) is None
    seq, tracks, pa = _set(["8A", "8A"], ["techno", "techno"], ["blend"], bpms=[124.0, 130.0])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert "tempo_ramp" not in tracks[0]["transition"]
    # a big gap: never faster than 2% a bar, at most 16 nudges
    r = keys.tempo_ramp(128, 150, 141, "blend")
    assert r["bars"] >= 8 and r["pct_per_bar"] <= 2.0


def _hook(tid, key, bpm=126.0, bars=8):
    return {"track_id": tid, "start": 10.0, "end": 10.0 + bars * 240.0 / bpm, "bpm": bpm, "camelot": key,
            "file": f"hooks/{tid}.opus"}


def test_acapella_candidates_and_layer():
    host = {"track_id": 1, "bpm": 126.0, "camelot": "8A"}
    hooks = {1: [_hook(1, "8A")], 2: [_hook(2, "3A")], 3: [_hook(3, "8A", bpm=140.0)], 4: [_hook(4, "9A")],
             5: [_hook(5, "4A")], 6: [_hook(6, None)], 7: [_hook(7, "10A")]}
    cands = keys.acapella_candidates(host, hooks)
    ids = [c["track_id"] for c in cands]
    assert 1 not in ids and 3 not in ids and 6 not in ids      # own track, 11% off, no key
    assert ids[0] == 4 and cands[0]["key_shift"] == 0                              # no shift first
    by = {c["track_id"]: c for c in cands}
    assert by[2]["key_shift"] == -1 and by[2]["relation"] == "same"
    assert by[7]["key_shift"] == -2                                                # 2 st: an acapella over drums only
    assert by[5]["key_shift"] == -1 and by[5]["relation"] == "adjacent"   # 4A, a major third down: one more down is 9A
    plain = [c["track_id"] for c in keys.acapella_candidates(host, hooks, over_drums=False)]
    assert 7 not in plain and 2 in plain                     # without drums only 1 st
    lay = keys.acapella_layer(by[2], at=96.0, bar_seconds=240.0 / 126)
    assert lay["deck"] == "D" and lay["role"] == "acapella" and lay["kind"] == "hook"
    assert lay["loop"] == {"bars": 8} and abs(lay["until"] - lay["at"] - 16 * 240.0 / 126) < 0.002   # two passes, 16 bars
    assert lay["key_shift"] == -1 and lay["hp"] >= 120 and lay["eq"]["low"] <= -20
    beats = [a[0] for a in lay["auto"]]
    assert lay["auto"][0] == [0, "fader", 0, "step"] and beats[-1] == 64 and lay["auto"][-1][2] == 0
    assert beats[1] <= 0.25 and 64 - beats[2] <= 0.25                               # gated on the ones
    one = keys.acapella_layer(by[2], at=96.0, bar_seconds=240.0 / 126, passes=1)
    assert one["loop"] is None and abs(one["until"] - one["at"] - 8 * 240.0 / 126) < 0.002
    assert keys.acapella_layer(by[2], 0, 2.0, passes=5)["until"] <= 16 * 2.0 + 1e-6     # capped at 16 bars


def test_place_keeps_compatible_sets_unchanged():
    # compatible keys in one style: the step writes nothing, so perform adds nothing
    seq, tracks, pa = _set(["8A", "9A", "9A", "8B"], ["techno"] * 4, ["bass_swap"] * 3, bars=16)
    import copy
    before = copy.deepcopy(tracks)
    assert keys.plan_keys(_ctx(seq, tracks, pa)) == {}
    assert tracks == before


def test_tricks_follow_the_keys():
    # an acapella over a shifted incoming takes its shift; a loop roll on a shifted track drops the shift
    seq, tracks, pa = _set(["8A", "1A", "1A"], ["techno"] * 3, ["blend", "blend"])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == 1 and tracks[2]["key_shift"] == 1
    tracks[0]["transition"]["tricks"] = [{"name": "acapella", "at_beat": 128, "deck": "out", "bars": 8}]
    tracks[2]["tricks"] = [{"name": "loop_roll", "at": 120.0}]
    notes = keys.check(_ctx(seq, tracks, pa))
    assert tracks[0]["transition"]["tricks"][0]["key_shift"] == 1
    assert "key_shift" not in tracks[2] and "key_fix" not in tracks[1]["transition"]
    assert tracks[1]["key_shift"] == 1
    assert any(n.startswith("KEY_SHIFT_TRICK") for n in notes)
    # effects on the deck's output (echo, filter) do not care
    seq, tracks, pa = _set(["8A", "1A"], ["techno"] * 2, ["blend"])
    keys.plan_keys(_ctx(seq, tracks, pa))
    tracks[1]["tricks"] = [{"name": "echo_throw", "at": 120.0}]
    assert keys.check(_ctx(seq, tracks, pa)) == [] and tracks[1]["key_shift"] == 1


def test_shift_keeps_the_stretcher_gentle():
    # the incoming runs 3% fast in the mix: a shift down would make the stretcher work at 9%, so
    # 3A (a semitone above 8A, fixed by -1 st... or by nothing else) stays unshifted; 1A (fixed by +1) is shifted
    seq, tracks, pa = _set(["8A", "3A"], ["techno"] * 2, ["blend"], bars=32, bpms=[130.0, 126.2])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert keys._effective_pct(tracks[0]["transition"], tracks[1], -1) > keys.EFFECTIVE_STRETCH_MAX
    assert "key_shift" not in tracks[1]
    seq, tracks, pa = _set(["8A", "1A"], ["techno"] * 2, ["blend"], bars=32, bpms=[130.0, 126.2])
    keys.plan_keys(_ctx(seq, tracks, pa))
    assert tracks[1]["key_shift"] == 1 and keys._effective_pct(tracks[0]["transition"], tracks[1], 1) < 3


def _plain_rec(i, camelot, bpm=174.0, energy=0.5, playlist="DNB"):
    return {"track_id": i, "title": f"Tune number {i} rolling", "artist": f"Act {i}", "camelot": camelot, "bpm": bpm,
            "playlist": playlist, "energy01": energy}


def test_a_plain_clean_set_trades_a_key_clash_away(monkeypatch):
    """v10 plain sets (drum and bass, trance ...): a clashing link's record is traded for an unused record of the
    set's own playlists near its tempo and energy; the first and the last record stay; a trade may not widen a
    tempo gap to a neighbour past what it was or past LONG_GAP; show sets are left alone."""
    from scripts.dj import planner
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    seq = [_plain_rec(1, "8A", 170.0), _plain_rec(2, "3B"), _plain_rec(3, "8A"), _plain_rec(4, "9A")]   # 8A-3B-8A: two clashes
    far = _plain_rec(5, "8A", 178.0)        # 2.3 % from the traded record, but 4.7 % from its 170 neighbour: no
    near = _plain_rec(6, "8A", 172.0)
    other = _plain_rec(7, "8A", 174.0, playlist="Techno")   # not the set's playlist
    pool = seq + [far, near, other]
    event = {"phases": [{"genres": ["DNB"]}]}
    out = planner._plain_keys(event, list(seq), pool, played=[], keep_first=True)
    assert [t["track_id"] for t in out] == [1, 6, 3, 4], [t["camelot"] for t in out]
    assert not any(planner.key_clash_raw(a, b) for a, b in zip(out, out[1:]))
    monkeypatch.setenv("DJ_SET_STYLE", "show")
    assert planner._plain_keys(event, list(seq), pool, played=[], keep_first=True) == seq


def test_a_plain_clean_set_swaps_two_records_when_no_trade_fits(monkeypatch):
    """No unused record in the crate: two records of the set change places instead, when that leaves fewer
    clashing links and no new one (7A-10A-9A-8A-11A -> 7A-8A-9A-10A-11A); the first and last record stay."""
    from scripts.dj import planner
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    seq = [_plain_rec(i, k) for i, k in enumerate(("7A", "10A", "9A", "8A", "11A"), start=1)]
    event = {"phases": [{"genres": ["DNB"]}]}
    out = planner._plain_keys(event, list(seq), list(seq), played=[], keep_first=True)
    assert [t["camelot"] for t in out] == ["7A", "8A", "9A", "10A", "11A"]
    assert out[0]["track_id"] == 1 and out[-1]["track_id"] == 5


def test_drum_and_bass_swaps_wait_for_the_full_drop_and_keep_a_tighter_grid(monkeypatch):
    """v10 tier 1 (drum and bass): the swap bar of an EQ blend lands on the record's FULL drop (drums and bass), not on
    a bass swell before it; and a breakbeat record's grid may be at most CLEAN_GRID_MS_STYLE['dnb'] ms off."""
    from scripts.dj import planner
    bar = 240.0 / 174.0
    track = {"track_id": 9, "title": "Roller", "artist": "X", "playlist": "DNB", "bpm": 174.0, "bar_seconds": bar,
             "phrases": [15.0 + 8 * k * bar for k in range(12)], "mix_in": 15.0}
    monkeypatch.setattr(planner, "groove_time", lambda t: 54.7)
    monkeypatch.setattr(planner, "low_drop", lambda t: 58.8)
    monkeypatch.setattr(planner, "layer_drop", lambda t: 85.7)
    entry = planner.groove_entry_for(track, 15.0, 32, bar, swap=16)
    assert 85.7 - 16 * bar - 1e-6 <= entry <= 85.7 - 16 * bar + 8 * bar + 1e-6     # the drop on the swap bar, on a phrase
    house = dict(track, playlist="Road trip house")
    assert planner.groove_entry_for(house, 15.0, 32, bar, swap=16) < entry            # house keeps the low-layer target
    assert planner.clean_grid_limit(track) == 3.0 and planner.clean_grid_limit(house) == planner.CLEAN_GRID_MS


def test_mend_groups_keep_a_swap_together_and_a_trade_alone():
    r = lambda i: {"track_id": i}
    old = [r(1), r(2), r(3), r(4), r(5), r(6)]
    # 2 traded for 9; 3 and 5 swapped; 6 traded for 8
    new = [r(1), r(9), r(5), r(4), r(3), r(8)]
    assert planner._mend_groups(old, new) == [[1], [2, 4], [5]]
    # a trade whose old record moved on: 2 -> 7 at position 1, 2 now at position 3, 4 gone: one group
    new = [r(1), r(7), r(3), r(2), r(5), r(6)]
    assert planner._mend_groups(old, new) == [[1, 3]]
    # a cycle of three moved records
    new = [r(1), r(3), r(4), r(2), r(5), r(6)]
    assert planner._mend_groups(old, new) == [[1, 2, 3]]
    assert planner._mend_groups(old, list(old)) == []
    # every group applied alone keeps each record once
    new = [r(1), r(7), r(5), r(2), r(3), r(8)]
    for group in planner._mend_groups(old, new):
        trial = list(old)
        for p in group:
            trial[p] = new[p]
        assert len({t["track_id"] for t in trial}) == len(trial)
    assert planner._clash_count([{"camelot": "8A"}, {"camelot": "3B"}, {"camelot": "8A"}, {"camelot": "9A"}]) == 2
