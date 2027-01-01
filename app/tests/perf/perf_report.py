"""perf-report.md from one perf.sh run (standard library only, runs on the host).

    python3 perf_report.py --dir /tmp/djpro-perf-... [--mode full]

Reads the phases' lagscope report.json files (<phase>.json), phases.txt
(name, start, end), host.txt (perf_sampler.sh) and requests.txt (the
player's request log over the run). Writes Markdown to stdout: a short table
in plain words for the listener, then the details per phase and for the host.
"""

import argparse
import glob
import json
import os
import re
import statistics as st
from collections import Counter, defaultdict


def num(s):
    m = re.match(r"([\d.]+)\s*([KMG]i?B|B|kB)?", s.strip())
    if not m:
        return 0.0
    v = float(m.group(1))
    u = (m.group(2) or "B").replace("i", "")
    return v * {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9}.get(u, 1)


def host(path, phases):
    """Per container and per phase: CPU % (of one core), memory, network out; the host's load, CPU busy, free memory."""
    cont = defaultdict(list)          # name -> [(ts, cpu, mem_bytes, tx_bytes)]
    hrows = []                        # (ts, load1, busy_jiffies, total_jiffies, memavail_kb)
    if not os.path.exists(path):
        return {}, []
    for ln in open(path, errors="replace"):
        p = ln.split()
        if not p:
            continue
        if p[0] == "H" and len(p) >= 8:
            try:
                cpu = [int(x) for x in p[6:16] if x.isdigit()]
                idle = cpu[3] + (cpu[4] if len(cpu) > 4 else 0)
                hrows.append((int(p[1]), float(p[2]), sum(cpu) - idle, sum(cpu), int(p[p.index("MEMAVAIL") + 1])))
            except (ValueError, IndexError):
                pass
        elif p[0] == "S":
            try:
                ts = int(p[1])
                name, cpu, mem, netio = " ".join(p[2:]).split("|")
                cont[name].append((ts, float(cpu.strip("%") or 0), num(mem.split("/")[0]), num(netio.split("/")[1])))
            except (ValueError, IndexError):
                pass
    return cont, hrows


def summarize(rows, t0, t1):
    r = [x for x in rows if t0 <= x[0] <= t1]
    if not r:
        return None
    cpu = [x[1] for x in r]
    return {"cpu_avg": round(st.mean(cpu), 1), "cpu_max": round(max(cpu), 1), "mem_max_mb": round(max(x[2] for x in r) / 1e6),
            "tx_mb": round((r[-1][3] - r[0][3]) / 1e6, 1), "seconds": r[-1][0] - r[0][0]}


def host_summary(hrows, t0, t1):
    r = [x for x in hrows if t0 <= x[0] <= t1]
    if len(r) < 2:
        return None
    busy = (r[-1][2] - r[0][2]) / max(1, r[-1][3] - r[0][3])
    return {"load_avg": round(st.mean(x[1] for x in r), 1), "load_max": round(max(x[1] for x in r), 1),
            "cpu_busy_pct": round(100 * busy, 1), "mem_free_min_gb": round(min(x[4] for x in r) / 1e6, 1)}


def perform_rows(reps, cl, fmt, builds=None):
    """B9's rows (dj-perform-contract.md 6): layer lock, FX sync, tails, clipping, ticks, browser cost, the plans."""
    P = {n: r.get("perform") or {} for n, r in reps.items()}
    if not any(P.values()):
        return []
    L = []
    lk = [l for p in P.values() for l in (p.get("layer_lock") or []) if isinstance(l, dict) and "pass" in l]
    if lk:
        meds = [abs(l["offset"]["median_ms"]) for l in lk]
        mx = [l["offset"]["max_abs_ms"] for l in lk]
        dr = [abs(l.get("drift_ms_per_32_bars") or 0) for l in lk]
        L.append(f"| Third and fourth deck in time with the main deck | {sum(1 for l in lk if l['pass'])} of {len(lk)} layers locked; "
                 f"typical {round(st.median(meds), 2)} ms, worst beat {max(mx)} ms, drift {max(dr)} ms per 32 bars | median <= 1, max <= 2, drift <= 0.5 ms |")
    else:
        L.append("| Third and fourth deck in time with the main deck | no layer measured | median <= 1, max <= 2 ms |")
    fx = [f for p in P.values() for f in (p.get("fx") or []) if isinstance(f, dict)]
    sync = [abs(f["repeat_error_ms"]) for f in fx if f.get("repeat_error_ms") is not None] + \
           [f["gate_edges"]["max_abs_ms"] for f in fx if (f.get("gate_edges") or {}).get("n")]
    if sync:
        s = sorted(sync)
        L.append(f"| Echo repeats and gate cuts on the beat | p90 {s[int(0.9 * (len(s) - 1))]} ms, worst {max(s)} ms over {len(s)} effects | p90 <= 1, max <= 2 ms |")
    L.append(f"| Effects with a fault (tail too long, over a vocal, bass over a kick, level jump, squash) | "
             f"{sum(1 for f in fx if f.get('fails'))} of {len(fx)} | 0 |")
    clip = [(n, p.get("clipping") or {}) for n, p in P.items()]
    over = sum((c.get("out") or {}).get("over_0999", 0) for _, c in clip)
    mi = [(c.get("masterIn") or {}).get("max_dbfs") for _, c in clip if (c.get("masterIn") or {}).get("max_dbfs") is not None]
    L.append(f"| Clipping | {over} blocks above 0.999 at the output; mixer bus peak {fmt(max(mi) if mi else None, ' dBFS')} | 0; <= -1 dBFS |")
    tk = [p.get("ticks") or {} for p in P.values()]
    rt = [t["rack_tick_p99_ms"] for t in tk if t.get("rack_tick_p99_ms") is not None]
    lt = [t["layers_tick_p99_ms"] for t in tk if t.get("layers_tick_p99_ms") is not None]
    pe = sum(t.get("plugin_errors") or 0 for t in tk)
    L.append(f"| Engine work per tick (FX rack / layers, p99) | {fmt(max(rt) if rt else None, ' ms')} / {fmt(max(lt) if lt else None, ' ms')}; plugin errors {pe} | <= 2 ms; 0 |")
    b, q = cl.get("b-strip-techno") or {}, cl.get("q-techno") or {}
    if b.get("cpu_pct_total") and q.get("cpu_pct_total"):
        ratio = round(q["cpu_pct_total"] / b["cpu_pct_total"], 2)
        L.append(f"| Browser CPU with every deck and effect vs plain 2 decks | {ratio}x ({q['cpu_pct_total']}% vs {b['cpu_pct_total']}%) | <= 1.5x |")
    mem = [(c.get("tab_rss_mb") or {}).get("max") for n, c in cl.items() if n.startswith("q-") and c]
    mem = [m for m in mem if m]
    base = (b.get("tab_rss_mb") or {}).get("max")
    if mem:
        L.append(f"| Tab memory with the extra decks (renderer processes) | {max(mem)} MB at most (plain 2 decks: {fmt(base, ' MB')}) | <= 1500 MB |")
    for ref, mine in (("r-ref-techno", "b-strip-techno"), ("r-ref-house", "b-strip-house")):
        if ref in reps and mine in reps:
            a_, b_ = reps[ref]["run"].get("summary") or {}, reps[mine]["run"].get("summary") or {}
            if a_.get("kick_med_ms_median") is not None and b_.get("kick_med_ms_median") is not None:
                d1 = round(b_["kick_med_ms_median"] - a_["kick_med_ms_median"], 2)
                d2 = round(b_["kick_max_ms_max"] - a_["kick_max_ms_max"], 2)
                L.append(f"| 2-deck timing vs before ({ref[6:]}) | median {d1:+} ms, worst {d2:+} ms | each <= +0.3 ms |")
    for n, p in P.items():
        pl = p.get("plan") or {}
        if not pl or "error" in pl or not n.startswith("q-"):
            continue
        ph = pl.get("per_hour") or {}
        off = [f"{k} {ph.get(k, 0)}/h ({v})" for k, v in (pl.get("vs_target") or {}).items() if v != "in"]
        L.append(f"| What the DJ did in {n[2:]} ({pl.get('style')}, build {(builds or {}).get(n, '?')}) | "
                 f"{', '.join(f'{k} {v}' for k, v in ph.items() if v)}; double drops {pl.get('double_drops')}, scratches {pl.get('scratches')}, "
                 f"key shifts {pl.get('key_shifts')}, jumps {pl.get('jumps')}; top family {pl.get('largest_family')} {pl.get('largest_family_share')}; "
                 f"repeats in a row {pl.get('effect_repeats_in_a_row')} | inside the style's range{'; outside: ' + ', '.join(off) if off else ''} |")
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--mode", default="full")
    ap.add_argument("--player", default="djviz-test")
    a = ap.parse_args()
    D = a.dir
    phases = []
    if os.path.exists(os.path.join(D, "phases.txt")):
        for ln in open(os.path.join(D, "phases.txt")):
            n, t0, t1 = ln.split()
            phases.append((n, int(t0), int(t1)))
    reps = {}
    for n, _, _ in phases:
        f = os.path.join(D, n + ".json")
        if os.path.exists(f):
            reps[n] = json.load(open(f))
    cont, hrows = host(os.path.join(D, "host.txt"), phases)
    builds = {}
    if os.path.exists(os.path.join(D, "builds.txt")):
        for ln in open(os.path.join(D, "builds.txt")):
            if len(ln.split()) >= 2:
                builds[ln.split()[0]] = ln.split()[1]

    # ── quality over every quality phase ──
    q = [t for n, r in reps.items() if n.startswith("q-") for t in r["transitions"]]
    meds = [t["kick_med_ms"] for t in q if t.get("kick_med_ms") is not None]
    maxs = [t["kick_max_ms"] for t in q if t.get("kick_max_ms") is not None]
    drifts = [abs(t["drift_ms"]) for t in q if t.get("drift_ms") is not None]
    steps = [t for t in q if any("step" in x or "hole" in x or "gap" in x for x in t.get("reasons") or [])]
    stalls = sum(len(t.get("stalls_heard") or []) for t in q)
    passed = sum(1 for t in q if t.get("pass"))
    methods = Counter(t.get("kick_method", "?") for t in q)
    tricks = Counter()
    for n, r in reps.items():
        for k, v in (r["run"].get("perf", {}).get("tricks") or {}).items():
            tricks[k] += v
    first = [r["run"]["perf"].get("start_to_first_sound_s") for r in reps.values() if r["run"].get("perf", {}).get("start_to_first_sound_s") is not None]
    loads = [r["run"]["perf"]["track_load_ms"]["median"] for r in reps.values() if r["run"].get("perf", {}).get("track_load_ms")]
    plans = [ms for r in reps.values() for ms in (r["run"].get("perf", {}).get("plan_ms") or [])]
    mbh = [r["run"]["perf"].get("stream_mb_per_hour") for r in reps.values() if r["run"].get("perf", {}).get("stream_mb_per_hour")]

    # ── load: server (djviz-test), host, browser (runner containers) per load phase ──
    srv, hst, brw = {}, {}, {}
    for n, t0, t1 in phases:
        srv[n] = summarize(cont.get(a.player, []), t0, t1)
        hst[n] = host_summary(hrows, t0, t1)
        runner = [rows for name, rows in cont.items() if name.startswith("djpro-lagscope-")]
        rr = [x for rows in runner for x in rows if t0 <= x[0] <= t1]
        brw[n] = summarize(sorted(rr), t0, t1) if rr else None
    allsrv = [s for s in srv.values() if s]
    cl = {n: r["run"].get("perf", {}).get("client") or {} for n, r in reps.items()}

    def fmt(v, unit="", dflt="-"):
        return dflt if v is None else f"{v}{unit}"

    L = ["# Resident DJ: how good, and what it costs", "",
         f"Run mode {a.mode}; phases: {', '.join(n for n, _, _ in phases)}.", "",
         "## For the listener", "",
         "| What | Result | Goal |", "|---|---|---|"]
    L.append(f"| Kicks together in a mix (half the beats are closer than this) | "
             f"{fmt(round(st.median(meds), 1) if meds else None, ' ms')} typical, worst mix {fmt(max(meds) if meds else None, ' ms')} | under 5 ms |")
    L.append(f"| Worst single beat | {fmt(max(maxs) if maxs else None, ' ms')} | under 10 ms |")
    L.append(f"| Beats sliding apart during a mix | worst {fmt(max(drifts) if drifts else None, ' ms')} | under 10 ms |")
    L.append(f"| Mixes with a sudden volume or bass jump, a hole or silence | {len(steps)} of {len(q)} | 0 |")
    L.append(f"| Hiccups while you hear a deck (stalls) | {stalls} | 0 |")
    L.append(f"| Mixes that pass every check | {passed} of {len(q)} | all |")
    L.append(f"| Tricks heard | {', '.join(f'{k} {v}x' for k, v in tricks.most_common()) or 'none'} | some, where they fit |")
    L.append(f"| From Start to the first sound | {fmt(round(st.median(first), 1) if first else None, ' s')} | a few seconds |")
    L.append(f"| Loading the next track | {fmt(round(st.median(loads) / 1000, 1) if loads else None, ' s')} typical | well before the mix |")
    L.append(f"| Planning a set | {fmt(round(st.median(plans) / 1000, 1) if plans else None, ' s')} typical, slowest {fmt(round(max(plans) / 1000, 1) if plans else None, ' s')} | under 10 s |")
    if allsrv:
        L.append(f"| Server work while playing ({a.player}, 100% = one core) | {round(st.mean(s['cpu_avg'] for s in allsrv))}% on average, "
                 f"peak {round(max(s['cpu_max'] for s in allsrv))}%, memory {max(s['mem_max_mb'] for s in allsrv)} MB | small |")
    hs = [h for h in hst.values() if h]
    if hs:
        L.append(f"| The test host as a whole meanwhile | load {round(st.mean(h['load_avg'] for h in hs), 1)} (4 cores), CPU busy "
                 f"{round(st.mean(h['cpu_busy_pct'] for h in hs))}%, free memory at least {min(h['mem_free_min_gb'] for h in hs)} GB | room to spare |")
    mbt = [r["run"]["perf"].get("stream_mb_per_track") for r in reps.values() if r["run"].get("perf", {}).get("stream_mb_per_track")]
    L.append(f"| Music sent to the browser | {fmt(round(st.median(mbt), 1) if mbt else None, ' MB per track')} (whole file per track; "
             f"about 15 tracks an hour in a normal set) | |")
    for n, label in (("l-visuals-off", "visuals off"), ("l-visuals-auto", "visuals Auto"), ("l-visuals-studio", "visuals Studio"),
                     ("l-decks-view", "decks view"), ("l-rainer-path", "your way in (http, visuals + decks)")):
        c = cl.get(n)
        if c:
            L.append(f"| Browser with {label} | CPU {fmt(c.get('cpu_pct_total'), '%')}, {fmt(c.get('fps'))} frames/s (worst {fmt(c.get('fps_worst_10s'))}), "
                     f"browser memory {fmt((c.get('browser_rss_mb') or {}).get('max'), ' MB')} (JS heap {fmt((c.get('heap_mb') or {}).get('max'), ' MB')}) | smooth, steady |")
            if c.get("rss_slope_mb_per_track") is not None:
                L.append(f"| Memory growth per track ({label}) | {c['rss_slope_mb_per_track']} MB | about 0 (no leak) |")
    L += perform_rows(reps, cl, fmt, builds)
    L += ["", f"Kick offsets measured with: {', '.join(f'{k} ({v})' for k, v in methods.items())}.", "",
          "## Details", ""]
    for n, t0, t1 in phases:
        r = reps.get(n)
        L.append(f"### {n} ({t1 - t0} s, build {builds.get(n, '?')})")
        if not r:
            L += ["no report (see its log)", ""]
            continue
        run = r["run"]
        s = run.get("summary") or {}
        L.append(f"- acceptance: {s.get('pass', 0)}/{s.get('transitions', 0)} pass, kick median of medians {s.get('kick_med_ms_median')} ms, "
                 f"worst beat {s.get('kick_max_ms_max')} ms, worst drift {s.get('drift_abs_ms_max')} ms, stalls {s.get('stalls')}")
        L.append(f"- perf: {json.dumps(run.get('perf'), default=str)[:900]}")
        L.append(f"- server: {srv.get(n)}; host: {hst.get(n)}; browser container: {brw.get(n)}")
        for t in r["transitions"]:
            L.append(f"  - {t['n']} {t['technique']} {t['out_track']}->{t['in_track']}: {'PASS' if t.get('pass') else 'FAIL'} "
                     f"{'; '.join(t.get('reasons') or [])}")
        L.append("")
    req = os.path.join(D, "requests.txt")
    if os.path.exists(req):
        c = Counter(re.sub(r"/\d+", "/<id>", " ".join(ln.split()[1:3])) + f"  (from {ln.split()[0]})" for ln in open(req) if len(ln.split()) >= 3)
        dur = max(1, (phases[-1][2] - phases[0][1]) if phases else 1)
        L += ["### Player requests over the run (per minute)", ""] + [f"- {k}: {v} ({v * 60 / dur:.1f}/min)" for k, v in c.most_common(15)] + [""]
    top = sorted(((st.mean(x[1] for x in rows), n) for n, rows in cont.items() if rows), reverse=True)[:12]
    if top:
        L += ["### Busiest containers on the host over the run (CPU % of one core, average)", ""] + [f"- {n}: {v:.0f}%" for v, n in top] + [""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
