"""Train a model for local music from labelled folders: one folder = one class.

The nightly sorter learns from YouTube playlists. Local music often lives in a
folder layout of its own (say one folder per genre, sorted by hand over years),
which is a better teacher for that music than the playlists. This trains a
second model on those folders; the playlist model and YouTube routing are not
touched. The local import uses it when it exists (vibe_local_import.py), and
then a sure pick names the folder directly.

  small batches  each run embeds at most --max-new files that have no vector yet,
                 taken from the folders in turn, so every class fills up evenly
                 over several runs. It trains on whatever is embedded so far.
  follows moves  a vector is keyed by file name, size and modification time, not
                 by path: a file moved to another folder (a correction) keeps its
                 vector and simply carries its new label at the next run.
  same judge     the same embedding (the middle snippet, like the training
                 snippets) and the same evaluation as the playlist model: per
                 class thresholds, nested check, thin classes left out.

  Output in <data>/vibe/local/: vectors.npz + index.json (the cache), model.joblib
  + thresholds.json (the model, same shape as the playlist model's).

    python app/scripts/vibe_local_train.py --dir /music --folders "House,Techno,DNB"
    python app/scripts/vibe_local_train.py --dir /music --max-new 150 --nested
"""

import argparse
import datetime
import hashlib
import json
import os
import threading
import time

import numpy as np

from . import config

LOCAL_TRAIN_DIR = os.getenv("LOCAL_TRAIN_DIR", os.getenv("LOCAL_IMPORT_LIBRARY_DIR", ""))
LOCAL_TRAIN_FOLDERS = os.getenv("LOCAL_TRAIN_FOLDERS", "")
LOCAL_TRAIN_MAX_NEW = int(os.getenv("LOCAL_TRAIN_MAX_NEW", "150"))
BACKEND = "effnet"       # what the nightly local training embeds with


def local_dir():
    return os.path.join(config.DATA_DIR, "local")


def model_paths():
    return os.path.join(local_dir(), "model.joblib"), os.path.join(local_dir(), "thresholds.json")


def file_key(path):
    st = os.stat(path)
    raw = f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}"
    return "lf-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def scan(base, folders):
    """{folder: [paths]} of the audio files below each folder (any depth)."""
    from .local_import import audio_files
    out = {}
    for folder in folders:
        path = os.path.join(base, folder)
        if not os.path.isdir(path):
            print(f"  ! {folder}: not a folder below {base}, skipped")
            continue
        out[folder] = audio_files(path)
    return out


class FileFinder:
    """The file behind a local track's key (file_key), for the player.

    The key holds no path. The index knows the file's name, so a lookup reads the
    folders' names once and then the details of one file: on a network share,
    reading the details of a whole library takes many times longer. The names are
    read again when a file is not where it was, at most once per min_age seconds.
    """

    def __init__(self, base, folders, min_age=60):
        self.base, self.folders, self.min_age = base, folders, min_age
        self.names, self.read_at = {}, None
        self.lock = threading.Lock()

    def _match(self, key, name):
        for path in self.names.get(name, []):
            try:
                if file_key(path) == key:
                    return path
            except OSError:
                pass
        return None

    def find(self, key):
        entry = load_index().get(key)
        if not entry or not entry.get("name"):
            return None
        with self.lock:
            path = self._match(key, entry["name"])
            if path or (self.read_at is not None and time.monotonic() - self.read_at < self.min_age):
                return path
            names = {}
            for paths in scan(self.base, self.folders).values():
                for p in paths:
                    names.setdefault(os.path.basename(p), []).append(p)
            self.names, self.read_at = names, time.monotonic()
            return self._match(key, entry["name"])


def load_index():
    """{file key: {name, first_folder, at}} of the files that have a vector."""
    path = os.path.join(local_dir(), "index.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_cache():
    vec_path = os.path.join(local_dir(), "vectors.npz")
    vectors = {}
    if os.path.exists(vec_path):
        data = np.load(vec_path, allow_pickle=False)
        vectors = {k: data[k] for k in data.files}
    return vectors, load_index()


def save_cache(vectors, index):
    os.makedirs(local_dir(), exist_ok=True)
    tmp = os.path.join(local_dir(), "vectors.tmp.npz")
    np.savez(tmp, **vectors)
    os.replace(tmp, os.path.join(local_dir(), "vectors.npz"))
    tmp = os.path.join(local_dir(), "index.tmp.json")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=1, ensure_ascii=False)
    os.replace(tmp, os.path.join(local_dir(), "index.json"))


def cache_backend():
    """The embedding backend of the vectors in load_cache(), as the last training recorded it."""
    path = model_paths()[1]
    if not os.path.exists(path):       # vectors, but not enough of them for a model yet
        return BACKEND
    with open(path, encoding="utf-8") as f:
        meta = json.load(f)
    return meta.get("vectors_backend") or meta.get("backend") or BACKEND


def round_robin(todo_by_folder, limit):
    """Up to limit (folder, path) pairs, one folder after the other."""
    queues = {f: list(paths) for f, paths in todo_by_folder.items() if paths}
    picked = []
    while queues and len(picked) < limit:
        for folder in list(queues):
            if len(picked) >= limit:
                break
            picked.append((folder, queues[folder].pop(0)))
            if not queues[folder]:
                del queues[folder]
    return picked


def embed_batch(found, vectors, index, max_new, embed_fn, log=print):
    """Embed up to max_new files without a vector. Returns (embedded, failed, still missing)."""
    todo = {}
    for folder, paths in found.items():
        todo[folder] = [p for p in paths if file_key(p) not in vectors]
    missing = sum(len(v) for v in todo.values())
    batch = round_robin(todo, max_new)
    embedded = failed = 0
    for folder, path in batch:
        key = file_key(path)
        try:
            vector = embed_fn(path)
        except Exception as e:      # one bad file must not stop the batch
            log(f"  x {os.path.basename(path)}: embedding failed ({e})")
            vector = None
        if vector is None:
            failed += 1
            continue
        vectors[key] = np.asarray(vector, dtype=np.float32)
        index[key] = {"name": os.path.basename(path), "first_folder": folder,
                      "at": datetime.datetime.utcnow().isoformat()}
        embedded += 1
    return embedded, failed, missing - embedded


def labelled(found, vectors):
    """X, y from the files that have a vector, labelled by the folder they are in now."""
    rows, labels = [], []
    for folder, paths in found.items():
        for p in paths:
            key = file_key(p)
            if key in vectors:
                rows.append(vectors[key])
                labels.append(folder)
    if not rows:
        return np.zeros((0, 0)), np.array([])
    return np.vstack(rows), np.array(labels)


def train_local(base, folders, max_new=LOCAL_TRAIN_MAX_NEW, min_tracks=None, target_precision=0.90,
                nested=False, min_folds=4, tolerance=0.05, embed_fn=None, backend=BACKEND, log=print):
    """One run: embed a batch, then train on everything embedded. Returns the meta dict, or None
    when fewer than two classes have enough tracks yet (nothing is written then)."""
    import joblib
    from . import probe, train
    from .local_import import embedder

    min_tracks = config.MIN_TRACKS_PER_PLAYLIST if min_tracks is None else min_tracks
    embed_fn = embed_fn or embedder(backend)
    found = scan(base, folders)
    vectors, index = load_cache()
    embedded, failed, missing = embed_batch(found, vectors, index, max_new, embed_fn, log=log)
    if embedded:
        save_cache(vectors, index)
    total = sum(len(v) for v in found.values())
    log(f"Local folders: {total} files in {len(found)} folders; embedded {embedded} this run"
        f"{f', {failed} failed' if failed else ''}; {missing} still without a vector")

    X, y = labelled(found, vectors)
    labels, counts = np.unique(y, return_counts=True) if len(y) else ([], [])
    ready = {str(l): int(c) for l, c in zip(labels, counts) if c >= min_tracks}
    waiting = {str(l): int(c) for l, c in zip(labels, counts) if c < min_tracks}
    if waiting:
        log("Not enough tracks yet (need " + str(min_tracks) + "): "
            + ", ".join(f"{l} ({c})" for l, c in sorted(waiting.items())))
    if len(ready) < 2:
        log("Fewer than two folders are ready: no local model yet.")
        return None
    keep = np.isin(y, list(ready))
    X, y = X[keep], y[keep]
    X, y, _, thin = probe.drop_thin_classes(X, y, list(range(len(y))))
    log(f"Training the local model on {len(y)} tracks across {len(np.unique(y))} folders")
    result = train.evaluate(X, y, ready, target_precision, nested, min_folds, tolerance)
    meta = {"backend": backend, "vectors_backend": backend, "kind": "local-folders",
            "folders": sorted(ready), "waiting": waiting, "missing": missing,
            "trained_at": datetime.datetime.utcnow().isoformat(), "n_train": result["n_train"],
            "top1": result["top1"], "top3": result["top3"], "target_precision": target_precision}
    if result.get("nested"):
        meta["nested"] = result["nested"]
    os.makedirs(local_dir(), exist_ok=True)
    model_path, thresholds_path = model_paths()
    joblib.dump({"pipeline": result["fitted"], "classes": list(result["classes"]), **meta}, model_path)
    with open(thresholds_path, "w", encoding="utf-8") as f:
        json.dump(train._nan_to_none({"thresholds": result["thresholds"], **meta}), f,
                  indent=2, ensure_ascii=False, allow_nan=False)
    log(f"Local model: {model_path}")
    return meta


def load_local_bundle():
    """(bundle, thresholds) of the local folder model, or None when there is none."""
    model_path, thresholds_path = model_paths()
    if not (os.path.exists(model_path) and os.path.exists(thresholds_path)):
        return None
    import joblib
    bundle = joblib.load(model_path)
    with open(thresholds_path, encoding="utf-8") as f:
        return bundle, json.load(f)["thresholds"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", default=LOCAL_TRAIN_DIR, help="the folder that holds the labelled folders")
    parser.add_argument("--folders", default=LOCAL_TRAIN_FOLDERS,
                        help="comma-separated folder names below --dir (one class each)")
    parser.add_argument("--max-new", type=int, default=LOCAL_TRAIN_MAX_NEW, help="embed at most N new files this run")
    parser.add_argument("--min-tracks", type=int, default=None)
    parser.add_argument("--target-precision", type=float, default=0.90)
    parser.add_argument("--nested", action="store_true", help="honest thresholds (as the nightly playlist training)")
    args = parser.parse_args()
    folders = [f.strip() for f in args.folders.split(",") if f.strip()]
    if not args.dir or not folders:
        raise SystemExit("Give --dir and --folders (or LOCAL_TRAIN_DIR and LOCAL_TRAIN_FOLDERS).")
    config.ensure_dirs()
    train_local(args.dir, folders, max_new=args.max_new, min_tracks=args.min_tracks,
                target_precision=args.target_precision, nested=args.nested)
