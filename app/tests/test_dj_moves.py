"""Performance moves (moves.py, tricks.py's loop halving and rewinds, the chop's
quick-cut curves): hot cues, beat jumps, cue juggles, double drops, quick cuts,
earned rewinds, where they go per genre and at what rate, and that the timing
they ask of the engine is exact (dj-perform-contract.md sections 3, 4 and 6)."""

import copy
import random

import pytest

from scripts.dj import critic, levels, moves, perform, rulebook, tricks

# intro, groove, breakdown, groove, breakdown, groove, outro (bars, bar energy)
LAYOUT = [(0, 32, 0.5), (32, 64, 1.0), (64, 80, 0.3), (80, 112, 1.0), (112, 128, 0.3), (128, 160, 1.0),
          (160, 176, 0.5)]


def _track(i, playlist, bpm, camelot="8A", energy01=0.8, layout=LAYOUT, offset=0.25):
    n, bar = layout[-1][1], 240.0 / bpm
    return {"track_id": i, "title": f"T{i}", "artist": f"A{i}", "playlist": playlist, "bpm": bpm, "bar_seconds": bar,
            "downbeats": [offset + k * bar for k in range(n)], "beats": [offset + k * bar / 4 for k in range(4 * n)],
            "bar_energy": [v for a, b, v in layout for _ in range(a, b)], "duration": offset + n * bar,
            "camelot": camelot, "energy01": energy01, "grid_confidence": 0.8, "mix_in": offset,
            "intro_end": offset + 32 * bar}


def _plan(seq, techniques, play_bar=16, out_bar=96, bars=16):
    tracks, clock = [], 0.0
    for i, t in enumerate(seq):
        tr = None
        if i + 1 < len(seq):
            tech = techniques[i % len(techniques)]
            tr = {"technique": tech, "bars": 1 if tech == "cut" else bars, "tempo": t["bpm"], "key_ok": True,
                  "explore": False}
        pf, mo = t["downbeats"][play_bar], t["downbeats"][out_bar]
        tracks.append({"track_id": t["track_id"], "playlist": t["playlist"], "bpm": t["bpm"], "set_time": round(clock, 1),
                       "play_from": pf, "mix_out": mo, "transition": tr, "reasons": []})
        clock += mo - pf
    return tracks


def _phase(energy=0.9, name="peak"):
    return lambda event, seconds: {"name": name, "energy": energy, "hard": False}


def _ctx(seq, plan, seed=1, energy=0.9, hooks=None, vocals=None, name="peak"):
    return perform.Context({"x": 1}, seq, plan, seed, hooks or {}, vocals or {}, _phase(energy, name))


def _set(playlist, bpm, n, techniques, **kw):
    seq = [_track(i + 1, playlist, bpm) for i in range(n)]
    return seq, _plan(seq, techniques, **kw)


# the measured technique shares of the allowed sets (rulebook.PRO), as a repeating list of 20
HARDCORE_MIX = ["cut"] * 10 + ["bass_swap"] * 7 + ["filter"] * 2 + ["blend"]
TECHNO_MIX = ["cut"] * 9 + ["bass_swap"] * 4 + ["filter"] * 4 + ["blend"] * 3


def _shuffled(mix, seed):
    m = list(mix)
    random.Random(seed).shuffle(m)
    return m


# ── hot cues ────────────────────────────────────────────────────────────
def test_cues_on_the_grid():
    seq, plan = _set("Techno", 132.0, 6, ["bass_swap"])
    hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": t["downbeats"][40] + 0.07, "end": t["downbeats"][41]}]
             for t in seq}
    ctx = _ctx(seq, plan, hooks=hooks)
    counts = moves.plan_moves(ctx)
    assert counts["cues"] >= 6 * 4
    for t, e in zip(seq, plan):
        cues = e["cues"]
        assert 4 <= len(cues) <= moves.MAX_CUES
        assert [c["at"] for c in cues] == sorted(c["at"] for c in cues)
        assert {c["kind"] for c in cues} <= {"intro", "build", "drop", "break", "vocal", "hook", "outro", "loop"}
        assert all(e["play_from"] - 1e-6 <= c["at"] <= e["mix_out"] + 1e-6 for c in cues)
        for c in cues:                                     # sample-exact: an analysed downbeat or beat, not a rounding
            grid = t["beats"] if c["kind"] in ("vocal", "hook") else t["downbeats"]
            assert min(abs(g - c["at"]) for g in grid) < 1e-6, c
        drops = {round(t["downbeats"][r], 6) for r in critic.sections(t)["rises"]
                 if e["play_from"] <= t["downbeats"][r] <= e["mix_out"]}
        assert drops <= {c["at"] for c in cues if c["kind"] == "drop"}
        assert any(c["kind"] == "hook" for c in cues)
        assert cues[0]["at"] == pytest.approx(e["play_from"]) and cues[-1]["at"] == pytest.approx(e["mix_out"])


# ── beat jumps ──────────────────────────────────────────────────────────
def _all_jumps(playlist, bpm, seeds, energy=0.9, techniques=("bass_swap",), n=8):
    found = []
    for seed in seeds:
        seq, plan = _set(playlist, bpm, n, list(techniques))
        ctx = _ctx(seq, plan, seed=seed, energy=energy)
        moves.plan_moves(ctx)
        notes = moves.check(ctx)
        assert not [x for x in notes if x.startswith("JUMP")], notes
        for t, e in zip(seq, plan):
            found += [(t, e, j) for j in e.get("jumps") or []]
    return found


def test_jumps_phrase_downbeats():
    found = _all_jumps("Techno", 132.0, range(30))
    kinds = {j["kind"] for _, _, j in found}
    assert {"extend", "skip"} <= kinds, kinds
    for t, e, j in found:
        downs = t["downbeats"]
        ka = min(range(len(downs)), key=lambda k: abs(downs[k] - j["at"]))
        kt = min(range(len(downs)), key=lambda k: abs(downs[k] - j["to"]))
        assert abs(downs[ka] - j["at"]) < 1e-6 and abs(downs[kt] - j["to"]) < 1e-6     # on downbeats, sample-exact
        assert (ka - kt) % moves.PHRASE == 0 and j["bars"] == kt - ka                     # whole phrases
        beat = t["bar_seconds"] / 4
        assert max(j["at"], j["to"]) <= e["mix_out"] - moves.PREROLL - 4 * beat           # never into the mix
        assert min(j["at"], j["to"]) >= e["play_from"] + tricks.EDGE_BARS * t["bar_seconds"] - 1e-6
        s = critic.sections(t)
        if j["kind"] == "skip":                     # from the breakdown's first bar to its last phrase
            r = next(x for x in s["rises"] if x > ka)
            assert ka in s["falls"] and kt == r - moves.PHRASE and r - ka >= moves.SKIP_MIN_BARS
        else:                                       # back inside one loud section
            assert all(t["bar_energy"][k] >= critic.LOUD for k in range(kt, ka))


def test_jumps_only_at_the_peak_for_skips_and_never_in_calm_phases():
    calm = _all_jumps("Techno", 132.0, range(30), energy=0.3)
    assert not calm
    mid = _all_jumps("Techno", 132.0, range(30), energy=0.6)
    assert mid and all(j["kind"] != "skip" for _, _, j in mid)


def test_jumps_never_into_a_vocal_line():
    seq, plan = _set("Techno", 132.0, 8, ["bass_swap"])
    # every track sings across the bars a jump would land on (48, 72)
    vocals = {t["track_id"]: [(t["downbeats"][30], t["downbeats"][50]), (t["downbeats"][70], t["downbeats"][74])]
              for t in seq}
    for seed in range(30):
        s2, p2 = copy.deepcopy(seq), copy.deepcopy(plan)
        ctx = _ctx(s2, p2, seed=seed, vocals=vocals)
        moves.plan_moves(ctx)
        assert not any(e.get("jumps") for e in p2)


def test_jumps_retime():
    seq, plan = _set("Techno", 132.0, 10, ["bass_swap"])
    for seed in range(40):
        s2, p2 = copy.deepcopy(seq), copy.deepcopy(plan)
        out = perform.place({"x": 1}, s2, p2, seed, {}, {}, _phase())
        if any(e.get("jumps") for e in p2):
            break
    assert any(e.get("jumps") for e in p2) and out["counts"]["moves"]
    for a, b in zip(p2, p2[1:]):
        shift = sum(j["at"] - j["to"] for j in a.get("jumps") or [])
        assert b["set_time"] == pytest.approx(a["set_time"] + a["mix_out"] - a["play_from"] + shift, abs=0.11)
    i = next(i for i, e in enumerate(p2) if e.get("jumps"))
    j = p2[i]["jumps"][0]
    ctx = perform.Context({"x": 1}, s2, p2, 1, {}, {}, _phase())
    after = max(j["at"], j["to"]) + 1.0
    assert moves.set_at(ctx, i, after) == pytest.approx(p2[i]["set_time"] + after - p2[i]["play_from"] + j["at"] - j["to"])


def test_tricks_keep_clear_of_jumps():
    seq, plan = _set("Hard techno", 150.0, 12, ["bass_swap", "cut"])
    for seed in range(30):
        s2, p2 = copy.deepcopy(seq), copy.deepcopy(plan)
        perform.place({"x": 1}, s2, p2, seed, {}, {}, _phase())
        for t, e in zip(s2, p2):
            for a in e.get("tricks") or []:
                assert not tricks.jump_blocked(e, a["at"], a["land"], t["bar_seconds"]), (a, e.get("jumps"))


# ── cue juggling ────────────────────────────────────────────────────────
def test_juggles_on_beats_land_where_due():
    groups = 0
    for seed in range(40):
        seq, plan = _set("Hiphop RnB Rap", 92.0, 12, ["cut"])
        hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": t["downbeats"][58] + 0.05,
                                  "end": t["downbeats"][59]}] for t in seq}
        ctx = _ctx(seq, plan, seed=seed, energy=0.7, hooks=hooks, name="party")
        moves.plan_moves(ctx)
        assert not [x for x in moves.check(ctx) if x.startswith("JUMP")]
        stats = moves.plan_stats(plan, seq)["hiphop"]
        assert stats["juggle"] <= moves.JUGGLES_PER_HOUR * max(1.0, stats["seconds"] / 3600) + 1e-9
        for t, e in zip(seq, plan):
            js = [j for j in e.get("jumps") or [] if j["kind"] == "juggle"]
            if not js:
                continue
            groups += 1
            beats, beat = t["beats"], t["bar_seconds"] / 4
            for j in js:
                assert min(abs(b - j["at"]) for b in beats) < 1e-6 and min(abs(b - j["to"]) for b in beats) < 1e-6
            assert min(abs(d - js[0]["at"]) for d in t["downbeats"]) < 1e-6       # starts on the bar's one
            assert min(abs(d - js[-1]["to"]) for d in t["downbeats"]) < 1e-6      # lands on the next phrase's one
            assert js[-1]["to"] - js[0]["at"] == pytest.approx(4 * beat, abs=1e-6)  # where the track would be anyway
            stays = [(b["at"] - a["to"]) / beat for a, b in zip(js, js[1:])]
            assert all(abs(s - round(s)) < 1e-6 and s >= 1 for s in stays) and sum(stays) == pytest.approx(4)
            assert sum(j["at"] - j["to"] for j in js) == pytest.approx(0.0, abs=1e-6)   # set times unchanged
            assert any(j["cue"].startswith("hook") for j in js)
            assert moves.sort_jumps(e["jumps"]) == e["jumps"]
    assert groups >= 5
    # techno never juggles
    assert not [j for _, _, j in _all_jumps("Techno", 132.0, range(20)) if j["kind"] == "juggle"]


# ── double drops ────────────────────────────────────────────────────────
def _double_drops(playlist, bpm, seeds, techniques=("bass_swap",), n=24, camelot="8A"):
    out = []
    for seed in seeds:
        seq, plan = _set(playlist, bpm, n, list(techniques))
        for t in seq:
            t["camelot"] = camelot
        ctx = _ctx(seq, plan, seed=seed)
        moves.plan_moves(ctx)
        notes = moves.check(ctx)
        assert not [x for x in notes if x.startswith("DOUBLE_DROP")], notes
        out.append((seq, plan))
    return out


def test_double_drop_aligned():
    n = 0
    for seq, plan in _double_drops("Hardcore Gabber", 170.0, range(6)):
        total = plan[-1]["set_time"] + plan[-1]["mix_out"] - plan[-1]["play_from"]
        times = []
        for i, e in enumerate(plan[:-1]):
            tr = e["transition"]
            if tr.get("shape") != "double_drop":
                continue
            n += 1
            out, inc, nxt = seq[i], seq[i + 1], plan[i + 1]
            N = tr["drop_beat"] // 4
            assert tr["technique"] == "bass_swap" and tr["drop_beat"] % 4 == 0 and tr["bars"] > N
            ko, ki = rulebook.bar_index(out, e["mix_out"]), rulebook.bar_index(inc, nxt["play_from"])
            # both transition starts are analysed downbeats, so the engine's beat lock puts bar N of
            # both on one downbeat: the drops coincide to the grid's precision (the browser measures ms)
            assert abs(out["downbeats"][ko] - e["mix_out"]) < 1e-6 and abs(inc["downbeats"][ki] - nxt["play_from"]) < 1e-6
            assert ko + N in critic.sections(out)["rises"] and ki + N in critic.sections(inc)["rises"]
            # one bassline: the incoming's low is cut until the swap, the outgoing's from it, swap on or after the drop
            sw = critic.swap_bar(tr["bars"], tr["fx"]["swap_at"])
            assert sw in (N, N + (tr["bars"] - N) // 2)
            o, n_ = levels.curves("bass_swap", tr["bars"], tr["fx"]["swap_at"])
            assert levels.value_at(n_["low"], N - 0.01, 0) == levels.KILL_DB
            assert levels.value_at(n_["low"], N, 0) == 0 and levels.value_at(o["low"], N, 0) == levels.KILL_DB
            res = levels.checks(out, inc, "bass_swap", tr["bars"], e["mix_out"], nxt["play_from"], tr["fx"]["swap_at"])
            assert res["hole"] == 0 and res["silence"] == 0 and res["clash"] == 0, res
            assert res["step_min"] >= -levels.STEP_DB                      # the drop may rise, never dip
            times.append((e["set_time"] + e["mix_out"] - e["play_from"], i))
        gap = moves.DOUBLE_DROP_GAP_MIN["hardcore"] * 60      # hardcore's own spacing (setstats: ~one in 10 min)
        assert all(b[0] - a[0] >= gap - 1 and b[1] - a[1] >= 2 for a, b in zip(times, times[1:]))
        assert all(t >= moves.DOUBLE_DROP_FIRST_STYLE["hardcore"] * total - 200 for t, _ in times)
    assert n >= 3


def test_double_drop_needs_keys_and_tempo():
    assert not any(e["transition"] and e["transition"].get("shape") for _, p in      # techno, key unknown: none
                   _double_drops("Techno", 132.0, range(6), camelot=None) for e in p)
    # hardcore: kick-bass drops, a key one step off or not found still plays (DOUBLE_DROP_KEYS); a clash never
    assert any(e["transition"] and e["transition"].get("shape") for _, p in
               _double_drops("Hardcore Gabber", 170.0, range(6), camelot=None) for e in p)
    adjacent = 0
    for seed in range(4):
        seq, plan = _set("Hardcore Gabber", 170.0, 24, ["bass_swap"])
        for k, t in enumerate(seq):
            t["camelot"] = "8A" if k % 2 else "9A"           # adjacent on the wheel
        moves.plan_moves(_ctx(seq, plan, seed=seed))
        adjacent += sum(1 for e in plan if e["transition"] and e["transition"].get("shape"))
    assert adjacent
    clash = []
    for seed in range(6):
        seq, plan = _set("Hardcore Gabber", 170.0, 24, ["bass_swap"])
        for k, t in enumerate(seq):
            t["camelot"] = "8A" if k % 2 else "3B"           # every pair clashes
        moves.plan_moves(_ctx(seq, plan, seed=seed))
        clash += [e for e in plan if e["transition"] and e["transition"].get("shape")]
    assert not clash
    gap = []
    for seed in range(6):
        seq = [_track(k + 1, "Hardcore Gabber", 165.0 if k % 2 else 175.0) for k in range(24)]   # 6% apart
        plan = _plan(seq, ["bass_swap"])
        moves.plan_moves(_ctx(seq, plan, seed=seed))
        gap += [e for e in plan if e["transition"] and e["transition"].get("shape")]
    assert not gap


def test_double_drop_not_in_house_or_calm():
    for seq, plan in _double_drops("House music", 124.0, range(6)):
        assert not any(e["transition"] and e["transition"].get("shape") for e in plan)
    for seed in range(6):
        seq, plan = _set("Hardcore Gabber", 170.0, 24, ["bass_swap"])
        moves.plan_moves(_ctx(seq, plan, seed=seed, energy=0.3))
        assert not any(e["transition"] and e["transition"].get("shape") for e in plan)


# ── quick cuts ──────────────────────────────────────────────────────────
def test_double_cut_curve():
    o, i = levels.curves("chop", 2, chop="double")
    assert o["fader"] == [[0, 1, "step"], [1.0, 0, "step"], [1.25, 1, "step"], [2, 0, "step"]]
    assert i["fader"] == [[0, 0, "step"], [1.0, 1, "step"], [1.25, 0, "step"], [2, 1, "step"]]
    o2, i2 = levels.curves("chop", 2, chop="quick")
    assert [p[0] for p in i2["fader"]] == [0, 0.0, 0.5, 1.0, 1.25, 1.5, 1.75, 2]
    o1, i1 = levels.curves("chop", 1, chop="quick")
    assert [p[0] for p in i1["fader"]] == [0, 0.0, 0.25, 0.5, 0.75, 1]
    for a, b, B in ((o, i, 2), (o2, i2, 2), (o1, i1, 1)):      # never both decks at once, never neither
        for k in range(B * 32):
            x = k / 32
            assert levels.value_at(a["fader"], x, 1) + levels.value_at(b["fader"], x, 0) == 1
    assert levels.curves("chop", 4) == levels.curves("chop", 4, chop=None) == levels.curves("chop", 4, chop="nope")
    t = _track(1, "Hardcore", 170.0)
    u = _track(2, "Hardcore", 170.0)
    for pat in ("double", "quick"):                             # no level holes between two loud tracks
        res = levels.checks(t, u, "chop", 2, t["downbeats"][94], u["downbeats"][46], chop=pat)
        assert res["hole"] == 0 and res["silence"] == 0 and res["clash"] == 0, (pat, res)


def test_quick_cuts_in_the_hard_styles_only():
    found = 0
    for seed in range(10):
        seq, plan = _set("Hardcore Gabber", 170.0, 24, ["cut", "chop"])
        before = copy.deepcopy(plan)
        moves.plan_moves(_ctx(seq, plan, seed=seed))
        qc = [i for i, e in enumerate(plan[:-1]) if (e["transition"].get("fx") or {}).get("chop")]
        assert all(b - a > 1 for a, b in zip(qc, qc[1:]))           # never two in a row
        for i in qc:
            tr, old = plan[i]["transition"], before[i]["transition"]
            found += 1
            assert tr["technique"] == "chop" and tr["fx"]["chop"] in ("double", "quick")
            if old["technique"] == "cut":         # moved back by its bars, so the switch stays where the cut was
                bar = seq[i]["bar_seconds"]
                assert plan[i]["mix_out"] == pytest.approx(before[i]["mix_out"] - tr["bars"] * bar, abs=1e-6)
                assert plan[i + 1]["play_from"] == pytest.approx(before[i + 1]["play_from"] - tr["bars"] * bar, abs=1e-6)
                assert tr["tempo"] == seq[i]["bpm"]
    assert found >= 10
    for playlist, bpm in (("Techno", 132.0), ("House music", 124.0), ("Hiphop RnB Rap", 92.0)):
        seq, plan = _set(playlist, bpm, 24, ["cut", "chop"])
        moves.plan_moves(_ctx(seq, plan, seed=3))
        assert not any((e["transition"] or {}).get("fx", {}).get("chop") for e in plan if e["transition"])


# ── rewinds ─────────────────────────────────────────────────────────────
def test_rewind_earned():
    seq = [_track(i + 1, "Drum and bass", 174.0, energy01=e) for i, e in enumerate((0.6, 0.9, 0.5, 0.95))]
    plan = _plan(seq, ["bass_swap"])
    r = critic.sections(seq[0])["rises"]
    k = 80 + tricks.REWIND_AFTER_BARS            # 8 bars after the drop at bar 80
    assert 80 in r
    for i in (1, 2, 3):                            # a rewind 8 bars after a drop in tracks 2, 3, 4
        t = seq[i]
        plan[i]["tricks"] = [{"name": "rewind", "bar": k, "at": t["downbeats"][k], "beats": 2.0,
                              "land": t["downbeats"][k] + t["bar_seconds"] / 2}]
    ctx = _ctx(seq, plan)
    notes = moves.check(ctx)
    kept = [i for i, e in enumerate(plan) if any(a["name"] == "rewind" for a in e.get("tricks") or [])]
    assert kept == [1, 3], (kept, notes)            # track 3 (energy 0.5) has not earned it
    assert any(n.startswith("REWIND_UNEARNED") for n in notes)
    assert tricks.earned(seq[3], k - tricks.REWIND_AFTER_BARS, r, tricks.drop_strength(seq[1], 80))
    assert not tricks.earned(seq[2], k - tricks.REWIND_AFTER_BARS, r, tricks.drop_strength(seq[1], 80))
    # techno has no rewinds at all: the ceiling is 0
    seq = [_track(i + 1, "Techno", 132.0) for i in range(2)]
    plan = _plan(seq, ["bass_swap"])
    plan[1]["tricks"] = [{"name": "rewind", "bar": k, "at": seq[1]["downbeats"][k], "beats": 2.0}]
    moves.check(_ctx(seq, plan))
    assert not plan[1]["tricks"]


def test_placed_rewinds_are_earned():
    """place_tricks puts rewinds only after the set's biggest drop so far."""
    rewinds = 0
    for seed in range(12):
        seq = [_track(i + 1, "Drum and bass", 174.0, energy01=random.Random(seed * 100 + i).uniform(0.4, 1.0))
               for i in range(60)]
        plan = _plan(seq, ["bass_swap"])
        perform.place({"x": 1}, seq, plan, seed, {}, {}, _phase())
        peak = -1.0
        for t, e in zip(seq, plan):
            rises = critic.sections(t)["rises"]
            for a in e.get("tricks") or []:
                if a["name"] == "rewind":
                    rewinds += 1
                    assert tricks.earned(t, a["bar"] - tricks.REWIND_AFTER_BARS, rises, peak)
            k0, k1 = rulebook.bar_index(t, e["play_from"]), rulebook.bar_index(t, e["mix_out"])
            peak = max([peak] + [tricks.drop_strength(t, r) for r in rises if k0 <= r <= k1])
    assert rewinds >= 1


# ── loop halving (tricks.py) ────────────────────────────────────────────
def _transition_rolls(playlist, bpm, energy, seeds):
    rolls = []
    for seed in seeds:
        seq = [_track(i + 1, playlist, bpm) for i in range(12)]
        for t in seq:
            t.pop("bar_energy")             # tricks' own test sets: no sections, every drop open
        plan = _plan(seq, ["cut", "bass_swap"])
        tricks.add_tricks({"phases": [{"name": "p", "minutes": 600, "energy": energy}]}, seq, plan, random.Random(seed),
                          {}, {}, phase_at=lambda ev, s: {"name": "peak", "energy": energy})
        rolls += [k for e in plan if e["transition"] for k in e["transition"].get("tricks") or [] if k["name"] == "loop_roll"]
    return rolls


def test_loop_roll_ladder_exact():
    rolls = _transition_rolls("Techno", 132.0, 0.9, range(40))
    assert rolls
    for k in rolls:
        sizes, stage = k["sizes"], k["beats"] / len(k["sizes"])
        assert sizes == [1, 0.5, 0.25, 0.125]
        assert all(abs(stage / s - round(stage / s)) < 1e-9 for s in sizes)      # whole repeats: lengths exact
        assert k["at_beat"] + k["beats"] == k["drop_beat"]
    hard = _transition_rolls("Hard techno", 150.0, 0.9, range(40))
    assert any(k["sizes"][-1] == 0.0625 for k in hard if k["beats"] == 4)
    assert all(k["sizes"] == [1, 0.5, 0.25, 0.125] for k in hard if k["beats"] > 4)


def test_no_roll_on_a_tracks_own_build():
    build = [(0, 32, 0.5), (32, 60, 1.0), (60, 61, 0.35), (61, 62, 0.45), (62, 63, 0.55), (63, 64, 0.7),
             (64, 96, 1.0), (96, 112, 0.5)]
    t = _track(1, "Hard techno", 150.0, layout=build)
    assert tricks.own_build(t, 64) and not tricks.own_build(_track(2, "Hard techno", 150.0), 80)
    slots = tricks._slots(t, "loop_roll", 16, 100)
    assert all(k + 2 != 64 for k, _ in slots)


# ── restraint and rates per genre ───────────────────────────────────────
def test_restraint_deep_house_dinner():
    for seed in range(10):
        seq, plan = _set("Future deep and other house", 122.0, 16, ["blend", "bass_swap"])
        counts = moves.plan_moves(_ctx(seq, plan, seed=seed, energy=0.3, name="dinner"))
        assert set(counts) <= {"cues"}
        assert not any(e.get("jumps") for e in plan)
        assert all(e.get("cues") for e in plan)


def test_plan_stats_rates_per_genre():
    """Rates against the allowed pro sets (dj-perform-setstats.md): double drops 14% of
    hardcore transitions and 5% of techno ones, quick back-and-forth cuts 24% of hardcore
    transitions and none in techno. On sets with the measured technique shares."""
    agg = {}
    for style, playlist, bpm, mix in (("hardcore", "Hardcore Gabber", 170.0, HARDCORE_MIX),
                                      ("techno", "Techno", 132.0, TECHNO_MIX),
                                      ("house", "House music", 124.0, TECHNO_MIX)):
        tot = {"transitions": 0, "double_drop": 0, "quick_cut": 0, "seconds": 0.0, "extend": 0, "skip": 0}
        for seed in range(10):
            seq, plan = _set(playlist, bpm, 40, _shuffled(mix, seed))
            perform.place({"x": 1}, seq, plan, seed, {}, {}, _phase())
            st = moves.plan_stats(plan, seq)[style]
            for k in tot:
                tot[k] += st[k]
            ctx = perform.Context({}, seq, plan, seed, {}, {}, None)
            times = sorted(moves.set_at(ctx, i, j["at"]) for i, e in enumerate(plan) for j in e.get("jumps") or []
                           if j["kind"] in ("extend", "skip"))
            assert all(sum(1 for u in times if t - 3600 < u <= t) <= moves.JUMPS_PER_HOUR for t in times)
        agg[style] = {k: round(tot[k] / max(1, tot["transitions"]), 3) for k in ("double_drop", "quick_cut")}
        agg[style]["jumps_per_hour"] = round((tot["extend"] + tot["skip"]) / (tot["seconds"] / 3600), 2)
    print(agg)
    assert 0.09 <= agg["hardcore"]["double_drop"] <= 0.22         # measured 3 of 21 (14%)
    assert 0.16 <= agg["hardcore"]["quick_cut"] <= 0.32           # measured 5 of 21 (24%)
    assert 0.025 <= agg["techno"]["double_drop"] <= 0.1 and agg["techno"]["quick_cut"] == 0   # measured 1 of 19 (5%)
    assert agg["house"]["double_drop"] == 0 and agg["house"]["quick_cut"] == 0


def test_place_runs_the_moves_and_checks_clean():
    seq, plan = _set("Hardcore Gabber", 170.0, 30, _shuffled(HARDCORE_MIX, 1))
    out = perform.place({"x": 1}, seq, plan, 5, {}, {}, _phase())
    assert out["counts"]["moves"]["cues"] > 0
    assert not [n for n in out["notes"] if n.split(":")[0] in ("JUMP_OFF_GRID", "JUMP_INTO_MIX", "JUMP_OFF_PHRASE",
                                                               "JUMP_OVER_ITEM", "DOUBLE_DROP_OFF", "DOUBLE_DROP_BASS")]
    # the same seed plans the same moves
    seq2, plan2 = _set("Hardcore Gabber", 170.0, 30, _shuffled(HARDCORE_MIX, 1))
    perform.place({"x": 1}, seq2, plan2, 5, {}, {}, _phase())
    assert plan == plan2


def test_hook_key_reads_camelot_not_the_key_name():
    """The stems pass writes key "G major" and camelot "9B": the vocal tricks' key gate reads the camelot."""
    track = {"camelot": "3A"}
    assert tricks._key_of({"key": "G major", "camelot": "9B"}, track) == "9B"
    assert rulebook.key_class(tricks._key_of({"key": "G major", "camelot": "9B"}, track), "9B") == "ok"
    assert tricks._key_of({"key": "8A"}, track) == "8A"
    assert tricks._key_of({"key": "G major"}, track) == "3A"
    assert tricks._key_of(None, track) == "3A"


def test_pop_party_scratches_0_to_2_an_hour():
    """Research 6 table: pop / party sets get 0-2 scratches an hour, short and simple."""
    from tests.test_dj_scratch import _place as s_place, _plan as s_plan, _seq as s_seq
    total, hours = 0, 0.0
    for seed in range(30):
        seq = s_seq(30, "Pop Hits", bpm=124.0, energy=0.8)
        plan = s_plan(seq, spacing=150.0, play_from=20.0, mix_out=170.0)
        s_place(seq, plan, 0.85, seed=seed, in_track=False)
        at = []
        for p in plan[:-1]:
            tr = p["transition"] or {}
            mix = p["set_time"] + p["mix_out"] - p["play_from"]
            n = sum(1 for t in tr.get("tricks") or [] if tricks.family(t["name"]) == "scratch")
            n += 1 if tr.get("technique") == "scratch_in" and (tr.get("fx") or {}).get("scratch_beats") else 0
            at += [mix] * n
        for t in at:
            assert sum(1 for x in at if t - 3600.0 < x <= t) <= tricks.SCRATCH_PER_HOUR_MAX["pop"], (seed, at)
        total += len(at)
        hours += plan[-1]["set_time"] / 3600.0
    print(f"pop scratches {total} in {hours:.1f} h ({total / hours:.2f} an hour)")
    assert 0 < total / hours <= 2.0


def test_juggle_and_backspin_spaced_on_the_ledger():
    """A beat juggle never lands within JUGGLE_MIN_S of a juggle already on the perform
    ledger (a cue juggle from moves.py), and backspins keep BACKSPIN_MIN_S in set time."""
    from tests.test_dj_scratch import _event, _plan as s_plan, _seq as s_seq, _track as s_track
    from scripts.dj import planner
    found = 0
    for seed in range(20):
        seq = [s_track(i + 1) for i in range(16)]
        bar = seq[0]["bar_seconds"]
        free = s_plan(seq, spacing=100 * bar, play_from=4 * bar, mix_out=104 * bar)
        tricks.place_tricks(_event(0.85), seq, free, random.Random(f"tricks-{seed}"), {}, {}, phase_at=planner.phase_at)
        js = [p["set_time"] + a["at"] - p["play_from"] for p in free for a in p.get("tricks") or [] if a["name"] == "juggle"]
        assert all(b - a >= tricks.JUGGLE_MIN_S for a, b in zip(js, js[1:])), js
        found += len(js)
        # the same set with a cue juggle on the ledger at each of those moments: none placed near them
        led = perform.Ledger()
        for t in js:
            led.add(t, t + 2 * bar, "t0", "juggle", "jump", big=True)
        held = s_plan(seq, spacing=100 * bar, play_from=4 * bar, mix_out=104 * bar)
        tricks.place_tricks(_event(0.85), seq, held, random.Random(f"tricks-{seed}"), {}, {}, phase_at=planner.phase_at,
                            busy=led.busy_for_tricks)
        js2 = [p["set_time"] + a["at"] - p["play_from"] for p in held for a in p.get("tricks") or [] if a["name"] == "juggle"]
        assert all(abs(a - b) >= tricks.JUGGLE_MIN_S for a in js2 for b in js), (js, js2)
    assert found, "no juggle placed to test the spacing with"
    for seed in range(30):
        seq = s_seq(16, "Hiphop RnB Rap", energy=0.8)
        plan = s_plan(seq)
        tricks.place_tricks(_event(0.85), seq, plan, random.Random(f"tricks-{seed}"), {}, {}, phase_at=planner.phase_at,
                            in_track=False)
        bs = [p["set_time"] + p["mix_out"] - p["play_from"] for p in plan[:-1]
              for t in (p["transition"] or {}).get("tricks", []) if t["name"] == "backspin_in"]
        assert all(b - a >= tricks.BACKSPIN_MIN_S for a, b in zip(bs, bs[1:])), bs
