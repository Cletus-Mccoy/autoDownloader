"""Local import: files go to the playlist folder the sorter's model picks, or to review; nothing
is overwritten, duplicates stay put, a re-run only touches new files, a dry run moves nothing."""
import json
import os

import numpy as np
import pytest

from vibe import local_import


class _Pipe:
    """Confidence for ONE comes from the vector's first value; the rest goes to TWO."""
    def predict_proba(self, X):
        p = np.asarray([x[0] for x in X], dtype=float)
        return np.column_stack([p, 1 - p])


BUNDLE = {"pipeline": _Pipe(), "classes": ["ONE", "TWO"], "backend": "mfcc", "trained_at": "test"}
THRESHOLDS = {"ONE": {"threshold": 0.8}, "TWO": {"threshold": 0.8}}


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    from vibe import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "vibe"))
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path / "vibe" / "reports"))
    d = {k: tmp_path / k for k in ("import", "review", "library")}
    for p in d.values():
        p.mkdir()
    return d


def _file(folder, name, content=b"audio"):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _run(dirs, scores, execute=True):
    """scores: {file name: confidence for ONE}; the fake embedder returns it as the vector."""
    def embed(path):
        s = scores.get(os.path.basename(path))
        return None if s is None else np.array([s])
    return local_import.run(BUNDLE, THRESHOLDS, execute=execute, import_dir=str(dirs["import"]),
                            review_dir=str(dirs["review"]), library_dir=str(dirs["library"]),
                            embed_fn=embed, log=lambda *_: None)


def test_confident_files_go_to_the_playlist_folder_and_the_rest_to_review(dirs):
    _file(dirs["import"], "Artist A - Sure Thing.mp3", b"1")
    _file(dirs["import"], "sub/Artist B - Maybe.mp3", b"2")
    _file(dirs["import"], "Artist C - Other Way.mp3", b"3")
    counts = _run(dirs, {"Artist A - Sure Thing.mp3": 0.95, "Artist B - Maybe.mp3": 0.5,
                         "Artist C - Other Way.mp3": 0.05})
    assert counts["filed"] == 2 and counts["review"] == 1
    from download import folder_name
    assert (dirs["library"] / folder_name("ONE") / "Artist A - Sure Thing.mp3").exists()
    assert (dirs["library"] / folder_name("TWO") / "Artist C - Other Way.mp3").exists()
    assert (dirs["review"] / "Artist B - Maybe.mp3").exists()
    assert not list(p for p in dirs["import"].rglob("*.mp3"))


def test_dry_run_moves_nothing_and_keeps_no_state(dirs):
    _file(dirs["import"], "Artist A - Sure Thing.mp3")
    counts = _run(dirs, {"Artist A - Sure Thing.mp3": 0.95}, execute=False)
    assert counts["filed"] == 1
    assert (dirs["import"] / "Artist A - Sure Thing.mp3").exists()
    assert not os.path.exists(local_import.state_path())


def test_a_rerun_skips_handled_files_and_retries_failed_ones(dirs):
    _file(dirs["import"], "Artist A - Sure Thing.mp3", b"1")
    _file(dirs["import"], "Artist D - Broken.mp3", b"4")
    first = _run(dirs, {"Artist A - Sure Thing.mp3": 0.95})
    assert first["filed"] == 1 and first["failed"] == 1
    assert (dirs["import"] / "Artist D - Broken.mp3").exists()      # a failed file stays for the next run
    second = _run(dirs, {"Artist D - Broken.mp3": 0.95})
    assert second["filed"] == 1 and second["failed"] == 0
    state = json.load(open(local_import.state_path()))
    assert sorted(v["status"] for v in state["files"].values()) == ["filed", "filed"]


def test_the_same_file_dropped_again_is_not_handled_twice(dirs):
    _file(dirs["import"], "Artist A - Sure Thing.mp3", b"same")
    _run(dirs, {"Artist A - Sure Thing.mp3": 0.5})                    # -> review
    _file(dirs["import"], "copy/Artist A - Sure Thing.mp3", b"same")   # same bytes again
    counts = _run(dirs, {"Artist A - Sure Thing.mp3": 0.5})
    assert counts["unchanged"] == 1 and counts["review"] == 0


def test_a_library_duplicate_stays_in_the_import_dir(dirs):
    _file(dirs["library"], "ONE/Artist A - Sure Thing.mp3", b"old")
    _file(dirs["import"], "artist a - sure thing!.mp3", b"new")
    counts = _run(dirs, {"artist a - sure thing!.mp3": 0.95})
    assert counts["duplicate"] == 1 and counts["filed"] == 0
    assert (dirs["import"] / "artist a - sure thing!.mp3").exists()


def test_two_copies_in_one_batch_file_only_the_first(dirs):
    _file(dirs["import"], "a/Artist A - Sure Thing.mp3", b"1")
    _file(dirs["import"], "b/Artist A - Sure Thing.mp3", b"2")
    counts = _run(dirs, {"Artist A - Sure Thing.mp3": 0.95})
    assert counts["filed"] == 1 and counts["duplicate"] == 1


def test_a_name_clash_never_overwrites(dirs, monkeypatch):
    from download import folder_name
    _file(dirs["library"], folder_name("ONE") + "/Artist A - Sure Thing.mp3", b"old")
    _file(dirs["import"], "Artist A - Sure Thing.mp3", b"new")
    monkeypatch.setattr(local_import, "is_duplicate", lambda *_: False)   # e.g. a live and a studio version
    _run(dirs, {"Artist A - Sure Thing.mp3": 0.95})
    folder = dirs["library"] / folder_name("ONE")
    assert (folder / "Artist A - Sure Thing.mp3").read_bytes() == b"old"
    assert (folder / "Artist A - Sure Thing (1).mp3").read_bytes() == b"new"


def test_different_artists_with_the_same_title_are_not_duplicates():
    assert not local_import.is_duplicate(("Someone Else", "Intro", 200), [("Artist A", "Intro", 200)])
    assert local_import.is_duplicate(("Artist A", "Intro", 201), [("artist a", "intro", 200)])
    assert not local_import.is_duplicate(("Artist A", "Intro", 260), [("Artist A", "Intro", 200)])
    assert local_import.is_duplicate(("", "Intro", None), [("Artist A", "Intro", 200)])


def test_the_decision_ledger_records_execute_runs(dirs):
    from vibe import config
    _file(dirs["import"], "Artist A - Sure Thing.mp3")
    _run(dirs, {"Artist A - Sure Thing.mp3": 0.95})
    rows = [json.loads(l) for l in open(os.path.join(config.REPORT_DIR, "decisions.jsonl"))]
    assert rows and rows[0]["kind"] == "local-import" and rows[0]["status"] == "filed"
