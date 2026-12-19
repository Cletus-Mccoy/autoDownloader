"""Entrypoint: rebuild what the Resident DJ learned from its sets (see dj/learning.py).

    python app/scripts/dj_learn.py              # rebuild the scores, note what changed, drop old unplayed plans (nightly)
    python app/scripts/dj_learn.py --recheck    # also redo the self-check of every played mix
    python app/scripts/dj_learn.py --summary    # print the "what I learned" sentences, change nothing

Reads and writes only data/dj/dj.db (tables dj_*). Safe to run any number of
times: the scores are recomputed from the stored events, never added to.
"""

import argparse
import os
import sys

from dj.learning import Learner
from dj.store import default_path

DATA_DIR = os.getenv("DATA_DIR", "/app/data")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--recheck", action="store_true", help="redo the self-check of every played mix")
    parser.add_argument("--summary", action="store_true", help="print what was learned and exit")
    parser.add_argument("--data-dir", default=DATA_DIR)
    args = parser.parse_args(argv)

    learner = Learner(default_path(args.data_dir))
    if not args.summary:
        pruned = learner.prune_plans()
        if pruned:
            print(f"DJ learning: {pruned} old plan(s) that never played deleted")
        result = learner.rebuild(snapshot=True, recheck=args.recheck)
        print(f"DJ learning: {result['events']} events -> {result['scores']} scores, "
              f"{result['checked']} mixes self-checked")
        for line in result["changes"]:
            print(f"  {line}")
    for line in learner.summary()["sentences"]:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
