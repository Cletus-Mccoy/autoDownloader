"""Effect placement (fx.py, taste.py): which effect, when, how long and how wet,
per genre, phase and moment; restraint against the measured and researched
densities (taste.DENSITY); the critic rules of research 1.5 (FX_ON_DROP,
TAIL_OVER_VOCAL, FX_STACK, FX_REPEAT, FX_LONG, FX_OFF_GRID, bans, ...).

Synthetic sets: tracks with a real form (intro, groove with fills, a breakdown
into a drop, groove, outro) and the play lengths and transitions the pros use
per genre (rulebook.PRO and dj-perform-setstats.md section 3)."""

import random
import statistics

import pytest

from scripts.dj import fx, perform, planner, taste, tricks

# style: (playlist, bpm, tracks per hour, transitions [(technique, bars, weight)])
STYLES = {
    "techno": ("Techno", 132.0, 18, [("cut", 1, 0.47), ("bass_swap", 16, 0.3), ("blend", 32, 0.23)]),
    "hard_techno": ("Hard techno industrial", 150.0, 23, [("cut", 1, 0.6), ("bass_swap", 8, 0.4)]),
    "hardcore": ("Gabber hardcore", 172.0, 40, [("cut", 1, 0.52), ("bass_swap", 16, 0.33), ("blend", 16, 0.15)]),
    "house": ("House", 124.0, 12, [("blend", 32, 0.5), ("bass_swap", 16, 0.4), ("cut", 1, 0.1)]),
    "deep_house": ("Deep house", 120.0, 10, [("blend", 32, 0.7), ("bass_swap", 16, 0.3)]),
    "tech_house": ("Tech house", 126.0, 15, [("bass_swap", 16, 0.5), ("cut", 1, 0.3), ("blend", 16, 0.2)]),
    "trance": ("Trance", 138.0, 12, [("blend", 32, 0.5), ("bass_swap", 16, 0.5)]),
    "dnb": ("Drum and bass", 174.0, 25, [("bass_swap", 16, 0.5), ("cut", 1, 0.5)]),
    "hiphop": ("Hiphop RnB", 94.0, 30, [("cut", 1, 0.7), ("echo_out", 2, 0.3)]),
    "pop": ("Pop hits", 120.0, 20, [("cut", 1, 0.5), ("blend", 8, 0.5)]),
    "disco": ("Disco", 118.0, 15, [("blend", 16, 0.6), ("cut", 1, 0.4)]),
    "afro": ("Amapiano afrobeats", 118.0, 12, [("blend", 16, 1.0)]),
    "latin_club": ("Reggaeton", 96.0, 25, [("cut", 1, 1.0)]),
}


def _form(n, rises):
    """bar_energy: quiet before the first rise, groove after it with a fill every 16 bars, and a
    16-bar breakdown before every later rise."""
    e = [0.45] * n
    for k in range(rises[0], n):
        e[k] = 1.0
    for k in range(rises[0] + 15, n, 16):
        e[k] = 0.6
    for r in rises[1:]:
        for k in range(max(rises[0], r - 16), r):
            e[k] = 0.3
    return e


def _set(style, minutes=60, seed=0, vocal=False):
    playlist, bpm, per_hour, trans = STYLES[style]
    rng = random.Random(f"set-{style}-{seed}")
    bar = 240.0 / bpm
    play_bars = max(32, int(round(3600.0 / per_hour / bar / 8)) * 8)
    seq, tracks, clock, i = [], [], 0.0, 0
    while clock < minutes * 60:
        n = play_bars + 48
        rises = [16] + ([16 + play_bars // 2 + 8] if play_bars >= 64 else [])
        tid = 1000 + i
        seq.append({"track_id": tid, "title": f"T{i}", "artist": f"A{i}", "playlist": playlist, "bpm": bpm,
                    "bar_seconds": bar, "downbeats": [k * bar for k in range(n)],
                    "beats": [k * bar / 4 for k in range(4 * n)], "bar_energy": _form(n, rises),
                    "duration": n * bar, "energy01": 0.7, "camelot": "8A", "intro_end": 16 * bar})
        r = rng.random()
        for tech, bars, w in trans:
            r -= w
            if r <= 0:
                break
        start = rng.choice((0, 8, 16))           # mixed in at the intro, 8 bars before the drop, or on it
        play_from, mix_out = start * bar, (start + play_bars) * bar
        tracks.append({"track_id": tid, "playlist": playlist, "bpm": bpm, "set_time": round(clock, 1),
                       "play_from": play_from, "mix_out": mix_out, "reasons": [],
                       "transition": {"technique": tech, "bars": bars, "tempo": bpm, "key_ok": True,
                                      "explore": False}})
        clock += mix_out - play_from
        i += 1
    tracks[-1]["transition"] = None
    vocals = {t["track_id"]: [(0.0, t["duration"])] for t in seq} if vocal else {}
    return seq, tracks, vocals


def _event(kind, minutes=60):
    phases = {
        "peak": [{"name": "peak", "minutes": minutes, "energy": 0.85, "hard": False}],
        "hard": [{"name": "peak", "minutes": minutes, "energy": 0.95, "hard": True}],
        "dinner": [{"name": "easy", "minutes": minutes * 0.3, "energy": 0.25},
                   {"name": "main", "minutes": minutes * 0.5, "energy": 0.32},
                   {"name": "close", "minutes": minutes * 0.2, "energy": 0.25}],
        "arc": [{"name": "warm-up", "minutes": minutes * 0.25, "energy": 0.35},
                {"name": "build", "minutes": minutes * 0.25, "energy": 0.55},
                {"name": "peak", "minutes": minutes * 0.35, "energy": 0.82},
                {"name": "cool-down", "minutes": minutes * 0.15, "energy": 0.5}],
    }[kind]
    return {"minutes": minutes, "phases": [dict(p, genres=[]) for p in phases]}


def _placed(style, kind="peak", seed=0, minutes=60, vocal=False):
    seq, tracks, vocals = _set(style, minutes, seed, vocal)
    event = _event(kind, minutes)
    out = perform.place(event, seq, tracks, seed, {}, vocals, planner.phase_at)
    ctx = perform.Context(event, seq, tracks, seed, {}, vocals, planner.phase_at)
    return ctx, out


def _all_effects(ctx):
    for i, t in enumerate(ctx.tracks):
        for e in t.get("effects") or []:
            yield "track", i, e
        for e in (t.get("transition") or {}).get("effects") or []:
            yield "transition", i, e


def _stats(style, kind, seeds=20, minutes=60):
    return [fx.plan_stats(_placed(style, kind, s, minutes)[0]) for s in range(seeds)]


# ── the tables ──────────────────────────────────────────────────────────────

def test_taste_tables_marked():
    """Every density number carries its source mark (S/M/E), lo <= hi; the measured styles are (M);
    bans, recipes and styles agree with each other."""
    for style, row in taste.DENSITY.items():
        assert set(row) == set(taste._COLUMNS), style
        for fam, cell in row.items():
            assert len(cell) == 3 and cell[2] in ("S", "M", "E") and 0 <= cell[0] <= cell[1], (style, fam, cell)
    for style in ("techno", "hard_techno", "hardcore"):
        assert all(taste.DENSITY[style][f][2] == "M" for f in ("echo", "space", "filter", "gate", "riser")), style
    assert set(taste.BANS) <= set(taste.DENSITY) and set(fx.STYLE_RECIPES) <= set(taste.DENSITY)
    for style, weights in fx.STYLE_RECIPES.items():
        for name in weights:
            r = fx.RECIPES[name]
            assert r.type in fx.TYPES and r.family in fx.FX_FAMILIES
            # a style never reaches for a family it may not use at all
            assert taste.DENSITY[style][r.family][1] > 0, (style, name)
            assert not any(fx.banned(style, n) for n in (r.name, r.family, r.type)), (style, name)


def test_fx_legacy_names_skipped():
    """The FX-like legacy tricks are placed by fx.py as effects now: place_tricks skips them."""
    assert set(fx.TRICK_NAMES) == set(fx.LEGACY) and all(t in fx.TYPES for t in fx.LEGACY.values())
    for style in ("techno", "house", "trance", "hard_techno", "hiphop"):
        for seed in range(5):
            ctx, _ = _placed(style, "peak", seed)
            names = {k["name"] for t in ctx.tracks for k in t.get("tricks") or []}
            assert not names & set(fx.TRICK_NAMES), (style, names)


def test_fx_schema():
    """The exact EFFECT fields of the contract (section 3), for dj_fx.js."""
    seen = set()
    for style, seed in ((s, k) for s in STYLES for k in range(3)):
        ctx, out = _placed(style, "peak", seed)
        for owner, i, e in _all_effects(ctx):
            seen.add(e["type"])
            assert e["type"] in fx.TYPES and e["unit"] == fx.UNIT_OF.get(e["type"], "beat")
            assert isinstance(e["beats"], int) and e["beats"] >= 1 and isinstance(e["tail_beats"], int)
            assert "wet" in e["params"] and e["recipe"] in fx.RECIPES and e["why"]
            assert isinstance(e["big"], bool)
            for a in e.get("auto") or []:
                assert len(a) == 4 and a[3] in ("step", "lin", "exp", "eqp", "hold") and 0 <= a[0] <= e["beats"]
            if owner == "track":
                assert e["deck"] == "self" and "at" in e and "at_beat" not in e
            else:
                assert e["deck"] in ("out", "in") and isinstance(e["at_beat"], int) and "at" not in e
        if out["counts"].get("fx"):
            assert out["counts"]["fx"]["placed"] == sum(1 for _ in _all_effects(ctx))
    assert {"echo", "reverb", "filter", "gate", "noise"} <= seen


# ── restraint and density ───────────────────────────────────────────────────

def test_fx_restraint_deep_house_dinner():
    """A deep house dinner gets almost nothing: at most 2 effects an hour (research 5.2: 0.1x)."""
    rates = []
    for seed in range(20):
        ctx, _ = _placed("deep_house", "dinner", seed)
        st = fx.plan_stats(ctx)
        assert st["per_hour"] <= 2.0, (seed, st)
        assert not st["faults"], st["faults"]
        rates.append(st["per_hour"])
    assert statistics.mean(rates) <= 1.0, rates


def _check_ceilings(style, stats, scale):
    for st in stats:
        for fam, rate in st["family_per_hour"].items():
            hi = taste.DENSITY[style][fam][1]
            # the ceiling, plus one effect of desert floor or rounding of a set that is not exactly 1 h
            assert rate <= hi * scale + 1.0 / st["hours"] + 1e-6, (style, fam, rate, hi, st)


def test_fx_peak_techno_in_range():
    """Peak techno uses effects at the measured rates: few beyond the records (setstats: echo
    throw <= 1-2/h, reverb tails, gates, risers and brakes ~0), filter rides inside 0-30/h;
    never a set without any, never one family over the others."""
    stats = _stats("techno", "peak")
    _check_ceilings("techno", stats, 1.0)
    rates = [st["per_hour"] for st in stats]
    lo = sum(taste.DENSITY["techno"][f][0] for f in fx.FX_FAMILIES)
    hi = sum(taste.DENSITY["techno"][f][1] for f in fx.FX_FAMILIES)
    assert lo <= statistics.mean(rates) <= hi, rates
    assert min(st["effects"] for st in stats) >= 2, rates      # never a dry peak (layers now share the room)
    mean_echo = statistics.mean(st["family_per_hour"].get("echo", 0) for st in stats)
    assert mean_echo <= taste.DENSITY["techno"]["echo"][1], mean_echo
    assert all(not st["faults"] for st in stats), [st["faults"] for st in stats]


def test_fx_hard_sets_at_measured_rates():
    """Hard techno (Brutalismus: echo throws ~12/h at stops before drops) and hardcore (Thunderdome:
    echo ~2/h inside transitions, filter at cuts) at a hard peak (1.2x)."""
    stats = _stats("hard_techno", "hard")
    _check_ceilings("hard_techno", stats, taste.HARD_PHASE_SCALE)
    echo = statistics.mean(st["family_per_hour"].get("echo", 0) for st in stats)
    lo, hi, _ = taste.DENSITY["hard_techno"]["echo"]
    assert lo <= echo <= hi * taste.HARD_PHASE_SCALE, echo
    assert statistics.mean(st["family_per_hour"].get("echo", 0) / max(st["per_hour"], 1e-6) for st in stats) > 0.4
    stats = _stats("hardcore", "hard")
    _check_ceilings("hardcore", stats, taste.HARD_PHASE_SCALE)
    assert statistics.mean(st["per_hour"] for st in stats) >= 3
    assert all(not st["faults"] for st in stats)


def test_fx_calm_set_nearly_dry_and_peak_wet():
    """The same style, calm against peak: calm phases at most CALM_DENSITY_SHARE of the peak density."""
    for style in ("techno", "house"):
        arc = _stats(style, "arc", seeds=20, minutes=120)
        calm = statistics.mean(st["calm_per_hour"] or 0 for st in arc)
        peak = statistics.mean(st["peak_per_hour"] or 0 for st in arc)
        assert peak > 0 and calm <= taste.CALM_DENSITY_SHARE * peak, (style, calm, peak)


def test_fx_no_desert():
    """Peak techno, hard techno and hardcore never go NO_FX_DESERT_MIN without an effect or trick."""
    for style, kind in (("techno", "peak"), ("hard_techno", "hard"), ("hardcore", "hard")):
        for st in _stats(style, kind, seeds=15, minutes=90):
            assert st["longest_dry_min"] < taste.NO_FX_DESERT_MIN, (style, st)


def test_fx_all_genres_within_ceilings(capsys):
    """Every genre at the peak: per family under its ceiling, no fault; prints the per-genre table
    (effects per hour by family and moment) that the report quotes."""
    rows = []
    for style in STYLES:
        stats = _stats(style, "peak", seeds=10)
        _check_ceilings(style, stats, 1.0)
        assert all(not st["faults"] for st in stats), (style, [st["faults"] for st in stats])
        fams = {f: round(statistics.mean(st["family_per_hour"].get(f, 0) for st in stats), 1) for f in fx.FX_FAMILIES}
        moms = {}
        for st in stats:
            for m, v in st["moment_per_hour"].items():
                moms[m] = moms.get(m, 0) + v / len(stats)
        rows.append((style, round(statistics.mean(st["per_hour"] for st in stats), 1), fams,
                     {m: round(v, 1) for m, v in sorted(moms.items())},
                     round(statistics.mean(st["largest_share"] for st in stats), 2)))
    with capsys.disabled():
        print("\nstyle        fx/h  " + " ".join(f"{f:>6}" for f in fx.FX_FAMILIES) + "  share  moments/h")
        for style, total, fams, moms, share in rows:
            print(f"{style:<12} {total:>5} " + " ".join(f"{fams[f]:>6}" for f in fx.FX_FAMILIES)
                  + f"  {share:>5}  {moms}")


# ── the critic rules ────────────────────────────────────────────────────────

def _item(eff, drops=(), vocal=None, style="techno", channel="t0", t0=0.0, wb=0.5, owner="transition", hooks=()):
    eff = dict({"unit": fx.UNIT_OF.get(eff["type"], "beat"), "tail_beats": 0, "recipe": "", "params": {}}, **eff)
    if owner == "transition":
        eff.setdefault("at_beat", 0)
    return fx.Item(eff, owner, 0, style, t0, wb, channel, drops, lambda a, b: vocal, lambda a, b: vocal, hooks)


def test_fx_on_drop_dry():
    """FX_ON_DROP: a wet tail into a drop is flagged, an impact's 1-beat tail is not; placed plans keep
    every drop dry, and every effect before a drop ends by it."""
    echo = {"type": "echo", "beats": 2, "tail_beats": 8, "params": {"beat": 0.5, "feedback": 0.7, "wet": 0.9}}
    assert fx.rule_on_drop(_item(echo, drops=[2.0])) == 2.0
    assert fx.rule_on_drop(_item(echo, drops=[30.0])) is None
    impact = {"type": "reverb", "beats": 2, "tail_beats": 1, "recipe": "reverb_impact",
              "params": {"decay": 2.5, "hp": 300, "wet": 1.0}}
    assert fx.rule_on_drop(_item(impact, drops=[2.0])) is None
    assert fx.rule_on_drop(_item(dict(impact, tail_beats=3), drops=[2.0])) == 2.0
    for style, kind in (("techno", "peak"), ("trance", "peak"), ("hardcore", "hard"), ("tech_house", "peak")):
        for seed in range(10):
            ctx, _ = _placed(style, kind, seed)
            for it in fx.items(ctx):
                assert fx.rule_on_drop(it) is None, (style, seed, it.name())
                for d in it.drops:
                    if d >= it.beats - 1e-6 and fx.RECIPES[it.recipe].moment == "build":
                        assert it.beats + it.tail <= d + 1e-6


def test_fx_swap_ride_after_the_swap():
    """A high-pass ride on the outgoing in a bass swap runs after the swap: before it the incoming's
    lows are still killed, so a ride there would leave no bass on either deck."""
    ctx, _ = _placed("techno", "peak", 0)
    run = fx._Run(ctx)
    for bars in (8, 16, 32):
        tr = {"technique": "bass_swap", "bars": bars, "tempo": 130.0}
        d = tricks.drop_beat(tr)
        for size in (8, 16):
            eff = run.timed(0, tr, "filter_swap", size, "techno")
            assert eff["deck"] == "out" and eff["at_beat"] == d and eff["anchor"] == "swap", (bars, size, eff)
            assert 4 <= eff["beats"] <= min(4 * size, 4 * bars - d), (bars, size, eff)
            assert "after the bass swap" in eff["why"]
        gate = run.timed(0, tr, "gate_swap", 1, "techno")      # the other swap recipes still end on it
        assert gate["at_beat"] + gate["beats"] == d


def test_fx_noise_riser_sits_under_the_music():
    """A noise riser peaks 4-8 dB under the loudness-matched decks (about 0.08 RMS): louder ones lifted
    the master 2-5 dB and left a hole where they were cut on the one."""
    import random
    for recipe in ("noise_cut", "noise_swap", "noise_build"):
        for seed in range(30):
            eff = fx.build(recipe, "techno", random.Random(seed), 140.0, None)
            assert 0.03 <= eff["params"]["level"] <= 0.05, (recipe, eff["params"])


def test_fx_loop_bass_no_highpass_ride():
    """A loop_bass gets no high-pass ride on the outgoing: its loop is the only bass until the swap,
    and the ride once filtered it away (-15 dB of lows over the mix, then +15 dB at the swap)."""
    ctx, _ = _placed("techno", "peak", 0)
    run = fx._Run(ctx)
    for bars in (8, 16, 32):
        names = [n for n, _ in run.transition_moments({"technique": "loop_bass", "bars": bars, "tempo": 142.0})]
        assert "filter_out" not in names and "filter_swap" not in names, (bars, names)
        blend = [n for n, _ in run.transition_moments({"technique": "loop_blend", "bars": bars, "tempo": 142.0})]
        assert "filter_out" in blend, (bars, blend)


def test_fx_tail_over_vocal():
    """TAIL_OVER_VOCAL: over a vocal a heard tail is at most 2 beats (8 over an instrumental)."""
    long_echo = {"type": "echo", "beats": 1, "tail_beats": 8, "params": {"beat": 0.75, "feedback": 0.7, "wet": 0.4}}
    assert fx.rule_tail_vocal(_item(long_echo, vocal=True))
    assert fx.rule_tail_vocal(_item(long_echo, vocal=False)) is None
    for style in ("house", "pop", "techno", "hiphop"):
        for seed in range(10):
            ctx, _ = _placed(style, "peak", seed, vocal=True)
            for it in fx.items(ctx):
                assert fx.rule_tail_vocal(it) is None, (style, it.name())
                if it.is_time:
                    assert fx.audible_tail(it.eff, it.wb) <= taste.TAIL_OVER_VOCAL_BEATS + 1e-6


def test_fx_stack():
    """FX_STACK: one time effect plus one colour effect per channel, at most 2 channels with effects."""
    echo = {"type": "echo", "beats": 4, "tail_beats": 4, "params": {"beat": 0.5, "feedback": 0.5, "wet": 0.3}}
    rev = {"type": "reverb", "beats": 4, "tail_beats": 2, "params": {"decay": 2, "hp": 300, "wet": 0.3}}
    filt = {"type": "filter", "beats": 8, "params": {"mode": "hp", "from": 100, "to": 900, "wet": 1}}
    a = _item(echo)
    assert fx.rule_stack(_item(rev, t0=1.0), [a])                       # two time effects on t0
    assert fx.rule_stack(_item(filt, t0=1.0), [a]) is None              # time + colour: fine
    assert fx.rule_stack(_item(filt, t0=1.0, channel="t2"), [a, _item(rev, channel="t1")])   # a third channel
    for style in STYLES:
        for seed in range(5):
            ctx, _ = _placed(style, "peak", seed)
            its = fx.items(ctx)
            for k, it in enumerate(its):
                assert fx.rule_stack(it, its[:k]) is None, (style, it.name())


def test_fx_repeat():
    """FX_REPEAT: never the same family on two transitions in a row; a recipe at most 3 times in 15 min."""
    for style in STYLES:
        for seed in range(5):
            ctx, _ = _placed(style, "peak", seed)
            fams = []
            for t in ctx.tracks[:-1]:
                tr = t.get("transition") or {}
                eff = (tr.get("effects") or [None])[0]
                fams.append((fx.FAMILY[eff["type"]], True) if eff else (fx.TECHNIQUE_FAMILY.get(tr.get("technique")), False))
            for (a, mine_a), (b, mine_b) in zip(fams, fams[1:]):
                assert not (a and a == b and (mine_a or mine_b)), (style, seed, fams)   # two planner techniques: not ours
            its = fx.items(ctx)
            for it in its:
                near = [o for o in its if o.recipe == it.recipe and 0 <= it.t0 - o.t0 < 15 * 60]
                assert len(near) <= taste.SAME_RECIPE_PER_15MIN, (style, it.name())


def test_fx_long_and_off_grid():
    """FX_LONG (research 6.2 maxima) and FX_OFF_GRID: flagged when broken, never in a plan; every
    in-track on/off sits on a beat of the track's grid, every transition one on a whole beat."""
    assert fx.rule_long(_item({"type": "gate", "beats": 32, "recipe": "gate_build"}))
    assert fx.rule_off_grid(_item({"type": "echo", "beats": 1, "at_beat": 0.5}))
    for style in STYLES:
        ctx, _ = _placed(style, "peak", 3)
        for it in fx.items(ctx):
            assert not fx.rule_long(it) and not fx.rule_off_grid(it), it.name()
            if it.owner == "track":
                seq = ctx.sequence[it.i]
                assert min(abs(it.eff["at"] - b) for b in seq["beats"]) <= fx.GRID_TOL_S


def test_fx_bans():
    """research 6.5: what a style never gets, flagged by the rule and never placed."""
    assert fx.rule_bans(_item({"type": "gate", "beats": 4, "recipe": "gate_build"}, style="deep_house"))
    assert fx.rule_bans(_item({"type": "reverb", "beats": 2, "recipe": "reverb_out",
                               "params": {"decay": 3, "hp": 300}}, style="hiphop"))
    assert fx.rule_bans(_item({"type": "reverb", "beats": 1, "recipe": "reverb_throw",
                               "params": {"decay": 3.5, "hp": 300}}, style="hard_techno"))
    for style in STYLES:
        for seed in range(5):
            ctx, _ = _placed(style, "peak", seed)
            for it in fx.items(ctx):
                assert not fx.rule_bans(it), (style, it.name(), fx.rule_bans(it))
    for seed in range(10):
        for style, never in (("deep_house", {"gate", "crush", "riser"}), ("trance", {"gate", "crush"}),
                             ("disco", {"gate", "riser", "crush"}), ("hardcore", {"crush", "mod"})):
            ctx, _ = _placed(style, "peak", seed)
            assert not {fx.FAMILY[e["type"]] for _, _, e in _all_effects(ctx)} & never, style


def test_fx_hook_and_mud_and_wet():
    """FX_ON_VOCAL_HOOK, WET_MUD and the throw wet limit, as rules."""
    gate = {"type": "gate", "beats": 4, "recipe": "gate_build"}
    assert fx.rule_hook(_item(gate, hooks=[(1.0, 9.0)])) and not fx.rule_hook(_item(gate, hooks=[(5.0, 9.0)]))
    assert fx.rule_mud(_item({"type": "reverb", "beats": 1, "params": {"hp": 80}}))
    throw = {"type": "echo", "beats": 1, "recipe": "echo_throw", "params": {"wet": 0.7}}
    assert fx.rule_misc(_item(throw))[0] == "FX_THROW_WET"
    for style in STYLES:
        ctx, _ = _placed(style, "peak", 4)
        for it in fx.items(ctx):
            assert not fx.rule_mud(it) and fx.rule_misc(it) is None


def test_fx_check_removes_what_breaks_a_limit():
    """check(): an effect a later step made illegal is noted and taken out of the plan."""
    ctx, _ = _placed("techno", "peak", 2)
    tr = next(t["transition"] for t in ctx.tracks if t.get("transition"))
    bad = {"type": "gate", "unit": "beat", "deck": "out", "at_beat": 0, "beats": 64, "params": {"wet": 1.0},
           "tail_beats": 0, "recipe": "gate_cut", "big": False, "why": "test"}
    tr.setdefault("effects", []).append(bad)
    notes = fx.check(ctx)
    assert any(n.startswith("FX_LONG") for n in notes) and bad not in (tr.get("effects") or [])


def test_fx_scale_and_style():
    """Occasion and phase scale (research 5.2, 6) and the style rows (hardcore, deep and tech house)."""
    assert fx.scale_for(_event("dinner"), {"name": "main", "energy": 0.32}) == taste.CALM_EVENT_SCALE
    assert fx.scale_for(_event("arc"), {"name": "warm-up", "energy": 0.35}) == 0.4
    assert fx.scale_for(_event("hard"), {"name": "peak", "energy": 0.95, "hard": True}) == pytest.approx(1.2)
    assert fx.fx_style("hard_techno", "Gabber", 175) == "hardcore"
    assert fx.fx_style("hard_techno", "Industrial", 150) == "hard_techno"
    assert fx.fx_style("house", "Deep house", 120) == "deep_house"
    assert fx.fx_style("house", "Tech house", 126) == "tech_house"
    assert fx.fx_style("jazz") == "full" and fx.fx_style("other") == "pop"


def test_fx_fills_around_tricks_and_is_deterministic():
    """Same seed, same effects; no in-track effect on a deck where an earlier step's span sounds."""
    a, _ = _placed("techno", "peak", 9)
    b, _ = _placed("techno", "peak", 9)
    assert list(_all_effects(a)) == list(_all_effects(b))
    for it in fx.items(a):
        if it.owner == "track":
            for t in a.tracks[it.i].get("tricks") or []:
                land = t.get("land", t["at"])
                assert not (t["at"] < it.eff["at"] + (it.beats + it.tail) * it.wb and it.eff["at"] < land)


# ── set level (perform.set_checks -> fx.set_notes) ───────────────────────────

def _bare(style, kind="peak", minutes=60):
    seq, tracks, vocals = _set(style, minutes, 0)
    event = _event(kind, minutes)
    return perform.Context(event, seq, tracks, 0, {}, vocals, planner.phase_at)


def test_set_desert_counts_the_whole_ledger():
    """NO_FX_DESERT at a techno peak with nothing performed; layers and scratches every few minutes
    (other steps' ledger spans, transition tricks) are performance too: no desert."""
    ctx = _bare("techno")
    assert any(n.startswith("NO_FX_DESERT") for n in perform.set_checks(ctx))
    for k in range(0, 60, 6):
        ctx.ledger.add(k * 60 + 30, k * 60 + 60, "C", "layer", "layer", track=k * 60 // 200)
    tr = ctx.tracks[3]["transition"]
    tr["tricks"] = [{"name": "scratch", "at_beat": -4, "beats": 4}]
    assert not any(n.startswith("NO_FX_DESERT") for n in perform.set_checks(ctx))
    calm = _bare("techno", "dinner")
    assert not any(n.startswith("NO_FX_DESERT") for n in perform.set_checks(calm))


def test_set_overuse_is_per_genre():
    """One family at 90%: hard techno's measured echo habit passes, house is flagged."""
    for style, flagged in (("hard_techno", False), ("house", True)):
        ctx = _bare(style)
        for k in range(10):
            fam = "echo" if k else "filter"
            ctx.ledger.add(k * 300 + 10, k * 300 + 12, f"t{k}", fam, fam, track=min(k, len(ctx.tracks) - 1),
                           ref={"effect": True, "owner": "fx", "recipe": f"{fam}_{k % 2}"})
        notes = perform.set_checks(ctx)
        assert any(n.startswith("FX_OVERUSE") for n in notes) == flagged, (style, notes)
    for style, (share, mark) in taste.OVERUSE_SHARE_BY_STYLE.items():
        assert style in taste.DENSITY and 0 < share <= 1 and mark in ("S", "M", "E")


def test_set_variety_and_restraint():
    """The same recipe 3 times in a row at the peak is noted; fx never places it so; arc plans keep the
    calm phases restrained over everything performed."""
    ctx = _bare("techno")
    for k in range(3):
        ctx.ledger.add(600 + k * 60, 602 + k * 60, "t3", "echo", "echo", track=3,
                       ref={"effect": True, "owner": "fx", "recipe": "echo_throw"})
    assert any(n.startswith("FX_VARIETY") for n in perform.set_checks(ctx))
    for style in ("techno", "hard_techno", "tech_house", "trance"):
        for seed in range(5):
            ctx, _ = _placed(style, "hard" if style == "hard_techno" else "peak", seed)
            recipes = [it.recipe for it in fx.items(ctx)]
            assert not any(recipes[k:k + 3] == [recipes[k]] * 3 for k in range(len(recipes) - 2)), (style, recipes)
    for style in ("techno", "house"):
        for seed in range(5):
            _, out = _placed(style, "arc", seed, minutes=120)
            assert not any(n.startswith("FX_RESTRAINT") for n in out["notes"]), out["notes"]


def test_fx_on_silent_deck():
    """FX_ON_SILENT_DECK (B1's real-music find: a reverb on the outgoing at beats 60-64 of a 16-bar
    blend, fader already down): the levels fader at an effect's start must be at least AUDIBLE_DB. An
    echo thrown while the deck is still heard rings on after the fader closes: fine. Placed plans
    never put an effect on a silent deck."""
    blend = {"technique": "blend", "bars": 16}
    assert fx.fader_at(blend, "out", -8) == 1.0 and fx.fader_at(blend, "in", -8) == 0.0
    # v9: a blend's outgoing fader closes later (it is thinned on its EQ first): silent from beat 62 on
    assert fx.fader_at(blend, "out", 62) < 10 ** (fx.AUDIBLE_DB / 20)
    assert fx.fader_at(blend, "in", 0) == 0.0 and fx.fader_at(blend, "in", 63) == pytest.approx(1.0, abs=0.05)
    assert fx.fader_at({"technique": "cut", "bars": 1}, "out", 0) == 0.0
    assert fx.fader_at(blend, "master", 60) == 1.0
    reverb = {"type": "reverb", "deck": "out", "at_beat": 62, "beats": 2, "tail_beats": 4,
              "params": {"decay": 2.0, "hp": 300, "wet": 0.5}}
    it = _item(reverb)
    it.gain = fx.fader_at(blend, "out", 62)
    assert ("FX_ON_SILENT_DECK" in [r for r, _ in fx.faults(it, [], ())])
    throw = {"type": "echo", "deck": "out", "at_beat": -2, "beats": 2, "tail_beats": 8,
             "params": {"beat": 0.75, "feedback": 0.6, "wet": 0.7}}
    it = _item(throw)
    it.gain = fx.fader_at({"technique": "cut", "bars": 1}, "out", -2)        # thrown just before the cut
    assert not fx.rule_silent_deck(it)
    first = fx.first_audible_beat(blend, "in")
    assert 0 < first < 64 and fx.fader_at(blend, "in", first - 1) < 10 ** (fx.AUDIBLE_DB / 20)
    for style, kind in (("techno", "peak"), ("house", "peak"), ("trance", "peak"), ("deep_house", "arc"),
                        ("hiphop", "peak"), ("hardcore", "hard")):
        for seed in range(8):
            ctx, _ = _placed(style, kind, seed)
            for it in fx.items(ctx):
                assert not fx.rule_silent_deck(it), (style, seed, it.name(), it.gain)


def test_fx_opening_is_never_plain_on_a_dancefloor():
    """OPENING_PLAIN_MAX (the listener 12-21, "go loco" opened with plain bass swaps): a dancefloor set has something
    heard on top by mix OPENING_PLAIN_MAX + 1; a calm opening (a warehouse warm-up at 0.35) and a dinner set
    keep their restraint.
    The opening effect obeys every critic rule (judge finds nothing)."""
    k = fx.taste.OPENING_PLAIN_MAX + 1
    for style, kind in (("techno", "peak"), ("hard_techno", "hard"), ("hardcore", "hard"),
                        ("house", "peak"), ("hiphop", "peak")):
        for seed in range(8):
            ctx, out = _placed(style, kind, seed)
            assert any(fx.heard_at(ctx, i) for i in range(k)), (style, kind, seed)
            assert not fx.judge(ctx), (style, kind, seed)
            assert not any(n.startswith("PLAIN_OPENING") for n in out["notes"])
    for seed in range(8):
        ctx, out = _placed("deep_house", "dinner", seed)
        assert not list(_all_effects(ctx))
        assert not fx.opening_note(ctx)
    bare = _bare("techno")
    assert fx.opening_note(bare) and fx.opening_note(bare)[0].startswith("PLAIN_OPENING")
    assert not fx.opening_note(_bare("techno", "dinner")) and not fx.opening_note(_bare("techno", "arc"))


def test_taste_front_helpers():
    hot = {"phases": [{"energy": 0.68}, {"energy": 0.9}]}
    arc = {"phases": [{"energy": 0.35}, {"energy": 0.82}]}
    dinner = {"phases": [{"energy": 0.25}, {"energy": 0.32}]}
    assert taste.starts_hot(hot) and not taste.starts_hot(arc) and not taste.starts_hot(dinner)
    assert taste.dancefloor(hot) and taste.dancefloor(arc) and not taste.dancefloor(dinner)


def _runs_of(ctx, max_run):
    keys = [fx.variant_key(t.get("transition") or {}) for t in ctx.tracks[:-1]]
    return sum(1 for i in range(max_run, len(keys)) if all(keys[i - k] == keys[i] for k in range(1, max_run + 1)))


def test_fx_vary_cuts_breaks_runs_of_one_cut_variant():
    """SAME_VARIANT_MAX (coordinator 12-21, Thunderdome is mostly cuts but no two sound alike): a hardcore set
    of nothing but plain cuts gets transition effects on some third cuts (an echo-out cut, a freeze, a stop),
    fewer runs of one variant, every critic rule kept; dinner stays bare."""
    a = ("cut", 1, None, None, (), ())
    assert fx.variant_key({"technique": "cut", "bars": 1}) == a
    assert fx.variant_key({"technique": "cut", "bars": 1, "tricks": [{"name": "loop_roll"}]}) != a
    assert fx.variant_key({"technique": "cut", "bars": 1, "fx": {"chop": "stutter"}}) != a
    fewer = 0
    for seed in range(6):
        seq, tracks, vocals = _set("hardcore", 60, seed)
        for t in tracks[:-1]:
            t["transition"].update({"technique": "cut", "bars": 1})
        event = _event("hard", 60)
        bare = perform.Context(event, seq, [dict(t, transition=dict(t["transition"]) if t["transition"] else None)
                                            for t in tracks], seed, {}, vocals, planner.phase_at)
        before = _runs_of(bare, fx.SAME_VARIANT_MAX)
        perform.place(event, seq, tracks, seed, {}, vocals, planner.phase_at)
        ctx = perform.Context(event, seq, tracks, seed, {}, vocals, planner.phase_at)
        assert not fx.judge(ctx), seed
        after = _runs_of(ctx, fx.SAME_VARIANT_MAX)
        assert after <= before
        fewer += after < before
    assert fewer >= 4


def test_fx_throws_sit_on_the_musical_moment():
    """THROW_ANCHORS (coordinator 12-22, critic: throws at fixed times): every in-track throw lands on the
    last beat of the bar before the outgoing's stop, fill or 16-bar line; in hard techno the stop shortly
    before a drop leads (M setstats 1: 3 of 4); transition throws and freezes end on the cut or swap."""
    anchored, pre_drop, cut_ok = 0, 0, 0
    for style, kind in (("hard_techno", "hard"), ("techno", "peak"), ("hardcore", "hard")):
        for seed in range(6):
            ctx, _ = _placed(style, kind, seed)
            assert not fx.judge(ctx), (style, seed)
            for where, i, e in _all_effects(ctx):
                if where == "track" and e["recipe"] in fx.THROWS:
                    seq = ctx.sequence[i]
                    assert e.get("anchor") in fx.THROW_ANCHOR_WEIGHT, e
                    beat = fx._beat_s(seq)
                    k = planner.rulebook.bar_index(seq, e["at"] - 3 * beat)       # the bar it ends
                    t_last = planner.rulebook.bar_time(seq, k) + 3 * beat        # the bar's last beat
                    assert abs(e["at"] - t_last) < 0.6 * beat, (e, t_last)
                    anchored += 1
                    pre_drop += e["anchor"] == "stop_before_drop" and style == "hard_techno"
                if where == "transition" and e["recipe"] in ("echo_out", "echo_freeze", "tape_stop_exit"):
                    assert e.get("anchor") == "cut" and e["at_beat"] + e["beats"] == 0, e
                    cut_ok += 1
    assert anchored and cut_ok
    weights = fx.THROW_ANCHOR_WEIGHT
    assert weights["stop_before_drop"] > weights["stop"] >= weights["fill"] > weights["phrase"]


def test_set_notes_layers_by_role():
    """performed() names a layer by its role: three different layers in a row are no FX_VARIETY, three of one
    role are; FX_OVERUSE still counts the whole layer family, techno allows it up to 0.8 (setstats: layering
    13.6/h against echo <=1/h at Awakenings)."""
    def ctx_with(roles):
        ctx = _bare("techno")
        for k, role in enumerate(roles):
            t0 = 60.0 + 40.0 * k
            ctx.ledger.add(t0, t0 + 8, "C", "layer", "layer", track=k % 3, ref={"role": role})
        return ctx
    mixed = ctx_with(["tool", "perc", "carpet"])
    names = [x[2] for x in fx.performed(mixed)]
    assert {"layer:tool", "layer:perc", "layer:carpet"} <= set(names)
    assert not any(n.startswith("FX_VARIETY") for n in fx.set_notes(mixed))
    same = ctx_with(["tool", "tool", "tool"])
    assert any(n.startswith("FX_VARIETY: layer:tool") for n in fx.set_notes(same))
    assert {x[1] for x in fx.performed(same) if x[2].startswith("layer:")} == {"layer"}
    assert taste.OVERUSE_SHARE_BY_STYLE["techno"][0] == 0.8
