"""What the transition critic says about a stored plan, and what it would pick now.

    python -m dj.tools.critique --library /data/library.db --store /data/dj/dj.db \
        --plan p-20261220-1838-99ca [--first 0 --count 3]

Copies both databases first (read-only originals). Per transition of the plan:
the planned move as it was played (judged on today's analysis), the rules-only
choice on today's analysis (critic off), and the choice with the critic.
Writes nothing back.
"""
import argparse
import json
import os
import random
import shutil
import sqlite3
import tempfile

from dj import critic, planner, rulebook


def _bar(track, t):
    return rulebook.bar_index(track, t)


def describe(label, out, inc, tr, start, entry, style=None):
    score, notes = critic.critique(out, inc, tr["technique"], tr["bars"], start, entry,
                                   (tr.get("fx") or {}).get("swap_at", 0.5), style)
    print(f"  {label:<12} {tr['technique']} {tr['bars']}: out {start:7.2f}s (bar {_bar(out, start)}), "
          f"in {entry:6.2f}s (bar {_bar(inc, entry)}) critic {score:+.2f}"
          + (f" shape {tr['shape']}" if tr.get("shape") else ""))
    for n in notes:
        print(f"{'':16}- {n}")


def choose(out, inc, phase, play_from, weight):
    keep = planner.CRITIC_WEIGHT, planner.JUST_DROPPED
    planner.CRITIC_WEIGHT = weight
    planner.JUST_DROPPED = keep[1] if weight else 0.0
    try:
        _, mix_out = planner.mix_points(out, phase)
        return planner.choose_transition(out, inc, planner.NeutralLearner(), random.Random(0), explore_allowed=False,
                                         phase=phase["name"], mix_out=mix_out, play_from=play_from,
                                         hard=bool(phase.get("hard")), phase_energy=phase.get("energy"))
    finally:
        planner.CRITIC_WEIGHT, planner.JUST_DROPPED = keep


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--count", type=int, default=3)
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp()
    try:
        lib, store = os.path.join(tmp, "library.db"), os.path.join(tmp, "dj.db")
        shutil.copy(args.library, lib)
        shutil.copy(args.store, store)
        con = sqlite3.connect(store)
        plan = json.loads(con.execute("SELECT plan FROM dj_plans WHERE plan_id = ?", (args.plan,)).fetchone()[0])
        versions = dict(con.execute("SELECT track_id, json_extract(data, '$.version') FROM analysis"))
        con.close()
        by_id = {t["track_id"]: t for t in planner.load_pool(lib, store)}
        tracks = plan["tracks"]
        for a, b in list(zip(tracks, tracks[1:]))[args.first:args.first + args.count]:
            out, inc = by_id.get(a["track_id"]), by_id.get(b["track_id"])
            if not out or not inc:
                print(f"{a['track_id']} -> {b['track_id']}: not in today's pool")
                continue
            phase = planner.phase_at(plan["event"], a["set_time"])
            print(f"{a['track_id']} {a['title']!r} ({a['bpm']} {a['camelot']}, analysis v{versions.get(a['track_id'])})"
                  f" -> {b['track_id']} {b['title']!r} ({b['bpm']} {b['camelot']}, v{versions.get(b['track_id'])}),"
                  f" phase {phase['name']}")
            style = rulebook.pair_style(planner.track_style(out), planner.track_style(inc), bool(phase.get("hard")))
            describe("as played", out, inc, a["transition"], a["mix_out"], b["play_from"], style)
            for label, weight in (("rules only", 0.0), ("with critic", 1.0)):
                tr = choose(out, inc, phase, a["play_from"], weight)
                describe(label, out, inc, tr, tr["start"], tr["play_from"], style)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
