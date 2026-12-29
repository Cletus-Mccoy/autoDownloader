"""The sound experiment side by side (read-only): one event, one seed, four plans.

    python -m dj.tools.sound_compare --library /data/library.db --store /data/dj/dj.db \
        --vibe /data/vibe --seed 3 --weight 1.0 "deep house dinner 90 min"

Plans the same text with the same seed with the sound term off, and with each
shape of dj/sound.py (close, contrast, drift), and prints per plan: the mean
and spread of the similarity between neighbours, how many of its records had a
vector, how many places differ from the plan without the term, and what the
transition critic says (the mean score and how many transitions it faults).
"shape" is the mean of the term's own score (-1..1) over the plan as it plays,
"plain" what the plan without the term scores on that same shape,
"search" the same right after the order search and its polish: the set-flow
rules that run afterwards (tempo blocks, the arc, level faults) put their own
hard rules first and may move records again, and the gap between the two shows
how much. A hot club request has no order search, so no "search" number.
Then the four orders next to each other, a * where a place differs from "off":
those are the transitions to listen to.

Copies both databases to a temp folder first, as plan_stats does; the sorter's
folder is only read. Plans with the neutral learner and without the LLM, so
the same command gives the same table. The path polish gets all the time it
asks for here (in the service it stops after planner.REFINE_SECONDS, so on a
busy host two runs of one seed can differ, and that would look like the term).
Writes nothing back.
"""
import argparse
import os
import shutil
import statistics
import tempfile

from dj import planner, sound

VARIANTS = ("off",) + sound.SHAPES
POLISH_SECONDS = 60.0


def plan_variant(text, library, store, seed, shape, weight, vibe, minutes=None):
    """One plan with the term off ("off") or in one shape. The settings go in through the
    environment, as in the service, and are put back afterwards."""
    keep = {k: os.environ.get(k) for k in ("DJ_SOUND_WEIGHT", "DJ_SOUND_SHAPE", "DJ_SOUND_DIR")}
    os.environ["DJ_SOUND_WEIGHT"] = "0" if shape == "off" else str(weight)
    os.environ["DJ_SOUND_SHAPE"] = sound.DEFAULT_SHAPE if shape == "off" else shape
    if vibe:
        os.environ["DJ_SOUND_DIR"] = vibe
    searched, order_tracks = [], planner.order_tracks

    def watched(*args, **kwargs):       # the first search is the set; later ones only top it up
        seq = order_tracks(*args, **kwargs)
        searched.append([t["track_id"] for t in seq])
        return seq

    planner.order_tracks = watched
    polish, planner.REFINE_SECONDS = planner.REFINE_SECONDS, POLISH_SECONDS
    try:
        result = planner.plan(text, library, store, minutes=minutes, llm=False, seed=seed)
        return result, (searched[0] if searched else None)
    finally:
        planner.order_tracks = order_tracks
        planner.REFINE_SECONDS = polish
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def shape_mean(model, ids):
    """The mean of the shape's own score over an order of track ids (None: nothing to score)."""
    if model is None or not ids:
        return None
    seq = [{"track_id": i} for i in ids]
    raw = [model.raw(seq[:k], seq[k]) for k in range(1, len(seq))]
    raw = [r for r in raw if r is not None]
    return statistics.fmean(raw) if raw else None


def measure(result, model, base=None, shaped=None, searched=None):
    """The numbers of one plan. `model`: a Sound over the whole pool (only to measure with);
    `base`: the track ids of the plan without the term; `shaped`: a Sound in this plan's shape;
    `searched`: the track ids right after the order search."""
    tracks = result["tracks"]
    ids = [t["track_id"] for t in tracks]
    sims = [s for s in (model.neighbours(ids) if model else []) if s is not None]
    scores, faults = [], 0
    for t in tracks[:-1]:
        c = (t.get("transition") or {}).get("critic") or {}
        if "score" in c:
            scores.append(float(c["score"]))
        faults += 1 if c.get("notes") else 0
    differ = None if base is None else \
        sum(1 for i in range(max(len(ids), len(base))) if i >= len(ids) or i >= len(base) or ids[i] != base[i])
    return {"ids": ids, "tracks": len(ids), "pairs": max(0, len(ids) - 1), "known": len(sims),
            "mean": statistics.fmean(sims) if sims else None,
            "spread": statistics.pstdev(sims) if len(sims) > 1 else None,
            "low": min(sims) if sims else None, "high": max(sims) if sims else None,
            "vectors": sum(1 for i in ids if model and i in model.vectors), "differ": differ,
            "shape": shape_mean(shaped, ids), "search": shape_mean(shaped, searched),
            "plain": shape_mean(shaped, base),
            "searched": searched is not None,
            "critic": statistics.fmean(scores) if scores else None, "judged": len(scores), "faults": faults}


def compare(text, library, store, seed=1, weight=1.0, vibe=None, minutes=None):
    """(rows, names, model, pool size): rows = {variant: measure(...)}, names = {track id: label};
    model: a Sound over the whole pool to measure with (None: no vectors)."""
    pool = planner.load_pool(library, store)
    names = {t["track_id"]: f"{t['artist']} - {t['title']}" for t in pool}
    model = sound.build(pool, library, vibe, weight=1.0, shape="drift")
    rows, base = {}, None
    for shape in VARIANTS:
        result, searched = plan_variant(text, library, store, seed, shape, weight, vibe, minutes)
        shaped = None if shape == "off" else sound.build(pool, library, vibe, weight=1.0, shape=shape)
        rows[shape] = measure(result, model, base, shaped, searched)
        if shape == "off":
            base = rows[shape]["ids"]
    return rows, names, model, len(pool)


def _num(value, form="{:.3f}"):
    return "-" if value is None else form.format(value)


def render(text, rows, names, model, pool_size, seed, weight, width=30):
    out = [f"{text!r}, seed {seed}, weight {weight}"]
    if model is None:
        out.append("no record of the pool has a sorter vector: every plan is the plan without the term")
    else:
        spaces = sorted({space for space, _ in model.vectors.values()})
        out.append(f"pool: {len(model.vectors)} of {pool_size} records have a vector "
                   f"({len(model.vectors) / max(1, pool_size):.0%}); models: "
                   + ", ".join(f"{b} ({d})" for b, d in spaces)
                   + f"; kept groups: {len(model.centres)}, records in one: {len(model.groups)}")
        for space in spaces:
            band = model.band(space)
            if band:
                out.append(f"contrast band for {space[0]}: similarity {band[0]:.3f} .. {band[1]:.3f} "
                           f"(percentiles {sound.CONTRAST_BAND[0]:.0%} and {sound.CONTRAST_BAND[1]:.0%} of the pairs inside a playlist)")
    if model is not None and not any(r["searched"] for r in rows.values()):
        out.append("this request is built as a hot club set (setflow.build_peak), not by the order search (no "
                   "search column): the term only tips the picks between records that keep a slot's rules")
    out.append("")
    out.append(f"{'variant':<9}{'tracks':>7}{'vector':>8}{'differ':>8}{'sim mean':>10}{'spread':>8}{'min':>8}{'max':>8}"
               f"{'plain':>7}{'search':>8}{'shape':>7}{'critic':>8}{'faulted':>9}")
    for shape in VARIANTS:
        r = rows[shape]
        out.append(f"{shape:<9}{r['tracks']:>7}{str(r['vectors']) + '/' + str(r['tracks']):>8}"
                   f"{_num(r['differ'], '{}'):>8}{_num(r['mean']):>10}{_num(r['spread']):>8}{_num(r['low']):>8}"
                   f"{_num(r['high']):>8}{_num(r['plain'], '{:+.2f}'):>7}{_num(r['search'], '{:+.2f}'):>8}{_num(r['shape'], '{:+.2f}'):>7}{_num(r['critic'], '{:+.2f}'):>8}{str(r['faults']) + '/' + str(r['pairs']):>9}")
    out.append("")
    out.append("the orders (* = another record than the plan without the term; ~ = no vector):")
    out.append(f"{'#':>3}  " + "".join(f"{shape:<{width + 2}}" for shape in VARIANTS))
    base = rows["off"]["ids"]
    for i in range(max(r["tracks"] for r in rows.values())):
        cells = []
        for shape in VARIANTS:
            ids = rows[shape]["ids"]
            if i >= len(ids):
                cells.append(" " * (width + 2))
                continue
            mark = "*" if shape != "off" and (i >= len(base) or ids[i] != base[i]) else " "
            mark += "~" if model is not None and ids[i] not in model.vectors else " "
            cells.append(f"{mark}{names.get(ids[i], str(ids[i]))[:width - 1]:<{width}}")
        out.append(f"{i + 1:>3}  " + "".join(cells).rstrip())
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", required=True, help="the player's library.db")
    ap.add_argument("--store", required=True, help="the DJ's dj.db")
    ap.add_argument("--vibe", default=None, help="the sorter's data folder (default: DJ_SOUND_DIR or vibe's own)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--weight", type=float, default=1.0)
    ap.add_argument("--minutes", type=int, default=None)
    ap.add_argument("texts", nargs="+")
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp()
    try:
        lib, store = os.path.join(tmp, "library.db"), os.path.join(tmp, "dj.db")
        shutil.copy(args.library, lib)
        shutil.copy(args.store, store)
        for text in args.texts:
            rows, names, model, pool_size = compare(text, lib, store, args.seed, args.weight, args.vibe, args.minutes)
            print(render(text, rows, names, model, pool_size, args.seed, args.weight))
            print()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
