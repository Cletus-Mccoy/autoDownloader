"""Turntablism: which scratch a DJ plays, where and how often, per style and
phase (owner: the turntablism builder, dj-perform-contract.md section 4.1).

tricks.py decides THAT a transition or a phrase end gets a scratch; this
module decides WHAT a pro would play there, through two hooks:
  refine_transition(...)  from tricks._place's scratch branch: the routine
                          (or a backspin out of the last beat of a cut), the
                          human hand, the fader limit, the level, wordplay
  refine_fill(...)        from tricks._in_track's scratch_fill branch: the
                          routine, or a beat juggle of two copies of the break
The engine (dj_tricks.js, the same pattern names) plays them sample-exact.

Knowledge: ~/platform-work/dj-perform-research.md section 4 (S = sourced,
M = measured, E = estimated, next to each number):
- Hansen & Bresin 2004 (S): only 21.5% of the record's turns are heard, the
  fader clicks ~5.7 times a second and is never open longer than ~0.5 s,
  backward strokes are faster, every bar starts with a push, beat 4 is often
  a released forward with a fast pull to prepare the next bar.
- Hip hop set craft (TR 2.1, S): crowd-readable patterns (baby, forward,
  chirp, transformer) more often than flares and crabs; keep it short
  (1-2 beats can be enough); never over important lyrics; a juggle or long
  routine at most once or twice a set.
- Densities (research 6.1, S TR): hip hop 6-12 scratch/cut-up moments an
  hour, disco/funk now and then, party 0-2, dnb 0-2; techno, hardcore and the
  full-song styles none (6.5 bans).
"""
import re
import weakref

from . import critic, rulebook

# ── the vocabulary (mirror of DJTricks.PATTERNS) ─────────────────────────
# Per beat at 90 bpm with the plan's 0.5 s fader limit, measured by
# tests/js/dj_scratch_test.html (M; test_dj_scratch_js.py keeps them equal):
# clicks = fader opens, turns = record direction changes, heard = turns with
# the fader open and the record inside the sound, sound = share of time heard.
PATTERN_STATS = {
    "baby": {"clicks": 2, "turns": 1.75, "heard": 0, "sound": 0.942},
    "forward": {"clicks": 1, "turns": 1.75, "heard": 0, "sound": 0.5},
    "backward": {"clicks": 1, "turns": 1.75, "heard": 0, "sound": 0.5},
    "release": {"clicks": 1, "turns": 1.75, "heard": 0, "sound": 0.494},
    "chirp": {"clicks": 2.25, "turns": 3.75, "heard": 0, "sound": 0.7},
    "transformer": {"clicks": 4, "turns": 0.75, "heard": 0, "sound": 0.27},
    "transform": {"clicks": 8, "turns": 1.75, "heard": 0, "sound": 0.5},
    "tear": {"clicks": 2, "turns": 1.75, "heard": 1, "sound": 0.942},
    "stab": {"clicks": 1, "turns": 1.75, "heard": 0, "sound": 0.113},
    "drag": {"clicks": 1, "turns": 1.75, "heard": 0, "sound": 0.75},
    "flare1": {"clicks": 2.25, "turns": 1.75, "heard": 1, "sound": 0.916},
    "flare": {"clicks": 2.25, "turns": 0.75, "heard": 0.5, "sound": 0.916},
    "flare2": {"clicks": 2.25, "turns": 0.75, "heard": 0.5, "sound": 0.916},
    "flare3": {"clicks": 3.25, "turns": 0.75, "heard": 0.5, "sound": 0.874},
    "orbit": {"clicks": 4.25, "turns": 1.75, "heard": 1, "sound": 0.832},
    "crab": {"clicks": 4, "turns": 0.75, "heard": 0, "sound": 0.096},
    "twiddle": {"clicks": 2, "turns": 0.75, "heard": 0, "sound": 0.048},
    "scribble": {"clicks": 1.5, "turns": 0.75, "heard": 0, "sound": 0.959},
    "hydroplane": {"clicks": 2, "turns": 0.75, "heard": 0, "sound": 0.942},
    "twinpeaks": {"clicks": 2.75, "turns": 1.75, "heard": 1, "sound": 0.899},
}
PATTERN_NAMES = tuple(PATTERN_STATS)
# The shortest whole cycle of each pattern, in beats (a routine block is a multiple of it).
CYCLE_BEATS = {"chirp": 0.5, "transformer": 2, "flare": 2, "flare2": 2, "flare3": 2, "crab": 2, "twiddle": 2,
               "hydroplane": 2, "twinpeaks": 2}
# Crowd-readable (TR 2.1, DMC champion JFB, S): played more often than the showy ones.
READABLE = ("baby", "forward", "chirp", "transformer", "release", "stab", "backward")
LIGHT = ("baby", "forward", "chirp", "release")          # a chill set: tricks.LIGHT_SCRATCH, the same four

# Human limits (research 6.4, S Hansen & Bresin 2004).
TURNS_HEARD_MAX = 0.3            # scratch_turns_audible_max
CLICKS_PER_S = (3.0, 6.0)        # scratch_fader_clicks_per_s, pro improvisation ~5.7/s
OPEN_MAX_S = 0.5                 # scratch_open_max_s: the engine splits longer openings (max_open)
BABY_MAX_BEATS = 1               # a baby for long sounds dated (S Hansen 2004); in a pro routine one beat
SAME_MAX_BEATS = 4               # no pattern runs longer than a bar in one go (E, "flow" Hansen 2002)

# Vocabulary weights per style and phase ("calm" / "build" / "peak"). Hip hop
# and R&B scratch most (S TR 6-12 an hour); disco and funk ("old school")
# light and short; party/latin and dnb rare and simple (S research 6.1).
VOCAB = {
    "hiphop": {
        "calm": {"baby": 3, "forward": 3, "chirp": 2, "release": 1},
        "build": {"forward": 3, "chirp": 3, "transformer": 3, "baby": 1, "release": 2, "stab": 1.5, "tear": 1.5,
                  "flare1": 1.5, "drag": 1, "backward": 0.5, "flare": 1},
        "peak": {"chirp": 3, "transformer": 3, "forward": 2, "flare": 1.5, "orbit": 1.5, "flare1": 1, "tear": 1.5,
                 "release": 1.5, "stab": 1, "baby": 1, "crab": 0.7, "twiddle": 0.7, "transform": 1, "scribble": 0.6,
                 "hydroplane": 0.5, "flare3": 0.5, "twinpeaks": 0.8, "drag": 0.5},
    },
    "disco": {"calm": {"baby": 1, "forward": 1},
              "build": {"baby": 2, "forward": 2, "chirp": 1, "release": 1, "transformer": 1},
              "peak": {"forward": 2, "chirp": 2, "transformer": 2, "baby": 1, "release": 1, "stab": 1}},
    "funk_soul": {"calm": {"forward": 1, "baby": 1},
                  "build": {"forward": 2, "baby": 1, "release": 1, "chirp": 1},
                  "peak": {"forward": 2, "chirp": 2, "transformer": 1, "release": 1, "baby": 1}},
    "dnb": {"calm": {"chirp": 1}, "build": {"chirp": 2, "stab": 1, "forward": 1},
            "peak": {"chirp": 2, "transformer": 2, "stab": 1, "forward": 1}},
    "latin_club": {"calm": {"baby": 1, "forward": 1}, "build": {"baby": 1, "forward": 2, "chirp": 1},
                   "peak": {"forward": 2, "chirp": 1, "stab": 1}},
    "pop": {"calm": {"forward": 1}, "build": {"forward": 2, "chirp": 1}, "peak": {"forward": 2, "chirp": 1, "stab": 1}},
}
# Scratch moments an hour (transition scratches + phrase-end fills), peak-ish phase
# (research 6.1, S TR); every other style: none (taste bans: techno, hardcore, full-song styles).
DENSITY_PER_HOUR = {"hiphop": (6, 12), "disco": (1, 4), "funk_soul": (1, 3), "dnb": (0, 2), "latin_club": (0, 2),
                    "pop": (0, 2)}
# Styles a scratch never goes in (research 6.5): the planner's rules hold them out; refine drops one that slips in.
BANNED = ("techno", "hard_techno", "trance", "house", "downtempo", "ambient", "classical", "jazz", "songs", "world",
          "country", "rock", "metal_punk", "latin_live", "reggae", "afro")

# Over the mix the scratch sits just under the music; a fill replaces the deck at its level (E, TR 2.1: heard,
# never on top of the track). The engine sets the open level rel_db against the track around the sample.
REL_DB = {"calm": -5.0, "build": -2.5, "peak": -1.5}
FILL_REL_DB = {"calm": -3.0, "build": -1.0, "peak": 0.0}

# Backspin out of a cut (Grandmaster Flash, research 4.3, S; 3-6 spinback/brake moments an hour
# in hip hop including the spinback technique, S TR): a share of the cut-scratches at build and peak.
BACKSPIN_SHARE = 0.15
BACKSPIN_MIN_GAP = 4             # transitions between two backspins (E)
# Beat juggle (research 4.3, E: hip hop only, 0-2 an hour, a showpiece over an instrumental break).
JUGGLE_SHARE = 0.5               # of the phrase-end fills that may take one
JUGGLE_FILLS_BETWEEN = 2         # fills between two juggles (fills come ~3 an hour: about one juggle an hour)
JUGGLE_PATTERNS = (("double", 3), ("stutter", 2), ("build", 2), ("spin", 1))
JUGGLE_BARS = 2

# The sample: the incoming's hook (a vocal word) when the stems pass found one, else a stab the engine
# finds near its entry, or (this share, build and peak) its own first downbeat: a kick scratched (E, TR 2.1).
DOWNBEAT_SHARE = 0.3

# Wordplay (research 4.3): with titles only, a shared title word is a hint; the incoming's word is cut in.
STOPWORDS = frozenset("""a an and the of to in on for at by is it me my you your i we our us he she they them
his her be do no not oh yeah feat ft vs remix mix edit version original radio extended club dub live intro
outro love like with from this that what who all up out""".split())


def _state(rng):
    """Per placement run (one random stream per run): counts the spacing rules need."""
    st = _STATES.get(rng)
    if st is None:
        st = {"transitions": 0, "last_backspin": -99, "fills": 0, "fills_since_juggle": 99, "juggles": 0}
        _STATES[rng] = st
    return st


_STATES = weakref.WeakKeyDictionary()


def phase_kind(calm, tags=()):
    if calm:
        return "calm"
    return "peak" if "peak" in (tags or ()) else "build"


def _pick(rng, weights, exclude=()):
    items = [(n, w) for n, w in weights.items() if n not in exclude and w > 0]
    if not items:
        items = list(weights.items())
    total = sum(w for _, w in items)
    x = rng.random() * total
    for n, w in items:
        x -= w
        if x <= 0:
            return n
    return items[-1][0]


def routine_stats(routine, bpm):
    """Fader clicks a second, the share of heard turns, and the longest run of one
    pattern, of a routine [[name, beats], ...] at `bpm` (from PATTERN_STATS)."""
    beats = sum(b for _, b in routine) or 1.0
    clicks = sum(PATTERN_STATS[n]["clicks"] * b for n, b in routine)
    turns = sum(PATTERN_STATS[n]["turns"] * b for n, b in routine) + max(0, len(routine) - 1)
    heard = sum(PATTERN_STATS[n]["heard"] * b for n, b in routine)
    return {"clicks_per_s": clicks / beats * bpm / 60.0, "heard_share": heard / turns if turns else 0.0,
            "longest": max(b for _, b in routine), "beats": beats}


def pro_ok(routine, bpm, kind):
    """The human limits a pro keeps (calm sets only the light, short ones)."""
    if kind == "calm":
        return all(n in LIGHT for n, _ in routine)
    s = routine_stats(routine, bpm)
    lo, hi = CLICKS_PER_S
    baby = sum(b for n, b in routine if n == "baby")
    return (lo <= s["clicks_per_s"] <= hi + 0.5 and s["heard_share"] <= TURNS_HEARD_MAX
            and s["longest"] <= SAME_MAX_BEATS and baby <= BABY_MAX_BEATS)


def routine(style, kind, beats, bpm, rng, word=False):
    """A routine of `beats` beats: [[name, beats], ...] summing exactly to beats.
    Pro shape (Hansen 2004): bar 1 opens with a readable push pattern; blocks
    of whole cycles; at build and peak the last beat is often the "forward on
    4" (a release) that prepares the next bar; no pattern twice in a row; the
    human limits (pro_ok) or the best of a dozen tries. word: the scratch cuts
    a title word (wordplay): forwards and stabs that keep the word readable."""
    beats = float(beats)
    vocab = (VOCAB.get(style) or VOCAB["hiphop"]).get(kind) or VOCAB["hiphop"]["build"]
    if word:
        vocab = {"forward": 3, "stab": 2, "chirp": 1, "release": 1} if kind != "calm" else {"forward": 2, "release": 1}
    best, best_err = None, None
    for _ in range(16):
        out, left, last = [], beats, None
        first = True
        while left > 1e-9:
            weights = {n: w * (2.0 if first and n in READABLE else 1.0) for n, w in vocab.items()}
            name = _pick(rng, weights, exclude=(last,) if len(vocab) > 1 else ())
            cyc = CYCLE_BEATS.get(name, 1)
            if cyc > left + 1e-9:
                fits = [n for n in vocab if CYCLE_BEATS.get(n, 1) <= left + 1e-9 and n != last]
                if not fits:
                    fits = [n for n in vocab if CYCLE_BEATS.get(n, 1) <= left + 1e-9] or ["forward"]
                name = _pick(rng, {n: vocab.get(n, 1) for n in fits})
                cyc = CYCLE_BEATS.get(name, 1)
            size = cyc
            room = min(left, BABY_MAX_BEATS if name == "baby" and kind != "calm" else SAME_MAX_BEATS)
            while size + cyc <= room + 1e-9 and rng.random() < 0.45:
                size += cyc
            size = min(size, left)
            out.append([name, size])
            left -= size
            last, first = name, False
        # the "forward on 4" pickup: the last beat a release, when it fits (build, peak, 4+ beats)
        if kind != "calm" and beats >= 4 and "release" in vocab and rng.random() < 0.4:
            tail = out[-1]
            cyc, rem = CYCLE_BEATS.get(tail[0], 1), tail[1] - 1
            if tail[0] != "release" and rem >= cyc - 1e-9 and abs(rem / cyc - round(rem / cyc)) < 1e-9:
                tail[1] = rem                      # whole cycles left before the pickup
                out.append(["release", 1.0])
            elif tail[0] != "release" and tail[1] == 1 and len(out) > 1 and out[-2][0] != "release":
                out[-1] = ["release", 1.0]
        merged = []
        for n, b in out:
            if merged and merged[-1][0] == n:
                merged[-1][1] += b
            else:
                merged.append([n, b])
        for m in merged:
            m[1] = round(m[1], 6)
        if pro_ok(merged, bpm, kind):
            return merged
        s = routine_stats(merged, bpm)
        err = (max(0.0, CLICKS_PER_S[0] - s["clicks_per_s"]) + max(0.0, s["clicks_per_s"] - CLICKS_PER_S[1])
               + 10 * max(0.0, s["heard_share"] - TURNS_HEARD_MAX))
        if best is None or err < best_err:
            best, best_err = merged, err
    return best


def plan_pattern(r):
    """The plan's form: a single name, or [[name, beats], ...]."""
    return r[0][0] if len(r) == 1 else [[n, b] for n, b in r]


def title_words(title):
    words = re.findall(r"[a-z0-9']+", str(title or "").lower())
    return {w.strip("'") for w in words if len(w.strip("'")) >= 3 and w.strip("'") not in STOPWORDS}


def wordplay(out_title, in_title):
    """A word both titles share (the longest), or None: a selection hint only."""
    common = title_words(out_title) & title_words(in_title)
    return max(sorted(common), key=len) if common else None


def _style(track, other=None, hard=False):
    a = rulebook.track_style(track.get("playlist"), track.get("bpm"))
    if other is None:
        return a
    return rulebook.pair_style(a, rulebook.track_style(other.get("playlist"), other.get("bpm")), hard)


def refine_transition(trick, out, inc, transition, tags, calm, rng, hooks, vocals):
    """HOOK(B7) from tricks._place: the scratch tricks.py placed on this
    transition, made a pro's: a routine for the style and phase with the
    human hand, the fader limit and the level, wordplay when the titles share
    a word, or (hip hop, a cut, now and then) a backspin out of the
    outgoing's last beat instead. Returns the trick, or None to drop it."""
    st = _state(rng)
    st["transitions"] += 1
    style = _style(out, inc)
    if style in BANNED:
        return None
    kind = phase_kind(calm, tags)
    bpm = float(trick.get("bpm") or out.get("bpm") or 92.0)
    beats = float(trick.get("beats") or 2)
    tech = transition.get("technique")
    d = trick.get("drop_beat")
    if (style == "hiphop" and kind != "calm" and tech == "cut" and d == 0
            and st["transitions"] - st["last_backspin"] > BACKSPIN_MIN_GAP and rng.random() < BACKSPIN_SHARE):
        st["last_backspin"] = st["transitions"]
        spin = 2 if kind == "peak" and beats >= 4 and rng.random() < 0.4 else 1
        return {"name": "backspin_in", "deck": "out", "at_beat": d - spin, "beats": spin, "drop_beat": d,
                "bpm": round(bpm, 2), "level": 0.9, "seed": int(rng.random() * 1e6),
                "why": f"backspin out of the last {'two beats' if spin == 2 else 'beat'}, the next track lands on the one"}
    if not trick.get("hook") and kind != "calm" and trick.get("sample") and rng.random() < DOWNBEAT_SHARE:
        # the incoming's own first downbeat (its kick, on the analysed attack) as the scratch sample
        trick["sample"] = {"at": trick["sample"]["at"], "len": 0.2, "kind": "downbeat"}
        trick["why"] = "scratches the incoming's own first downbeat (its kick) before the drop"
    word = wordplay(out.get("title"), inc.get("title")) if trick.get("hook") else None
    r = routine(style, kind, beats, bpm, rng, word=bool(word))
    trick["pattern"] = plan_pattern(r)
    trick.update(human=True, seed=int(rng.random() * 1e6), max_open=OPEN_MAX_S, rel_db=REL_DB[kind])
    if word:
        trick["wordplay"] = word
        trick["why"] = f"wordplay: '{word}' in both titles, the incoming's word cut in on the drop"
    return trick


def refine_fill(a, track, k, rng, calm, hooks, vocals):
    """HOOK(B7) from tricks._in_track's scratch_fill branch: the phrase-end
    fill as a routine of the track's style, or (hip hop, not calm, about once
    an hour, over two loud bars with no vocal) a beat juggle of two copies of
    the break that ends on the next phrase. Returns the trick (None: drop)."""
    st = _state(rng)
    style = _style(track)
    if style in BANNED:
        return None
    kind = "calm" if calm else ("peak" if float(track.get("energy01") or 0.5) >= rulebook.PEAK_ENERGY else "build")
    bpm = float(track.get("bpm") or 92.0)
    st["fills"] += 1
    st["fills_since_juggle"] += 1
    if style == "hiphop" and not calm and st["fills"] > 1 and st["fills_since_juggle"] > JUGGLE_FILLS_BETWEEN \
            and rng.random() < JUGGLE_SHARE:
        j = _juggle(a, track, k, rng, hooks, vocals)
        if j:
            st["fills_since_juggle"] = 0
            st["juggles"] += 1
            return j
    beats = float(a.get("beats") or 4)
    r = routine(style, kind, beats, bpm, rng)
    a["pattern"] = plan_pattern(r)
    a.update(human=True, seed=int(rng.random() * 1e6), max_open=OPEN_MAX_S, rel_db=FILL_REL_DB[kind])
    return a


def _juggle(a, track, k, rng, hooks, vocals):
    from . import tricks       # late: tricks imports this module
    energy = track.get("bar_energy") or []
    k0 = k - (JUGGLE_BARS - 1)
    if k0 < 0 or k0 >= len(energy) or any(energy[j] < critic.LOUD for j in range(k0, min(len(energy), k + 1))):
        return None
    at = rulebook.bar_time(track, k0)
    end = rulebook.bar_time(track, k + 1)
    if tricks.vocal_in(track, at, end, hooks, vocals):
        return None                       # over an instrumental break only
    names, weights = zip(*JUGGLE_PATTERNS)
    pattern = _pick(rng, dict(zip(names, weights)))
    j = dict(a)
    for key in ("find", "pattern", "human", "seed", "max_open", "rel_db"):
        j.pop(key, None)
    j.update(name="juggle", bar=int(k0), beat=0.0, at=round(at, 3), beats=4.0 * JUGGLE_BARS, bars=JUGGLE_BARS,
             pattern=pattern, big=True, level=0.95, slot="scratch_fill",
             why=f"beat juggle ({pattern}) of two copies of the break, into the next phrase")
    return j


# ── checks for the tests and the notes ───────────────────────────────────
def scratch_moments(tracks):
    """Every scratch moment of a placed set: (set second, name, entry)."""
    out = []
    for t in tracks:
        clock = float(t.get("set_time") or 0.0) - float(t.get("play_from") or 0.0)
        for a in t.get("tricks") or []:
            if a.get("name") in ("scratch_fill", "juggle"):
                out.append((clock + float(a["at"]), a["name"], a))
        tr = t.get("transition") or {}
        mix = clock + float(t.get("mix_out") or 0.0)
        for a in tr.get("tricks") or []:
            if a.get("name") in ("scratch", "backspin_in"):
                out.append((mix, a["name"], a))
        if tr.get("technique") == "scratch_in" and (tr.get("fx") or {}).get("scratch_beats"):
            out.append((mix, "scratch_in", tr))
    return sorted(out, key=lambda x: x[0])
