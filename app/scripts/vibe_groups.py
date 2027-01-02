"""Entrypoint: sub-groups inside playlists, found by sound (see vibe/groups.py).

    python app/scripts/vibe_groups.py discover            # propose groups, writes groups.json
    python app/scripts/vibe_groups.py refresh             # the same, only for playlists whose songs changed
    python app/scripts/vibe_groups.py show                # print the proposals and confirmed groups
    python app/scripts/vibe_groups.py name                # LLM proposes names (VIBE_LLM_URL, VIBE_LLM_MODEL)
    python app/scripts/vibe_groups.py confirm "Hiphop" --names "1=Jazzy boom-bap,2=90s gangsta"
    python app/scripts/vibe_groups.py confirm "Hiphop" --proposed      # keep every proposed name
    python app/scripts/vibe_groups.py forget "Hiphop"
    python app/scripts/vibe_groups.py playlists --out /app/downloads/_groups
    python app/scripts/vibe_groups.py nightly            # members of every kept group -> group_playlists.json
    python app/scripts/vibe_groups.py nightly --m3u-dir /music/_groups   # also one .m3u per group

Never writes to YouTube or moves a file. Only `playlists` and `nightly
--m3u-dir` (or GROUP_PLAYLISTS_M3U_DIR) write outside data/vibe, and there
only their own .m3u files.
"""

import argparse
import datetime
import json
import os
import sys

import numpy as np

from vibe import config, groups, review


def _backend(arg):
    if arg:
        return arg
    meta = groups.load(os.path.join(config.DATA_DIR, "thresholds.json"), {})
    return meta.get("vectors_backend") or meta.get("backend") or "effnet"


def _inputs(backend):
    lib = groups.load(config.LIBRARY_FILE, {})
    path = os.path.join(config.EMBED_DIR, f"{backend}.npz")
    if not lib or not os.path.exists(path):
        sys.exit(f"nothing to work on: need {config.LIBRARY_FILE} and {path}")
    with np.load(path) as data:
        raw = {k: data[k] for k in data.files}
    return review.without(lib, review.load()), groups.track_vectors(raw)


def _local_inputs(backend, downloads):
    """(local_tracks, local vectors) when the local library and folder map are set, else ({}, {}).

    Also ({}, {}) when the local vectors come from another embedding backend
    than the YouTube ones: the two cannot be compared, or even stacked.
    """
    from vibe import local_import, local_train
    folder_map = local_import.load_folder_map(local_import.FOLDER_MAP)
    if not (local_import.LIBRARY_DIR and folder_map):
        return {}, {}
    local_backend = local_train.cache_backend()
    if local_backend != backend:
        print(f"Local files left out: their vectors are {local_backend}, the YouTube ones {backend}")
        return {}, {}
    local_vectors = groups.track_vectors(local_train.load_cache()[0])
    return groups.local_tracks(local_import.LIBRARY_DIR, folder_map, local_vectors, downloads), local_vectors


def _print(proposals, confirmed):
    for title, p in proposals.get("playlists", {}).items():
        sil = f", silhouette {p['silhouette']}" if p.get("silhouette") is not None else ""
        if p.get("stability") is not None:
            sil += f", stability {p['stability']}"
        mark = "  [confirmed]" if title in confirmed else ""
        print(f"## {title}: {p['tracks']} tracks, {p['verdict']}{sil}{mark}")
        for g in p.get("groups", []):
            name = f' "{g["proposed_name"]}"' if g.get("proposed_name") else ""
            songs = " | ".join(f"{e.get('artist') or '?'} - {e.get('title') or '?'}"
                               for e in g["examples"][:6])
            print(f"   {g['number']}.{name} {g['size']} tracks: {songs}")
    if confirmed:
        print("\nConfirmed groups:")
        for title, gs in confirmed.items():
            print(f"  {title}: " + ", ".join(g["name"] for g in gs))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover")
    d.add_argument("--backend")
    d.add_argument("--exclude", nargs="*", default=[])
    d.add_argument("--redo", action="store_true", help="also re-split playlists with confirmed groups")
    r = sub.add_parser("refresh")
    r.add_argument("--backend")
    r.add_argument("--exclude", nargs="*", default=[])
    sub.add_parser("show")
    w = sub.add_parser("name")
    w.add_argument("--missing", action="store_true", help="only groups that were never offered a name")
    c = sub.add_parser("confirm")
    c.add_argument("title")
    c.add_argument("--names")
    c.add_argument("--proposed", action="store_true")
    f = sub.add_parser("forget")
    f.add_argument("title")
    p = sub.add_parser("playlists")
    p.add_argument("--out", required=True)
    p.add_argument("--backend")
    p.add_argument("--exclude", nargs="*", default=[])
    p.add_argument("--downloads", help="downloads base dir (default: the downloader's)")
    n = sub.add_parser("nightly")
    n.add_argument("--backend")
    n.add_argument("--exclude", nargs="*", default=[])
    n.add_argument("--downloads", help="downloads base dir (default: the downloader's)")
    n.add_argument("--m3u-dir", default=groups.GROUP_PLAYLISTS_M3U_DIR,
                   help="also write one .m3u per group here (default GROUP_PLAYLISTS_M3U_DIR, empty = off)")
    n.add_argument("--m3u-youtube-dir", default=groups.GROUP_PLAYLISTS_M3U_YOUTUBE_DIR,
                   help="the downloads as the player sees them, for the .m3u paths "
                        "(default GROUP_PLAYLISTS_M3U_YOUTUBE_DIR, empty = the downloads dir)")
    args = ap.parse_args()

    proposals = groups.load(groups.GROUPS_FILE, {})
    confirmed = groups.load(groups.CONFIRMED_FILE, {})

    if args.cmd in ("discover", "refresh"):
        import download
        backend = _backend(args.backend)
        lib, vectors = _inputs(backend)
        local, local_vectors = _local_inputs(backend, download.BASE_DIR)
        skip = () if getattr(args, "redo", False) else tuple(confirmed)
        now = datetime.datetime.now().isoformat(timespec="seconds")
        # Vectors of another backend cannot be compared with the stored centres.
        everything = args.cmd == "discover" or proposals.get("backend") != backend
        found, again = groups.refresh(proposals.get("playlists") or {}, lib, vectors, now,
                                      exclude=args.exclude, skip=skip, local=local,
                                      local_vectors=local_vectors, force=everything)
        proposals = {"backend": backend, "at": now, "playlists": found}
        groups.save(groups.GROUPS_FILE, proposals)
        _print(proposals, confirmed)
        print(f"{len(again)} of {len(found)} playlists looked at again")

    elif args.cmd == "show":
        _print(proposals, confirmed)

    elif args.cmd == "name":
        llm = groups.llm_config()
        if llm is None:
            sys.exit("set VIBE_LLM_URL (OpenAI-compatible base, ending in /v1) and VIBE_LLM_MODEL")
        for title, prop in proposals.get("playlists", {}).items():
            gs = prop.get("groups") or []
            if not gs or title in confirmed:
                continue
            if args.missing and any(g.get("proposed_name") for g in gs):
                continue
            try:
                reply = groups.ask_llm(groups.name_prompt(title, gs), *llm)
            except Exception as exc:  # one bad answer must not stop the rest
                print(f"{title}: no names ({type(exc).__name__})")
                continue
            names = groups.parse_name_reply(reply, {g["number"] for g in gs})
            for g in gs:
                if names.get(g["number"]):
                    groups.offer_name(g, names[g["number"]])
        groups.save(groups.GROUPS_FILE, proposals)
        _print(proposals, confirmed)

    elif args.cmd == "confirm":
        prop = proposals.get("playlists", {}).get(args.title) or {}
        if args.proposed:
            names = {g["number"]: g["proposed_name"] for g in prop.get("groups", []) if g.get("proposed_name")}
        else:
            names = groups.parse_names(args.names)
        try:
            confirmed = groups.confirm(proposals.get("playlists", {}), confirmed, args.title, names)
        except ValueError as exc:
            sys.exit(str(exc))
        groups.save(groups.CONFIRMED_FILE, confirmed)
        print(json.dumps({args.title: [g["name"] for g in confirmed.get(args.title, [])]}, ensure_ascii=False))

    elif args.cmd == "forget":
        confirmed.pop(args.title, None)
        groups.save(groups.CONFIRMED_FILE, confirmed)
        print(f"forgot {args.title}")

    elif args.cmd == "playlists":
        from vibe import pieces
        lib, vectors = _inputs(_backend(args.backend))
        found = groups.memberships(lib, vectors, confirmed, exclude=args.exclude)
        written = groups.write_playlists(found, pieces.downloaded_files(args.downloads), args.out)
        for name, n in written.items():
            print(f"{name}: {n} tracks")

    elif args.cmd == "nightly":
        nightly(confirmed, args)


def nightly(confirmed, args):
    """Write group_playlists.json (and the .m3u export) from the confirmed groups.

    The document is built in full before anything is written, and written in
    one piece, so a failure anywhere leaves the previous file as it was.
    """
    import download
    from vibe import local_import, pieces, split_apply
    downloads = args.downloads or download.BASE_DIR
    roots = {"youtube": downloads, "local": local_import.LIBRARY_DIR or None}
    if confirmed:
        backend = _backend(args.backend)
        lib, vectors = _inputs(backend)
        # songs a split moved out still belong to their group
        lib = split_apply.joined(lib, groups.load(os.path.join(config.DATA_DIR, split_apply.JOBS_FILE), {}), confirmed)
        local, local_vectors = _local_inputs(backend, downloads)
        doc = groups.group_playlists(lib, vectors, confirmed, pieces.downloaded_files(downloads),
                                     roots, local=local, local_vectors=local_vectors,
                                     exclude=args.exclude)
    else:
        doc = groups.group_playlists({}, {}, {}, {}, roots)
    groups.save(groups.GROUP_PLAYLISTS_FILE, doc)
    for g in doc["groups"]:
        local_n = sum(t["source"] == "local" for t in g["tracks"])
        print(f"{g['playlist']} / {g['name']}: {len(g['tracks'])} tracks ({local_n} local)")
    print(f"{len(doc['groups'])} groups -> {groups.GROUP_PLAYLISTS_FILE}")
    if args.m3u_dir:
        written = groups.export_m3u(doc, args.m3u_dir, getattr(args, "m3u_youtube_dir", None))
        print(f".m3u export: {len(written)} files in {args.m3u_dir}")


if __name__ == "__main__":
    main()
