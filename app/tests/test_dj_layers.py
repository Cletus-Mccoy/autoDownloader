"""The layering planner (layers.py, builder B4): when a third or fourth deck fits, what goes on
it, the critic's layer rules, and plan statistics per genre measured against the research
(dj-perform-research.md 6.1/6.3) and the measured pro sets (dj-perform-setstats.md)."""

import copy
import json
import math

import pytest

from scripts.dj import critic, keys, layers, perform, planner, rulebook, tricks

KEYS = ("8A", "9A", "8A", "7A", "8B", "8A", "9A", "8A")


def _track(tid, playlist, bpm, n=160, intro=8, breakdown=(72, 88), intro_level=0.45, key="8A"):
    """A club track: an intro at `intro_level` (drums, no drop), a drop on `intro`, a breakdown, a second drop."""
    bar = 240.0 / bpm
    e = [intro_level] * intro + [1.0] * (n - intro)
    if breakdown:
        a, b = breakdown
        e[a:b] = [0.25] * (b - a)
    return {"track_id": tid, "title": f"T{tid}", "artist": f"A{tid}", "playlist": playlist, "bpm": bpm,
            "bar_seconds": bar, "bar_energy": e, "downbeats": [k * bar for k in range(n)], "mix_in": 0.0,
            "camelot": key, "energy01": 0.8, "intro_end": intro * bar, "grid_confidence": 0.95}


def _build(seq, technique="bass_swap", bars=16, play_bars=144, extra=None):
    tracks, clock = [], 0.0
    for i, t in enumerate(seq):
        tr = None
        if i + 1 < len(seq):
            tr = {"technique": technique, "bars": bars, "tempo": t["bpm"], "key_ok": True}
            tr.update((extra or {}).get(i, {}))
        play_from, mix_out = 0.0, play_bars * t["bar_seconds"]
        tracks.append({"track_id": t["track_id"], "title": t["title"], "playlist": t["playlist"], "bpm": t["bpm"],
                       "camelot": t["camelot"], "set_time": round(clock, 1), "play_from": play_from,
                       "mix_out": round(mix_out, 3), "transition": tr, "reasons": []})
        clock += mix_out - play_from
    return tracks


def _event(tracks, phases):
    """phases: [(name, share, energy)] over the set's length."""
    total = tracks[-1]["set_time"] + tracks[-1]["mix_out"] - tracks[-1]["play_from"]
    return {"phases": [{"name": n, "minutes": share * total / 60 + (1 if k == len(phases) - 1 else 0), "energy": en}
                       for k, (n, share, en) in enumerate(phases)]}


def _ctx(seq, tracks, event, hooks=None, vocals=None, seed=1):
    return perform.Context(event, seq, tracks, seed, hooks or {}, vocals or {}, planner.phase_at)


def _plan(seq, tracks, event, hooks=None, vocals=None, seed=1):
    ctx = _ctx(seq, tracks, event, hooks, vocals, seed)
    counts = layers.plan_layers(ctx)
    notes = layers.check(ctx)
    return ctx, counts, notes


def _all(ctx):
    return layers._all_layers(ctx)


PEAK = [("peak", 1.0, 0.85)]
ARC = [("warm-up", 0.25, 0.35), ("build", 0.25, 0.55), ("peak", 0.35, 0.82), ("cool-down", 0.15, 0.5)]
DINNER = [("easy", 0.3, 0.25), ("main", 0.5, 0.32), ("close", 0.2, 0.25)]


def _techno(n=40, playlist="Techno", bpm=130.0, **kw):
    return [_track(i + 1, playlist, bpm + (i % 3) * 0.5, key=KEYS[i % len(KEYS)], **kw) for i in range(n)]


def _hooks_for(seq, keys=None, bpm=None, every=1):
    hooks = {}
    for k, t in enumerate(seq):
        if k % every:
            continue
        key = (keys or {}).get(t["track_id"], t["camelot"])
        hooks[t["track_id"]] = [{"track_id": t["track_id"], "start": 60.0, "end": 60.0 + 8 * t["bar_seconds"],
                                 "bpm": bpm or t["bpm"], "key": "G major", "camelot": key,
                                 "file": f"hooks/{t['track_id']}.opus"}]
    return hooks


def _vocals_none(seq):
    return {t["track_id"]: [] for t in seq}       # known instrumental (the stems pass found no vocal)


def _hardcore(n=60):
    seq = []
    for i in range(n):
        t = _track(i + 1, "Hardcore Gabber", 165.0, n=48, intro=4, breakdown=(20, 28), intro_level=0.2,
                   key=KEYS[i % len(KEYS)])
        seq.append(t)
    return seq


def _hardcore_set(seed=1, n=60):
    seq = _hardcore(n)
    extra = {}
    for i in range(n - 1):
        if i % 7 == 3:
            extra[i] = {"technique": "bass_swap", "bars": 16, "shape": "double_drop", "drop_beat": 32}
    tracks = _build(seq, technique="cut", bars=1, play_bars=44, extra=extra)
    for i, tr in extra.items():
        tracks[i]["transition"].update(tr)
    hooks = _hooks_for(seq, every=2)
    return seq, tracks, _event(tracks, PEAK), hooks, _vocals_none(seq)


def _rate(ctx, family=None, after=layers.FIRST_USE):
    """Layers an hour over the part of the set after `after` (the first-use share)."""
    items = _all(ctx)
    first = ctx.tracks[0]["set_time"]
    last = ctx.tracks[-1]
    total = last["set_time"] + last["mix_out"] - last["play_from"] - first
    t0 = first + after * total
    found = [x for x in items if x[0] >= t0 and (family is None or layers._family(x[2]) == family)]
    return len(found) / ((total - after * total) / 3600.0)


# ── the tables carry their marks ──
def test_layers_rates_marked_and_ranges_sane():
    for style, fams in layers.RATES.items():
        assert set(fams) == {"accent", "moment", "four"}, style
        for fam, (lo, hi, mark) in fams.items():
            assert 0 <= lo <= hi and mark[:1] in ("S", "M", "E"), (style, fam, mark)
        assert style in layers.MOMENTS or fams["moment"][1] == 0
    assert layers.RATES["techno"]["accent"][2].startswith("M")          # setstats replaced the estimate
    for role, deck in layers.DECK_OF.items():
        assert deck == ("D" if role in ("acapella", "mashup", "bed", "noise") else "C")


# ── restraint: a deep house dinner gets nothing, a calm set nothing ──
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_layers_restraint(seed):
    seq = [_track(i + 1, "Deep House", 122.0, key=KEYS[i % 8]) for i in range(24)]
    tracks = _build(seq, technique="blend", bars=32)
    ctx, counts, notes = _plan(seq, tracks, _event(tracks, DINNER), _hooks_for(seq), _vocals_none(seq), seed)
    assert counts == {} and not _all(ctx) and notes == []
    # house at a dinner (calm event): the same, whatever the playlist says
    seq = [_track(i + 1, "House", 122.0, key=KEYS[i % 8]) for i in range(24)]
    tracks = _build(seq, technique="blend", bars=32)
    ctx, counts, _ = _plan(seq, tracks, _event(tracks, DINNER), _hooks_for(seq), _vocals_none(seq), seed)
    assert not _all(ctx)
    # techno in a calm lounge set (no peak anywhere): nothing either
    seq = _techno(24)
    tracks = _build(seq)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, [("main", 1.0, 0.3)]), seed=seed)
    assert not _all(ctx)


def test_layers_house_party_light():
    """House party: at most the research's 0-2 moments an hour, no accents, no 4-deck."""
    seq = [_track(i + 1, "House", 124.0, key=KEYS[i % 8]) for i in range(40)]
    tracks = _build(seq, technique="blend", bars=32)
    ctx, counts, notes = _plan(seq, tracks, _event(tracks, [("main", 1.0, 0.6)]), _hooks_for(seq),
                               _vocals_none(seq), 4)
    assert notes == []
    assert _rate(ctx) <= layers.RATES["house"]["moment"][1] + 0.01
    assert not any(layers._family(x[2]) in ("accent", "four") for x in _all(ctx))


# ── techno peak: DJ Rush's accents at the measured rate, 3-deck moments in 6.1's range ──
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_layers_techno_three_deck(seed):
    seq = _techno(48)
    tracks = _build(seq)
    ctx, counts, notes = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=5), _vocals_none(seq), seed)
    assert notes == [], notes
    lo, hi, _ = layers.RATES["techno"]["accent"]
    accents = _rate(ctx, "accent", after=0.0)
    # DJ Rush at Awakenings: 13.6 +- 5.5/h overall, 9/h at the peak (setstats); the ceiling holds
    assert 0.75 * lo * layers.ACCENT_SCALE["peak"] <= accents <= hi, accents
    m_lo, m_hi, _ = layers.RATES["techno"]["moment"]
    moments = _rate(ctx, "moment") + _rate(ctx, "four")
    assert m_lo * 0.75 <= moments <= m_hi, moments
    items = _all(ctx)
    roles = {x[2]["role"] for x in items}
    assert {"tool"} <= roles and roles & {"carpet", "perc"}
    bars = sorted(x[2]["bars"] for x in items if layers._family(x[2]) == "accent")
    assert 4 <= bars[len(bars) // 2] <= 8                     # median 6 measured (a lower bound)
    for t0, t1, layer, i, where, _ in items:
        if layers._family(layer) == "accent":
            assert not layers.owns_low(layer)
            if layer["role"] == "tool":
                assert layer["eq"]["low"] > layers.KILL     # the tint, under the host's kick


def test_layers_techno_arc_build_has_accents_peak_has_moments():
    seq = _techno(60)
    tracks = _build(seq)
    ctx, _, notes = _plan(seq, tracks, _event(tracks, ARC), seed=2)
    assert notes == []
    items = _all(ctx)
    first = [x for x in items if x[0] < 0.25 * tracks[-1]["set_time"]]
    assert all(layers._family(x[2]) == "accent" for x in first)       # nothing but DJ Rush's tools early (M)
    assert any(layers._family(x[2]) != "accent" for x in items)


def test_layers_hard_techno_one_kick_only():
    seq = _techno(40, playlist="Hard Techno Industrial", bpm=150.0)
    tracks = _build(seq, technique="bass_swap", bars=8)
    ctx, _, notes = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), 3)
    assert notes == []
    items = _all(ctx)
    assert items
    for x in items:
        if x[2]["role"] != "rapid":
            assert x[2]["eq"]["low"] == layers.KILL or x[2]["hp"] >= layers.LOW_HP_CUT


# ── hardcore: short, rapid, double drops; never minutes of two maximal tracks ──
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_layers_hardcore_short(seed):
    seq, tracks, event, hooks, vocals = _hardcore_set(seed)
    ctx, counts, notes = _plan(seq, tracks, event, hooks, vocals, seed)
    assert notes == [], notes
    items = _all(ctx)
    assert items
    lo, hi, _ = layers.RATES["hardcore"]["moment"]
    rate = _rate(ctx)
    assert lo * 0.75 <= rate <= hi, rate
    bar = seq[0]["bar_seconds"]
    for t0, t1, layer, *_ in items:
        assert layer["role"] in ("rapid", "acapella", "double_drop")
        assert (t1 - t0) / bar <= layers.LENGTH[layer["role"]][1] + 0.01
        if layer["role"] == "rapid":
            assert layer["host_beatless"] and (t1 - t0) / bar <= 8
        assert layers._family(layer) != "accent"


def test_layers_double_drop_lands_on_the_drop():
    seq, tracks, event, hooks, vocals = _hardcore_set(5)
    for i in range(len(tracks) - 1):
        tr = tracks[i]["transition"]
        if tr.get("shape") == "double_drop":
            tr["layers"] = []
    found = []
    for seed in range(1, 12):
        s2, t2, e2, h2, v2 = _hardcore_set(seed)
        ctx, _, notes = _plan(s2, t2, e2, h2, v2, seed)
        found += [(x, t2) for x in _all(ctx) if x[2]["role"] == "double_drop"]
    assert found
    for (t0, t1, layer, i, where, _), t2 in found:
        tr = t2[i]["transition"]
        assert where == "transition" and layer["drop_beat"] == tr["drop_beat"]
        assert layer["at_beat"] < tr["drop_beat"] < layer["until_beat"]
        assert layer["eq"]["low"] == layers.KILL                       # both drums, one bass
        assert 8 <= (layer["until_beat"] - layer["drop_beat"]) / 4 <= 16


# ── vocals: key after the shift, one vocal owner ──
def test_layers_acapella_key():
    seq = [_track(i + 1, "House", 124.0, key="8A") for i in range(40)]
    tracks = _build(seq, technique="blend", bars=32)
    keys = {t["track_id"]: ("3A" if t["track_id"] % 2 else "9A") for t in seq}     # 3A needs 1 st, 9A none
    ctx, _, notes = _plan(seq, tracks, _event(tracks, [("peak", 1.0, 0.8)]), _hooks_for(seq, keys),
                          _vocals_none(seq), 2)
    assert notes == []
    vocal = [x[2] for x in _all(ctx) if x[2]["role"] in layers.VOCAL_ROLES]
    assert vocal
    for layer in vocal:
        lk = layers.camelot_after(layer["source"]["camelot"], layer["key_shift"])
        assert layers.key_fits(lk, "8A") and abs(layer["key_shift"]) <= 1
        assert layer["deck"] == "D" and layer["hp"] >= 120
        assert layer["kind"] == "hook" and layer["source"]["file"].startswith("hooks/")
        assert (layer["until"] - layer["at"]) / seq[0]["bar_seconds"] <= 16.01
    # a hook that only fits with 2 semitones is refused in house (1 st on a known hook)
    keys = {t["track_id"]: "10A" for t in seq}   # 10A -> 8A: -2 st (or +2), never at most 1
    assert layers.shift_for("10A", "8A", 1) is None and layers.shift_for("10A", "8A", 2) is not None
    tracks = _build(seq, technique="blend", bars=32)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, [("peak", 1.0, 0.8)]), _hooks_for(seq, keys), _vocals_none(seq), 2)
    assert not [x for x in _all(ctx) if x[2]["role"] in layers.VOCAL_ROLES]


def test_layers_one_bass_one_vocal():
    """Every placed plan: never two low owners at once, never two vocals, never a vocal over a singing host."""
    plans = []
    for seed in (1, 2, 3):
        seq = _techno(48)
        tracks = _build(seq)
        plans.append(_plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), seed)[0])
        seq, tracks, event, hooks, vocals = _hardcore_set(seed)
        plans.append(_plan(seq, tracks, event, hooks, vocals, seed)[0])
    for ctx in plans:
        items = _all(ctx)
        for k, a in enumerate(items):
            assert not layers.owns_low(a[2]) or a[2].get("host_beatless")
            for b in items[k + 1:]:
                if b[0] < a[1] and a[0] < b[1]:
                    assert not (a[2]["role"] in layers.VOCAL_ROLES and b[2]["role"] in layers.VOCAL_ROLES)
                    assert not (layers.owns_low(a[2]) and layers.owns_low(b[2]))


def test_critic_removes_mud_vocal_clash_overuse_and_drop():
    seq = _techno(30)
    tracks = _build(seq)
    ctx = _ctx(seq, tracks, _event(tracks, PEAK))
    bar = seq[10]["bar_seconds"]
    base = layers._layer("tool", seq[9], 30.0, 8, 2, "test")
    e = tracks[10]
    # mud: a tool with its low on at 0 dB under the host
    mud = dict(base, id="X1", eq={"low": 0.0, "mid": 0.0, "high": 0.0}, hp=70, gain_db=-3.0,
               at=24 * bar, until=32 * bar, family="moment")
    # over the drop: a carpet-like vocal sounding over the second drop (bar 88)
    hooks = _hooks_for(seq)
    voc = layers._layer("acapella", seq[11], 0.0, 8, None, "test", hook=hooks[12][0])
    voc.update(id="X2", at=84 * bar, until=92 * bar, family="moment")
    e["layers"] = [mud, voc]
    # vocal clash: a vocal over a host that sings
    e2 = tracks[12]
    voc2 = dict(voc, id="X3", at=40 * bar, until=48 * bar, source=dict(voc["source"], camelot=seq[12]["camelot"]))
    e2["layers"] = [voc2]
    ctx.vocals = {seq[12]["track_id"]: [(40 * bar, 44 * bar)]}
    notes = layers.check(ctx)
    rules = {n.split(":")[0] for n in notes}
    assert {"LAYER_MUD", "LAYER_ON_DROP", "LAYER_VOCAL_CLASH"} <= rules, notes
    assert e["layers"] == [] and e2["layers"] == []
    # overuse: accents every track over a 30-track hour, past the ceiling of 14
    seq = _techno(30)
    tracks = _build(seq)
    ctx = _ctx(seq, tracks, _event(tracks, PEAK))
    for i in range(30):
        b = seq[i]["bar_seconds"]
        tracks[i]["layers"] = [dict(layers._layer("tool", seq[(i + 1) % 30], 30.0, 4, 1, "t", gain=-4.0,
                                                   eq={"low": -9.0, "mid": -3.0, "high": 0.0}, hp=70),
                                    id=f"A{i}", at=24 * b, until=28 * b, family="accent"),
                               dict(layers._layer("tool", seq[(i + 2) % 30], 30.0, 4, 1, "t", gain=-4.0,
                                                   eq={"low": -9.0, "mid": -3.0, "high": 0.0}, hp=70),
                                    id=f"B{i}", at=48 * b, until=52 * b, family="accent")]
    notes = layers.check(ctx)
    assert any(n.startswith("LAYER_OVERUSE") for n in notes)
    left = sorted(t["set_time"] + a["at"] for t in tracks for a in t.get("layers") or [])
    assert left and all(sum(1 for b in left if a - 3600 < b <= a) <= layers.RATES["techno"]["accent"][1] for a in left)


def test_layers_level_hp():
    for seed in (1, 2):
        seq = _techno(48)
        tracks = _build(seq)
        ctx, _, notes = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), seed)
        assert notes == []
        items = _all(ctx)
        for k, (t0, t1, layer, i, where, _) in enumerate(items):
            role = layer["role"]
            assert layer["hp"] >= layers.HP_MIN[role] or (role == "tool" and layer["hp"] == layers.TINT["hp"])
            with_ = [o[2] for o in items if o[2] is not layer and o[0] < t1 and o[1] > t0]
            assert layers.master_rise_db([layer] + with_) <= layers.MASTER_RISE_DB + 0.05
            decks = (2 if where == "transition" else 1) + 1 + len(with_)
            lo, hi = layers.level_range(role, decks)
            assert lo - 0.05 <= layer["gain_db"] <= hi + 0.05
            # entry low-off / highs first, exit by extraction: the fader ends at 0 on the last beat
            auto = layer["auto"]
            assert auto[0][0] == 0 and auto[-1][1] == "fader" and auto[-1][2] == 0.0
            assert auto[-1][0] == pytest.approx(4 * layer["bars"])
            if layer["kind"] == "hook":       # keys.acapella_layer: a 1/16 gate on the ones
                assert auto[1][0] == pytest.approx(keys.ACAPELLA_GATE_BEATS) and layer["hp"] == keys.ACAPELLA_HP_HZ
                continue
            kills = [p for p in auto if p[1] == "high" and p[2] == layers.KILL]
            mids = [p for p in auto if p[1] == "mid" and p[2] == layers.KILL and p[0] > 0]
            assert kills and mids and kills[-1][0] <= mids[-1][0]


def test_layers_deck_roles():
    seq, tracks, event, hooks, vocals = _hardcore_set(2)
    ctx, _, _ = _plan(seq, tracks, event, hooks, vocals, 2)
    items = _all(ctx)
    seq2 = _techno(48)
    t2 = _build(seq2)
    ctx2, _, _ = _plan(seq2, t2, _event(t2, PEAK), _hooks_for(seq2, every=3), _vocals_none(seq2), 1)
    for x in items + _all(ctx2):
        layer = x[2]
        assert layer["deck"] == layers.DECK_OF[layer["role"]]
        assert layer["deck"] in ("C", "D")
        assert set(layer) >= {"id", "deck", "kind", "role", "source", "loop", "gain_db", "eq", "hp", "auto",
                              "key_shift", "why"}
        assert ("at" in layer and "until" in layer) != ("at_beat" in layer and "until_beat" in layer)
        assert layer["kind"] in ("track", "loop", "hook")
        if layer["loop"]:
            assert layer["loop"]["bars"] in (1, 2, 4, 8)
        json.dumps(layer)                                   # the engine gets plain JSON


def test_layers_booking():
    for seed in (1, 2, 3):
        seq = _techno(48)
        tracks = _build(seq)
        ctx, _, _ = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), seed)
        by_deck = {}
        for t0, t1, layer, *_ in _all(ctx):
            by_deck.setdefault(layer["deck"], []).append((t0, t1))
        for spans in by_deck.values():
            spans.sort()
            for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
                assert b0 - a1 >= layers.DECK_GAP_S - 0.01


def test_layers_tempo_gap():
    seq = _techno(30)
    for k, t in enumerate(seq):                  # every other track far off tempo: no loop from it
        if k % 2:
            t["bpm"] = 145.0
            t["bar_seconds"] = 240 / 145.0
            t["downbeats"] = [j * t["bar_seconds"] for j in range(160)]
    tracks = _build(seq)
    ctx, _, notes = _plan(seq, tracks, _event(tracks, PEAK), seed=1)
    assert notes == []
    for t0, t1, layer, i, *_ in _all(ctx):
        gap = layers.tempo_gap(layer["source"]["bpm"], seq[i]["bpm"])
        assert gap <= rulebook.MAX_GAP
    assert layers.tempo_gap(87.0, 174.0) == 0.0          # half time counts as matched
    hooks = _hooks_for(seq, bpm=150.0)
    seq = [_track(i + 1, "House", 124.0) for i in range(30)]
    tracks = _build(seq, technique="blend", bars=32)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, [("peak", 1.0, 0.8)]), _hooks_for(seq, bpm=140.0),
                      _vocals_none(seq), 1)
    assert not [x for x in _all(ctx) if x[2]["kind"] == "hook"]     # 13% off: no hook


def test_layers_first_use():
    seq = _techno(48)
    tracks = _build(seq)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), 1)
    total = tracks[-1]["set_time"] + tracks[-1]["mix_out"]
    for t0, t1, layer, *_ in _all(ctx):
        # HOOK(B2): a hot start (taste.starts_hot) has its own, earlier first use
        if layers._family(layer) != "accent":
            assert t0 / total >= layers.first_use(ctx.event)
        if layer["role"] in layers.SHOWPIECE_ROLES or layers._family(layer) == "four":
            assert t0 / total >= layers.first_use(ctx.event, True)


def test_layers_inside_host():
    for maker in ("techno", "hardcore"):
        for seed in (1, 2, 3):
            if maker == "techno":
                seq = _techno(48)
                tracks = _build(seq)
                ctx, _, _ = _plan(seq, tracks, _event(tracks, PEAK), _hooks_for(seq, every=3), _vocals_none(seq), seed)
            else:
                seq, tracks, event, hooks, vocals = _hardcore_set(seed)
                ctx, _, _ = _plan(seq, tracks, event, hooks, vocals, seed)
            for t0, t1, layer, i, where, _ in _all(ctx):
                e, s = tracks[i], seq[i]
                bar = s["bar_seconds"]
                if where == "track":
                    assert e["play_from"] <= layer["at"] < layer["until"] <= e["mix_out"] + 0.01
                    if layer.get("belongs") != "transition":
                        assert layer["at"] >= e["play_from"] + tricks.EDGE_BARS * bar - 0.01
                        assert layer["until"] <= e["mix_out"] - tricks.TAIL_BARS * bar + 0.01
                    k0 = rulebook.bar_index(s, layer["at"])
                    step = layers.ACCENT_STEP if layers._family(layer) == "accent" else 8
                    assert (k0 - layers._anchor(s)) % step == 0 or layer.get("belongs") == "transition"
                else:
                    n = 4 * e["transition"]["bars"]
                    assert layer["until_beat"] > layer["at_beat"] >= 0
                    if layer["until_beat"] > n:          # rehosted onto the incoming: ends inside its life
                        nxt = tracks[i + 1]
                        end = nxt["play_from"] + layer["until_beat"] * seq[i + 1]["bar_seconds"] / 4
                        assert end <= nxt["mix_out"] - tricks.TAIL_BARS * seq[i + 1]["bar_seconds"] + 1e-6


def test_grid_gate():
    seq = _techno(30)
    for t in seq:
        t["grid_confidence"] = 0.4
    tracks = _build(seq)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, PEAK), seed=1)
    assert not _all(ctx)
    seq = _techno(30)
    for t in seq:
        t["grid_off_spans"] = [[0.0, 1e6]]
    tracks = _build(seq)
    ctx, _, _ = _plan(seq, tracks, _event(tracks, PEAK), seed=1)
    assert not _all(ctx)


def test_perform_place_writes_layers_and_tricks_skip_the_vocal_band():
    seq = [_track(i + 1, "House", 124.0, key="8A") for i in range(30)]
    tracks = _build(seq, technique="blend", bars=32)
    event = _event(tracks, [("peak", 1.0, 0.8)])
    out = perform.place(event, seq, tracks, 3, _hooks_for(seq), _vocals_none(seq), planner.phase_at)
    assert out["counts"]["layers"].get("layers", 0) >= 1
    assert not [n for n in out["notes"] if n.startswith("LAYER_")]
    vocal = [(x[0], x[1]) for x in layers._all_layers(_ctx(seq, tracks, event)) if x[2]["role"] in layers.VOCAL_ROLES]
    for i, t in enumerate(tracks):
        for a in t.get("tricks") or []:
            if a["name"] in ("vocal_chop", "word_cut"):
                at = t["set_time"] + a["at"] - t["play_from"]
                assert not any(v0 < at + 4 < v1 for v0, v1 in vocal)
    # the same seed gives the same layers
    tracks2 = _build(seq, technique="blend", bars=32)
    perform.place(event, seq, tracks2, 3, _hooks_for(seq), _vocals_none(seq), planner.phase_at)
    assert [t.get("layers") for t in tracks] == [t.get("layers") for t in tracks2]


# ── measures: plan statistics per genre (printed with -s) ──
GENRES = {
    "deep house dinner": (lambda: [_track(i + 1, "Deep House", 122.0, key=KEYS[i % 8]) for i in range(24)],
                          "blend", 32, DINNER),
    "house party": (lambda: [_track(i + 1, "House", 124.0, key=KEYS[i % 8]) for i in range(30)], "blend", 32,
                    [("main", 1.0, 0.65)]),
    "tech house peak": (lambda: [_track(i + 1, "Tech House", 126.0, key=KEYS[i % 8]) for i in range(30)], "bass_swap",
                        16, PEAK),
    "techno peak": (lambda: _techno(40), "bass_swap", 16, PEAK),
    "techno arc": (lambda: _techno(40), "bass_swap", 16, ARC),
    "hard techno peak": (lambda: _techno(40, playlist="Hard Techno", bpm=150.0), "bass_swap", 8, PEAK),
}


def test_plan_stats_per_genre(capsys):
    rows = {}
    for name, (make, tech, bars, phases) in GENRES.items():
        agg = {"layers_h": [], "accents_h": [], "moments_h": [], "heard": [], "faults": {}, "roles": {}, "bars": []}
        for seed in range(1, 7):
            seq = make()
            tracks = _build(seq, technique=tech, bars=bars)
            event = _event(tracks, phases)
            ctx, _, notes = _plan(seq, tracks, event, _hooks_for(seq, every=3), _vocals_none(seq), seed)
            st = layers.plan_stats(tracks, seq, notes, event, planner.phase_at)
            for style, d in st.items():
                if style == "_set":
                    continue
                agg["layers_h"].append(d["per_hour"])
                agg["accents_h"].append(d["accents_per_hour"])
                agg["moments_h"].append(d["moments_per_hour"] + d["four_per_hour"])
                for r, c in d["roles"].items():
                    agg["roles"][r] = agg["roles"].get(r, 0) + c
            agg["heard"].append(st["_set"]["layer_heard_share"])
            for r, c in st["_set"]["faults"].items():
                agg["faults"][r] = agg["faults"].get(r, 0) + c
            agg["bars"] += [x[2]["bars"] for x in _all(ctx)]
        mean = lambda v: round(sum(v) / len(v), 2) if v else 0.0
        b = sorted(agg["bars"])
        rows[name] = {"layers_h": mean(agg["layers_h"]), "accents_h": mean(agg["accents_h"]),
                      "moments_h": mean(agg["moments_h"]), "heard": mean(agg["heard"]),
                      "bars_p50": b[len(b) // 2] if b else 0, "roles": agg["roles"], "faults": agg["faults"]}
    seq, tracks, event, hooks, vocals = _hardcore_set(1)
    agg = []
    for seed in range(1, 7):
        seq, tracks, event, hooks, vocals = _hardcore_set(seed)
        ctx, _, notes = _plan(seq, tracks, event, hooks, vocals, seed)
        agg.append(layers.plan_stats(tracks, seq, notes, event, planner.phase_at))
    rows["hardcore peak"] = {"layers_h": round(sum(a["hardcore"]["per_hour"] for a in agg) / 6, 2),
                             "heard": round(sum(a["_set"]["layer_heard_share"] for a in agg) / 6, 3),
                             "roles": {r: sum(a["hardcore"]["roles"].get(r, 0) for a in agg)
                                       for r in ("rapid", "acapella", "double_drop")},
                             "faults": {}}
    with capsys.disabled():
        print("\nLAYER PLAN STATS (6 seeds each)")
        for name, r in rows.items():
            print(f"  {name:18s} {json.dumps(r)}")
    assert rows["deep house dinner"]["layers_h"] == 0
    assert rows["house party"]["layers_h"] <= 2.0
    assert rows["techno peak"]["accents_h"] >= 4 and rows["techno peak"]["layers_h"] <= 20
    assert rows["techno peak"]["heard"] <= 0.25
    assert all(not r["faults"] for r in rows.values())


def test_moves_double_drop_gets_the_3_deck_build():
    """B5's moves.py re-places a bass swap as a double drop (shape, drop_beat); the layer step
    then builds a third record into it, and plan_stats counts both."""
    from tests import test_dj_moves as M
    dd = built = 0
    for seed in range(6):
        seq, plan = M._set("Hardcore Gabber", 170.0, 24, ["bass_swap"])
        out = perform.place({"x": 1}, seq, plan, seed, {}, {}, M._phase(0.9))
        assert not [n for n in out["notes"] if n.startswith("LAYER_")], out["notes"]
        st = layers.plan_stats(plan, seq, out["notes"])
        dd += st["hardcore"]["double_drops"]
        built += st["hardcore"]["double_drops_3_deck"]
        for i, e in enumerate(plan[:-1]):
            tr = e["transition"]
            for layer in tr.get("layers") or []:
                if layer["role"] == "double_drop":
                    assert tr.get("shape") == "double_drop" and layer["drop_beat"] == tr["drop_beat"]
                    assert layer["at_beat"] < tr["drop_beat"] < layer["until_beat"] and layer["eq"]["low"] == layers.KILL
    with capsys_off():
        print(f"\nmoves double drops {dd}, built on 3 decks {built} (6 hardcore sets)")
    assert dd >= 3 and built >= 1


def capsys_off():
    import contextlib
    return contextlib.nullcontext()


# ── the measured time profile (setstats 2/4): front-loaded tools, cleaner at the peak ──
def _profile_set(seed, n=24):
    seq = _techno(n)
    tracks = _build(seq)
    event = _event(tracks, [("warm-up", 0.2, 0.68), ("peak", 0.8, 0.85)])     # a hot start ("go loco")
    return seq, tracks, *_plan(seq, tracks, event, _hooks_for(seq, every=4), _vocals_none(seq), seed)


def test_layers_techno_profile_front_loaded_and_cleaner_at_the_peak():
    front, peak = [], []
    for seed in (1, 2, 3, 4, 5, 6):
        seq, tracks, ctx, _, notes = _profile_set(seed)
        assert notes == [], notes
        items = _all(ctx)
        end = tracks[-1]["set_time"] + tracks[-1]["mix_out"]
        front.append(sum(1 for x in items if x[0] < layers.FRONT_SECONDS) * 3600 / layers.FRONT_SECONDS)
        later = [x for x in items if x[0] >= layers.FRONT_SECONDS + 300]        # after the front's last records
        for a, b in zip(later, later[1:]):              # the peak stays clean: one layer at a time, spaced
            assert b[0] >= a[1] and b[0] - a[0] >= layers.PEAK_GAP_S - 0.01, (a[2]["id"], b[2]["id"])
        assert not any(x[2]["role"] in layers.VOCAL_ROLES for x in later)
        peak.append(len(later) * 3600 / (end - layers.FRONT_SECONDS - 300))
    f, p = sum(front) / len(front), sum(peak) / len(peak)
    want_front, _, want_peak = layers.PROFILE["techno"]
    assert f >= 0.6 * want_front, (f, front)           # DJ Rush: 24/h in the first 15 minutes
    assert p <= 1.35 * want_peak, (p, peak)            # ... 9/h at the peak
    assert f >= 1.6 * p, (f, p)


def test_layers_accent_entries_vary_and_breakdowns_end_on_the_drop():
    entries = set()
    for seed in (1, 2, 3, 4, 5, 6):
        seq, tracks, ctx, _, notes = _profile_set(seed)
        for t0, t1, layer, i, where, _ in _all(ctx):
            if layers._family(layer) != "accent":
                continue
            entries.add(layer["entry"])
            if layer["entry"] == "breakdown":          # percussion through the breakdown, out on the drop
                s = seq[i]
                assert rulebook.bar_index(s, layer["until"]) in critic.sections(s)["rises"]
                assert layer["role"] == "perc" and layer["eq"]["low"] == layers.KILL
    assert {"groove", "outgoing", "breakdown", "incoming"} <= entries, entries
    for seed in (1, 2, 3):                              # never three layers of one role in a row
        roles = [x[2]["role"] for x in _all(_profile_set(seed)[2])]
        assert not any(roles[k] == roles[k + 1] == roles[k + 2] for k in range(len(roles) - 2)), roles


def test_layers_hard_techno_record_in_a_techno_set_keeps_the_techno_profile():
    seq = _techno(24)
    for k in (3, 4, 9):
        seq[k] = dict(seq[k], playlist="Hard Techno Industrial", bpm=seq[k]["bpm"])
    tracks = _build(seq)
    ctx = _ctx(seq, tracks, _event(tracks, PEAK))
    assert layers.set_style(ctx) == "techno"
    assert layers.sub_style(seq[3], ctx.phase(3), ctx.event) == "hard_techno"
    assert layers.rate_style(ctx, 3) == "techno"
    hard = [_track(i + 1, "Hard Techno Industrial", 150.0) for i in range(10)]
    hctx = _ctx(hard, _build(hard), _event(_build(hard), PEAK))
    assert layers.rate_style(hctx, 3) == "hard_techno"
