"""Performance moves: hot cues, beat jumps, cue juggling, double drops and quick
cuts, planned on top of a built set (dj-perform-contract.md sections 3 and 4).

What a pro does with the decks themselves, beyond the mix:
- **hot cues** on every track from the analysis: the drops, the breakdowns, the
  builds into them, vocal entries, hooks, the mix-in and the mix-out (up to 8,
  as on a CDJ). The deck view draws them; jumps and juggles jump to them.
- **beat jumps** (research 3.2): extend a groove by jumping back 16 bars (8 in
  the fast styles) inside the same loud section, or cut a long breakdown short
  at the peak (hard styles). Only by whole phrases, from a phrase downbeat to a
  phrase downbeat, never into a vocal mid-line, never near the next mix.
- **cue juggling** (research 3.1): over the last bar of a phrase the deck
  replays a hook word (or the half phrase's one) from its hot cues in a beat
  pattern, then lands on the next phrase where it would have been anyway (hip
  hop and the open-format styles).
- **double drops** (research 3.3): a bass swap re-placed so both tracks' drops
  land on the same downbeat after both builds. One bassline: the incoming takes
  the low end on the drop, or, when the outgoing's bass is clearly stronger, the
  outgoing keeps it for half the double drop and it switches on the phrase.
  Re-checked with critic.critique and levels.checks, kept only if not worse
  (the drop may rise; it must not dip, leave a hole or put two basslines on).
- **quick cuts** (research 3.4, setstats 3): the chop's double cut (the
  incoming for one beat on the one of the last bar, back, then for good) or
  back-and-forth cuts with stays of 2 then 1 beat, as transition fx.chop.
- rewinds are earned (research 3.10): tricks.place_tricks places them only after
  the set's biggest drop so far, and check() removes any that is not.
- loop halving into builds lives in tricks.py (roll_sizes): the one placement step.

Options, never quotas: every move goes only where it fits the genre and the
moment, at a share measured on the allowed pro sets where there is one
(dj-perform-setstats.md, marked M), else sourced (S) or estimated (E). Nothing in
calm phases; showpieces (the double drop) at least 8 minutes apart at the peak,
15 elsewhere, 2 tracks apart, and not before ~35% of the set.
"""

import numpy as np

from . import critic, levels, rulebook, taste, tricks

PREROLL = 4.0          # dj_engine.js PREROLL: the incoming deck runs muted this long before a mix (s)
MAX_CUES = 8           # hot-cue pads on a CDJ-3000 (S hardware)
PHRASE = 8             # bars (S research 3.2: jump by whole phrases)
EDGE_BARS = tricks.EDGE_BARS
LOUD, QUIET = critic.LOUD, critic.QUIET

HARDCORE_WORDS = ("hardcore", "harcore", "gabber", "hardstyle", "uptempo", "terror", "frenchcore", "thunderdome")
HARDCORE_BPM = 160.0   # hard tracks from this tempo on are mixed the hardcore way (rulebook.PRO "hardcore")
FAST = ("hardcore", "hard_techno")

# ── the shares, per style (chance a fitting spot gets the move, before the phase scale) ──
# Double drop: share of the fitting bass swaps.
DOUBLE_DROP = {
    "hardcore": (0.6, "M setstats 2: 3 of 21 Thunderdome transitions (14%); bass swaps are 33% (rulebook.PRO); "
                      "the share is set so plans land near it under the showpiece spacing (test_plan_stats_rates_per_genre)"),
    "techno": (0.35, "M setstats 2: 1 of 19 Awakenings transitions (5%); bass swaps 21%; the share is set so plans land near it"),
    "hard_techno": (0.1, "M setstats 2: 0 of 5 Brutalismus transitions (13 min, a hint); E"),
    "dnb": (0.6, "S TR 2.10: 2-5 double drops an hour; share E"),
    "house_edm": (0.2, "E research 5.2: festival main stage double drops"),
}
# Bars both tracks play before the drop (their builds; tried in this order) and together after it.
DOUBLE_DROP_BARS = {
    "hardcore": ((16, 8), 8),   # M setstats 3: long hardcore blends, incoming bass held out ~20 bars; S/E research 3.3: 8-16 together
    "techno": ((8, 16), 16),    # S TR 2.10: up to 32 bars locked; E 16
    "hard_techno": ((8,), 8),   # E
    "dnb": ((8, 16), 8),        # E research 3.3
    "house_edm": ((8,), 8),     # E
}
DOUBLE_DROP_SLACK = 0.15        # "not worse": the critic's score may fall at most one rulebook place (critic: 0.15)
DOUBLE_DROP_TEMPO_GAP = 3.0      # % (E research 3.3)
DOUBLE_DROP_FIRST = 0.35         # share of the set before the first one (E research 5.3: hold back the strongest)
# Per style where the measured sets say otherwise. Hardcore runs ~40 transitions an hour, wall to wall
# at the peak, with double drops in 3 of 21 transitions (~32 min): about one every 10 minutes, so the
# general 8-minute showpiece gap and holding back the first third would keep them at half that (M setstats).
DOUBLE_DROP_FIRST_STYLE = {"hardcore": 0.1, "dnb": 0.2}             # M setstats 2 (hardcore); dnb E
DOUBLE_DROP_GAP_MIN = {"hardcore": 4.0, "dnb": 5.0}                 # minutes at the peak; M setstats 2 / E
# Keys a double drop accepts: rulebook.key_class "ok" (same, relative, adjacent). Hardcore drops are
# kick and distorted-kick bass with little held harmony, so "near" (a boost, a diagonal, or a key the
# analysis did not find) is played too; a clash never (S research 3.3, M setstats: 3 of 21 at any key).
DOUBLE_DROP_KEYS = {"hardcore": ("ok", "near")}
BASS_OWNER_DB = 2.0              # the outgoing keeps the bass for half the double drop when this much stronger (S musicianwave, value E)
GRID_MIN = 0.5                   # grid_confidence for a double drop or a converted cut (E, as rulebook.MIN_CONF)

# Quick cuts: share of the fitting cuts and chops (fast styles only; techno 0 of 19 measured).
QUICK_CUT = {
    "hardcore": (0.65, "M setstats 3: back-and-forth cuts in 5 of 21 transitions (24%); cuts and chops ~60%, "
                      "never two in a row: the share is set so plans land near it"),
    "hard_techno": (0.3, "M setstats 3: 1 of 5 Brutalismus transitions, a hint"),
}
QUICK_TEMPO_GAP = rulebook.HARD_MATCH_GAP    # a cut becomes a beat-matched chop only within this gap (M)

# Beat jumps: share of the fitting tracks (E: no published rates; research 3.2 sources the move).
EXTEND = {"techno": 0.12, "hard_techno": 0.1, "hardcore": 0.08, "house": 0.06, "house_edm": 0.1, "dnb": 0.08,
          "pop": 0.05}           # E (S pioneer: EDM DJs and UK garage rearrange with beat jumps and loops)
EXTEND_MAX_PLAY = 240.0          # s: a track already played this long is not made longer (E)
SKIP_BREAKDOWN = {"hardcore": 0.35, "hard_techno": 0.3, "techno": 0.15}   # at the peak only (S RBMA: Limewax pushes on,
SKIP_MIN_BARS = 16               # Hixxy: crowds wait in breakdowns; E shares); a breakdown at least this long
JUGGLE = {"hiphop": 0.15, "pop": 0.06, "latin_club": 0.08}    # E (research 3.1: 1-3 an hour, open format up to 6)
JUGGLES_PER_HOUR = 3             # S research 3.1 (max 1-3 per hour)
JUMPS_PER_HOUR = 4               # extend + skip (E)
# Juggle patterns: (cue, beats) stays over the last bar of a phrase; cue 0 the hook word, 1 two beats on.
JUGGLE_PATTERNS = {
    "repeat": ((0, 2), (0, 1), (0, 1)),          # "1 . 1 1": the word, then twice on the beat (S crossfader pro methods)
    "call": ((0, 1), (1, 1), (0, 1), (1, 1)),    # call and answer of two words (S DJ EZ: hot cues "like a piano")
    "triple": ((0, 1), (0, 1), (0, 1), (1, 1)),  # E
}


def move_style(track):
    """The style the moves follow: rulebook.track_style, with the hardcore tracks
    (gabber, hardcore playlists or 160+ bpm hard tracks) and EDM house apart."""
    playlist = str(track.get("playlist") or "")
    bpm = track.get("bpm_work") or track.get("bpm")
    style = rulebook.track_style(playlist, bpm)
    words = playlist.lower().replace("_", " ")
    if style == "hard_techno" and (any(w in words for w in HARDCORE_WORDS) or float(bpm or 0) >= HARDCORE_BPM):
        return "hardcore"
    if style == "house" and any(w in words for w in tricks.EDM_WORDS):
        return "house_edm"
    return style


def _pair_style(a, b):
    sa, sb = move_style(a), move_style(b)
    if sa == sb:
        return sa
    if {sa, sb} <= {"hardcore", "hard_techno"}:
        return "hardcore"
    return rulebook.pair_style(rulebook.track_style(a.get("playlist"), a.get("bpm")),
                               rulebook.track_style(b.get("playlist"), b.get("bpm")))


def _scale(phase):
    """The phase's share of a move: none in calm phases (contract 4.3)."""
    e = phase.get("energy")
    if e is not None and e < rulebook.CALM_ENERGY:
        return 0.0
    name = str(phase.get("name") or "").lower()
    if name in taste.PHASE_SCALE:
        return taste.PHASE_SCALE[name]
    if e is None:
        return 0.8
    return 1.0 if e >= rulebook.PEAK_ENERGY else 0.7


def _bar(track):
    return float(track.get("bar_seconds") or 2.0)


def _downs(track):
    downs = rulebook._energy_downbeats(track)
    return [float(x) for x in downs] if downs else None


def _real_beats(track):
    """The analysed beats (None without them: juggles need real beats)."""
    if not (track.get("beats") or track.get("beats_json")):
        return None
    b = levels.beats_of(track)
    return [float(x) for x in b] if len(b) else None


def _t(track, k):
    """File second of bar k: an analysed downbeat (energy and downbeats agree)."""
    return float(rulebook.bar_time(track, k))


def _r(x):
    return round(float(x), 6)


def set_at(ctx, i, file_t):
    """Set seconds at which track i plays file second `file_t`: ctx.set_time with a
    juggle's jumps counted together (tricks.jump_shift)."""
    t = ctx.tracks[i]
    return (float(t.get("set_time") or 0.0) + float(file_t) - float(t.get("play_from") or 0.0)
            + tricks.jump_shift(t, float(file_t)))


# ── hot cues ─────────────────────────────────────────────────────────────
CUE_ORDER = ("drop", "break", "build", "vocal", "hook", "intro", "outro")    # kept first when over MAX_CUES


def place_cues(track, entry, hooks=None, vocals=None):
    """Hot cues for one track, from the analysis: [{id, at, kind}] in file seconds,
    sorted, at most MAX_CUES, inside the part that plays. Drops, breakdowns and the
    builds before drops on downbeats (critic.sections), vocal entries and hooks on
    beats, the mix-in and the mix-out."""
    play_from = float(entry.get("play_from") or 0.0)
    mix_out = float(entry.get("mix_out") or track.get("duration") or 0.0)
    found = []
    if track.get("bar_energy") and _downs(track):
        s = critic.sections(track)
        for r in s["rises"]:
            found.append(("drop", _t(track, r)))
            if r - PHRASE >= 0 and critic.level(track, r - PHRASE) < LOUD:
                found.append(("build", _t(track, r - PHRASE)))
        for f in s["falls"]:
            found.append(("break", _t(track, f)))
    beats = _real_beats(track) or []

    def on_beat(t):
        return min(beats, key=lambda b: abs(b - t)) if beats else None
    tid = track.get("track_id")
    for a, _b in sorted((vocals or {}).get(tid, track.get("vocals") or []) or [])[:2]:
        b = on_beat(float(a))
        if b is not None:
            found.append(("vocal", b))
    for h in (hooks or {}).get(tid, [])[:2]:
        b = on_beat(float(h["start"]))
        if b is not None:
            found.append(("hook", b))
    found.append(("intro", play_from))
    found.append(("outro", mix_out))
    found = [(k, t) for k, t in found if play_from - 1e-6 <= t <= mix_out + 1e-6]
    keep = []
    for kind in CUE_ORDER:
        for k, t in found:
            if k == kind and len(keep) < MAX_CUES and all(abs(t - u) > 0.05 for _, u in keep):
                keep.append((k, t))
    keep.sort(key=lambda x: x[1])
    counter, cues = {}, []
    for k, t in keep:
        counter[k] = counter.get(k, 0) + 1
        cues.append({"id": f"{k}{counter[k]}", "at": _r(t), "kind": k})
    return cues


# ── beat jumps ───────────────────────────────────────────────────────────
def jump_limit(track, entry):
    """The last file second a jump may start at or land on: PREROLL + 4 beats, and a
    bar of room, before the mix (the engine refuses later ones)."""
    return float(entry.get("mix_out") or 0.0) - PREROLL - 2 * _bar(track)


def _vocal_line_at(track, t, hooks, vocals):
    """True when a known vocal runs into file second t (a jump would land mid-line)."""
    return tricks.vocal_in(track, t - _bar(track) / 4, t - 0.01, hooks, vocals) is True


def _extend(track, entry, rng, share, style, hooks, vocals):
    """Jump back L bars inside a loud section, from the latest phrase downbeat before the mix."""
    if not track.get("bar_energy") or not _downs(track) or rng.random() >= share:
        return None
    play_from, mix_out = float(entry.get("play_from") or 0.0), float(entry.get("mix_out") or 0.0)
    if mix_out - play_from > EXTEND_MAX_PLAY:
        return None
    L = PHRASE if style in FAST else 2 * PHRASE
    s, e = critic.sections(track), track["bar_energy"]
    k_lo = rulebook.bar_index(track, play_from) + EDGE_BARS
    limit = jump_limit(track, entry)
    best = None
    for r in s["rises"]:
        end = next((f for f in s["falls"] if f > r), len(e))
        for k in range(r + L, min(end, len(e) - 1) + 1, PHRASE):
            if k - L < k_lo or _t(track, k) > limit or any(e[j] < LOUD for j in range(k - L, k)):
                continue
            if _vocal_line_at(track, _t(track, k - L), hooks, vocals):
                continue
            best = k if best is None or k > best else best
    if best is None:
        return None
    return {"at": _r(_t(track, best)), "to": _r(_t(track, best - L)), "bars": -L, "kind": "extend", "cue": None,
            "why": f"extends the groove: jumps back {L} bars on the phrase"}


def _skip(track, entry, rng, share, hooks, vocals):
    """Cut a long breakdown short at the peak: from its first bar to its last 8 bars."""
    if not track.get("bar_energy") or not _downs(track) or rng.random() >= share:
        return None
    s = critic.sections(track)
    k_lo = rulebook.bar_index(track, float(entry.get("play_from") or 0.0)) + EDGE_BARS
    limit = jump_limit(track, entry)
    for f in s["falls"]:
        r = next((x for x in s["rises"] if x > f), None)
        if r is None or f < k_lo or r - f < SKIP_MIN_BARS or (r - f) % PHRASE or _t(track, r) > limit:
            continue
        to_k = r - PHRASE
        if _vocal_line_at(track, _t(track, to_k), hooks, vocals):
            continue
        return {"at": _r(_t(track, f)), "to": _r(_t(track, to_k)), "bars": to_k - f, "kind": "skip", "cue": None,
                "why": f"cuts the {r - f}-bar breakdown to its last {PHRASE} bars: the peak goes on"}
    return None


def _juggle(track, entry, rng, share, hooks, group):
    """Cue juggling over the last bar of a phrase: a hook word (or the half phrase's
    one) replayed in a beat pattern, landing on the next phrase where it would be
    anyway. Returns the group's jumps in the order they play, or None."""
    beats, downs = _real_beats(track), _downs(track)
    if not beats or not downs or not track.get("bar_energy") or rng.random() >= share:
        return None
    s = critic.sections(track)
    k_lo = rulebook.bar_index(track, float(entry.get("play_from") or 0.0)) + EDGE_BARS
    limit = jump_limit(track, entry)
    ends = sorted(set(s["rises"]) | set(s["falls"]) | {f + 1 for f in s["fills"]})
    hook_list = (hooks or {}).get(track.get("track_id"), [])
    for P in ends:
        if P - 5 < k_lo or _t(track, P) > limit or critic.level(track, P - 1) < LOUD:
            continue
        b0 = _t(track, P - 1)
        j0 = min(range(len(beats)), key=lambda j: abs(beats[j] - b0))
        if abs(beats[j0] - b0) > 0.02 or j0 + 4 >= len(beats):
            continue
        cue_t, cue_kind = _t(track, P - 5), "phrase"          # the one of the bar four bars back
        for h in hook_list:
            if _t(track, P - 9) <= float(h["start"]) <= b0 - _bar(track):
                cue_t, cue_kind = float(h["start"]), "hook"
                break
        jc = min(range(len(beats)), key=lambda j: abs(beats[j] - cue_t))
        if jc + 4 > j0:
            continue
        name = rng.choice(sorted(JUGGLE_PATTERNS))
        cues = (jc, jc + 2)
        jumps, pos = [], j0                         # pos: the beat index the deck is at
        for cue, stay in JUGGLE_PATTERNS[name]:
            jumps.append({"at": _r(beats[pos]), "to": _r(beats[cues[cue]]), "beats": cues[cue] - pos,
                          "kind": "juggle", "cue": f"{cue_kind}{cue + 1}", "group": group})
            pos = cues[cue] + stay
        jumps.append({"at": _r(beats[pos]), "to": _r(beats[j0 + 4]), "beats": j0 + 4 - pos, "kind": "juggle",
                      "cue": "next", "group": group})
        jumps[0]["why"] = f"{name} juggle of the {cue_kind} cue over the phrase's last bar"
        return jumps
    return None


def sort_jumps(jumps):
    """In play order: by `at`, a juggle's jumps together, in their own order, at its first jump."""
    heads = {}
    for j in jumps:
        if j.get("group") and j["group"] not in heads:
            heads[j["group"]] = float(j["at"])
    order = sorted(enumerate(jumps), key=lambda x: (heads.get(x[1].get("group"), float(x[1]["at"])), x[0]))
    return [j for _, j in order]


# ── transitions: double drops and quick cuts ─────────────────────────────
def _grid_ok(track):
    g = track.get("grid_confidence")
    return g is None or float(g) >= GRID_MIN


def _drop_bass_db(track, r, bars):
    """The track's low band over its drop (bars r .. r + bars), dB (levels.powers)."""
    L = levels.powers(track)[1]
    b0 = levels.beat_index(track, _t(track, r))
    part = L[b0:b0 + 4 * bars] if len(L) else []
    return float(10 * np.log10(max(float(np.mean(part)), 1e-12))) if len(part) else -90.0


def rise_only(res):
    """levels.checks faults, with a step up (a drop landing) not counted: only dips count."""
    f = set(res["faults"])
    if "step" in f and res["step_min"] >= -levels.STEP_DB:
        f.discard("step")
    if "bass" in f and res["bass_min"] >= -levels.BASS_STEP_DB:
        f.discard("bass")
    return f


def double_drop_score(out, inc, bars, start, entry, swap_at, style, N):
    """critic.critique of the re-placed bass swap, minus the notes it cannot know are
    meant: the outgoing dropping back in on the drop bar (that is the move), the level
    rising on the drop (two drops landing; a dip still counts), and the outgoing leaving
    in its groove after the bars together (research 3.3: "then cut A on the next phrase")."""
    score, notes = critic.critique(out, inc, "bass_swap", bars, start, entry, swap_at, style)
    res = levels.checks(out, inc, "bass_swap", bars, start, entry, swap_at)
    score += critic.LEVEL_STEP * len(set(res["faults"]) - rise_only(res))
    sw = int(round(bars * swap_at))
    if f"outgoing drops back in at bar {N} of the mix" in notes:
        score += critic.OUT_COMES_BACK if N < sw else critic.OUT_COMES_BACK / 2
    if "outgoing taken away at full energy: the mix-out is heard" in notes:
        ends = set(critic.sections(out)["rises"]) | set(critic.sections(out)["falls"])
        ko = rulebook.bar_index(out, start)
        score += critic.CUTAWAY_PHRASE if any(abs(ko + bars - e) <= 1 for e in ends) else critic.CUTAWAY
    if any(n.startswith(critic.MID_GROOVE_NOTE) for n in notes):
        score += critic.LEVEL_STEP      # v9: the same, as the structure rule says it (critic.mid_groove)
    # the notes keep what is still a fault: a step up on the drop and the outgoing back on the drop bar are the move
    meant = set(res["faults"]) - rise_only(res)
    notes = [n for n in notes if n != f"outgoing drops back in at bar {N} of the mix"
             and not n.startswith(critic.MID_GROOVE_NOTE)
             and not ("step" in meant and n.startswith("level step +"))
             and not ("bass" in meant and n.startswith("bass step +"))]
    return round(score, 3), notes


def _double_drop(ctx, i, style):
    """The bass swap out of track i re-placed as a double drop, or None."""
    entry, nxt = ctx.tracks[i], ctx.tracks[i + 1]
    tr = entry.get("transition") or {}
    out, inc = ctx.sequence[i], ctx.sequence[i + 1]
    if tr.get("technique") != "bass_swap" or tr.get("shape") or not out.get("bar_energy") or not inc.get("bar_energy"):
        return None
    if not (_downs(out) and _downs(inc) and _grid_ok(out) and _grid_ok(inc)):
        return None
    if not out.get("bpm") or abs(float(inc["bpm"]) - float(out["bpm"])) / float(out["bpm"]) * 100 > DOUBLE_DROP_TEMPO_GAP:
        return None
    if rulebook.key_class(out.get("camelot"), inc.get("camelot")) not in DOUBLE_DROP_KEYS.get(style, ("ok",)):
        return None
    Ns, M = DOUBLE_DROP_BARS[style]
    pstyle = rulebook.pair_style(rulebook.track_style(out.get("playlist"), out.get("bpm")),
                                 rulebook.track_style(inc.get("playlist"), inc.get("bpm")))
    old_bars, old_entry = int(tr.get("bars") or 16), float(nxt["play_from"])
    mix_out_o = float(entry["mix_out"])
    old_swap = float((tr.get("fx") or {}).get("swap_at") or 0.5)
    old = critic.critique(out, inc, "bass_swap", old_bars, mix_out_o, old_entry, old_swap, pstyle)[0]
    lv_old = rise_only(levels.checks(out, inc, "bass_swap", old_bars, mix_out_o, old_entry, old_swap))
    for N in Ns:
        found = _double_drop_at(out, inc, entry, nxt, N, M, pstyle, old, lv_old)
        if found:
            return found
    return None


def _double_drop_at(out, inc, entry, nxt, N, M, pstyle, old, lv_old):
    """The double drop with N bars of both builds, or None (critic or levels say worse)."""
    B = N + M
    eo, ei = out["bar_energy"], inc["bar_energy"]
    play_from_o, mix_out_o = float(entry["play_from"]), float(entry["mix_out"])
    k_po, k_mix = rulebook.bar_index(out, play_from_o), rulebook.bar_index(out, mix_out_o)
    so, si = critic.sections(out)["rises"], critic.sections(inc)["rises"]
    outs = [r for r in so if r - N >= k_po + EDGE_BARS and k_mix - 32 <= r - N <= k_mix + 32 and r + M + 1 <= len(eo)
            and critic.level(out, r - 1) < LOUD]
    lo_in = max(float(inc.get("mix_in") or 0.0), 2.0)
    k_min_in = rulebook.bar_index(inc, lo_in)
    if _t(inc, k_min_in) < lo_in - 1e-6:
        k_min_in += 1
    in_end = float(nxt.get("mix_out") or inc.get("duration") or 0.0)
    ins = [r for r in si if r - N >= k_min_in and r + M <= len(ei) and _t(inc, r + M + PHRASE) <= in_end + 1e-6
           and critic.level(inc, r - 1) < LOUD]
    if not outs or not ins:
        return None
    r_i = ins[0]
    for r_o in sorted(outs, key=lambda r: abs(r - N - k_mix)):
        start, entry_t = _t(out, r_o - N), _t(inc, r_i - N)
        owner_out = _drop_bass_db(out, r_o, M) - _drop_bass_db(inc, r_i, M) >= BASS_OWNER_DB
        sw = N + (M // 2 if owner_out else 0)
        swap_at = round(sw / B, 4)
        new, notes = double_drop_score(out, inc, B, start, entry_t, swap_at, pstyle, N)
        lv_new = rise_only(levels.checks(out, inc, "bass_swap", B, start, entry_t, swap_at))
        if new < old - DOUBLE_DROP_SLACK or not lv_new <= lv_old or lv_new & {"hole", "silence", "clash"}:
            continue
        return {"start": start, "entry": entry_t, "bars": B, "N": N, "swap_at": swap_at,
                "owner": "out" if owner_out else "in", "score": new, "old": old, "notes": notes}
    return None


def _quick_cut(ctx, i, rng):
    """fx.chop on a chop, or a cut made a beat-matched double / quick cut, or None."""
    entry, nxt = ctx.tracks[i], ctx.tracks[i + 1]
    tr = entry.get("transition") or {}
    out, inc = ctx.sequence[i], ctx.sequence[i + 1]
    tech = tr.get("technique")
    if tech not in ("chop", "cut") or (tr.get("fx") or {}).get("chop"):
        return None
    if tech == "cut" and rulebook.far_key_clash(out.get("camelot"), inc.get("camelot")):
        return None             # a cut into a far key clash stays a cut, never a chop (rulebook.far_key_clash)
    start, entry_t, bars = float(entry["mix_out"]), float(nxt["play_from"]), int(tr.get("bars") or 1)
    if tech == "cut":
        if not (_downs(out) and _downs(inc) and _grid_ok(out) and _grid_ok(inc) and out.get("bpm")):
            return None
        if abs(float(inc["bpm"]) - float(out["bpm"])) / float(out["bpm"]) * 100 > QUICK_TEMPO_GAP:
            return None
        pat = rng.choice(("double", "quick"))
        bars = 1 if pat == "double" else 2
        ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry_t)
        if abs(_t(out, ko) - start) > 0.02 or abs(_t(inc, ki) - entry_t) > 0.02 or ki - bars < 0:
            return None
        if ko - bars < rulebook.bar_index(out, float(entry["play_from"])) + EDGE_BARS:
            return None
        start, entry_t = _t(out, ko - bars), _t(inc, ki - bars)
        if entry_t < float(inc.get("mix_in") or 0.0) - 1e-6:
            return None
    else:
        pat = rng.choice(("double", "quick")) if bars >= 2 else "double"
    if out.get("bar_energy") and inc.get("bar_energy"):
        res = levels.checks(out, inc, "chop", bars, start, entry_t, chop=pat)
        if set(res["faults"]) & {"hole", "silence", "clash", "dip"}:
            return None
    return {"bars": bars, "start": start, "entry": entry_t, "chop": pat, "from": tech}


def _showpiece_ok(i, when, last, total, phase, slack=0.0, style=None, hot=False):
    """Showpiece spacing (contract 4.3): not before DOUBLE_DROP_FIRST of the set, 8
    minutes after the last at the peak (15 elsewhere), 2 tracks apart; hardcore and dnb
    from their own tables (DOUBLE_DROP_FIRST_STYLE, DOUBLE_DROP_GAP_MIN). `slack`: seconds
    a re-placement may still move it (a first, cheap look)."""
    first = DOUBLE_DROP_FIRST_STYLE.get(style, DOUBLE_DROP_FIRST)
    if hot:                                    # HOOK(B2, front density): a hot start shows from early on
        first = min(first, taste.HOT_FIRST_SHOWPIECE)
    if total and when + slack < first * total:
        return False
    if last is None:
        return True
    calm = (phase.get("energy") or 0.0) < rulebook.PEAK_ENERGY
    gap = (taste.SHOWPIECE_MIN_GAP_MIN_CALM if calm else DOUBLE_DROP_GAP_MIN.get(style, taste.SHOWPIECE_MIN_GAP_MIN)) * 60
    return when + slack - last[0] >= gap and i - last[1] >= taste.SHOWPIECE_MIN_GAP_TRACKS


def _retime(tracks):
    from . import perform        # perform imports this module: at call time only
    perform.retime(tracks)


def _set_len(tracks):
    if not tracks:
        return 0.0
    last = tracks[-1]
    return float(last.get("set_time") or 0.0) + float(last.get("mix_out") or 0.0) - float(last.get("play_from") or 0.0)


MIN_SOUNDING = 60.0     # s a record still sounds after a skip cuts its breakdown short (set flow: no 20 s plays)


def _sounds_long_enough(entry, jump):
    """True when the record still plays MIN_SOUNDING seconds with this jump added (a skip
    jumps forward: the record plays shorter, and the set times after it move up)."""
    from . import perform        # perform imports this module: at call time only
    play = float(entry.get("mix_out") or 0.0) - float(entry.get("play_from") or 0.0)
    return play + perform.jump_shift({"jumps": (entry.get("jumps") or []) + [jump]}) >= MIN_SOUNDING


def _clear(ctx, i, jumps):
    """True when the jumps keep clear of what was booked on the track's deck before."""
    track = ctx.sequence[i]
    lo = min(min(float(j["at"]), float(j["to"])) for j in jumps)
    hi = max(max(float(j["at"]), float(j["to"])) for j in jumps)
    t0, t1 = set_at(ctx, i, lo) - _bar(track), set_at(ctx, i, hi) + _bar(track)
    return not ctx.ledger.overlapping(t0, t1, f"t{i}")


def plan_moves(ctx):
    """Walking the set in time, double drops and quick cuts on the transitions, then
    cues on every track (on the final mix points), then beat jumps and juggles. Writes the
    tracks' cues/jumps and the transitions' shape/drop_beat/fx, books every move on
    the ledger (ref {"move": True}) and returns a count dict."""
    n = min(len(ctx.tracks), len(ctx.sequence))
    counts = {}
    if not n:
        return counts

    def add(k, v=1):
        counts[k] = counts.get(k, 0) + v
    rng = ctx.rng("moves")
    total = _set_len(ctx.tracks)
    last_show, last_quick = None, -9
    hot = taste.starts_hot(ctx.event)         # HOOK(B2, front density)
    for i in range(n - 1):
        entry, tr = ctx.tracks[i], ctx.tracks[i].get("transition")
        if not tr:
            continue
        out, inc = ctx.sequence[i], ctx.sequence[i + 1]
        style, phase = _pair_style(out, inc), ctx.phase(i)
        scale = _scale(phase)
        if not scale:
            continue
        when = float(entry.get("set_time") or 0.0) + float(entry["mix_out"]) - float(entry["play_from"])
        share = DOUBLE_DROP.get(style, (0.0,))[0] * scale
        if share and tr.get("technique") == "bass_swap" and _showpiece_ok(i, when, last_show, total, phase, 120.0, style, hot) \
                and rng.random() < share:
            dd = _double_drop(ctx, i, style)
            if dd and not _showpiece_ok(i, set_at(ctx, i, dd["start"]), last_show, total, phase, style=style, hot=hot):
                dd = None                     # its re-placed start comes too close to the last showpiece
            if dd:
                entry["mix_out"], ctx.tracks[i + 1]["play_from"] = _r(dd["start"]), _r(dd["entry"])
                tr.update(bars=dd["bars"], shape="double_drop", drop_beat=4 * dd["N"])
                tr["fx"] = dict(tr.get("fx") or {}, swap_at=dd["swap_at"])
                tr["critic"] = {"score": dd["score"], "notes": dd["notes"][:6]}
                entry.setdefault("reasons", []).append(
                    f"double drop: both drops on bar {dd['N']} of the mix, the "
                    + ("outgoing keeps the bass, then it switches" if dd["owner"] == "out"
                       else "incoming takes the bass on the drop"))
                _retime(ctx.tracks)
                t0 = set_at(ctx, i, dd["start"])
                for deck in (i, i + 1):
                    ctx.ledger.add(t0, t0 + dd["bars"] * _bar(out), f"t{deck}", "double_drop", "layer", big=True,
                                   loud=True, track=deck, ref={"move": True})
                last_show = (t0, i)
                add("double_drop")
                continue
        share = QUICK_CUT.get(style, (0.0,))[0] * scale
        if share and tr.get("technique") in ("cut", "chop") and i - last_quick > 1 and rng.random() < share:
            qc = _quick_cut(ctx, i, rng)
            if qc:
                entry["mix_out"], ctx.tracks[i + 1]["play_from"] = _r(qc["start"]), _r(qc["entry"])
                tr.update(technique="chop", bars=qc["bars"])
                if qc["from"] == "cut":
                    tr["tempo"] = round(float(out["bpm"]), 2)
                tr["fx"] = dict(tr.get("fx") or {}, chop=qc["chop"])
                entry.setdefault("reasons", []).append(
                    "double cut: the incoming for a beat on the one, back, then for good" if qc["chop"] == "double"
                    else "quick cuts back and forth (2, then 1 beat) into the incoming")
                _retime(ctx.tracks)
                t0 = set_at(ctx, i, qc["start"])
                ctx.ledger.add(t0, t0 + qc["bars"] * _bar(out), f"t{i}", "quick_cut", "cut", track=i, ref={"move": True})
                last_quick = i
                add("quick_cut")
    # cues once the transitions are final (a double drop or quick cut moves mix_out and play_from)
    for i in range(n):
        cues = place_cues(ctx.sequence[i], ctx.tracks[i], ctx.hooks, ctx.vocals)
        if cues:
            ctx.tracks[i]["cues"] = cues
            add("cues", len(cues))
    jumps_at, juggles_at = [], []
    for i in range(n):
        track, entry = ctx.sequence[i], ctx.tracks[i]
        phase = ctx.phase(i)
        scale = _scale(phase)
        if not scale:
            continue
        style = move_style(track)
        peak = (phase.get("energy") or 0.0) >= rulebook.PEAK_ENERGY
        start = float(entry.get("set_time") or 0.0)
        found = None
        if len([t for t in jumps_at if start - t < 3600]) < JUMPS_PER_HOUR:
            if peak and style in SKIP_BREAKDOWN:
                found = _skip(track, entry, rng, SKIP_BREAKDOWN[style] * scale, ctx.hooks, ctx.vocals)
            if not found and style in EXTEND:
                found = _extend(track, entry, rng, EXTEND[style] * scale, style, ctx.hooks, ctx.vocals)
        if found and _clear(ctx, i, [found]) and _sounds_long_enough(entry, found):
            t0 = set_at(ctx, i, found["at"])
            entry.setdefault("reasons", []).append(found.pop("why"))
            entry["jumps"] = sort_jumps((entry.get("jumps") or []) + [found])
            ctx.ledger.add(t0 - 2 * _bar(track), t0 + _bar(track), f"t{i}", found["kind"], "jump", track=i,
                           ref={"move": True})
            jumps_at.append(t0)
            add(found["kind"])
            _retime(ctx.tracks)
        if style in JUGGLE and len([t for t in juggles_at if start - t < 3600]) < JUGGLES_PER_HOUR:
            jj = _juggle(track, entry, rng, JUGGLE[style] * scale, ctx.hooks, f"J{i}")
            if jj and _clear(ctx, i, jj):
                t0 = set_at(ctx, i, min(float(j["to"]) for j in jj))     # before the jumps go in (set_time counts them)
                t1 = set_at(ctx, i, float(jj[0]["at"])) + _bar(track)
                entry.setdefault("reasons", []).append(jj[0].pop("why"))
                entry["jumps"] = sort_jumps((entry.get("jumps") or []) + jj)
                ctx.ledger.add(t0 - _bar(track), t1, f"t{i}", "juggle", "jump", big=True, track=i, ref={"move": True})
                juggles_at.append(t0)
                add("juggle")
                _retime(ctx.tracks)
    return counts


# ── the checks (contract 4.4, moves) ─────────────────────────────────────
def _on(values, t, tol=1e-4):
    return any(abs(v - t) <= tol for v in values)


def _jump_fault(ctx, i, j):
    track, entry = ctx.sequence[i], ctx.tracks[i]
    at, to = float(j["at"]), float(j["to"])
    grid = (_real_beats(track) if j.get("kind") == "juggle" else _downs(track)) or []
    if not (_on(grid, at) and _on(grid, to)):
        return "JUMP_OFF_GRID: not on the grid"
    if max(at, to) > jump_limit(track, entry):
        return "JUMP_INTO_MIX: too close to the mix"
    if j.get("kind") in ("extend", "skip") and (rulebook.bar_index(track, at) - rulebook.bar_index(track, to)) % PHRASE:
        return "JUMP_OFF_PHRASE: not by whole phrases"
    bar = _bar(track)
    head = next((x for x in entry.get("jumps") or [] if j.get("group") and x.get("group") == j["group"]), j)
    when = set_at(ctx, i, float(head["at"]))          # the moment the jump (or its juggle) starts
    t0, t1 = when - bar, when + (2 if j.get("group") else 1) * bar
    other = [s for s in ctx.ledger.overlapping(t0, t1, f"t{i}")
             if not (s.ref and s.ref.get("move")) and s.kind not in ("double_drop", "quick_cut")]
    return f"JUMP_OVER_ITEM: over a {other[0].kind}" if other else None


def check(ctx):
    """The moves' critic rules: jumps on phrase downbeats (juggles on beats), clear of
    the next mix and of every other step's tricks and effects (else removed, a whole
    juggle at once); double drops aligned on one bar with one bassline; at most 2
    breakdown-led transitions in a row in the hard styles (a note); rewinds earned
    (unearned ones removed). Returns the notes."""
    notes, changed = [], False
    n = min(len(ctx.tracks), len(ctx.sequence))
    for i in range(n):
        entry = ctx.tracks[i]
        jumps = entry.get("jumps") or []
        bad_groups, keep = set(), []
        faults = [(j, _jump_fault(ctx, i, j)) for j in jumps]
        for j, bad in faults:
            if bad:
                notes.append(f"{bad} (track {i + 1}, {j.get('kind')} at {float(j['at']):.2f} s), removed")
                if j.get("group"):
                    bad_groups.add(j["group"])
        keep = [j for j, bad in faults if not bad and j.get("group") not in bad_groups]
        if len(keep) != len(jumps):
            changed = True
            if keep:
                entry["jumps"] = keep
            else:
                entry.pop("jumps", None)
    for i in range(n - 1):
        tr = ctx.tracks[i].get("transition") or {}
        if tr.get("shape") != "double_drop":
            continue
        out, inc = ctx.sequence[i], ctx.sequence[i + 1]
        N = int(tr.get("drop_beat") or 0) // 4
        ko = rulebook.bar_index(out, float(ctx.tracks[i]["mix_out"])) + N
        ki = rulebook.bar_index(inc, float(ctx.tracks[i + 1]["play_from"])) + N
        sw = critic.swap_bar(int(tr.get("bars") or 1), (tr.get("fx") or {}).get("swap_at"))
        if ko not in critic.sections(out)["rises"] or ki not in critic.sections(inc)["rises"]:
            notes.append(f"DOUBLE_DROP_OFF: the drops of tracks {i + 1} and {i + 2} are not both on bar {N}")
        if sw < N or tr.get("technique") != "bass_swap":
            notes.append(f"DOUBLE_DROP_BASS: two basslines into the drop (track {i + 1})")
    run = 0
    for i in range(n - 1):
        tr = ctx.tracks[i].get("transition") or {}
        led = tr.get("technique") in rulebook.BREAKDOWN_MOVES or tr.get("shape") == "double_drop"
        run = run + 1 if led else 0
        if _pair_style(ctx.sequence[i], ctx.sequence[i + 1]) in FAST and run > taste.BREAKDOWN_TRANSITIONS_IN_A_ROW:
            notes.append(f"BREAKDOWN_IN_A_ROW: {run} breakdown-led transitions in a row (track {i + 1})")
    notes.extend(_check_rewinds(ctx))
    if changed:
        _retime(ctx.tracks)
    return notes


def _check_rewinds(ctx):
    """Remove rewinds that are not earned (research 3.10) or over the hourly ceiling."""
    notes, peak, times = [], -1.0, []
    for i in range(min(len(ctx.tracks), len(ctx.sequence))):
        track, entry = ctx.sequence[i], ctx.tracks[i]
        rises = critic.sections(track)["rises"] if track.get("bar_energy") else []
        cap = taste.REWIND_PER_HOUR.get(rulebook.track_style(track.get("playlist"), track.get("bpm")), 0)
        keep = []
        for a in entry.get("tricks") or []:
            if a.get("name") != "rewind":
                keep.append(a)
                continue
            k = int(a.get("bar", rulebook.bar_index(track, float(a["at"])))) - tricks.REWIND_AFTER_BARS
            when = set_at(ctx, i, float(a["at"]))
            if not tricks.earned(track, k, rises, peak) or len([t for t in times if when - t < 3600]) >= cap:
                notes.append(f"REWIND_UNEARNED: track {i + 1} at {float(a['at']):.1f} s, removed")
                continue
            times.append(when)
            keep.append(a)
        if entry.get("tricks") is not None and len(keep) != len(entry["tricks"]):
            entry["tricks"] = keep
        if rises:
            k0 = rulebook.bar_index(track, float(entry.get("play_from") or 0.0))
            k1 = rulebook.bar_index(track, float(entry.get("mix_out") or 0.0))
            peak = max([peak] + [tricks.drop_strength(track, r) for r in rises if k0 <= r <= k1])
    return notes


# ── statistics (tests, perform_stats) ────────────────────────────────────
def plan_stats(tracks, sequence=None):
    """Per move style: tracks, transitions, seconds and the moves counted (double
    drops, quick cuts, jumps by kind, juggles, rewinds, cues), with per-hour and
    per-transition rates. `sequence`: the analysed tracks (else the plan's own)."""
    seq = sequence or tracks
    out = {}
    for i, entry in enumerate(tracks):
        if i >= len(seq):
            break
        st = out.setdefault(move_style(seq[i]), {"tracks": 0, "transitions": 0, "seconds": 0.0, "double_drop": 0,
                                                 "quick_cut": 0, "extend": 0, "skip": 0, "juggle": 0, "rewind": 0,
                                                 "cues": 0})
        st["tracks"] += 1
        st["seconds"] += float(entry.get("mix_out") or 0) - float(entry.get("play_from") or 0) + tricks.jump_shift(entry)
        st["cues"] += len(entry.get("cues") or [])
        groups = set()
        for j in entry.get("jumps") or []:
            if j.get("kind") == "juggle":
                groups.add(j.get("group"))
            elif j.get("kind") in ("extend", "skip"):
                st[j["kind"]] += 1
        st["juggle"] += len(groups)
        st["rewind"] += sum(1 for a in entry.get("tricks") or [] if a.get("name") == "rewind")
        tr = entry.get("transition")
        if tr and i + 1 < len(tracks):
            st["transitions"] += 1
            st["double_drop"] += tr.get("shape") == "double_drop"
            st["quick_cut"] += bool((tr.get("fx") or {}).get("chop"))
    for st in out.values():
        h = max(st["seconds"], 1.0) / 3600.0
        st["per_hour"] = {k: round(st[k] / h, 2) for k in ("double_drop", "quick_cut", "extend", "skip", "juggle", "rewind")}
        st["per_transition"] = {k: round(st[k] / max(1, st["transitions"]), 3) for k in ("double_drop", "quick_cut")}
    return out
