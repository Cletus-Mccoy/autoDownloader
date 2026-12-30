"""Skills per genre in the planner, side by side (read-only): one event, one seed, two plans.

    python -m dj.tools.skills_compare --library /data/library.db --store /data/dj/dj.db \
        --seed 3 "house night 90 min"

Plans the same text with the same seed with DJ_SKILLS off and on, and prints the transitions
that change technique or length, with the genre each record got from its vibe (dj/vibes.py:
the vibes file next to the store, else what the playlist name states) and the skills of that
genre that have enough transitions behind them to lead (dj/skills.py). A transition between
records without a genre, or of genres without a proven skill, is the rulebook's own choice in
both plans.

Copies both databases and the vibes file to a temp folder first, as sound_compare does. Plans
with the neutral learner and without the LLM, and gives the path polish all the time it asks
for, so the same command gives the same table. Writes nothing back.
"""
import argparse
import os
import shutil
import tempfile

from dj import planner, skills, sound, vibes

POLISH_SECONDS = 60.0


def plan_with(text, library, store, seed, on, minutes=None):
    """One plan with DJ_SKILLS on or off; the setting goes in through the environment, as in
    the service, and is put back afterwards."""
    keep = os.environ.get("DJ_SKILLS")
    os.environ["DJ_SKILLS"] = "1" if on else "0"
    polish, planner.REFINE_SECONDS = planner.REFINE_SECONDS, POLISH_SECONDS
    try:
        return planner.plan(text, library, store, minutes=minutes, llm=False, seed=seed)
    finally:
        planner.REFINE_SECONDS = polish
        if keep is None:
            os.environ.pop("DJ_SKILLS", None)
        else:
            os.environ["DJ_SKILLS"] = keep


def genres(library, store):
    """{track id: genre or None} as the planner sees it with the setting on."""
    pool = planner.load_pool(library, store)
    try:
        groups = sound.track_groups(pool, library)
    except Exception:
        groups = {}
    path = os.path.join(os.path.dirname(store), vibes.VIBES_FILE)
    vibes.attach(pool, vibes.load_file(path), groups, vibes.load_fine(path))
    return {t["track_id"]: t.get("_genre") for t in pool}


def compare(text, library, store, seed=1, minutes=None):
    """{rows, same_order, changed, leading}: rows = one per transition of the plan without the
    skills, with what the plan with them does at the same place."""
    off = plan_with(text, library, store, seed, False, minutes)["tracks"]
    on = plan_with(text, library, store, seed, True, minutes)["tracks"]
    genre = genres(library, store)
    same_order = [t["track_id"] for t in off] == [t["track_id"] for t in on]
    rows = []
    for i in range(1, max(len(off), len(on))):
        a = off[i] if i < len(off) else None
        b = on[i] if i < len(on) else None
        move = lambda t: ((t["transition"] or {}).get("technique"), (t["transition"] or {}).get("bars")) if t else (None, None)  # noqa: E731
        pair = lambda ts: (genre.get(ts[i - 1]["track_id"]), genre.get(ts[i]["track_id"])) if i < len(ts) else (None, None)  # noqa: E731
        rows.append({"place": i + 1, "off": move(a), "on": move(b), "genres": pair(on),
                     "into": f"{b['artist']} - {b['title']}" if b else "-",
                     "same_records": bool(a and b and a["track_id"] == b["track_id"]
                                          and off[i - 1]["track_id"] == on[i - 1]["track_id"])})
    used = sorted({g for g in genre.values() if g})
    leading = {g: [(s.name, s.technique, e.transitions) for s, e in skills.skills(g)
                   if e.transitions >= skills.MIN_LEAD and s.engine != "no"] for g in used}
    return {"rows": rows, "same_order": same_order, "leading": {g: v for g, v in leading.items() if v},
            "placed": sum(1 for g in genre.values() if g), "pool": len(genre),
            "technique": sum(1 for r in rows if r["off"][0] != r["on"][0]),
            "length": sum(1 for r in rows if r["off"][0] == r["on"][0] and r["off"][1] != r["on"][1])}


def render(text, result, seed, width=34):
    out = [f"{text!r}, seed {seed}",
           f"pool: {result['placed']} of {result['pool']} records have a genre from their vibe"]
    if result["leading"]:
        for genre, found in sorted(result["leading"].items()):
            out.append(f"  {genre}: " + ", ".join(f"{name} ({tech}, {n} transitions)" for name, tech, n in found))
    else:
        out.append("  no skill of these genres has enough transitions behind it to lead: both plans are the rulebook's")
    out.append(f"{len(result['rows'])} transitions: {result['technique']} change technique, {result['length']} only length"
               + ("" if result["same_order"] else "; the order of the records differs too (rows marked ~)"))
    out.append("")
    out.append(f"{'#':>3}  {'into':<{width}}{'genres':<28}{'off':<20}{'on':<20}")
    for r in result["rows"]:
        if r["off"] == r["on"] and r["same_records"]:
            continue
        show = lambda m: "-" if m[0] is None else f"{m[0]} {m[1]}"  # noqa: E731
        mark = " " if r["same_records"] else "~"
        out.append(f"{r['place']:>3}{mark} {r['into'][:width - 1]:<{width}}"
                   f"{(str(r['genres'][0] or '-') + ' > ' + str(r['genres'][1] or '-'))[:27]:<28}"
                   f"{show(r['off']):<20}{show(r['on']):<20}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", required=True, help="the player's library.db")
    ap.add_argument("--store", required=True, help="the DJ's dj.db")
    ap.add_argument("--vibes", default=None, help="the vibes file (default: vibes.json next to the store)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--minutes", type=int, default=None)
    ap.add_argument("texts", nargs="+")
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(tmp, "dj"))
        lib, store = os.path.join(tmp, "library.db"), os.path.join(tmp, "dj", "dj.db")
        shutil.copy(args.library, lib)
        shutil.copy(args.store, store)
        table = args.vibes or os.path.join(os.path.dirname(args.store), vibes.VIBES_FILE)
        if os.path.isfile(table):
            shutil.copy(table, os.path.join(tmp, "dj", vibes.VIBES_FILE))
        for text in args.texts:
            print(render(text, compare(text, lib, store, args.seed, args.minutes), args.seed))
            print()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
