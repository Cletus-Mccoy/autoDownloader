"""Tier 2: the player's own 'starve' and 'gap' events, counted from a lagscope recording.

    python tier2_events.py RUN_DIR [--label NAME]   (RUN_DIR: lagscope's out dir with raw.json + report.json, KEEP=1)

lagscope blocks the page's event posts (a measuring run never teaches the learner), so the dj_events the
view would send are re-made here exactly as dj_view.js watchSound makes them, from the probe's tick log
(each tick: the AudioContext clock and performance.now()):
  starve  the audio clock fell behind the wall clock by more than SLIP_MS within one WATCH_MS step
          (the output went silent), at most one event per WATCH_EVERY_MS, slips in between add up
  gap     the page's main thread did not run for more than GAP_MS + WATCH_MS
Prints one JSON line: the events, plus lagscope's acceptance of the mixes in the window.
"""

import argparse
import json
import os

WATCH_MS, SLIP_MS, GAP_MS, WATCH_EVERY_MS, WATCH_MAX = 100, 50, 250, 5000, 60      # dj_view.js


def view_events(raw):
    ticks = [r for r in raw.get("ticks") or [] if r[0] is not None and r[1] is not None]
    starts = [e["wall"] for e in raw.get("events") or [] if e.get("type") == "track_start" and e.get("wall") is not None]
    if not ticks or not starts:
        return []
    out, watch, sent = [], {"drift": None, "starve": None, "gap": None, "last": None}, 0
    k, now = 0, starts[0]
    end = ticks[-1][1]
    while now <= end:                     # watchSound's timer, every WATCH_MS of wall time
        while k + 1 < len(ticks) and ticks[k + 1][1] <= now:
            k += 1
        t, wall = ticks[k][0], ticks[k][1]
        if watch["last"] is not None:
            dt = wall - watch["last"]
        else:
            dt = WATCH_MS
        # the timer ran at the last tick before `now`: what it saw then
        drift = wall / 1000.0 - t
        slip = 0.0 if watch["drift"] is None else (drift - watch["drift"]) * 1000
        watch["drift"] = drift
        if watch["last"] is not None and wall != watch["last"]:
            if slip > SLIP_MS:
                w = watch["starve"] or {"ms": 0.0, "n": 0, "since": wall}
                w["ms"] += slip; w["n"] += 1; watch["starve"] = w
            if dt > GAP_MS + WATCH_MS:
                w = watch["gap"] or {"ms": 0.0, "n": 0, "since": wall}
                w["ms"] = max(w["ms"], dt - WATCH_MS); w["n"] += 1; watch["gap"] = w
        watch["last"] = wall
        for typ in ("starve", "gap"):
            w = watch[typ]
            if not w or (wall - w["since"] < WATCH_EVERY_MS and sent):
                continue
            watch[typ] = None
            if sent >= WATCH_MAX:
                continue
            sent += 1
            out.append({"type": typ, "ms": round(w["ms"]), "n": w["n"], "at_s": round((w["since"] - starts[0]) / 1000, 1)})
        now += WATCH_MS
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    raw = json.load(open(os.path.join(a.run, "raw.json")))
    rep = json.load(open(os.path.join(a.run, "report.json"))) if os.path.exists(os.path.join(a.run, "report.json")) else {"transitions": [], "run": {}}
    evs = view_events(raw)
    tr = rep.get("transitions") or []
    run = rep.get("run") or {}
    res = {"label": a.label, "play_s": raw.get("play_seconds"),
           "starve": sum(1 for e in evs if e["type"] == "starve"), "starve_ms": sum(e["ms"] for e in evs if e["type"] == "starve"),
           "gap": sum(1 for e in evs if e["type"] == "gap"), "gap_ms_max": max([e["ms"] for e in evs if e["type"] == "gap"], default=0),
           "events": evs[:40],
           "mixes": len(tr), "mixes_pass": sum(1 for t in tr if t.get("pass")),
           "fails": [f"{t['n']} {t['technique']} {t['out_track']}->{t['in_track']}: {'; '.join(t.get('reasons') or [])}" for t in tr if not t.get("pass")],
           "stalls": run.get("stalls_total"), "starved_sound": sum(len(t.get("starved") or []) for t in tr),
           "master_gaps": sum(len(t.get("master_gaps") or []) for t in tr),
           "ttfb_ms": run.get("ttfb_ms"), "mbit_s": run.get("mbit_s"), "track_load_ms": (run.get("perf") or {}).get("track_load_ms"),
           "console": [c for c in run.get("console") or [] if "error" in c.lower()][:5]}
    print(json.dumps(res))


if __name__ == "__main__":
    main()
