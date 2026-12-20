"""Technique shares of planned sets on a real library (read-only).

    python -m dj.tools.plan_stats --library /data/library.db --store /data/dj/dj.db \
        --seeds 1 2 3 "deep house dinner 90 min" "techno warehouse 2h"

Copies both databases to a temp folder first (the originals may be mounted
read-only, in WAL mode), plans each event text with the neutral learner (no
local listening) and prints, per text: transitions, the share of each technique,
the share beat-matched, and the share per rulebook style. Writes nothing back.
"""
import argparse
import collections
import os
import shutil
import tempfile

from dj import planner, rulebook

TEXTS = ("afternoon coding disco funky 1h uptempo", "deep house dinner 90 min", "techno warehouse 2h",
         "industrial hard techno fast mixing 1h", "hip hop party 1h", "drum and bass 1h", "trance night 1h",
         "sunday morning jazz 1h", "classical dinner 90 min", "rock party 1h", "latin reggaeton night 1h",
         "country road trip 1h", "mixed genre party 2h")


def why_no_grid(a, b, by_id):
    """Why a transition is not beat-matched: 'tempo' (over 6% on either view),
    'confidence' (a downbeat confidence under 0.5), else 'grid/accent' (irregular
    beats in a window, no room, or a style accent picked on purpose)."""
    out, inc = by_id[a["track_id"]], by_id[b["track_id"]]
    gap = planner.tempo_gap(planner.work_bpm(out), planner.work_bpm(inc))
    direct = abs(inc["bpm"] - out["bpm"]) / out["bpm"] * 100
    if max(gap, direct) > rulebook.MAX_GAP:
        return "tempo"
    if min(out.get("downbeat_confidence") or 0, inc.get("downbeat_confidence") or 0) < rulebook.MIN_CONF:
        return "confidence"
    return "grid/accent"


def stats(text, library, store, seeds):
    techniques, styles, why, n = collections.Counter(), collections.Counter(), collections.Counter(), 0
    full = tracks_total = 0
    by_id = {t["track_id"]: t for t in planner.load_pool(library, store)}
    for seed in seeds:
        result = planner.plan(text, library, store, llm=False, seed=seed)
        tracks = result["tracks"]
        tracks_total += len(tracks)
        full += sum(1 for t in tracks if rulebook.play_rule(rulebook.track_style(t["playlist"], t["bpm"])) == "full")
        for a, b in zip(tracks, tracks[1:]):
            tr = a["transition"]
            techniques[tr["technique"]] += 1
            hard = bool(planner.phase_at(result["event"], a["set_time"]).get("hard"))
            style = rulebook.pair_style(rulebook.track_style(a["playlist"], a["bpm"]),
                                        rulebook.track_style(b["playlist"], b["bpm"]), hard)
            styles[style] += 1
            if tr["technique"] not in planner.BEAT_MATCHED:
                why[why_no_grid(a, b, by_id)] += 1
            n += 1
    return n, techniques, styles, why, (full, tracks_total)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("texts", nargs="*")
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp()
    try:
        lib, store = os.path.join(tmp, "library.db"), os.path.join(tmp, "dj.db")
        shutil.copy(args.library, lib)
        shutil.copy(args.store, store)
        total = collections.Counter()
        all_n = 0
        for text in args.texts or TEXTS:
            n, techniques, styles, why, (full, played) = stats(text, lib, store, args.seeds)
            if not n:
                print(f"{text!r}: no transitions")
                continue
            matched = sum(v for k, v in techniques.items() if k in planner.BEAT_MATCHED)
            print(f"{text!r}: {n} transitions, beat-matched {matched / n:.0%}; {full} of {played} tracks played full")
            print("   " + ", ".join(f"{k} {v / n:.0%}" for k, v in techniques.most_common()))
            print("   styles: " + ", ".join(f"{k} {v / n:.0%}" for k, v in styles.most_common()))
            print("   not beat-matched because: " + ", ".join(f"{k} {v / n:.0%}" for k, v in why.most_common()))
            total.update(techniques)
            all_n += n
        if all_n:
            matched = sum(v for k, v in total.items() if k in planner.BEAT_MATCHED)
            print(f"ALL: {all_n} transitions, beat-matched {matched / all_n:.0%}; "
                  + ", ".join(f"{k} {v / all_n:.0%}" for k, v in total.most_common()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
