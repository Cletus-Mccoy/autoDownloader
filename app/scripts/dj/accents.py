"""In-track accents: the small and big tricks a DJ plays while a track runs.

After build_plan has placed the tracks and transitions, plan_accents walks the
set and gives each track a list of timed accents (track["accents"]) from a
budget per hour per style, scaled by the phase energy (a warm-up gets about a
third, the peak a bit more than the full rate), with spacing rules:

- the same trick never twice in a row (transitions count: an echo-throw exit
  is not followed by an echo-throw accent);
- one big trick (scratch fill, loop roll, vocal chop, riser) per BIG_GAP seconds;
- small ones (echo throw, filter dip, EQ kill) at least SMALL_GAP apart;
- nothing in the first bars of a track nor inside a transition;
- each style plays only its own tricks (no scratches in techno or trance, no
  loop rolls in deep house; the research catalogue, section 3).

Where an accent goes comes from the bar energy (critic.sections): an echo
throw on the last beat of a phrase that ends in a fill or a section change, an
EQ kill or filter dip in the bar(s) before a section starts, a loop roll or
riser into a drop, a scratch fill in the last bar of a 16-bar phrase, a vocal
chop on the beat before a section starts (on the first beat of what follows).

The accent dict (engine contract, also in app/docs/dj-rulebook.md section 8c):
  name    "echo_throw" | "filter_dip" | "eq_kill" | "riser" | "loop_roll" | "scratch" | "vocal_chop"
  at      file seconds (the deck's own clock) where the accent starts: a downbeat, plus `beat`
  bar     index of that bar in the track's bar list (the analysed downbeats)
  beat    beats into that bar (0, 1, 2, 3; 3 = the last beat of the bar)
  beats   how long it runs, in beats at the track's tempo
  big     True for the big tricks (the spacing rules)
  + the trick's parameters, named as in dj_tricks.js fromPlan where it has them:
  echo_throw {"delay_beats", "feedback"}; filter_dip {"lowpass_hz"} (the low-pass closes
  over `beats` and opens on the next downbeat); eq_kill {"band": "low"} (the low band off
  for `beats`, back on the next downbeat); riser {"hp_to"} (white-noise sweep up to the
  drop); loop_roll {"sizes", "hp_to", "drop_at"} (src_at = at, the drop at file seconds
  drop_at); scratch {"pattern", "sample": {"at", "len"}}; vocal_chop {"pattern", "hook":
  {"start", "end"}} (file seconds of the hook word: the first beat of the next section).
"""
from . import critic, rulebook

SMALL = ("echo_throw", "filter_dip", "eq_kill")
BIG = ("riser", "loop_roll", "scratch", "vocal_chop")
BIG_GAP = 150.0          # seconds between two big tricks (one per 2-3 minutes)
SMALL_GAP = 30.0         # seconds between two accents of any kind
EDGE_BARS = 16           # no accent in a track's first bars after it came in ...
TAIL_BARS = 4            # ... nor in the last bars before its transition starts

# Per style: accents per hour at full energy (the research catalogue, sections 1 and 4).
BUDGET = {
    "techno": {"echo_throw": 8, "eq_kill": 4, "filter_dip": 2, "loop_roll": 2, "riser": 1},
    "hard_techno": {"echo_throw": 8, "eq_kill": 6, "loop_roll": 3, "riser": 1},
    "house": {"filter_dip": 3, "echo_throw": 2, "eq_kill": 1, "vocal_chop": 1, "loop_roll": 1},
    "disco": {"filter_dip": 3, "echo_throw": 2, "scratch": 1, "eq_kill": 1},
    "funk_soul": {"echo_throw": 2, "scratch": 1},
    "trance": {"filter_dip": 2, "riser": 2, "echo_throw": 1},
    "hiphop": {"scratch": 6, "echo_throw": 3, "vocal_chop": 3},
    "dnb": {"echo_throw": 4, "loop_roll": 2, "eq_kill": 2, "riser": 1},
    "pop": {"echo_throw": 3, "vocal_chop": 2},
    "latin_club": {"echo_throw": 3, "vocal_chop": 2, "scratch": 1},
    "afro": {"echo_throw": 2, "filter_dip": 2},
    "reggae": {"echo_throw": 3},
}
CALM_SHARE = 0.3         # the share of the budget a calm phase gets ...
PEAK_SHARE = 1.15        # ... and the peak; linear in between
SCRATCH_PATTERNS = ("baby", "chirp", "forward", "transformer", "flare1", "tear", "stab", "crab")
CHOP_PATTERNS = ("stutter", "chop332", "call", "pulse")


def energy_share(phase):
    e = min(1.0, max(0.0, float((phase or {}).get("energy", 0.5))))
    return CALM_SHARE + (PEAK_SHARE - CALM_SHARE) * e


def _slots(track, name, k_lo, k_hi):
    """Bars (and beat) where `name` fits inside bars [k_lo, k_hi] of `track`, from its sections."""
    s = critic.sections(track)
    energy = track.get("bar_energy") or []
    ends = sorted(set(s["rises"]) | set(s["falls"]) | {f + 1 for f in s["fills"]})
    rises = [r for r in s["rises"] if k_lo + 2 <= r <= k_hi]
    out = []
    if name == "echo_throw":           # the last beat before a section change or after a fill
        out = [(e - 1, 3.0) for e in ends if k_lo <= e - 1 <= k_hi and critic.level(track, e - 1) > 0.2]
    elif name in ("eq_kill", "filter_dip"):      # the bar(s) before a groove section starts again
        size = 1 if name == "eq_kill" else 2
        out = [(e - size, 0.0) for e in ends if k_lo <= e - size and e <= k_hi
               and all(critic.level(track, e - j) >= critic.LOUD for j in range(1, size + 1))
               and critic.level(track, e) >= critic.LOUD]
    elif name in ("loop_roll", "riser"):        # into a drop: the last bars of the build
        size = 2 if name == "loop_roll" else 8
        out = [(r - size, 0.0) for r in rises if r - size >= k_lo]
    elif name == "scratch":            # the last bar of a 16-bar phrase in the groove
        base = s["rises"][0] if s["rises"] else 0
        out = [(k, 0.0) for k in range(k_lo, k_hi + 1)
               if (k - base) % 16 == 15 and k < len(energy) and energy[k] >= critic.LOUD]
    elif name == "vocal_chop":         # the last beat before a section starts
        out = [(e - 1, 3.0) for e in ends if k_lo <= e - 1 <= k_hi and critic.level(track, e) >= critic.LOUD]
    return out


def _accent(track, name, k, beat, rng):
    bar_t = rulebook.bar_time(track, k)
    beat_s = float(track.get("bar_seconds") or 2.0) / 4
    a = {"name": name, "bar": int(k), "beat": float(beat), "at": round(bar_t + beat * beat_s, 3), "big": name in BIG}
    if name == "echo_throw":
        a.update(beats=1.0, delay_beats=0.75, feedback=0.55)
    elif name == "filter_dip":
        a.update(beats=8.0, lowpass_hz=400)
    elif name == "eq_kill":
        a.update(beats=4.0, band="low")
    elif name == "riser":
        a.update(beats=32.0, hp_to=2000)
    elif name == "loop_roll":
        a.update(beats=8.0, sizes=[1, 0.5, 0.25, 0.125], hp_to=2000,
                 drop_at=round(rulebook.bar_time(track, k + 2), 3))
    elif name == "scratch":
        sample = rulebook.bar_time(track, (critic.sections(track)["rises"] or [0])[0])
        a.update(beats=4.0, pattern=rng.choice(SCRATCH_PATTERNS), sample={"at": round(sample, 3), "len": 0.35})
    elif name == "vocal_chop":
        start = rulebook.bar_time(track, k + 1)
        a.update(beats=1.0, pattern=rng.choice(CHOP_PATTERNS),
                 hook={"start": round(start, 3), "end": round(start + beat_s, 3)})
    return a


def plan_accents(event, tracks, by_id, rng, phase_at):
    """Fills track["accents"] (a list, maybe empty) for each planned track. `by_id`:
    the analysed tracks; `phase_at(event, seconds)`: the planner's phase lookup."""
    credit = {}
    last_name, last_big, last_any = None, -1e9, -1e9
    for i, t in enumerate(tracks):
        t["accents"] = []
        track = by_id.get(t["track_id"])
        tr_in = tracks[i - 1]["transition"] if i else None
        if tr_in:
            last_name = tr_in.get("technique")
        if not track or not track.get("bar_energy"):
            continue
        style = rulebook.track_style(track.get("playlist"), track.get("bpm_work") or track.get("bpm"))
        budget = BUDGET.get(style)
        phase = phase_at(event, t["set_time"])
        if not budget:
            continue
        seconds = max(0.0, t["mix_out"] - t["play_from"])
        share = energy_share(phase) * seconds / 3600.0
        for name, rate in budget.items():
            credit[name] = credit.get(name, 0.0) + rate * share
        k_lo = rulebook.bar_index(track, t["play_from"]) + EDGE_BARS
        k_hi = rulebook.bar_index(track, t["mix_out"]) - TAIL_BARS
        if k_hi <= k_lo:
            continue
        # the tricks owed most come first; each takes its earliest free slot
        found = []
        for name in sorted(budget, key=lambda n: -credit[n]):
            if credit[name] < 1.0:
                continue
            for k, beat in _slots(track, name, k_lo, k_hi):
                found.append((name, k, beat))
                break
        for name, k, beat in sorted(found, key=lambda f: (f[1], f[2])):
            a = _accent(track, name, k, beat, rng)
            when = t["set_time"] + (a["at"] - t["play_from"])
            if name == last_name or when - last_any < SMALL_GAP or (a["big"] and when - last_big < BIG_GAP):
                continue
            t["accents"].append(a)
            credit[name] -= 1.0
            last_name, last_any = name, when
            if a["big"]:
                last_big = when
        if t.get("transition"):
            last_name = t["transition"].get("technique")
    return tracks
