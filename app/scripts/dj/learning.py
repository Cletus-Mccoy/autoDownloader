"""The Resident DJ learns from how its sets went (data/dj/dj.db, tables dj_*).

The player view posts one event per thing that happens (track start, skip,
transition, volume, feedback...). Events are kept append-only in dj_events;
everything else here is rebuilt from them, so a rebuild can run any number of
times and always gives the same tables.

Evidence comes in three strengths:
  - what you say ("good"/"bad")                weight 3: the clearest signal there is
  - what you do (skip, replay, volume, nudge)  weight 0.3-1.5: real, but a skip may be
                                               about the mood, not the track
  - the DJ's own self-check of each mix        weight 1: objective, but only as good as
                                               the analysis it reads
Each piece decays with a half-life of HALF_LIFE_DAYS, and every score is a
Bayesian average that starts at 0 (neutral), so one skip never bans a track.

Scores land on three things: a track, a pair (a -> b) and a technique in a
context (bpm gap, key fit, energy step, set phase). The planner reads them via
load_learner(path); reading never fails, a broken or empty db gives neutral scores.

Who rebuilds: only the nightly job (dj_learn.py) runs rebuild(), which reads every
event and plan. Web requests (the planner, the "what I learned" panel) never do:
they read dj_scores and add the events that came in since that build on top, at
most MAX_LIVE_EVENTS of the newest, in memory only. So feedback from tonight's set
counts tonight, a request stays cheap however long the history is, and the night
redoes it properly (those live additions miss what happened before the build, such
as a mix that started before it, and their self-checks are not stored).

The player's library.db is never opened here.
"""

import bisect
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import contextmanager

from .analysis import FULL_ENERGY, camelot_compatible
from .planner import NeutralLearner, energy_bucket, tempo_gap   # one definition for both sides

SCHEMA = """
CREATE TABLE IF NOT EXISTS dj_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at   REAL NOT NULL,
    plan_id       TEXT,
    type          TEXT NOT NULL,
    track_id      INTEGER,
    next_track_id INTEGER,
    position      REAL,
    value         TEXT,
    technique     TEXT,
    bars          INTEGER,
    at            REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dj_events_plan ON dj_events (plan_id, at);
CREATE INDEX IF NOT EXISTS idx_dj_events_at ON dj_events (at);
CREATE TABLE IF NOT EXISTS dj_scores (
    kind    TEXT NOT NULL,
    key     TEXT NOT NULL,
    total   REAL NOT NULL,
    weight  REAL NOT NULL,
    count   INTEGER NOT NULL,
    last_at REAL,
    explore INTEGER NOT NULL DEFAULT 0,
    why     TEXT NOT NULL,
    PRIMARY KEY (kind, key)
);
CREATE TABLE IF NOT EXISTS dj_checks (
    event_id      INTEGER PRIMARY KEY,
    track_id      INTEGER,
    next_track_id INTEGER,
    score         REAL NOT NULL,
    parts         TEXT NOT NULL,
    checked_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS dj_learn_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            REAL NOT NULL,
    events        INTEGER NOT NULL,
    last_event_id INTEGER NOT NULL,
    snapshot      TEXT NOT NULL,
    changes       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dj_state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS dj_external (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    source   TEXT NOT NULL,
    kind     TEXT NOT NULL,
    key      TEXT NOT NULL,
    value    REAL NOT NULL,
    weight   REAL NOT NULL,
    at       REAL NOT NULL,
    reason   TEXT NOT NULL,
    added_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dj_external_source ON dj_external (source);
"""

# "error": a track the player could not play (broken stream). Stored for the
# counts, never scored: it says nothing about the listener's taste.
# "trick", "beat_jump", "fx", "layer": what the DJ performed (the perform push). Stored
# for the record and the notes view, never scored.
# "starve", "gap": the player's sound health (dj_view.js watchSound): the audio clock fell
# behind the wall clock while a set played (the output went silent that long), or the page's
# main thread was held up. Value "<ms> ms, ..." in words. Stored for diagnosis, never scored.
EVENT_TYPES = ("track_start", "track_end", "skip", "transition_start", "transition_end",
               "feedback", "volume", "replay", "nudge", "replan", "error", "note",
               "trick", "beat_jump", "fx", "layer", "starve", "gap")
TECHNIQUES = ("blend", "bass_swap", "filter", "echo_out", "cut", "loop_blend", "loop_bass", "chop",
              "spinback", "brake", "echo_throw", "scratch_in", "reverb_wash", "segue", "breakdown_swap", "drop_in")
# a loop technique is judged as the mix it is built on
LOOP_BASE = {"loop_blend": "blend", "loop_bass": "bass_swap"}
# every technique's base for the self-check: the loops as their mix; the rulebook's
# no-grid accents as a cut (one downbeat, no shared grid) or as the echo-out (a tail)
TECHNIQUE_BASE = {**LOOP_BASE, "spinback": "cut", "brake": "cut", "scratch_in": "cut", "segue": "cut",
                  "echo_throw": "echo_out", "reverb_wash": "echo_out",
                  "breakdown_swap": "cut", "drop_in": "cut"}
MAX_BATCH = 200                 # events per POST
MAX_TEXT = 300                  # characters of a nudge / note / value text
MAX_PLAN_ID = 64
MAX_ID = 2 ** 31 - 1            # track ids are sqlite rowids; bigger is junk (and an OverflowError past 2**63)
MAX_LIVE_EVENTS = 300           # events since the last build that a request adds on top of the stored scores

HALF_LIFE_DAYS = 90             # a mix from three months ago counts half
PRIOR_TRACK = 3.0               # weight of the neutral prior: a lone skip (-1, w1) gives -0.25
PRIOR_PAIR = 3.0
PRIOR_TECHNIQUE = 5.0           # techniques back off to the coarser context, so a few points move less
PRIOR_PREF = 4.0
PREF_TRACK_CAP = 1.0            # most weight one track brings to its playlist's / energy band's preference
EXPLORE_SHARE = 0.10
PLAN_KEEP_DAYS = 30             # planned but never played: the nightly job deletes the plan after this
EXPLORE_BONUS = 1.5             # good evidence on an explored transition weighs more: it gets promoted

W_SAID = 3.0
W_NOTE = 0.8 * W_SAID           # a written note with a clear verdict: almost a good/bad press
NOTE_TAG_MIN = 3                # notes with the same tag and technique before the summary mentions it
W_SELF_CHECK = 1.0

# Evidence from outside the user's own sets (transitions found in other DJs' mixes,
# dj/sets.py). Capped well below W_SAID: someone else's taste never outvotes his.
W_EXTERNAL_MAX = 1.0
EXTERNAL_KINDS = ("track", "pair", "technique", "length")
MAX_EXTERNAL_ITEMS = 5000
MIN_LENGTH_SAMPLES = 3

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "and", "with", "for", "from", "end", "start", "around", "some", "set", "music",
         "party", "night", "evening", "minutes", "min", "hour", "hours", "peak", "chill", "more", "less",
         "then", "into", "our", "my", "a", "an", "of", "on", "at", "to", "in"}


# ── events in ────────────────────────────────────────────────────────────
def _num(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or value < low or value > high:
        return None
    return value


def validate_event(raw, now=None):
    """One event from the view -> (clean dict, None) or (None, reason)."""
    now = time.time() if now is None else now
    if not isinstance(raw, dict):
        return None, "an event must be an object"
    kind = raw.get("type")
    if kind not in EVENT_TYPES:
        return None, f"type must be one of {', '.join(EVENT_TYPES)}"
    event = {"type": kind, "received_at": now}

    plan_id = raw.get("plan_id")
    if plan_id is not None and (not isinstance(plan_id, str) or len(plan_id) > MAX_PLAN_ID):
        return None, "plan_id must be a short string"
    event["plan_id"] = plan_id or None

    for field in ("track_id", "next_track_id"):
        value = raw.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)
                                  or not 1 <= value <= MAX_ID):
            return None, f"{field} must be a track id (1..{MAX_ID})"
        event[field] = value
    if kind not in ("nudge", "replan") and event["track_id"] is None:
        return None, f"{kind} needs a track_id"
    if (kind.startswith("transition") or kind == "note") and event["next_track_id"] is None:
        return None, f"{kind} needs a next_track_id"

    position = raw.get("position")
    if position is not None:
        position = _num(position, 0, 24 * 3600)
        if position is None:
            return None, "position must be seconds into the track"
    event["position"] = position

    technique = raw.get("technique")
    if technique is not None and technique not in TECHNIQUES:
        return None, f"technique must be one of {', '.join(TECHNIQUES)}"
    event["technique"] = technique
    bars = raw.get("bars")
    lo = -128 if kind == "beat_jump" else 1          # a beat jump back has negative bars
    if bars is not None and (isinstance(bars, bool) or not isinstance(bars, int) or not lo <= bars <= 128 or bars == 0):
        return None, f"bars must be {lo}..128" if lo == 1 else "bars must be -128..128, not 0"
    event["bars"] = bars

    value = raw.get("value")
    if kind == "feedback":
        if value not in ("good", "bad") and _num(value, -1, 1) is None:
            return None, "feedback value must be good, bad or a number -1..1"
    elif kind == "volume":
        if _num(value, 0, 1) is None:
            return None, "volume value must be a level 0..1"
    elif kind == "note":
        if not isinstance(value, str) or not value.strip():
            return None, "a note needs its text as value"
        value = value.strip()[:MAX_TEXT]
    elif value is not None:
        if isinstance(value, str):
            value = value.strip()[:MAX_TEXT]
        elif _num(value, -1e6, 1e6) is None:
            return None, "value must be a short text or a number"
    event["value"] = value

    at = _num(raw.get("at"), 1.5e9, now + 86400) if raw.get("at") is not None else None
    event["at"] = at if at is not None else now     # a broken client clock falls back to arrival time
    return event, None


# ── notes: what the listener wrote about a transition ───────────────────
# Plain word rules, English first, then Dutch. A sentiment word right after a
# negation ("not bad", "niet goed", "no clash") flips; clauses end at punctuation.
NOTE_POSITIVE = {"great", "nice", "good", "love", "loved", "lovely", "smooth", "perfect", "fire", "amazing",
                 "awesome", "beautiful", "sick", "clean", "tight",
                 "goed", "mooi", "lekker", "prima", "strak", "vet", "geweldig", "top"}
NOTE_NEGATIVE = {"bad", "awful", "terrible", "horrible", "muddy", "clash", "clashed", "clashes", "clashing",
                 "messy", "off", "wrong", "hate", "hated", "ugly", "rough", "trainwreck",
                 "slecht", "lelijk", "rommelig", "vals", "fout"}
NOTE_NEGATIONS = {"not", "no", "never", "hardly", "without", "niet", "geen", "nooit"}
NOTE_TAGS = ("too_long", "too_short", "too_early", "too_late", "bass_clash", "vocal_clash", "key_clash",
             "energy_drop", "great_drop")
_TOO = {"long": "too_long", "lang": "too_long", "short": "too_short", "kort": "too_short",
        "early": "too_early", "soon": "too_early", "vroeg": "too_early", "late": "too_late", "laat": "too_late"}
_CLASHY = {"clash", "clashed", "clashes", "clashing", "muddy", "fight", "fighting", "double", "messy",
           "botsen", "botst", "dubbel"}
_BASS = {"bass", "basses", "bassline", "basslines", "bas", "baslijn", "kick", "kicks"}
_VOCAL = {"vocal", "vocals", "voice", "voices", "singing", "singer", "lyrics", "zang", "stem", "stemmen"}
_DROPPY = {"drop", "dropped", "drops", "dip", "dipped", "died", "dies", "lost", "down", "zakt", "weg"}
_NOTE_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _negated(tokens, i, window=2):
    return any(t in NOTE_NEGATIONS or t.endswith("n't") for t in tokens[max(0, i - window):i])


def parse_note(text):
    """(verdict -1..1 or None, tags) from a note about a transition.

    The verdict is (positive - negative) / (positive + negative) over the sentiment
    words (a "too long" / "te laat" style complaint counts as a negative word);
    None when the note says neither. Tags name the problem (NOTE_TAGS)."""
    if not isinstance(text, str):
        return None, []
    pos = neg = 0
    tags = []

    def tag(name):
        if name not in tags:
            tags.append(name)
    for clause in re.split(r"[.,;:!?\n]+", text.lower().replace("\u2019", "'")):
        tokens = _NOTE_TOKEN.findall(clause)
        words = set(tokens)
        joined = " ".join(tokens)
        positive_here = False
        for i, t in enumerate(tokens):
            if t in ("too", "te") and i + 1 < len(tokens) and tokens[i + 1] in _TOO:
                if not _negated(tokens, i):
                    tag(_TOO[tokens[i + 1]])
                    neg += 1
                continue
            if t == "wreck" and i and tokens[i - 1] == "train":
                t = "trainwreck"
            good, bad = t in NOTE_POSITIVE, t in NOTE_NEGATIVE
            if not (good or bad):
                continue
            if _negated(tokens, i):
                good, bad = bad, good
            pos += good
            neg += bad
            positive_here = positive_here or good
        clashing = bool(words & _CLASHY) and not any(
            t in _CLASHY and _negated(tokens, i) for i, t in enumerate(tokens))
        if clashing and words & _BASS:
            tag("bass_clash")
        if clashing and words & _VOCAL:
            tag("vocal_clash")
        if ("key" in words or "keys" in words or "toonsoort" in words) and (clashing or words & {"off", "wrong", "fout"}) \
                or "off key" in joined or "out of key" in joined or "vals" in words:
            tag("key_clash")
        if ("energy" in words or "energie" in words or "vibe" in words) and words & _DROPPY:
            tag("energy_drop")
            if not words & (NOTE_NEGATIVE | NOTE_POSITIVE):
                neg += 1
        elif words & {"drop", "drops"} and positive_here:
            tag("great_drop")
    if not pos and not neg:
        return None, tags
    return round((pos - neg) / (pos + neg), 3), tags


# ── scoring helpers (shared with the planner) ───────────────────────────
def gap_bucket(pct):
    if pct is None:
        return "?"
    pct = abs(pct)
    return "0-2" if pct <= 2 else "2-5" if pct <= 5 else "5-8" if pct <= 8 else "8+"


def step_bucket(step):
    if isinstance(step, str):
        return step if step in ("up", "down", "flat") else "?"
    if step is None or isinstance(step, bool):
        return "?"
    return "up" if step > 0.08 else "down" if step < -0.08 else "flat"


def context_keys(technique, context=None):
    """Coarse to fine keys for a technique in a context. Every level is learned,
    and a query backs off from the finest level to the coarser ones."""
    context = context or {}
    key_ok = context.get("key_ok")
    phase = str(context.get("phase") or "?").strip().lower()[:30] or "?"
    parts = [f"gap:{gap_bucket(context.get('bpm_gap_pct'))}",
             f"key:{'ok' if key_ok is True else 'clash' if key_ok is False else '?'}",
             f"step:{step_bucket(context.get('energy_step'))}",
             f"phase:{phase}"]
    keys = [str(technique)]
    for part in parts:
        keys.append(f"{keys[-1]}|{part}")
    return keys


def bpm_band(bpm):
    """124 -> '120-130'; None -> '?'."""
    if isinstance(bpm, bool) or not isinstance(bpm, (int, float)) or not math.isfinite(bpm) or bpm <= 0:
        return "?"
    low = int(bpm // 10 * 10)
    return f"{low}-{low + 10}"


def bar_bucket(bars):
    """Overlap length to the nearest planner size: 0 (a cut), 1, 2, 4, 8, 16, 32 or 64 bars."""
    if bars is None or bars < 1:
        return 0
    return min((1, 2, 4, 8, 16, 32, 64), key=lambda b: abs(math.log2(b) - math.log2(bars)))


def validate_external(item, now):
    """One external evidence item -> (clean dict, None) or (None, reason)."""
    if not isinstance(item, dict):
        return None, "an item must be an object"
    kind, key = item.get("kind"), item.get("key")
    if kind not in EXTERNAL_KINDS:
        return None, f"kind must be one of {', '.join(EXTERNAL_KINDS)}"
    if not isinstance(key, str) or not key or len(key) > MAX_TEXT:
        return None, "key must be a short string"
    if kind == "pair" and not re.fullmatch(r"\d+>\d+", key):
        return None, "a pair key is 'from_id>to_id'"
    if kind == "track" and not key.isdigit():
        return None, "a track key is a track id"
    value = _num(item.get("value"), 0, 128) if kind == "length" else _num(item.get("value"), -1, 1)
    if value is None:
        return None, "value must be bars 0..128 for length, -1..1 otherwise"
    weight = _num(item.get("weight"), 0, 1e6)
    if not weight:
        return None, "weight must be a positive number"
    at = _num(item.get("at"), 1.5e9, now + 86400) if item.get("at") is not None else None
    reason = str(item.get("reason") or "external evidence")[:MAX_TEXT]
    return {"kind": kind, "key": key, "value": value, "weight": min(weight, W_EXTERNAL_MAX),
            "at": at if at is not None else now, "reason": reason}, None


def words(text):
    """Event kind words: 'BBQ with friends' -> ['bbq', 'friends']."""
    return sorted({w for w in _WORD.findall(str(text or "").lower()) if len(w) >= 3 and w not in _STOP})


def shrink(total, weight, prior_weight, prior_mean=0.0):
    """Bayesian average toward prior_mean, clamped to -1..1."""
    value = (total + prior_weight * prior_mean) / (weight + prior_weight)
    return max(-1.0, min(1.0, value))


def _clamp(x):
    return max(-1.0, min(1.0, x))


# ── self-check of one transition ────────────────────────────────────────
def _nearest(times, t):
    """Index of the time nearest t in a sorted list."""
    i = bisect.bisect_left(times, t)
    if i <= 0:
        return 0
    if i >= len(times):
        return len(times) - 1
    return i if times[i] - t < t - times[i - 1] else i - 1


def _on_grid(analysis, t):
    """+1 on a phrase start, +0.2 on a downbeat only, -1 off the grid; times confidence."""
    downbeats = analysis.get("downbeats") or []
    if t is None or not downbeats:
        return None, None
    tol = max(0.08, 0.1 * (analysis.get("bar_seconds") or 2.0))
    phrases = analysis.get("phrases") or []
    down_conf = analysis.get("downbeat_confidence")
    down_conf = 0.5 if down_conf is None else down_conf
    if phrases and abs(phrases[_nearest(phrases, t)] - t) <= tol:
        phrase_conf = analysis.get("phrase_confidence") or 0.0
        return down_conf * (0.5 + 0.5 * phrase_conf), "phrase"
    if abs(downbeats[_nearest(downbeats, t)] - t) <= tol:
        return 0.2 * down_conf, "downbeat"
    return -down_conf, "off"


def check_transition(a, b, technique=None, bars=None, mix_out=None, play_from=None):
    """Quality of a played transition from a's and b's analyses: -1..1 plus the parts.

    Parts, each -1..1: tempo gap, Camelot fit, loudness jump (replay gain), whether
    the mix points sat on phrases/downbeats, and how much of the overlap had both
    tracks at full energy. A cut needs neither matching tempo nor key and has no
    overlap, so those parts count less or not at all there. A loop technique is
    weighed as the mix it is built on, a spinback, brake or scratch-in as a cut,
    an echo throw or reverb wash as an echo-out (TECHNIQUE_BASE).
    """
    technique = TECHNIQUE_BASE.get(technique, technique or "blend")
    bars = bars or 16
    mix_out = mix_out if mix_out is not None else a.get("mix_out")
    play_from = play_from if play_from is not None else (b.get("mix_in") or 0.0)
    parts, weights, notes = {}, {}, []

    if a.get("bpm") and b.get("bpm"):
        pct = tempo_gap(a["bpm"], b["bpm"])
        parts["tempo"] = _clamp(1 - 2 * (pct - 1) / 7)
        weights["tempo"] = 0.3 if technique == "cut" else 1.0
        if pct > 4:
            notes.append(f"{pct:.0f}% tempo gap")
    if a.get("camelot") and b.get("camelot"):
        ok = camelot_compatible(a["camelot"], b["camelot"])
        parts["key"] = 1.0 if ok else -1.0
        weights["key"] = 0.3 if technique in ("cut", "echo_out") else 0.5 if technique == "chop" else 1.0
        if not ok:
            notes.append(f"key clash {a['camelot']} -> {b['camelot']}")
    gain_a, gain_b = a.get("replay_gain"), b.get("replay_gain")
    if gain_a is None or gain_b is None:
        gain_a, gain_b = a.get("energy"), b.get("energy")      # dBFS of the loud part
    if gain_a is not None and gain_b is not None:
        jump = abs(gain_a - gain_b)
        parts["loudness"] = _clamp(1 - 2 * (jump - 1) / 5)
        weights["loudness"] = 0.7
        if jump > 3:
            notes.append(f"loudness jump of {jump:.0f} dB")
    sides = [s for s in (_on_grid(a, mix_out), _on_grid(b, play_from)) if s[0] is not None]
    if sides:
        parts["grid"] = sum(s[0] for s in sides) / len(sides)
        weights["grid"] = 1.0
        if any(s[1] == "off" for s in sides):
            notes.append("a mix point missed the downbeat")
    energy_a, energy_b = a.get("bar_energy") or [], b.get("bar_energy") or []
    if technique not in ("cut", "chop") and bars > 1 and energy_a and energy_b \
            and a.get("downbeats") and b.get("downbeats") and mix_out is not None:
        ia = _nearest(a["downbeats"], mix_out)
        ib = _nearest(b["downbeats"], play_from)
        pairs = list(zip(energy_a[ia:ia + bars], energy_b[ib:ib + bars]))
        if pairs:
            clash = sum(1 for x, y in pairs if x >= FULL_ENERGY and y >= FULL_ENERGY) / len(pairs)
            parts["overlap"] = _clamp(1 - 2 * clash)
            weights["overlap"] = 1.0 if technique == "blend" else 0.5
            if clash >= 0.5:
                notes.append("both tracks at full energy for most of the overlap")
    total = sum(weights.values())
    if not total:
        return None
    score = sum(parts[k] * weights[k] for k in parts) / total
    return {"score": round(score, 3), "parts": {k: round(v, 3) for k, v in parts.items()}, "notes": notes}


# ── the learner ─────────────────────────────────────────────────────────
# NeutralLearner (from the planner) is the interface with no opinions. The learner
# explores EXPLORE_SHARE of the transitions, also before it has data (its fallback
# in load_learner does too); build_plan keeps two experiments apart.
class Learner(NeutralLearner):
    def __init__(self, path):
        super().__init__(explore_share=EXPLORE_SHARE)
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
        self._scores = None

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # events
    def add_events(self, events):
        """Store validated events. Returns their ids."""
        ids = []
        with self._conn() as c:
            for e in events:
                cur = c.execute(
                    "INSERT INTO dj_events (received_at, plan_id, type, track_id, next_track_id, position, "
                    "value, technique, bars, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (e["received_at"], e.get("plan_id"), e["type"], e.get("track_id"), e.get("next_track_id"),
                     e.get("position"), None if e.get("value") is None else json.dumps(e["value"]),
                     e.get("technique"), e.get("bars"), e["at"]))
                ids.append(cur.lastrowid)
        self._scores = None
        return ids

    # evidence from outside the user's own sets
    def add_external_evidence(self, source, items, now=None):
        """Store evidence that does not come from the user's own sets, e.g. the
        transitions dj/sets.py found in another DJ's mix. Each item:
        {kind: track|pair|technique|length, key, value, weight, at, reason}.

        Everything stored earlier under the same source is replaced, so scanning a mix
        again never counts it twice; items=[] removes the source. Weights are capped at
        W_EXTERNAL_MAX (the user's own good/bad weighs W_SAID). track, pair and technique
        items join the scores at the next rebuild (the nightly job, or the caller, never a
        request) and decay like events; length items feed transition_lengths() at once. Raises ValueError on a bad item, storing nothing.
        Returns how many items were stored."""
        now = time.time() if now is None else now
        if not isinstance(source, str) or not source.strip() or len(source) > MAX_TEXT:
            raise ValueError("source must be a short name, e.g. 'mix:some-mix'")
        items = list(items or [])
        if len(items) > MAX_EXTERNAL_ITEMS:
            raise ValueError(f"at most {MAX_EXTERNAL_ITEMS} items per source")
        clean = []
        for i, item in enumerate(items):
            row, error = validate_external(item, now)
            if error:
                raise ValueError(f"item {i}: {error}")
            clean.append(row)
        with self._conn() as c:
            c.execute("DELETE FROM dj_external WHERE source=?", (source,))
            c.executemany("INSERT INTO dj_external (source, kind, key, value, weight, at, reason, added_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          [(source, r["kind"], r["key"], r["value"], r["weight"], r["at"], r["reason"], now)
                           for r in clean])
        self._scores = None
        return len(clean)

    def external_sources(self):
        """{source: number of items}, e.g. which mixes were scanned."""
        with self._conn() as c:
            return {r[0]: r[1] for r in c.execute("SELECT source, COUNT(*) FROM dj_external GROUP BY source")}

    def transition_lengths(self, genre=None, bpm=None, min_count=MIN_LENGTH_SAMPLES):
        """How long DJs overlap two tracks, from scanned mixes: {level, count, median_bars,
        bars: {bucket: share}, techniques: {name: share}}. Backs off from playlist + bpm
        band to the playlist alone, the bpm band alone, then everything."""
        with self._conn() as c:
            rows = [(r["key"], r["value"], r["weight"])
                    for r in c.execute("SELECT key, value, weight FROM dj_external WHERE kind='length'")]
        parsed = []
        for key, value, weight in rows:
            parts = key.split("|", 2)
            if len(parts) == 3:
                parsed.append((parts[0], parts[1], parts[2], value, weight))
        band = bpm_band(bpm) if bpm is not None else None
        levels = []
        if genre is not None and band is not None:
            levels.append(("playlist+bpm", lambda g, b: g == genre and b == band))
        if genre is not None:
            levels.append(("playlist", lambda g, b: g == genre))
        if band is not None:
            levels.append(("bpm", lambda g, b: b == band))
        levels.append(("all", lambda g, b: True))
        for name, keep in levels:
            chosen = [p for p in parsed if keep(p[0], p[1])]
            if len(chosen) < min_count:
                continue
            total = sum(p[4] for p in chosen)
            bars, techniques = defaultdict(float), defaultdict(float)
            for _, _, technique, value, weight in chosen:
                bars[str(bar_bucket(value))] += weight / total
                techniques[technique] += weight / total
            ordered = sorted(chosen, key=lambda p: p[3])
            half, run, median = total / 2, 0.0, ordered[-1][3]
            for p in ordered:
                run += p[4]
                if run >= half:
                    median = p[3]
                    break
            return {"level": name, "count": len(chosen), "median_bars": round(median, 2),
                    "bars": {k: round(v, 3) for k, v in sorted(bars.items(), key=lambda kv: int(kv[0]))},
                    "techniques": {k: round(v, 3) for k, v in sorted(techniques.items())}}
        return NeutralLearner.transition_lengths(self)

    # scores
    def _state(self, c, key):
        row = c.execute("SELECT value FROM dj_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _load(self, now=None):
        """Scores in memory: the stored ones plus the events since the last build.

        Never rebuilds (that is the nightly job): it reads at most MAX_LIVE_EVENTS new
        events, only the plans and analyses they mention, and writes nothing."""
        if self._scores is not None:
            return self._scores
        scores = defaultdict(dict)
        with self._conn() as c:
            for r in c.execute("SELECT * FROM dj_scores"):
                scores[r["kind"]][r["key"]] = (r["total"], r["weight"], r["count"], bool(r["explore"]))
            built = int(self._state(c, "built_upto") or 0)
            events = [dict(r) for r in c.execute(
                "SELECT * FROM dj_events WHERE id>? ORDER BY id DESC LIMIT ?", (built, MAX_LIVE_EVENTS))]
            if events:
                plans = _read_plans(c, {e["plan_id"] for e in events if e["plan_id"]})
                analyses = _read_analyses(c, {e[k] for e in events for k in ("track_id", "next_track_id") if e[k]})
                ids = [e["id"] for e in events]
                checks = {r["event_id"]: r["score"] for r in c.execute(
                    f"SELECT event_id, score FROM dj_checks WHERE event_id IN ({', '.join('?' * len(ids))})", ids)}
        if events:
            builder = _build(events, time.time() if now is None else now, plans, analyses, checks)
            for (kind, key), acc in builder.acc.items():
                total, weight, count, explore = scores[kind].get(key, (0.0, 0.0, 0, False))
                scores[kind][key] = (total + acc["total"], weight + acc["weight"], count + acc["count"],
                                     explore or acc["explore"])
        self._scores = scores
        return scores

    def _shrunk(self, kind, key, prior):
        row = self._load()[kind].get(key)
        return 0.0 if row is None else shrink(row[0], row[1], prior)

    def track_score(self, track_id):
        return round(self._shrunk("track", str(track_id), PRIOR_TRACK), 3)

    def pair_score(self, a, b):
        return round(self._shrunk("pair", f"{a}>{b}", PRIOR_PAIR), 3)

    def technique_score(self, technique, context=None):
        """Backs off from the technique alone to the finest context: each level's
        mean is the prior of the next finer level.

        Every event lands on all levels of its context, so each level only counts
        the evidence its finer level (along this context) does not have: one event
        is counted once, not once per level. Otherwise one "bad" would sink through
        five priors in a row and land near -1."""
        table = self._load()["technique"]
        rows = [table.get(key) for key in context_keys(technique, context)]
        mean = 0.0
        for i, row in enumerate(rows):
            if not row:
                continue
            total, weight = row[0], row[1]
            finer = rows[i + 1] if i + 1 < len(rows) else None
            if finer:
                total, weight = total - finer[0], max(0.0, weight - finer[1])
            mean = shrink(total, weight, PRIOR_TECHNIQUE, mean)
        return round(mean, 3)

    def event_preferences(self, kind):
        """{'playlists': {name: score}, 'energy': {'low'|'mid'|'high': score}, 'observations': n}
        from how tracks did in earlier sets whose description shared a word with `kind`.

        Per shared word, every track brings at most PREF_TRACK_CAP weight to its
        playlist's and energy band's score, which is then shrunk toward 0 with
        PRIOR_PREF; the scores are averaged over the shared words. So a few skips of
        one song mostly lower that song (its track score), a playlist needs several
        of its tracks to agree, and more shared words do not strengthen the evidence.
        'observations' is the event count of the best-covered shared word (playlists or energy)."""
        table = self._load()["pref"]
        wanted = set(words(kind))
        # word -> what -> name -> [capped total, capped weight]; (word, what) -> events seen
        per_word = defaultdict(lambda: {"playlist": defaultdict(lambda: [0.0, 0.0]),
                                        "energy": defaultdict(lambda: [0.0, 0.0])})
        seen = Counter()
        for key, (total, weight, count, _) in table.items():
            word, what, rest = key.split("|", 2)
            if word not in wanted or what not in ("playlist", "energy"):
                continue
            track, sep, name = rest.partition("|")
            if not (sep and track.startswith("t")):
                name = rest                 # a row from before the per-track keys: one "track"
            if weight <= 0:
                continue
            capped = min(weight, PREF_TRACK_CAP)
            acc = per_word[word][what][name]
            acc[0] += total / weight * capped
            acc[1] += capped
            seen[(word, what)] += count
        out = {"playlist": defaultdict(list), "energy": defaultdict(list)}
        for by_what in per_word.values():
            for what, names in by_what.items():
                for name, (total, weight) in names.items():
                    out[what][name].append(shrink(total, weight, PRIOR_PREF))
        mean = lambda xs: round(sum(xs) / len(xs), 3)
        return {"playlists": {n: mean(xs) for n, xs in out["playlist"].items()},
                "energy": {n: mean(xs) for n, xs in out["energy"].items()},
                "observations": max(seen.values(), default=0)}

    # rebuild
    def rebuild(self, now=None, snapshot=False, recheck=False):
        """Recompute dj_scores from every event. Same events, same tables.
        snapshot=True (the nightly run) also records what changed since the last snapshot."""
        now = time.time() if now is None else now
        with self._conn() as c:
            events = [dict(r) for r in c.execute("SELECT * FROM dj_events ORDER BY id")]
            plans = _read_plans(c)
            analyses = _read_analyses(c, {e[k] for e in events for k in ("track_id", "next_track_id") if e[k]})
            if recheck:
                c.execute("DELETE FROM dj_checks")
            checks = {r["event_id"]: r["score"] for r in c.execute("SELECT event_id, score FROM dj_checks")}
            externals = [dict(r) for r in c.execute(
                "SELECT kind, key, value, weight, at, reason FROM dj_external WHERE kind != 'length' ORDER BY id")]
        builder = _build(events, now, plans, analyses, checks)
        for x in externals:
            builder.add(x["kind"], x["key"], x["value"], x["weight"], x["at"], x["reason"])
        last_id = events[-1]["id"] if events else 0
        with self._conn() as c:
            for event_id, (a, b, result) in builder.new_checks.items():
                c.execute("INSERT OR REPLACE INTO dj_checks VALUES (?, ?, ?, ?, ?, ?)",
                          (event_id, a, b, result["score"], json.dumps(result), now))
            c.execute("DELETE FROM dj_scores")
            for (kind, key), acc in builder.acc.items():
                c.execute("INSERT INTO dj_scores VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (kind, key, acc["total"], acc["weight"], acc["count"], acc["last_at"],
                           int(acc["explore"]), json.dumps(dict(acc["why"]))))
            c.execute("INSERT OR REPLACE INTO dj_state VALUES ('built_upto', ?)", (str(last_id),))
            c.execute("INSERT OR REPLACE INTO dj_state VALUES ('built_at', ?)", (str(now),))
            changes = []
            if snapshot:
                snap = {f"{k}|{key}": [round(shrink(acc["total"], acc["weight"], _PRIORS[k]), 3), acc["count"]]
                        for (k, key), acc in builder.acc.items() if k in ("track", "pair", "technique")}
                prev = c.execute("SELECT snapshot FROM dj_learn_runs ORDER BY id DESC LIMIT 1").fetchone()
                changes = _changes(json.loads(prev[0]) if prev else {}, snap, builder.acc, _names(plans))
                c.execute("INSERT INTO dj_learn_runs (at, events, last_event_id, snapshot, changes) "
                          "VALUES (?, ?, ?, ?, ?)", (now, len(events), last_id, json.dumps(snap), json.dumps(changes)))
        self._scores = None
        return {"events": len(events), "scores": len(builder.acc), "checked": len(builder.new_checks),
                "changes": changes}

    def prune_plans(self, now=None, days=PLAN_KEEP_DAYS):
        """Delete saved plans older than `days` that no event points at (planned,
        never played). Played plans stay: the rebuild reads them. Nightly job only."""
        now = time.time() if now is None else now
        with self._conn() as c:
            try:
                cur = c.execute("DELETE FROM dj_plans WHERE created_at < ? AND plan_id NOT IN "
                                "(SELECT plan_id FROM dj_events WHERE plan_id IS NOT NULL)", (now - days * 86400,))
            except sqlite3.OperationalError:       # the planner never ran: no dj_plans table
                return 0
            return cur.rowcount

    # the "what I learned" panel
    def summary(self, now=None, limit=5):
        """As of the last build (built_at): the lists read dj_scores, the counts every
        event. Reads only the plans that name the tracks it lists, never all of them."""
        now = time.time() if now is None else now
        week = now - 7 * 86400
        with self._conn() as c:
            total = c.execute("SELECT COUNT(*) FROM dj_events").fetchone()[0]
            by_type = {r[0]: r[1] for r in c.execute(
                "SELECT type, COUNT(*) FROM dj_events WHERE at>=? GROUP BY type", (week,))}
            sets = c.execute("SELECT COUNT(DISTINCT plan_id) FROM dj_events WHERE at>=? AND plan_id IS NOT NULL",
                             (week,)).fetchone()[0]
            rows = [dict(r) for r in c.execute("SELECT * FROM dj_scores")]
            checks = c.execute("SELECT COUNT(*), AVG(score) FROM dj_checks").fetchone()
            run = c.execute("SELECT at, changes FROM dj_learn_runs ORDER BY id DESC LIMIT 1").fetchone()
            note_rows = c.execute("SELECT technique, value FROM dj_events WHERE type='note' "
                                  "ORDER BY id DESC LIMIT 1000").fetchall()
            built_at = self._state(c, "built_at")

        def scored(kind, min_count=1):
            out = []
            for r in rows:
                if r["kind"] == kind and r["count"] >= min_count:
                    out.append((shrink(r["total"], r["weight"], _PRIORS[kind]), r))
            return sorted(out, key=lambda x: -x[0])

        pairs = scored("pair")
        shown = pairs[:max(limit, 2)] + pairs[::-1][:max(limit, 2)] + [(s, r) for s, r in pairs if r["explore"]][:limit]
        wanted = {int(x) for _, r in shown for x in r["key"].split(">")}
        names = _names(self._plans_naming(wanted))

        def pair_item(s, r):
            a, b = r["key"].split(">")
            return {"from": int(a), "to": int(b), "from_name": names.get(int(a)), "to_name": names.get(int(b)),
                    "score": round(s, 3), "count": r["count"], "explored": bool(r["explore"]),
                    "why": _why_text(json.loads(r["why"]))}

        techniques = [(s, r) for s, r in scored("technique", 2) if "|" not in r["key"] or r["key"].count("|") == 1]
        sentences = []
        if total == 0:
            sentences.append("Nothing learned yet: play a set and I start learning from what you skip, replay and say.")
        else:
            sentences.append(f"This week: {sets} set(s), {sum(by_type.values())} things noticed "
                             f"({by_type.get('skip', 0)} skips, {by_type.get('feedback', 0)} times you told me "
                             f"good or bad, {by_type.get('transition_end', 0)} mixes played out).")
        if checks[0]:
            sentences.append(f"I checked {checks[0]} of my own mixes; average quality {checks[1]:+.2f} on -1..1.")
        for s, r in pairs[:2]:
            if s > 0.15:
                p = pair_item(s, r)
                sentences.append(f"{_label(p['from'], names)} into {_label(p['to'], names)} works ({p['why']}).")
        for s, r in pairs[::-1][:2]:
            if s < -0.15:
                p = pair_item(s, r)
                sentences.append(f"{_label(p['from'], names)} into {_label(p['to'], names)} does not ({p['why']}).")
        for s, r in techniques[:2]:
            if s > 0.15:
                sentences.append(f"{_technique_text(r['key'])} works well ({_why_text(json.loads(r['why']))}).")
        note_tags = _note_tags(note_rows)
        for item in note_tags:
            if item["count"] >= NOTE_TAG_MIN:
                sentences.append(item["sentence"])
        promoted = [pair_item(s, r) for s, r in pairs if r["explore"] and s > 0.2]
        if promoted:
            sentences.append(f"{len(promoted)} experiment(s) paid off and now get picked on their own.")
        return {
            "events": {"total": total, "this_week": sum(by_type.values()), "by_type_this_week": by_type},
            "sets_this_week": sets,
            "top_pairs": [pair_item(s, r) for s, r in pairs[:limit] if s > 0],
            "bottom_pairs": [pair_item(s, r) for s, r in pairs[::-1][:limit] if s < 0],
            "techniques": [{"technique": r["key"], "label": _technique_text(r["key"]), "score": round(s, 3),
                            "count": r["count"]} for s, r in techniques[:limit]],
            "promoted": promoted[:limit],
            "note_tags": note_tags,
            "self_check": {"checked": checks[0], "average": round(checks[1], 3) if checks[1] is not None else None},
            "changes": json.loads(run["changes"]) if run else [],
            "last_nightly": run["at"] if run else None,
            "built_at": float(built_at) if built_at else None,
            "sentences": sentences,
        }


    def notes(self, limit=100):
        """The newest notes first, each with its parsed verdict and tags. Reads only."""
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT id, at, plan_id, track_id, next_track_id, technique, bars, position, value "
                "FROM dj_events WHERE type='note' ORDER BY at DESC, id DESC LIMIT ?", (int(limit),))]
        out = []
        for r in rows:
            try:
                text = json.loads(r.pop("value")) if r.get("value") is not None else ""
            except (TypeError, ValueError):
                text = ""
            text = text if isinstance(text, str) else str(text)
            verdict, tags = parse_note(text)
            out.append({**r, "text": text, "verdict": verdict, "tags": tags})
        return out

    def _plans_naming(self, track_ids, max_plans=50):
        """The newest plans (at most max_plans) whose events mention any of track_ids."""
        if not track_ids:
            return {}
        ids = sorted(track_ids)[:500]
        marks = ", ".join("?" * len(ids))
        with self._conn() as c:
            plan_ids = [r[0] for r in c.execute(
                f"SELECT plan_id FROM dj_events WHERE plan_id IS NOT NULL AND "
                f"(track_id IN ({marks}) OR next_track_id IN ({marks})) "
                f"GROUP BY plan_id ORDER BY MAX(at) DESC LIMIT ?", ids + ids + [max_plans])]
            return _read_plans(c, plan_ids)


_PRIORS = {"track": PRIOR_TRACK, "pair": PRIOR_PAIR, "technique": PRIOR_TECHNIQUE, "pref": PRIOR_PREF}


def _build(events, now, plans, analyses, checks):
    """Walk events (rows of dj_events) plan by plan into a _Builder."""
    for e in events:
        if isinstance(e["value"], str):
            e["value"] = json.loads(e["value"])
    builder = _Builder(now, plans, analyses, checks)
    groups = defaultdict(list)
    for e in events:
        groups[e["plan_id"]].append(e)
    for plan_id, group in groups.items():
        group.sort(key=lambda e: (e["at"], e["id"]))
        builder.walk(plan_id, group)
    return builder


def load_learner(store_path):
    """The planner's entry point. Never raises: a missing or broken db gives a neutral learner."""
    try:
        if not store_path or not os.path.exists(store_path):
            return NeutralLearner(explore_share=EXPLORE_SHARE)
        learner = Learner(store_path)
        learner._load()
        return learner
    except Exception:
        return NeutralLearner(explore_share=EXPLORE_SHARE)


# ── reading the rest of dj.db ───────────────────────────────────────────
def _read_plans(c, plan_ids=None):
    """dj_plans is the planner's table; it may not exist yet. plan_ids=None reads them all."""
    try:
        if plan_ids is None:
            rows = c.execute("SELECT plan_id, request, plan FROM dj_plans").fetchall()
        else:
            ids = list(plan_ids)
            rows = []
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                rows += c.execute(f"SELECT plan_id, request, plan FROM dj_plans WHERE plan_id IN "
                                  f"({', '.join('?' * len(chunk))})", chunk).fetchall()
    except sqlite3.OperationalError:
        return {}
    plans = {}
    for r in rows:
        try:
            plan = json.loads(r["plan"]) if r["plan"] else {}
            request = json.loads(r["request"]) if r["request"] else {}
        except (TypeError, ValueError):
            continue
        plan["_request"] = request if isinstance(request, dict) else {}
        plans[r["plan_id"]] = plan
    return plans


def _read_analyses(c, track_ids):
    try:
        out = {}
        ids = list(track_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in c.execute(f"SELECT track_id, data FROM analysis WHERE track_id IN "
                               f"({', '.join('?' * len(chunk))})", chunk):
                out[r["track_id"]] = json.loads(r["data"])
        return out
    except sqlite3.OperationalError:
        return {}


def _names(plans):
    names = {}
    for plan in plans.values():
        for t in plan.get("tracks") or []:
            if isinstance(t, dict) and t.get("track_id") is not None:
                label = " - ".join(x for x in (t.get("artist"), t.get("title")) if x)
                if label:
                    names[t["track_id"]] = label
    return names


def _label(track_id, names):
    return f"\"{names[track_id]}\"" if track_id in names else f"track {track_id}"


def _why_text(why):
    top = sorted(why.items(), key=lambda kv: -kv[1])[:3]
    return ", ".join(f"{reason} x{n}" if n > 1 else reason for reason, n in top) or "no details"


_TECHNIQUE_PLURAL = {"blend": "blends", "bass_swap": "bass swaps", "filter": "filter mixes", "echo_out": "echo outs",
                     "cut": "cuts", "loop_blend": "loop blends", "loop_bass": "bass loops",
                     "chop": "chops", "spinback": "spinbacks", "brake": "brakes", "echo_throw": "echo throws",
                     "scratch_in": "scratch-ins", "reverb_wash": "reverb washes",
                     "segue": "segues"}
_TAG_TEXT = {"too_long": "too long", "too_short": "too short", "too_early": "too early", "too_late": "too late",
             "bass_clash": "with clashing basses", "vocal_clash": "with clashing vocals", "key_clash": "off key",
             "energy_drop": "losing the energy", "great_drop": "with a great drop"}


def _note_tags(rows):
    """[{technique, tag, count, sentence}] from note rows (technique, stored value), most first."""
    counts = defaultdict(int)
    for r in rows:
        try:
            text = json.loads(r["value"]) if r["value"] is not None else ""
        except (TypeError, ValueError):
            continue
        for name in parse_note(text)[1]:
            counts[(r["technique"], name)] += 1
    items = []
    for (technique, name), n in sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        what = _TECHNIQUE_PLURAL.get(technique, "mixes")
        items.append({"technique": technique, "tag": name, "count": n,
                      "sentence": f"You found {n} {what} {_TAG_TEXT[name]}."})
    return items


def _technique_text(key):
    parts = key.split("|")
    text = parts[0].replace("_", " ")
    labels = {"gap": "bpm gap {}%", "key": "key {}", "step": "energy {}", "phase": "in the {}"}
    extra = []
    for p in parts[1:]:
        name, _, value = p.partition(":")
        if value != "?":
            extra.append(labels.get(name, "{}").format(value))
    return text + (" with " + ", ".join(extra) if extra else "")


def _changes(prev, snap, acc, names):
    """Plain sentences for scores that moved at least 0.15 since the last nightly run."""
    moved = []
    for key, (score, count) in snap.items():
        before = prev.get(key, [0.0, 0])[0]
        kind, rest = key.split("|", 1)
        if kind == "technique" and rest.count("|") > 1:
            continue                    # the finest contexts are too many to list
        if abs(score - before) >= 0.15:
            moved.append((abs(score - before), key, before, score))
    moved.sort(reverse=True)
    out = []
    for _, key, before, score in moved[:8]:
        kind, rest = key.split("|", 1)
        why = _why_text(dict(acc[(kind, rest)]["why"]))
        if kind == "pair":
            a, b = (int(x) for x in rest.split(">"))
            what = f"{_label(a, names)} into {_label(b, names)}"
        elif kind == "track":
            what = _label(int(rest), names)
        else:
            what = _technique_text(rest)
        direction = "went up" if score > before else "went down"
        out.append(f"{what} {direction} from {before:+.2f} to {score:+.2f} because of: {why}.")
    return out


# ── turning events into evidence ────────────────────────────────────────
class _Builder:
    def __init__(self, now, plans, analyses, checks):
        self.now = now
        self.plans = plans
        self.analyses = analyses
        self.checks = checks            # event_id -> cached self-check score
        self.new_checks = {}            # event_id -> (a, b, result) computed this time
        self.acc = defaultdict(lambda: {"total": 0.0, "weight": 0.0, "count": 0, "last_at": None,
                                        "explore": False, "why": Counter()})

    def add(self, kind, key, value, weight, at, reason, explore=False, plan_words=()):
        weight *= 0.5 ** (max(0.0, self.now - at) / (HALF_LIFE_DAYS * 86400))
        if explore and value > 0:
            weight *= EXPLORE_BONUS
        for k in ([key] if isinstance(key, str) else key):
            acc = self.acc[(kind, k)]
            acc["total"] += value * weight
            acc["weight"] += weight
            acc["count"] += 1
            acc["last_at"] = max(acc["last_at"] or at, at)
            acc["explore"] = acc["explore"] or explore
            acc["why"][reason] += 1

    # plan lookups
    def _plan_track(self, plan, track_id):
        for i, t in enumerate(plan.get("tracks") or []):
            if isinstance(t, dict) and t.get("track_id") == track_id:
                return i, t
        return None, None

    def _phase_at(self, plan, set_time):
        phases = (plan.get("event") or {}).get("phases") or []
        if set_time is None or not phases:
            return None
        end = 0.0
        for p in phases:
            end += (p.get("minutes") or 0) * 60
            if set_time < end:
                return p.get("name")
        return phases[-1].get("name")

    def transition_info(self, plan, a, b, event=None):
        """(technique, bars, context, explore, planned) for a -> b from the event, the plan and the analyses."""
        _, ta = self._plan_track(plan, a)
        _, tb = self._plan_track(plan, b)
        planned = (ta or {}).get("transition") or {}
        technique = (event or {}).get("technique") or planned.get("technique") or "blend"
        bars = (event or {}).get("bars") or planned.get("bars") or 16
        an_a, an_b = self.analyses.get(a) or {}, self.analyses.get(b) or {}
        gap = None
        if an_a.get("bpm") and an_b.get("bpm"):
            gap = tempo_gap(an_a["bpm"], an_b["bpm"])
        elif ta and tb and ta.get("bpm") and tb.get("bpm"):
            gap = tempo_gap(ta["bpm"], tb["bpm"])
        key_ok = planned.get("key_ok")
        if an_a.get("camelot") and an_b.get("camelot"):
            key_ok = camelot_compatible(an_a["camelot"], an_b["camelot"])
        step = None
        if ta and tb and isinstance(ta.get("energy"), (int, float)) and isinstance(tb.get("energy"), (int, float)):
            step = tb["energy"] - ta["energy"]
        context = {"bpm_gap_pct": gap, "key_ok": key_ok, "energy_step": step,
                   "phase": self._phase_at(plan, (tb or {}).get("set_time"))}
        return technique, bars, context, bool(planned.get("explore")), ta, tb

    def plan_words(self, plan):
        req = plan.get("_request") or {}
        return words(f"{(plan.get('event') or {}).get('title') or ''} {req.get('text') or ''}")

    def track_evidence(self, plan, track_id, value, weight, at, reason):
        self.add("track", str(track_id), value, weight, at, reason)
        _, t = self._plan_track(plan, track_id)
        if not t:
            return
        keys = []
        energy = t.get("energy")
        bucket = None
        if isinstance(energy, (int, float)):
            bucket = energy_bucket(energy)
        for w in self.plan_words(plan):        # per track, so event_preferences can cap one track's share
            if t.get("playlist"):
                keys.append(f"{w}|playlist|t{track_id}|{t['playlist']}")
            if bucket:
                keys.append(f"{w}|energy|t{track_id}|{bucket}")
        if keys:
            self.add("pref", keys, value, weight, at, reason)

    def transition_evidence(self, plan, a, b, value, weight, at, reason, event=None, technique_weight=None):
        technique, _, context, explore, _, _ = self.transition_info(plan, a, b, event)
        self.add("pair", f"{a}>{b}", value, weight, at, reason, explore)
        if technique_weight is None:
            technique_weight = weight
        if technique_weight:
            self.add("technique", context_keys(technique, context), value, technique_weight, at, reason, explore)

    def self_check(self, plan, event):
        a, b = event["track_id"], event["next_track_id"]
        if event["id"] in self.checks:
            return self.checks[event["id"]]
        an_a, an_b = self.analyses.get(a), self.analyses.get(b)
        if not an_a or not an_b:
            return None                 # tried again once both tracks are analysed
        technique, bars, _, _, ta, tb = self.transition_info(plan, a, b, event)
        result = check_transition(an_a, an_b, technique, bars,
                                  mix_out=event.get("position") if event.get("position") is not None
                                  else (ta or {}).get("mix_out"),
                                  play_from=(tb or {}).get("play_from"))
        if result is None:
            return None
        self.new_checks[event["id"]] = (a, b, result)
        self.checks[event["id"]] = result["score"]
        return result["score"]

    def walk(self, plan_id, events):
        plan = self.plans.get(plan_id) or {}
        current = None
        open_mix = {}                   # (a, b) -> transition_start event
        mixed_in = {}                   # b -> (a, transition end time)
        level = None
        last_nudge = None
        rescued = set()                 # (a, b) mixes the engine rescued: the grid failed, not the listener's taste
        for e in events:
            kind, t, at = e["type"], e["track_id"], e["at"]
            duration = (self.analyses.get(t) or {}).get("duration")
            if kind == "track_start":
                current = t
            elif kind == "track_end":
                if e["position"] is None or not duration or e["position"] >= 0.5 * duration:
                    self.track_evidence(plan, t, 0.5, 1.0, at, "played through")
            elif kind == "skip":
                pos = e["position"]
                frac = pos / duration if pos is not None and duration else None
                early = pos is not None and (pos < 45 or (frac is not None and frac < 0.25))
                if pos is None:
                    self.track_evidence(plan, t, -0.6, 1.0, at, "skipped")
                elif early:
                    self.track_evidence(plan, t, -1.0, 1.0, at, "skipped early")
                elif frac is None or frac < 0.75:
                    self.track_evidence(plan, t, -0.6, 1.0, at, "skipped midway")
                else:
                    self.track_evidence(plan, t, -0.1, 0.5, at, "skipped near the end")
                during = [k for k in open_mix if t in k]
                for a, b in during:
                    self.transition_evidence(plan, a, b, -1.0, 1.5, at, "skipped during the mix",
                                             open_mix.pop((a, b)), technique_weight=1.0)
                if not during and early and t in mixed_in and at - mixed_in[t][1] < 90:
                    self.transition_evidence(plan, mixed_in[t][0], t, -0.5, 0.5, at, "skipped soon after the mix",
                                             technique_weight=0)
            elif kind == "transition_start":
                open_mix[(t, e["next_track_id"])] = e
                score = self.self_check(plan, e)
                if score is not None:
                    self.transition_evidence(plan, t, e["next_track_id"], score, W_SELF_CHECK, at, "self-check", e)
            elif kind == "error" and e.get("value") == "mix rescued" and e.get("next_track_id") is not None:
                # The engine lost the beat match and finished the mix as an echo out. That says the beat grid
                # failed, not what the listener likes: no evidence either way for this pair or technique.
                rescued.add((t, e["next_track_id"]))
                open_mix.pop((t, e["next_track_id"]), None)
            elif kind == "transition_end":
                b = e["next_track_id"]
                start = open_mix.pop((t, b), None)
                if (t, b) not in rescued:
                    self.transition_evidence(plan, t, b, 0.3, 1.0, at, "mix played out", start or e)
                mixed_in[b] = (t, at)
                current = b
            elif kind == "feedback":
                v = e["value"]
                v = 1.0 if v == "good" else -1.0 if v == "bad" else float(v)
                reason = "you said good" if v > 0 else "you said bad" if v < 0 else "you said so-so"
                if e["next_track_id"] is not None:
                    self.transition_evidence(plan, t, e["next_track_id"], v, W_SAID, at, reason, e)
                else:
                    self.track_evidence(plan, t, v, W_SAID, at, reason)
            elif kind == "note":
                verdict, _ = parse_note(e["value"])
                if verdict is not None and e["next_track_id"] is not None:
                    reason = "your note: good" if verdict > 0 else "your note: bad" if verdict < 0 else "your note: so-so"
                    self.transition_evidence(plan, t, e["next_track_id"], verdict, W_NOTE, at, reason, e)
            elif kind == "volume":
                new = float(e["value"])
                if level is not None and abs(new - level) >= 0.05:
                    up = new > level
                    if open_mix:
                        a, b = list(open_mix)[-1]
                        if up:
                            self.transition_evidence(plan, a, b, 0.2, 0.3, at, "volume up during the mix",
                                                     technique_weight=0)
                        else:
                            self.transition_evidence(plan, a, b, -0.5, 0.7, at, "volume down during the mix")
                    else:
                        who = t if t is not None else current
                        if who is not None:
                            self.track_evidence(plan, who, 0.3 if up else -0.3, 0.5, at,
                                                "volume turned up" if up else "volume turned down")
                level = new
            elif kind == "replay":
                self.track_evidence(plan, t, 1.0, 1.5, at, "replayed")
            elif kind == "nudge":
                who = t if t is not None else current
                if who is not None:
                    self.track_evidence(plan, who, -0.2, 0.3, at, "nudged while it played")
                last_nudge = at
            elif kind == "replan":
                who = t if t is not None else current
                if who is not None and (last_nudge is None or at - last_nudge > 15):
                    self.track_evidence(plan, who, -0.2, 0.3, at, "re-planned while it played")
