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
import re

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


# ── the peak has a shape ──────────────────────────────────────────────────
SHAPE_MIN_MINUTES = 24      # a peak this long (or longer) gets moments; shorter ones stay one level
SHAPE_MIN_ENERGY = 0.75     # only a real peak (rulebook.PEAK_ENERGY)
LIFT_SHARE, LIFT_MIN = 0.14, 4.0          # the lift-in: share of the peak, at least this many minutes
FINAL_SHARE, FINAL_MIN, FINAL_MAX = 0.25, 8.0, 15.0   # the final lift
TOP_EVERY = 16.0            # one top moment (with its breath) per this many middle minutes
TOP_BREATH = 2.0            # a top moment lasts this many times its breath
ENERGY = {"lift": -0.04, "top": 0.1, "breath": -0.1, "final": 0.12}
AIM = {"lift": 0.35, "first_top": 0.55, "last_top": 0.8, "final": 0.9}   # where in the band the tempo aims
CLOSE_FLOOR = 0.7           # a cool-down after a dance peak keeps this much energy and the peak's tempo


def _moments(minutes):
    """[(moment, minutes)] for a peak of `minutes`: lift, top, breath, top, ..., final."""
    lift = max(LIFT_MIN, LIFT_SHARE * minutes)
    final = min(FINAL_MAX, max(FINAL_MIN, FINAL_SHARE * minutes))
    middle = minutes - lift - final
    tops = max(2, int(round(middle / TOP_EVERY)))
    unit = middle / (tops * TOP_BREATH + (tops - 1))
    out = [("lift", lift)]
    for k in range(tops):
        out.append(("top", unit * TOP_BREATH))
        if k < tops - 1:
            out.append(("breath", unit))
    out.append(("final", final))
    return out


def shape_peaks(event):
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
        moments = _moments(float(p["minutes"]))
        tops = sum(1 for m, _ in moments if m == "top")
        seen, aim = 0, None
        for m, minutes in moments:
            q = dict(p, minutes=round(minutes, 2), moment=m,
                     energy=round(min(1.0, max(0.05, energy + ENERGY[m])), 2))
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
SAG_FREE = {"breath": 2.0, "close": 3.0, "final": 1.0}   # % under the tempo reached that costs nothing, per moment
SAG_FREE_DEFAULT = 1.5
SAG_COST = 1.0              # per % past that
SAG_MAX = 2.5
SAG_LOOKBACK = 10           # the tempo reached: the fastest of this many records before
FLOOR_FREE = 3.0            # % under the band's low end that costs nothing in a peak moment
FLOOR_COST = 1.0            # ... past it, plus 0.1 per %
SHAPED = ("lift", "top", "breath", "final", "close")


def _signed(a, b):
    """b's tempo against a in %, at the octave closest to a."""
    if not a or not b:
        return 0.0
    b = min((b * k for k in (0.5, 1.0, 2.0)), key=lambda x: abs(x - a))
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
    heat = float(track.get("energy01") or 0.0)
    if phase.get("energy_floor") is not None and heat < phase["energy_floor"]:
        cost += HEAT_COST * (phase["energy_floor"] - heat)
    if phase.get("energy_ceiling") is not None and heat > phase["energy_ceiling"]:
        cost += HEAT_COST * (heat - phase["energy_ceiling"])
    if phase.get("tempo_reserve") and now >= phase["tempo_reserve"] - 1e-6:
        cost += RESERVE_COST
    step = abs(_signed(bpm(seq[-1]), now))
    if step > STEP_FREE:
        cost += STEP_COST * (step - STEP_FREE)          # the climb goes in small steps (2-4 BPM a mix)
    if moment and moment != "lift":
        reached = max(bpm(t) for t in seq[-SAG_LOOKBACK:])
        sag = -_signed(reached, now)
        free = SAG_FREE.get(moment, SAG_FREE_DEFAULT)
        if sag > free:
            cost += min(SAG_MAX, SAG_COST * (sag - free))
    return cost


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


STRETCH_MAX = 1.8           # a thin crate plays its records at most this much longer
STRETCH_MARGIN = 1.4        # ... until the crate holds this much more than the set needs (plays end on phrases and outros, short of the aim)


def stretch_plays(event, pool, seconds, wanted):
    """Playlists that hold too little music (in the set's tempo band) for the minutes the set
    gives them play each record longer (phase["play_scale"], up to STRETCH_MAX) instead of
    running out and filling with other styles. `seconds(track, phase)`:
    planner.playable_seconds; `wanted(track, phase)`: True when the track belongs to it."""
    groups = {}
    for p in event.get("phases") or []:
        if p.get("genres"):
            groups.setdefault(tuple(p["genres"]), []).append(p)
    for ps in groups.values():
        need = sum(float(p.get("minutes") or 0) for p in ps) * 60
        lo = min((p.get("bpm") or (0, 0))[0] for p in ps)
        hi = max((p.get("bpm") or (0, 0))[1] for p in ps)
        probe = dict(max(ps, key=lambda p: float(p.get("energy") or 0)), bpm=[lo, hi])
        have = sum(seconds(t, probe) for t in pool if wanted(t, probe))
        if have <= 0 or have >= need * STRETCH_MARGIN:
            continue
        scale = round(min(STRETCH_MAX, need * STRETCH_MARGIN / have), 2)
        for p in ps:
            p["play_scale"] = scale
    return event


# ── where the tempo aims, from the crate itself ───────────────────────────
HEAT = {"top": ("floor", 0.88), "final": ("floor", 0.85), "breath": ("ceiling", 0.5)}
# a top moment plays records from the crate's hottest eighth, a breath none from its upper half
HEAT_COST = 10.0            # per unit of energy a record misses that by
RESERVE_SHARE = 0.8         # this share of the final's place in the crate (by tempo) is kept for it
RESERVE_COST = 1.5
OUTLIER_SHARE = 0.03        # a thin crate's slowest records (this share) stay out of its tempo line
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
        thin = any(p.get("play_scale") for p in ps)
        lo = min((p.get("bpm") or (0, 0))[0] for p in ps)
        hi = max((p.get("bpm") or (0, 0))[1] for p in ps)
        # a thin crate is played through: all its tempos count (but a lone outlier), else the set's band
        probe = dict(ps[0], bpm=[0, 1e9] if thin else [lo, hi])
        own = [t for t in pool if wanted(t, probe)]
        tempos = sorted(bpm(t) for t in own)
        if thin and len(tempos) >= 10:
            tempos = tempos[int(len(tempos) * OUTLIER_SHARE):]
        crates[key] = tempos
        heat[key] = [float(t.get("energy01") or 0.0) for t in own]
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
        if share is not None and p.get("play_scale"):
            share = min(0.97, (clock + minutes / 2) / total)       # a thin crate: its place in time
        if crate and share is not None:
            aim = _quantile(crate, share)
        if crate and aim and moment not in ("cool-down",):
            p["bpm_aim"], p["aimed"] = round(aim, 1), True
            band = list(p.get("bpm") or [])
            if band and aim < band[0] * 1.03:        # the crate's slow end opens a thin set: inside its band
                p["bpm"] = [int(aim * 0.97), band[1]]
        energies = heat.get(tuple(p.get("genres") or ()))
        if energies and moment in HEAT and not p.get("play_scale"):     # a thin crate plays what it has
            side, q = HEAT[moment]
            p["energy_" + side] = round(_quantile(energies, q), 3)
        clock += minutes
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


def weak_ending(event, tracks, energy, bpm):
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
    return sag > END_SAG or drop > END_DROP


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
    want = float(event.get("minutes") or 0) * 60 - END_SLACK
    for _ in range(END_TRIES):
        heat = lambda i: float(sequence[i].get("energy01") or 0.0)
        tempo = lambda i: float(sequence[i].get("bpm_work") or sequence[i].get("bpm") or 0.0)
        if not weak_ending(event, tracks, heat, tempo):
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


TUCK_MAX = 3                # at most this many draining tail records are moved up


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
        if spot is None:
            break
        seq = rest[:spot] + [last] + rest[spot:]
        moved += 1
    return seq if moved else None
