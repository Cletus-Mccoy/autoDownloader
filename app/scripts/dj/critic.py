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

from . import levels, rulebook, vocal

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
DROP_SWAP = 0.3             # (v9) the incoming's drop lands where the outgoing falls into its breakdown or outro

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


# ── v9 structure: a track leaves where its own music changes ─────────────
# The listener 2026-12-24 ("1ste mix wasnt great", "cut away also wierd"): both mixes took the outgoing away in the
# middle of its groove (full before, full after, its breakdown still 8-24 bars on), one with a fill bar at the
# end that read as a section end. A club DJ lets a track go where it changes by itself: into its breakdown or
# outro, or at its end. MID_GROOVE_STYLES: the club styles (the vocal styles keep their line rules instead).
MID_GROOVE_STYLES = ("house", "techno", "hard_techno", "hardcore", "trance", "dnb", "industrial", "afro", "other")
MID_GROOVE_ROOM = 1         # a section boundary this many bars from the leaving bar still counts as "where it changes"


def mid_groove(track, k, lo=None):
    """True when the track, taken away at bar k, is mid-groove: its own bars are full before and after k
    (a fill bar does not count) and no rise or fall lies within MID_GROOVE_ROOM bars of k (or in [lo, k]
    when given: an exit whose effect starts earlier), nor its last 4 bars."""
    energy = track.get("bar_energy") or []
    n = len(energy)
    if not n or k >= n - 4 or k < 2:
        return False
    sec = sections(track)
    a = (lo if lo is not None else k) - MID_GROOVE_ROOM
    if any(a <= m <= k + MID_GROOVE_ROOM for m in sec["rises"] + sec["falls"]):
        return False
    before = sorted(energy[max(0, k - 4):k])
    after = sorted(energy[k:k + 4])
    return before[len(before) // 2] >= FULL and after[len(after) // 2] >= FULL


EQ_UNDER = 0.45      # the EQ'd deck of a blend (lows killed, highs -9 dB, mids -4 dB, fader 0.8): heard, not a full track


def _gains(technique, bars, i, swap_at):
    """(outgoing gain, incoming gain) the ear gets in mix bar i. v10: bass_swap, blend and their loops are one EQ
    blend family (dj_core.js eqBlend): the incoming comes in under the outgoing with its lows killed and its tops
    held back (EQ_UNDER) until the swap, then the outgoing thins the same way and leaves on its fader; so neither
    half is "two full tracks". Other moves: equal power."""
    x = (i + 0.5) / max(1, bars)
    if technique in ("bass_swap", "loop_bass", "blend", "loop_blend"):
        sa = swap_at if swap_at and 0 < swap_at < 1 else 0.5
        if x < sa:
            return 1.0, EQ_UNDER
        return EQ_UNDER * max(0.0, 1 - (x - sa) / max(1e-6, 1 - sa)), 1.0
    if technique == "chop":
        return 0.8, 0.8
    return math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)


# ── the heard level: what lagscope measures in the master (dj/levels.py) ──
LEVEL_STEP = 1.0     # what each kind of level fault costs (a step, a bass step, a hole, silence, a bass clash):
                     # a heard cutaway outweighs every other note


def swap_bar(bars, swap_at=0.5):
    """The mix bar of a bass swap's low swap: fx.swap_at of the mix on a whole bar
    (as the engine places it), else the middle."""
    B = max(1, int(bars))
    return min(B - 1, max(1, int(round(B * (swap_at if swap_at else 0.5))))) if B > 1 else 1


MID_GROOVE_NOTE = "outgoing taken away mid-groove"
EQ_BLENDS = ("bass_swap", "blend")      # the EQ blend family (dj_core.js eqBlend): the outgoing thins away under the incoming
EQ_BLEND_GENTLE_BARS = 16               # ... from this length its departure is gentle (one-beat swap, tops down 1-1.5 dB a bar)
CUTAWAY_GENTLE = 0.5                    # ... a cutaway at full energy costs this share under such a blend
MID_GROOVE_BLEND = 0.25                 # ... and leaving mid-groove this much (0 at 32 bars), instead of a level fault
THIN_INTRO_NOTE = "exit onto the incoming's intro"
CLEAN_EXIT_NOTE = "clean set: no blend fits this pair, an exit"   # planner (DJ_SET_STYLE=clean): heard as "a dry cut off"
LEVEL_NOTES = ("level step", "bass step", "hole of", "silence in", "two full basslines", "switch onto a quiet beat",
               MID_GROOVE_NOTE, THIN_INTRO_NOTE, CLEAN_EXIT_NOTE)   # level_faults' texts, and the v9 structure rule (mid_groove): as heard as a level fault


def level_noted(notes):
    """True when critic notes hold a level fault (the texts level_faults writes)."""
    return any(str(n).startswith(LEVEL_NOTES) for n in notes or [])


def level_faults(out, inc, technique, bars, start, entry, swap_at=0.5, looped=False, loop_bars=None):
    """[(kind, text)]: the level checks lagscope would fail on this mix, from the
    tracks' measured per-beat loudness and low band (levels.checks)."""
    r = levels.checks(out, inc, technique, bars, start, entry, swap_at if technique == "bass_swap" else None,
                      loop_bars or (8 if looped else None))
    st = r["step"] if abs(r["step"]) > levels.STEP_DB or "loop_step" not in r else r["loop_step"]     # a loop's own step (levels.loop_made)
    sb = r["bass"] if abs(r["bass"]) > levels.BASS_STEP_DB or "loop_bass" not in r else r["loop_bass"]
    sw = r.get("swap")             # a bass swap's low swap beat (levels.swap_step), as measured
    if sw and abs(st) <= levels.STEP_DB and abs(sw[0]) > levels.STEP_DB - levels.SWITCH_MARGIN_DB:
        st = sw[0]
    if sw and abs(sb) <= levels.BASS_STEP_DB and abs(sw[1]) > levels.BASS_STEP_DB - levels.SWITCH_MARGIN_DB:
        sb = sw[1]
    elif sw and abs(sb) <= levels.BASS_STEP_DB and sw[2] < -levels.DIP_DB:
        sb = sw[2]
    bass_text = (f"bass step on the spin: the outgoing's quiet beat" if r.get("spin_quiet") and abs(sb) <= levels.BASS_STEP_DB
                 else f"bass step {sb:+.1f} dB in one beat")
    texts = {"step": f"level step {st:+.1f} dB in one beat", "bass": bass_text,
             "hole": f"hole of {r['hole']} beat(s)", "silence": "silence in the master",
             "clash": f"two full basslines for {r['clash']} beats",
             "dip": f"switch onto a quiet beat ({len(r.get('dip') or [])} beat(s))"}
    return [(k, texts[k]) for k in r["faults"]]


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
    has no bar energy: the critic says nothing it cannot hear.
    The rules added for the clean style (rulebook.clean_set: the cut-away softened under a long blend, never mid-groove,
    a hard switch only where it lands, the measured vocals, a segue may start quiet) are heard in a clean set only:
    the default style is scored as before."""
    if not out.get("bar_energy") or not inc.get("bar_energy"):
        return 0.0, []
    clean = rulebook.clean_set()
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
            gentle = clean and technique in EQ_BLENDS and bars >= EQ_BLEND_GENTLE_BARS
            score -= (CUTAWAY_PHRASE if at_end else CUTAWAY) * (CUTAWAY_GENTLE if gentle else 1.0)
            notes.append("outgoing taken away at full energy: the mix-out is heard" + (" (softened by the long blend)" if gentle else ""))
    # v9: the outgoing leaves where its music changes, never mid-groove (club styles; loops hold their own groove)
    if (clean and style in MID_GROOVE_STYLES and not looped and technique not in BREAKDOWN_MOVES and technique != "segue"):
        k_leave = ko + bars
        if mid_groove(out, k_leave, lo=ko if not overlap else None):
            if technique in EQ_BLENDS and bars >= EQ_BLEND_GENTLE_BARS:
                # v10 (blend research): a long EQ blend is how a DJ leaves a groove that has no breakdown: the incoming
                # carries the energy from the swap, the outgoing thins away under it. Not a fault; a little dearer than
                # an exit on a fall (SECTION_END still rewards that), free at 32 bars
                score -= MID_GROOVE_BLEND if bars < 32 else 0.0
                notes.append(f"outgoing leaves mid-groove under a {bars}-bar blend (bar {k_leave})")
            else:
                score -= LEVEL_STEP
                notes.append(f"{MID_GROOVE_NOTE} (bar {k_leave}: full before and after, no breakdown near)")
        elif not overlap and (_mean(inc["bar_energy"], ki, ki + 4) or 0.0) < FULL:
            # The listener 2026-12-24 ("from heavy distortion to a clean light beat kind of kill the build"): an echo
            # throw out of a full track onto the first bars of the next one's intro. An exit hands over to a
            # groove; an intro is mixed in under the outgoing (a blend), never switched to.
            score -= LEVEL_STEP
            notes.append(f"{THIN_INTRO_NOTE}: the music drops to an intro on the switch")
        elif overlap and any(abs(k_leave - f) <= MID_GROOVE_ROOM for f in so["falls"]):
            d = drop_bar(inc, ki + 1, ki + span + 1) if level(inc, ki) < LOUD else None
            if d is not None and abs(d - ki - span) <= MID_GROOVE_ROOM:
                score += DROP_SWAP
                notes.append("incoming drops as the outgoing falls into its breakdown: a drop swap")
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
    # 3a. a hard switch in a blend style only where it lands (v8: rulebook.HARD_SWITCHES)
    if clean and technique in rulebook.HARD_SWITCHES and (style in rulebook.SWITCH_STYLES or style in VOCAL_SWITCH_STYLES):
        lands, why = (switch_lands if style in rulebook.SWITCH_STYLES else vocal_switch_lands)(out, inc, technique, start, entry)
        if not lands:
            score -= SWITCH_OFF
            notes.append(f"a {technique.replace('_', '-')} that does not land: {why}")
    # 3b. rapper over rapper: measured (dj/vocal.py) in every genre, else guessed in the vocal styles
    v_score, v_notes, v_measured = vocal_checks(out, inc, technique, bars, start, entry, swap_at, style) if clean else (0.0, [], False)
    score += v_score
    notes.extend(v_notes)
    if not v_measured and style in VOCAL_STYLES and span:
        clash = 0
        for i in range(span):
            go, gi = _gains(technique, span, i, swap_at)
            # a loop repeats its region's vocals (clean: from its 2nd bar, as levels.master plays it; show: counted as before)
            k_out = ko - 9 + ((i + 1) % 8 if clean else i % 8) if looped else ko + i
            if (go >= 0.4 and gi >= 0.4 and _vocal_part(out, rulebook.bar_time(out, k_out), True)
                    and _vocal_part(inc, rulebook.bar_time(inc, ki + i), False)):
                clash += 1
        if clash > 1:
            score -= min(VOCAL_MAX, (clash - 1) * VOCAL_BAR)
            notes.append(f"vocal over vocal for {clash} bars")
    after = _mean(inc.get("bar_energy"), ki + span, ki + span + 4)
    if after is not None and after < QUIET and technique not in (("breakdown_swap", "segue") if clean else ("breakdown_swap",)):   # (clean) a song starts quiet by design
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


# ── hard switches that land (v8, rulebook.HARD_SWITCHES) ─────────────────
SWITCH_OFF = 1.0            # a hard switch in a blend style that does not land: as heard as a level fault
SWITCH_ENERGY_STEP = 0.25   # the two tracks' energy (energy01) at most this far apart
SWITCH_STEP_DB = 4.0        # a cut: the heard level at most this many dB up or down on the switch
ON_BEAT_S = 0.05            # on the downbeat: within this of the bar start


def switch_lands(out, inc, technique, start, entry):
    """(True, why) when a hard switch (a cut or drop-in at `start` in `out`, `inc` entering at
    `entry`) lands musically, else (False, why): both on a downbeat; the outgoing ends a phrase
    there (a section boundary, its 16-bar count, its own ending) or, for a drop-in, plays its
    breakdown (3 of the 4 bars before); the incoming starts on its drop (a rise in its sections,
    groove for the next 4 bars); the energies match (energy01 within SWITCH_ENERGY_STEP, a cut's
    heard level within SWITCH_STEP_DB) and no level fault (hole, silence, a switch onto a quiet beat).
    Without bar energy nothing can be heard: False."""
    if technique not in rulebook.HARD_SWITCHES:
        return True, "not a hard switch"
    if not out.get("bar_energy") or not inc.get("bar_energy"):
        return False, "no bar energy: where it lands is not known"
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    if abs(rulebook.bar_time(out, ko) - float(start)) > ON_BEAT_S or abs(rulebook.bar_time(inc, ki) - float(entry)) > ON_BEAT_S:
        return False, "not on a downbeat"
    so, si = sections(out), sections(inc)
    if ki not in si["rises"] or (_mean(inc["bar_energy"], ki, ki + 4) or 0.0) < LOUD:
        return False, "the incoming does not start on its drop"
    if technique == "drop_in":
        if sum(level(out, ko - j) < QUIET for j in range(1, 5)) < 3:
            return False, "the outgoing is not in its breakdown"
    else:
        # the end of a phrase: where it falls into its breakdown or outro, its own end, or a phrase line
        # (16 bars from its first drop, or 8 where a fill or a re-drop marks it), never within 8 bars of a drop
        first = so["rises"][0] if so["rises"] else None
        count = (ko - first) if first is not None and ko > first else None
        marked = ko in set(so["rises"]) | {f + 1 for f in so["fills"]}
        line = count is not None and (count % 16 == 0 or (count % 8 == 0 and marked))
        just = any(0 < ko - r < 8 for r in so["rises"])
        if not (ko in so["falls"] or ko >= so["n"] - 2 or (line and not just)):
            return False, "mid-phrase on the outgoing"
    e_out, e_in = out.get("energy01"), inc.get("energy01")
    if e_out is not None and e_in is not None and abs(float(e_in) - float(e_out)) > SWITCH_ENERGY_STEP:
        return False, "the energies do not match"
    r = levels.checks(out, inc, technique, 1, start, entry)
    if technique == "cut" and (abs(r["step"]) > SWITCH_STEP_DB or abs(r["bass"]) > levels.BASS_STEP_DB):
        return False, f"the level jumps {r['step']:+.1f} dB on the cut"
    bad = [f for f in r["faults"] if f in ("hole", "silence", "dip", "step", "bass")]
    if bad:
        return False, "a " + bad[0] + " in the heard level"
    return True, "ends a phrase into the incoming's drop on the one"


# ── v8 vocals: two vocals are never heard together (dj/vocal.py measures who sings when) ──
VOCAL_GAIN = 0.5            # a deck at this gain or more is heard at full level (-6 dB, equal-power midpoint 0.71)
VOCAL_HEARD = 0.25          # a vocal at this gain or more (-12 dB) is heard over the other: the clash counts from here
VOCAL_CLASH_BEATS = 2       # measured vocal over vocal on this many beats or more: a clash (a breath or a tail is less)
VOCAL_CLASH = 2.5           # a measured clash outweighs every pro touch and every level fault: the planner drops it
VOCAL_LINE_CUT = 0.6        # (vocal styles) the outgoing is taken away mid-line
VOCAL_MID_LINE = 0.3        # (vocal styles) the incoming comes in mid-line
VOCAL_ECHO_OVER = 0.3       # (vocal styles) an echo of the outgoing's last word over the incoming's first line
VOCAL_HANDOFF = 0.15        # (vocal styles) the outgoing's line ends and the incoming's starts after the switch
VOCAL_GENRES = VOCAL_STYLES + ("downtempo", "disco")    # the line rules: songs and raps, not instrumental club music
# v8 polish: the vocal styles outside rulebook.SWITCH_STYLES (hip hop, rnb, pop, ...), where a cut on the one is the
# native move: it is played only where it lands for a vocal (vocal_switch_lands) and never dry (fx.lead_ins)
VOCAL_SWITCH_STYLES = tuple(s for s in VOCAL_GENRES if s not in rulebook.SWITCH_STYLES)
LINE_NOTES = ("the outgoing is taken away mid-line", "the incoming comes in mid-line")
ECHO_OVER_NOTE = "the echo of the last word runs over the incoming's vocal"   # the listener 2026-12-25 on a hip hop echo throw: "not great"


def vocal_overlap(out, inc, technique, bars, start, entry, swap_at=0.5):
    """(clash beats, known beats, mix beats): the beats of a beat-matched mix where both
    decks play at VOCAL_GAIN or more and both sing (dj/vocal.py, measured). The no-grid
    moves (cut, echo, scratch-in ...) and a drop-in have no overlap of the two records."""
    if technique in rulebook.NO_GRID or technique == "drop_in":
        return 0, 0, 0
    span = max(1, int(bars))
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    looped = technique in ("loop_blend", "loop_bass")
    ob, ib = float(out.get("bar_seconds") or 2.0) / 4, float(inc.get("bar_seconds") or 2.0) / 4
    clash = known = 0
    for i in range(span):
        go, gi = _gains(technique, span, i, swap_at)
        k_out = ko - 9 + (i + 1) % 8 if looped else ko + i     # the 8-bar loop from its 2nd bar (levels.master)
        t_out, t_in = rulebook.bar_time(out, k_out), rulebook.bar_time(inc, ki + i)
        for j in range(4):
            so, si = vocal.sung_at(out, t_out + (j + 0.5) * ob), vocal.sung_at(inc, t_in + (j + 0.5) * ib)
            if so is None or si is None:
                continue
            known += 1
            if so and si and go >= VOCAL_HEARD and gi >= VOCAL_HEARD:
                clash += 1
    return clash, known, 4 * span


def _line_points(out, inc, technique, bars, start, entry, swap_at=0.5):
    """(span, gone, t_gone, out_mid, in_mid) of the line rules: where the outgoing is taken away (the
    switch, or the bar its gain falls under VOCAL_GAIN; None in a loop), and whether that cuts its line
    (sung on the beat before and after) or the incoming comes in mid-line (sung on the beat before and
    after its entry). Unmeasured beats count as not sung. v8 polish: an echo exit (ECHO_EXITS) carries the
    last word out on purpose only on a phrase line of the outgoing (its 4-bar grid from its first phrase:
    where a verse that never pauses still ends a bar phrase); thrown anywhere else it repeats half a
    sentence and counts as a cut line."""
    ob, ib = float(out.get("bar_seconds") or 2.0) / 4, float(inc.get("bar_seconds") or 2.0) / 4
    span = 0 if (technique in rulebook.NO_GRID or technique == "drop_in") else max(1, int(bars))
    gone = next((i for i in range(span) if _gains(technique, span, i, swap_at)[0] < VOCAL_GAIN), span)
    ko = rulebook.bar_index(out, start)
    t_gone = rulebook.bar_time(out, ko + gone) if technique not in ("loop_blend", "loop_bass") else None
    out_mid = bool(t_gone is not None and vocal.sung_at(out, t_gone - 0.5 * ob)
                   and vocal.sung_at(out, t_gone + 0.5 * ob))
    if out_mid and technique in ECHO_EXITS and phrase_line(out, t_gone):
        out_mid = False
    if out_mid and on_section(out, t_gone):
        out_mid = False            # the one after a verse or hook: where the DJ cuts, whatever runs on after it
    in_mid = bool(vocal.sung_at(inc, entry - 0.5 * ib) and vocal.sung_at(inc, entry + 0.5 * ib))
    if in_mid and on_section(inc, entry):
        in_mid = False             # the incoming's verse or hook starts there
    return span, gone, t_gone, out_mid, in_mid


ECHO_EXITS = ("echo_throw", "echo_out", "reverb_wash")

SECTION_BARS = 16    # (vocal styles) verses run 16 bars and hooks 8, counted from the first sung bar: a hip hop DJ cuts
SECTION_HALF = 8     # on the one after such a block even when the next verse starts right away (the vocal curve, one
                     # value a beat, cannot see the breath there; the listener 2026-12-25: "the total sections of lyrics")


def section_origin(track):
    """Bar index the verses and hooks are counted from: the record's 4-bar phrase grid point near the first sung
    bar (sung through the two bars from it) whose 8-bar comb lands on the deepest breaths of the vocal curve (a
    pickup ad-lib or a late detection puts the first sung bar one or two bars off the grid: hip hop 1545, 1537).
    None when the track has no whole-track vocal curve or is never sung. Remembered on the track."""
    if "_section_origin" in track:
        return track["_section_origin"]
    k0 = None
    bar = float(track.get("bar_seconds") or 0.0)
    n = len(track.get("bar_energy") or [])
    if vocal.measured(track) and bar > 0 and n:
        first = next((k for k in range(n) if (vocal.sung_share(track, rulebook.bar_time(track, k),
                                                                  rulebook.bar_time(track, k) + 2 * bar) or 0.0) >= 0.5), None)
        if first is not None:
            kg = rulebook.phrase_anchor(track)
            cands = [k for k in range(first - 4, first + 5) if 0 <= k and (k - kg) % 4 == 0] or [first]
            cands.sort(key=lambda k: (k > first, abs(k - first)))      # the grid point at or before the first sung bar leads

            def breath(k):
                # how clearly the vocal breathes on this comb: 1 - presence at the one of every 8th bar from k
                vals = []
                for j in range(1, 64):
                    t = rulebook.bar_time(track, k + SECTION_HALF * j)
                    if k + SECTION_HALF * j >= n:
                        break
                    v = vocal.level_at(track, t)
                    if v is None:
                        continue
                    vals.append(1.0 - min(1.0, max(0.0, float(v))))
                return sum(vals) / len(vals) if vals else 0.0
            k0, best = cands[0], breath(cands[0])
            for k in cands[1:]:
                b = breath(k)
                if b > best + 0.05:               # a clearly deeper comb only
                    k0, best = k, b
    track["_section_origin"] = k0
    return k0


def on_section(track, t, every=SECTION_HALF):
    """True when file second `t` is a downbeat on the track's `every`-bar count from its first sung bar."""
    k0 = section_origin(track)
    if k0 is None:
        return False
    k = rulebook.bar_index(track, float(t))
    return k >= k0 and (k - k0) % every == 0 and abs(rulebook.bar_time(track, k) - float(t)) <= ON_BEAT_S


def phrase_line(track, t, every=4):
    """True when file second t is a downbeat on the track's `every`-bar grid counted from its first phrase."""
    k = rulebook.bar_index(track, t)
    if abs(rulebook.bar_time(track, k) - float(t)) > ON_BEAT_S:
        return False
    return (k - rulebook.phrase_anchor(track)) % every == 0


def line_faults(out, inc, technique, bars, start, entry, swap_at=0.5):
    """(outgoing cut mid-line, incoming in mid-line) on a measured pair, (False, False) otherwise:
    the cheap form of vocal_checks' line rules (the planner prunes placements with it)."""
    if not (vocal.measured(out) and vocal.measured(inc)):
        return False, False
    return _line_points(out, inc, technique, bars, start, entry, swap_at)[3:]


def line_noted(notes):
    """True when critic notes hold a line fault (vocal_checks: a vocal cut or entered mid-line, or the
    echo of the outgoing's last word running over the incoming's first line)."""
    return any(str(n) in LINE_NOTES or str(n) == ECHO_OVER_NOTE for n in notes or [])


def vocal_switch_lands(out, inc, technique, start, entry):
    """(True, why) when a hard switch (a cut or drop-in) lands the way a hip hop or rnb DJ cuts
    (VOCAL_SWITCH_STYLES): both on a downbeat; the outgoing at the end of a line (measured: not
    singing on both the beat before and the beat after the switch; unmeasured: its 4-bar phrase
    line, a fall or its own end); the incoming at the start of a line, a hook or its intro
    (measured: not singing on both the beat before and after its entry; unmeasured: its 4-bar
    phrase line); no hole, silence or quiet beat on the switch and the heard level within
    SWITCH_STEP_DB (bass within levels.BASS_STEP_DB). Else (False, why)."""
    if technique not in rulebook.HARD_SWITCHES:
        return True, "not a hard switch"
    ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
    if abs(rulebook.bar_time(out, ko) - float(start)) > ON_BEAT_S or abs(rulebook.bar_time(inc, ki) - float(entry)) > ON_BEAT_S:
        return False, "not on a downbeat"
    ob, ib = float(out.get("bar_seconds") or 2.0) / 4, float(inc.get("bar_seconds") or 2.0) / 4

    def grid0(track):
        ph = track.get("phrases") or []
        return rulebook.bar_index(track, float(ph[0]) if ph else float(track.get("mix_in") or 0.0))
    if vocal.measured(out):
        if vocal.sung_at(out, start - 0.5 * ob) and vocal.sung_at(out, start + 0.5 * ob):
            return False, "the outgoing's line is cut"
    elif out.get("bar_energy"):
        so = sections(out)
        if not ((ko - grid0(out)) % 4 == 0 or ko in so["falls"] or ko >= so["n"] - 2):
            return False, "mid-phrase on the outgoing"
    if vocal.measured(inc):
        if vocal.sung_at(inc, entry - 0.5 * ib) and vocal.sung_at(inc, entry + 0.5 * ib):
            return False, "the incoming comes in mid-line"
    elif (ki - grid0(inc)) % 4:
        return False, "the incoming comes in off its phrase"
    r = levels.checks(out, inc, technique, 1, start, entry)
    if technique == "cut" and (abs(r["step"]) > SWITCH_STEP_DB or abs(r["bass"]) > levels.BASS_STEP_DB):
        return False, f"the level jumps {r['step']:+.1f} dB on the cut"
    bad = [f for f in r["faults"] if f in ("hole", "silence", "dip", "step", "bass")]
    if bad:
        return False, "a " + bad[0] + " in the heard level"
    return True, "the line ends, the next record comes in on the one"


def vocal_checks(out, inc, technique, bars, start, entry, swap_at=0.5, style=None):
    """(score, notes, measured) of the vocal rule. Measured (both tracks have a whole-track
    curve): any genre, VOCAL_CLASH_BEATS of vocal over vocal at full level is a clash; in the
    vocal genres also the line rules (the outgoing left mid-line, the incoming in mid-line, a
    clean hand-off). Not measured: (0, [], False), the caller falls back to the old guess."""
    if not (vocal.measured(out) and vocal.measured(inc)):
        # v8 exits: the beats the stems pass did measure (hook windows) still count: a bass swap with 11 of 16 known
        # beats sung on both decks (hip hop 1673 -> 1674, the outgoing without a whole-track curve) was only priced
        # by the old guess and played 10 beats of two raps at once
        clash, known, _ = vocal_overlap(out, inc, technique, bars, start, entry, swap_at)
        if clash >= VOCAL_CLASH_BEATS:
            return -VOCAL_CLASH, [f"vocal over vocal for {clash} beats (measured)"], False
        return 0.0, [], False
    score, notes = 0.0, []
    clash, known, _ = vocal_overlap(out, inc, technique, bars, start, entry, swap_at)
    if clash >= VOCAL_CLASH_BEATS:
        score -= VOCAL_CLASH
        notes.append(f"vocal over vocal for {clash} beats (measured)")
    if style not in VOCAL_GENRES:
        return score, notes, True
    ob, ib = float(out.get("bar_seconds") or 2.0) / 4, float(inc.get("bar_seconds") or 2.0) / 4
    span, gone, t_gone, out_mid, in_mid = _line_points(out, inc, technique, bars, start, entry, swap_at)
    echo = technique in ("echo_throw", "echo_out", "reverb_wash")     # an echo carries the last word out on purpose
    if out_mid:
        score -= VOCAL_LINE_CUT
        notes.append(LINE_NOTES[0])
    if echo and vocal.sung_at(out, start - 0.5 * ob) and (vocal.sung_share(inc, entry, entry + 4 * ib, ib) or 0) > 0.25:
        score -= VOCAL_ECHO_OVER
        notes.append(ECHO_OVER_NOTE)
    in_on = rulebook.bar_time(inc, rulebook.bar_index(inc, entry) + gone) if span else entry
    if in_mid:
        score -= VOCAL_MID_LINE
        notes.append(LINE_NOTES[1])
    elif (not clash and t_gone is not None and not vocal.sung_at(out, t_gone + 0.5 * ob) and vocal.sung_share(out, t_gone - 4 * ob, t_gone, ob)
          and vocal.sung_share(inc, in_on, in_on + 8 * ib, ib)):
        score += VOCAL_HANDOFF
        notes.append("the outgoing's line ends, the incoming's starts after the switch")
    return score, notes, True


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
