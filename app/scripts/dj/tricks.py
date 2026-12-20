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

from . import rulebook

TRICKS = ("scratch", "loop_roll", "vocal_chop", "acapella")
# the names dj_tricks.js knows (PATTERNS, CHOPS)
SCRATCH_PATTERNS = ("baby", "forward", "backward", "release", "chirp", "transformer", "tear", "stab",
                    "flare1", "flare", "crab")
CHOP_PATTERNS = ("stutter", "stutter_word", "wordloop", "chop332", "call", "pulse", "roll16")
BIG = ("loop_roll", "acapella")      # big moments: at most one per BIG_GAP seconds
BIG_GAP = 150.0                      # research: one big trick per 2-3 minutes
ROUTINE_BEATS = 8                    # a scratch this long counts as big too
KEY_OK = ("ok", "near")              # a vocal over another track: same key or a Camelot neighbour
MAX_HOOK_GAP = 6.0                   # % tempo an acapella may be stretched (key lock)

# Energy scaling (research 3): warm-up 30%, peak 100-130%.
CALM_SCALE = 0.4
PEAK_SCALE = 1.25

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
        Rule("loop_roll", 0.12, techniques=("cut", "bass_swap"), unless=("calm",), beats=4),
        Rule("vocal_chop", 0.06, patterns=(("pulse", 1), ("roll16", 1)), unless=("calm",), level=0.7, beats=4),
        Rule("acapella", 0.03, beats=32),
    ),
    # Hard techno / hardstyle: kick rolls 1/2 -> 1/4 -> 1/8 into drops every few tracks, shout loops.
    "hard_techno": (
        Rule("loop_roll", 0.25, techniques=("cut", "bass_swap", "chop"), beats=4),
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
    "pop": (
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
    items = data.get("hooks", []) if isinstance(data, dict) else data
    hooks, vocals = {}, {}
    for h in items if isinstance(items, list) else []:
        try:
            tid, start, end = int(h["track_id"]), float(h["start"]), float(h["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start:
            hooks.setdefault(tid, []).append({k: h[k] for k in ("track_id", "start", "end", "bpm", "key", "file") if k in h})
    for tid, spans in ((data.get("vocals") or {}) if isinstance(data, dict) else {}).items():
        try:
            vocals[int(tid)] = [(float(a), float(b)) for a, b in spans]
        except (TypeError, ValueError):
            continue
    return hooks, vocals


def vocal_in(track, t0, t1, hooks=None, vocals=None):
    """True when `track` is known to sing between file seconds t0 and t1, False when it
    is known not to, None when nobody knows (no vocal spans and no hooks for it)."""
    tid = track.get("track_id")
    spans = (vocals or {}).get(tid, track.get("vocals"))
    known = spans is not None
    spans = list(spans or []) + [(h["start"], h["end"]) for h in (hooks or {}).get(tid, [])]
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
    return (hook or {}).get("key") or track.get("camelot")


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
        return trick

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
        return {"name": "loop_roll", "at_beat": at, "beats": 4 * roll_bars, "drop_beat": d, "deck": "out",
                "bpm": round(float(out["bpm"]), 2), "src_at": round(src_at, 3), "src_beat": round(beat, 5),
                "level": round(level, 2), "why": f"{roll_bars}-bar loop roll of the outgoing into the drop"}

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
            if other_sings:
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


def add_tricks(event, sequence, tracks, rng, hooks=None, vocals=None, phase_at=None):
    """Add "tricks" to the transitions of a built plan (tracks[i] goes into
    tracks[i + 1]; sequence[i] is its analysed track). At most one trick per
    transition. Returns the number added."""
    hooks, vocals = hooks or {}, vocals or {}
    since = {t: 0 for t in TRICKS}             # transitions since each trick was last played
    last_big, last_name, added = -1e9, None, 0
    for i, entry in enumerate(tracks[:-1]):
        transition = entry.get("transition")
        if not transition or i + 1 >= len(sequence):
            continue
        out, inc = dict(sequence[i]), dict(sequence[i + 1])
        out["_mix_out"], out["_play_from"] = entry.get("mix_out"), entry.get("play_from")
        inc["_play_from"] = tracks[i + 1].get("play_from")
        phase = phase_at(event, entry.get("set_time", 0.0)) if phase_at and event else {}
        energy = phase.get("energy")
        style = rulebook.pair_style(rulebook.track_style(out.get("playlist"), out.get("bpm")),
                                    rulebook.track_style(inc.get("playlist"), inc.get("bpm")), bool(phase.get("hard")))
        edm = any(w in f"{out.get('playlist') or ''} {inc.get('playlist') or ''}".lower().replace("_", " ") for w in EDM_WORDS)
        tags = _tags(out, inc, energy, edm)
        calm = "calm" in tags
        scale = CALM_SCALE if calm else PEAK_SCALE if "peak" in tags else 1.0
        clock = float(entry.get("set_time") or 0.0) + float(entry.get("mix_out") or 0.0) - float(entry.get("play_from") or 0.0)
        placed = None
        for rule in STYLE_TRICKS.get(style, ()):
            if calm and not rule.calm_patterns:
                continue
            if any(t not in tags for t in rule.when) or any(t in tags for t in rule.unless):
                continue
            if rule.trick == last_name:
                continue                         # never the same trick twice in a row
            if rule.trick in BIG and clock - last_big < BIG_GAP:
                continue
            due = rule.every and since[rule.trick] >= rule.every - 1 + (1 if calm else 0)
            if not due and rng.random() >= rule.share * scale:
                continue
            trick = _place(rule, out, inc, transition, tags, calm, rng, hooks, vocals)
            if trick:
                placed = trick
                break
        for t in since:
            since[t] += 1
        if not placed:
            last_name = None
            continue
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
        last_name = placed["name"]
        if placed["name"] in BIG or placed.get("beats", 0) >= ROUTINE_BEATS:
            last_big = clock
        added += 1
    return added


# ── in-track accents: moves inside a playing track, away from the transitions ──
# A track's "tricks" list (next to its transition): dicts with
#   name   a DJTricks.perform name (echo_throw, bass_kill, filter_dip, scratch_fill,
#          word_cut, gater, noise_riser, slicer, censor, rewind, ping_pong,
#          ramp_delay, flanger, pitch_roll)
#   at     file second of THIS track where it starts (on a beat; the engine turns
#          it into a context time with the deck's contextTimeAt)
#   beats  length in beats; the trick ends on `land` (a phrase start or a drop)
#   land   file second it lands on
#   plus the trick's own parameters (pattern, order, step, delayBeats, ...), hook, why.
IN_TRACK = ("echo_throw", "bass_kill", "filter_dip", "scratch_fill", "word_cut", "gater", "noise_riser", "slicer",
            "censor", "rewind", "ping_pong", "ramp_delay", "flanger", "pitch_roll")
SLIP = ("scratch_fill", "word_cut", "slicer", "censor", "rewind", "pitch_roll")   # replace the deck's own sound
DROP_JUMP = 0.25          # bar energy rising this much over the 4 bars before: a drop inside the track
MIN_APART_BARS = 8        # two accents in one track at least this far apart
EDGE_BARS = 4             # none this close to the mix in or out


@dataclass(frozen=True)
class Accent:
    trick: str
    per_hour: float               # research densities (sections 1, 3)
    where: str = "phrase"         # 'phrase' (ends on a phrase start), 'drop' (ends on a drop), 'hook'
    beats: float = 1
    params: tuple = ()            # extra fields for the engine, (key, value)
    edm: bool = False             # only in tech house / EDM playlists
    calm: bool = False            # allowed in calm phases


A = Accent
ACCENTS = {
    "hiphop": (A("echo_throw", 4, beats=0.5, params=(("delayBeats", 0.75),), calm=True),
               A("scratch_fill", 3, beats=4, params=(("pattern", (("transformer", 2), ("flare", 2))),)),
               A("bass_kill", 2, beats=4), A("word_cut", 2, where="hook", beats=4),
               A("censor", 1, beats=1), A("rewind", 0.5, where="drop", beats=2)),
    "disco": (A("filter_dip", 3, beats=8, calm=True), A("echo_throw", 3, beats=0.5, calm=True),
              A("scratch_fill", 1, beats=2, params=(("pattern", "baby"),))),
    "funk_soul": (A("echo_throw", 3, beats=0.5, calm=True), A("filter_dip", 2, beats=8, calm=True)),
    "house": (A("filter_dip", 3, beats=8, calm=True), A("echo_throw", 3, beats=0.5, calm=True),
              A("ping_pong", 1.5, beats=0.5, params=(("delayBeats", 0.5),)), A("bass_kill", 1.5, beats=4),
              A("gater", 3, where="drop", beats=8, edm=True), A("noise_riser", 3, where="drop", beats=16, edm=True),
              A("slicer", 2, beats=4, params=(("order", "masher"),), edm=True), A("word_cut", 2, where="hook", beats=4, edm=True)),
    "techno": (A("echo_throw", 8, beats=0.5, params=(("delayBeats", 0.75), ("feedback", 0.6)), calm=True),
               A("filter_dip", 2, beats=8, params=(("type", "hp"),)), A("bass_kill", 2, beats=4),
               A("gater", 1, where="drop", beats=8), A("slicer", 1, beats=4, params=(("order", "stutter"),)),
               A("flanger", 1, beats=32), A("noise_riser", 1, where="drop", beats=16), A("ramp_delay", 1, where="drop", beats=8)),
    "hard_techno": (A("echo_throw", 6, beats=0.5), A("slicer", 3, beats=4, params=(("order", "masher"),)),
                    A("gater", 2, where="drop", beats=8, params=(("step", 0.125),)), A("bass_kill", 3, beats=4),
                    A("pitch_roll", 2, where="drop", beats=4), A("noise_riser", 2, where="drop", beats=16)),
    "trance": (A("gater", 3, where="drop", beats=16), A("noise_riser", 3, where="drop", beats=16),
               A("filter_dip", 2, beats=8, calm=True), A("ramp_delay", 1, where="drop", beats=8), A("echo_throw", 2, beats=0.5)),
    "dnb": (A("echo_throw", 4, beats=0.5), A("rewind", 1, where="drop", beats=2), A("bass_kill", 2, beats=4),
            A("noise_riser", 2, where="drop", beats=16)),
    "pop": (A("echo_throw", 4, beats=0.5, calm=True), A("bass_kill", 2, beats=4), A("word_cut", 2, where="hook", beats=4)),
    "latin_club": (A("echo_throw", 3, beats=0.5), A("bass_kill", 2, beats=4)),
    "reggae": (A("echo_throw", 6, beats=0.5, params=(("delayBeats", 0.75), ("feedback", 0.65)), calm=True),
               A("rewind", 1, where="drop", beats=2)),
    "afro": (A("filter_dip", 2, beats=8, calm=True), A("echo_throw", 3, beats=0.5, calm=True)),
    "downtempo": (A("echo_throw", 2, beats=0.5, calm=True), A("filter_dip", 2, beats=8, calm=True)),
}


def _downbeats(track):
    rulebook._energy_downbeats(track)
    return track.get("downbeats") or []


def _phrase_starts(track):
    phrases = [float(p) for p in (track.get("phrases") or [])]
    if phrases:
        return phrases
    bar = float(track.get("bar_seconds") or 0.0)
    start = float(track.get("mix_in") or 0.0)
    end = float(track.get("duration") or track.get("mix_out") or 0.0)
    return [start + k * 8 * bar for k in range(int((end - start) / (8 * bar)) + 1)] if bar > 0 else []


def _drops(track):
    """Downbeat times where the bar energy jumps up (a drop inside the track)."""
    energy = track.get("bar_energy") or []
    out = []
    for k in range(4, len(energy)):
        if energy[k] - max(energy[k - 4:k]) >= DROP_JUMP:
            out.append(rulebook.bar_time(track, k))
    return out


def track_accents(track, style, span, seconds, calm, edm, rng, hooks=None, vocals=None, scale=1.0):
    """Accents inside one track's playing span [a, b] (file seconds), `seconds` it plays."""
    rules = [r for r in ACCENTS.get(style, ()) if (not r.edm or edm) and (not calm or r.calm)]
    if not rules or span[1] - span[0] <= 0:
        return []
    beat = _beat(track)
    a, b = span
    phrases = [p for p in _phrase_starts(track) if a < p < b]
    drops = [p for p in _drops(track) if a < p < b]
    hook_list = [h for h in (hooks or {}).get(track.get("track_id"), []) if a < h["start"] < b]
    found, used = [], set()
    for rule in rules:
        if len(found) >= (1 if calm else 2):
            break
        if rule.trick in used:
            continue
        want = rule.per_hour * seconds / 3600.0 * scale
        if rng.random() >= min(0.9, want):
            continue
        if rule.where == "hook":
            spots = [h["start"] for h in hook_list]
        elif rule.where == "drop":
            spots = drops
        else:
            spots = phrases
        spots = list(spots)
        rng.shuffle(spots)
        for land in spots:
            start = land - rule.beats * beat if rule.where != "hook" else land
            if rule.where == "hook":
                downs = _downbeats(track)
                prior = [d for d in downs if d <= land + 0.05]
                start = prior[-1] if prior else land
                land = start + rule.beats * beat
            if start < a or land > b:
                continue
            if any(abs(start - f["at"]) < MIN_APART_BARS * 4 * beat for f in found):
                continue
            # a trick that replaces the deck's sound never cuts into a known vocal
            if rule.trick in SLIP and rule.trick != "word_cut" and vocal_in(track, start, land, None, vocals):
                continue
            trick = {"name": rule.trick, "at": round(start, 3), "beats": rule.beats, "land": round(land, 3),
                     "bpm": round(float(track["bpm"]), 2)}
            for k, v in rule.params:
                trick[k] = [list(x) for x in v] if isinstance(v, tuple) and v and isinstance(v[0], tuple) else v
            if rule.where == "hook":
                trick["hook"] = min(hook_list, key=lambda h: abs(h["start"] - start))
            if rule.trick == "rewind":
                # pull up: spin back after the drop's first phrase, restart 16 bars before the drop
                trick["at"] = round(land + 8 * 4 * beat - rule.beats * beat, 3)
                trick["land"] = round(land + 8 * 4 * beat, 3)
                trick["restart"] = round(max(a, land - 16 * 4 * beat), 3)
                if trick["land"] > b:
                    continue
            trick["why"] = f"{rule.trick.replace('_', ' ')} {'into the drop' if rule.where == 'drop' else 'on the hook' if rule.where == 'hook' else 'on the phrase end'}"
            found.append(trick)
            used.add(rule.trick)
            break
    return sorted(found, key=lambda t: t["at"])


def add_track_accents(event, sequence, tracks, rng, hooks=None, vocals=None, phase_at=None):
    """Add in-track "tricks" to every planned track (away from its transitions).
    Returns the number added."""
    added = 0
    for i, entry in enumerate(tracks):
        if i >= len(sequence):
            break
        track = dict(sequence[i])
        bar = float(track.get("bar_seconds") or 2.0)
        play_from, mix_out = float(entry.get("play_from") or 0.0), float(entry.get("mix_out") or 0.0)
        prev = tracks[i - 1].get("transition") if i else None
        a = play_from + (int((prev or {}).get("bars") or 0) + EDGE_BARS) * bar
        b = mix_out - EDGE_BARS * bar
        # the outgoing transition's tricks start before mix_out (negative beats): stay clear
        mine = entry.get("transition") or {}
        first = min([t.get("at_beat", 0) for t in mine.get("tricks", [])] + [0])
        b = min(b, mix_out + first * bar / 4 - bar)
        phase = phase_at(event, entry.get("set_time", 0.0)) if phase_at and event else {}
        energy = phase.get("energy")
        style = rulebook.track_style(track.get("playlist"), track.get("bpm"))
        if phase.get("hard"):
            style = "hard_techno"
        edm = any(w in str(track.get("playlist") or "").lower().replace("_", " ") for w in EDM_WORDS)
        calm = energy is not None and energy < rulebook.CALM_ENERGY
        scale = CALM_SCALE if calm else PEAK_SCALE if energy is not None and energy >= rulebook.PEAK_ENERGY else 1.0
        found = track_accents(track, style, (a, b), max(0.0, mix_out - play_from), calm, edm, rng, hooks, vocals, scale)
        if found:
            entry["tricks"] = found
            entry.setdefault("reasons", []).extend(t["why"] for t in found)
            added += len(found)
    return added
