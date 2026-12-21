"""One placement pass for everything a DJ performs on top of the planned set
(dj-perform-contract.md section 4): key shifts, moves (cues, jumps, double
drops), extra decks, tricks and effects, in one fixed order, over one shared
ledger of what sounds where, then the checks.

Every step is optional and may place nothing: these are options the DJ picks
when they fit the music, never a quota. With the stub modules (step 0) a plan
comes out exactly as tricks.place_tricks made it before.
"""

import random
from dataclasses import dataclass, field

from . import fx, keys, layers, moves, scratch, tricks  # noqa: F401  (scratch: used by tricks via its hooks)


@dataclass
class Span:
    t0: float                 # set seconds
    t1: float
    deck: str                 # "t<i>" (track i's main deck), "C", "D" or "master"
    kind: str                 # e.g. "echo", "layer", "jump", a trick name
    family: str
    big: bool = False
    loud: bool = False
    track: int = -1
    ref: dict = None


class Ledger:
    """What the steps placed, in set seconds, so later steps fill around it."""

    def __init__(self):
        self.spans = []

    def add(self, t0, t1, deck, kind, family, big=False, loud=False, track=-1, ref=None):
        s = Span(float(t0), float(max(t0, t1)), deck, kind, family, big, loud, track, ref)
        self.spans.append(s)
        return s

    def overlapping(self, t0, t1, deck=None):
        return [s for s in self.spans if s.t0 < t1 and s.t1 > t0 and (deck is None or s.deck == deck)]

    def last(self, family=None, before=None):
        c = [s for s in self.spans if (family is None or s.family == family) and (before is None or s.t0 < before)]
        return max(c, key=lambda s: s.t0) if c else None

    def count(self, t0, t1, kind=None, family=None):
        return sum(1 for s in self.overlapping(t0, t1)
                   if (kind is None or s.kind == kind) and (family is None or s.family == family))

    def wet_channels(self, t0, t1):
        """Channels with an effect sounding in [t0, t1] (FX spans carry ref {"effect": True})."""
        return {s.deck for s in self.overlapping(t0, t1) if s.ref and s.ref.get("effect")}

    def busy_for_tricks(self, t0, t1, deck):
        """tricks.place_tricks' busy(): a trick slot taken on that deck by an earlier step."""
        return bool(self.overlapping(t0, t1, deck))


def jump_shift(track, file_t=None):
    """Seconds the track's jumps add before file second `file_t` (all of them when None)."""
    total = 0.0
    for j in track.get("jumps") or []:
        try:
            at, to = float(j["at"]), float(j["to"])
        except (KeyError, TypeError, ValueError):
            continue
        if file_t is None or at < file_t:
            total += at - to
    return total


@dataclass
class Context:
    event: dict
    sequence: list
    tracks: list
    seed: object
    hooks: dict
    vocals: dict
    phase_at: object
    ledger: Ledger = field(default_factory=Ledger)

    def rng(self, step):
        """Each step its own random stream: one step's choices never shift another's."""
        return random.Random(f"{step}-{self.seed}") if self.seed is not None else random.Random()

    def set_time(self, i, file_t):
        """Set seconds at which track i plays file second `file_t` (first pass, jumps counted)."""
        t = self.tracks[i]
        return float(t.get("set_time") or 0.0) + float(file_t) - float(t.get("play_from") or 0.0) + jump_shift(t, file_t)

    def phase(self, i):
        if not self.phase_at or not self.event:
            return {}
        return self.phase_at(self.event, float(self.tracks[i].get("set_time") or 0.0)) or {}

    def style(self, i):
        from . import rulebook
        t = self.sequence[i] if i < len(self.sequence) else self.tracks[i]
        return rulebook.track_style(t.get("playlist"), t.get("bpm_work") or t.get("bpm"))


def retime(tracks):
    """set_time of every track from the first one's: build_plan's arithmetic
    (play length, segue gap) plus what the jumps add."""
    if not tracks:
        return tracks
    clock = float(tracks[0].get("set_time") or 0.0)
    for t in tracks:
        t["set_time"] = round(clock, 1)
        play = float(t.get("mix_out") or 0.0) - float(t.get("play_from") or 0.0) + jump_shift(t)
        clock += max(1.0, play)
        tr = t.get("transition")
        if tr and tr.get("technique") == "segue":
            clock += float((tr.get("fx") or {}).get("gap_seconds") or 0.0)
    return tracks


def _ledger_tricks(ctx):
    """The tricks place_tricks put in, onto the ledger (in-track: their track's deck)."""
    for i, t in enumerate(ctx.tracks):
        bar = float(t.get("bar_seconds") or 0.0) or 2.0
        for a in t.get("tricks") or []:
            if a.get("at") is None:
                continue
            land = a.get("land", a["at"] + float(a.get("beats") or 4) * bar / 4)
            ctx.ledger.add(ctx.set_time(i, a["at"]), ctx.set_time(i, land), f"t{i}", a.get("name"),
                           tricks.family(a.get("name")), big=bool(a.get("big")), track=i, ref=a)


def set_checks(ctx):
    """Set-level taste notes over the whole ledger: NO_FX_DESERT at the peak, overuse per genre,
    restraint (calm vs peak), variety. HOOK(B2): the rules live in fx.set_notes."""
    return fx.set_notes(ctx)   # HOOK(B2)


CHECKS = (keys.check, moves.check, layers.check, fx.check, set_checks)


def place(event, sequence, tracks, seed, hooks, vocals, phase_at):
    """THE placement pass (contract 4.2), in this order: keys, moves (then
    retime), layers, tricks, effects, checks. Returns {"counts", "notes"}."""
    ctx = Context(event, sequence, tracks, seed, hooks or {}, vocals or {}, phase_at)
    counts = {}
    counts["keys"] = keys.plan_keys(ctx) or {}
    counts["moves"] = moves.plan_moves(ctx) or {}
    retime(tracks)
    counts["layers"] = layers.plan_layers(ctx) or {}
    counts["tricks"] = tricks.place_tricks(event, sequence, tracks, ctx.rng("tricks"), ctx.hooks, ctx.vocals,
                                           phase_at=phase_at, skip=fx.TRICK_NAMES, busy=ctx.ledger.busy_for_tricks)
    _ledger_tricks(ctx)
    counts["fx"] = fx.place_effects(ctx) or {}
    notes = []
    for check in CHECKS:
        notes.extend(check(ctx) or [])
    return {"counts": counts, "notes": notes[:40]}
