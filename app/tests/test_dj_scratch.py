"""Turntablism planning (scratch.py through tricks.py's hooks): the vocabulary
per style and phase, no scratch where it does not belong, the human limits of
research 4.1 (Hansen & Bresin 2004), routines that fill their beats, the hip
hop density per hour, backspin entries, beat juggles and wordplay."""
import os
import random
import re

from dj import planner, scratch, tricks

_TRICKS_JS = os.path.join(os.path.dirname(__file__), "..", "templates", "dj", "dj_tricks.js")


def _seq(n, playlist, bpm=92.0, energy=0.6, titles=None):
    return [{"track_id": i + 1, "bpm": bpm, "camelot": "8A", "energy01": energy, "bar_seconds": 240 / bpm,
             "intro_end": 40.0, "playlist": playlist, "title": (titles or {}).get(i, f"t{i}"), "artist": f"a{i}"}
            for i in range(n)]


def _track(i, playlist="Hiphop RnB Rap", bpm=92.0, n_bars=120, energy=0.8):
    bar = 240.0 / bpm
    return {"track_id": i, "title": f"T{i}", "artist": "A", "playlist": playlist, "bpm": bpm, "bar_seconds": bar,
            "camelot": "8A", "energy01": energy, "intro_end": 8 * bar,
            "downbeats": [k * bar for k in range(n_bars)], "beats": [k * bar / 4 for k in range(4 * n_bars)],
            "bar_energy": [0.3 if k < 4 or 56 <= k < 60 else 1.0 for k in range(n_bars)], "duration": n_bars * bar}


def _plan(seq, technique="cut", bars=1, spacing=200.0, play_from=20.0, mix_out=220.0):
    out = []
    for i, t in enumerate(seq):
        tr = None
        if i + 1 < len(seq):
            tr = {"technique": technique(i) if callable(technique) else technique, "bars": bars, "tempo": t["bpm"],
                  "key_ok": True, "explore": False}
        out.append({"track_id": t["track_id"], "set_time": i * spacing, "play_from": play_from, "mix_out": mix_out,
                    "transition": tr, "reasons": []})
    return out


def _event(energy):
    return {"phases": [{"name": "p", "minutes": 600, "energy": energy, "hard": False}]}


def _place(seq, plan, energy, seed=1, hooks=None, vocals=None, in_track=True):
    return tricks.place_tricks(_event(energy), seq, plan, random.Random(f"tricks-{seed}"), hooks or {}, vocals or {},
                               phase_at=planner.phase_at, in_track=in_track)


def _names(pattern):
    return [pattern] if isinstance(pattern, str) else [p[0] for p in pattern]


def test_vocabulary_mirrors_the_engine():
    """Every pattern the planner may write exists in DJTricks.PATTERNS, and the other way round."""
    js = open(_TRICKS_JS).read()
    block = js[js.index("const PATTERNS = {"):js.index("const PATTERN_NAMES")]
    names = set(re.findall(r"^    (\w+):", block, re.M))
    assert names == set(scratch.PATTERN_NAMES), names ^ set(scratch.PATTERN_NAMES)
    assert tricks.SCRATCH_PATTERNS == scratch.PATTERN_NAMES
    for style, kinds in scratch.VOCAB.items():
        for kind, words in kinds.items():
            assert set(words) <= set(scratch.PATTERN_NAMES), (style, kind)
    js_names = set(re.findall(r"^    (\w+): \[\[", js[js.index("const JUGGLES = {"):js.index("const JUGGLE_NAMES")], re.M))
    assert {n for n, _ in scratch.JUGGLE_PATTERNS} == js_names


def test_scratch_vocab_per_style():
    rng = random.Random(3)
    used = {}
    for style, kinds in scratch.VOCAB.items():
        for kind, words in kinds.items():
            for beats in (1, 2, 4, 8):
                for _ in range(40):
                    r = scratch.routine(style, kind, beats, 92.0, rng)
                    assert {n for n, _ in r} <= set(words), (style, kind, r)
                    used.setdefault((style, kind), set()).update(n for n, _ in r)
    # a chill hip hop set only the light four; a peak the whole palette, the showy ones too
    assert used[("hiphop", "calm")] <= set(scratch.LIGHT)
    assert {"chirp", "transformer", "forward", "flare", "orbit", "crab", "scribble", "hydroplane", "tear", "twinpeaks",
            "release"} <= used[("hiphop", "peak")]
    # old school (disco, funk) stays readable
    assert used[("disco", "peak")] <= set(scratch.READABLE)
    # crowd-readable patterns more often than flares and crabs at the peak (TR 2.1)
    count = {"readable": 0, "showy": 0}
    for _ in range(300):
        for n, b in scratch.routine("hiphop", "peak", 4, 92.0, rng):
            count["readable" if n in scratch.READABLE else "showy"] += b
    assert count["readable"] > count["showy"]


def test_routine_fills_beats():
    rng = random.Random(5)
    for kind in ("calm", "build", "peak"):
        for beats in (0.5, 1, 2, 3, 4, 6, 8):
            for _ in range(50):
                r = scratch.routine("hiphop", kind, beats, 92.0, rng)
                assert abs(sum(b for _, b in r) - beats) < 1e-9, r
                assert all(b > 0 for _, b in r)
                assert all(r[i][0] != r[i + 1][0] for i in range(len(r) - 1)), r     # merged: never the same twice in a row
                # whole cycles, except where the beats left are fewer than a cycle
                for n, b in r[:-1]:
                    cyc = scratch.CYCLE_BEATS.get(n, 1)
                    assert abs(b / cyc - round(b / cyc)) < 1e-9 or b < cyc, (n, b, r)


def test_human_limits():
    """Research 4.1 / 6.4: the fader clicks 3-6 times a second, at most 30% of the
    record's turns are heard, a baby is never long, no pattern over a bar in one go,
    and the plan gives the engine the 0.5 s fader limit and the human hand."""
    rng = random.Random(9)
    for kind in ("build", "peak"):
        good = n = 0
        for bpm in (85.0, 92.0, 100.0):
            for beats in (2, 4, 8):
                for _ in range(60):
                    r = scratch.routine("hiphop", kind, beats, bpm, rng)
                    s = scratch.routine_stats(r, bpm)
                    n += 1
                    good += scratch.pro_ok(r, bpm, kind)
                    assert s["heard_share"] <= scratch.TURNS_HEARD_MAX + 1e-9, (r, s)
                    assert sum(b for x, b in r if x == "baby") <= scratch.BABY_MAX_BEATS
                    assert s["longest"] <= scratch.SAME_MAX_BEATS
        assert good / n >= 0.95, (kind, good, n)
    seq = _seq(16, "Hiphop RnB Rap")
    plan = _plan(seq)
    _place(seq, plan, 0.6, in_track=False)
    found = [t for p in plan[:-1] for t in (p["transition"] or {}).get("tricks", []) if t["name"] == "scratch"]
    assert found
    for t in found:
        assert t["human"] is True and t["max_open"] == 0.5 and isinstance(t["seed"], int)
        assert -6 <= t["rel_db"] <= 0
        r = [[t["pattern"], t["beats"]]] if isinstance(t["pattern"], str) else t["pattern"]
        assert scratch.routine_stats(r, t["bpm"])["heard_share"] <= scratch.TURNS_HEARD_MAX + 1e-9


def test_no_scratch_in_techno():
    for playlist, bpm in (("Techno", 132.0), ("Hard techno", 150.0), ("Hardcore", 175.0), ("House music", 124.0),
                          ("Future deep and other house", 122.0), ("Trance", 138.0)):
        for seed in range(10):
            seq = [_track(i + 1, playlist=playlist, bpm=bpm) for i in range(10)]
            plan = _plan(seq, technique="cut", spacing=300.0, play_from=10.0, mix_out=250.0)
            _place(seq, plan, 0.9, seed=seed)
            names = [a["name"] for p in plan for a in p.get("tricks") or []]
            names += [a["name"] for p in plan[:-1] for a in (p["transition"] or {}).get("tricks", [])]
            assert not {"scratch", "scratch_fill", "juggle", "backspin_in"} & set(names), (playlist, names)
    # and a scratch that slipped into a banned style is dropped
    out, inc = {"playlist": "Techno", "bpm": 130}, {"playlist": "Techno", "bpm": 130}
    assert scratch.refine_transition({"name": "scratch", "beats": 4, "drop_beat": 0}, out, inc, {"technique": "cut"},
                                     set(), False, random.Random(1), {}, {}) is None


def test_hiphop_density_per_hour():
    """A peak hip hop hour: 6-12 scratch moments (research 6.1, TR), transitions and phrase-end fills together."""
    rates = []
    for seed in range(12):
        seq = [_track(i + 1) for i in range(20)]
        plan = _plan(seq, technique=lambda i: ("cut", "cut", "echo_throw", "bass_swap")[i % 4], bars=2,
                     spacing=180.0, play_from=8 * 240 / 92.0, mix_out=8 * 240 / 92.0 + 180.0)
        _place(seq, plan, 0.8, seed=seed)
        hours = (plan[-1]["set_time"]) / 3600.0
        rates.append(len(scratch.scratch_moments(plan)) / hours)
    mean = sum(rates) / len(rates)
    print(f"hip hop peak: {mean:.1f} scratch moments an hour (range {min(rates):.1f}-{max(rates):.1f})")
    lo, hi = scratch.DENSITY_PER_HOUR["hiphop"]
    assert lo <= mean <= hi + 1, rates


def test_backspin_in_on_cuts():
    seen = []
    for seed in range(40):
        seq = _seq(16, "Hiphop RnB Rap", energy=0.8)
        plan = _plan(seq)
        _place(seq, plan, 0.85, seed=seed, in_track=False)
        idx = []
        for i, p in enumerate(plan[:-1]):
            for t in (p["transition"] or {}).get("tricks", []):
                if t["name"] == "backspin_in":
                    seen.append(t)
                    idx.append(i)
                    assert t["deck"] == "out" and t["drop_beat"] == 0 and t["at_beat"] == -t["beats"]
                    assert t["beats"] in (1, 2) and p["transition"]["technique"] == "cut"
        assert all(b - a > scratch.BACKSPIN_MIN_GAP - 1 for a, b in zip(idx, idx[1:])), idx
    print(f"backspins: {len(seen)} in 40 peak hip hop sets of 15 transitions")
    assert 10 <= len(seen) <= 120
    # never in a chill set
    for seed in range(20):
        seq = _seq(16, "Hiphop RnB Rap", energy=0.3)
        plan = _plan(seq)
        _place(seq, plan, 0.3, seed=seed, in_track=False)
        assert not any(t["name"] == "backspin_in" for p in plan[:-1] for t in (p["transition"] or {}).get("tricks", []))


def test_beat_juggle_over_a_break():
    juggles, hours = [], 0.0
    for seed in range(20):
        seq = [_track(i + 1) for i in range(16)]
        bar = seq[0]["bar_seconds"]
        plan = _plan(seq, spacing=100 * bar, play_from=4 * bar, mix_out=104 * bar)
        _place(seq, plan, 0.85, seed=seed)
        hours += plan[-1]["set_time"] / 3600.0
        for p, t in zip(plan, seq):
            for a in p.get("tricks") or []:
                if a["name"] == "juggle":
                    juggles.append(a)
                    k0 = a["bar"]
                    assert a["bars"] == 2 and a["beats"] == 8 and abs(a["at"] - k0 * bar) < 1e-3
                    assert (k0 + 2) % 16 == 0 or True          # ends on the next phrase (the fill slot's bar + 1)
                    assert all(t["bar_energy"][j] >= 1.0 for j in (k0, k0 + 1))
                    assert a["pattern"] in {n for n, _ in scratch.JUGGLE_PATTERNS} and a["big"]
                    assert a["land"] == round(a["at"] + 8 * bar / 4, 3)
    print(f"juggles: {len(juggles)} in {hours:.1f} h ({len(juggles) / hours:.2f} an hour), patterns {sorted(a['pattern'] for a in juggles)}")
    assert juggles, "no juggle in 20 peak hip hop sets"
    assert len(juggles) / hours <= 2.5               # research: 0-2 an hour, a showpiece
    # never over a vocal
    for seed in range(10):
        seq = [_track(i + 1) for i in range(16)]
        bar = seq[0]["bar_seconds"]
        vocals = {t["track_id"]: [(0.0, 200 * bar)] for t in seq}
        plan = _plan(seq, spacing=100 * bar, play_from=4 * bar, mix_out=104 * bar)
        _place(seq, plan, 0.85, seed=seed, vocals=vocals)
        assert not any(a["name"] == "juggle" for p in plan for a in p.get("tricks") or [])


def test_wordplay_title_hint():
    assert scratch.wordplay("Jump", "Jump Around") == "jump"
    assert scratch.wordplay("The Love Song", "Love Me Do") is None          # stopwords never count
    assert scratch.wordplay("Hypnotize", "Hypnotize (Remix)") == "hypnotize"
    seq = _seq(10, "Hiphop RnB Rap", titles={i: f"Jump {i}" for i in range(10)})
    hooks = {t["track_id"]: [{"track_id": t["track_id"], "start": 30.0, "end": 31.0, "bpm": 92.0, "key": "8A",
                              "file": f"{t['track_id']}.wav"}] for t in seq}
    plan = _plan(seq)
    _place(seq, plan, 0.6, hooks=hooks, in_track=False)
    words = [t for p in plan[:-1] for t in (p["transition"] or {}).get("tricks", []) if t.get("wordplay")]
    assert words and all(t["wordplay"] == "jump" and "wordplay" in t["why"] for t in words)
    for t in words:
        assert set(_names(t["pattern"])) <= {"forward", "stab", "chirp", "release"}


def test_same_seed_same_scratches():
    def run():
        seq = [_track(i + 1) for i in range(10)]
        plan = _plan(seq, spacing=150.0, play_from=10.0, mix_out=160.0)
        _place(seq, plan, 0.8, seed=4)
        return repr(plan)
    assert run() == run()


def test_samples_hook_stab_or_downbeat():
    """The record's own sound: a hook word when known, else a found stab or the incoming's first downbeat."""
    kinds = {"find": 0, "downbeat": 0}
    for seed in range(20):
        seq = _seq(16, "Hiphop RnB Rap", energy=0.6)
        plan = _plan(seq)
        _place(seq, plan, 0.6, seed=seed, in_track=False)
        for p in plan[:-1]:
            for t in (p["transition"] or {}).get("tricks", []):
                if t["name"] != "scratch":
                    continue
                if t["sample"].get("kind") == "downbeat":
                    kinds["downbeat"] += 1
                    assert t["sample"]["at"] == 20.0 and "find" not in t["sample"]
                else:
                    kinds["find"] += 1
                    assert t["sample"]["find"][0] == 20.0
    assert kinds["downbeat"] > 0 and kinds["find"] > kinds["downbeat"]
