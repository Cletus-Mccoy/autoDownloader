"""Vocal overlap of planned sets on a real library (read-only): the v8 vocal metric.

    python -m dj.tools.vocal_overlap --library /data/library.db --store /data/dj/dj.db \
        --seeds 1 2 --out o.json "hip hop party 1h" "rnb evening"

Per transition (a plan's track i into track i+1): the beats where both records play at
critic.VOCAL_GAIN or more (equal-power and bass-swap gains as the critic hears them) and
both sing (dj/vocal.py, the curves in data/dj/hooks/manifest.json); the beats of a vocal
trick (chop, acapella) while a deck sings at full level; and the beats of an echo tail of a
sung last word over the incoming's vocal. Self-contained on purpose: it measures plans of
an older planner too (the before numbers). Writes nothing back.
"""
import argparse
import collections
import json

from dj import critic, planner, rulebook, vocal

GAIN = 0.5
NO_OVERLAP = set(rulebook.NO_GRID) | {"drop_in"}
ECHO_TAIL_BEATS = {"echo_throw": 4, "echo_out": 8, "reverb_wash": 4}


def _beat(t):
    return float(t.get("bar_seconds") or 2.0) / 4


def overlap(out, inc, tr, start, entry):
    tech, bars = tr.get("technique"), max(1, int(tr.get("bars") or 1))
    swap = float((tr.get("fx") or {}).get("swap_at") or 0.5)
    clash = known = 0
    if tech not in NO_OVERLAP:
        ko, ki = rulebook.bar_index(out, start), rulebook.bar_index(inc, entry)
        looped = tech in ("loop_blend", "loop_bass")
        for i in range(bars):
            go, gi = critic._gains(tech, bars, i, swap)
            t_out = rulebook.bar_time(out, ko - 9 + (i + 1) % 8 if looped else ko + i)     # the loop from its 2nd bar
            t_in = rulebook.bar_time(inc, ki + i)
            for j in range(4):
                so = vocal.sung_at(out, t_out + (j + 0.5) * _beat(out))
                si = vocal.sung_at(inc, t_in + (j + 0.5) * _beat(inc))
                if so is None or si is None:
                    continue
                known += 1
                clash += bool(so and si and go >= GAIN and gi >= GAIN)
    tail = 0
    if tech in ECHO_TAIL_BEATS and vocal.sung_at(out, start - 0.5 * _beat(out)):
        for j in range(ECHO_TAIL_BEATS[tech]):
            tail += bool(vocal.sung_at(inc, entry + (j + 0.5) * _beat(inc)))
    trick = 0
    span = 0 if tech in NO_OVERLAP else bars
    for a in tr.get("tricks") or []:
        if a.get("name") not in ("vocal_chop", "acapella"):
            continue
        for b in range(int(a.get("at_beat") or 0), int(a.get("at_beat") or 0) + int(a.get("beats") or 0)):
            i = b // 4
            go, gi = critic._gains(tech, span, i, swap) if span and i < span else ((0.0, 1.0) if b >= 4 * span else (1.0, 0.0))
            so = vocal.sung_at(out, start + (b + 0.5) * _beat(out)) if go >= GAIN else False
            si = vocal.sung_at(inc, entry + (b + 0.5) * _beat(inc)) if gi >= GAIN else False
            trick += bool(so or si)
    # a line cut: the outgoing sings on both sides of the beat it is taken away (an echo carries it out)
    line_cut = False
    if tech not in ECHO_TAIL_BEATS and tech not in ("loop_blend", "loop_bass"):
        gone = next((i for i in range(span) if critic._gains(tech, span, i, swap)[0] < GAIN), span)
        t = rulebook.bar_time(out, rulebook.bar_index(out, start) + gone) if span else start
        line_cut = bool(vocal.sung_at(out, t - 0.5 * _beat(out)) and vocal.sung_at(out, t + 0.5 * _beat(out)))
    return {"clash": clash, "known": known, "tail": tail, "trick": trick, "line_cut": line_cut}


def measure(text, library, store, seeds, by_id):
    rows = []
    for seed in seeds:
        plan = planner.plan(text, library, store, llm=False, seed=seed)
        tracks = plan["tracks"]
        for a, b in zip(tracks, tracks[1:]):
            out, inc = by_id.get(a["track_id"]), by_id.get(b["track_id"])
            tr = a.get("transition") or {}
            if not out or not inc or not tr:
                continue
            m = overlap(out, inc, tr, float(a["mix_out"]), float(b["play_from"]))
            m.update(seed=seed, out=a["track_id"], inc=b["track_id"], technique=tr.get("technique"),
                     bars=tr.get("bars"), measured=vocal.measured(out) and vocal.measured(inc),
                     style=(plan.get("event") or {}).get("title"), notes=(tr.get("critic") or {}).get("notes"))
            rows.append(m)
    return rows


def summary(rows):
    meas = [r for r in rows if r["measured"]]
    sec = sum(r["clash"] for r in meas)
    return {"transitions": len(rows), "measured": len(meas),
            "with_clash": sum(r["clash"] >= critic.VOCAL_CLASH_BEATS if hasattr(critic, "VOCAL_CLASH_BEATS") else r["clash"] >= 2
                              for r in meas),
            "clash_beats": sec, "clash_beats_max": max((r["clash"] for r in meas), default=0),
            "tail_beats": sum(r["tail"] for r in meas), "trick_beats": sum(r["trick"] for r in meas),
            "line_cuts": sum(r["line_cut"] for r in meas),
            "techniques": dict(collections.Counter(r["technique"] for r in rows).most_common())}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1])
    ap.add_argument("--out")
    ap.add_argument("--curves", help="measure with the curves of this store instead (the planner keeps --store's)")
    ap.add_argument("--ids-only", action="store_true", help="print the track ids of the plans (for vocal_curve)")
    ap.add_argument("texts", nargs="+")
    a = ap.parse_args(argv)
    pool = planner.load_pool(a.library, a.store)
    curves = vocal.load_curves(a.curves or a.store)
    for t in pool:
        t["vocal_curve"] = curves.get(t["track_id"], [])
    by_id = {t["track_id"]: t for t in pool}
    result = {}
    for text in a.texts:
        rows = measure(text, a.library, a.store, a.seeds, by_id)
        result[text] = {"summary": summary(rows), "rows": rows}
        print(text, json.dumps(result[text]["summary"]), flush=True)
    if a.ids_only:
        ids = sorted({i for v in result.values() for r in v["rows"] for i in (r["out"], r["inc"])})
        print("IDS", ",".join(map(str, ids)))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(result, f)


if __name__ == "__main__":
    main()
