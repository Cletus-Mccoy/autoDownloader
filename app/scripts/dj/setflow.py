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

from . import occasions, taste

# ── one song plays once ──────────────────────────────────────────────────
_BRACKETS = re.compile(r"[\(\[\{].*?[\)\]\}]")
_FEAT = re.compile(r"\b(?:feat|ft|featuring)\b\.?.*")
_VERSION = re.compile(r"\b(?:original|extended|radio|club|vip|album|instrumental|dub)\s+(?:mix|edit|version)\b")
_JUNK = re.compile(r"\b(?:official (?:video|audio|music video|lyric video)|lyric video|free download|remastered)\b")
_SPLIT = re.compile(r"[,&;/]|\bx\b|\band\b|\bvs\b\.?")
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
    if len(parts) > 1:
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
        moment = p.get("moment")
        if moment in ("top", "final") and last is not None:
            p["bpm_aim"] = round(min(cap, max(float(p["bpm_aim"]), last * (1 + TOP_STEP / 100))), 1)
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
                if links(new) >= links(block) - BLOCK_KEY_SLACK and step(new) <= max(step(block), BLOCK_STEP):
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
                if found is None or sc < found[0]:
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
                    if found is None or sc < found[0]:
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
SLOT_WINDOW = 1.0           # % a slot's records span in tempo (calm to hot inside never drops more)
SLOT_STEP = 3.5             # % the tempo may step up into a slot ...
SLOT_STEP_MAX = 5.0         # ... and, where a sparse crate (hardcore) leaves no other way up, this much (a cut)
TOP_STEP_UP = 1.4           # % each top aims above the top before it
FINAL_SHARE_FAST = 0.8      # the final's records come from the crate's fastest fifth ...
CLASH_COST = 12.0            # a far key clash between neighbours weighs like a cold top: avoided where any other fits
VARIETY = 0.4               # weight of the night's luck in a slot's pick (the heat counts 2.0)
HOT_STRETCH_MAX = 1.5       # a thin hot crate's records play up to this much longer (two minutes of a hardcore record)
CRATE_USE = 0.9             # a set plans at most this share of its crate (the rest: room for the rules)
# a slot's search, step by step wider: (the tempo ceiling x, the slot's tempo span %, the floor: the
# tempo reached (True) instead of the slot's aim). A sparse crate (hardcore) needs the wider ones.
SLOT_TRIES = ((1.0, 1.0, False, SLOT_STEP), (1.02, 1.0, False, SLOT_STEP), (1.04, 1.0, False, SLOT_STEP),
              (1.04, 2.0, False, SLOT_STEP), (1.04, 3.0, False, SLOT_STEP), (1.04, 2.0, True, SLOT_STEP),
              (1.04, 3.0, True, SLOT_STEP), (1.06, 3.0, True, SLOT_STEP_MAX))
BREATH_SPAN = 3.0           # % above the tempo reached a breath may sit (the widest SLOT_TRIES span)
FINAL_JUMP = 4.5            # % the final may jump above the climb's tempo before a closer pair is looked for
LAST_RAW = 0.6              # ... and the last record has at least this measured energy (or is the anthem)
LENGTH_TRIES = 2


def hot_club(event):
    """A hot club request (it starts hot, its peak is techno, hard techno or hardcore)."""
    phases = event.get("phases") or []
    if not phases or not taste.starts_hot(event):
        return False
    peak = max(phases, key=lambda p: float(p.get("energy") or 0.0))
    return style_of(peak) in HOT_STYLES


def slot_template(n, warm_up):
    """[(slot, size)] for a set of about n records: [warm-up 1-2], lift 2-3, tops of 2-3 with
    a one-record breath between, a final of 2. At least two tops."""
    w = (2 if n >= 24 else 1) if warm_up else 0
    lift = 3 if n >= 14 else 2
    rest = max(5, n - w - lift - 2)
    k = max(2, int(round((rest + 1) / 4.0)))
    while k > 2 and rest - (k - 1) < 2 * k:
        k -= 1
    while rest - (k - 1) > 3 * k:
        k += 1
    total = max(2 * k, rest - (k - 1))
    sizes = [2] * k
    for i in range(total - 2 * k):
        sizes[-1 - (i % k)] += 1             # the later tops get the third record first
    out = ([("warm-up", w)] if w else []) + [("lift", lift)]
    for i, size in enumerate(sizes):
        out.append(("top", size))
        if i < k - 1:
            out.append(("breath", 1))
    return out + [("final", 2)]


def _reach(tempos, t0):
    """The highest tempo a climb from t0 reaches in steps of at most SLOT_STEP % through the
    crate's tempos (sorted)."""
    top = t0
    for x in tempos:
        if x <= top * (1 + SLOT_STEP / 100):
            top = max(top, x)
    return top


def _window_pick(cands, size, bpm, key, lo, hi, span=SLOT_WINDOW):
    """The best `size` records of cands whose tempos sit in [lo, hi] and inside one window of
    `span` %: (score, records) of the best window, or None. `key(records)`: their score."""
    inside = sorted((t for t in cands if lo <= bpm(t) <= hi), key=bpm)
    best = None
    for a in range(len(inside)):
        top = bpm(inside[a]) * (1 + span / 100)
        window = [t for t in inside[a:] if bpm(t) <= top]
        if len(window) < size:
            continue
        got = key(window, size)
        if got and (best is None or got[0] > best[0]):
            best = got
    return best


def build_peak(event, crate, bpm, keys, play, warm_up=True, start=None, clash=None, rng=None):
    """The whole hot club set by construction. `crate`: the records it may play (unique
    songs, the request's playlists); `bpm`: planner.work_bpm; `keys(a, b)`: harmonic score;
    `play(phase)`: planner.play_target; `start`: a record already playing (it opens the set);
    `clash(a, b)`: a far key clash (rulebook.far_key_clash), kept out of every link it can;
    `rng`: the plan's random source: two nights never play the same set (the rules hold either way).
    Returns (records, slots, phases, notes): the order, each record's slot, the event phases
    cut to the slots, and a note when the crate made the set shorter or its slots smaller."""
    peak = max(event["phases"], key=lambda p: float(p.get("energy") or 0.0))
    minutes = float(event.get("minutes") or 60)
    per = per0 = max(45.0, play(dict(peak, energy=0.9)) * 0.92)
    n = max(10, int(round(minutes * 60 / per)))
    pool = [t for t in crate if t is not start]
    have = int(len(pool) * CRATE_USE) + (1 if start else 0)
    stretch, asked = 1.0, n
    if have < n:
        # a thin crate: its records play longer (up to HOT_STRETCH_MAX), and the set is cut to what it holds
        stretch = min(HOT_STRETCH_MAX, n / max(1, have))
        per *= stretch
        n = max(10, min(have, int(round(minutes * 60 / per))))
    template = slot_template(n - (1 if start else 0), warm_up)
    half = lambda t: _half_time(t, bpm(t))
    clashes = lambda a, b: bool(clash and clash(a, b))
    luck = {id(t): (rng.random() if rng else 0.5) for t in pool}
    tempos = sorted(bpm(t) for t in pool) or [bpm(start) if start else 140.0]
    # the final first: the crate's fastest records, the anthem (the highest measured energy) last
    ceiling = _reach(tempos, bpm(start) if start else _quantile(tempos, 0.05 if warm_up else 0.15))
    reachable = [x for x in tempos if x <= ceiling] or tempos
    fast = [t for t in pool if _quantile(reachable, FINAL_SHARE_FAST) <= bpm(t) <= ceiling and not half(t)]
    final = []
    if fast:
        anthem = max(fast, key=lambda t: (float(t.get("energy01") or 0) >= LAST_RAW, rank(t), float(t.get("energy01") or 0)))
        near = [t for t in fast if t is not anthem and t.get("_song") != anthem.get("_song")
                and abs(_signed(bpm(anthem), bpm(t))) <= SLOT_WINDOW and rank(t) <= rank(anthem)]
        mate = max(near, key=lambda t: (not clashes(t, anthem), rank(t) + VARIETY * luck[id(t)])) if near else None
        final = ([mate] if mate else []) + [anthem]          # the hottest last, the anthem
    final_heat = sum(map(rank, final)) / len(final) if final else None
    cap = min(bpm(t) for t in final) * (1 + SLOT_WINDOW / 100) if final else tempos[-1]
    used = {t.get("_song") for t in final} | ({start.get("_song")} if start else set())
    order, slots, notes = ([start] if start else []), (["warm-up" if warm_up else "lift"] if start else []), []
    reached = bpm(start) if start else None
    climbing = [i for i, (m, _) in enumerate(template) if m in ("warm-up", "lift", "top")]
    t0 = bpm(start) if start else _quantile(tempos, 0.05 if warm_up else 0.15)
    t1 = cap / (1 + TOP_STEP_UP / 100)
    aims = {}
    for j, i in enumerate(climbing):
        aims[i] = t0 * (t1 / t0) ** (j / max(1, len(climbing) - 1)) if t0 and t1 > t0 else t0
    lift_heat, top_heat, prev_top, dropped, last_top_heat = None, [], None, 0, None
    skip = None                              # a dropped top takes its breath along (and a dropped breath its next top)
    for i, (moment, size) in enumerate(template):
        if moment == "final":
            break
        if moment == skip:
            skip = None
            dropped += 1
            continue
        aim = aims.get(i) or (bpm(order[-1]) if order else t0)
        if moment == "top" and prev_top:
            aim = max(aim, prev_top * (1 + TOP_STEP_UP / 100))
        last = bpm(order[-1]) if order else None
        floor = reached * (1 - CLIMB_SAG / 100) if reached else 0.0
        lo = max(floor, aim * 0.98 if moment != "breath" else 0.0)
        hi = min(cap, (last * (1 + SLOT_STEP / 100)) if last else aim * 1.03)
        if moment == "breath" and reached:
            hi = min(hi, reached * (1 + SLOT_WINDOW / 100))
        cands = [t for t in pool if t.get("_song") not in used and t not in final
                 and not (moment == "top" and half(t))]

        def score(window, k, moment=moment, aim=aim):
            if moment in ("warm-up", "lift"):
                chosen = sorted(window, key=rank)[:k]                  # calm records: every top beats them
            elif moment == "breath":
                cool = [t for t in window if prev_heat is None or rank(t) < prev_heat]
                if not cool:
                    return None
                chosen = [min(cool, key=lambda t: abs(_signed(reached or aim, bpm(t))))]
            else:
                pick = [t for t in window if not capped or final_heat is None or rank(t) <= final_heat]
                chosen = sorted(pick, key=rank)[-k:]                   # the hottest in reach (not above the final)
                if len(chosen) < k or (lift_heat is not None and sum(map(rank, chosen)) / k <= lift_heat):
                    return None
            chosen = sorted(chosen, key=rank)                          # calm to hot inside
            run = reached or 0.0
            for t in chosen:                                           # ... and never a tempo drop over CLIMB_SAG
                if bpm(t) < run * (1 - CLIMB_SAG / 100) - 1e-9:
                    return None
                run = max(run, bpm(t))
            if moment == "top" and i + 1 < len(template) and template[i + 1][0] == "breath":
                # a top leaves its breath a record: cooler than the top, at the tempo it reached
                heat_k = sum(map(rank, chosen)) / len(chosen)
                if not any(t not in chosen and run * (1 - CLIMB_SAG / 100) <= bpm(t) <= run * (1 + BREATH_SPAN / 100)
                           and rank(t) < heat_k for t in cands):
                    return None
            link = keys(order[-1], chosen[0]) if order else 0.0
            link += sum(keys(a, b) for a, b in zip(chosen, chosen[1:]))
            pairs = ([(order[-1], chosen[0])] if order else []) + list(zip(chosen, chosen[1:]))
            if i == len(template) - 2 and final:
                pairs.append((chosen[-1], final[0]))                   # the last slot also meets the final
            link -= CLASH_COST * sum(clashes(a, b) for a, b in pairs)
            heat = sum(map(rank, chosen)) / len(chosen)
            sign = -1.0 if moment in ("warm-up", "lift", "breath") else 1.0
            near = -sum(abs(_signed(aim, bpm(t))) for t in chosen) / len(chosen)
            lucky = VARIETY * sum(luck.get(id(t), 0.5) for t in chosen) / len(chosen)
            return (sign * heat * 2.0 + 0.3 * link + 0.3 * near + lucky, chosen)
        prev_heat = last_top_heat if moment == "breath" else None
        got = None
        for capped in (True, False):
            for k in ([size] + ([size - 1] if moment == "top" and size > 2 else []) +
                      ([size - 1] if moment == "lift" and size > 1 else [])):
                for widen, span, low, step in SLOT_TRIES:
                    reach_hi = min(cap, last * (1 + step / 100)) if last else cap
                    top_hi = min(max(hi * widen, reach_hi if step > SLOT_STEP else 0.0), reach_hi) \
                        if moment != "breath" else min((reached or hi) * (1 + span / 100), reach_hi)
                    got = _window_pick(cands, k, bpm, score, floor if low else lo, top_hi, span)
                    if got:
                        break
                if got:
                    break
            if got:
                break
        if not got:
            dropped += 1                     # the crate holds nothing that keeps the rules here: the slot goes
            skip = {"top": "breath", "breath": "top"}.get(moment)
            continue
        skip = None
        chosen = got[1]
        order += chosen
        slots += [moment] * len(chosen)
        used |= {t.get("_song") for t in chosen}
        reached = max([reached or 0.0] + [bpm(t) for t in chosen])
        if moment == "lift":
            lift_heat = sum(map(rank, chosen)) / len(chosen)
        if moment == "top":
            prev_top = bpm(chosen[-1])
            top_heat += [rank(t) for t in chosen]
            last_top_heat = sum(map(rank, chosen)) / len(chosen)
    if final and reached and min(bpm(t) for t in final) > reached * (1 + FINAL_JUMP / 100):
        # the climb stopped short of the final's tempo: a closer pair the climb reaches, when one is as hot
        near = [t for t in pool if t.get("_song") not in used and not half(t)
                and reached * (1 - CLIMB_SAG / 100) <= bpm(t) <= reached * (1 + FINAL_JUMP / 100)]
        tops_heat = sum(top_heat) / len(top_heat) if top_heat else 0.0
        if len(near) >= 2:
            anthem = max(near, key=lambda t: (float(t.get("energy01") or 0) >= LAST_RAW, rank(t)))
            mates = [t for t in near if t is not anthem and t.get("_song") != anthem.get("_song")
                     and rank(t) <= rank(anthem) and bpm(t) <= bpm(anthem) * (1 + SLOT_WINDOW / 100)]
            mate = max(mates, key=lambda t: (not clashes(t, anthem), rank(t))) if mates else None
            if mate and (rank(mate) + rank(anthem)) / 2 >= tops_heat \
                    and float(anthem.get("energy01") or 0) >= LAST_RAW:
                final = [mate, anthem]
    if final:
        if reached and min(bpm(t) for t in final) < reached * (1 - CLIMB_SAG / 100):
            final = [t for t in final if bpm(t) >= reached * (1 - CLIMB_SAG / 100)]
        order += final
        slots += ["final"] * len(final)
    planned = sum(size for _, size in template) + (1 if start else 0)
    if dropped or len(order) < planned - 1 or have < asked:
        notes.append(f"a small crate: {len(order)} records keep the set's rules (a set of {max(planned, asked)} was planned), "
                     "so the set is shorter rather than repeat a record, drop the tempo or break its shape")
    if order and len(order) * per < minutes * 60:
        stretch = max(stretch, min(HOT_STRETCH_MAX, minutes * 60 / (len(order) * per0)))   # what the rules left plays longer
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
    return order, slots, phases, notes


def slot_faults(records, slots, bpm):
    """The hot club rules on a built set, from each record's slot: tops of 3 records at most,
    breaths of one, every top above the lift, each breath cooler than its top, no tempo drop
    over CLIMB_SAG after the set opens, the final hottest-last and at least the tops' heat, the
    last record's measured energy LAST_RAW or the set's highest. Returns rule -> [passed, checked]."""
    runs = []
    for i, m in enumerate(slots):
        if runs and runs[-1][0] == m:                 # two breaths in a row are one breath of two records
            runs[-1][1].append(i)
        else:
            runs.append((m, [i]))
    heat = lambda ix: sum(rank(records[i]) for i in ix) / len(ix)
    res = {k: [0, 0] for k in ("top_size", "breath_one", "top_beats_lift", "breath_cooler", "tops_build",
                               "no_tempo_drop", "final_hot_last", "last_energy")}
    lift = next((ix for m, ix in runs if m == "lift"), None)
    prev = None
    tops = []
    for m, ix in runs:
        if m == "top":
            res["top_size"][1] += 1
            res["top_size"][0] += len(ix) <= 3
            res["tops_build"][1] += 1
            res["tops_build"][0] += all(rank(records[a]) <= rank(records[b]) for a, b in zip(ix, ix[1:]))
            if lift:
                res["top_beats_lift"][1] += 1
                res["top_beats_lift"][0] += heat(ix) > heat(lift)
            prev, tops = ix, tops + ix
        if m == "breath":
            res["breath_one"][1] += 1
            res["breath_one"][0] += len(ix) == 1
            if prev:
                res["breath_cooler"][1] += 1
                res["breath_cooler"][0] += heat(ix) < heat(prev)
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
        res["final_hot_last"] = [int(rank(records[ix[-1]]) >= max(rank(records[i]) for i in ix) - 1e-9
                                     and (not tops or heat(ix) >= heat(tops))), 1]
    if records:
        raw = [float(t.get("energy01") or 0.0) for t in records]
        res["last_energy"] = [int(raw[-1] >= LAST_RAW or raw[-1] >= max(raw) - 1e-9), 1]
    return res
