"""streamtest: what each starve was (test only). python3 analyze.py <run dir with raw.json [host.txt]>
For every slip of the view's starve detector (replayed in the probe, timestamped): the main-thread stall around
it, whether the output clock really lost time (getOutputTimestamp), the track fetches/decodes/worklet feeds near
it, and the host's CPU in that second."""
import json
import os
import sys

d = sys.argv[1]
r = json.load(open(os.path.join(d, "raw.json")))
to = r.get("timeOrigin") or 0
host = []
hp = os.path.join(d, "host.txt")
if os.path.exists(hp):
    prev = None
    for line in open(hp):
        p = line.split()
        if len(p) < 6:
            continue
        t, load, vals = float(p[0]), float(p[1]), [int(x) for x in p[3:]]
        idle, tot = vals[3] + vals[4], sum(vals)
        if prev:
            busy = 1 - (idle - prev[1]) / max(1, tot - prev[2])
            host.append((t * 1000, load, round(100 * busy)))
        prev = (t, idle, tot)


def host_at(t):
    w = [h for h in host if abs(h[0] - (to + t)) <= 1500]
    return (max(x[2] for x in w), max(x[1] for x in w)) if w else (None, None)


def near(lst, t, w):
    return [x for x in lst if x["t0"] - w <= t <= (x.get("t1") or x["t0"]) + w]


ots = r["ots"]
rows = []
for s in r.get("slips", []):
    t = s["t"]
    st = [x for x in r["stalls"] if t - 400 <= x["t"] <= t + 150]
    b = [o[1] for o in ots if t - 2000 <= o[0] < t - 200]
    a = [o[1] for o in ots if t + 200 <= o[0] < t + 2000]
    real = round(sorted(a)[len(a) // 2] - sorted(b)[len(b) // 2]) if len(a) > 2 and len(b) > 2 else None
    dec = [x for x in r["decodes"] if x["t0"] - 500 <= t <= x["t1"] + 1500]
    fet = [x for x in r["fetches"] if x["t0"] <= t <= (x.get("t1") or 1e12) + 1500]
    feed = [x for x in r.get("marks", []) if x.get("kind") == "feed" and x["t0"] - 500 <= t <= (x.get("t1") or x["t0"] + 30000) + 1500]
    cpu, load = host_at(t)
    rows.append({"t_s": round(t / 1000, 1), "slip_ms": s["ms"], "main_stall_ms": max((x["ms"] for x in st), default=0),
                 "output_lost_ms": real, "decoding": len(dec), "fetching": len(fet), "feeding": len(feed),
                 "host_cpu_pct": cpu, "load": load, "what": s.get("what")})
for x in rows:
    print(json.dumps(x))
n = len(rows)
print(json.dumps({"slips": n, "with_main_stall": sum(1 for x in rows if x["main_stall_ms"] >= 0.6 * x["slip_ms"]),
                  "output_really_lost": sum(1 for x in rows if (x["output_lost_ms"] or 0) >= 20),
                  "near_decode": sum(1 for x in rows if x["decoding"]), "near_feed": sum(1 for x in rows if x["feeding"]),
                  "host_cpu_ge_90": sum(1 for x in rows if (x["host_cpu_pct"] or 0) >= 90)}))
