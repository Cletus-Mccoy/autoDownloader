"""Propose moving misfiled tracks between existing playlists.

Different job from routing. Routing places *new* likes; this re-examines
tracks already filed, and asks which ones sit somewhere that doesn't match how
they sound. Your playlists stay as they are — no merging, no new playlists —
only individual tracks move, so the main distinctions survive.

How a candidate is found: every track gets an out-of-fold prediction, so its
own playlist never trained on it. A track is a candidate when its current
playlist scores badly AND one other playlist scores well. That asymmetry
matters — a track the model is simply unsure about is not evidence of
misfiling, only a track it confidently places elsewhere is.

The honest limit: the model hears audio and nothing else. If a track is in a
playlist because of when you found it or who sent it, the model will call that
a mistake with total confidence. **These are hypotheses, not corrections** —
which is why the blank `action` column means "leave it alone", and why an
unreviewed file moves nothing.

In the `action` column: `m` accepts the suggestion, `r` accepts the runner-up
instead (the second guess is sometimes the better home), `k` records a
rejection, blank leaves the track alone. Marking `k` rather than leaving blank
is worth the keystroke — the accept/reject ratio is what tells you whether the
model reads your taste or misreads it.

Playlists the owner marked as "to sort out" (review.py) are the exception: the
model never learned them, and every song in them is written to the file with
the model's best guesses (`waiting` = 1), however unsure it is.

    plan    writes remodel_review.csv, and a summary of where churn would land
    apply   executes it — dry run unless --execute

Run via: python app/scripts/vibe_remodel.py plan
"""

import argparse
import csv
import datetime
import json
import os

import numpy as np

from ytmusic_auth import headers_to_ytmusic

from . import config, library, model, review, route, sweep
from .moves import move_track

REVIEW_FILE = "remodel_review.csv"
LEDGER_FILE = "moves.jsonl"
FIELDS = ["videoId", "artist", "title", "current", "p_current",
          "suggested", "p_suggested", "runner_up", "p_runner_up", "action", "waiting"]
YES = {"m", "move", "y", "yes", "1", "x"}
RUNNER = {"r", "runner", "2"}
NO = {"k", "keep", "n", "no", "0"}


def find_candidates(X, y, rows, max_current, min_target):
    """Tracks whose own playlist scores badly and another scores well."""
    proba, classes = model.out_of_fold_proba(X, y)
    index = {label: i for i, label in enumerate(classes)}

    candidates = []
    for i, row in enumerate(rows):
        current = row["label"]
        if current not in index:
            continue
        p_current = float(proba[i, index[current]])
        order = np.argsort(-proba[i])
        best = classes[order[0]]
        if best == current:
            continue
        p_best = float(proba[i, order[0]])
        if p_current <= max_current and p_best >= min_target:
            # The runner-up matters for judging: a suggestion at 0.7 with a
            # 0.2 runner-up is a different claim from 0.7 against 0.65.
            runner_up = classes[order[1]] if len(order) > 1 else ""
            p_runner_up = float(proba[i, order[1]]) if len(order) > 1 else 0.0
            candidates.append({
                "videoId": row["videoId"],
                "artist": row.get("artist") or "",
                "title": row.get("title") or "",
                "current": current,
                "p_current": round(p_current, 3),
                "suggested": best,
                "p_suggested": round(p_best, 3),
                "runner_up": runner_up,
                "p_runner_up": round(p_runner_up, 3),
                "action": "",
            })

    candidates.sort(key=lambda c: (-c["p_suggested"], c["p_current"]))
    return candidates


def waiting_candidates(lib, ids, max_new=None):
    """A row for every song in a playlist marked "to sort out", with the two
    playlists the trained model likes best. Songs without a vector are left
    out: the page lists them without a suggestion."""
    songs = {t["videoId"]: t for t in review.waiting(lib, ids)}
    if not songs:
        return []
    songs = list(songs.values())
    print(f"\n{len(songs)} song(s) in playlists marked to sort out")
    bundle, thresholds = route.load_bundle()
    vectors = route.vectors_for(songs, bundle, max_new=max_new)
    _dropped, blocked = route.load_dedupe_blocks()
    placed, unsure = route.decide(vectors, songs, bundle, thresholds, 2, blocked,
                                  never=review.titles(lib, ids))
    rows = []
    for song in placed + unsure:
        first, second = (song["options"] + [{"playlist": "", "confidence": 0.0}])[:2]
        rows.append({
            "videoId": song["videoId"],
            "artist": song.get("artist") or "",
            "title": song.get("title") or "",
            "current": song["current"], "p_current": 0.0,
            "suggested": first["playlist"], "p_suggested": first["confidence"],
            "runner_up": second["playlist"], "p_runner_up": second["confidence"],
            "action": "", "waiting": 1,
        })
    rows.sort(key=lambda r: -r["p_suggested"])
    return rows


def earlier_guesses(path, lib, ids):
    """Last run's rows for songs that are still waiting, so a guess step that
    fails tonight leaves the page as it was."""
    here = {(t["videoId"], t["current"]) for t in review.waiting(lib, ids)}
    marked = review.titles(lib, ids)
    return [r for r in read_review(path) if r.get("waiting")
            and (r["videoId"], r["current"]) in here and r["suggested"] not in marked]


def churn_summary(candidates):
    pairs = {}
    for c in candidates:
        pairs[(c["current"], c["suggested"])] = \
            pairs.get((c["current"], c["suggested"]), 0) + 1
    return sorted(pairs.items(), key=lambda kv: -kv[1])


def write_grouped_report(path, candidates, total):
    """Same proposals grouped by move, for reading rather than editing.

    Judging 119 one-line rows in isolation is hard; seeing "these 5 tracks all
    look like HARD TECH rather than ACID TECH" is a single decision you can
    actually make, and batch-accept in the CSV.
    """
    groups = {}
    for c in candidates:
        groups.setdefault((c["current"], c["suggested"]), []).append(c)

    lines = [f"# Proposed track moves\n",
             f"{len(candidates)} of {total} filed tracks "
             f"({len(candidates) / total:.1%}) sit in a playlist that scores "
             f"badly while another scores well.\n",
             "These are hypotheses from audio alone. Accept them in "
             "`remodel_review.csv` by putting `m` in the `action` column; "
             "blank leaves a track where it is. Nothing here has been "
             "changed on YouTube Music.\n"]

    for (src, dst), items in sorted(groups.items(), key=lambda g: -len(g[1])):
        lines.append(f"\n## {src}  →  {dst}  ({len(items)})\n")
        lines.append("| track | current | suggested | runner-up |")
        lines.append("|---|---|---|---|")
        for c in sorted(items, key=lambda c: -c["p_suggested"]):
            lines.append(f"| {c['artist']} — {c['title']} | {c['p_current']} "
                         f"| **{c['p_suggested']}** | {c['runner_up']} "
                         f"{c['p_runner_up']} |")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def write_review(path, candidates):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(candidates)


def read_review(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def execute(moves, lib, ledger_path):
    """Add to the target playlist, then remove from the source.

    Add first on purpose: if the add fails the track stays where it was, which
    is recoverable. Removing first would risk losing the placement entirely.
    """
    ytmusic = headers_to_ytmusic()
    library.check_auth(ytmusic)

    done = failed = 0
    with open(ledger_path, "a", encoding="utf-8") as ledger:
        for move in moves:
            target, source = move["target"], move["current"]
            video_id = move["videoId"]
            try:
                move_track(ytmusic, lib, video_id, source, target)
            except Exception as e:
                print(f"  ✗ {move['title']}: {e}")
                failed += 1
                continue

            done += 1
            print(f"  ✓ {move['artist']} — {move['title']}: "
                  f"{source} -> {target}")
            ledger.write(json.dumps(
                {**move, "moved_at": datetime.datetime.utcnow().isoformat()},
                ensure_ascii=False) + "\n")

    return done, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "apply"])
    parser.add_argument("--backend", default="effnet")
    parser.add_argument("--exclude", nargs="*", default=["recap", "hotlist"],
                        metavar="SUBSTRING")
    parser.add_argument("--max-current", type=float, default=0.10,
                        help="current playlist must score at or below this "
                             "(default 0.10)")
    parser.add_argument("--min-target", type=float, default=0.60,
                        help="suggested playlist must score at least this "
                             "(default 0.60)")
    parser.add_argument("--execute", action="store_true",
                        help="actually move; without it, apply is a dry run")
    parser.add_argument("--accept-above", type=float, default=None,
                        metavar="P",
                        help="plan only: pre-fill `action` for suggestions at "
                             "or above this confidence. Still review them")
    parser.add_argument("--max-new-audio", type=int, default=None, metavar="N",
                        help="plan only: cap the downloads for songs in "
                             "playlists marked to sort out")
    parser.add_argument("--sensitivity", action="store_true",
                        help="plan only: show how many candidates each "
                             "threshold pair produces, and stop")
    args = parser.parse_args()

    config.ensure_dirs()
    review_path = os.path.join(config.REPORT_DIR, REVIEW_FILE)

    X, y, stats, _sizes = sweep.load_cached(args.backend, args.exclude)
    lib = library.load_library(refresh=False)
    rows, _ = library.labelled_tracks(lib, exclude=args.exclude)

    # Same filter load_cached applied, so rows line up with X row-for-row.
    cache = os.path.join(config.EMBED_DIR, f"{args.backend}.npz")
    with np.load(cache) as data:
        have = set(data.files)
    rows = [r for r in rows if r["videoId"] in have]
    if len(rows) != len(y):
        raise SystemExit(f"row mismatch: {len(rows)} rows vs {len(y)} labels")

    if args.sensitivity:
        targets = (0.4, 0.5, 0.6, 0.7, 0.8)
        print(f"\nCandidates out of {len(rows)} filed tracks.")
        print("Columns: suggested playlist must score at least this.")
        print("Rows: current playlist must score at most this.\n")
        print(f"{'':>11} " + "".join(f"{t:>9.2f}" for t in targets))
        for max_current in (0.02, 0.05, 0.10, 0.20):
            counts = []
            for min_target in targets:
                n = len(find_candidates(X, y, rows, max_current, min_target))
                counts.append(f"{n:>9d}")
            print(f"{max_current:>11.2f} " + "".join(counts))
        print("\nLower `current` and higher `suggested` means fewer, safer "
              "proposals.")
        return

    if args.command == "plan":
        candidates = find_candidates(X, y, rows, args.max_current,
                                     args.min_target)
        if args.accept_above is not None:
            n = 0
            for c in candidates:
                if c["p_suggested"] >= args.accept_above:
                    c["action"] = "m"
                    n += 1
            print(f"Pre-filled `action` for {n} suggestion(s) at or above "
                  f"{args.accept_above}")
        marked = review.load()
        write_review(review_path, earlier_guesses(review_path, lib, marked) + candidates)
        write_grouped_report(
            os.path.join(config.REPORT_DIR, "remodel_review.md"),
            candidates, len(rows))
        print(f"\n{len(candidates)} candidate move(s) out of {len(rows)} "
              f"tracks ({len(candidates) / len(rows):.1%})")
        print(f"Thresholds: current <= {args.max_current}, "
              f"suggested >= {args.min_target}\n")
        print("Where the churn would land:")
        for (src, dst), n in churn_summary(candidates)[:15]:
            print(f"  {n:4d}  {src}  ->  {dst}")
        print(f"\nReview file:     {review_path}")
        print(f"Grouped to read: "
              f"{os.path.join(config.REPORT_DIR, 'remodel_review.md')}")
        print("`action` column:  m = accept suggestion,  r = accept runner-up,"
              "  k = reject,  blank = leave alone")
        print("Marking rejections with 'k' is worth it: the accept/reject "
              "ratio is the diagnostic.")
        # Last, and after the file is written: fetching a waiting song or a
        # missing model must not cost tonight's other proposals.
        waiting = waiting_candidates(lib, marked, args.max_new_audio)
        if waiting:
            write_review(review_path, waiting + candidates)
            print(f"{len(waiting)} of them have a suggestion")
        print("Then: python app/scripts/vibe_remodel.py apply")
        return

    reviewed = read_review(review_path)
    moves, rejected = [], []
    for row in reviewed:
        action = (row.get("action") or "").strip().lower()
        if action in YES:
            moves.append({**row, "target": row["suggested"]})
        elif action in RUNNER:
            # Sometimes the second guess is the right one — Nujabes filed under
            # techno was suggested as hip hop with lo-fi as runner-up, and
            # lo-fi is the better home.
            moves.append({**row, "target": row["runner_up"]})
        elif action in NO:
            rejected.append(row)
    skipped = len(reviewed) - len(moves) - len(rejected)

    # The acceptance rate is the diagnostic this whole exercise exists for:
    # accepting most proposals means the labels were noisy and the model reads
    # the taste correctly; rejecting most means the model is misreading it.
    # Re-measuring accuracy after moving tracks to agree with the model would
    # be circular, so this ratio is the honest signal, not any later score.
    judged = len(moves) + len(rejected)
    if judged:
        print(f"\nOf {judged} proposals you judged, you accepted "
              f"{len(moves)} ({len(moves) / judged:.0%}) and rejected "
              f"{len(rejected)}.")
        if len(moves) / judged >= 0.6:
            print("  -> mostly accepted: the filing had real noise, and the "
                  "model is reading your genre/energy distinctions.")
        elif len(moves) / judged <= 0.3:
            print("  -> mostly rejected: the model is misreading your intent, "
                  "so label noise is not what's limiting accuracy.")

    if not moves:
        print(f"No moves accepted ({skipped} row(s) left blank). "
              "Put 'm' in the `action` column for the ones you want.")
        return

    print(f"\n{len(moves)} move(s) accepted, {skipped} left alone\n")
    for move in moves:
        print(f"  {move['artist']} — {move['title']}")
        print(f"      {move['current']}  ->  {move['target']}  "
              f"(p {move['p_current']} -> {move['p_suggested']})")

    if not args.execute:
        print("\nDRY RUN — nothing changed. Re-run with --execute to apply.")
        return

    ledger_path = os.path.join(config.REPORT_DIR, LEDGER_FILE)
    print()
    done, failed = execute(moves, lib, ledger_path)
    print(f"\nMoved {done}, failed {failed}")
    print(f"Ledger: {ledger_path}")


if __name__ == "__main__":
    main()
