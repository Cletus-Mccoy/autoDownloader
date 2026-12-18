"""Local-folder training: one folder = one class, small batches taken in turn from every folder,
vectors that follow a moved file, no model until two folders are ready, and the import using it."""
import json
import os

import numpy as np
import pytest

from vibe import local_import, local_train


@pytest.fixture
def lib(tmp_path, monkeypatch):
    from vibe import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "vibe"))
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path / "vibe" / "reports"))
    base = tmp_path / "music"
    base.mkdir()
    return base


def _songs(base, folder, n, start=0):
    for i in range(start, start + n):
        p = base / folder / f"Artist {folder} {i} - Song {i}.mp3"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"{folder}-{i}".encode())


def _embed(path):
    """Two clearly separate clusters: folder A near (1, 0), B near (0, 1), C near (1, 1)."""
    name = os.path.basename(path)
    rng = np.random.default_rng(abs(hash(name)) % 2**32)
    centre = {"A": [1, 0, 0], "B": [0, 1, 0], "C": [0, 0, 1]}[name.split()[1]]
    return np.array(centre, dtype=float) + rng.normal(0, 0.05, 3)


def test_batches_take_from_every_folder_in_turn(lib):
    _songs(lib, "A", 10)
    _songs(lib, "B", 2)
    found = local_train.scan(str(lib), ["A", "B"])
    vectors, index = {}, {}
    embedded, failed, missing = local_train.embed_batch(found, vectors, index, 4, _embed, log=lambda *_: None)
    assert embedded == 4 and missing == 8
    folders = sorted(v["first_folder"] for v in index.values())
    assert folders == ["A", "A", "B", "B"]


def test_no_model_until_two_folders_have_enough_tracks(lib):
    _songs(lib, "A", 20)
    _songs(lib, "B", 3)
    meta = local_train.train_local(str(lib), ["A", "B"], max_new=100, min_tracks=10, embed_fn=_embed,
                                   log=lambda *_: None)
    assert meta is None
    assert not os.path.exists(local_train.model_paths()[0])
    assert len(local_train.load_cache()[0]) == 23          # the vectors are kept for the next run


def test_trains_over_several_small_runs_and_writes_a_model(lib):
    for f in "ABC":
        _songs(lib, f, 20)
    runs = []
    for _ in range(4):
        runs.append(local_train.train_local(str(lib), list("ABC"), max_new=20, min_tracks=10,
                                            embed_fn=_embed, log=lambda *_: None))
    assert runs[0] is None or runs[0]["missing"] == 40      # 20 per run, in turn
    meta = runs[-1]
    assert meta["missing"] == 0 and meta["folders"] == ["A", "B", "C"] and meta["top1"] > 0.9
    bundle, thresholds = local_train.load_local_bundle()
    assert sorted(bundle["classes"]) == ["A", "B", "C"] and bundle["kind"] == "local-folders"
    assert set(thresholds) == {"A", "B", "C"}


def test_a_moved_file_keeps_its_vector_and_takes_the_new_label(lib):
    _songs(lib, "A", 12)
    _songs(lib, "B", 12)
    local_train.train_local(str(lib), ["A", "B"], max_new=100, min_tracks=10, embed_fn=_embed, log=lambda *_: None)
    src = lib / "A" / "Artist A 0 - Song 0.mp3"
    st = src.stat()
    dest = lib / "B" / src.name
    os.replace(src, dest)
    os.utime(dest, (st.st_atime, st.st_mtime))
    calls = []
    meta = local_train.train_local(str(lib), ["A", "B"], max_new=100, min_tracks=10,
                                   embed_fn=lambda p: calls.append(p), log=lambda *_: None)
    assert calls == [] and meta["missing"] == 0             # nothing embedded again
    X, y = local_train.labelled(local_train.scan(str(lib), ["A", "B"]), local_train.load_cache()[0])
    assert list(y).count("B") == 13


def test_the_import_uses_the_local_model_and_files_by_folder_name(lib, tmp_path):
    for f in "AB":
        _songs(lib, f, 15)
    local_train.train_local(str(lib), ["A", "B"], max_new=100, min_tracks=10, embed_fn=_embed, log=lambda *_: None)
    bundle, thresholds, fmap = local_import.pick_model("auto", "")
    assert fmap == {"A": "A", "B": "B"}
    inbox, review = tmp_path / "inbox", tmp_path / "review"
    inbox.mkdir(); review.mkdir()
    (inbox / "New A - Thing.mp3").write_bytes(b"x")
    counts = local_import.run(bundle, {k: {"threshold": 0.5} for k in thresholds}, execute=True,
                              import_dir=str(inbox), review_dir=str(review), library_dir=str(lib),
                              folder_map=fmap, embed_fn=lambda p: np.array([1.0, 0, 0]),
                              log=lambda *_: None)
    assert counts["filed"] == 1 and (lib / "A" / "New A - Thing.mp3").exists()


def test_without_a_local_model_the_import_keeps_the_playlist_model(lib, monkeypatch):
    from vibe import route
    monkeypatch.setattr(route, "load_bundle", lambda: ({"classes": ["P"]}, {"P": {}}))
    bundle, thresholds, fmap = local_import.pick_model("auto", "")
    assert bundle["classes"] == ["P"] and fmap is None
    with pytest.raises(SystemExit):
        local_import.pick_model("local", "")


def test_nightly_training_step_only_with_folders(monkeypatch):
    import importlib
    import scheduler
    monkeypatch.delenv("LOCAL_TRAIN_FOLDERS", raising=False)
    assert importlib.reload(scheduler).local_train_argv() is None
    monkeypatch.setenv("LOCAL_TRAIN_FOLDERS", "House,Techno")
    assert importlib.reload(scheduler).local_train_argv()[1:] == ["/app/scripts/vibe_local_train.py", "--nested"]
