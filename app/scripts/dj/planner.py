"""The Resident DJ's set planner: a description of the evening in, an ordered,
mixable set out.

1. **Event:** the text becomes phases (minutes, target energy 0..1, BPM range,
   playlists to draw from, what to avoid). An OpenAI-compatible LLM does this
   when one is configured (see llm_config); otherwise, or when its answer
   is unusable, a keyword reader does a simpler job. Either way the result is
   checked and clamped, so a bad answer cannot produce a broken plan.
2. **Pool:** analysed tracks with their playlist (the player's folder
   playlists), an energy score 0..1 ranked across the library, mix points.
3. **Order:** a small beam search over the phases: each step scores the
   candidates on phase fit (playlist, energy, BPM), how well they mix with the
   previous track (tempo gap, Camelot key), what the learner knows (pair and
   track scores), and variety (no artist twice in a row of six).
4. **Transitions:** length and technique per pair from tempo gap, key, grid
   confidence and the room the outro/intro leave; the learner can tip the
   choice, and now and then explores a different technique on purpose.

The output format is the contract the DJ view plays (see /api/dj/plan).
"""

import json
import math
import os
import random
import re
import sqlite3
import sys
import time
import uuid

from .analysis import camelot_compatible

DEFAULT_MINUTES = 60
MAX_MINUTES = 8 * 60
BEAM_WIDTH = 6
EXPAND = 10
MAX_TRACK_SECONDS = 6 * 60         # a long track is mixed out at a phrase near this point
MIN_MIX_SECONDS = 60             # shorter than this between mix-in and mix-out: left out of sets
ARTIST_GAP = 6
PREF_WEIGHT = 0.6                  # at most this much fit score from what earlier, similar evenings liked
LEARNED_LENGTHS = (8, 16, 32, 64)  # bar sizes a learned overlap length snaps to
VOCALS = ("any", "less", "more")
TECHNIQUES = ("blend", "bass_swap", "filter", "echo_out", "cut")

PLANS_SCHEMA = """
CREATE TABLE IF NOT EXISTS dj_plans (
    plan_id    TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    request    TEXT NOT NULL,
    plan       TEXT NOT NULL
);
"""


# ── words → playlists ────────────────────────────────────────────────────
_SYNONYMS = {
    "hiphop": {"hiphop", "hip", "hop", "rap", "rnb"}, "rap": {"hiphop", "rap"},
    "dnb": {"dnb", "drum", "bass", "jungle"}, "drum": {"dnb"},
    "techno": {"techno"}, "house": {"house"}, "disco": {"disco", "funky", "funk"},
    "funk": {"funky", "disco"}, "rock": {"rock", "punk", "metal", "indie", "stoner"},
    "trance": {"trance", "euro"}, "garage": {"garage"}, "jazz": {"jazz", "jazzy"},
    "lofi": {"lo", "fi", "downtempo"}, "downtempo": {"downtempo", "chillout"},
    "hardcore": {"hardcore", "harcore", "gabber"}, "gabber": {"gabber"},
    "latin": {"latino"}, "latino": {"latino"}, "pop": {"pop", "commercieel"},
}


# Words that say nothing about a genre; "chill" is a mood (handled by _CALM), not a playlist.
_STOP = {"a", "an", "and", "the", "to", "of", "on", "in", "at", "for", "with", "then", "up", "it", "is",
         "my", "me", "we", "some", "bit", "start", "end", "set", "music", "songs", "tracks", "night",
         "other", "ish", "s", "chill", "chilled", "minutes", "hours", "hour", "min"}


def _tokens(text):
    return set(re.findall(r"[a-z0-9]+", str(text).lower().replace("hip-hop", "hiphop")
                          .replace("hip hop", "hiphop").replace("drum and bass", "dnb")
                          .replace("drum & bass", "dnb").replace("d&b", "dnb")))


def match_playlists(words, playlists):
    """Playlists whose name shares a word (or a synonym) with `words`."""
    wanted = set()
    for word in _tokens(" ".join(words) if isinstance(words, (list, tuple, set)) else words):
        if word not in _STOP and not word.isdigit():
            wanted |= _SYNONYMS.get(word, {word})
    found = []
    for name in playlists:
        if (_tokens(name) - _STOP) & wanted and name not in found:
            found.append(name)
    return found


# ── event: LLM or keywords, always normalised ───────────────────────────
def _clamp(value, lo, hi, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(value):
        return default
    return max(lo, min(hi, value))


def normalize_event(raw, playlists, minutes=None):
    """A checked event: phases that add up to `minutes`, energy 0..1, sane BPM
    ranges, only playlists that exist. Raises ValueError when nothing usable is left."""
    if not isinstance(raw, dict):
        raise ValueError("event is not an object")
    names = {p.lower(): p for p in playlists}

    def known(items):
        if isinstance(items, str):      # "House" instead of ["House"]: one playlist, not five letters
            items = [items]
        out = []
        for item in items or []:
            if not isinstance(item, str):
                continue
            hit = names.get(item.strip().lower())
            for name in ([hit] if hit else match_playlists([item], playlists)):
                if name not in out:
                    out.append(name)
        return out

    total = int(_clamp(minutes or raw.get("minutes"), 10, MAX_MINUTES, DEFAULT_MINUTES))
    phases = []
    for p in raw.get("phases") or []:
        if not isinstance(p, dict):
            continue
        bpm = p.get("bpm") if isinstance(p.get("bpm"), (list, tuple)) and len(p.get("bpm")) == 2 else [0, 300]
        lo, hi = sorted((_clamp(bpm[0], 50, 220, 60), _clamp(bpm[1], 50, 220, 200)))
        phases.append({
            "name": str(p.get("name") or f"part {len(phases) + 1}")[:40],
            "minutes": _clamp(p.get("minutes"), 1, MAX_MINUTES, 15),
            "energy": round(_clamp(p.get("energy"), 0, 1, 0.5), 2),
            "bpm": [round(lo), round(max(hi, lo + 8))],
            "genres": known(p.get("genres")),
            "vocals": p.get("vocals") if p.get("vocals") in VOCALS else "any",
        })
    if not phases:
        raise ValueError("no phases")
    scale = total / sum(p["minutes"] for p in phases)
    for p in phases:
        p["minutes"] = round(p["minutes"] * scale, 1)
    return {"title": str(raw.get("title") or "Tonight")[:80], "minutes": total, "phases": phases,
            "avoid": known(raw.get("avoid")), "source": raw.get("source", "llm")}


def _minutes_from_text(text):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(hours?|hrs?|h\b|uur)", text)
    if m:
        return float(m.group(1).replace(",", ".")) * 60
    m = re.search(r"(\d+)\s*(minutes?|mins?|m\b)", text)
    return float(m.group(1)) if m else None


_CALM = {"chill", "dinner", "bbq", "barbecue", "relax", "relaxed", "lounge", "background", "sunday",
         "brunch", "cosy", "cozy", "quiet", "study", "work", "focus", "rustig"}
_HOT = {"party", "club", "rave", "peak", "banging", "hard", "dance", "dancing", "wild", "festival", "feest"}


def keyword_event(text, playlists, minutes=None):
    """The no-LLM reader: length, overall heat, playlists named in the text,
    and an 'end on X' / 'finish with X' wish for the last phase."""
    text = str(text or "")
    words = _tokens(text)
    total = minutes or _minutes_from_text(text.lower()) or DEFAULT_MINUTES
    calm, hot = bool(words & _CALM), bool(words & _HOT)
    shift = -0.2 if calm and not hot else 0.1 if hot and not calm else 0.0
    end = re.search(r"(?:end|finish|close)\s+(?:on|with)\s+([^.,;!]+)", text, re.I)
    main_text = text[:end.start()] if end else text
    negative = r"\b(?:no|without|avoid|not)\s+([a-z0-9& -]+)"
    avoid = []
    for phrase in re.findall(negative, text.lower()):
        avoid += [p for p in match_playlists(phrase, playlists) if p not in avoid]
    main_text = re.sub(negative, " ", main_text, flags=re.I)
    genres = [p for p in match_playlists(main_text, playlists) if p not in avoid]
    end_genres = match_playlists(end.group(1), playlists) if end else []

    shape = [("warm-up", 0.25, 0.35), ("build", 0.25, 0.55), ("peak", 0.35, 0.82), ("cool-down", 0.15, 0.5)]
    phases = []
    for name, share, energy in shape:
        phases.append({"name": name, "minutes": total * share, "energy": max(0.1, min(0.95, energy + shift)),
                       "bpm": [60, 200], "genres": list(genres), "vocals": "any"})
    if end_genres:
        phases[-1]["genres"] = end_genres
    title = re.split(r"[.,;!]", text.strip())[0][:60] or "Tonight"
    raw = {"title": title, "minutes": total, "phases": phases, "avoid": avoid, "source": "keywords"}
    return normalize_event(raw, playlists, minutes=total)


def event_prompt(text, playlists, minutes=None, previous=None, nudge=None):
    lines = [
        "You plan a DJ set. Turn the description into phases. Answer with JSON only, in this shape:",
        '{"title": "short title", "minutes": 120, "phases": [{"name": "warm-up", "minutes": 30, '
        '"energy": 0.3, "bpm": [100, 118], "genres": ["playlist name"], "vocals": "any"}], "avoid": ["playlist name"]}',
        "energy is 0 (very calm) to 1 (peak time). vocals is any, less or more.",
        "genres and avoid must be names from this list of the user's playlists, exactly as written:",
        ", ".join(playlists),
        "",
        f"Description: {text}",
    ]
    if minutes:
        lines.append(f"Length: {int(minutes)} minutes.")
    if previous:
        lines += ["", "The current plan, to adjust rather than replace:", json.dumps(previous)]
    if nudge:
        lines.append(f"The listener just asked: {nudge}. Change only the phases still to come.")
    return "\n".join(lines)


def ask_llm(prompt, url, model, key=None, timeout=60):
    """One chat completion from an OpenAI-compatible endpoint (same call as the sorter's naming step)."""
    import urllib.request
    body = json.dumps({"model": model, "temperature": 0.3,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return data["choices"][0]["message"]["content"]


def _key_from_file(env_name):
    """The gateway key from the file named by env_name, or None. Keys are only ever
    read from a file (mounted read-only), never from an environment variable."""
    path = os.getenv(env_name, "").strip()
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    return None


def llm_config():
    """(url, model, key) or None. DJ_LLM_BASE_URL + DJ_LLM_MODEL, the gateway key
    from DJ_LLM_KEY_FILE: a key is a file, never an environment variable
    (as VIBE_LLM_KEY_FILE for the group names)."""
    url, model = os.getenv("DJ_LLM_BASE_URL", "").strip(), os.getenv("DJ_LLM_MODEL", "").strip()
    if not (url and model):
        return None
    return url, model, _key_from_file("DJ_LLM_KEY_FILE")


def parse_event(text, playlists, minutes=None, previous=None, nudge=None, llm=None, ask=ask_llm):
    """Event from the LLM when configured and sensible, from keywords otherwise.
    A re-plan without a nudge keeps the previous event as it is."""
    if previous and not nudge:
        return previous
    config = llm if llm is not None else llm_config()
    if config:
        try:
            reply = ask(event_prompt(text, playlists, minutes, previous, nudge), *config)
            match = re.search(r"\{.*\}", reply or "", re.S)
            raw = json.loads(match.group(0)) if match else None
            event = normalize_event({**(raw or {}), "source": "llm"}, playlists, minutes)
            return event
        except Exception as e:
            # fall through: a dead or confused LLM must not stop the music. Only the
            # error's type is logged: a message can carry the URL, headers or the key.
            print(f"DJ planner: LLM answer unusable ({type(e).__name__}), using keywords", file=sys.stderr)
    if previous:
        return apply_nudge(previous, nudge, playlists)
    return keyword_event(text, playlists, minutes)


def apply_nudge(event, nudge, playlists):
    """Keyword version of a mid-set instruction: energy up/down, more/less of a playlist."""
    event = json.loads(json.dumps(event))
    text = str(nudge).lower()
    # whole words only: "up" must not fire on "supper", "down" not on "downtempo"
    delta = 0.15 if re.search(r"\b(?:more energy|harder|faster|up|peak|bangers?)\b", text) else \
        -0.15 if re.search(r"\b(?:less energy|calm|chill|slower|down|softer|rustig)\b", text) else 0.0
    more = re.search(r"\bmore\s+([a-z0-9& -]+)", text)
    less = re.search(r"\b(?:less|no|stop)\s+([a-z0-9& -]+)", text)
    for p in event["phases"]:
        p["energy"] = round(max(0.05, min(1.0, p["energy"] + delta)), 2)
        if more:
            for name in match_playlists(more.group(1), playlists):
                if name not in p["genres"]:
                    p["genres"].insert(0, name)
        if "vocal" in text:
            p["vocals"] = "less" if re.search(r"no vocal|less vocal|without vocal|instrumental", text) else "more"
    if less:
        for name in match_playlists(less.group(1), playlists):
            if name not in event["avoid"]:
                event["avoid"].append(name)
            for p in event["phases"]:
                if name in p["genres"]:
                    p["genres"].remove(name)
    event["source"] = event.get("source", "keywords")
    return event


# ── the pool ─────────────────────────────────────────────────────────────
def load_pool(library_db, store_path):
    """Analysed tracks joined with the player's index: title, artist, folder playlist, mix points."""
    lib = sqlite3.connect(f"file:{library_db}?mode=ro", uri=True)
    lib.row_factory = sqlite3.Row
    try:
        meta = {r["id"]: dict(r) for r in lib.execute(
            "SELECT t.id, t.title, t.artist, t.relpath, "
            "  (SELECT p.name FROM playlist_tracks pt JOIN playlists p ON p.id = pt.playlist_id "
            "   WHERE pt.track_id = t.id AND p.kind = 'folder' LIMIT 1) AS playlist "
            "FROM tracks t")}
    finally:
        lib.close()
    dj = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
    dj.row_factory = sqlite3.Row
    try:
        rows = dj.execute(
            "SELECT track_id, duration, bpm, camelot, energy, danceability, replay_gain, "
            "json_extract(data, '$.mix_in') AS mix_in, json_extract(data, '$.mix_out') AS mix_out, "
            "json_extract(data, '$.intro_end') AS intro_end, json_extract(data, '$.outro_start') AS outro_start, "
            "json_extract(data, '$.bar_seconds') AS bar_seconds, json_extract(data, '$.phrases') AS phrases, "
            "json_extract(data, '$.downbeat_confidence') AS downbeat_confidence FROM analysis").fetchall()
    finally:
        dj.close()
    pool = []
    for r in rows:
        m = meta.get(r["track_id"])
        if not m or not r["bpm"] or not r["bar_seconds"]:
            continue
        if (r["mix_out"] or 0) - (r["mix_in"] or 0) < MIN_MIX_SECONDS:
            continue        # skits and intros: nothing to mix
        playlist = m["playlist"] or (m["relpath"].split("/")[0] if "/" in m["relpath"] else "")
        track = {**dict(r), "title": m["title"], "artist": m["artist"], "playlist": playlist}
        track["phrases"] = json.loads(r["phrases"]) if r["phrases"] else []
        pool.append(track)
    add_energy_scores(pool)
    return pool


def _ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    for position, i in enumerate(order):
        ranks[i] = position / max(1, len(values) - 1)
    return ranks


def add_energy_scores(pool):
    """energy01: loudness, danceability and tempo ranked across the library and
    blended, so 0.3 means 'quieter than most of your music' whatever the genre."""
    if not pool:
        return pool
    loud = _ranks([t["energy"] or -60 for t in pool])
    dance = _ranks([t["danceability"] or 0 for t in pool])
    tempo = _ranks([min(t["bpm"], 175) for t in pool])
    for t, a, b, c in zip(pool, loud, dance, tempo):
        t["energy01"] = round(0.45 * a + 0.3 * b + 0.25 * c, 3)
    return pool


# ── mixing maths ─────────────────────────────────────────────────────────
def tempo_gap(a, b):
    """Smallest relative BPM gap allowing half/double time, in percent."""
    if not a or not b:
        return 100.0
    return min(abs(b * k - a) / a * 100 for k in (0.5, 1.0, 2.0))


def mix_points(track):
    """(play_from, mix_out) in seconds. A long track is mixed out at the last
    phrase start before MAX_TRACK_SECONDS (phrases sit on downbeats); without
    phrases, at the analysed mix-out."""
    play_from = float(track.get("mix_in") or 0.0)
    mix_out = float(track.get("mix_out") or track.get("duration") or 0.0)
    if mix_out - play_from > MAX_TRACK_SECONDS:
        limit = play_from + MAX_TRACK_SECONDS
        earlier = [p for p in track.get("phrases") or [] if play_from + MIN_MIX_SECONDS <= p <= limit]
        if earlier:
            mix_out = float(earlier[-1])
    return play_from, mix_out


def playable_seconds(track):
    """How long the track sounds in a set; the beam search and the set clock both use this."""
    play_from, mix_out = mix_points(track)
    return max(1.0, mix_out - play_from)


def energy_bucket(energy):
    """'low' / 'mid' / 'high' for an energy 0..1 (None without one); the learner's buckets too."""
    if isinstance(energy, bool) or not isinstance(energy, (int, float)):
        return None
    return "low" if energy < 0.4 else "mid" if energy < 0.7 else "high"


class NeutralLearner:
    """The learner interface with no opinions: every score 0, no preferences, no
    learned lengths. `explore_share` is how often it asks for an on-purpose
    experiment: 0 here (step 2 alone never explores); the real learner and its
    fallback pass dj.learning.EXPLORE_SHARE. build_plan keeps two experiments
    from following each other."""

    def __init__(self, explore_share=0.0):
        self.explore_share = explore_share

    def track_score(self, track_id):
        return 0.0

    def pair_score(self, a, b):
        return 0.0

    def technique_score(self, technique, context=None):
        return 0.0

    def event_preferences(self, kind):
        return {"playlists": {}, "energy": {}, "observations": 0}

    def transition_lengths(self, genre=None, bpm=None, min_count=None):
        return {"level": None, "count": 0, "median_bars": None, "bars": {}, "techniques": {}}

    def should_explore(self, rng):
        return self.explore_share > 0 and rng.random() < self.explore_share


def _call(learner, name, *args, default=0.0):
    fn = getattr(learner, name, None)
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:
        return default


def phase_at(event, seconds):
    """The phase playing `seconds` into the set (the last one after the end)."""
    elapsed = 0.0
    for phase in event["phases"]:
        elapsed += phase["minutes"] * 60
        if seconds < elapsed:
            return phase
    return event["phases"][-1]


def pref_score(track, prefs):
    """What sets described with the same words liked: playlist and energy band
    scores (-1..1, shrunk by the learner), together at most PREF_WEIGHT either way."""
    if not prefs:
        return 0.0
    playlist = (prefs.get("playlists") or {}).get(track.get("playlist"), 0.0)
    energy = (prefs.get("energy") or {}).get(energy_bucket(track.get("energy01")), 0.0)
    clamp = lambda x: max(-1.0, min(1.0, float(x)))
    return PREF_WEIGHT * (0.6 * clamp(playlist) + 0.4 * clamp(energy))


def fit_score(track, phase, prefs=None):
    """How well a track suits a phase on its own: playlist, energy, BPM range,
    plus a bounded nudge from earlier evenings like this one (pref_score)."""
    score = pref_score(track, prefs)
    if phase["genres"]:
        score += 1.0 if track["playlist"] in phase["genres"] else -1.0
    score -= 2.0 * abs(track["energy01"] - phase["energy"])
    lo, hi = phase["bpm"]
    bpm = track["bpm"]
    if not (lo <= bpm <= hi or lo <= bpm * 2 <= hi or lo <= bpm / 2 <= hi):
        score -= 0.8
    return score


def mix_score(prev, track, learner):
    """How well `track` follows `prev`: tempo, key, what the learner has seen."""
    gap = tempo_gap(prev["bpm"], track["bpm"])
    score = 0.6 if gap <= 3 else 0.2 if gap <= 6 else -0.4 if gap <= 10 else -1.0
    if prev.get("camelot") and track.get("camelot"):
        score += 0.4 if camelot_compatible(prev["camelot"], track["camelot"]) else -0.2
    score += 0.8 * _call(learner, "pair_score", prev["track_id"], track["track_id"])
    if prev["playlist"] == track["playlist"]:
        score += 0.1
    return score


def order_tracks(event, pool, learner=None, rng=None, start=None, start_seconds=0.0, exclude=(), prefs=None):
    """Beam search for an order that fills event['minutes'].

    `start`: a track already playing (re-plans continue from it); `start_seconds`
    is how far into the set we already are; `prefs`: the learner's
    event_preferences for this description (see pref_score).
    """
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    avoid = set(event.get("avoid") or [])
    banned = set(exclude)
    candidates = [t for t in pool if t["playlist"] not in avoid and t["track_id"] not in banned]
    target = event["minutes"] * 60
    noise = {t["track_id"]: rng.uniform(-0.15, 0.15) for t in candidates}   # sets differ night to night
    learned = {t["track_id"]: _call(learner, "track_score", t["track_id"]) for t in candidates}

    first = [start] if start else []
    beams = [(0.0, first, start_seconds + (playable_seconds(start) if start else 0.0))]
    finished = []
    while beams:
        grown = []
        for score, seq, elapsed in beams:
            if elapsed >= target or len(seq) > 200:
                finished.append((score, seq, elapsed))
                continue
            phase = phase_at(event, elapsed)
            used = {t["track_id"] for t in seq}
            recent = {t["artist"] for t in seq[-ARTIST_GAP:]}
            options = []
            for t in candidates:
                if t["track_id"] in used or (t["artist"] and t["artist"] in recent):
                    continue
                s = fit_score(t, phase, prefs) + 0.5 * learned[t["track_id"]] + noise[t["track_id"]]
                if seq:
                    s += mix_score(seq[-1], t, learner)
                options.append((s, t))
            if not options:
                finished.append((score, seq, elapsed))
                continue
            options.sort(key=lambda o: o[0], reverse=True)
            for s, t in options[:EXPAND]:
                grown.append((score + s, seq + [t], elapsed + playable_seconds(t)))
        # judge beams by average step score so longer sequences are not favoured just for length
        grown.sort(key=lambda b: b[0] / max(1, len(b[1])), reverse=True)
        beams = grown[:BEAM_WIDTH]
    if not finished:
        return first
    finished.sort(key=lambda b: (b[2] >= target, b[0] / max(1, len(b[1]))), reverse=True)
    return finished[0][1]


def choose_transition(out, inc, learner=None, rng=None, explore_allowed=True, phase=None):
    """Length (bars) and technique for going from `out` into `inc`.

    Rules first (what is safe), learner second (what has worked for this
    listener), exploration last (a small share of on-purpose experiments).
    """
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    gap = tempo_gap(out["bpm"], inc["bpm"])
    direct = abs(inc["bpm"] - out["bpm"]) / out["bpm"] * 100 if out["bpm"] else 100.0
    key_ok = camelot_compatible(out.get("camelot"), inc.get("camelot"))
    confident = min(out.get("downbeat_confidence") or 0, inc.get("downbeat_confidence") or 0) >= 0.7
    bar = out["bar_seconds"] or 2.0
    out_room = max(0.0, ((out.get("duration") or 0) - (out.get("mix_out") or 0)) / bar)
    in_room = max(0.0, ((inc.get("intro_end") or 0) - (inc.get("mix_in") or 0)) / (inc["bar_seconds"] or bar))
    # no intro to blend over means the incoming starts at full energy: keep it short
    room = min(out_room, in_room) if in_room else min(out_room, 16)

    # half/double time mixes well in the set (tempo_gap) but cannot be beat-matched
    # bar for bar, so it gets a transition that needs no shared grid
    if gap > 6 or direct > 6 or not confident:
        allowed = [("echo_out", 4), ("cut", 1)]
    elif not key_ok:
        allowed = [("filter", 16), ("echo_out", 4), ("cut", 1)]
    elif gap <= 3:
        allowed = [("bass_swap", 32), ("blend", 32), ("filter", 16), ("bass_swap", 16)]
        if room >= 64:
            allowed.insert(0, ("blend", 64))
    else:
        allowed = [("bass_swap", 16), ("filter", 16), ("echo_out", 4)]

    # never longer than the outro/intro leaves room for (cut and echo need almost none)
    def fit(bars):
        return max([b for b in (8, 16, 32, 64) if b <= max(room, 8) and b <= bars] or [8])
    # how long DJs overlap in this playlist and tempo band (scanned mixes), once there
    # is enough of it: it replaces the rule's length for the beat-matched blends
    learned = _call(learner, "transition_lengths", out.get("playlist"), out.get("bpm"), default=None)
    median = learned.get("median_bars") if isinstance(learned, dict) and learned.get("level") else None
    if isinstance(median, (int, float)) and median > 0 and key_ok and gap <= 6:
        size = min(LEARNED_LENGTHS, key=lambda b: abs(math.log2(b) - math.log2(max(median, 1))))
        allowed = [(tech, size if tech in ("blend", "bass_swap") else bars) for tech, bars in allowed]
    allowed = [(tech, bars if tech in ("cut", "echo_out") else fit(bars)) for tech, bars in allowed]
    allowed = list(dict.fromkeys(allowed))      # (bass_swap, 32) and (bass_swap, 16) can land on one size
    context = {"bpm_gap_pct": round(gap, 1), "key_ok": key_ok, "phase": phase or "?",
               "energy_step": round(inc.get("energy01", 0.5) - out.get("energy01", 0.5), 2)}
    ranked = sorted(allowed, key=lambda tb: (1.0 - allowed.index(tb) * 0.15)
                    + _call(learner, "technique_score", tb[0], context), reverse=True)
    technique, bars = ranked[0]
    explore = False
    if explore_allowed and len(ranked) > 1 and _call(learner, "should_explore", rng, default=False):
        technique, bars = rng.choice(ranked[1:])
        explore = True
    # beat-matched techniques run both decks at the outgoing tempo; echo and cut need
    # no shared grid, so the incoming plays at its own tempo
    tempo = out["bpm"] if technique in ("blend", "bass_swap", "filter") else inc["bpm"]
    return {"bars": int(bars), "technique": technique, "tempo": round(float(tempo), 2),
            "key_ok": bool(key_ok), "explore": explore}


def _reasons(prev, track, phase, transition_in):
    why = []
    if phase["genres"] and track["playlist"] in phase["genres"]:
        why.append(f"fits the {phase['name']} ({track['playlist'].replace('_', ' ')})")
    else:
        why.append(f"energy fits the {phase['name']}")
    if prev:
        why.append(f"{prev.get('camelot') or '?'} -> {track.get('camelot') or '?'}")
        diff = track["bpm"] - prev["bpm"]
        why.append(f"{diff:+.0f} bpm")
    if transition_in and transition_in.get("explore"):
        why.append("trying a different transition on purpose")
    return why


def build_plan(event, sequence, learner=None, rng=None, start_seconds=0.0):
    """The contract's response: set times, mix points and a transition per track."""
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    tracks, clock, last_explored = [], start_seconds, False
    for i, t in enumerate(sequence):
        nxt = sequence[i + 1] if i + 1 < len(sequence) else None
        play_from, mix_out = mix_points(t)
        phase = phase_at(event, clock)
        transition = None
        if nxt:
            transition = choose_transition(t, nxt, learner, rng, explore_allowed=not last_explored,
                                           phase=phase["name"])
            last_explored = transition["explore"]
        prev_transition = tracks[-1]["transition"] if tracks else None
        tracks.append({
            "track_id": t["track_id"], "title": t["title"], "artist": t["artist"], "playlist": t["playlist"],
            "bpm": round(float(t["bpm"]), 2), "camelot": t.get("camelot"), "energy": t.get("energy01"),
            "set_time": round(clock, 1), "play_from": round(play_from, 3), "mix_out": round(mix_out, 3),
            "transition": transition,
            "reasons": _reasons(sequence[i - 1] if i else None, t, phase, prev_transition),
        })
        clock += playable_seconds(t)
    return tracks


def plan(text, library_db, store_path, minutes=None, played=None, nudge=None, previous=None,
         learner=None, llm=None, ask=ask_llm, seed=None):
    """The whole planner: request in, contract response out."""
    pool = load_pool(library_db, store_path)
    if not pool:
        raise LookupError("no analysed tracks yet: run scripts/dj_analyze.py first")
    playlists = sorted({t["playlist"] for t in pool if t["playlist"]})
    rng = random.Random(seed)
    event = parse_event(text, playlists, minutes, previous, nudge, llm=llm, ask=ask)

    by_id = {t["track_id"]: t for t in pool}
    played = list(played or [])
    start = by_id.get(played[-1]) if played else None     # the raw last id: what is playing NOW
    before = played[:-1] if start else played
    elapsed = sum(playable_seconds(by_id[i]) if i in by_id else 240.0 for i in before)
    prefs = _call(learner, "event_preferences", text, default=None) if learner else None
    sequence = order_tracks(event, pool, learner, rng, start=start, start_seconds=elapsed, exclude=played,
                            prefs=prefs if isinstance(prefs, dict) else None)
    plan_id = f"p-{time.strftime('%Y%m%d-%H%M')}-{uuid.uuid4().hex[:4]}"
    return {"plan_id": plan_id, "event": event, "tracks": build_plan(event, sequence, learner, rng, elapsed)}


def save_plan(store_path, request, result):
    conn = sqlite3.connect(store_path, timeout=30)
    try:
        conn.executescript(PLANS_SCHEMA)
        conn.execute("INSERT OR REPLACE INTO dj_plans VALUES (?, ?, ?, ?)",
                     (result["plan_id"], time.time(), json.dumps(request), json.dumps(result)))
        conn.commit()
    finally:
        conn.close()


def load_plan(store_path, plan_id):
    if not os.path.exists(store_path):
        return None
    conn = sqlite3.connect(store_path, timeout=30)
    try:
        conn.executescript(PLANS_SCHEMA)
        row = conn.execute("SELECT plan FROM dj_plans WHERE plan_id=?", (plan_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None
