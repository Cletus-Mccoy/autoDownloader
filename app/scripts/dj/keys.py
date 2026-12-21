"""Key shifts, energy key changes, tempo ramps and acapella keys (dj-perform-contract.md sections 3
and 4; owner: the acapella and key builder, B6). Step 1 of perform.place, before everything that
depends on the final keys (layers, acapellas).

What a pro does, and so what this step does (research 3.6-3.9):
- **Key shift to fix a clash.** Pick a compatible track first (the planner does); shift only the
  incoming of a long melodic overlap whose keys clash, by one semitone, and only when that makes the
  two keys same, relative or adjacent. Never on a deck stretched more than 6%. The plan field is
  tracks[i]["key_shift"] (the engine sets it while the deck is still muted).
- **Energy key change.** A semitone up (Camelot +7) or a whole tone up (+2) lifts a set, used
  sparingly: at most 2 an hour, only at a lift (a rising peak, or the last track), only at a cut or a
  short blend (8 bars or less), only in styles where a key lift is part of the language (pop, trance,
  house, disco and the like). Two forms: the incoming of a short mix enters a semitone up
  (key_shift +1, heard as the lift), or a heard key move of +1 on the drop after a breakdown
  (tracks[i]["key_moves"]). A +2 / +7 the planner picked itself counts in the hour too.
- **Tempo ramps between genres.** The engine glides the outgoing deck into the mix tempo and the
  incoming back to its own tempo after it (dj_core outgoingRate/driftRate).
  tracks[i]["transition"]["tempo_ramp"] says how fast the incoming goes home after a mix between
  two styles: at most 2% a bar with one deck heard, in one-bar nudges, at least 8 (research 3.9:
  128 -> 150 in eight nudges over eight bars). Past 3% in hard styles the mix is a cut on the one,
  so nothing ramps there.
- **Acapellas** (helpers for the layering step): candidates from the stems hooks with their key
  shift (2 semitones allowed for an acapella over drums), and the LAYER dict for deck D: up to 16
  bars (two passes of an 8-bar hook), gated in on the phrase one and out on its last beat,
  high-passed.

Every number carries its research section and mark: S sourced, M measured, E estimated.
"""

import re

from . import rulebook

# ── limits ───────────────────────────────────────────────────────────────
KEY_SHIFT_MAX = 1                 # semitones; research 3.7 "about +-1 to 2 safe" (S), 1 for whole tracks (E)
KEY_SHIFT_MAX_ACAPELLA = 2        # an acapella over drums only; research 3.6/3.7 (S "a semitone or two")
MAX_STRETCH_FOR_SHIFT = 6.0       # % tempo stretch above which a deck is never key-shifted (contract 4.4, E)
EFFECTIVE_STRETCH_MAX = 8.0       # % the stretcher works at with the shift: |rate / 2^(st/12) - 1|. Measured on 2 real
                                  # tracks (dj_pitch_test ?file): kicks <= 0.16 ms off up to 8.4%; one beat 5.4 ms at 9.3% (M)
LONG_OVERLAP_BARS = 16            # a clash is fixed only under an overlap this long; research 3.7 (E)
NEAR_OVERLAP_BARS = 32            # 'near' keys (diagonal, unknown...) only under the longest blends (E)
ENERGY_BOOST_PER_HOUR = 2         # research 3.8 "sparingly" (S), value (E); taste energy_boost_per_hour
ENERGY_MIN_GAP_S = 20 * 60        # two key lifts at least this far apart (E, from <= 2 an hour)
ENERGY_MAX_BLEND_BARS = 8         # a lift only at a cut or a blend this short; research 3.8 (E)
ENERGY_EDGE_BARS = 16             # a heard key move this far from the mix-in end and from mix_out (E)
TEMPO_RAMP_PCT_SOLO = 2.0         # % a bar with one deck heard: 128 -> 150 in 8 nudges / 8 bars (S crossfader)
TEMPO_RAMP_MIN_PCT = 2.0          # below this the engine's own 8-bar drift is right (dj_core driftBarsFor, M)
HARD_CUT_PCT = 3.0                # hard styles: a tempo step over 3% is a cut on the one (M HARD_MATCH_GAP)
ACAPELLA_MAX_BARS = 16            # lead decision 2026-12-21 (two passes of an 8-bar hook)
ACAPELLA_PASSES = 2               # research 3.6 "1-2 vocal phrases (8-16 bars)" (S/E)
ACAPELLA_HP_HZ = 140              # research 3.6 "HP the vocal at 120-150 Hz" (E)
ACAPELLA_GAIN_DB = -3.0           # vocal peaks 1-2 dB over the bed's mids, the bed's mids at -3 (research 3.6, E)
ACAPELLA_GATE_BEATS = 0.25        # in and out ramps: a 1/16 note, no click, still on the one (E)
ACAPELLA_MAX_GAP = 6.0            # % tempo an acapella may be stretched (as tricks.MAX_HOOK_GAP, E)

# Styles where a heard key lift is part of the music's language (research 3.8, E): the last-chorus
# semitone up of pop, trance lifts, house and disco vocal lifts. Not techno, hard styles, hip hop or
# dnb: there a key change is no event, or it fights the bassline.
KEY_LIFT_STYLES = ("pop", "trance", "house", "disco", "funk_soul", "latin_club", "afro", "songs")
# Styles never key-shifted: no beat-matched overlaps, or live instruments a shift would only colour.
NO_SHIFT_STYLES = ("classical", "jazz", "ambient", "latin_live", "country", "rock", "metal_punk")
# Techniques with no shared musical overlap (cuts, breakdown moves, accents): no clash to fix.
NO_OVERLAP = tuple(rulebook.NO_GRID)

# Tricks that play a track's audio as read from the file (dj_tricks.js renders them ahead): on a
# key-shifted deck they would sound in the old key. An acapella takes the shift (opts.semitones,
# HOOK(B6)); the others make the check drop the shift (the tricks stay, the shift was only a fix).
PITCHED_READS = ("loop_roll", "pitch_roll", "slicer", "vocal_chop", "word_cut", "censor", "acapella")

_RANK = {"same": 0, "relative": 0, "adjacent": 1, "boost": 2, "diagonal": 2, "unknown": 3, "clash": 4}


# ── the Camelot wheel ────────────────────────────────────────────────────
def _parse(code):
    m = re.fullmatch(r"\s*(\d{1,2})([ABab])\s*", str(code or ""))
    if not m or not 1 <= int(m.group(1)) <= 12:
        return None
    return int(m.group(1)), m.group(2).upper()


def camelot_after(key, st):
    """The Camelot key of `key` moved by `st` whole semitones: a semitone is 7 steps on the wheel (one
    step is a fifth, 7 semitones), the letter stays. None for an unknown key or a fraction."""
    k = _parse(key)
    if not k or st is None or int(st) != st:
        return None
    n, letter = k
    return f"{(n - 1 + 7 * int(st)) % 12 + 1}{letter}"


def shift_for(a, b, max_st=KEY_SHIFT_MAX):
    """Semitones to shift key b so it sits well against key a: 0 when they already mix (same,
    relative, adjacent); else the smallest shift (|st| <= max_st) that makes them same, relative or
    adjacent, same/relative first; None when nothing in reach fixes it (or a key is unknown)."""
    if rulebook.key_class(a, b) == "ok":
        return 0
    if not _parse(a) or not _parse(b):
        return None
    best = None
    for st in range(-max_st, max_st + 1):
        if not st:
            continue
        moved = camelot_after(b, st)
        if rulebook.key_class(a, moved) != "ok":
            continue
        cand = (_RANK[rulebook.key_relation(a, moved)], abs(st), -st)
        if best is None or cand < best[0]:
            best = (cand, st)
    return best[1] if best else None


def total_shift(track, at=None):
    """The shift (semitones) the track plays at file second `at` (None: at its end): key_shift, then
    each key_move from its `at` on."""
    st = track.get("key_shift") or 0
    for m in sorted(track.get("key_moves") or [], key=lambda m: m.get("at", 0)):
        if at is None or m.get("at", 0) <= at:
            st = m.get("st", st)
    return st


def heard_key(track, at=None):
    """The Camelot key a listener hears from this track (its own key moved by its shift)."""
    return camelot_after(track.get("camelot"), total_shift(track, at)) or track.get("camelot")


# ── tempo ramps ──────────────────────────────────────────────────────────
def tempo_ramp(out_bpm, in_bpm, tempo, technique, hard=False):
    """How the incoming goes back to its own tempo after a mix at `tempo`, or None when the engine's
    default is right (a cut, a small stretch, or a hard-style jump that is cut on the one). The ramp
    is whole one-bar nudges of at most TEMPO_RAMP_PCT_SOLO, at least 8 and at most 16 of them."""
    try:
        out_bpm, in_bpm, tempo = float(out_bpm), float(in_bpm), float(tempo)
    except (TypeError, ValueError):
        return None
    if not (out_bpm > 0 and in_bpm > 0 and tempo > 0):
        return None
    jump = abs(in_bpm / out_bpm - 1) * 100
    if technique in NO_OVERLAP or (hard and jump > HARD_CUT_PCT):
        return None
    in_pct = abs(tempo / in_bpm - 1) * 100
    if in_pct < TEMPO_RAMP_MIN_PCT:
        return None
    bars = max(8, min(16, int(-(-in_pct // TEMPO_RAMP_PCT_SOLO))))
    return {"from": round(out_bpm, 2), "mix": round(tempo, 2), "to": round(in_bpm, 2), "in_pct": round(in_pct, 2),
            "bars": bars, "pct_per_bar": round(in_pct / bars, 2), "method": "nudges_after_mix",
            "why": f"{round(tempo)} -> {round(in_bpm)} bpm in {bars} one-bar nudges once the outgoing is gone"}


# ── acapellas (for the layering step) ────────────────────────────────────
def _hook_bars(hook):
    try:
        beats = (float(hook["end"]) - float(hook["start"])) * float(hook["bpm"]) / 60.0
    except (KeyError, TypeError, ValueError):
        return 0
    for bars in (8, 4, 2, 1):
        if beats >= bars * 4 - 0.25:
            return bars
    return 0


def acapella_candidates(host, hooks, max_gap=ACAPELLA_MAX_GAP, host_key=None, over_drums=True, exclude=()):
    """Hooks that can be sung over `host` (a plan track), best first: [{"hook", "track_id",
    "key_shift", "gap", "bars", "passes", "relation"}]. Tempo within `max_gap` % (key lock stretches
    it); key same/relative/adjacent after a shift of at most KEY_SHIFT_MAX (KEY_SHIFT_MAX_ACAPELLA
    over drums). Unknown keys stay out: an off-key acapella "usually sounds terrible" (research 3.6, S)."""
    key = host_key or heard_key(host)
    bpm = _num(host.get("bpm"))
    if not bpm or not _parse(key):
        return []
    limit = KEY_SHIFT_MAX_ACAPELLA if over_drums else KEY_SHIFT_MAX
    out = []
    for tid, items in (hooks or {}).items():
        if tid == host.get("track_id") or tid in exclude:
            continue
        for h in items or []:
            hbpm = _num(h.get("bpm"))
            if not hbpm:
                continue
            gap = abs(hbpm / bpm - 1) * 100
            hkey = h.get("camelot") or h.get("key")
            st = shift_for(key, hkey, limit) if gap <= max_gap else None
            bars = _hook_bars(h)
            if st is None or not bars:
                continue
            out.append({"hook": h, "track_id": tid, "key_shift": st, "gap": round(gap, 2), "bars": bars,
                        "passes": max(1, min(ACAPELLA_PASSES, ACAPELLA_MAX_BARS // bars)),
                        "relation": rulebook.key_relation(key, camelot_after(hkey, st))})
    out.sort(key=lambda c: (abs(c["key_shift"]), _RANK.get(c["relation"], 5), c["gap"], -c["bars"] * c["passes"],
                            str(c["track_id"])))
    return out


def acapella_layer(cand, at, bar_seconds, lid="A1", deck="D", passes=None):
    """The LAYER dict (contract section 3) of an acapella phrase from host file second `at` (a phrase
    one): the hook whole, `passes` times (two 8-bar passes = 16 bars at most), key-shifted,
    high-passed, its lows cut, gated in on the one and out on the last beat with 1/16-note ramps."""
    h = cand["hook"]
    hb = max(1, int(cand["bars"]))
    passes = max(1, min(passes or cand.get("passes") or 1, ACAPELLA_MAX_BARS // hb))
    bars, g = hb * passes, ACAPELLA_GATE_BEATS
    beats = 4 * bars
    st = int(cand.get("key_shift") or 0)
    return {
        "id": lid, "deck": deck, "kind": "hook", "role": "acapella",
        "source": {"track_id": cand["track_id"], "from": 0.0 if h.get("file") else round(_num(h.get("start")), 3),
                   "file": h.get("file"), "bpm": round(_num(h.get("bpm")), 2), "bars": hb},
        "at": round(float(at), 3), "until": round(float(at) + bars * float(bar_seconds), 3),
        "loop": {"bars": hb} if passes > 1 else None,
        "gain_db": ACAPELLA_GAIN_DB, "eq": {"low": -26, "mid": 0, "high": 0}, "hp": ACAPELLA_HP_HZ,
        "auto": [[0, "fader", 0, "step"], [g, "fader", 1, "lin"], [beats - g, "fader", 1, "hold"], [beats, "fader", 0, "lin"]],
        "key_shift": st, "effects": [],
        "why": (f"acapella of {cand['track_id']} for {bars} bars ({passes} pass{'es' if passes > 1 else ''})"
                + (f", {st:+d} st to sit {cand.get('relation')} with the bed" if st else "")),
    }


# ── the step ─────────────────────────────────────────────────────────────
def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _style(ctx, i):
    try:
        return ctx.style(i)
    except Exception:      # noqa: BLE001  (a track without playlist or tempo)
        return "other"


def _phase(ctx, i):
    try:
        return ctx.phase(i) or {}
    except Exception:      # noqa: BLE001
        return {}


def _energy(ctx, i):
    return _num(_phase(ctx, i).get("energy"), 0.5)


def _lift(ctx, i):
    """Track i starts at a lift moment: a peak whose energy rose from the previous track's, or the
    last track of the set at a peak."""
    e = _energy(ctx, i)
    if e < rulebook.PEAK_ENERGY:
        return False
    return i == len(ctx.tracks) - 1 or (i > 0 and e - _energy(ctx, i - 1) >= 0.05)


def _stretch_pct(transition, inc):
    bpm = _num(inc.get("bpm"), 0.0)
    if not transition or bpm <= 0:
        return 0.0
    return abs(_num(transition.get("tempo"), bpm) / bpm - 1) * 100


def _effective_pct(transition, inc, st):
    """% the stretcher really stretches the incoming in the mix with a shift of st: |rate / f - 1|."""
    bpm = _num(inc.get("bpm"), 0.0)
    rate = _num((transition or {}).get("tempo"), bpm) / bpm if bpm > 0 else 1.0
    return abs(rate / 2 ** (st / 12.0) - 1) * 100


def _best_fix(a, b, transition, inc):
    """The shift (+-1) that makes keys a and b mix, the better relation first, then the gentler
    stretch; None when no shift in reach fixes it within EFFECTIVE_STRETCH_MAX."""
    opts = []
    for st in (-KEY_SHIFT_MAX, KEY_SHIFT_MAX):
        moved = camelot_after(b, st)
        if moved and rulebook.key_class(a, moved) == "ok" and _effective_pct(transition, inc, st) <= EFFECTIVE_STRETCH_MAX:
            opts.append((_RANK[rulebook.key_relation(a, moved)], _effective_pct(transition, inc, st), st))
    return min(opts)[2] if opts else None


def _overlap_bars(transition):
    if not transition or transition.get("technique") in NO_OVERLAP:
        return 0
    return int(_num(transition.get("bars")))


def _room_for_lift(lifts, t):
    """At most ENERGY_BOOST_PER_HOUR lifts in any hour, ENERGY_MIN_GAP_S apart."""
    if any(abs(t - x) < ENERGY_MIN_GAP_S for x in lifts):
        return False
    return sum(1 for x in lifts if abs(t - x) < 3600) < ENERGY_BOOST_PER_HOUR


def _drop_after_break(ctx, i):
    """File second of the downbeat where track i drops back in after a breakdown, inside its solo
    part (ENERGY_EDGE_BARS clear of the mix-in end and of mix_out), or None."""
    from . import critic
    seq = ctx.sequence[i] if i < len(ctx.sequence) else None
    t = ctx.tracks[i]
    downs = (seq or {}).get("downbeats") or []
    if not downs:
        return None
    bar = _num(t.get("bar_seconds") or seq.get("bar_seconds")) or 240.0 / max(1.0, _num(t.get("bpm"), 120.0))
    prev = ctx.tracks[i - 1].get("transition") if i > 0 else None
    lo = _num(t.get("play_from")) + (_num(prev.get("bars")) if prev else 0) * bar + ENERGY_EDGE_BARS * bar
    hi = _num(t.get("mix_out")) - ENERGY_EDGE_BARS * bar
    sec = critic.sections(seq)
    for k in sec.get("rises") or []:
        if k < len(downs) and lo <= downs[k] <= hi and any(4 <= k - f <= 32 for f in sec.get("falls") or []):
            return float(downs[k])
    return None


def plan_keys(ctx):
    """Step 1 of perform.place: key_shift on incomings whose long overlap clashes (fixed by one
    semitone), energy key lifts at lift moments (<= 2 an hour), tempo ramps after mixes between two
    styles. Writes tracks[i]["key_shift"], ["key_moves"], ["key_heard"] and, on transitions,
    ["key_fix"] and ["tempo_ramp"]. Returns the counts."""
    tracks = ctx.tracks
    counts = {"shift": 0, "lift": 0, "move": 0, "ramp": 0}
    lifts = []          # set seconds of key lifts: the planner's own +2 / +7 picks at short mixes, then ours
    for i in range(1, len(tracks)):
        out, inc = tracks[i - 1], tracks[i]
        if (rulebook.key_relation(out.get("camelot"), inc.get("camelot")) == "boost"
                and _overlap_bars(out.get("transition")) <= ENERGY_MAX_BLEND_BARS):
            lifts.append(_num(inc.get("set_time")))
    for i in range(1, len(tracks)):
        out, inc = tracks[i - 1], tracks[i]
        tr = out.get("transition")
        if not tr:
            continue
        style = _style(ctx, i)
        a, b = heard_key(out), inc.get("camelot")
        overlap, stretch, cls = _overlap_bars(tr), _stretch_pct(tr, inc), rulebook.key_class(a, b)
        if style in NO_SHIFT_STYLES or stretch > MAX_STRETCH_FOR_SHIFT:
            continue
        # 1. a clash under a long melodic overlap: one semitone, when that fixes it
        if (cls == "clash" and overlap >= LONG_OVERLAP_BARS) or (cls == "near" and overlap >= NEAR_OVERLAP_BARS):
            st = _best_fix(a, b, tr, inc)
            if st:
                inc["key_shift"] = st
                tr["key_fix"] = {"st": st, "from": rulebook.key_relation(a, b), "to": rulebook.key_relation(a, camelot_after(b, st))}
                counts["shift"] += 1
            continue
        # 2. an energy lift: the incoming of a cut or short blend enters a semitone up at a lift moment
        t_in = _num(inc.get("set_time"))
        if (style in KEY_LIFT_STYLES and overlap <= ENERGY_MAX_BLEND_BARS and _lift(ctx, i)
                and _effective_pct(tr, inc, 1) <= EFFECTIVE_STRETCH_MAX
                and rulebook.key_relation(a, b) in ("same", "relative") and _room_for_lift(lifts, t_in)):
            nxt = tracks[i + 1] if i + 1 < len(tracks) else None
            lifted = camelot_after(b, 1)
            if nxt is None or (_RANK[rulebook.key_relation(lifted, nxt.get("camelot"))]
                               <= _RANK[rulebook.key_relation(b, nxt.get("camelot"))]):
                inc["key_shift"] = 1
                tr["key_fix"] = {"st": 1, "from": rulebook.key_relation(a, b), "to": rulebook.key_relation(a, lifted), "lift": True}
                lifts.append(t_in)
                counts["lift"] += 1
    # 3. heard key moves: +1 on the drop after a breakdown, at a peak, in a lifting style
    for i, t in enumerate(tracks):
        if t.get("key_shift") or t.get("key_moves") or _style(ctx, i) not in KEY_LIFT_STYLES or _energy(ctx, i) < rulebook.PEAK_ENERGY:
            continue
        prev = tracks[i - 1].get("transition") if i > 0 else None
        if prev and _stretch_pct(prev, t) > MAX_STRETCH_FOR_SHIFT:
            continue
        at = _drop_after_break(ctx, i)
        if at is None:
            continue
        t_at = ctx.set_time(i, at)
        if not _room_for_lift(lifts, t_at):
            continue
        nxt = tracks[i + 1] if i + 1 < len(tracks) else None
        if nxt is not None and _overlap_bars(t.get("transition")) > ENERGY_MAX_BLEND_BARS:
            # the next long mix must not get worse in the new key
            if (_RANK[rulebook.key_relation(camelot_after(t.get("camelot"), 1) or "", heard_key(nxt))]
                    > _RANK[rulebook.key_relation(t.get("camelot"), heard_key(nxt))]):
                continue
        t["key_moves"] = [{"at": round(at, 3), "st": 1, "why": "energy lift: a semitone up on the drop after the breakdown"}]
        ctx.ledger.add(t_at, t_at + 1.0, f"t{i}", "key_move", "key", big=True, track=i, ref=t["key_moves"][0])
        lifts.append(t_at)
        counts["move"] += 1
    # 4. the key each shifted track is heard in (layers, view), and tempo ramps between styles
    for i, t in enumerate(tracks):
        if t.get("key_shift") or t.get("key_moves"):
            t["key_heard"] = heard_key(t)
        tr = t.get("transition")
        if tr and i + 1 < len(tracks) and _style(ctx, i) != _style(ctx, i + 1):
            ramp = tempo_ramp(t.get("bpm"), tracks[i + 1].get("bpm"), tr.get("tempo"), tr.get("technique"),
                              hard=bool(_phase(ctx, i + 1).get("hard")))
            if ramp:
                tr["tempo_ramp"] = ramp
                counts["ramp"] += 1
    return {k: v for k, v in counts.items() if v}


def _tricks_vs_keys(ctx, notes):
    """Tricks placed after this step that read a track's audio (PITCHED_READS) must sound in the key
    that track is heard in: an acapella gets the shift of the deck it is sung over (key_shift on the
    trick); any other such trick on a shifted track, or over a shifted incoming, drops the shift."""
    tracks = ctx.tracks

    def drop(i, why):
        t = tracks[i]
        if t.get("key_shift"):
            notes.append(f"KEY_SHIFT_TRICK: shift on {t.get('track_id')} removed ({why})")
            t.pop("key_shift", None)
            if i > 0 and tracks[i - 1].get("transition"):
                tracks[i - 1]["transition"].pop("key_fix", None)

    for i, t in enumerate(tracks):
        moves = sorted(t.get("key_moves") or [], key=lambda m: _num(m.get("at")))
        for a in t.get("tricks") or []:                       # in-track: the track's own audio
            if a.get("name") not in PITCHED_READS:
                continue
            if t.get("key_shift"):
                drop(i, f"{a.get('name')} at {a.get('at')} reads it unshifted")
            if moves and any(_num(m.get("at")) <= _num(a.get("at")) for m in moves):
                notes.append(f"KEY_MOVE_TRICK: move on {t.get('track_id')} removed ({a.get('name')} after it)")
                t.pop("key_moves", None)
                moves = []
        tr = t.get("transition")
        if not tr or i + 1 >= len(tracks):
            continue
        inc = tracks[i + 1]
        for a in tr.get("tricks") or []:
            name = a.get("name")
            if name not in PITCHED_READS:
                continue
            s_in, s_out = inc.get("key_shift") or 0, total_shift(t)
            if name == "acapella":                             # the out's hook sung over the incoming
                if s_in:
                    a["key_shift"] = s_in
                continue
            if s_in:
                drop(i + 1, f"{name} in the mix into it")
            if s_out:
                drop(i, f"{name} in the mix out of it")


def check(ctx):
    """The keys rules (contract 4.4): |shift| <= 1, none on the first track or on a deck stretched
    over 6%, heard key moves only on a downbeat at a peak, <= 2 key lifts an hour (the first in an
    hour stay); tricks that read a shifted track's audio (an acapella takes the shift). Removes what
    breaks a hard limit; returns the notes."""
    notes, lifts = [], []
    _tricks_vs_keys(ctx, notes)
    for i, t in enumerate(ctx.tracks):
        prev = ctx.tracks[i - 1].get("transition") if i > 0 else None
        st = t.get("key_shift") or 0
        if st:
            stretch = _stretch_pct(prev, t)
            if (abs(st) > KEY_SHIFT_MAX or not prev or stretch > MAX_STRETCH_FOR_SHIFT
                    or _effective_pct(prev, t, st) > EFFECTIVE_STRETCH_MAX + 1e-9):
                notes.append(f"KEY_SHIFT: shift {st} on {t.get('track_id')} removed "
                             f"({'stretched %.1f%%' % stretch if stretch > MAX_STRETCH_FOR_SHIFT else 'over the limit or no mix in'})")
                t.pop("key_shift", None)
                if prev:
                    prev.pop("key_fix", None)
            elif (prev.get("key_fix") or {}).get("lift"):
                if not _room_for_lift(lifts, _num(t.get("set_time"))):
                    notes.append(f"KEY_LIFTS: lift on {t.get('track_id')} removed (more than {ENERGY_BOOST_PER_HOUR} an hour)")
                    t.pop("key_shift", None)
                    prev.pop("key_fix", None)
                else:
                    lifts.append(_num(t.get("set_time")))
        seq = ctx.sequence[i] if i < len(ctx.sequence) else {}
        downs = (seq or {}).get("downbeats") or []
        kept = []
        for m in t.get("key_moves") or []:
            at = _num(m.get("at"), -1.0)
            on_one = not downs or any(abs(at - d) < 0.01 for d in downs)
            t_at = ctx.set_time(i, at)
            if abs(_num(m.get("st"))) > KEY_SHIFT_MAX or not on_one or _energy(ctx, i) < rulebook.PEAK_ENERGY:
                notes.append(f"KEY_MOVE: move at {at} on {t.get('track_id')} removed (not on a downbeat at a peak, or over 1 st)")
            elif not _room_for_lift(lifts, t_at):
                notes.append(f"KEY_LIFTS: move at {at} on {t.get('track_id')} removed (more than {ENERGY_BOOST_PER_HOUR} an hour)")
            else:
                kept.append(m)
                lifts.append(t_at)
        if kept:
            t["key_moves"] = kept
        else:
            t.pop("key_moves", None)
        if t.get("key_shift") or t.get("key_moves"):
            t["key_heard"] = heard_key(t)
        else:
            t.pop("key_heard", None)
    return notes
