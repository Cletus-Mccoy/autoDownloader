"""Performance tricks on top of a planned set: scratches, loop rolls, vocal
chops and acapella layers (the engine plays them with dj_tricks.js).

The rulebook picks how one track goes into the next; this pass then decides,
over the whole set, where a DJ would add a trick: by the pair's style, the
phase energy, the transition's shape (where its drop is), what audio there is
to play with (vocal hooks from the stems pass, data/dj/hooks/manifest.json),
and spacing (never the same trick twice in a row, one big trick per couple
of minutes, a style's signature trick at least every few transitions).
Numbers from ~/platform-work/dj-techniques-research.md (sections 2-3); the
ones marked (conv) there are guesses and are constants here.

A trick is a dict in the transition's optional "tricks" list (the engine
ignores unknown fields; an old engine plays the plain transition):
  name      scratch | loop_roll | vocal_chop | acapella
  at_beat   where it starts, in beats from the transition's first downbeat
            (the same count as the FX techniques' beats; negative = before it)
  beats     length in beats (acapella: "bars")
  drop_beat the beat the trick lands on (loop roll, scratch before a drop)
  deck      "out" or "in": whose audio is played
  bpm       the tempo the trick runs at (the outgoing track's own tempo, the
            one the decks play at before the drop)
  pattern   a scratch pattern (or routine: a list of [name, beats]) or a chop pattern
  level     0..1
  sample    {"at": file second, "len": seconds} or {"find": [from, to]}: a
            span for DJTricks.findScratchSample (no hook known)
  hook      the hook from the manifest (track_id, start, end, bpm, key, file)
  src_at, src_beat   loop roll: file second of `deck` at at_beat, file seconds a beat
  why       one line for the notes
"""

import json
import os
from dataclasses import dataclass

from . import critic, rulebook, vocal
from . import scratch  # HOOK(B7): the turntablism step (scratch.py)

TRICKS = ("scratch", "loop_roll", "vocal_chop", "acapella")
# the names dj_tricks.js knows (PATTERNS, CHOPS)
SCRATCH_PATTERNS = scratch.PATTERN_NAMES      # HOOK(B7): the mirror of DJTricks.PATTERNS
CHOP_PATTERNS = ("stutter", "stutter_word", "wordloop", "chop332", "call", "pulse", "roll16")
BIG = ("loop_roll", "acapella")      # big moments: at most one per BIG_GAP seconds
BIG_GAP = 150.0                      # research: one big trick per 2-3 minutes
# Showpieces spaced in set seconds against the perform ledger (what every step placed, a cue
# juggle from moves.py too), not per placement run: a juggle 0-2 an hour (research 4.3), a
# backspin out of a cut every few transitions at most (scratch.BACKSPIN_MIN_GAP x ~3 min).
JUGGLE_MIN_S = 1800.0
BACKSPIN_MIN_S = 720.0
SPACED = {"juggle": JUGGLE_MIN_S, "backspin_in": BACKSPIN_MIN_S}
# Scratches an hour at most where research allows only a few (research 6 table: pop / party 0-2).
SCRATCH_PER_HOUR_MAX = {"pop": 2}
ROUTINE_BEATS = 8                    # a scratch this long counts as big too
KEY_OK = ("ok", "near")              # a vocal over another track: same key or a Camelot neighbour
MAX_HOOK_GAP = 6.0                   # % tempo an acapella may be stretched (key lock)

# Energy scaling (research 3): warm-up 30%, peak 100-130%.
CALM_SCALE = 0.4
PEAK_SCALE = 1.25

# Loop halving into a build (research 3.5): a loop roll's repeats halve 1 - 1/2 - 1/4 - 1/8
# beat in equal stages ending on the drop (S thomann, n1arash, TR 2.2); a 1-bar roll of a
# hard track at the peak starts at 1/2 and ends on 1/16 in its last beat (S thomann: "from
# 1 beat down to 1/32 right before the drop"). Equal stages of a whole number of beats, so
# every stage holds whole repeats: the lengths are exact (dj_tricks.js loopRollPlan).
ROLL_LADDER = (1, 0.5, 0.25, 0.125)             # beats (S)
ROLL_LADDER_HARD = (0.5, 0.25, 0.125, 0.0625)   # beats (S thomann, E which tracks)
# never on top of a track's own build that already halves (double build = amateur, research
# 3.5): its bar energy rising this much over the 3 bars before its drop, still audible (E)
OWN_BUILD_RISE = 0.15


def roll_sizes(beats, hard_peak=False):
    """The loop-halving ladder of a roll of `beats` beats (4, 8, 16): equal stages."""
    return list(ROLL_LADDER_HARD if hard_peak and beats <= 4 else ROLL_LADDER)


def own_build(track, k):
    """True when the track builds into its bar k by itself (rising energy over the 3
    bars before it, the build still audible): a roll on top would be a double build."""
    e = track.get("bar_energy") or []
    if not 4 <= k <= len(e):
        return False
    return float(e[k - 1]) - float(e[k - 4]) >= OWN_BUILD_RISE and float(e[k - 1]) >= critic.QUIET


def drop_strength(track, k):
    """How big the track's drop at bar k lands in the set: its energy (0..1, set-wide)
    lifted by the step into the drop. Rewinds go only after the set's biggest so far."""
    e = track.get("bar_energy") or []
    step = float(e[k]) - float(e[k - 1]) if 1 <= k < len(e) else 0.0
    return float(track.get("energy01") or 0.5) * (1.0 + max(0.0, step))


def jump_shift(entry, file_t=None):
    """Seconds the track's planned jumps (moves.py) add before file second `file_t`
    (perform.jump_shift, plus: a juggle's jumps, one "group", count together once the
    group's first jump is passed; their own `at`s lie before it)."""
    total, head = 0.0, {}
    for j in entry.get("jumps") or []:
        try:
            at, to = float(j["at"]), float(j["to"])
        except (KeyError, TypeError, ValueError):
            continue
        g = j.get("group")
        if g:
            head.setdefault(g, at)
        if file_t is None or (head[g] if g else at) < file_t:
            total += at - to
    return total


def jump_blocked(entry, a0, a1, bar):
    """True when file seconds [a0, a1] of the track touch a planned jump: within a bar of
    a jump point, or inside a part a forward jump skips (it never sounds)."""
    for j in entry.get("jumps") or []:
        try:
            at, to = float(j["at"]), float(j["to"])
        except (KeyError, TypeError, ValueError):
            continue
        if a0 < at + bar and a1 > at - bar or a0 < to + bar and a1 > to - bar:
            return True
        if to > at and a0 < to and a1 > at:
            return True
    return False


# Hard-drop techniques: where the change lands (beats from the first downbeat), given bars and fx.
FX_DROP = ("spinback", "brake", "echo_throw", "scratch_in", "reverb_wash")


def drop_beat(transition):
    """The beat a transition's change lands on, or None for a gradual one."""
    tech, bars = transition.get("technique"), int(transition.get("bars") or 0)
    if tech == "cut":
        return 0
    if tech in FX_DROP:
        return 4 * max(1, bars)
    if tech == "bass_swap" and bars:
        at = (transition.get("fx") or {}).get("swap_at")
        mid = max(1, round(bars * float(at))) if at else max(1, bars // 2)
        return 4 * mid
    return None


@dataclass(frozen=True)
class Rule:
    trick: str
    share: float                  # chance where it fits, before energy scaling
    every: int = 0                # promise: at least one every this many transitions (0: none)
    techniques: tuple = ()        # transition techniques it goes with (empty: any with a drop)
    patterns: tuple = ()          # (pattern, weight); scratch: a name or a routine tuple
    calm_patterns: tuple = ()     # used in calm phases (light ones); empty: not in calm phases
    level: float = 0.8
    calm_level: float = 0.5
    beats: int = 4                # scratch/chop length; loop roll: bars x 4; acapella: bars x 4
    when: tuple = ()              # tags that must hold (rulebook tags + 'edm')
    unless: tuple = ()


S = SCRATCH_PATTERNS
# A scratch-in routine (research 2.1, 90 bpm example), 8 beats: forwards, babies, chirps, transformer taps.
ROUTINE = (("forward", 3), ("baby", 2), ("chirp", 1), ("transformer", 2))
STYLE_TRICKS = {
    # Hip hop / RnB: scratches 6-12 a hour at 25-40 tracks: one every 3 transitions,
    # light ones (baby, forward, chirp, quiet) in a chill set too; stutters into hooks.
    "hiphop": (
        Rule("scratch", 0.4, every=3, techniques=("cut", "scratch_in", "bass_swap", "echo_throw"),
             patterns=((("forward", "baby"), 3), (("baby", "chirp"), 3), ("transformer", 2), (("chirp", "transformer"), 2),
                       ("tear", 1), (("stab", "baby"), 1), ("flare", 1), (ROUTINE, 1), (("crab", "forward"), 0.3)),
             calm_patterns=(("baby", 3), ("forward", 3), (("baby", "chirp"), 2), ("release", 1)),
             level=0.85, calm_level=0.55, beats=4),
        Rule("vocal_chop", 0.12, techniques=("cut", "bass_swap", "blend"),
             patterns=(("stutter", 3), ("wordloop", 1)), calm_patterns=(("stutter", 1),), level=0.8, beats=2),
        Rule("acapella", 0.06, calm_patterns=((None, 1),), level=0.8, beats=32),
    ),
    # Disco and funk: short scratches (1-2 beats: baby, forward, chirp) now and then.
    "disco": (
        Rule("scratch", 0.2, every=6, techniques=("cut", "scratch_in", "bass_swap", "echo_throw"),
             patterns=(("baby", 2), ("forward", 2), ("chirp", 1), ("release", 1)),
             calm_patterns=(("baby", 1), ("forward", 1)), level=0.7, calm_level=0.5, beats=2),
        Rule("vocal_chop", 0.06, patterns=(("call", 1), ("stutter", 1))),
        Rule("acapella", 0.05, calm_patterns=((None, 1),), beats=32),
    ),
    "funk_soul": (
        Rule("scratch", 0.15, techniques=("cut", "echo_throw"), patterns=(("baby", 1), ("forward", 1), ("release", 1)),
             calm_patterns=(("forward", 1),), level=0.7, calm_level=0.5, beats=2),
    ),
    # House: vocal word loops and acapellas over intros (3-6 tricks a hour); loop
    # rolls only in tech house / EDM playlists (never deep house).
    "house": (
        Rule("acapella", 0.15, calm_patterns=((None, 1),), level=0.8, beats=32),
        Rule("vocal_chop", 0.12, patterns=(("wordloop", 2), ("call", 1), ("chop332", 1), ("stutter", 1)),
             calm_patterns=(("call", 1),), level=0.75, beats=8),
        Rule("loop_roll", 0.3, techniques=("cut", "bass_swap"), when=("edm",), unless=("calm",), beats=8),
    ),
    # Techno: rare loop-and-build (2-4 a hour) at the peak or into a lift, short
    # shout loops; an acapella almost never.
    "techno": (
        # HOOK(B2): was 0.12; M setstats 1: loop rolls measured absent in the Awakenings techno set
        Rule("loop_roll", 0.03, techniques=("cut", "bass_swap"), unless=("calm",), beats=4),
        Rule("vocal_chop", 0.06, patterns=(("pulse", 1), ("roll16", 1)), unless=("calm",), level=0.7, beats=4),
        Rule("acapella", 0.03, beats=32),
    ),
    # Hard techno / hardstyle: kick rolls 1/2 -> 1/4 -> 1/8 into drops every few tracks, shout loops.
    "hard_techno": (
        # HOOK(B2): was 0.25 (5-9 rolls an hour at 44-48 hard mixes, now ~1-2); M setstats 1: no DJ rolls above the
        # records' own in Thunderdome or Brutalismus, the critic: never the same build all hour
        Rule("loop_roll", 0.05, techniques=("cut", "bass_swap", "chop"), beats=4),
        Rule("vocal_chop", 0.1, patterns=(("roll16", 1), ("pulse", 1)), level=0.75, beats=4),
    ),
    # Trance: minimal tricks; one acapella moment over a long intro.
    "trance": (
        Rule("acapella", 0.12, calm_patterns=((None, 1),), level=0.75, beats=64),
    ),
    # EDM-like club styles.
    "dnb": (
        Rule("loop_roll", 0.15, techniques=("cut", "bass_swap"), unless=("calm",), beats=8),
        Rule("scratch", 0.06, techniques=("cut", "echo_throw"), patterns=(("chirp", 1), ("baby", 1)), beats=2),
    ),
    # Pop / party / open format: 0-2 scratches an hour (research 6 table), short and simple,
    # never in the calm part (SCRATCH_PER_HOUR_MAX caps them in set time).
    "pop": (
        Rule("scratch", 0.05, techniques=("cut", "echo_throw"), patterns=(("forward", 2), ("chirp", 1)),
             unless=("calm",), level=0.7, beats=2),
        Rule("vocal_chop", 0.15, techniques=("cut", "bass_swap", "blend"), patterns=(("stutter", 1),), beats=2),
        Rule("acapella", 0.05, beats=32),
    ),
    "latin_club": (
        Rule("vocal_chop", 0.1, patterns=(("stutter", 1),), beats=2),
        Rule("scratch", 0.06, techniques=("cut",), patterns=(("baby", 1), ("forward", 1)), beats=2),
    ),
    "afro": (
        Rule("acapella", 0.05, beats=32),
        Rule("vocal_chop", 0.05, patterns=(("call", 1),), beats=4),
    ),
}
EDM_WORDS = ("tech house", "techhouse", "edm", "big room", "bigroom", "electro house", "festival")


def load_hooks(store_path):
    """{track_id: [hook, ...]} and {track_id: [[start, end], ...]} vocal spans from
    data/dj/hooks/manifest.json next to the DJ store (missing or broken: empty).
    The manifest is a list of hooks, or {"hooks": [...], "vocals": {id: spans}}."""
    path = os.path.join(os.path.dirname(store_path or ""), "hooks", "manifest.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}, {}
    # version 1 of the stems pass: {"items": [hook | oneshot], "vocal_activity": {id: [{beats, vocal}]}};
    # older: {"hooks": [...], "vocals": {id: spans}} or a plain list
    v1 = isinstance(data, dict) and "items" in data
    items = (data.get("items") if v1 else data.get("hooks", [])) if isinstance(data, dict) else data
    hooks, vocals = {}, {}
    for h in items if isinstance(items, list) else []:
        if not isinstance(h, dict) or (v1 and (h.get("kind", "hook") != "hook" or h.get("usable") is False)):
            continue                                   # one-shots and unusable hooks are no hook to chop
        try:
            tid, start, end = int(h["track_id"]), float(h["start"]), float(h["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start:
            hooks.setdefault(tid, []).append({k: h[k] for k in ("track_id", "start", "end", "bpm", "key", "camelot", "file") if k in h})
    for tid, spans in ((data.get("vocals") or {}) if isinstance(data, dict) else {}).items():
        try:
            vocals[int(tid)] = [(float(a), float(b)) for a, b in spans]
        except (TypeError, ValueError):
            continue
    for tid, windows in ((data.get("vocal_activity") or {}) if isinstance(data, dict) else {}).items():
        try:
            vocals.setdefault(int(tid), []).extend(_vocal_spans(windows))
        except (TypeError, ValueError):
            continue
    return hooks, vocals


def _vocal_spans(windows, on=0.5):
    """Spans [start, end] of the beats whose vocal activity (0..1 per beat) is at least `on`."""
    spans = []
    for w in windows or []:
        beats, act = list(w.get("beats") or []), list(w.get("vocal") or [])
        for i, (b, a) in enumerate(zip(beats, act)):
            if float(a) < on:
                continue
            e = float(beats[i + 1]) if i + 1 < len(beats) else float(b) + (float(b) - float(beats[i - 1]) if i else 0.5)
            if spans and abs(spans[-1][1] - float(b)) < 1e-6:
                spans[-1] = (spans[-1][0], e)
            else:
                spans.append((float(b), e))
    return spans


def vocal_in(track, t0, t1, hooks=None, vocals=None):
    """True when `track` is known to sing between file seconds t0 and t1, False when it
    is known not to, None when nobody knows (no vocal spans and no hooks for it)."""
    tid = track.get("track_id")
    hook_spans = [(h["start"], h["end"]) for h in (hooks or {}).get(tid, [])]
    if vocal.windows(track):
        # v8 vocals: the measured curve where it reaches; outside the stems pass' windows nobody knows
        # (before: a track with three measured windows read as instrumental everywhere else)
        share = vocal.sung_share(track, t0, t1)
        if share is not None:
            return share > 0 or any(a < t1 and b > t0 for a, b in hook_spans)
        return True if any(a < t1 and b > t0 for a, b in hook_spans) else None
    spans = (vocals or {}).get(tid, track.get("vocals"))
    known = spans is not None
    spans = list(spans or []) + hook_spans
    if not spans:
        return None if not known else False
    return any(a < t1 and b > t0 for a, b in spans)


def _beat(track):
    return float(track.get("bar_seconds") or 2.0) / 4


def _pick(rng, weighted):
    total = sum(w for _, w in weighted)
    x = rng.random() * total
    for item, w in weighted:
        x -= w
        if x <= 0:
            return item
    return weighted[-1][0]


def _frac(x):
    return "1" if x >= 1 else f"1/{round(1 / x)}"


def _pattern(value, beats):
    """A scratch pattern for the plan: a name, or a routine as [[name, beats], ...]
    filling `beats` (names given without beats share it equally)."""
    if isinstance(value, str):
        return value
    if value and all(isinstance(v, tuple) for v in value):
        return [[n, b] for n, b in value]
    share = beats / len(value)
    return [[n, share] for n in value]


def _key_of(hook, track):
    """The hook's Camelot key: its `camelot` field (the stems pass writes "key" as a
    name like "G major", which key_class cannot read), else a Camelot "key", else the track's."""
    h = hook or {}
    for k in (h.get("camelot"), h.get("key")):
        if rulebook._camelot(k):
            return k
    return track.get("camelot")


def _tags(out, inc, phase_energy, edm):
    step = float(inc.get("energy01", 0.5) or 0.5) - float(out.get("energy01", 0.5) or 0.5)
    tags = set(rulebook.tags_for(phase_energy, step))
    if edm:
        tags.add("edm")
    return tags


def _place(rule, out, inc, transition, tags, calm, rng, hooks, vocals):
    """The trick dict for `rule` on this transition, or None where it does not fit."""
    tech = transition.get("technique")
    d = drop_beat(transition)
    beat = _beat(out)
    start = float(out.get("_mix_out") or 0.0)            # the out file second of the transition's first downbeat
    play_from = float(inc.get("_play_from") or 0.0)
    bars = int(transition.get("bars") or 0)
    in_beat = _beat(inc)
    level = rule.calm_level if calm else rule.level
    choices = rule.calm_patterns if calm else rule.patterns
    if rule.techniques and tech not in rule.techniques:
        return None

    def out_sings(b0, b1):
        return vocal_in(out, start + b0 * beat, start + b1 * beat, hooks, vocals)

    if rule.trick == "scratch":
        if d is None:
            return None
        pat = _pick(rng, choices)
        beats = ROUTINE_BEATS if pat is ROUTINE else rule.beats if not calm else min(rule.beats, 4)
        if tech == "scratch_in":
            beats = min(beats, 4 * max(1, bars))        # the engine's scratch-in fits in its transition
            if pat is ROUTINE:
                pat = ("forward", "baby")
        # never over a vocal of the outgoing track (the scratch plays over its last beats)
        if out_sings(d - beats, d):
            return None
        trick = {"name": "scratch", "at_beat": d - beats, "beats": beats, "drop_beat": d, "deck": "in",
                 "bpm": round(float(out["bpm"]), 2), "pattern": _pattern(pat, beats), "level": round(level, 2)}
        hook = next(iter((hooks or {}).get(inc.get("track_id"), [])), None)
        if hook:
            trick["hook"] = hook                       # its first word: the hook's start
            trick["why"] = "scratches the incoming hook's first word before the drop"
        else:
            # the attack to scratch: found by the engine near the incoming entry (its first downbeat)
            trick["sample"] = {"at": round(play_from, 3), "find": [round(play_from, 3), round(play_from + 8 * in_beat, 3)]}
            trick["why"] = "scratches the incoming's first stab before the drop"
        return scratch.refine_transition(trick, out, inc, transition, tags, calm, rng, hooks, vocals)   # HOOK(B7)

    if rule.trick == "loop_roll":
        if d is None or calm:
            return None
        roll_bars = max(1, rule.beats // 4)
        if "peak" not in tags and "energy_up" not in tags:
            roll_bars = 1                              # the short roll, only the last bar
        at = d - 4 * roll_bars
        src_at = start + at * beat
        if src_at < float(out.get("_play_from") or 0.0):
            return None                                # the outgoing is not playing there yet
        if out.get("bar_energy"):                      # its own build there: no double build
            k = rulebook.bar_index(out, start + d * beat)
            if any(own_build(out, r) for r in critic.sections(out)["rises"] if abs(r - k) <= 1):
                return None
        hard = style_is_fast(out) and "peak" in tags
        # a bass swap: the incoming has no lows until the drop, so the roll keeps
        # its own (a highpass there leaves a bass hole of the last beats)
        hp_to = 0 if tech == "bass_swap" else 2000
        return {"name": "loop_roll", "at_beat": at, "beats": 4 * roll_bars, "drop_beat": d, "deck": "out",
                "bpm": round(float(out["bpm"]), 2), "src_at": round(src_at, 3), "src_beat": round(beat, 5),
                "sizes": roll_sizes(4 * roll_bars, hard), "hp_to": hp_to,
                "level": round(level, 2), "why": f"{roll_bars}-bar loop roll of the outgoing into the drop, halving "
                                                 f"{'-'.join(_frac(x) for x in roll_sizes(4 * roll_bars, hard))}"}

    if rule.trick == "vocal_chop":
        # a word of the outgoing (or else the incoming) hook, chopped right before the drop / the mix end
        land = d if d is not None else 4 * bars if bars else None
        if land is None:
            return None
        pat = _pick(rng, choices)
        beats = 8 if pat == "wordloop" else 4 if pat in ("stutter_word", "chop332", "call", "pulse", "roll16") else 2
        for deck, src, other in (("out", out, inc), ("in", inc, out)):
            hook = next(iter((hooks or {}).get(src.get("track_id"), [])), None)
            if not hook:
                continue
            if rulebook.key_class(_key_of(hook, src), other.get("camelot")) not in KEY_OK:
                continue
            # the other track must not sing under the chop
            if deck == "out":
                other_sings = vocal_in(inc, play_from + (land - beats) * in_beat, play_from + land * in_beat, hooks, vocals)
            else:
                other_sings = out_sings(land - beats, land)
            # v8 vocals: nor the hook's own deck where it plays in the mix (the chop is a third voice)
            in_sings = vocal_in(inc, play_from + (land - beats) * in_beat, play_from + land * in_beat, hooks, vocals)
            if other_sings or (in_sings if deck == "in" else out_sings(land - beats, land)):
                continue
            return {"name": "vocal_chop", "at_beat": land - beats, "beats": beats, "drop_beat": land, "deck": deck,
                    "bpm": round(float(out["bpm"]), 2), "pattern": pat, "level": round(level, 2), "hook": hook,
                    "why": f"{pat} chop of the {'outgoing' if deck == 'out' else 'incoming'} hook into the drop"}
        return None

    if rule.trick == "acapella":
        # the outgoing hook sung over the incoming intro after the mix, 8 bars (16 / 32 for long styles)
        hook = next(iter((hooks or {}).get(out.get("track_id"), [])), None)
        if not hook or not bars:
            return None
        if rulebook.key_class(_key_of(hook, out), inc.get("camelot")) != "ok":
            return None
        hbpm = float(hook.get("bpm") or out.get("bpm") or 0)
        if not hbpm or abs(hbpm - float(inc["bpm"])) / float(inc["bpm"]) * 100 > MAX_HOOK_GAP:
            return None
        after = play_from + 4 * bars * in_beat           # where the incoming is when the mix is done
        room = (float(inc.get("intro_end") or 0) - after) / (4 * in_beat)
        layer = max([b for b in (8, 16) if b * 4 <= rule.beats and b <= room] or [0])
        if not layer:
            return None
        if vocal_in(inc, after, after + layer * 4 * in_beat, hooks, vocals):
            return None
        return {"name": "acapella", "at_beat": 4 * bars, "bars": layer, "beats": 4 * layer, "deck": "out",
                "bpm": round(float(inc["bpm"]), 2), "hook": hook, "level": round(level, 2),
                "why": f"the outgoing hook sung over {layer} bars of the incoming intro"}
    return None


# ── one placement step: in-track accents and transition tricks, one spacing ──
# In-track tricks go in a track's "tricks" list (file seconds of that track);
# transition tricks in its transition's "tricks" list (beats of the transition).
# In-track dict:
#   name   a DJTricks.perform name (IN_TRACK)
#   at     file second where it starts: a downbeat plus `beat` beats
#   bar    index of that bar in the analysed downbeats; beat: beats into it (0..3)
#   beats  how long, in beats at the track's tempo; land: file second it lands on
#   big    a big trick (spacing)
#   + perform's parameters (delayBeats, feedback, type, to, hold, snap, pattern,
#     order, step, hook, sample/find, restart ...), level, bpm, why.
IN_TRACK = ("echo_throw", "ping_pong", "filter_dip", "bass_kill", "censor", "noise_riser", "loop_roll", "pitch_roll",
            "gater", "ramp_delay", "slicer", "scratch_fill", "vocal_chop", "word_cut", "rewind", "flanger",
            "juggle")                                          # HOOK(B7): a scratch_fill slot may become a juggle
SMALL_TRICKS = ("echo_throw", "ping_pong", "filter_dip", "bass_kill", "censor")
SLIP = ("scratch_fill", "word_cut", "slicer", "censor", "rewind", "pitch_roll", "loop_roll",
        "juggle")   # replace the deck's sound (HOOK(B7): juggle)
LOUD_TRICKS = ("rewind", "pitch_roll", "slicer", "loop_roll", "noise_riser", "gater")      # not in a calm phase
SMALL_GAP = 30.0          # seconds between any two tricks (in-track; a transition trick counts)
EDGE_BARS = 16            # no in-track trick in a track's first bars after it came in ...
TAIL_BARS = 4             # ... nor in the last bars before its transition starts
CALM_SHARE = 0.3          # the share of the hourly budget a calm phase gets ...
PEAK_SHARE = 1.15         # ... and the peak; linear in phase energy in between
LIGHT_SCRATCH = ("baby", "forward", "chirp", "release")
FILL_SCRATCH = ("transformer", "flare", "chirp", "tear", "baby", "forward", "flare1", "stab", "crab")

# In-track tricks per hour at full energy, per style (research sections 1, 3, 4; the
# critic's budget plus the moves dj_tricks.js adds). "house_edm": tech house / EDM playlists.
BUDGET = {
    # HOOK(B2): techno loop_roll 1.5 -> 0.5 (M setstats 1: measured absent at Awakenings)
    "techno": {"echo_throw": 8, "bass_kill": 4, "filter_dip": 2, "loop_roll": 0.5, "noise_riser": 1, "gater": 1,
               "slicer": 1, "flanger": 0.5, "ramp_delay": 0.5},
    # HOOK(B2): loop_roll 2 -> 1, gater and noise_riser 1 -> 1.5 (M setstats 1: hardcore gate / riser ~1-2 an hour each,
    # no DJ rolls above the records' own; the critic: not the same roll build all hour)
    "hard_techno": {"echo_throw": 8, "bass_kill": 6, "loop_roll": 1, "slicer": 2, "pitch_roll": 1, "gater": 1.5,
                    "noise_riser": 1.5},
    "house": {"filter_dip": 3, "echo_throw": 2, "bass_kill": 1, "ping_pong": 1, "vocal_chop": 1, "word_cut": 1},
    "house_edm": {"filter_dip": 2, "echo_throw": 2, "loop_roll": 2, "gater": 2, "noise_riser": 2, "slicer": 1,
                  "vocal_chop": 1, "word_cut": 1, "bass_kill": 1},
    "disco": {"filter_dip": 3, "echo_throw": 2, "scratch_fill": 1, "bass_kill": 1},
    "funk_soul": {"echo_throw": 2, "scratch_fill": 1, "filter_dip": 1},
    "trance": {"filter_dip": 2, "noise_riser": 2, "gater": 2, "echo_throw": 1, "ramp_delay": 0.5},
    "hiphop": {"scratch_fill": 3, "echo_throw": 3, "vocal_chop": 2, "bass_kill": 2, "word_cut": 1, "censor": 1,
               "rewind": 0.5},          # rewinds: half of taste.REWIND_PER_HOUR, only when earned (place_tricks)
    "dnb": {"echo_throw": 4, "loop_roll": 2, "bass_kill": 2, "noise_riser": 1, "rewind": 1},
    "pop": {"echo_throw": 3, "vocal_chop": 2, "bass_kill": 1},
    "latin_club": {"echo_throw": 3, "vocal_chop": 2, "scratch_fill": 1},
    "afro": {"echo_throw": 2, "filter_dip": 2},
    "reggae": {"echo_throw": 3, "rewind": 1},
    "downtempo": {"echo_throw": 1, "filter_dip": 1},
}
BIG_TRICKS = tuple(n for n in IN_TRACK if n not in SMALL_TRICKS) + ("scratch", "acapella")
# one family = one trick for "never twice in a row" (transition techniques included)
FAMILY = {"scratch": "scratch", "scratch_fill": "scratch", "scratch_in": "scratch",
          "juggle": "scratch", "backspin_in": "stop",                      # HOOK(B7)
          "echo_throw": "echo", "ping_pong": "echo", "echo_out": "echo",
          "vocal_chop": "vocal", "word_cut": "vocal", "acapella": "vocal",
          "loop_roll": "roll", "pitch_roll": "roll", "bass_kill": "kill", "eq_kill": "kill",
          "noise_riser": "riser", "ramp_delay": "riser"}


def family(name):
    return FAMILY.get(name, name)


def energy_share(phase):
    e = min(1.0, max(0.0, float((phase or {}).get("energy", 0.5))))
    return CALM_SHARE + (PEAK_SHARE - CALM_SHARE) * e


def _slots(track, name, k_lo, k_hi, hooks=None):
    """(bar, beat) where `name` starts inside bars [k_lo, k_hi], from the critic's sections."""
    s = critic.sections(track)
    energy = track.get("bar_energy") or []
    ends = sorted(set(s["rises"]) | set(s["falls"]) | {f + 1 for f in s["fills"]})
    rises = [r for r in s["rises"] if k_lo + 2 <= r <= k_hi]
    lvl = lambda k: critic.level(track, k)
    if name in ("echo_throw", "ping_pong", "censor"):     # the last beat before a section change or after a fill
        return [(e - 1, 3.0) for e in ends if k_lo <= e - 1 <= k_hi and lvl(e - 1) > 0.2]
    if name in ("bass_kill", "filter_dip", "slicer"):      # the bar(s) before a groove section starts again
        size = 2 if name == "filter_dip" else 1
        return [(e - size, 0.0) for e in ends if k_lo <= e - size and e <= k_hi
                and all(lvl(e - j) >= critic.LOUD for j in range(1, size + 1)) and lvl(e) >= critic.LOUD]
    if name in ("loop_roll", "noise_riser", "gater", "ramp_delay", "pitch_roll"):   # into a drop
        size = {"loop_roll": 2, "noise_riser": 8, "gater": 2, "ramp_delay": 2, "pitch_roll": 1}[name]
        return [(r - size, 0.0) for r in rises if r - size >= k_lo
                and not (name in ("loop_roll", "pitch_roll") and own_build(track, r))]   # no double build
    if name == "scratch_fill":                             # the last bar of a 16-bar phrase in the groove
        base = s["rises"][0] if s["rises"] else 0
        return [(k, 0.0) for k in range(k_lo, k_hi + 1) if (k - base) % 16 == 15 and k < len(energy) and energy[k] >= critic.LOUD]
    if name == "vocal_chop":                               # the two beats before a section starts
        return [(e - 1, 2.0) for e in ends if k_lo <= e - 1 <= k_hi and lvl(e) >= critic.LOUD]
    if name == "word_cut":                                 # the bar a known hook starts in
        out = []
        for h in (hooks or {}).get(track.get("track_id"), []):
            k = rulebook.bar_index(track, h["start"])
            if rulebook.bar_time(track, k) > h["start"] + 0.05:
                k -= 1
            if k_lo <= k <= k_hi:
                out.append((k, 0.0))
        return out
    if name == "rewind":                                   # a pull-up 8 bars after a drop, back to 16 bars before it
        return [(r + 8, 0.0) for r in s["rises"] if k_lo <= r + 8 <= k_hi and r - 16 >= k_lo - EDGE_BARS]
    if name == "flanger":                                  # over the first 8 bars of a breakdown
        return [(f, 0.0) for f in s["falls"] if k_lo <= f and f + 8 <= k_hi]
    return []


def _in_track(track, name, k, beat, rng, calm, hooks, vocals):
    """The trick dict, or None (a slip trick over a known vocal, no hook)."""
    bar_t = rulebook.bar_time(track, k)
    beat_s = _beat(track)
    a = {"name": name, "bar": int(k), "beat": float(beat), "at": round(bar_t + beat * beat_s, 3), "big": name in BIG_TRICKS,
         "bpm": round(float(track.get("bpm") or 120), 2)}
    s = critic.sections(track)
    if name == "echo_throw":
        a.update(beats=1.0, delayBeats=0.75, feedback=0.55)
    elif name == "ping_pong":
        a.update(beats=1.0, delayBeats=0.5, feedback=0.5)
    elif name == "censor":
        a.update(beats=1.0)
    elif name == "filter_dip":       # the low-pass closes over the bars and opens on the next downbeat
        a.update(beats=8.0, type="lp", to=400, hold=0.95, snap=True)
    elif name == "bass_kill":
        a.update(beats=4.0, db=-40)
    elif name == "slicer":
        a.update(beats=4.0, order=rng.choice(("masher", "stutter", "backbeat")))
    elif name == "noise_riser":
        a.update(beats=32.0, level=0.12)
    elif name == "loop_roll":
        a.update(beats=8.0, sizes=roll_sizes(8), hp_to=2000)
    elif name == "pitch_roll":
        a.update(beats=4.0, pitchUp=12)
    elif name == "gater":
        a.update(beats=8.0, step=0.125 if style_is_fast(track) else 0.25)
    elif name == "ramp_delay":
        a.update(beats=8.0)
    elif name == "flanger":
        a.update(beats=32.0, sweepBeats=16)
    elif name == "scratch_fill":
        pat = rng.choice(LIGHT_SCRATCH if calm else FILL_SCRATCH)
        a.update(beats=4.0, pattern=pat, level=0.55 if calm else 0.85,
                 find=[round(a["at"], 3), round(a["at"] + 8 * beat_s, 3)])
        a = scratch.refine_fill(a, track, k, rng, calm, hooks, vocals)    # HOOK(B7): routine or beat juggle
        if a is None:
            return None
    elif name in ("vocal_chop", "word_cut"):
        hook = min((h for h in (hooks or {}).get(track.get("track_id"), [])), default=None,
                   key=lambda h: abs(h["start"] - a["at"]))
        if name == "word_cut":
            if not hook:
                return None
            a.update(beats=4.0, pattern="cutup", hook=hook)
        else:
            start = rulebook.bar_time(track, k + 1)
            if hook and abs(hook["start"] - start) < 32 * beat_s:
                a.update(hook=hook, why_hook="the track's hook")
            else:                      # no hook known: the first beat of the section that follows
                a.update(hook={"start": round(start, 3), "end": round(start + beat_s, 3)})
            a.update(beats=2.0, pattern="stutter")
    elif name == "rewind":
        a.update(beats=2.0, restart=round(rulebook.bar_time(track, k - 24), 3))
    a["land"] = round(a["at"] + a["beats"] * beat_s, 3)
    if name in SLIP and vocal_in(track, a["at"], a["land"], None, vocals):
        return None
    where = {"echo_throw": "on the last beat of a phrase", "ping_pong": "on the last beat of a phrase",
             "censor": "on the last beat of a phrase", "filter_dip": "before the next section",
             "bass_kill": "before the next section", "slicer": "before the next section",
             "scratch_fill": "at the end of a 16-bar phrase", "flanger": "over the breakdown",
             "rewind": "after the drop", "word_cut": "on the hook", "vocal_chop": "into the next section"}
    a["why"] = a.get("why") or f"{name.replace('_', ' ')} {where.get(name, 'into the drop')}"   # HOOK(B7): a juggle says its own
    a.pop("why_hook", None)
    return a


REWIND_AFTER_BARS = 8      # _slots: a rewind's pull-up comes 8 bars after its drop


def earned(track, r, rises, peak_drop):
    """True when the drop at bar r is the set's biggest so far (research 3.10: a rewind
    must be earned): at least `peak_drop` (earlier tracks) and every earlier drop here."""
    s = drop_strength(track, r)
    return r in rises and s >= peak_drop - 1e-9 and all(s >= drop_strength(track, q) - 1e-9 for q in rises if q < r)


def style_is_fast(track):
    return float(track.get("bpm") or 0) >= rulebook.HARD_TECHNO_BPM


def add_tricks(event, sequence, tracks, rng, hooks=None, vocals=None, phase_at=None):
    """Transition tricks only (the in-track ones off). Returns the number added."""
    return place_tricks(event, sequence, tracks, rng, hooks, vocals, phase_at, in_track=False)["transition"]


def place_tricks(event, sequence, tracks, rng, hooks=None, vocals=None, phase_at=None, in_track=True,
                 skip=(), busy=None):
    """The one placement step for performance tricks, after the set is built:
    walking the set in time, each track gets its in-track tricks (track["tricks"])
    and then its transition its trick (transition["tricks"], or the scratch_in's
    fx). One spacing for both: never the same family twice in a row (transition
    techniques count), one big trick per BIG_GAP seconds, any two SMALL_GAP apart.
    In-track tricks come from an hourly budget per style scaled by the phase
    energy (credit carried over), on the critic's section boundaries; transition
    tricks from STYLE_TRICKS with the hip hop scratch promise.
    skip: trick names placed elsewhere (perform.py: the FX-like ones go to fx.py);
    busy(t0, t1, deck): True refuses a slot (set seconds; deck "t<i>" = track i's deck),
    so tricks never land on what perform's earlier steps placed.
    Returns {"in_track": n, "transition": n}."""
    hooks, vocals = hooks or {}, vocals or {}
    skip = frozenset(skip or ())
    since = {t: 0 for t in TRICKS}             # transitions since each transition trick was last played
    credit = {}
    peak_drop = -1.0                           # the set's biggest drop so far (a rewind must be earned)
    last_fam, last_big, last_any = None, -1e9, -1e9
    counts = {"in_track": 0, "transition": 0}
    ledger = getattr(busy, "__self__", None)     # perform's Ledger behind busy (busy_for_tricks), if any
    shown = {n: [] for n in SPACED}              # set seconds of showpieces this run placed
    scratch_at = []                              # set seconds of every scratch moment (hourly caps)

    def spaced_out(name, t):
        """True when a juggle or backspin at set second t comes too soon after another one
        (this run's, or one on the ledger such as a cue juggle from moves.py)."""
        gap = SPACED.get(name)
        if gap is None:
            return False
        near = [x for x in shown[name] if abs(t - x) < gap]
        if ledger is not None:
            near += [sp for sp in ledger.spans if sp.kind == name and abs(t - sp.t0) < gap]
        return bool(near)
    for i, entry in enumerate(tracks):
        if i >= len(sequence):
            break
        track = dict(sequence[i])
        phase = phase_at(event, entry.get("set_time", 0.0)) if phase_at and event else {}
        energy = phase.get("energy")
        play_from, mix_out = float(entry.get("play_from") or 0.0), float(entry.get("mix_out") or 0.0)
        set_time = float(entry.get("set_time") or 0.0)
        if in_track:
            entry["tricks"] = []
            style = rulebook.track_style(track.get("playlist"), track.get("bpm_work") or track.get("bpm"))
            if phase.get("hard") and style in ("techno", "house"):
                style = "hard_techno"
            if style == "house" and any(w in str(track.get("playlist") or "").lower().replace("_", " ") for w in EDM_WORDS):
                style = "house_edm"
            budget = BUDGET.get(style) if track.get("bar_energy") else None
            if budget and skip:
                budget = {n: r for n, r in budget.items() if n not in skip}
            calm = energy is not None and energy < rulebook.CALM_ENERGY
            if budget:
                share = energy_share(phase) * max(0.0, mix_out - play_from) / 3600.0
                for name, rate in budget.items():
                    credit[name] = credit.get(name, 0.0) + rate * share
                k_lo = rulebook.bar_index(track, play_from) + EDGE_BARS
                k_hi = rulebook.bar_index(track, mix_out) - TAIL_BARS
                found = []
                rises = critic.sections(track)["rises"] if track.get("bar_energy") else []
                for name in sorted(budget, key=lambda n: -credit[n]):
                    if credit[name] < 1.0 or (calm and name in LOUD_TRICKS):
                        continue
                    for k, beat in _slots(track, name, k_lo, k_hi, hooks):
                        if name == "rewind" and not earned(track, k - REWIND_AFTER_BARS, rises, peak_drop):
                            continue                  # research 3.10: only after the set's biggest drop so far
                        a = _in_track(track, name, k, beat, rng, calm, hooks, vocals)
                        if a:
                            found.append(a)
                            break
                bar_s = float(track.get("bar_seconds") or 2)
                for a in sorted(found, key=lambda x: x["at"]):
                    when = set_time + a["at"] - play_from + jump_shift(entry, a["at"])
                    if jump_blocked(entry, a["at"], a["land"], bar_s):
                        continue                          # never over a planned beat jump (moves.py)
                    if (family(a["name"]) == last_fam or when - last_any < SMALL_GAP
                            or (a["big"] and when - last_big < BIG_GAP)):
                        continue
                    if any(abs(a["at"] - b["at"]) < 2 * float(track.get("bar_seconds") or 2) for b in entry["tricks"]):
                        continue
                    if busy and busy(when, set_time + a["land"] - play_from, f"t{i}"):
                        continue
                    if spaced_out(a["name"], when):
                        continue                          # a juggle 0-2 an hour, across the whole set
                    entry["tricks"].append(a)
                    if a["name"] in shown:
                        shown[a["name"]].append(when)
                    if family(a["name"]) == "scratch":
                        scratch_at.append(when)
                    entry.setdefault("reasons", []).append(a["why"])
                    credit[a.get("slot", a["name"])] -= 1.0      # HOOK(B7): a juggle spends its scratch_fill slot
                    counts["in_track"] += 1
                    last_fam, last_any = family(a["name"]), when
                    if a["big"]:
                        last_big = when
                    if family(a["name"]) == "scratch":
                        since["scratch"] = 0              # a scratch fill keeps the hip hop promise too
        if track.get("bar_energy"):
            k0, k1 = rulebook.bar_index(track, play_from), rulebook.bar_index(track, mix_out)
            peak_drop = max([peak_drop] + [drop_strength(track, r) for r in critic.sections(track)["rises"] if k0 <= r <= k1])
        # the transition out of this track
        transition = entry.get("transition")
        if not transition or i + 1 >= len(sequence) or i + 1 >= len(tracks):
            continue
        clock = set_time + mix_out - play_from + jump_shift(entry)
        placed = _transition_trick(event, sequence, tracks, i, phase, rng, hooks, vocals, since, last_fam,
                                   last_big, clock, last_any, skip, scratch_at)
        if placed and spaced_out(placed["name"], clock):
            placed = None
        if placed and busy:
            beat_s = _beat(track)
            t0 = clock + float(placed.get("at_beat") or 0.0) * beat_s
            if busy(t0, t0 + float(placed.get("beats") or 4) * beat_s, f"t{i}"):
                placed = None
        for t in since:
            since[t] += 1
        if placed:
            if placed["name"] == "scratch" and transition.get("technique") == "scratch_in":
                # the technique itself is the scratch: give the engine the pattern, no second one
                fx = dict(transition.get("fx") or {})
                fx.update({"pattern": placed["pattern"], "scratch_beats": placed["beats"], "beats": placed["beats"],
                           "level": placed["level"]})
                for k in ("hook", "sample"):
                    if k in placed:
                        fx[k] = placed[k]
                transition["fx"] = fx
            else:
                transition.setdefault("tricks", []).append(placed)
            if placed.get("why"):
                entry.setdefault("reasons", []).append(placed["why"])
            since[placed["name"]] = 0
            if placed["name"] in shown:
                shown[placed["name"]].append(clock)
            if family(placed["name"]) == "scratch":
                scratch_at.append(clock)
            counts["transition"] += 1
            last_fam, last_any = family(placed["name"]), clock
            if placed["name"] in BIG or placed.get("beats", 0) >= ROUTINE_BEATS:
                last_big = clock
        else:
            last_fam = family(transition.get("technique"))
    return counts


def _transition_trick(event, sequence, tracks, i, phase, rng, hooks, vocals, since, last_fam, last_big, clock, last_any,
                      skip=frozenset(), scratch_at=()):
    """The trick for the transition tracks[i] -> tracks[i + 1], or None."""
    entry, transition = tracks[i], tracks[i]["transition"]
    out, inc = dict(sequence[i]), dict(sequence[i + 1])
    out["_mix_out"], out["_play_from"] = entry.get("mix_out"), entry.get("play_from")
    inc["_play_from"] = tracks[i + 1].get("play_from")
    energy = phase.get("energy")
    style = rulebook.pair_style(rulebook.track_style(out.get("playlist"), out.get("bpm")),
                                rulebook.track_style(inc.get("playlist"), inc.get("bpm")), bool(phase.get("hard")))
    edm = any(w in f"{out.get('playlist') or ''} {inc.get('playlist') or ''}".lower().replace("_", " ") for w in EDM_WORDS)
    tags = _tags(out, inc, energy, edm)
    calm = "calm" in tags
    scale = CALM_SCALE if calm else PEAK_SCALE if "peak" in tags else 1.0
    for rule in STYLE_TRICKS.get(style, ()):
        if rule.trick in skip:
            continue
        if calm and not rule.calm_patterns:
            continue
        if any(t not in tags for t in rule.when) or any(t in tags for t in rule.unless):
            continue
        if family(rule.trick) == last_fam:
            continue                             # never the same trick twice in a row
        if rule.trick in BIG and clock - last_big < BIG_GAP:
            continue
        cap = SCRATCH_PER_HOUR_MAX.get(style)
        if rule.trick == "scratch" and cap is not None and sum(1 for x in scratch_at if clock - x < 3600.0) >= cap:
            continue                             # pop / party: 0-2 scratches an hour
        due = rule.every and since[rule.trick] >= rule.every - 1 + (1 if calm else 0)
        if not due and rng.random() >= rule.share * scale:
            continue
        trick = _place(rule, out, inc, transition, tags, calm, rng, hooks, vocals)
        if trick:
            return trick
    return None
