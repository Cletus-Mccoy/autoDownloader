"""Entrypoint: sub-groups inside playlists, found by sound (see vibe/groups.py).

    python app/scripts/vibe_groups.py discover            # propose groups, writes groups.json
    python app/scripts/vibe_groups.py show                # print the proposals and confirmed groups
    python app/scripts/vibe_groups.py name                # LLM proposes names (VIBE_LLM_URL, VIBE_LLM_MODEL)
    python app/scripts/vibe_groups.py confirm "Hiphop" --names "1=Jazzy boom-bap,2=90s gangsta"
    python app/scripts/vibe_groups.py confirm "Hiphop" --proposed      # keep every proposed name
    python app/scripts/vibe_groups.py forget "Hiphop"
    python app/scripts/vibe_groups.py playlists --out /app/downloads/_groups

Never writes to YouTube or moves a file. Only `playlists` writes outside
data/vibe, and there only its own .m3u files.
"""

import argparse
import datetime
import json
import os
import sys

import numpy as np

from vibe import config, groups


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
    return lib, groups.track_vectors(raw)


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
    sub.add_parser("show")
    sub.add_parser("name")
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
    args = ap.parse_args()

    proposals = groups.load(groups.GROUPS_FILE, {})
    confirmed = groups.load(groups.CONFIRMED_FILE, {})

    if args.cmd == "discover":
        backend = _backend(args.backend)
        lib, vectors = _inputs(backend)
        skip = () if args.redo else tuple(confirmed)
        found = groups.discover(lib, vectors, exclude=args.exclude, skip=skip)
        proposals = {"backend": backend, "at": datetime.datetime.now().isoformat(timespec="seconds"),
                     "playlists": found}
        groups.save(groups.GROUPS_FILE, proposals)
        _print(proposals, confirmed)

    elif args.cmd == "show":
        _print(proposals, confirmed)

    elif args.cmd == "name":
        url, model = os.getenv("VIBE_LLM_URL"), os.getenv("VIBE_LLM_MODEL")
        if not url or not model:
            sys.exit("set VIBE_LLM_URL (OpenAI-compatible base, ending in /v1) and VIBE_LLM_MODEL")
        key = None
        key_file = os.getenv("VIBE_LLM_KEY_FILE")
        if key_file:
            with open(key_file, encoding="utf-8") as fh:
                key = fh.read().strip()
        for title, prop in proposals.get("playlists", {}).items():
            gs = prop.get("groups") or []
            if not gs or title in confirmed:
                continue
            try:
                reply = groups.ask_llm(groups.name_prompt(title, gs), url, model, key)
            except Exception as exc:  # one bad answer must not stop the rest
                print(f"{title}: no names ({type(exc).__name__})")
                continue
            names = groups.parse_name_reply(reply, {g["number"] for g in gs})
            for g in gs:
                g["proposed_name"] = names.get(g["number"], g.get("proposed_name"))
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


if __name__ == "__main__":
    main()
