"""Tier 0 of the fast DJ tests: plan many sets in seconds and judge the plans (no audio).

    python plan_check.py --data /data --out /out [--sets sets.json] [--only NAME,...] [--jobs 2]

/data holds a COPY of a player's dbs (library.db, dj/dj.db, dj/hooks/manifest.json; see
tier0.sh, made with sqlite's backup from the test player's data, the source opened read-only).
The planner runs as the player runs it (keywords, no LLM; the learner from the copy).
Per set it reports (README.md, "Tier 0"):
  start      the first track's play_from against its first downbeat (beats into the song)
  dry/h      hard switches (cut, drop_in, chop) with nothing on the outgoing sounding into
             the switch (no FX tail, trick or transition effect over the last beat): per hour
  lvl        mixes whose levels.checks (critic.level_faults) fail, as lagscope would fail them
  vocal      the most beats of vocal over vocal in one mix (stems pass vocal activity), n/a unknown
  variety    distinct techniques in the first 6 mixes
  density    performance moves (effects, tricks, layers, jumps, key moves) per hour
Writes tier0.json (everything, with the plans: tier 1 renders their mixes) and tier0.md.
Exit 1 when a threshold in THRESHOLDS is breached, 2 when a set could not be planned.
"""

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APP)

# name, request text, minutes (None = from the text), seed. Fixed seeds: the same plan every run
# for one build, so a change between builds is the code's, not chance.
SETS = [
    ("goloco", "techno set 1h go loco", None, 1),
    ("goloco-s2", "techno set 1h go loco", None, 2),
    ("techno", "techno warehouse 1 hour", None, 1),
    ("hardtechno", "hard techno 1h", None, 1),
    ("hardtechno-s2", "hard techno 1h", None, 2),
    ("trance", "trance set 30 min", None, 1),
    ("trance-s2", "trance set 30 min", None, 2),
    ("deephouse", "deep house dinner", 60, 1),
    ("house", "house party 1 hour", None, 1),
    ("hiphop", "hip hop party 1h", None, 1),
    ("hiphop-s2", "hip hop party 1h", None, 2),
    ("rnb", "rnb evening", 60, 1),
    ("hardcore", "hardcore rave 1 hour", None, 1),
    ("hardcore-s2", "hardcore rave 1 hour", None, 2),
    ("pop", "pop party 1 hour", None, 1),
    ("dnb", "drum and bass 1 hour", None, 1),
    ("lounge", "chill lounge sunday afternoon", 60, 1),
    ("eighties", "80s party 1 hour", None, 1),
    ("industrial", "industrial techno 1 hour peak", None, 1),
    ("warmup", "warm up set deep techno 45 minutes", None, 1),
    # the families beyond techno/house (HL-104 step 3-5, 2026-12-25): measured once their records are analysed
    ("disco", "disco party 1 hour", None, 1),
    ("nudisco", "nu disco sunset", 60, 1),
    ("vocalhouse", "vocal house evening", 60, 1),
    ("ukclub", "uk club night", 60, 1),
    ("soul", "soul and funk evening", 60, 1),
    ("downtempo", "chill downtempo soul evening", 60, 1),
    ("soulev", "soul evening", 60, 1),
    ("rock", "rock night", 60, 1),
    ("jazz", "jazz dinner", 60, 1),
    # a set of different genres, in chapters (the listener 2026-12-26: this request, typed so, gave house and techno only)
    ("mixed", "do a random mix diffrent genres 1h", None, 1),
    ("mixed-s2", "do a random mix diffrent genres 1h", None, 2),
    ("mixed-s3", "do a random mix diffrent genres 1h", None, 3),
    ("mixednamed", "random mix of hip hop, rock and disco 1 hour", None, 1),
]

CALM = ("dinner", "lounge", "chill", "rnb", "sunday", "warm up")
HOT = ("go loco", "hard techno", "hardcore", "hip hop party", "peak", "rave")

# The bar a plan must meet (README.md has the reasons). Breaching one = exit 1.
THRESHOLDS = {
    "start_beats_max": 8,          # the first track starts within 2 bars of its first downbeat (a DJ starts a record at its start)
    "dry_per_hour_max": 2.0,       # hard switches with nothing sounding into the switch
    "level_fault_mixes_max": 1,    # mixes levels.checks fails (step, bass step, hole, silence, clash, dip)
    "vocal_beats_max": 4,          # vocal over vocal in one mix (one bar: a pickup at most)
    "line_mixes_max": 0,           # mixes whose critic notes cut a vocal line or echo over one (the listener 2026-12-25: none)
    "variety_first6_min": {"calm": 2, "club": 3, "hot": 3},
    "density_per_hour": {"calm": (0, 30), "club": (2, 90), "hot": (6, 120)},
}

HARD = ("cut", "drop_in", "chop")
NO_OVERLAP = ("cut", "segue", "spinback", "brake")
ECHO_TAIL_BEATS = {"echo_throw": 4, "echo_out": 8, "reverb_wash": 4}   # as dj/tools/vocal_overlap.py


def kind_of(text):
    t = text.lower()
    if any(w in t for w in CALM):
        return "calm"
    if any(w in t for w in HOT):
        return "hot"
    return "club"


def _beats(track):
    b = track.get("beats")
    if b is None and track.get("beats_json"):
        b = json.loads(track["beats_json"])
    return b or []


def _downbeats(track):
    d = track.get("downbeats")
    if d is None and track.get("downbeats_json"):
        d = json.loads(track["downbeats_json"])
    return d or []


def beat_len(track):
    b = _beats(track)
    if len(b) > 8:
        d = sorted(b[i + 1] - b[i] for i in range(len(b) - 1))
        return d[len(d) // 2]
    return 60.0 / float(track.get("bpm") or 120)


def spans_of(entry, beat):
    """[(start, end, what)] in the track's own file seconds: its effects and tricks."""
    out = []
    for e in entry.get("effects") or []:
        if e.get("at") is None:
            continue
        at = float(e["at"])
        out.append((at, at + (float(e.get("beats") or 0) + float(e.get("tail_beats") or 0)) * beat, "fx " + str(e.get("recipe") or e.get("type"))))
    for t in entry.get("tricks") or []:
        if t.get("at") is None:
            continue
        at = float(t["at"])
        out.append((at, at + float(t.get("beats") or 1) * beat, "trick " + str(t.get("name"))))
    return out


def lead_in(entry, nxt, beat):
    """What sounds on the outgoing into a hard switch at entry.mix_out, or None (a dry switch)."""
    tr = entry.get("transition") or {}
    if tr.get("fx"):
        return "transition fx"
    for e in tr.get("effects") or []:
        if e.get("deck") in ("out", "master", None) and float(e.get("at_beat") or 0) <= 1:
            return "transition effect " + str(e.get("recipe"))
    for t in tr.get("tricks") or []:
        if t.get("deck") in ("out", None) or float(t.get("at_beat") or 0) <= 1:
            return "transition trick " + str(t.get("name"))
    mo = float(entry["mix_out"])
    for a, b, what in spans_of(entry, beat):
        if a <= mo + 0.05 and b >= mo - 0.5 * beat:       # still sounding over the last half beat before the switch
            return what
    for L in tr.get("layers") or []:
        if L.get("role") in ("tool", "carpet", "perc"):
            return "layer " + str(L.get("kind"))
    return None


VOCAL_HEARD = 0.25        # a deck at -12 dB or more is heard over the other (critic.VOCAL_GAIN 0.5 is -6 dB)


def vocal_overlap(out, inc, entry, nxt, vocals):
    """Beats of the mix where both tracks sing (known), or None when either is unknown."""
    tr = entry.get("transition") or {}
    tech = tr.get("technique")
    vo, vi = vocals.get(out["track_id"]), vocals.get(inc["track_id"])
    if vo is None or vi is None:
        return None
    if tech in NO_OVERLAP:
        return 0
    n = int(tr.get("bars") or 1) * 4
    bo, bi = _beats(out), _beats(inc)
    if not bo or not bi:
        return None
    mo, mi = float(entry["mix_out"]), float(nxt["play_from"])
    ko = next((k for k, b in enumerate(bo) if b >= mo - 0.02), len(bo))
    ki = next((k for k, b in enumerate(bi) if b >= mi - 0.02), len(bi))
    sing = lambda spans, t: any(a <= t < b for a, b in spans)
    if tech in ECHO_TAIL_BEATS:
        # the outgoing stops on the throw: only the echo of its last word sounds on, for its tail
        if ko < 1 or not sing(vo, bo[ko - 1]):
            return 0
        return sum(1 for k in range(ECHO_TAIL_BEATS[tech]) if ki + k < len(bi) and sing(vi, bi[ki + k]))
    from scripts.dj import critic
    span = max(1, n // 4)
    swap = float((tr.get("fx") or {}).get("swap_at") or 0.5)
    c = 0
    for k in range(n):
        if ko + k >= len(bo) or ki + k >= len(bi):
            break
        go, gi = critic._gains(tech, span, k // 4, swap)
        # heard: both decks at VOCAL_HEARD gain or more (-12 dB); a vocal under that sits under the other
        if go >= VOCAL_HEARD and gi >= VOCAL_HEARD and sing(vo, bo[ko + k]) and sing(vi, bi[ki + k]):
            c += 1
    return c


def analysis_vocals(store, ids):
    """Vocal spans a track's own analysis carries ("vocals": [[a, b]] or "vocal_activity": [{beats, vocal}]),
    for builds whose analysis gives every track a vocal curve; the stems manifest covers only some tracks."""
    import sqlite3
    from scripts.dj import tricks
    got = {}
    c = sqlite3.connect(f"file:{store}?mode=ro", uri=True)
    try:
        for tid in ids:
            row = c.execute("SELECT json_extract(data, '$.vocals'), json_extract(data, '$.vocal_activity') FROM analysis WHERE track_id=?", (tid,)).fetchone()
            if row and row[0]:
                got[tid] = [tuple(x) for x in json.loads(row[0])]
            elif row and row[1]:
                v = json.loads(row[1])
                got[tid] = tricks._vocal_spans(v if isinstance(v, list) else [v])
    finally:
        c.close()
    return got


def manifest_vocals(path):
    """{track_id: spans} from a stems manifest ({"vocal_activity": {id: [{beats, vocal}]}, ...})."""
    from scripts.dj import tricks
    try:
        data = json.load(open(path))
    except (OSError, ValueError):
        return {}
    got = {}
    for tid, windows in (data.get("vocal_activity") or {}).items():
        got[int(tid)] = tricks._vocal_spans(windows)
    for tid, spans in (data.get("vocals") or {}).items():
        got[int(tid)] = [tuple(x) for x in spans]
    return got


def judge_set(name, text, minutes, seed, data, vocal_files=()):
    os.environ.setdefault("DJ_POOL_CURRENT_ONLY", "off")
    from scripts.dj import critic, learning, planner, tricks
    # the path polish stops after REFINE_SECONDS on a slow host: then the same seed gives another set under load.
    # Here only REFINE_PASSES stops it (what an unhurried host plans), so a before and an after compare code, not load.
    planner.REFINE_SECONDS = 1e9
    lib, store = os.path.join(data, "library.db"), os.path.join(data, "dj", "dj.db")
    t0 = time.time()
    try:
        res = planner.plan(text, lib, store, minutes=minutes, learner=learning.load_learner(store), llm=False, seed=seed)
    except Exception as ex:          # a plan that cannot be made is itself the finding
        return {"name": name, "text": text, "seed": seed, "error": f"{type(ex).__name__}: {ex}"[:300]}
    plan_s = time.time() - t0
    pool = {t["track_id"]: t for t in planner.load_pool(lib, store)}
    _hooks, vocals = tricks.load_hooks(store)
    vocals.update(analysis_vocals(store, [t["track_id"] for t in res["tracks"]]))
    for extra in vocal_files:            # --vocals: curves made elsewhere (a stems manifest's vocal_activity)
        vocals.update(manifest_vocals(extra))
    tr = res["tracks"]
    last = tr[-1]
    set_s = float(last["set_time"]) + float(last["mix_out"]) - float(last["play_from"])
    hours = max(set_s / 3600.0, 1e-6)
    first = pool.get(tr[0]["track_id"]) or {}
    db = _downbeats(first)
    b0 = beat_len(first) if first else 0.5
    first_db = float(db[0]) if db else 0.0
    start = {"track_id": tr[0]["track_id"], "play_from": round(float(tr[0]["play_from"]), 2), "first_downbeat": round(first_db, 2),
             "beats_in": round((float(tr[0]["play_from"]) - first_db) / b0, 1), "duration": first.get("duration")}
    mixes, moves = [], 0
    for i, e in enumerate(tr):
        moves += len(e.get("effects") or []) + len(e.get("tricks") or []) + len(e.get("layers") or []) + len(e.get("jumps") or []) + len(e.get("key_moves") or [])
        t = e.get("transition") or {}
        moves += len(t.get("effects") or []) + len(t.get("tricks") or []) + len(t.get("layers") or [])
        if i + 1 >= len(tr) or not t:
            continue
        nx = tr[i + 1]
        out, inc = pool.get(e["track_id"]), pool.get(nx["track_id"])
        tail = (t.get("fx") or {}).get("tail") if t.get("technique") == "segue" else None    # a segue tail is its own exit (variety)
        m = {"n": i + 1, "out": e["track_id"], "in": nx["track_id"], "technique": t.get("technique") + (f"+{tail}" if tail else ""), "bars": t.get("bars"),
             "set_time": round(float(nx["set_time"]), 1), "mix_out": e["mix_out"], "entry": nx["play_from"]}
        if out and inc:
            beat = beat_len(out)
            if t.get("technique") in HARD:
                m["lead_in"] = lead_in(e, nx, beat)
                m["dry"] = m["lead_in"] is None
            try:
                swap = t.get("swap_at")
                if swap is None:
                    swap = planner._swap_at(out, inc, t.get("technique"), int(t.get("bars") or 1), float(e["mix_out"]), float(nx["play_from"]))
                m["level_faults"] = [k for k, _ in critic.level_faults(out, inc, t.get("technique"), int(t.get("bars") or 1),
                                                                         float(e["mix_out"]), float(nx["play_from"]), swap,
                                                                         loop_bars=t.get("loop_bars"))]
            except Exception as ex:
                m["level_faults"] = [f"error {type(ex).__name__}"]
            m["vocal_beats"] = vocal_overlap(out, inc, e, nx, vocals)
            m["line_notes"] = [n for n in ((t.get("critic") or {}).get("notes") or []) if critic.line_noted([n])]
        mixes.append(m)
    kind = kind_of(text)
    known = [m["vocal_beats"] for m in mixes if m.get("vocal_beats") is not None]
    first6 = [m["technique"] for m in mixes[:6]]
    r = {"name": name, "text": text, "seed": seed, "kind": kind, "plan_s": round(plan_s, 1), "plan_id": res.get("plan_id"),
         "minutes": round(set_s / 60, 1), "tracks": len(tr), "mixes": len(mixes), "start": start,
         "dry": sum(1 for m in mixes if m.get("dry")), "dry_per_hour": round(sum(1 for m in mixes if m.get("dry")) / hours, 1),
         "hard": sum(1 for m in mixes if m["technique"] in HARD),
         "level_fault_mixes": sum(1 for m in mixes if m.get("level_faults")),
         "level_faults": sum(len(m.get("level_faults") or []) for m in mixes),
         "vocal_beats_max": max(known) if known else None, "vocal_known": f"{len(known)}/{len(mixes)}",
         "vocal_mixes": sum(1 for v in known if v > THRESHOLDS["vocal_beats_max"]),
         "line_mixes": sum(1 for m in mixes if m.get("line_notes")),
         "variety_first6": len(set(first6)), "first6": first6,
         "density_per_hour": round(moves / hours, 1), "moves": moves,
         "techniques": {k: sum(1 for m in mixes if m["technique"] == k) for k in sorted({m["technique"] for m in mixes})},
         "mix_list": mixes, "plan": {"plan_id": res.get("plan_id"), "tracks": tr}}
    r["breaches"] = breaches(r)
    return r


def breaches(r):
    T, out = THRESHOLDS, []
    if r["start"]["beats_in"] > T["start_beats_max"]:
        out.append(f"start: first track at {r['start']['play_from']} s, {r['start']['beats_in']:.0f} beats into the song (max {T['start_beats_max']})")
    if r["dry_per_hour"] > T["dry_per_hour_max"]:
        out.append(f"dry: {r['dry']} dry hard switches ({r['dry_per_hour']}/h, max {T['dry_per_hour_max']})")
    if r["level_fault_mixes"] > T["level_fault_mixes_max"]:
        out.append(f"levels: {r['level_fault_mixes']} mixes fail levels.checks (max {T['level_fault_mixes_max']})")
    if r["vocal_beats_max"] is not None and r["vocal_beats_max"] > T["vocal_beats_max"]:
        out.append(f"vocal: {r['vocal_mixes']} mixes with vocal over vocal, worst {r['vocal_beats_max']} beats (max {T['vocal_beats_max']})")
    if r.get("line_mixes", 0) > T["line_mixes_max"]:
        out.append(f"line: {r['line_mixes']} mixes cut a vocal line or echo over one (max {T['line_mixes_max']})")
    vmin = T["variety_first6_min"][r["kind"]]
    if r["mixes"] >= 6 and r["variety_first6"] < vmin:
        out.append(f"variety: {r['variety_first6']} techniques in the first 6 mixes (min {vmin})")
    lo, hi = T["density_per_hour"][r["kind"]]
    if not lo <= r["density_per_hour"] <= hi:
        out.append(f"density: {r['density_per_hour']} moves/h (range {lo}-{hi} for {r['kind']})")
    return out


def markdown(results, wall):
    L = [f"# Tier 0: {len(results)} plans in {wall:.0f} s", "",
         "| set | min | mixes | start (s / beats in) | dry/h | lvl mixes | vocal max (known) | line | variety 6 | moves/h | breaches |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        if r.get("error"):
            L.append(f"| {r['name']} | | | | | | | | | | PLAN FAILED: {r['error']} |")
            continue
        v = "n/a" if r["vocal_beats_max"] is None else r["vocal_beats_max"]
        L.append(f"| {r['name']} | {r['minutes']} | {r['mixes']} | {r['start']['play_from']} / {r['start']['beats_in']:.0f} | "
                 f"{r['dry_per_hour']} ({r['dry']}/{r['hard']}) | {r['level_fault_mixes']} | {v} ({r['vocal_known']}) | {r.get('line_mixes', 0)} | "
                 f"{r['variety_first6']} | {r['density_per_hour']} | {len(r['breaches'])} |")
    L += ["", "## Breaches", ""]
    for r in results:
        for b in r.get("breaches") or ([r["error"]] if r.get("error") else []):
            L.append(f"- {r['name']}: {b}")
    L += ["", "## Thresholds", "", "```", json.dumps(THRESHOLDS, indent=1), "```"]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma list of set names")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--vocals", nargs="*", default=[], help="stems manifests whose vocal_activity adds to the copy's")
    a = ap.parse_args()
    sets = [s for s in SETS if not a.only or s[0] in a.only.split(",")]
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(judge_set, *zip(*[(n, t, m, s, a.data, tuple(a.vocals)) for n, t, m, s in sets])))
    wall = time.time() - t0
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "tier0.json"), "w") as f:
        json.dump({"wall_s": round(wall, 1), "thresholds": THRESHOLDS, "sets": results}, f)
    md = markdown(results, wall)
    with open(os.path.join(a.out, "tier0.md"), "w") as f:
        f.write(md)
    print(md)
    if any(r.get("error") for r in results):
        sys.exit(2)
    sys.exit(1 if any(r["breaches"] for r in results) else 0)


if __name__ == "__main__":
    main()
