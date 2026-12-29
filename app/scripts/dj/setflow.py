"""Set flow: how a set moves as a whole, the way a resident DJ shapes an hour.

Four things live here, each called from one small hook in planner.py:

* One song plays once (song keys). The same record often sits in the library
  two or three times: in two playlists, as an upload with the artist in the
  title ("Michael Katana - Help Me [TG004]"), or as the original and a remix of
  it. A DJ never plays one of those twice in a set, nor the original after its
  remix. mark_songs() groups such files once per pool; planner._song() reads
  the group, so the search, the path polish, the top-ups and every re-plan
  (the played records) all see one song.

* The peak has a shape (shape_peaks). A long flat peak is what made a set
  sound like "timing pretty good but that was it": every record the same
  level, the tempo wandering. Resident DJs (research notes: peak-time techno
  and hardcore sets) lift in, hit two or three top moments with a breath
  between them, and lift once more at the end, so the set ends on a full-tempo
  anthem instead of draining out. A long peak is split into moments: lift,
  top, breath, top, ..., final. Each moment keeps the peak's name, playlists,
  band and hardness, and gets its own energy and a tempo aim (bpm_aim) that
  climbs: a set walks its tempo up step by step and holds it (no sag after a
  top moment: the breath is lower energy at the same tempo).

* Tempo discipline (flow_cost). Inside the peak a record well under the
  tempo the set already reached costs (the sag), and so does one far under
  the peak's band (hardcore's 133-150 BPM records, or a hard techno detour,
  in the middle of a 165-200 hardcore peak).

* Every record plays long enough (points_from). A record that comes in late
  (on its drop, after an irregular intro) used to keep the mix-out the planner
  picked from its normal start, so it played 1-30 seconds (two mixes on top of
  each other, set times that seemed to run backwards). The mix-out is picked
  again from where the record really comes in. A thin crate stretches the
  plays (stretch_plays) instead of running out and filling with other styles.
"""
import bisect
import collections
import math
import re

from . import occasions, rulebook, taste

# ── one song plays once ──────────────────────────────────────────────────
_BRACKETS = re.compile(r"[\(\[\{].*?[\)\]\}]")
_FEAT = re.compile(r"\b(?:feat|ft|featuring)\b\.?.*")
_VERSION = re.compile(r"\b(?:original|extended|radio|club|vip|album|instrumental|dub)\s+(?:mix|edit|version)\b")
_JUNK = re.compile(r"\b(?:official (?:video|audio|music video|lyric video)|lyric video|free download|remastered)\b")
_SPLIT = re.compile(r"[,&;/]|\bx\b|\band\b|\bvs\b\.?")
_TAG = re.compile(r"(?:(?:hyper ?techno|hard ?techno|techno|hardstyle|hardcore|schranz|gabber|house|edit|remix|"
                  r"bootleg|rework|refix|re ?edit|flip|vip|mix|version|remaster(?:ed)?|sped up|speed up|nightcore|"
                  r"slowed|reverb|extended|radio|club|original|instrumental|acapella|live|cover|\d{2,4})\s*)+")
_REMIX = re.compile(r"\b(?:remix|edit|bootleg|rework|refix|flip|mix|version|cover)\b")
SAME_SONG_TITLE = 14        # a core title this long (letters) is one song whoever made the version
_WEAK = {"dj", "mc", "the", "and", "feat", "official", "music", "records", "tv", "presents", "aka", "lab", "ost"}


def _plain(s):
    s = (s or "").lower()
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


def core_title(track):
    """The song's own name: no version in brackets, no featuring, no "Artist - " in front."""
    raw = str(track.get("title") or "")
    s = _JUNK.sub(" ", _BRACKETS.sub(" ", raw.lower()))
    s = _FEAT.sub(" ", s)
    parts = [p for p in re.split(r"\s+[-|–]\s+|\s*\|\s*", s) if p.strip()]
    own = _plain(track.get("artist"))
    while len(parts) > 1 and _plain(parts[-2]) != own and (_TAG.fullmatch(_plain(parts[-1]) or "x") or _REMIX.search(parts[-1])):
        parts = parts[:-1]          # "Title - Hypertechno", "Title - Somebody Remix": a version, not the title
    if len(parts) == 1:
        s = parts[0]
    elif len(parts) > 1:
        artist = _plain(track.get("artist"))
        # "Artist - Title" mostly; "Title - Artist" when the last part is the track's own artist
        s = parts[0] if artist and _plain(parts[-1]) == artist else parts[-1]
    s = _VERSION.sub(" ", s)
    core = _plain(s)
    return core or _plain(raw) or raw.strip().lower()


def credits(track):
    """The names a file credits: its artists, the names before " - " in its title, and in its brackets."""
    title = str(track.get("title") or "").lower()
    names = _SPLIT.split(str(track.get("artist") or "").lower())
    parts = re.split(r"\s+[-|–]\s+", _BRACKETS.sub(" ", title))
    names += [x for p in parts[:-1] for x in _SPLIT.split(p)]
    names += [x for b in re.findall(r"[\(\[](.*?)[\)\]]", title) for x in _SPLIT.split(b)]
    words = set()
    for n in names:
        words |= {w for w in _plain(n).split() if len(w) >= 3 and w not in _WEAK}
    return words


def mark_songs(pool):
    """Tag every track with "_song": one key per song (same core title and a shared
    credited name: the artist, a name in the title or a remixer). Idempotent."""
    if not pool or all("_song" in t for t in pool):
        return pool
    groups = {}
    for t in pool:
        groups.setdefault(core_title(t), []).append(t)
    for core, tracks in groups.items():
        if core and len(tracks) > 1 and len(core.replace(" ", "")) >= SAME_SONG_TITLE and len(core.split()) >= 3:
            for t in tracks:                    # "The Enemy Between My Ears" by two acts: one song, two versions
                t["_song"] = ("song", core, min(x.get("track_id") or 0 for x in tracks))
            continue
        if not core or len(tracks) == 1:
            for t in tracks:
                t["_song"] = ("song", core or "#", t.get("track_id"))
            continue
        heads = []                    # (credit words, key) of the songs found so far under this title
        for t in tracks:
            words = credits(t)
            key = next((k for w, k in heads if w & words), None)
            if key is None:
                key = ("song", core, t.get("track_id"))
                heads.append((set(words), key))
            else:
                for i, (w, k) in enumerate(heads):
                    if k == key:
                        heads[i] = (w | words, k)
            t["_song"] = key
    return pool


# ── energy ranked inside each style's own crate ──────────────────────────
RANK_MIN_CRATE = 8          # a playlist this small ranks against the whole pool


TEMPO_HEAT_STYLES = ("hardcore",)   # crates whose fast records read cold (distortion): heat leans on the tempo
TEMPO_HEAT_BAND = 10.0      # BPM: energy is ranked inside bands this wide ...
TEMPO_HEAT_SHARE = 0.7      # ... and the record's tempo place in its crate makes up this share of its heat


def mark_heat(pool, bpm=None):
    """Tag every track with "heat": its energy as a percentile (0..1) inside its own
    playlist, so a distorted hardcore crate whose analysed energies all read 0.30-0.60
    still has its top and its calm records. Tops, breaths and the final are chosen on
    this; the raw energy stays for the critic and the phase targets. In a hardcore crate
    (TEMPO_HEAT_STYLES) the fast records all measure cold, so there heat is half the record's
    tempo place in the crate and half its energy rank inside its 10 BPM band: a top climbs.
    `bpm`: planner.work_bpm. Idempotent."""
    if not pool or all("heat" in t for t in pool):
        return pool
    by = {}
    for t in pool:
        by.setdefault(t.get("playlist"), []).append(t)
    small = [t for ts in by.values() if len(ts) < RANK_MIN_CRATE for t in ts]
    for ts in [ts for ts in by.values() if len(ts) >= RANK_MIN_CRATE] + ([small] if small else []):
        ordered = sorted(ts, key=lambda t: float(t.get("energy01") or 0.0))
        n = len(ordered)
        for k, t in enumerate(ordered):
            t["heat"] = round(k / (n - 1), 4) if n > 1 else 0.5
        if bpm and n >= RANK_MIN_CRATE and occasions.playlist_style(ts[0].get("playlist") or "") in TEMPO_HEAT_STYLES:
            fast = sorted(ts, key=bpm)
            place = {id(t): k / (n - 1) for k, t in enumerate(fast)}
            punch = _punch(ts)
            bands = collections.defaultdict(list)
            for t in ts:
                bands[int(bpm(t) // TEMPO_HEAT_BAND)].append(t)
            for band in bands.values():
                band.sort(key=lambda t: punch[id(t)])
                for k, t in enumerate(band):
                    inside = k / (len(band) - 1) if len(band) > 1 else 0.5
                    t["heat"] = round(TEMPO_HEAT_SHARE * place[id(t)] + (1 - TEMPO_HEAT_SHARE) * inside, 4)
    return pool


def _quiet_db(values):
    return sorted(values)[len(values) // 2] if values else None


def _punch(tracks):
    """{id(track): 0..1} how hard a record hits, from its own analysis rather than the
    energy number (which reads distorted hardcore cold): kick level and bass level (the
    loud half of the beats, beat_k_db / beat_low_db), hit density (the share of beats whose
    kick is within 10 dB of its loud end) and drop strength (the biggest step up in
    bar_energy, 8 bars after against 8 before). Each is ranked in the crate, the four ranks
    averaged; a record without bands keeps its energy rank."""
    feats = {}
    for t in tracks:
        bands = t.get("_bands")
        got = bands(t.get("track_id")) if callable(bands) else None
        kick, low = got if got else (None, None)
        bar = [float(x) for x in t.get("bar_energy") or []]
        drop = max((sum(bar[k:k + 8]) / 8 - sum(bar[k - 8:k]) / 8 for k in range(8, len(bar) - 7)), default=None)
        if kick and low:
            loud_k = sorted(float(x) for x in kick)[len(kick) // 2:]
            loud_l = sorted(float(x) for x in low)[len(low) // 2:]
            top = sorted(float(x) for x in kick)[int(len(kick) * 0.9)]
            dens = sum(1 for x in kick if float(x) >= top - 10.0) / len(kick)
            feats[id(t)] = [sum(loud_k) / len(loud_k), sum(loud_l) / len(loud_l), dens, drop if drop is not None else 0.0]
    out = {}
    if len(feats) >= 3:
        cols = list(zip(*feats.values()))
        ranks = []
        for col in cols:
            order = sorted(col)
            ranks.append({v: k / (len(order) - 1) for k, v in enumerate(order)})
        for key, f in feats.items():
            out[key] = sum(r[v] for r, v in zip(ranks, f)) / len(f)
    for t in tracks:
        out.setdefault(id(t), float(t.get("heat") if t.get("heat") is not None else t.get("energy01") or 0.0))
    return out


def rank(track):
    """The ranked energy (mark_heat), else the raw energy."""
    h = track.get("heat")
    return float(h) if h is not None else float(track.get("energy01") or 0.0)


# ── the peak has a shape ──────────────────────────────────────────────────
SHAPE_MIN_MINUTES = 24      # a peak this long (or longer) gets moments; shorter ones stay one level
SHAPE_MIN_ENERGY = 0.75     # only a real peak (rulebook.PEAK_ENERGY)
LIFT_SHARE, LIFT_MIN = 0.14, 4.0          # the lift-in: share of the peak, at least this many minutes
FINAL_SHARE, FINAL_MIN, FINAL_MAX = 0.25, 8.0, 15.0   # the final lift
TOP_EVERY = 10.0            # one top moment (with its breath) per this many middle minutes (critic: short tops of
TOP_BREATH = 1.2            # 2-3 records, not a 25-minute plateau); a top lasts this many times its breath
BREATH_PLAY = 1.3           # a breath plays its records this much longer (a long, calmer play before the next top)
BREATH_SHARE = 0.75         # a hot set ("go loco", a peak hour) breathes one record: the breath lasts this share of its play
TOP_RECORDS = 3             # ... a top is at most this many records (a top, not a block)
FINAL_RECORDS = 3           # ... and its final this many, ending on the hottest
PACE = {"hard_techno": 1.6}  # a hard phase of this style plays this much longer (hard techno measures ~23 changes an hour)
BREATH_PLAY_HARD = 1.1      # ... in a hard phase only a little: hardcore keeps its pace (about 40 changes an hour)
ENERGY = {"lift": -0.04, "top": 0.1, "breath": -0.22, "final": 0.12}
AIM = {"lift": 0.35, "first_top": 0.55, "last_top": 0.8, "final": 0.9}   # where in the band the tempo aims
CLOSE_FLOOR = 0.7           # a cool-down after a dance peak keeps this much energy and the peak's tempo


def _moments(minutes, breath=None, top_max=None, final=None):
    """[(moment, minutes)] for a peak of `minutes`: lift, top, breath, top, ..., final.
    `breath`: the minutes of one breath (a hot set breathes one record), else a share;
    `top_max`: the longest a top may be (TOP_RECORDS records: more tops then); `final`:
    the final's minutes (a hot set's short final), else a share."""
    lift = max(LIFT_MIN, LIFT_SHARE * minutes)
    final = min(minutes / 3, final) if final else min(FINAL_MAX, max(FINAL_MIN, FINAL_SHARE * minutes))
    middle = minutes - lift - final
    tops = max(2, int(round(middle / TOP_EVERY)))
    if breath and top_max:
        tops = max(tops, int(math.ceil((middle + breath) / (top_max + breath))))
    unit = middle / (tops * TOP_BREATH + (tops - 1))
    top = unit * TOP_BREATH
    if breath and breath < unit:
        top = (middle - breath * (tops - 1)) / tops
        unit = breath
    out = [("lift", lift)]
    for k in range(tops):
        out.append(("top", top))
        if k < tops - 1:
            out.append(("breath", unit))
    out.append(("final", final))
    return out


def shape_peaks(event, play=None):
    """Split each long peak phase into moments (see the module text). Each moment is the
    peak phase with its own minutes, energy, `moment` and `bpm_aim`; a dance cool-down
    after it holds the tempo and some energy. Returns the event (changed in place)."""
    phases = event.get("phases") or []
    if not phases or event.get("_shaped"):
        return event
    out = []
    for i, p in enumerate(phases):
        name = str(p.get("name") or "")
        energy = float(p.get("energy") or 0.0)
        if not (name.startswith("peak") and energy >= SHAPE_MIN_ENERGY and float(p.get("minutes") or 0) >= SHAPE_MIN_MINUTES):
            if name.startswith("cool") and out and out[-1].get("moment") == "final":
                last = out[-1]
                p = dict(p, energy=round(max(energy, CLOSE_FLOOR), 2), moment="close",
                         bpm=list(last.get("bpm") or p.get("bpm") or []), bpm_aim=last.get("bpm_aim"))
            out.append(p)
            continue
        lo, hi = (p.get("bpm") or (0, 0))[:2] if p.get("bpm") else (0, 0)
        width = float(hi) - float(lo)
        hot = taste.starts_hot(event) and style_of(p) in taste.KICK_HEAVY     # a hot club set (not a hip hop party)
        one = top_max = final = None
        if hot:
            # one record a breath (it starts the breath and outlasts it), at most TOP_RECORDS a top,
            # a short final of FINAL_RECORDS ending on the hottest; `play`: planner.play_target
            rec = (play(dict(p, energy=1.0)) if play else (90.0 if p.get("hard") else 180.0)) / 60.0
            calm = (play(dict(p, energy=max(0.05, energy + ENERGY["breath"]))) if play else rec * 60) / 60.0
            one, top_max, final = BREATH_SHARE * calm, TOP_RECORDS * rec, FINAL_RECORDS * rec
        moments = _moments(float(p["minutes"]), one, top_max, final)
        tops = sum(1 for m, _ in moments if m == "top")
        seen, aim = 0, None
        for m, minutes in moments:
            q = dict(p, minutes=round(minutes, 2), moment=m,
                     energy=round(min(1.0, max(0.05, energy + ENERGY[m])), 2))
            if m == "breath" and not hot:
                q["play_scale"] = round(float(p.get("play_scale") or 1.0) * (BREATH_PLAY_HARD if p.get("hard") else BREATH_PLAY), 2)
            if width > 0:
                if m == "lift":
                    aim = lo + AIM["lift"] * width
                elif m == "top":
                    share = AIM["first_top"] + (AIM["last_top"] - AIM["first_top"]) * (seen / max(1, tops - 1))
                    aim = lo + share * width
                    seen += 1
                elif m == "final":
                    aim = lo + AIM["final"] * width
                # a breath holds the tempo of the top before it
                q["bpm_aim"] = round(aim, 1)
            out.append(q)
    # the minutes still add up exactly to the set
    total = sum(float(p.get("minutes") or 0) for p in phases)
    got = sum(float(p.get("minutes") or 0) for p in out)
    if out and abs(total - got) > 1e-6:
        out[-1]["minutes"] = round(float(out[-1]["minutes"]) + total - got, 2)
    event["phases"] = out
    event["_shaped"] = True
    return event


def moments(event):
    """[(moment, start minute)] of a shaped event, for notes and tests."""
    out, clock = [], 0.0
    for p in event.get("phases") or []:
        if p.get("moment"):
            out.append((p["moment"], round(clock, 1)))
        clock += float(p.get("minutes") or 0)
    return out


# ── tempo discipline ──────────────────────────────────────────────────────
SAG_FREE = {"breath": 2.0, "close": 1.0, "final": 1.0, "build": 1.0, "lift": 1.0}   # % under the tempo reached that costs nothing
# (the build and the lift never fall back under the tempo reached, the close holds it within 1 %)
SAG_FREE_DEFAULT = 1.5
SAG_COST = 1.0              # per % past that
SAG_MAX = 2.5
SAG_LOOKBACK = 10           # the tempo reached: the fastest of this many records before
FLOOR_FREE = 3.0            # % under the band's low end that costs nothing in a peak moment
FLOOR_COST = 1.0            # ... past it, plus 0.1 per %
SHAPED = ("lift", "top", "breath", "final", "close")


def _signed(a, b):
    """b's tempo against a in %, folded only when b is near a's double or half (a 133 after
    a 200 is a 33 % drop, not a 266 a third up)."""
    if not a or not b:
        return 0.0
    r = b / a
    b = b / 2 if r > 1.6 else b * 2 if r < 0.625 else b
    return (b - a) / a * 100


RISE_COST = 0.6             # per % a record sits above the set's RISE_MAX cap from its opener


def event_minutes(event):
    """The set's length in minutes: the event's own, else its phases added up (60 when neither is known)."""
    return float(event.get("minutes") or sum(float(p.get("minutes") or 0) for p in event.get("phases") or []) or 60)


def rise_cost(seq, track, phase, bpm, minutes):
    """What a record above the set's tempo cap costs: the set climbs at most RISE_MAX (per hour, rise_cap) from
    the record it opened with. The shaped sets' aims are capped the same way (aim_tempos), but a record may sit
    a few % above its aim for AHEAD_MAX at most, and a 'house party 1 hour' so walked 120 -> 135 bpm (v10 tier 0)
    while its aims stopped at 128. `bpm`: planner.work_bpm; `minutes`: the whole set's (event_minutes).
    A rule of the clean style (rulebook.clean_set): the default style has no cap, 0.0."""
    if not rulebook.clean_set() or not seq or phase.get("chapter"):      # (different genres: every chapter has its own tempo)
        return 0.0
    cap = rise_cap(style_of(phase), bpm(seq[0]), minutes)
    over = _signed(cap, bpm(track))
    return RISE_COST * over if over > 0 else 0.0


def flow_cost(seq, track, phase, bpm):
    """What playing `track` next costs for the set's tempo line in a shaped set: a sag under
    the tempo the set reached, a record far under the peak's band, or one far ahead of the
    tempo this part of the set aims at (rushing to the top tempo early leaves only slower
    records for the end). `bpm`: planner.work_bpm (passed in: no planner import here)."""
    moment = phase.get("moment")
    aim = phase.get("bpm_aim")
    if not seq or not (moment in SHAPED or (aim and phase.get("aimed"))):
        return 0.0
    now = bpm(track)
    cost = 0.0
    lo = (phase.get("bpm") or (0, 0))[0]
    if lo and moment in SHAPED:
        under = -_signed(lo, now)
        if under > FLOOR_FREE:
            cost += FLOOR_COST + 0.1 * (under - FLOOR_FREE)
    if aim:
        ahead = _signed(aim, now)
        if ahead > AHEAD_FREE:
            cost += min(AHEAD_MAX, AHEAD_COST * (ahead - AHEAD_FREE))
        elif moment in ("top", "final") and -ahead > BEHIND_FREE:
            cost += min(AHEAD_MAX, AHEAD_COST * (-ahead - BEHIND_FREE))    # the climb keeps going
    heat = rank(track)
    if phase.get("energy_floor") is not None and heat < phase["energy_floor"]:
        cost += HEAT_COST * (phase["energy_floor"] - heat)
    if phase.get("energy_ceiling") is not None and heat > phase["energy_ceiling"]:
        cost += HEAT_COST * (heat - phase["energy_ceiling"])
    if phase.get("tempo_reserve") and now >= phase["tempo_reserve"] - 1e-6:
        cost += RESERVE_COST
    step = abs(_signed(bpm(seq[-1]), now))
    if step > STEP_FREE:
        cost += STEP_COST * (step - STEP_FREE)          # the climb goes in small steps (2-4 BPM a mix)
    if moment in ("top", "final") and _half_time(track, now):
        cost += HALF_TIME_COST          # a half-time record sounds like a tempo drop: a breath may have it
    if (moment and moment != "lift") or (not moment and phase.get("name") == "build"):
        reached = max(bpm(t) for t in seq[-SAG_LOOKBACK:])
        sag = -_signed(reached, now)
        free = SAG_FREE.get(moment, SAG_FREE_DEFAULT)
        if sag > free:
            cost += min(SAG_MAX, SAG_COST * (sag - free))
    return cost


HALF_TIME_COST = 8.0


def _half_time(track, work):
    """True when the record's own beat runs at half (or double) the tempo the set plays it at."""
    raw = float(track.get("bpm") or 0.0)
    return bool(raw and work and abs(raw - work) / work > 0.25)


AHEAD_FREE = 3.0            # % over the aim that costs nothing ...
AHEAD_COST = 0.3            # ... past it, per %
AHEAD_MAX = 3.0
STEP_FREE = 3.0             # % one mix may move the tempo in a shaped set for free ...
STEP_COST = 0.6             # ... past it, per %
BEHIND_FREE = 3.0           # a top or the final this much (%) under its aim starts to cost too


# ── every record plays long enough ────────────────────────────────────────
def points_from(track, phase, entry, mix_out, points, least):
    """(play_from, mix_out) for a record that comes in at `entry` (a later point than its
    mix-in): when the planned mix-out leaves it less than `least` seconds, the mix-out is
    picked again from the entry (`points(track, phase)` = planner._mix_points on a copy
    whose mix-in is the entry). A short record keeps what it has."""
    if mix_out - entry >= least:
        return entry, mix_out
    again = points(dict(track, mix_in=entry, _mix_points={}), phase)[1]
    return entry, max(mix_out, again)


STRETCH_MAX = 1.15          # a thin crate plays its records at most this much longer
STRETCH_MAX_HARD = 1.3     # ... a hard crate up to this (only just enough to fill the hour)
HARD_MARGIN = 1.1           # ... a hard crate only this much (it would rather end a little short than slow down)
STRETCH_MARGIN = 1.4        # ... until the crate holds this much more than the set needs (plays end on phrases and outros, short of the aim)


def stretch_plays(event, pool, seconds, wanted, bpm=None):
    """Playlists that hold too little music (in the set's tempo band) for the minutes the set
    gives them play each record longer (phase["play_scale"], up to STRETCH_MAX) instead of
    running out and filling with other styles. `seconds(track, phase)`:
    planner.playable_seconds; `wanted(track, phase)`: True when the track belongs to it;
    `bpm`: planner.work_bpm. In a shaped set the half-time records do not count: they stay
    out of the tops and the final, where a thin crate's fast records go."""
    groups = {}
    for p in event.get("phases") or []:
        if p.get("genres"):
            groups.setdefault(tuple(p["genres"]), []).append(p)
    for ps in groups.values():
        hard = any(p.get("hard") for p in ps)
        need = sum(float(p.get("minutes") or 0) for p in ps) * 60
        lo = min((p.get("bpm") or (0, 0))[0] for p in ps)
        hi = max((p.get("bpm") or (0, 0))[1] for p in ps)
        probe = dict(max(ps, key=lambda p: float(p.get("energy") or 0)), bpm=[lo, hi])
        shaped = any(p.get("moment") for p in ps)
        have = sum(seconds(t, probe) for t in pool if wanted(t, probe)
                   and not (shaped and bpm and _half_time(t, bpm(t))))
        margin = HARD_MARGIN if hard else STRETCH_MARGIN
        if have <= 0 or have >= need * STRETCH_MARGIN:
            continue
        # a hard crate keeps its pace (short plays are the style, about 40 changes an hour) as far
        # as it can: only just enough longer plays to fill the hour, and it may end a few
        # minutes short (SHORT_OK) or borrow from its hard neighbours (planner.plan)
        if hard:
            scale = min(STRETCH_MAX_HARD, max(1.0, need * margin / have))
            # what the crate cannot fill comes off the climb, not the final: the final starts
            # that much earlier and gets the minutes (the set may end up to SHORT_OK short)
            short = SHORT_OK + 120 if need * margin > have * scale else 0.0    # a thin hard crate ends up to 7 min early
            final = next((p for p in ps if p.get("moment") == "final"), None)
            before = [p for p in ps if p.get("moment") and p is not final]
            if final and before and short > 30:
                room = sum(float(p["minutes"]) for p in before)
                for p in before:
                    p["minutes"] = round(float(p["minutes"]) * (1 - short / 60 / room), 2)
                final["minutes"] = round(float(final["minutes"]) + short / 60, 2)
        else:
            scale = min(STRETCH_MAX, max(1.0, need * margin / have))
        scale = round(scale, 2)
        for p in ps:
            p["play_scale"] = round(scale * float(p.get("play_scale") or 1.0), 2)
            p["thin"] = True
    return event


BORROW_SAG = 4.0            # % under the tempo reached a borrowed record may sit


def fitting(sequence, more, bpm):
    """The records borrowed to top a thin set up that keep its tempo: the leading part of
    `more` that sags at most BORROW_SAG % under the tempo reached and steps up at most
    BLOCK_STEP %. A record that would drain the end (or jump) stops it there: the set then
    ends a little short instead."""
    if not sequence:
        return list(more)
    out, last = [], sequence[-1]
    reached = max(bpm(t) for t in sequence[-END_LOOKBACK:])
    for t in more:
        if -_signed(reached, bpm(t)) > BORROW_SAG or _signed(bpm(last), bpm(t)) > BLOCK_STEP:
            break
        out.append(t)
        reached, last = max(reached, bpm(t)), t
    return out


def fits_borrowed(sequence, track, bpm):
    """fitting()'s rule for one record right after `sequence`: at most BORROW_SAG % under the tempo
    reached over the last END_LOOKBACK records and at most BLOCK_STEP % over the last one."""
    if not sequence:
        return True
    reached = max(bpm(t) for t in sequence[-END_LOOKBACK:])
    return -_signed(reached, bpm(track)) <= BORROW_SAG and _signed(bpm(sequence[-1]), bpm(track)) <= BLOCK_STEP


def style_of(phase):
    """The style most of the phase's playlists say (occasions.playlist_style)."""
    styles = [occasions.playlist_style(g) for g in phase.get("genres") or []]
    styles = [x for x in styles if x]
    return collections.Counter(styles).most_common(1)[0][0] if styles else None


def pace_scale(phase):
    """How much longer a hard phase of a slow-changing hard style plays (PACE), else 1."""
    return PACE.get(style_of(phase), 1.0) if phase.get("hard") else 1.0


def set_pace(event):
    """Each hard phase plays at its style's measured pace (PACE): hard techno about 23 changes
    an hour, not hardcore's 40. Returns the event."""
    for p in event.get("phases") or []:
        k = pace_scale(p)
        if k != 1.0 and not p.get("_paced"):
            p["play_scale"] = round(float(p.get("play_scale") or 1.0) * k, 2)
            p["_paced"] = True
    return event


# ── where the tempo aims, from the crate itself ───────────────────────────
HEAT = {"top": ("floor", 0.88), "final": ("floor", 0.85), "breath": ("ceiling", 0.5)}
HEAT_THIN = {"top": ("floor", 0.6), "final": ("floor", 0.6), "breath": ("ceiling", 0.45)}
# a top moment plays records from the crate's hottest eighth, a breath none from its upper half
HEAT_COST = 10.0            # per unit of energy a record misses that by
RESERVE_SHARE = 0.8         # this share of the final's place in the crate (by tempo) is kept for it
RESERVE_COST = 1.5
OUTLIER_SHARE = 0.03        # a thin crate's slowest records (this share) stay out of its tempo line
TOP_STEP = 1.4              # % each top (and the final) aims above the moment before it
CLEAN_TOP_STEP = 0.8        # ... in a clean set (v10)
# The clean style's tempo cap (rulebook.clean_set; the default style climbs as before, without one).
# v10 (set-programming research 2026-12-24): a pro rides the tempo up a few % over an hour and does the energy work with
# the records, not the pitch fader (DJ Rush 134.3-134.8 bpm for 102 min; Kim 2020: 86 % of played tracks stretched
# under 5 %; guides: +1 bpm a transition, ~10 bpm over a whole arc). The planner walked a crate from its slow end to its
# fast end (techno 139 -> 152, a house party 120 -> 140 in an hour). RISE_MAX caps what an hour may climb from where it
# opens, per style; a shorter set climbs proportionally (never less than half the hour's rise).
RISE_MAX = {"techno": 6.0, "hard_techno": 8.0, "hardcore": 10.0, "house": 4.0, "trance": 3.0, "dnb": 3.0}
RISE_DEFAULT = 5.0
RISE_HOURS_MAX = 1.5        # a set longer than this (hours) climbs no further: a night rises like 90 minutes do
FINAL_SPAN = 3.0            # % under the capped end a hot set's final band starts


def rise_cap(style, base, minutes, scale=1.0):
    """The tempo a set of `minutes` may reach from its first aim `base` (RISE_MAX per hour; `scale`: a crate that
    cannot fill the hour inside it climbs more, build_peak's CAP_WIDEN)."""
    rise = RISE_MAX.get(style, RISE_DEFAULT) * max(0.5, min(RISE_HOURS_MAX, float(minutes or 60) / 60.0)) * scale
    return float(base) * (1 + rise / 100)
AIM_SHARE = {"warm-up": 0.15, "build": 0.28, "lift": 0.38, "first_top": 0.55, "last_top": 0.8, "final": 0.92}


def _quantile(values, q):
    values = sorted(values)
    if not values:
        return None
    k = min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))
    return values[k]


def aim_tempos(event, pool, wanted, bpm):
    """bpm_aim of every phase of a shaped set from the tempos its crate really holds
    (the phase playlists in the set's band): the warm-up near the crate's slow end, the
    lift, the tops climbing, the final near its fast end; a breath holds the top before.
    A thin crate (stretch_plays) is played through in tempo order: each phase aims at the
    crate's tempo at its place in time, so the set climbs instead of running out of
    fast records halfway and falling back. Only sets with a shaped peak (shape_peaks)."""
    phases = event.get("phases") or []
    if not any(p.get("moment") for p in phases):
        return event
    total = sum(float(p.get("minutes") or 0) for p in phases) or 1.0
    groups = {}
    for p in phases:
        if p.get("genres"):
            groups.setdefault(tuple(p["genres"]), []).append(p)
    crates, heat = {}, {}
    for key, ps in groups.items():
        thin = any(p.get("thin") for p in ps)
        lo = min((p.get("bpm") or (0, 0))[0] for p in ps)
        hi = max((p.get("bpm") or (0, 0))[1] for p in ps)
        # a thin crate is played through: all its tempos count (but a lone outlier), else the set's band
        probe = dict(ps[0], bpm=[0, 1e9] if thin else [lo, hi])
        own = [t for t in pool if wanted(t, probe)]
        tempos = sorted(bpm(t) for t in own)
        if thin and len(tempos) >= 10:
            tempos = tempos[int(len(tempos) * OUTLIER_SHARE):]
        crates[key] = tempos
        heat[key] = [rank(t) for t in own]
    clock, tops, seen, aim = 0.0, sum(1 for p in phases if p.get("moment") == "top"), 0, None
    base = {}                   # the first aim per crate: the rise is measured from it (rise_cap)
    for p in phases:
        minutes = float(p.get("minutes") or 0)
        crate = crates.get(tuple(p.get("genres") or ()))
        moment = p.get("moment") or str(p.get("name") or "")
        share = None
        if moment == "top":
            share = AIM_SHARE["first_top"] + (AIM_SHARE["last_top"] - AIM_SHARE["first_top"]) * (seen / max(1, tops - 1))
            seen += 1
        elif moment in AIM_SHARE:
            share = AIM_SHARE[moment]
        if share is not None and p.get("thin"):
            share = min(0.97, (clock + minutes / 2) / total)       # a thin crate: its place in time
        if crate and share is not None:
            aim = _quantile(crate, share)
            if rulebook.clean_set() and not p.get("thin"):      # (a thin crate is played through: its place in time sets the aim)
                key = tuple(p.get("genres") or ())
                base.setdefault(key, aim)
                aim = min(aim, rise_cap(style_of(p), base[key], total))
        if crate and aim and moment not in ("cool-down",):
            p["bpm_aim"], p["aimed"] = round(aim, 1), True
            band = list(p.get("bpm") or [])
            if band and aim < band[0] * 1.03:        # the crate's slow end opens a thin set: inside its band
                p["bpm"] = [int(aim * 0.97), band[1]]
        energies = heat.get(tuple(p.get("genres") or ()))
        if energies and moment in HEAT:
            side, q = (HEAT_THIN if p.get("thin") else HEAT)[moment]     # a thin crate plays what it has
            p["energy_" + side] = round(_quantile(energies, q), 3)
        clock += minutes
    # every top steps the tempo up (145 -> 147 -> 150), the final above the last top; a breath
    # holds its top's tempo. Not in a thin crate (its place in time sets the aim).
    last, cap = None, None
    for p in phases:
        crate = crates.get(tuple(p.get("genres") or ()))
        if not p.get("aimed") or p.get("thin") or not crate or style_of(p) not in taste.KICK_HEAVY:
            continue                    # (four-to-the-floor styles: hip hop does not climb per top)
        cap = _quantile(crate, 0.97)
        key = tuple(p.get("genres") or ())
        if key in base:
            cap = min(cap, rise_cap(style_of(p), base[key], total))
        moment = p.get("moment")
        if moment in ("top", "final") and last is not None:
            top_step = CLEAN_TOP_STEP if rulebook.clean_set() else TOP_STEP
            p["bpm_aim"] = round(min(cap, max(float(p["bpm_aim"]), last * (1 + top_step / 100))), 1)
        if moment in ("breath", "close") and last is not None:
            p["bpm_aim"] = round(last, 1)              # a breath and the close hold the tempo reached
        if moment in ("lift", "top", "final"):
            last = float(p["bpm_aim"])
    # the fastest records wait for the final lift (like the peak's hottest wait for the peak)
    final = [p for p in phases if p.get("moment") == "final"]
    if final:
        share = 1.0 - RESERVE_SHARE * float(final[0].get("minutes") or 0) / total
        for p in phases:
            if p is final[0]:
                break
            crate = crates.get(tuple(p.get("genres") or ()))
            if crate and p.get("aimed"):
                p["tempo_reserve"] = round(_quantile(crate, share), 1)
    return event


# ── the ending lands on top ───────────────────────────────────────────────
END_SAG = 2.0               # a last record this much (%) under the tempo just reached is a drain ...
END_DROP = 0.3              # ... or this much under the energy just reached
END_LOOKBACK = 6
END_SLACK = 60              # ... and is left out when the set without it (its new last riding out) still ends this close (s)
END_TRIES = 3
END_TRIES_THIN = 6          # a thin crate may leave out more of a draining tail (down to SHORT_OK short)


def weak_ending(event, tracks, energy, bpm, half=None):
    """True when the last record of a shaped set drains it (slower or much calmer than the
    records just before) and the set is long enough without it: the DJ ends on the anthem
    before. `energy(i)`, `bpm(i)`: the i-th record's energy and working tempo."""
    if len(tracks) < END_LOOKBACK + 2 or not any(p.get("moment") == "final" for p in event.get("phases") or []):
        return False
    n = len(tracks)
    before = range(n - 1 - END_LOOKBACK, n - 1)
    reached = max(bpm(i) for i in before)
    sag = -_signed(reached, bpm(n - 1))
    drop = max(energy(i) for i in before) - energy(n - 1)
    return sag > END_SAG or drop > END_DROP or bool(half and half(n - 1))


def ride_out(event, entry, track):
    """The last record of a shaped set rides out to its own outro (the analysed mix-out):
    the anthem ends the night whole, it is not cut on a phrase. Changes `entry` in place."""
    if not any(p.get("moment") == "final" for p in event.get("phases") or []):
        return entry
    outro = float(track.get("mix_out") or track.get("duration") or 0.0)
    if outro > float(entry.get("mix_out") or 0.0) and not entry.get("transition"):
        entry["mix_out"] = round(outro, 3)
    return entry


def end_on_top(event, sequence, tracks, drop, set_end):
    """The DJ ends on the anthem: while the last record of a shaped set drains it
    (weak_ending) and the set without it still ends within END_SLACK of the asked length
    (its new last record riding out, ride_out), it is left out. `drop(sequence, tracks)`:
    the set rebuilt without its last record (planner._rebuild_dropped); `set_end(tracks)`:
    where a built set ends. Returns (sequence, tracks)."""
    thin = bool(((event.get("phases") or [{}])[-1]).get("thin"))
    want = float(event.get("minutes") or 0) * 60 - (SHORT_OK if thin else END_SLACK)
    for _ in range(END_TRIES_THIN if thin else END_TRIES):
        heat = lambda i: rank(sequence[i])
        tempo = lambda i: float(sequence[i].get("bpm_work") or sequence[i].get("bpm") or 0.0)
        half = lambda i: _half_time(sequence[i], tempo(i))
        if not weak_ending(event, tracks, heat, tempo, half):
            break
        seq2, built = drop(sequence, tracks)
        if not built:
            break
        last = dict(built[-1])
        ride_out(event, last, seq2[-1])
        if set_end(built[:-1] + [last]) < want:
            break
        sequence, tracks = seq2, built
    if tracks:
        ride_out(event, tracks[-1], sequence[-1])
    return sequence, tracks


TUCK_MAX = 6                # at most this many draining tail records are moved up


def tuck_tail(event, sequence, bpm, keep_first=False):
    """A thin crate runs out of its fastest records just before the end, and the search
    fills the last minutes with the slower ones it left behind (200, 200, 200, 192, 181).
    A DJ plays those on the way up: each draining tail record (END_SAG under the tempo
    reached) moves to the place in the climb where its tempo fits. Only shaped sets.
    Returns the new order, or None when nothing moved."""
    if not any(p.get("moment") == "final" for p in event.get("phases") or []) or len(sequence) < 8:
        return None
    seq, moved = list(sequence), 0
    while moved < TUCK_MAX:
        last = seq[-1]
        b = bpm(last)
        reached = max(bpm(t) for t in seq[-1 - END_LOOKBACK:-1])
        if -_signed(reached, b) <= END_SAG:
            break
        rest = seq[:-1]
        lo = 1 if keep_first else 0
        spot = None
        for j in range(len(rest) - 1, lo, -1):          # the latest place in the climb it fits
            if bpm(rest[j - 1]) <= b * 1.005 and bpm(rest[j]) >= b * 0.995:
                spot = j
                break
        if spot is None and b <= bpm(rest[lo]) * 1.005:
            spot = lo                                   # slower than the opener: it opens
        if spot is None:
            break
        seq = rest[:spot] + [last] + rest[spot:]
        moved += 1
    return seq if moved else None


# ── each tempo block ends on its hottest record ──────────────────────────
# ── the sound experiment (sound.py, card 31): off unless the planner put a model on the records ──
SOUND_MARGIN = 0.5          # a re-order for a soft rule may cost the set this much sound score (one link is -1..1), not more
SOUND_HEAT_TIE = 0.08       # ripen: two neighbours this close in heat may stand either way round (the better sounding one)
SOUND_SLOT = 0.15           # build_peak: what the sound of a pick is worth at most per unit of weight (the night's luck: 0.15)
SOUND_SLOT_WEIGHT = 2.0     # ... and the weight counts up to this


def sound_model(seq):
    """The planner's sound model (sound.Sound, on every record of the pool) or None: the experiment is off."""
    return seq[0].get("_sound") if seq else None


def sound_total(seq, model=None, start=1):
    """The sound score of an order, unweighted: the sum over its links from place `start` (each -1..1; a
    link the model cannot judge counts 0). 0.0 when the experiment is off."""
    model = model or sound_model(seq)
    if model is None:
        return 0.0
    return sum(model.raw(seq[:k], seq[k]) or 0.0 for k in range(max(1, start), len(seq)))


def sound_bonus(order, run):
    """build_peak: a bounded bonus for the records `run` after `order`: the mean sound score of
    the links into them, times SOUND_SLOT and the weight (capped). 0.0 when the experiment is off."""
    model = sound_model(run) if run else None
    if model is None or not (order or len(run) > 1):
        return 0.0
    seq = list(order) + list(run)
    first = max(1, len(order))
    return SOUND_SLOT * min(SOUND_SLOT_WEIGHT, model.weight) * sound_total(seq, model, first) / (len(seq) - first)


BLOCK_SPAN = 3.0            # % a tempo block spans
BLOCK_STEP = 3.5           # ... and no tempo step gets bigger than this (or than it was)
BLOCK_KEY_SLACK = 0.4       # a block is re-ordered when its key moves lose at most this much


def phase_of(event, seconds):
    clock = 0.0
    for p in event.get("phases") or []:
        clock += float(p.get("minutes") or 0) * 60
        if seconds < clock:
            return p
    return (event.get("phases") or [{}])[-1]


def ripen(event, sequence, bpm, keys, keep_first=False, seconds=None, start=0.0):
    """Inside each tempo block (records within BLOCK_SPAN % of each other) the records go
    calm to hot, half-time records first: each block, the tops and the final build to their
    biggest record instead of spending it early (critic: a strict tempo sort makes the energy
    random). A block keeps its old order when its key moves would get worse
    (`keys(a, b)`: planner.harmonic_score on the two records' Camelot keys). Shaped sets only.
    With the sound experiment on (sound_model): neighbours about as hot (SOUND_HEAT_TIE) stand the
    way round that sounds better, and a re-order that costs the set more than SOUND_MARGIN of sound
    score is cut down to the block's hard rules: half-time records first, and a top or the final
    ending on its hottest record.
    Returns the new order, or None when nothing moved."""
    if not any(p.get("moment") for p in event.get("phases") or []) or len(sequence) < 4:
        return None
    seq, i, moved = list(sequence), 1 if keep_first else 0, False
    where, clock = [], float(start)
    for t in seq:               # each record's moment, from the set clock (`seconds(track, phase)`)
        phase = phase_of(event, clock)
        where.append(phase.get("moment") or phase.get("name"))
        clock += seconds(t, phase) if seconds else 240.0
    heat = lambda t: rank(t) - (1.0 if _half_time(t, bpm(t)) else 0.0)
    model = sound_model(seq)
    sound0 = sound_total(seq, model)        # the margin is from the order that came in, over all blocks together
    while i < len(seq):
        j = i + 1
        while j < len(seq) and where[j] == where[i] and \
                max(bpm(t) for t in seq[i:j + 1]) <= min(bpm(t) for t in seq[i:j + 1]) * (1 + BLOCK_SPAN / 100):
            j += 1
        if j - i >= 2 and where[i] != "breath":         # a breath keeps its calm order
            block = seq[i:j]
            new = sorted(block, key=heat)
            if [id(t) for t in new] != [id(t) for t in block]:
                def full(b):
                    return ([seq[i - 1]] if i else []) + b + ([seq[j]] if j < len(seq) else [])

                def links(b):
                    return sum(keys(x, y) for x, y in zip(full(b), full(b)[1:]))

                def step(b):
                    return max(abs(_signed(bpm(x), bpm(y))) for x, y in zip(full(b), full(b)[1:]))
                ok = lambda b: links(b) >= links(block) - BLOCK_KEY_SLACK and step(b) <= max(step(block), BLOCK_STEP)
                if model is not None:
                    sound = lambda b: sound_total(seq[:i] + b + seq[j:], model)
                    was = sound(block)
                    for _ in range(len(new)):           # near-ties in heat: the better sounding way round
                        swapped = False
                        for k in range(len(new) - 1):
                            if _half_time(new[k], bpm(new[k])) != _half_time(new[k + 1], bpm(new[k + 1])) or \
                                    abs(heat(new[k]) - heat(new[k + 1])) > SOUND_HEAT_TIE or \
                                    (k + 2 == len(new) and where[i] in ("top", "final")):
                                continue                # half-time first and the hottest last are not ties
                            alt = new[:k] + [new[k + 1], new[k]] + new[k + 2:]
                            if ok(alt) and sound(alt) > sound(new) + 1e-9:
                                new, swapped = alt, True
                        if not swapped:
                            break
                    if sound(new) < min(was, sound0 - SOUND_MARGIN):
                        # too dear in sound: only the hard rules move (half-time first, the hottest last)
                        new = [t for t in block if _half_time(t, bpm(t))] + [t for t in block if not _half_time(t, bpm(t))]
                        if where[i] in ("top", "final"):
                            top = max(new, key=heat)
                            new = [t for t in new if t is not top] + [top]
                if [id(t) for t in new] != [id(t) for t in block] and ok(new):
                    seq[i:j] = new
                    moved = True
        i = j
    return seq if moved else None



# ── the arc rules, checked on the built set ─────────────────────────────
ARC_REACH = 4               # a repair swaps records at most this many places apart ...
ARC_SPAN = 3.0              # ... of tempos within this many % ...
ARC_SWAPS = 24              # ... at most this many swaps per round
ARC_CLASH_SLACK = 2         # a far key clash more only to clear an arc fault, at most this many (it is mixed as a cut)


def _segments(event, tracks, times=None):
    """[(moment, [indices])] of the built set, in order, one entry per phase played.
    `times`: the start of each place instead of the tracks' set_time."""
    out, last = [], None
    for i, t in enumerate(tracks):
        p = phase_of(event, float(times[i] if times is not None else (t.get("set_time") or 0.0)))
        if p is not last:
            out.append((p.get("moment") or p.get("name"), []))
            last = p
        out[-1][1].append(i)
    return out


def arc_faults(event, sequence, tracks, bpm, segs=None):
    """The hard arc rules on a built set (ranked energy): every top beats the lift, every
    breath is cooler than the top before it, the final rises calm to hot with its hottest
    record last or next to last, no half-time record in a top or the final, the set's
    hottest record kept for the final in a hardcore set (anthem_late). Returns a
    dict rule -> [passed, checked]."""
    segs = segs or _segments(event, tracks)
    mean = lambda ix: sum(rank(sequence[i]) for i in ix) / len(ix)
    res = {"top_beats_lift": [0, 0], "breath_cooler": [0, 0], "final_rises": [0, 0], "no_half_time": [0, 0],
           "tops_build": [0, 0], "climb_holds": [0, 0], "final_hot": [0, 0]}
    lift = next((ix for m, ix in segs if m == "lift"), None)
    prev_top = None
    tops = []
    for m, ix in segs:
        if m in ("build", "lift") and ix and ix[0] > 0:
            # the build and the lift never fall back under the tempo already reached
            reached = max(bpm(sequence[i]) for i in range(ix[0]))
            res["climb_holds"][1] += 1
            res["climb_holds"][0] += min(bpm(sequence[i]) for i in ix) >= reached * (1 - CLIMB_SAG / 100)
        if m == "top":
            if lift:
                res["top_beats_lift"][1] += 1
                res["top_beats_lift"][0] += mean(ix) > mean(lift)
            if len(ix) >= 2:
                # a top builds into its strongest record: no falling off after the first
                hot = max(ix, key=lambda i: rank(sequence[i]))
                res["tops_build"][1] += 1
                res["tops_build"][0] += hot != ix[0] and rank(sequence[ix[-1]]) >= rank(sequence[ix[0]])
            prev_top = ix
            tops += ix
        elif m == "breath" and prev_top:
            res["breath_cooler"][1] += 1
            res["breath_cooler"][0] += mean(ix) < mean(prev_top)
        if m in ("top", "final"):
            for i in ix:
                res["no_half_time"][1] += 1
                res["no_half_time"][0] += not _half_time(sequence[i], bpm(sequence[i]))
    final = [ix for m, ix in segs if m == "final"]
    if final and len(final[-1]) >= 2:
        ix = final[-1]
        hot = max(ix, key=lambda i: rank(sequence[i]))
        half = len(ix) // 2
        rises = hot in ix[-2:] and mean(ix[half:]) >= mean(ix[:half])
        res["final_rises"] = [int(rises), 1]
    if final and tops:
        # the final is the hottest stretch: at least the tops' heat, and no tempo drop in it
        ix = final[-1]
        reached = max(bpm(sequence[i]) for i in range(ix[0])) if ix[0] else bpm(sequence[ix[0]])
        holds = all(bpm(sequence[i]) >= reached * (1 - CLIMB_SAG / 100) for i in ix)
        res["final_hot"] = [int(mean(ix) >= mean(tops) and holds), 1]
    last = next((p for p in reversed(event.get("phases") or []) if p.get("moment") == "final"), None)
    if final and last and style_of(last) in TEMPO_HEAT_STYLES:
        # a hardcore set keeps one anthem for the end: its hottest record plays in the final (or after it)
        placed = [i for _, ix in segs for i in ix]
        hottest = max(placed, key=lambda i: rank(sequence[i]))
        res["anthem_late"] = [int(hottest >= final[0][0]), 1]
    return res


CLIMB_SAG = 1.0             # % under the tempo reached a build, lift or final record may sit


def fault_count(res):
    """How many arc rules a set breaks (arc_faults)."""
    return sum(c - p for p, c in res.values())


_fault_count = fault_count


def arc_repair(event, sequence, tracks, bpm, clash, keep_first=False, spares=(), fits=None):
    """Swaps that make the built set keep the arc rules (arc_faults), on the places the
    records really play: a hot record out of a breath into a top, a calm one the other
    way, the final's hottest record to its end. A swap stays inside one tempo block
    (ARC_SPAN), never makes a tempo step bigger than BLOCK_STEP (or than it was) and
    adds a far key clash (`clash(a, b)`: rulebook.far_key_clash on the two records) only
    to clear an arc fault, at most ARC_CLASH_SLACK of them (choose_transition mixes a far
    clash as a cut on the one). When no swap helps, a record may be re-picked: `spares` are unused records
    of the request, `fits(t, i)` says whether one belongs at place i (its crate and
    tempo band); a spare takes the place when it keeps the same rules.
    With the sound experiment on (sound_model): the arc faults stay the hard rule (a swap or re-pick
    that clears one is always taken); a swap that only betters the soft heat placement is left when it
    costs the set more than SOUND_MARGIN of sound score; and among the swaps that pass, those equal on
    arc faults and key clashes are told apart by sound first, by the soft heat score second.
    Returns the new order, or None when nothing helps."""
    if not any(p.get("moment") for p in event.get("phases") or []):
        return None
    segs = _segments(event, tracks)
    where = {}
    for m, ix in segs:
        for i in ix:
            where[i] = m
    seq = list(sequence)
    lo = 1 if keep_first else 0
    # each record keeps its own play when it moves: the places' times follow the new order, so the
    # repair judges the set the rebuild will really play (not the old places' moments)
    n = min(len(seq), len(tracks))
    slot = [float(tracks[i + 1]["set_time"]) - float(tracks[i]["set_time"]) for i in range(n - 1)]
    # the last record rides out: moved up, it plays a usual length (the middle one)
    slot.append(sorted(slot)[len(slot) // 2] if slot else 0.0)
    own = {id(seq[i]): slot[i] for i in range(n)}
    t0 = float(tracks[0].get("set_time") or 0.0)

    def segs_of(q):
        times, clock = [], t0
        for k in range(n):
            times.append(clock)
            clock += own.get(id(q[k]), slot[k])
        return _segments(event, tracks[:n], times)

    def score(q):
        segs = segs_of(q)
        res = arc_faults(event, q, tracks, bpm, segs)
        soft = 0.0
        for m, ix in segs:
            w = {"top": 1.0, "final": 1.0, "breath": -1.0, "lift": -1.0}.get(m, 0.0)
            soft += w * sum(rank(q[i]) for i in ix) / len(ix)
            if m in ("final", "top"):         # calm to hot inside
                soft += 0.5 * sum(k * rank(q[i]) for k, i in enumerate(ix)) / max(1, len(ix) ** 2)
        clashes = sum(clash(a, b) for a, b in zip(q, q[1:]))
        return (_fault_count(res), clashes, -soft)

    best = score(seq)
    clash0 = best[1]
    model = sound_model(seq)
    sound0 = sound_total(seq, model)        # the margin is from the order that came in, not per swap
    # the order a candidate is preferred in: today's score, or with the model sound before the soft score
    prefer = (lambda sc, q: sc) if model is None else \
        (lambda sc, q: (sc[0], sc[1], -round(sound_total(q, model), 6), sc[2]))
    spares = sorted(spares, key=bpm)
    tempos = [bpm(t) for t in spares]
    for _ in range(ARC_SWAPS):
        found = None
        for i in range(lo, len(seq)):
            for j in range(i + 1, min(len(seq), i + ARC_REACH + 1)):
                if where.get(i) == where.get(j) and where.get(i) not in ("final", "top"):
                    continue
                if abs(_signed(bpm(seq[i]), bpm(seq[j]))) > ARC_SPAN:
                    continue
                q = list(seq)
                q[i], q[j] = q[j], q[i]
                a, b = max(0, i - 1), min(len(q), j + 2)
                old = max(abs(_signed(bpm(x), bpm(y))) for x, y in zip(seq[a:b], seq[a + 1:b]))
                new = max(abs(_signed(bpm(x), bpm(y))) for x, y in zip(q[a:b], q[a + 1:b]))
                if new > max(old, BLOCK_STEP):
                    continue
                sc = score(q)
                if sc >= best or (sc[1] > best[1] and sc[0] >= best[0]) or sc[1] > clash0 + ARC_CLASH_SLACK:
                    continue
                if model is not None and sc[0] >= best[0] and \
                        sound_total(q, model) < sound0 - SOUND_MARGIN:
                    continue        # no arc fault cleared: not worth this much of the set's sound
                if found is None or prefer(sc, q) < prefer(found[0], found[1]):
                    found = (sc, q)
        if not found and spares and fits:
            used = {t.get("_song") for t in seq}
            for i in range(lo, len(seq)):
                m = where.get(i)
                if m not in ("lift", "top", "breath", "final"):
                    continue
                a, b = max(0, i - 1), min(len(seq), i + 2)
                old = max((abs(_signed(bpm(x), bpm(y))) for x, y in zip(seq[a:b], seq[a + 1:b])), default=0.0)
                here = bpm(seq[i])
                lo_k = bisect.bisect_left(tempos, here * (1 - ARC_SPAN / 100))
                hi_k = bisect.bisect_right(tempos, here * (1 + ARC_SPAN / 100))
                for t in spares[lo_k:hi_k]:
                    if t.get("_song") in used:
                        continue
                    if m in ("top", "final") and _half_time(t, bpm(t)):
                        continue
                    q = list(seq)
                    q[i] = t
                    new = max((abs(_signed(bpm(x), bpm(y))) for x, y in zip(q[a:b], q[a + 1:b])), default=0.0)
                    if new > max(old, BLOCK_STEP) or not fits(t, i):
                        continue
                    sc = score(q)
                    if sc[0] >= best[0] or sc[1] > clash0 + ARC_CLASH_SLACK:
                        continue
                    if found is None or prefer(sc, q) < prefer(found[0], found[1]):
                        found = (sc, q)
        if not found:
            break
        best, seq = found
    return seq if [id(t) for t in seq] != [id(t) for t in sequence] else None


def half_time_in_peak(event, sequence, tracks, bpm):
    """Indices of half-time records the built set plays in a top or the final (a DJ leaves
    them out of the peak: they sound like a tempo drop), last first."""
    out = []
    for m, ix in _segments(event, tracks):
        if m in ("top", "final"):
            out += [i for i in ix if _half_time(sequence[i], bpm(sequence[i]))]
    return sorted(out, reverse=True)


SHORT_OK = 300              # a small crate may end this much (s) short rather than play half-time records in the peak


# ── a hot club peak built by construction (go loco / peak: techno, hard techno, hardcore) ──
# Repairing an order after the search does not converge on the arc rules, so a hot club
# request is built the way a DJ prepares one: a slot template first (lift, tops, one-record
# breaths, a final), each slot with a tempo that never falls under the tempo reached and a
# heat order, then records assigned to the slots; the transitions are planned on that fixed
# order afterwards (planner.plan).
HOT_STYLES = ("techno", "hard_techno", "hardcore")
SLOT_ENERGY = {"warm-up": 0.7, "lift": 0.8, "top": 1.0, "breath": 0.7, "final": 1.0}
# Each style's tempo where the set ends (low, high): a techno hour ends around 150, not in schranz;
# hard techno 155-160; hardcore 195-200. The crate stays below the high end (+1 %).
END_BAND = {"techno": (148.0, 152.0), "hard_techno": (158.0, 160.0), "hardcore": (195.0, 200.0)}
HARD_HEAT_STYLES = ("hard_techno", "hardcore")   # heat = half raw energy, half punch (kick, bass, drop)
GO_LOCO_FIRST = 0.6         # a go loco set opens at this heat percentile of its crate or hotter
ANTHEM_PCT = 0.65           # a record this hot by raw energy (crate percentile) is a crowd anthem: never a breath
OPEN_LOW = 0.3              # the opener sits in the crate's slowest this share (the climb is spread over the hour)
ANCHOR_AHEAD = 0.6          # ... and above it (the climb never runs ahead of the hour)
ANCHOR_RUN = 2.0            # % above the aim a top may still take its anchor before it runs ahead
ANCHOR_SPAN = 1.5           # % around a top's tempo aim its anchor (the hottest record there) may sit
SLOT_STEP = 3.5             # % a step between two records may climb ...
SLOT_STEP_MAX = 5.0         # ... and, where a sparse crate leaves no other way up, this much (a cut) ...
CLEAN_SLOT_STEP = 2.5       # ... in a clean set (v10): smaller steps, and no cut to cover a big one
CLEAN_SLOT_STEP_MAX = 3.5
STEP_MAX_STYLE = {"hardcore": 6.0}   # ... hardcore, whose crates jump 5 BPM at a time, this much
CLASH_COST = 12.0           # a far key clash between neighbours weighs like a cold top: avoided where any other fits
VARIETY = 0.15              # weight of the night's luck in a pick (heat counts 1.0): two nights differ
HOT_STRETCH_MAX = 1.8       # a thin hot crate's records play up to this much longer (2.5 minutes of a hardcore record)
SLOT_WINDOW = 1.0           # % a record that replaces another in a hot set may differ in tempo (planner._hot_holes)
CRATE_USE = 0.9             # a set plans at most this share of its crate (the rest: room for the rules)
FINAL_MATE_STEP = 6.0       # % below the last record its mate may sit (a cut into the anthem)
TOP_FILL_SLACK = 0.05       # a top's medium record sits at most this far under the lift's heat
TOP_FILL_MIN = 0.5          # a top's other records sit at this heat or above the lift's (when the crate has them)
MATE_CLASH = 0.25           # a far key clash into the last record (a cut) costs the mate this much heat
WARM_HEAT = 0.45            # a warm-up sits around this heat: calm, not dead
LIFT_HEAT = 0.55            # a warm set's lift sits around this heat ...
LIFT_HEAT_HOT = 0.68        # ... a go loco lift here: hot from the first record, the tops hotter still
ANCHOR_TRIES = 4            # anchors a top tries (its own first, then the hottest in reach)
BREATH_CLIMB = 0.08         # heat a breath may give up per % of tempo it climbs towards a far next top
BRIDGE_SLOTS = 6            # slots a climb that stopped short of the final may add to reach it
BREATH_DROP = 0.2           # a breath sits this much heat under the top before it ...
BREATH_DEPTH = 0.35         # ... never deeper (a hole empties the floor) ...
BREATH_DEPTH_STYLE = {"hardcore": 0.6}   # ... a hardcore crate's heat jumps (few records per tempo): deeper
BREATH_MIN_DROP = 0.05      # ... and at least this much cooler
TOP_RISE = 0.8              # % each top's anchor sits at least above the one before it (no stall)
GO_LOCO_FIRST_TOP = 300.0   # s: a go loco set's first top starts by then
PLAY_MAX_STYLE = {}   # s a record plays at most in a hot set of a style (none: a thin crate needs its plays to fill the hour)
MATE_LEVEL_HEAT = 0.7       # a mate at the last record's own tempo is taken first when this hot
MATE_MIN_HEAT = 0.6         # ... and any mate this hot before a colder one (the final caps the tops' heat)
BREATH_NEAR = 0.05          # heat a breath gives up per % it sits above the tempo reached (no skipping ahead)
FILL_POOL = 10              # the candidates a top's fillers are combined from
LAST_RAW = 0.6              # the last record has at least this measured energy (or the set's highest)


def hot_club(event):
    """A hot club request (it starts hot, its peak is techno, hard techno or hardcore)."""
    phases = event.get("phases") or []
    if not phases or not taste.starts_hot(event):
        return False
    peak = max(phases, key=lambda p: float(p.get("energy") or 0.0))
    return style_of(peak) in HOT_STYLES


def slot_template(n, warm_up, rng=None, lift=None):
    """[(slot, size)] for a set of about n records: [warm-up 1-2], lift 2-3, tops of 2-3 with
    a one-record breath between, a final of 2. At least two tops. With `rng` the tops' sizes
    vary (never the same size three tops in a row where the count allows), so the breaths do
    not come like a clock."""
    w = (2 if n >= 24 else 1) if warm_up else 0
    lift = lift or (3 if n >= 14 else 2)
    rest = max(5, n - w - lift - 2)
    k = max(2, int(round((rest + 1) / 4.0)))
    while k > 2 and rest - (k - 1) < 2 * k:
        k -= 1
    while rest - (k - 1) > 3 * k:
        k += 1
    total = max(2 * k, rest - (k - 1))
    if total >= 3 * k and k >= 3 and rest - k >= 2 * (k + 1):
        k += 1                                # all tops of three would come like a clock: one top more, some of two
        total = rest - (k - 1)
    threes = min(k, total - 2 * k)
    sizes = [2] * (k - threes) + [3] * threes
    if rng is not None:
        for _ in range(40):
            rng.shuffle(sizes)
            if not any(sizes[i] == sizes[i + 1] == sizes[i + 2] for i in range(len(sizes) - 2)):
                break
    else:
        sizes.sort()                          # the later tops get the third record first
    out = ([("warm-up", w)] if w else []) + [("lift", lift)]
    for i, size in enumerate(sizes):
        out.append(("top", size))
        if i < k - 1:
            out.append(("breath", 1))
    return out + [("final", 2)]


def crate_heat(crate, style):
    """{id(track): 0..1} each record's heat as a percentile of the whole crate (not of a tempo
    window): its raw energy, and for the hard styles half raw energy, half punch (_punch:
    kick, bass, hit density, drop)."""
    n = len(crate)
    if n < 2:
        return {id(t): 0.5 for t in crate}
    raw = sorted(crate, key=lambda t: float(t.get("energy01") or 0.0))
    er = {id(t): k / (n - 1) for k, t in enumerate(raw)}
    mix = er
    if style in HARD_HEAT_STYLES:
        punch = _punch(crate)
        mix = {id(t): 0.5 * er[id(t)] + 0.5 * float(punch.get(id(t), er[id(t)])) for t in crate}
    order = sorted(crate, key=lambda t: (mix[id(t)], er[id(t)]))
    return {id(t): k / (n - 1) for k, t in enumerate(order)}


def _tunes(t):
    """The keys one song goes by in a hot set: its song mark (mark_songs) and its core title."""
    core = core_title(t)
    return {("song", t.get("_song"))} | ({("title", core)} if len(core.replace(" ", "")) >= 4 else set())


CAP_WIDEN = (1.0, 1.35, 1.8, 2.4)   # RISE_MAX scales a hot set tries when the capped crate leaves the set short
SHORT_SET = 1.1                      # ... short: under this times the records the set needs at the longest plays


def build_peak(event, crate, bpm, keys, play, warm_up=True, start=None, clash=None, rng=None):
    """The whole hot club set by construction (see _build_peak). A clean set (v10): the tempo cap (RISE_MAX) first; a
    crate whose records inside the cap cannot fill the set (its rules then drop slots: tops must beat the lift and
    build to the final) climbs more (CAP_WIDEN) rather than end the hour early; the same luck each try.
    The default style has no cap: one build, as before."""
    if not rulebook.clean_set():
        return _build_peak(event, crate, bpm, keys, play, warm_up, start, clash, rng)[:5]
    state = rng.getstate() if rng is not None else None
    best = None
    for scale in CAP_WIDEN:
        if state is not None:
            rng.setstate(state)
        res = _build_peak(event, crate, bpm, keys, play, warm_up, start, clash, rng, scale)
        if best is None or len(res[0]) > len(best[0]):
            best = res
        if not (res[5] and res[6]):
            break
    return best[:5]


def _build_peak(event, crate, bpm, keys, play, warm_up=True, start=None, clash=None, rng=None, scale=1.0):
    """The whole hot club set by construction, anchors first. `crate`: the records it may play
    (unique songs, the request's playlists); `bpm`: planner.work_bpm; `keys(a, b)`: harmonic
    score; `play(phase)`: planner.play_target; `start`: a record already playing (it opens the
    set); `clash(a, b)`: a far key clash, kept out of every link it can; `rng`: the night's luck.

    1. Heat is a percentile of the whole crate (crate_heat). The crate stays inside the style's
       tempo band (END_BAND). 2. The last record is the hottest record of the end band (measured
       energy LAST_RAW or more first), its mate the hottest beside it. 3. One anchor per top: the
       hottest record around that top's tempo aim, the aims spread from the opener to the final.
    4. The rest fills around them by tempo fit, heat and key: a go loco set opens at GO_LOCO_FIRST
       or hotter and lifts straight up, a warm set has a calm warm-up first; each top climbs calm
       to hot to its anchor; each breath is the calmest record at the tempo reached (never an anthem).
    With the sound experiment on (sound_model) a pick that already keeps the slot's rules gets a
    bounded bonus for how it sounds after the records before it (sound_bonus): the warm-up and lift
    runs, a top's fillers under its anchor, and the breath. The last record, its mate and the tops'
    anchors are picked as before.
    Returns (records, slots, phases, notes, heat, short, bound): the order, each record's slot, the event phases
    cut to the slots, a note when the crate made the set shorter, heat(track) -> 0..1, whether the set came
    out short and whether the tempo cap cut records off the crate (build_peak widens it then)."""
    clean = rulebook.clean_set()        # the tempo cap, the smaller steps and the warm mate are the clean style's
    slot_step = CLEAN_SLOT_STEP if clean else SLOT_STEP
    peak = max(event["phases"], key=lambda p: float(p.get("energy") or 0.0))
    style = style_of(peak)
    step_max = STEP_MAX_STYLE.get(style, CLEAN_SLOT_STEP_MAX if clean else SLOT_STEP_MAX)
    depth = breath_depth(event)
    minutes = float(event.get("minutes") or 60)
    per = per0 = max(45.0, play(dict(peak, energy=0.9)) * 0.92)
    stretch_max = min(HOT_STRETCH_MAX, PLAY_MAX_STYLE.get(style, 1e9) / per0)
    n = max(10, int(round(minutes * 60 / per)))
    half = lambda t: _half_time(t, bpm(t))
    clashes = lambda a, b: bool(clash and clash(a, b))
    pool = [t for t in crate if t is not start and not half(t)]
    lo_end, hi_end = END_BAND.get(style, (None, None))
    bound = False
    if not clean:
        if hi_end:
            inside = [t for t in pool if bpm(t) <= hi_end * 1.01]
            pool = inside if len(inside) >= 12 else pool
    else:
        # v10: the hour climbs RISE_MAX from where it opens; END_BAND stays a ceiling, no longer the aim. Heat is
        # ranked inside the capped crate (below: crate_heat), so the final is its hottest record and the tops climb to it
        whole = sorted(bpm(t) for t in pool) or [bpm(start) if start else 140.0]
        t_open = bpm(start) if start else _quantile(whole, 0.05 if warm_up else OPEN_LOW / 2)
        t_cap = rise_cap(style, t_open, minutes, scale)
        hi_end = min(hi_end, t_cap) if hi_end else t_cap
        if lo_end and lo_end > t_cap * (1 - FINAL_SPAN / 100):
            lo_end = t_cap * (1 - FINAL_SPAN / 100)
        inside = [t for t in pool if bpm(t) <= hi_end * 1.01]
        # a small crate (the 37 hardcore records, 150-200 bpm) cannot fill the hour inside the cap: it is played
        # through in tempo order, the cap moving up to the slowest records that make the hour (as a thin shaped set)
        need = int(math.ceil(minutes * 60 / (per0 * stretch_max) / CRATE_USE)) + (0 if start else 1)
        if len(inside) < need:
            by_tempo = sorted(pool, key=bpm)
            inside = by_tempo[:min(len(by_tempo), max(need, len(inside)))]
            if inside:
                hi_end = max(hi_end, bpm(inside[-1]))
        pool = inside if len(inside) >= 12 else pool
        bound = bool(whole) and whole[-1] > hi_end * 1.01          # the cap left records above it unused
    every = pool + ([start] if start else [])
    H = crate_heat(every, style)
    heat = lambda t: H.get(id(t), rank(t))
    raws = sorted(float(t.get("energy01") or 0.0) for t in every)
    anthem_raw = _quantile(raws, ANTHEM_PCT) if raws else 1.0
    raw = lambda t: float(t.get("energy01") or 0.0)
    luck = {id(t): (rng.random() if rng else 0.5) for t in every}
    lucky = lambda t: VARIETY * luck.get(id(t), 0.5)
    have = int(len(pool) * CRATE_USE) + (1 if start else 0)
    stretch, asked = 1.0, n
    if have < n:
        stretch = max(1.0, min(stretch_max, n / max(1, have)))
        per *= stretch
        n = max(10, min(have, int(round(minutes * 60 / per))))
    # go loco: a lift of one or two records, so the first top lands by minute 3-5 (GO_LOCO_FIRST_TOP)
    lift_n = None if warm_up else (2 if 2 * per <= 0.75 * GO_LOCO_FIRST_TOP else 1)   # plays run long: a margin
    template = slot_template(n - (1 if start else 0), warm_up, rng, lift_n)
    tempos = sorted(bpm(t) for t in pool) or [bpm(start) if start else 140.0]
    used = set()
    take = lambda ts: used.update(*(_tunes(t) for t in ts)) if ts else None
    free = lambda t: not (_tunes(t) & used)
    if start:
        take([start])
    # a stall: more records in a row on one tempo (STALL_SPAN) than STALL_MAX holds at this play length
    stall_n = max(2, int(STALL_MAX // max(1.0, per)))
    stalls = lambda run: _stall_count([bpm(t) for t in order + run]) > stall_n

    # 2. the final: the end band's hottest record last, its hottest neighbour before it
    if clean:
        end_lo = lo_end if lo_end else min(_quantile(tempos, 0.8), hi_end * (1 - FINAL_SPAN / 100))
        under = sorted((t for t in pool if free(t) and bpm(t) <= hi_end * 1.01), key=bpm)
        band = [t for t in under if end_lo * 0.99 <= bpm(t)] or under[-max(2, len(under) // 5):] or [t for t in pool if free(t)]
    else:
        end_lo = lo_end if lo_end else _quantile(tempos, 0.8)
        band = [t for t in pool if end_lo * 0.99 <= bpm(t) and free(t)] or \
            [t for t in pool if bpm(t) >= _quantile(tempos, 0.8) and free(t)] or [t for t in pool if free(t)]
    final = []
    if band:
        # the band's upper half first: a final low in the band leaves the tops no room to climb
        mid = (lo_end + hi_end) / 2 if lo_end else end_lo
        top_end = hi_end * 0.99 if hi_end else end_lo
        last = max(band, key=lambda t: (raw(t) >= LAST_RAW, heat(t) >= MATE_LEVEL_HEAT, bpm(t) >= top_end,
                                        bpm(t) >= mid * 0.995, heat(t) + lucky(t) * 0.5))
        near = [t for t in pool if t is not last and free(t) and not (_tunes(t) & _tunes(last))
                and bpm(last) / (1 + FINAL_MATE_STEP / 100) <= bpm(t) <= bpm(last) * (1 + CLIMB_SAG / 100)
                and heat(t) <= heat(last)]
        level = [t for t in near if bpm(t) >= bpm(last) * (1 - CLIMB_SAG / 100) and heat(t) >= MATE_LEVEL_HEAT]
        warm = [t for t in near if heat(t) >= MATE_MIN_HEAT] if clean else []
        # a mate at the last record's tempo keeps the climb going to the very end; in a clean set a cold mate never
        # (the final's heat caps every top: a 0.3 mate left no top that could beat a hot lift, and the set fell to 5 records)
        near = level or warm or near
        # the hottest beside it, a close tempo counting a little (a cut covers a step of a few %)
        mate = max(near, key=lambda t: heat(t) + lucky(t) - 0.04 * abs(_signed(bpm(last), bpm(t)))
                   - MATE_CLASH * clashes(t, last)) if near else None
        final = ([mate] if mate else []) + [last]
        take(final)
    final_heat = sum(map(heat, final)) / len(final) if final else 1.0
    t_final = min(map(bpm, final)) if final else tempos[-1]

    # the opener: hot for go loco, calm for a warm set; low in the crate's tempos either way
    slow = [t for t in pool if free(t) and bpm(t) <= _quantile(tempos, OPEN_LOW)] or [t for t in pool if free(t)]
    if start:
        t0 = bpm(start)
    elif warm_up:
        t0 = _quantile(tempos, 0.05)
    else:
        hot_open = [t for t in slow if heat(t) >= GO_LOCO_FIRST] or sorted(slow, key=heat)[-3:]
        t0 = _quantile(sorted(bpm(t) for t in hot_open), 0.25) if hot_open else tempos[0]

    # 3. anchors: one per top, the hottest record around its tempo aim (aims spread over the climb)
    tops = [i for i, (m, _) in enumerate(template) if m == "top"]
    anchors, floor_t = {}, t0
    for j, i in enumerate(tops):
        aim = t0 * (t_final / t0) ** ((j + 1) / (len(tops) + 1)) if t0 and t_final > t0 else t0
        rise = floor_t * (1 + TOP_RISE / 100) if anchors else floor_t * (1 - CLIMB_SAG / 100)
        cands = [t for t in pool if free(t) and t not in anchors.values()
                 and max(rise, aim * (1 - ANCHOR_SPAN / 100)) <= bpm(t)
                 <= min(t_final * (1 + CLIMB_SAG / 100), max(rise, aim) * (1 + ANCHOR_SPAN / 100))]
        if not cands:
            cands = [t for t in pool if free(t) and t not in anchors.values()
                     and floor_t * (1 - CLIMB_SAG / 100) <= bpm(t) <= t_final * (1 + CLIMB_SAG / 100)]
        if not cands:
            continue
        a = max(cands, key=lambda t: heat(t) + lucky(t))
        anchors[i] = a
        floor_t = max(floor_t, bpm(a))
    taken_anchor = set().union(*(_tunes(a) for a in anchors.values())) if anchors else set()
    free_fill = lambda t: free(t) and not (_tunes(t) & taken_anchor) and t not in final

    order, slots, notes = ([start] if start else []), (["lift"] if start else []), []
    reached = bpm(start) if start else None
    lift_heat, top_heats, last_top, dropped, skip = None, [], None, 0, None
    top_avgs, last_top_t = [], None
    link = lambda a, b: (keys(a, b) - CLASH_COST * clashes(a, b)) if a is not None and b is not None else 0.0

    def climbs(seq, base):
        run = base or 0.0
        for t in seq:
            if run and bpm(t) < run * (1 - CLIMB_SAG / 100) - 1e-9:
                return False
            if order and run and bpm(t) > run * (1 + step_max / 100):
                return False
            run = max(run, bpm(t))
        return True

    i, bridges = -1, 0
    while i + 1 < len(template):
        i += 1
        moment, size = template[i]
        if moment == "final":
            if final and reached and bridges < BRIDGE_SLOTS and min(map(bpm, final)) > reached * (1 + step_max / 100):
                # the climb stopped short of the final: more tops (and breaths) carry it up first
                add = [("top", 2)] if slots and slots[-1] == "breath" else [("breath", 1), ("top", 2)]
                template[i:i] = add
                bridges += len(add)
                skip = None
                i -= 1
                continue
            break
        if moment == skip:
            skip = None
            dropped += 1
            continue
        prev = order[-1] if order else None
        nxt = next((anchors[x] for x in tops if x > i and x in anchors), final[0] if final else None)
        ceil = bpm(nxt) * (1 + CLIMB_SAG / 100) if nxt else t_final
        base = reached or t0
        got = None
        if moment in ("warm-up", "lift"):
            lo_h, hi_h = (0.25, 0.6) if moment == "warm-up" else ((GO_LOCO_FIRST, 0.85) if not warm_up else (0.35, 0.75))
            hi_t = base * (1 + (slot_step if moment == "warm-up" else 2 * slot_step) / 100)
            ceil = max(ceil, base * (1 + slot_step / 100))
            for widen, reach in ((0.0, 1.0), (0.1, 1.0), (0.1, 1.03), (0.25, 1.03), (0.25, 1.06), (1.0, 1.06)):
                cands = [t for t in pool if free_fill(t) and base * (1 - CLIMB_SAG / 100) <= bpm(t) <= min(ceil * reach, hi_t * reach)]
                fit = [t for t in cands if lo_h - widen <= heat(t) <= hi_h + widen]
                if len(fit) >= size:
                    break
            fit.sort(key=lambda t: (bpm(t), heat(t)))
            best = None
            # calm to hot and up in tempo: the size records of the best run of neighbours by tempo
            for k, a in [(k, a) for k in sorted({size, 1}, reverse=True) for a in range(0, max(0, len(fit) - k + 1))]:
                if best is not None and k < size and best[2] == size:
                    break                                   # a smaller slot only when the full one fits nowhere
                run = sorted(fit[a:a + k], key=heat)
                if not climbs(run, reached):
                    continue
                if not warm_up and moment == "lift" and not order and heat(run[0]) < GO_LOCO_FIRST - 1e-9:
                    continue
                aim_h = WARM_HEAT if moment == "warm-up" else (LIFT_HEAT_HOT if not warm_up else LIFT_HEAT)
                score = -abs(sum(map(heat, run)) / len(run) - aim_h) + 0.3 * (
                    link(prev, run[0]) + sum(link(x, y) for x, y in zip(run, run[1:]))) + sum(map(lucky, run))
                score += sound_bonus(order, run)
                if moment == "lift" and not warm_up:
                    score -= 0.5 * abs(bpm(run[0]) - t0) / max(1.0, t0) * 100 / slot_step
                if best is None or (len(run), score) > (best[2], best[0]):
                    best = (score, run, len(run))
            got = best[1] if best else None
        elif moment == "top":
            base_t = reached or t0
            # the top's tempo aim from where the climb is: the rest of the way to the final shared by the tops left,
            # so the climb is spread over the hour (no early ceiling, no stall: each top about TOP_RISE % up)
            left = sum(1 for m, _ in template[i:] if m == "top")
            aim = base_t * (t_final / base_t) ** (1.0 / (left + 1)) if t_final > base_t else base_t
            aim = max(aim, (last_top_t or 0.0) * (1 + TOP_RISE / 100))
            rising = lambda t: bpm(t) >= (last_top_t or 0.0) * (1 + TOP_RISE / 100) - 1e-9
            room = max(aim, t_final / (1 + TOP_RISE / 100) ** left)     # the tops after this one still climb
            near_aim = lambda t: max(aim * (1 - ANCHOR_SPAN / 100), (last_top_t or 0.0) * (1 + TOP_RISE / 100) - 1e-9) \
                <= bpm(t) <= min(aim * (1 + ANCHOR_AHEAD / 100), room)
            reach = lambda t: base_t * (1 - CLIMB_SAG / 100) <= bpm(t) <= min(ceil if ceil > base_t else t_final,
                                                                               base_t * (1 + step_max / 100))
            # the hottest record around the aim (a reserved anchor or any free one), then the hottest in reach
            hot = [t for t in pool if free(t) and t not in final and heat(t) > (lift_heat or 0.0) and reach(t)]
            tries = sorted((t for t in hot if near_aim(t)), key=lambda t: heat(t) + lucky(t), reverse=True)[:ANCHOR_TRIES]
            rest = [t for t in hot if t not in tries]
            ahead = [t for t in rest if rising(t) and bpm(t) <= aim * (1 + ANCHOR_RUN / 100)] or \
                [t for t in rest if rising(t)] or rest      # running ahead of the hour only when nothing nearer climbs
            tries += sorted(ahead, key=lambda t: (rising(t), heat(t) + lucky(t)), reverse=True)[:ANCHOR_TRIES]
            first = tries[0] if tries else None
            later = any(m == "top" for m, _ in template[i + 1:])
            needs_breath = i + 1 < len(template) and template[i + 1][0] == "breath"
            strong = (sum(top_avgs) / len(top_avgs)) if (top_avgs and not later) else None   # the last top: no sag
            pick = None
            for strong, bspan in [(x, b) for b in (slot_step, step_max) for x in ([strong, None] if strong is not None else [None])]:
                # a top whose breath sits near its tempo first (a breath far up skips the crate's records between)
                if pick:
                    break
                for a in tries:
                    lo_t = (reached or t0) * (1 - CLIMB_SAG / 100)
                    every_c = [t for t in pool if free_fill(t) and t is not a and lo_t <= bpm(t) <= bpm(a) * (1 + CLIMB_SAG / 100)
                               and heat(t) < heat(a) and heat(t) > (lift_heat or 0.0) - TOP_FILL_SLACK]   # a medium record beats the lift
                    every_c.sort(key=lambda t: heat(t) + lucky(t), reverse=True)
                    warm_c = [t for t in every_c if heat(t) >= max(TOP_FILL_MIN, lift_heat or 0.0)]
                    best = None
                    for k, cands in [(k, c[:FILL_POOL]) for k in sorted({size, max(2, size - 1)}, reverse=True) + [1]
                                     for c in (warm_c, every_c)]:      # a thin crate: smaller tops, at worst the anchor alone
                        for capped in (True,):
                            for combo in _combos(cands, k - 1):
                                run = sorted(combo, key=heat) + [a]
                                if not climbs(run, reached):
                                    continue
                                h = sum(map(heat, run)) / len(run)
                                if lift_heat is not None and h <= lift_heat:
                                    continue
                                if not order and not warm_up and heat(run[0]) < GO_LOCO_FIRST:
                                    continue
                                if capped and (sum(top_heats) + sum(map(heat, run))) / (len(top_heats) + len(run)) > final_heat:
                                    continue
                                if strong is not None and h < strong - 1e-9:
                                    continue
                                if needs_breath and not any(
                                        t not in run and free_fill(t) and h - depth <= heat(t) < h - BREATH_MIN_DROP
                                        and max(map(bpm, run)) * (1 - CLIMB_SAG / 100) <= bpm(t)
                                        <= max(map(bpm, run)) * (1 + bspan / 100) for t in pool):
                                    continue                # the breath after this top must exist (no hole, no skip)
                                score = h + 0.3 * (link(prev, run[0]) + sum(link(x, y) for x, y in zip(run, run[1:]))) \
                                    + sum(map(lucky, run)) / len(run) + sound_bonus(order, run)
                                moves = not stalls(run + ([] if later else final))     # no 15 min on one tempo
                                if best is None or (moves, score) > (best[2], best[0]):
                                    best = (score, run, moves)
                            if best:
                                break
                        if best:
                            break
                    if best:
                        rank_k = (min(len(best[1]), 2), best[2], rising(a), near_aim(a), len(best[1]), best[0])
                        if pick is None or rank_k > pick[2]:
                            pick = (best[0], best[1], rank_k)
            got = pick[1] if pick else None
        elif moment == "breath":
            top_h = sum(map(heat, last_top)) / len(last_top) if last_top else 1.0
            lo_t = (reached or t0) * (1 - CLIMB_SAG / 100)
            far = nxt is not None and bpm(nxt) > (reached or t0) * (1 + 0.8 * step_max / 100)
            spans = ((slot_step,) if far else (CLIMB_SAG, slot_step / 3))      # a breath holds the tempo reached
            for span, anthem_ok in [(x, False) for x in spans] + [(step_max, False), (step_max, True)]:
                top_t = (reached or t0) * (1 + span / 100)
                cands = [t for t in pool if free_fill(t) and lo_t <= bpm(t)
                         <= (top_t if span >= step_max else min(max(ceil, (reached or t0) * 1.01), top_t))
                         and top_h - depth <= heat(t) < top_h - BREATH_MIN_DROP and (anthem_ok or raw(t) < anthem_raw)]
                if cands:
                    break
            if cands:
                # a far next top: the breath also carries the tempo towards it (a sparse crate climbs on its breaths)
                bridge = [t for t in cands if far and bpm(nxt) <= bpm(t) * (1 + step_max / 100)] or \
                    [t for t in cands if far and bpm(t) >= max(map(bpm, cands)) * (1 - CLIMB_SAG / 100)]
                gain = lambda t: BREATH_CLIMB * max(0.0, _signed(reached or t0, bpm(t))) if far else 0.0
                got = [max(bridge or cands, key=lambda t: -abs(heat(t) - (top_h - BREATH_DROP)) + 0.3 * link(prev, t)
                           + 0.3 * link(t, nxt) + lucky(t) + gain(t) + sound_bonus(order, [t])
                           - (0.0 if far else BREATH_NEAR * max(0.0, _signed(reached or t0, bpm(t))))
                           - (1.0 if stalls([t] + ([] if nxt is not None else final)) else 0.0))]
        if not got:
            dropped += 1                     # the crate holds nothing that keeps the rules here: the slot goes
            skip = {"top": "breath", "breath": "top"}.get(moment)
            continue
        skip = None
        order += got
        slots += [moment] * len(got)
        take(got)
        reached = max([reached or 0.0] + [bpm(t) for t in got])
        if moment == "lift":
            lift_heat = sum(map(heat, got)) / len(got)
        if moment == "top":
            last_top = got
            top_heats += [heat(t) for t in got]
            top_avgs.append(sum(map(heat, got)) / len(got))
            last_top_t = max(map(bpm, got))
    if final:
        if reached and min(map(bpm, final)) < reached * (1 - CLIMB_SAG / 100):
            final = [t for t in final if bpm(t) >= reached * (1 - CLIMB_SAG / 100)]
        order += final
        slots += ["final"] * len(final)
    planned = sum(size for _, size in template) + (1 if start else 0)
    if dropped or len(order) < planned - 1 or have < asked:
        notes.append(f"a small crate: {len(order)} records keep the set's rules (a set of {max(planned, asked)} was planned), "
                     "so the set is shorter rather than repeat a record, drop the tempo or break its shape")
    if order and len(order) * per < minutes * 60:
        stretch = max(stretch, min(max(1.0, stretch_max), minutes * 60 / (len(order) * per0)))   # what the rules left plays longer
        per = per0 * stretch
    # the event phases follow the slots, so the plan's play lengths and moves read the moment
    phases, run = [], None
    for t, m in zip(order, slots):
        if run is None or run["moment"] != m:
            run = dict(peak, name="peak" if m not in ("warm-up",) else "warm-up", moment=m,
                       energy=SLOT_ENERGY[m], minutes=0.0,
                       play_scale=round(float(peak.get("play_scale") or 1.0) * stretch, 3))
            phases.append(run)
        run["minutes"] = round(run["minutes"] + per / 60.0, 2)
        run.setdefault("_tempos", []).append(bpm(t))
    for p in phases:
        tempos_p = p.pop("_tempos")
        p["bpm"] = [int(min(tempos_p) * 0.97), int(max(tempos_p) * 1.03) + 1]
        p["bpm_aim"] = round(sum(tempos_p) / len(tempos_p), 1)
    total = sum(p["minutes"] for p in phases)
    if phases and total < minutes:
        phases[-1]["minutes"] = round(phases[-1]["minutes"] + minutes - total, 2)
    # short: fewer records than the set needs even with every play stretched to the most (a small-crate note alone
    # is not: a dropped slot in a full hour must not widen the cap)
    short = len(order) < SHORT_SET * minutes * 60 / (per0 * max(1.0, stretch_max))
    return order, slots, phases, notes, heat, short, bound


def breath_depth(event):
    """How far under its top a breath may sit in this hot request (BREATH_DEPTH, by style)."""
    peak = max(event["phases"], key=lambda p: float(p.get("energy") or 0.0)) if event.get("phases") else {}
    return BREATH_DEPTH_STYLE.get(style_of(peak), BREATH_DEPTH)


def _combos(items, k):
    """Every k-subset of items (k = 0..2 in practice), in order."""
    if k <= 0:
        yield []
        return
    for a in range(len(items)):
        for rest in _combos(items[a + 1:], k - 1):
            yield [items[a]] + rest


def slot_faults(records, slots, bpm, heat=None, depth=BREATH_DEPTH):
    """The hot club rules on a built set, from each record's slot: tops of 3 records at most,
    breaths of one, every top above the lift, each breath cooler than its top, calm to hot inside
    every top, no tempo drop over CLIMB_SAG after the set opens, the final's last record its
    hottest and the final at least the tops' heat, the last record's measured energy LAST_RAW or
    the set's highest. `heat(record)`: build_peak's crate heat (default: rank). Returns rule ->
    [passed, checked]."""
    heat_of = heat or rank
    runs = []
    for i, m in enumerate(slots):
        if runs and runs[-1][0] == m:                 # two breaths in a row are one breath of two records
            runs[-1][1].append(i)
        else:
            runs.append((m, [i]))
    avg = lambda ix: sum(heat_of(records[i]) for i in ix) / len(ix)
    res = {k: [0, 0] for k in ("top_size", "breath_one", "top_beats_lift", "breath_cooler", "breath_depth", "tops_build",
                               "no_tempo_drop", "final_hot_last", "last_energy")}
    lift = next((ix for m, ix in runs if m == "lift"), None)
    prev = None
    tops = []
    for m, ix in runs:
        if m == "top":
            res["top_size"][1] += 1
            res["top_size"][0] += len(ix) <= 3
            res["tops_build"][1] += 1
            res["tops_build"][0] += all(heat_of(records[a]) <= heat_of(records[b]) for a, b in zip(ix, ix[1:]))
            if lift:
                res["top_beats_lift"][1] += 1
                res["top_beats_lift"][0] += avg(ix) > avg(lift)
            prev, tops = ix, tops + ix
        if m == "breath":
            res["breath_one"][1] += 1
            res["breath_one"][0] += len(ix) == 1
            if prev:
                res["breath_cooler"][1] += 1
                res["breath_cooler"][0] += avg(ix) < avg(prev)
                res["breath_depth"][1] += 1
                res["breath_depth"][0] += avg(ix) >= avg(prev) - depth - 1e-9
    reached = None
    for i, t in enumerate(records):
        b = bpm(t)
        if reached is not None:
            res["no_tempo_drop"][1] += 1
            res["no_tempo_drop"][0] += b >= reached * (1 - CLIMB_SAG / 100) - 1e-9
        reached = max(reached or 0.0, b)
    final = [ix for m, ix in runs if m == "final"]
    if final:
        ix = final[-1]
        res["final_hot_last"] = [int(heat_of(records[ix[-1]]) >= max(heat_of(records[i]) for i in ix) - 1e-9
                                     and (not tops or avg(ix) >= avg(tops) - 1e-9)), 1]
    if records:
        raw = [float(t.get("energy01") or 0.0) for t in records]
        res["last_energy"] = [int(raw[-1] >= LAST_RAW or raw[-1] >= max(raw) - 1e-9), 1]
    return res


STALL_SPAN = 0.6            # % a tempo may wander and still count as the same tempo (a stall)
STALL_MAX = 900.0           # s: a hot set never holds one tempo longer (each top steps up)


def _stall_count(tempos):
    """The most records in a row within STALL_SPAN % of where their run began."""
    best = 0
    for i in range(len(tempos)):
        j = i
        while j + 1 < len(tempos) and abs(_signed(tempos[i], tempos[j + 1])) <= STALL_SPAN:
            j += 1
        best = max(best, j - i + 1)
    return best


def tempo_stall(times, tempos, end=None):
    """The longest time (s) a set stays on one tempo (within STALL_SPAN % of where the run began).
    `times`: each record's start; `end`: when the last one ends."""
    best = 0.0
    for i in range(len(tempos)):
        j = i
        while j + 1 < len(tempos) and abs(_signed(tempos[i], tempos[j + 1])) <= STALL_SPAN:
            j += 1
        stop = times[j + 1] if j + 1 < len(times) else (end if end is not None else times[j])
        best = max(best, stop - times[i])
    return best
