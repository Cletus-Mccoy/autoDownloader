"""Tier-0 plan check on a copy of the player data (read-only): per text and seed the set's opening,
hard switches (an hour, dry ones), level-fault transitions, vocal clashes and, in the vocal styles
(critic.VOCAL_GENRES), the mid-line switches on measured pairs.

    cd app && python -m dj.tools.plan_check --library /d/library.db --store /d/dj/dj.db 1,2,3 "hip hop party 1h" ...

Mid-line (v8 polish), measured pairs in a vocal style only:
- out: the outgoing is taken away while it sings on the beat before and the beat after (the line is cut;
  outgoing_mid_line, an echo exit counts too unless it is on a 4-bar phrase line; mid_line_out_vo: vocal_overlap's line_cut,
  where an echo exit never counts, the v8 vocals agent's number);
- in: the incoming comes in while it sings on the beat before and the beat after its entry.
`mid_line` counts a transition with either.
"""
import argparse
import collections
import json

from dj import critic, planner, rulebook, vocal
from dj.tools import vocal_overlap as VO


def outgoing_mid_line(out, tech, bars, start, swap_at=0.5):
    """The outgoing sings on the beat before and after the beat it is taken away (the switch, or the bar its
    gain falls under critic.VOCAL_GAIN; not in a loop). Self-contained (mirrors critic._line_points) so it
    measures an older planner's plans too."""
    if tech in ("loop_blend", "loop_bass"):
        return False
    b = float(out.get("bar_seconds") or 2.0) / 4
    span = 0 if (tech in rulebook.NO_GRID or tech == "drop_in") else max(1, int(bars))
    gone = next((i for i in range(span) if critic._gains(tech, span, i, swap_at)[0] < 0.5), span)
    t = rulebook.bar_time(out, rulebook.bar_index(out, start) + gone)
    mid = bool(vocal.sung_at(out, t - 0.5 * b) and vocal.sung_at(out, t + 0.5 * b))
    if mid and tech in ("echo_throw", "echo_out", "reverb_wash"):
        # an echo of the last word on a 4-bar phrase line carries it out (critic.phrase_line, copied here)
        k = rulebook.bar_index(out, t)
        ph = out.get("phrases") or []
        k0 = rulebook.bar_index(out, float(ph[0]) if ph else float(out.get("mix_in") or 0.0))
        mid = not (abs(rulebook.bar_time(out, k) - t) <= 0.05 and (k - k0) % 4 == 0)
    return mid


def incoming_mid_line(inc, entry):
    b = float(inc.get("bar_seconds") or 2.0) / 4
    return bool(vocal.sung_at(inc, entry - 0.5 * b) and vocal.sung_at(inc, entry + 0.5 * b))


def check(plan, by_id):
    tr = plan["tracks"]
    mins = (plan.get("event") or {}).get("minutes") or 60
    hard = dry = lf = clash = meas = vmeas = mid = mid_out = mid_out_vo = mid_in = 0
    faults, mids = [], []
    techs = collections.Counter()
    for i, (a, b) in enumerate(zip(tr, tr[1:])):
        x = a.get("transition") or {}
        tech = x.get("technique")
        techs[tech] += 1
        out, inc = by_id.get(a["track_id"]), by_id.get(b["track_id"])
        if tech in rulebook.HARD_SWITCHES:
            hard += 1
            dry += not (x.get("effects") or x.get("tricks"))
        if not (out and inc and tech):
            continue
        try:
            f = critic.level_faults(out, inc, tech, max(1, int(x.get("bars") or 1)), float(a["mix_out"]),
                                    float(b["play_from"]), float((x.get("fx") or {}).get("swap_at") or 0.5),
                                    tech in ("loop_blend", "loop_bass"))
        except Exception as e:      # noqa: BLE001 - a check tool reports, it does not stop
            f = [("err", str(e))]
        if f:
            lf += 1
            faults.append((i, a["track_id"], b["track_id"], tech, [k[1] for k in f]))
        if vocal.measured(out) and vocal.measured(inc):
            meas += 1
            o = VO.overlap(out, inc, x, float(a["mix_out"]), float(b["play_from"]))
            clash += o["clash"] >= 2
            style = rulebook.pair_style(planner.track_style(out), planner.track_style(inc))
            if style in critic.VOCAL_GENRES:
                vmeas += 1
                mi = incoming_mid_line(inc, float(b["play_from"]))
                # strict: an echo exit thrown mid-line counts too (critic.line_faults); vo: vocal_overlap's line_cut
                mo = outgoing_mid_line(out, tech, x.get("bars") or 1, float(a["mix_out"]),
                                       float((x.get("fx") or {}).get("swap_at") or 0.5))
                mid_out += mo
                mid_out_vo += o["line_cut"]
                mid_in += mi
                if mo or mi:
                    mid += 1
                    mids.append((i, a["track_id"], b["track_id"], tech, "out" if mo else "", "in" if mi else "",
                                 ((x.get("critic") or {}).get("notes") or [])[:4]))
    return {"tracks": len(tr), "open_at": round(float(tr[0].get("play_from") or 0), 2) if tr else None,
            "hard": hard, "hard_per_h": round(hard * 60 / mins, 1), "dry": dry, "level_fault_transitions": lf,
            "vocal_measured": meas, "vocal_clash": clash, "vocal_style_measured": vmeas, "mid_line": mid,
            "mid_line_out": mid_out, "mid_line_out_vo": mid_out_vo, "mid_line_in": mid_in,
            "mid_line_pct": round(100.0 * mid / vmeas, 1) if vmeas else None,
            "top": techs.most_common(6), "faults": faults[:6], "mids": mids[:8]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", default="/d/library.db")
    ap.add_argument("--store", default="/d/dj/dj.db")
    ap.add_argument("seeds")
    ap.add_argument("texts", nargs="+")
    a = ap.parse_args(argv)
    pool = planner.load_pool(a.library, a.store)
    curves = vocal.load_curves(a.store)
    for t in pool:
        t["vocal_curve"] = curves.get(t["track_id"], [])
    by_id = {t["track_id"]: t for t in pool}
    for text in a.texts:
        for seed in (int(s) for s in a.seeds.split(",")):
            p = planner.plan(text, a.library, a.store, llm=False, seed=seed)
            print(json.dumps(dict({"text": text, "seed": seed}, **check(p, by_id))), flush=True)


if __name__ == "__main__":
    main()
