"""Tier 1 bundle: everything the offline renders need, so they run without the player or the NAS.

    python bundle.py --tier0 tier0.json --data /data --out /w [--sets goloco,trance] [--max-mixes 12]
                     [--pairs-from report.json ...]

/data: the dbs copy (tier0.sh); /roots/<name>: the music roots read-only (/roots/downloads = the
player's /app/downloads, /roots/local-library = /app/local-library). Writes into /w:
  audio/<id>.bin      the track's file as the player streams it (the browser decodes this one)
  grids/<id>.json     /api/dj/tracks/<id> (store.get: the full analysis)
  hooks/              the stems pass (vocal hooks, one-shots, manifest.json), copied whole
  pairs.json          [{key, set, text, n, technique, out, in, tracks: [A, B], tids}], each mix of each plan
--pairs-from: lagscope reports (real-time runs); their pairs are taken from the newest stored plan that
has them with the same technique (the validation of tier 1 against real time).
"""

import argparse
import json
import os
import shutil
import sqlite3

ROOTS = {"/app/downloads": "/roots/downloads", "/app/local-library": "/roots/local-library"}


def layer_ids(entry):
    ids = set()
    for L in (entry.get("layers") or []) + ((entry.get("transition") or {}).get("layers") or []):
        src = L.get("source") or {}
        if src.get("track_id") is not None and not src.get("file"):
            ids.add(int(src["track_id"]))
    return ids


def pairs_from_plan(name, text, tracks, max_mixes):
    out = []
    for i in range(len(tracks) - 1):
        A, B = tracks[i], tracks[i + 1]
        if not A.get("transition"):
            continue
        out.append({"key": f"{name}:{i + 1}", "set": name, "text": text, "n": i + 1, "technique": A["transition"].get("technique"),
                    "out": A["track_id"], "in": B["track_id"], "tracks": [A, B]})
        if max_mixes and len(out) >= max_mixes:
            break
    return out


def pairs_from_reports(paths, dj):
    """The pairs of real-time lagscope reports. Each report's pairs come from the stored plan that holds most
    of them (the run's own plan, when the run's player stored it here), else from the newest plan holding the
    pair with that technique."""
    plans = []
    for pid, plan in dj.execute("SELECT plan_id, plan FROM dj_plans ORDER BY created_at DESC"):
        tr = json.loads(plan).get("tracks") or []
        plans.append((pid, {(A["track_id"], B["track_id"], (A.get("transition") or {}).get("technique")): (A, B) for A, B in zip(tr, tr[1:])}))
    out, missing = [], []
    for p in paths:
        rep = json.load(open(p))
        label = rep["run"].get("label") or os.path.basename(os.path.dirname(p))
        want = [(t["n"], t["out_track"], t["in_track"], t["technique"], t["pass"], t.get("reasons")) for t in rep["transitions"]]
        keys = {(a, b, tech) for _, a, b, tech, _, _ in want}
        best = max(plans, key=lambda pl: len(keys & set(pl[1])))
        for n, a, b, tech, ok, why in want:
            src = best if (a, b, tech) in best[1] else next((pl for pl in plans if (a, b, tech) in pl[1]), None)
            if not src:
                missing.append(f"{label}:{n} {a}-{b} {tech}")
                continue
            A, B = src[1][(a, b, tech)]
            out.append({"key": f"{label}:{n}", "set": label, "text": label, "n": n, "technique": tech, "out": a, "in": b,
                        "tracks": [A, B], "from_plan": src[0], "run_plan": src is best,
                        "realtime": {"pass": ok, "reasons": why}})
        print(f"{label}: run plan {best[0]} holds {len(keys & set(best[1]))} of {len(keys)} pairs")
    return out, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier0", default="")
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sets", default="")
    ap.add_argument("--max-mixes", type=int, default=0)
    ap.add_argument("--pairs-from", nargs="*", default=[])
    ap.add_argument("--only", default="", help="bundle only these mix keys (set:n,...), as render.py --only")
    a = ap.parse_args()
    dj = sqlite3.connect(f"file:{a.data}/dj/dj.db?mode=ro", uri=True)
    lib = sqlite3.connect(f"file:{a.data}/library.db?mode=ro", uri=True)
    pairs, missing = [], []
    if a.tier0:
        t0 = json.load(open(a.tier0))
        for s in t0["sets"]:
            if s.get("error") or (a.sets and s["name"] not in a.sets.split(",")):
                continue
            pairs += pairs_from_plan(s["name"], s["text"], s["plan"]["tracks"], a.max_mixes)
    if a.pairs_from:
        got, missing = pairs_from_reports(a.pairs_from, dj)
        pairs += got
    if a.only:
        pairs = [p for p in pairs if p["key"] in set(a.only.split(","))]
    os.makedirs(f"{a.out}/audio", exist_ok=True)
    os.makedirs(f"{a.out}/grids", exist_ok=True)
    tids = set()
    for p in pairs:
        p["tids"] = sorted({p["out"], p["in"]} | layer_ids(p["tracks"][0]) | layer_ids(p["tracks"][1]))
        tids |= set(p["tids"])
    size = 0
    for t in sorted(tids):
        dst = f"{a.out}/audio/{t}.bin"
        if not os.path.exists(dst):
            root, rel = lib.execute("SELECT root, relpath FROM tracks WHERE id=?", (t,)).fetchone()
            shutil.copyfile(os.path.join(ROOTS.get(root, root), rel), dst)
        size += os.path.getsize(dst)
        row = dj.execute("SELECT data, analyzed_at FROM analysis WHERE track_id=?", (t,)).fetchone()
        with open(f"{a.out}/grids/{t}.json", "w") as f:
            json.dump({**json.loads(row[0]), "track_id": t, "analyzed_at": row[1]}, f)
    if not os.path.exists(f"{a.out}/hooks") and os.path.isdir(f"{a.data}/dj/hooks"):
        shutil.copytree(f"{a.data}/dj/hooks", f"{a.out}/hooks")
    with open(f"{a.out}/pairs.json", "w") as f:
        json.dump(pairs, f)
    print(f"bundle: {len(pairs)} pairs, {len(tids)} tracks, {size / 2**20:.0f} MB audio; missing {len(missing)}: {missing[:20]}")


if __name__ == "__main__":
    main()
