"""The transition critic: listens to a planned transition the way a DJ would.

choose_transition places each move the rulebook allows (grids, room, intros);
the critic then judges every placement from the two tracks' bar energy and
gives it a score (0 = nothing to say, minus = a fault, plus = a pro touch) and
plain notes. The planner adds the score to the rulebook's order, so a move that
would sound wrong loses to the next one, and among the placements of one move
(earlier or later start, another entry) the one that sounds right wins.

What it checks (app/docs/dj-rulebook.md, section 9):
- the outgoing is left at the end of a section, never a few bars after its drop
  or a re-entry from a breakdown, and it does not come back from (or fall into)
  a breakdown inside the mix by accident;
- the incoming's drop lands on a phrase of the outgoing (bar 0, 8, 16 ... of the
  mix, best on the swap point or the mix end): "drop on the one";
- the heard level over the mix: no hole (two quiet parts), not two full tracks
  without EQ for long, and the incoming has its groove when the outgoing is gone;
- the key: a clash only with moves that hide it (short swap, chop, filter, cut);
- the bar lengths around the mix are even (a jumpy grid flams).

It also finds the beatless parts (breakdowns, pads, vocal intros) that the
breakdown moves use (breakdown_spots). Pure functions on track dicts; the
sections are cached on the track ("_critic").
"""
import math

from . import rulebook

LOUD = 0.75          # bar energy (1.0 = the track's loud level) from which a bar is groove
QUIET = 0.5          # under this a bar has no kick or bass worth the name: a breakdown, an intro
JUMP = 0.3           # 4-bar mean before vs after a bar changing this much: a section boundary
HOLE = 0.45          # the heard level under this inside a mix: a hole
FULL = 0.85          # both decks over this without EQ: two full tracks at once
SECTION_AGREE = 0.5  # share of boundaries on one place of the 8-bar count that makes it the track's count
UNEVEN = 0.04        # a bar this much longer or shorter than its neighbours: an uneven grid

# What each fault costs and each pro touch gains (one place in the rulebook's order is 0.15).
LEFT_AFTER_DROP = 0.6       # mix starts under 4 bars after the outgoing's drop / re-entry
LEFT_SOON = 0.3             # ... under 8 bars after it
OUT_COMES_BACK = 0.5        # the outgoing drops back in from a breakdown inside the mix
OUT_FALLS = 0.3             # the outgoing falls into a breakdown inside the mix, incoming still quiet
DROP_OFF_PHRASE = 0.4       # the incoming's drop lands off the outgoing's phrase
DROP_NEAR = 0.1             # ... one bar off (within the analysis' precision)
DROP_HALF = 0.15            # ... on a 4-bar half phrase
DROP_ON_ONE = 0.15          # the drop lands on the swap point or the mix end
SECTION_END = 0.1           # the mix ends where the outgoing's section ends
CUTAWAY = 0.35              # a blend-type mix takes the outgoing away mid-groove at full energy
CUTAWAY_PHRASE = 0.1        # ... at full energy, but on the end of its section
AUDIBLE_NO_DROP = 0.3       # a cut or chop that does not land on the incoming's groove
HOLE_BAR = 0.12             # per bar of hole (at most HOLE_MAX)
HOLE_MAX = 0.6
TWO_FULL = 0.3              # two full tracks without EQ over 8 bars or more
NO_GROOVE_AFTER = 0.4       # the outgoing is gone, the incoming still in its intro
KEY_CLASH_LONG = 0.4        # a clash under a blend or a swap of 16+ bars
KEY_CLASH_SHORT = 0.15      # a clash under an 8-bar swap
KEY_NEAR_LONG = 0.15        # a near key under 32+ bars
PHRASE_OFF = 0.25           # a deck's section boundary near the mix is off the mix's 8-bar grid
PHRASE_NEAR = 0.1           # ... one bar or half a phrase off
VOCAL_BAR = 0.15            # per bar of vocal over vocal past the first (vocal styles)
VOCAL_MAX = 0.75
VOCAL_STYLES = ("hiphop", "pop", "funk_soul", "reggae", "latin_club", "afro")
PHRASE_32 = 0.05            # the mix starts on the outgoing's 32-bar count
PHRASE_16 = 0.03            # ... on its 16-bar count
STRETCH_GAP = 5.0           # beat-matched over a tempo gap past this %:
STRETCH = 0.2               # ... costs this much
UNEVEN_BARS = 0.3           # per deck with uneven bars around the mix

EQ_MOVES = ("bass_swap", "loop_bass", "filter", "chop")     # one bassline at a time
BLENDS = ("blend", "loop_blend")
BREAKDOWN_MOVES = ("breakdown_swap", "drop_in")
HIDES_CLASH = ("chop", "filter", "cut", "drop_in", "echo_out", "echo_throw", "spinback", "brake",
               "scratch_in", "reverb_wash", "segue")


def _mean(values, a, b):
    part = values[max(0, a):max(0, b)]
    return sum(part) / len(part) if part else None


def sections(track):
    """{'rises': [...], 'falls': [...], 'fills': [...]}: bar indices into bar_energy
    where the track drops in (quiet -> groove), falls into a breakdown or outro
    (groove -> quiet), and single-bar fills (a dip of one bar that marks a phrase
    end; the bar after it starts a phrase). Empty without bar energy."""
    cached = track.get("_critic")
    energy = track.get("bar_energy") or []
    if cached is not None and cached.get("n") == len(energy):
        return cached
    rises, falls, fills = [], [], []
    n = len(energy)
    for k in range(1, n):
        before, after = _mean(energy, k - 4, k), _mean(energy, k, k + 4)
        if before is None or after is None:
            continue
        step = energy[k] - energy[k - 1]
        if after - before >= JUMP and after >= LOUD and step >= JUMP:
            rises.append((k, step))
        elif before - after >= JUMP and after < QUIET + 0.1 and step <= -JUMP:
            falls.append((k, -step))
    for k in range(1, n - 1):         # a dip of one or two bars between groove bars
        if energy[k - 1] < LOUD or energy[k] >= energy[k - 1] - JUMP:
            continue
        if energy[k + 1] >= LOUD:
            fills.append(k)
        elif k + 2 < n and energy[k + 1] < LOUD and energy[k + 2] >= LOUD:
            fills.append(k + 1)

    def strongest(found):           # one boundary per 3 bars: the sharpest step
        out = []
        for k, step in found:
            if out and k - out[-1][0] < 3:
                if step > out[-1][1]:
                    out[-1] = (k, step)
                continue
            out.append((k, step))
        return [k for k, _ in out]
    rises, falls = strongest(rises), strongest(falls)
    # A build often ends in one loud bar (a snare roll) and a breakdown often starts
    # after one gap bar: by level alone such a boundary reads one bar early. When most
    # boundaries of the track share one place in the 8-bar count, a boundary one bar
    # off that place moves onto it.
    marks = [m for m in rises + falls if m < n - 4]      # not the track's own end
    if len(marks) >= 3:
        counts = [sum(1 for m in marks if m % 8 == r) for r in range(8)]
        home = max(range(8), key=lambda r: counts[r])
        if counts[home] >= SECTION_AGREE * len(marks):
            def snap(m):
                if m >= n - 4:
                    return m
                return m + 1 if (m + 1) % 8 == home else m - 1 if (m - 1) % 8 == home else m
            rises, falls = [snap(m) for m in rises], [snap(m) for m in falls]
    result = {"n": n, "rises": rises, "falls": falls, "fills": fills}
    track["_critic"] = result
    return result


def level(track, k):
    energy = track.get("bar_energy") or []
    return float(energy[k]) if 0 <= k < len(energy) else 0.0


def _gains(technique, bars, i, swap_at):
    """(outgoing gain, incoming gain) the ear gets in mix bar i: equal-power for
    blends, a bass swap's cut low end as 0.7 of the level."""
    x = (i + 0.5) / max(1, bars)
    if technique in ("bass_swap", "loop_bass"):
        if x < swap_at:
            return 1.0, 0.7
        return 0.7 * max(0.0, 1 - (x - swap_at) / max(1e-6, 1 - swap_at)), 1.0
    if technique == "chop":
        return 0.8, 0.8
    return math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)


# ── what the master sounds like, bar by bar ─────────────────────────────
# The engine's knob curves (dj_core.js techniqueCurves) as levels per mix bar:
# (fader, low band on 0..1, mids and highs 0..1) for each deck. bar_energy is a
# bar's level against the track's loud level, and the decks' trims (replay gain)
# bring two tracks' loud levels together, so two decks' bars can be summed.
BASS_SHARE = 0.5     # share of a groove bar's power in its low band (kick and bass)
STEP_DB = 2.5        # the master's level moving more than this from one bar to the next: a heard step
BASS_STEP_DB = 6.0   # the low band moving more than this: a bass cutaway
HOLE_DB = 6.0        # a bar this far under the level before the mix: a hole (2 beats of silence or more)
LEVEL_STEP = 0.4     # what a level step, a bass step or a hole costs (each kind once)
DELIBERATE = ("cut", "drop_in", "echo_out", "echo_throw", "spinback", "brake", "scratch_in", "reverb_wash",
              "segue", "breakdown_swap")


def _eqp_up(f):
    return math.sin(min(1.0, max(0.0, f)) * math.pi / 2)


def knobs(technique, bars, i, swap_at=0.5):
    """((fader, low, rest) of the outgoing, (fader, low, rest) of the incoming) in
    mix bar i (0..bars-1), as the engine's curves (bar-centre values)."""
    B = max(1, int(bars))
    x = i + 0.5
    mid = swap_bar(B, swap_at)
    q = max(1, round(B / 4))
    if technique in ("bass_swap",):
        fin = _eqp_up(x / min(mid, q))
        if x < mid:
            return (1.0, 1.0, 1.0), (fin, 0.0, 1.0)
        f = (x - mid) / max(1e-6, B - mid)
        return (math.cos(f * math.pi / 2), 0.0, 1.0 - 0.8 * f), (1.0, 1.0, 1.0)
    if technique == "loop_bass":
        fin = _eqp_up(x / q)
        if x < mid:
            return (1.0, 1.0, 0.2), (fin, 0.0, 1.0)
        return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    if technique == "filter":
        fin = _eqp_up(x / q)
        fo = 1.0 if x < B - q else max(0.0, (B - x) / q)
        return (fo, 1.0 if x < mid else 0.0, max(0.1, 1 - x / B)), (fin, 0.0 if x < mid else 1.0, min(1.0, 0.3 + x / B))
    if technique == "chop":
        on_in = (i % 2 == 0) if i < B / 2 else None        # one bar each, then half a bar each
        if on_in is None:
            return (0.5 ** 0.5, 1.0, 1.0), (0.5 ** 0.5, 1.0, 1.0)     # half the bar each: half the power each
        return ((0.0, 1.0, 1.0), (1.0, 1.0, 1.0)) if on_in else ((1.0, 1.0, 1.0), (0.0, 1.0, 1.0))
    if technique in ("blend", "loop_blend"):
        fin = _eqp_up(x / max(1, round(B * 3 / 4)))
        fo = 1.0 if x < min(B - 1, q) else math.cos((x - min(B - 1, q)) / max(1e-6, B - min(B - 1, q)) * math.pi / 2)
        return (fo, 1.0 - x / B, 1.0), (fin, x / B, 1.0)
    return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)            # the no-grid moves: the incoming alone from the first downbeat


def swap_bar(bars, swap_at=0.5):
    """The mix bar of a bass swap's low swap: fx.swap_at of the mix on a whole bar
    (as the engine places it), else the middle."""
    B = max(1, int(bars))
    return min(B - 1, max(1, int(round(B * (swap_at if swap_at else 0.5))))) if B > 1 else 1


def swap_point(out, inc, bars, start, entry, bassless=False):
    """Where a bass swap should swap the lows, as a share of the mix: on the bar the
    outgoing drops its kick (a fall under QUIET) when that comes before the middle,
    else on the incoming's drop before the middle, else the middle. An outgoing
    without bass over the window swaps after a quarter."""
    B = max(1, int(bars))
    if B < 4 or not out.get("bar_energy"):
        return 0.25 if bassless else 0.5
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    half = swap_bar(B)
    fall = next((i for i in range(1, half) if level(out, ko + i) < QUIET <= level(out, ko + i - 1)), None)
    if fall is not None:
        return round(fall / B, 4)
    if bassless:
        return 0.25
    rise = drop_bar(inc, ki + 1, ki + half - 1) if inc.get("bar_energy") else None
    return round((rise - ki) / B, 4) if rise is not None else 0.5


def _power(level, fader, low, rest):
    p = level * level * fader * fader
    return p * (BASS_SHARE * low + (1 - BASS_SHARE) * rest), p * BASS_SHARE * low


def _db(p):
    return 10 * math.log10(max(p, 1e-6))


def level_curve(out, inc, technique, bars, start, entry, swap_at=0.5, looped=False):
    """Per bar from 2 bars before the mix to 4 after it: (bar, master dB, bass dB),
    bar 0 = the mix start; the outgoing alone before, the incoming alone after."""
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    B = max(1, int(bars)) if technique not in rulebook.NO_GRID or technique == "breakdown_swap" else 0
    loop = (_mean(out.get("bar_energy") or [], ko - 9, ko - 1) or 1.0) if looped else None
    rows = []
    for i in range(-2, B + 4):
        if i < 0:
            pa, pb = _power(level(out, ko + i), 1, 1, 1), (0.0, 0.0)
        elif i >= B:
            pa, pb = (0.0, 0.0), _power(level(inc, ki + i), 1, 1, 1)
        else:
            (fo, lo, ro), (fi, li, ri) = knobs(technique, B, i, swap_at)
            eo = loop if loop is not None else level(out, ko + i)
            pa, pb = _power(eo, fo, lo, ro), _power(level(inc, ki + i), fi, li, ri)
        rows.append((i, _db(pa[0] + pb[0]), _db(pa[1] + pb[1])))
    return rows


def level_faults(out, inc, technique, bars, start, entry, swap_at=0.5, looped=False):
    """[(kind, text)] for the level problems a listener hears: a step of more than
    STEP_DB between two bars, a bass step of more than BASS_STEP_DB, a hole of
    HOLE_DB under the level before the mix. Allowed on purpose: a deliberate move
    (cut, drop-in, echo, spinback ...) stepping UP onto the incoming's groove, and a
    rise in level into the incoming's drop."""
    rows = level_curve(out, inc, technique, bars, start, entry, swap_at, looped)
    ref = sum(r[1] for r in rows[:2]) / 2
    found = []
    worst = max(zip(rows, rows[1:]), key=lambda p: abs(p[1][1] - p[0][1]))
    step = worst[1][1] - worst[0][1]
    on_purpose = _rise_on_purpose(out, inc, technique, start, entry, worst[1][0], step)
    if abs(step) > STEP_DB and not on_purpose:
        found.append(("step", f"level step {step:+.1f} dB at bar {worst[1][0]} of the mix"))
    bass = max(zip(rows, rows[1:]), key=lambda p: abs(p[1][2] - p[0][2]))
    bstep = bass[1][2] - bass[0][2]
    if abs(bstep) > BASS_STEP_DB and not _rise_on_purpose(out, inc, technique, start, entry, bass[1][0], bstep):
        found.append(("bass", f"bass step {bstep:+.1f} dB at bar {bass[1][0]} of the mix"))
    if technique == "chop":
        # the half-bar flips: each half bar one deck alone, so the two decks' levels must match
        flips = _chop_flips(out, inc, bars, start, entry)
        if flips and abs(flips[0]) > STEP_DB and abs(flips[0]) > abs(step):
            found = [f for f in found if f[0] != "step"] + [("step", f"level step {flips[0]:+.1f} dB on a chop flip")]
        if flips and abs(flips[1]) > BASS_STEP_DB and not any(f[0] == "bass" for f in found):
            found.append(("bass", f"bass step {flips[1]:+.1f} dB on a chop flip"))
    holes = [r[0] for r in rows[2:] if r[1] < ref - HOLE_DB]
    if holes:
        found.append(("hole", f"hole of {len(holes)} bar(s) at bar {holes[0]} of the mix"))
    return found


def _rise_on_purpose(out, inc, technique, start, entry, i, step):
    """A rise of `step` dB onto mix bar i that is meant: a deliberate move, the
    outgoing's own fill-to-section on the first bar, or the incoming's own drop
    (a build-up landing) from the second bar on. Drops in level never are."""
    if step <= 0:
        return False
    if technique in DELIBERATE:
        return True
    if i == 0:
        return _own_rise(out, start, step)
    if i > 0:
        k = rulebook.bar_index(inc, entry) + i
        return critic_drop(inc, entry, i) or _db(level(inc, k) ** 2) - _db(level(inc, k - 1) ** 2) >= step - 1.0
    return False


def _own_rise(out, start, step):
    """True when a rise of `step` dB onto the mix's first bar is the outgoing's own
    (a fill or break before its section starts): the track as written, the
    incoming not heard yet."""
    ko = rulebook.bar_index(out, start)
    return _db(level(out, ko) ** 2) - _db(level(out, ko - 1) ** 2) >= step - 1.0


def _chop_flips(out, inc, bars, start, entry):
    """(largest master step, largest bass step) in dB between the two decks alone in
    the half-bar part of a chop (the second half of the mix)."""
    B = max(1, int(bars))
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    worst, bass = 0.0, 0.0
    for i in range(int(math.ceil(B / 2)), B):
        pa, pb = _power(level(out, ko + i), 1, 1, 1), _power(level(inc, ki + i), 1, 1, 1)
        d, db = _db(pb[0]) - _db(pa[0]), _db(pb[1]) - _db(pa[1])
        worst = d if abs(d) > abs(worst) else worst
        bass = db if abs(db) > abs(bass) else bass
    return worst, bass


def critic_drop(inc, entry, i):
    """True when mix bar i is where the incoming drops (a rise in its sections)."""
    return rulebook.bar_index(inc, entry) + i in set(sections(inc)["rises"]) if inc.get("bar_energy") else False


def _bar_lengths_even(track, k0, k1):
    downs = rulebook._energy_downbeats(track)
    if not downs:
        return True
    k0, k1 = max(1, k0), min(len(downs) - 1, k1)
    lengths = [downs[k] - downs[k - 1] for k in range(k0, k1 + 1)]
    if len(lengths) < 3:
        return True
    mid = sorted(lengths)[len(lengths) // 2]
    return all(abs(x / mid - 1) <= UNEVEN for x in lengths) if mid > 0 else True


def drop_bar(track, k_from, k_to):
    """The incoming's first drop (a rise) in bars [k_from, k_to], else None."""
    return next((k for k in sections(track)["rises"] if k_from <= k <= k_to), None)


def _vocal_part(track, t, outgoing):
    """True when time `t` is in the part of a vocal track where someone sings or raps:
    no vocal analysis yet, so between the intro and the outro (the incoming: from
    the end of its intro on)."""
    lo = float(track.get("intro_end") or 0.0)
    hi = float(track.get("outro_start") or track.get("mix_out") or track.get("duration") or 1e9) if outgoing else 1e9
    return lo + 0.01 < t < hi - 0.01 or (lo <= 0.01 and t < hi - 0.01)


def critique(out, inc, technique, bars, start, entry, swap_at=0.5, style=None):
    """(score, notes) for the move `technique` of `bars` bars starting at `start`
    (seconds in `out`) with `inc` entering at `entry`. (0.0, []) when either track
    has no bar energy: the critic says nothing it cannot hear."""
    if not out.get("bar_energy") or not inc.get("bar_energy"):
        return 0.0, []
    score, notes = 0.0, []
    so, si = sections(out), sections(inc)
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    bars = max(1, int(bars))
    overlap = technique not in rulebook.NO_GRID or technique == "breakdown_swap"
    span = bars if overlap else 0
    # a loop move plays the outgoing's last groove bars over the mix, not what follows
    looped = technique in ("loop_blend", "loop_bass")
    loop_level = (_mean(out["bar_energy"], ko - 9, ko - 1) or 1.0) if looped else None

    def out_level(i):
        return loop_level if looped else level(out, ko + i)
    # 1. where the outgoing is left
    before = [r for r in so["rises"] if r < ko]
    if before and technique != "drop_in":
        since = ko - before[-1]
        if since < 4:
            score -= LEFT_AFTER_DROP
            notes.append(f"outgoing left {since} bars after its drop")
        elif since < 8:
            score -= LEFT_SOON
            notes.append(f"outgoing left {since} bars after its drop")
    if looped and any(ko - 1 <= f <= ko + 2 for f in so["falls"]):
        score += SECTION_END
        notes.append("the loop holds the groove over the outgoing's breakdown")
    if overlap and technique not in BREAKDOWN_MOVES and not looped:
        swap = int(round(bars * swap_at)) if technique in ("bass_swap", "loop_bass") else bars
        back = [r for r in so["rises"] if ko < r < ko + span]
        if back:
            score -= OUT_COMES_BACK if back[0] - ko < swap else OUT_COMES_BACK / 2
            notes.append(f"outgoing drops back in at bar {back[0] - ko} of the mix")
        falls = [f for f in so["falls"] if ko < f < ko + span - 1]
        if falls and level(inc, ki + falls[0] - ko) < 0.6:
            score -= OUT_FALLS
            notes.append(f"outgoing falls into a breakdown at bar {falls[0] - ko}, incoming still quiet")
        ends = set(so["rises"]) | set(so["falls"]) | {f + 1 for f in so["fills"]}
        at_end = any(abs(ko + span - e) <= 1 for e in ends) or ko + span >= so["n"] - 2
        if at_end:
            score += SECTION_END
            notes.append("mix ends where the outgoing's section ends")
        # a blend is heard only when the outgoing is taken away at full energy: it
        # should leave where it thins out (outro, end of a section), not mid-groove
        # (a 4-bar hip hop blend is a quick move on the one: heard on purpose)
        last = _mean(out["bar_energy"], ko + span - 2, ko + span) or 0.0
        rest = sorted(out["bar_energy"][ko + span:ko + span + 4])
        cut_off = rest[len(rest) // 2] if rest else None        # a fill bar there does not count
        if technique != "chop" and bars > 4 and last >= FULL and cut_off is not None and cut_off >= FULL:
            score -= CUTAWAY_PHRASE if at_end else CUTAWAY
            notes.append("outgoing taken away at full energy: the mix-out is heard")
    # the breakdown moves: both sides beatless (swap), or the incoming's drop where the outgoing would drop
    if technique == "drop_in":
        if sum(level(out, ko - j) < QUIET for j in range(1, 5)) >= 3 and level(inc, ki) >= LOUD:
            score += DROP_ON_ONE
            notes.append("incoming drops where the outgoing's breakdown would drop")
        else:
            score -= DROP_OFF_PHRASE
            notes.append("drop-in without a breakdown before it or a drop after it")
    elif technique == "breakdown_swap":
        beat = sum(level(out, ko + i) >= QUIET or level(inc, ki + i) >= QUIET for i in range(bars))
        if beat:
            score -= DROP_OFF_PHRASE
            notes.append(f"{beat} bars of beat under the breakdown swap")
        else:
            score += DROP_ON_ONE + SECTION_END
            notes.append("breakdown into breakdown: no beat to match")
    # a start on the outgoing's 16/32-bar count (from its first drop), where DJs place cues
    if overlap and technique not in BREAKDOWN_MOVES and so["rises"]:
        count = (ko - so["rises"][0]) % 32
        if count == 0:
            score += PHRASE_32
            notes.append("starts on the outgoing's 32-bar count")
        elif count == 16:
            score += PHRASE_16
    # a beat-matched mix over a tempo gap past 5%: the stretch is heard (real DJs rarely do it)
    if technique not in rulebook.NO_GRID and out.get("bpm") and inc.get("bpm"):
        gap = abs(float(inc["bpm"]) - float(out["bpm"])) / float(out["bpm"]) * 100
        if gap > STRETCH_GAP:
            score -= STRETCH
            notes.append(f"tempo stretched {gap:.1f}% under the mix")
    # phrasing: the sections of both decks around the mix fall on the mix's 8-bar grid
    if overlap and technique not in BREAKDOWN_MOVES:
        for name, marks, k0, lo, hi in (
                ("outgoing", [] if looped else so["rises"] + so["falls"] + [f + 1 for f in so["fills"]], ko, ko - 8,
                 ko + span),
                ("incoming", si["falls"] + [f + 1 for f in si["fills"]], ki, ki + 1, ki + span + 8)):
            worst = 0.0
            for m in marks:
                if lo <= m <= hi:
                    off = min((m - k0) % 8, 8 - (m - k0) % 8)
                    worst = max(worst, 0.0 if off == 0 else PHRASE_NEAR if off in (1, 4) else PHRASE_OFF)
            if worst:
                score -= worst
                notes.append(f"the {name}'s phrases do not line up with the mix")
    # 2. drop on the one
    if overlap and technique not in BREAKDOWN_MOVES and level(inc, ki) < LOUD:
        d = drop_bar(inc, ki + 1, ki + span + 1)
        if d is not None:
            off = d - ki
            targets = {span, int(round(span * swap_at))} if technique in ("bass_swap", "loop_bass") else {span}
            if off in targets:
                score += DROP_ON_ONE
                notes.append(f"incoming drops on bar {off} of {span}: on the one")
            elif off % 8 == 0:
                pass
            elif min(abs(off - t) for t in targets | {off - off % 8, off - off % 8 + 8}) <= 1:
                score -= DROP_NEAR
                notes.append(f"incoming drops on bar {off} of {span}: one bar off the phrase")
            elif off % 4 == 0:
                score -= DROP_HALF
                notes.append(f"incoming drops on bar {off} of {span}: half a phrase")
            else:
                score -= DROP_OFF_PHRASE
                notes.append(f"incoming drops on bar {off} of {span}: off the outgoing's phrase")
    # 3. the heard level: steps, bass steps and holes in the master (the engine's curves, bar by bar)
    for kind, text in level_faults(out, inc, technique, bars, start, entry, swap_at, looped):
        score -= LEVEL_STEP
        notes.append(text)
    if overlap and technique in BLENDS:
        two_full = sum(1 for i in range(span) if out_level(i) >= FULL and level(inc, ki + i) >= FULL
                       and min(_gains(technique, span, i, swap_at)) >= 0.5)
        if two_full >= 8:
            score -= TWO_FULL
            notes.append(f"two full tracks without EQ for {two_full} bars")
    if technique in ("cut", "chop") and level(inc, ki + span) < LOUD:
        score -= AUDIBLE_NO_DROP
        notes.append(f"an audible {technique} that does not land on the incoming's groove or drop")
    # 3b. rapper over rapper: in the vocal styles two vocal parts must not overlap
    if style in VOCAL_STYLES and span:
        clash = 0
        for i in range(span):
            go, gi = _gains(technique, span, i, swap_at)
            k_out = ko - 9 + i % 8 if looped else ko + i        # a loop repeats its region's vocals
            if (go >= 0.4 and gi >= 0.4 and _vocal_part(out, rulebook.bar_time(out, k_out), True)
                    and _vocal_part(inc, rulebook.bar_time(inc, ki + i), False)):
                clash += 1
        if clash > 1:
            score -= min(VOCAL_MAX, (clash - 1) * VOCAL_BAR)
            notes.append(f"vocal over vocal for {clash} bars")
    after = _mean(inc.get("bar_energy"), ki + span, ki + span + 4)
    if after is not None and after < QUIET and technique != "breakdown_swap":
        score -= NO_GROOVE_AFTER
        notes.append("the outgoing is gone while the incoming is still quiet")
    # 4. the key
    key = rulebook.key_class(out.get("camelot"), inc.get("camelot"))
    if key == "clash" and technique not in HIDES_CLASH:
        long = technique in BLENDS or technique == "breakdown_swap" or bars >= 16
        score -= KEY_CLASH_LONG if long else KEY_CLASH_SHORT
        notes.append(f"key clash {out.get('camelot')} -> {inc.get('camelot')} under a {bars}-bar {technique}")
    elif key == "near" and bars >= 32 and overlap:
        score -= KEY_NEAR_LONG
        notes.append("near key under a long mix")
    # 5. even bars where the decks are locked
    if technique not in rulebook.NO_GRID:
        for name, track, k in (("outgoing", out, ko - 4), ("incoming", inc, ki)):
            if not _bar_lengths_even(track, k, k + span + 4):
                score -= UNEVEN_BARS
                notes.append(f"uneven bars on the {name} around the mix")
    return round(score, 3), notes


# ── beatless parts for the breakdown moves ──────────────────────────────
BD_MIN_BARS = 4        # a breakdown this long at least
SWAP_LEAD = 4          # the outgoing's breakdown plays this many bars before the swap
RUN_MAX = 0.7          # a bar of a beatless part stays under this
BUILD_MAX = 32         # the incoming's beatless part drops within this many bars


def quiet_runs(track):
    """[(first, end)] bar ranges (end exclusive) of BD_MIN_BARS or more bars without
    groove that end in a drop (a rise): breakdowns and beatless intros that build
    into the groove. No bar in it reaches LOUD and its mean stays under QUIET (a
    breakdown with claps every other bar still counts); the last bar before the
    rise may be loud (a snare roll)."""
    energy = track.get("bar_energy") or []
    runs = []
    for r in sections(track)["rises"]:
        k = r - 1
        if k >= 0 and energy[k] >= LOUD:
            k -= 1                      # a loud last bar of the build
        end = k + 1
        while k >= 0 and energy[k] < RUN_MAX:
            k -= 1
        first = k + 1
        if end - first >= BD_MIN_BARS and sum(energy[first:end]) / (end - first) < QUIET:
            runs.append((first, r))
    return runs


def breakdown_spots(out, inc, lo, hi, in_lo, in_hi):
    """Placements for the breakdown moves inside the outgoing window [lo, hi]
    (seconds) and the incoming entry window [in_lo, in_hi]:
    {'drop_in': (start, entry), 'breakdown_swap': (start, entry, bars)}, only the
    ones that fit. drop_in: the outgoing plays its breakdown, and on the downbeat
    where it would drop back in the incoming starts on its own drop. breakdown_swap:
    SWAP_LEAD bars into the outgoing's breakdown the two beatless parts cross over
    4 bars (2 when the breakdown is short), and the incoming builds and drops on
    its own."""
    if not out.get("bar_energy") or not inc.get("bar_energy"):
        return {}
    found = {}
    out_runs = [(a, b) for a, b in quiet_runs(out)
                if lo - 1e-6 <= rulebook.bar_time(out, b) <= hi + 1e-6 and a > 0]
    if not out_runs:
        return {}
    a, b = out_runs[0]
    in_rises = [r for r in sections(inc)["rises"]
                if in_lo - 1e-6 <= rulebook.bar_time(inc, r) <= in_hi + 1e-6
                and (_mean(inc["bar_energy"], r, r + 8) or 0) >= LOUD]
    if in_rises:
        found["drop_in"] = (rulebook.bar_time(out, b), rulebook.bar_time(inc, in_rises[0]))
    length = b - a
    bars = 4 if length >= SWAP_LEAD + 4 else 2
    lead = SWAP_LEAD if length >= SWAP_LEAD + 4 else 0
    if length >= bars + lead and rulebook.bar_time(out, a + lead) >= lo - 1e-6:
        for ia, ib in quiet_runs(inc):
            entry = rulebook.bar_time(inc, ia)
            if in_lo - 1e-6 <= entry <= in_hi + 1e-6 and ib - ia >= bars + 2 and ib - ia <= BUILD_MAX:
                found["breakdown_swap"] = (rulebook.bar_time(out, a + lead), entry, bars)
                break
    return found
