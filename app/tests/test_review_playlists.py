"""A playlist marked as "to sort out": never a class, and all its songs on the Misfiled page."""
import csv
import json
import os

import numpy as np
import pytest

from vibe import config, library, remodel, review, route

PILE = "Songs for later"


def _track(vid):
    return {"videoId": vid, "setVideoId": "s" + vid, "title": "T" + vid, "artist": "A"}


def _lib():
    return {"playlists": [
        {"id": "PP", "title": PILE, "tracks": [_track("w1"), _track("w2"), _track("w3")]},
        {"id": "PT", "title": "Techno", "tracks": [_track("t1"), _track("t2"), _track("w3")]},
        {"id": "PJ", "title": "Jazz", "tracks": [_track("j1"), _track("j2")]},
    ], "liked": [_track("w1"), _track("n1")]}


@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path / "reports"))
    return tmp_path


def test_nothing_marked_changes_nothing(cli):
    lib = _lib()
    assert review.load() == set()
    assert review.without(lib, set()) is lib
    rows, _ = library.labelled_tracks(lib, min_tracks=1)
    assert PILE in {r["label"] for r in rows}
    assert remodel.waiting_candidates(lib, review.load()) == []


def test_a_broken_file_counts_as_nothing_marked(cli):
    for text in ("", "[]", '{"ids": null}'):
        (cli / review.FILE).write_text(text)
        assert review.load() == set()


def test_a_marked_playlist_is_never_a_class(cli):
    review.save({"PP"})
    rows, stats = library.labelled_tracks(_lib(), min_tracks=1)
    assert {r["label"] for r in rows} == {"Techno", "Jazz"}
    # w3 is in the pile and in Techno: with the pile out of the way it is a clear label.
    assert {r["videoId"]: r["label"] for r in rows}["w3"] == "Techno"
    assert stats["ambiguous_tracks"] == []


def test_a_liked_song_in_the_pile_is_not_a_new_like(cli):
    review.save({"PP"})
    assert [t["videoId"] for t in route.unsorted_liked(_lib(), [])] == ["n1"]


def test_every_waiting_song_with_a_vector_gets_a_suggestion(cli, monkeypatch):
    class Pipeline:
        def predict_proba(self, X):
            return np.array([[0.5, 0.3, 0.2]] * len(X))   # unsure: far below any threshold

    # A model from before the playlist was marked: the pile is still one of its classes.
    bundle = {"backend": "effnet", "classes": [PILE, "Techno", "Jazz"], "pipeline": Pipeline()}
    monkeypatch.setattr(route, "load_bundle", lambda: (bundle, {"Techno": {"threshold": 0.9}}))
    seen = {}

    def vectors_for(tracks, bundle, max_new=None, **k):
        seen["max_new"] = max_new
        return {t["videoId"]: np.ones(3) for t in tracks if t["videoId"] != "w2"}

    monkeypatch.setattr(route, "vectors_for", vectors_for)
    rows = remodel.waiting_candidates(_lib(), {"PP"}, max_new=7)
    assert seen["max_new"] == 7
    assert [r["videoId"] for r in rows] == ["w1", "w3"]
    assert (rows[0]["current"], rows[0]["suggested"], rows[0]["runner_up"]) == (PILE, "Techno", "Jazz")
    assert rows[0]["p_suggested"] == 0.3 and rows[0]["waiting"] == 1 and rows[0]["action"] == ""


def _row(vid, current, suggested, waiting=""):
    return {"videoId": vid, "artist": "A", "title": "T" + vid, "current": current, "p_current": 0.05,
            "suggested": suggested, "p_suggested": 0.7, "runner_up": "", "p_runner_up": 0,
            "action": "", "waiting": waiting}


@pytest.fixture
def page(flask_app):
    import app as flask_module
    os.makedirs(os.path.dirname(flask_module.REMODEL_REVIEW_FILE), exist_ok=True)
    with open(flask_module.VIBE_LIBRARY_FILE, "w") as f:
        json.dump(_lib(), f)
    with open(flask_module.REMODEL_REVIEW_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=remodel.FIELDS)
        w.writeheader()
        w.writerows([_row("w1", PILE, "Techno", 1), _row("w2", PILE, "Jazz"), _row("t1", "Techno", "Jazz")])
    return flask_module


def _mark(client, on, playlist=PILE):
    return client.post("/api/sort/remodel/playlist", json={"playlist": playlist, "on": on})


def _listed(client):
    return [(t["videoId"], t["current"], t["suggested"]) for t in client.get("/api/sort/remodel").get_json()["tracks"]]


def test_marking_lists_every_song_and_unmarking_takes_them_off(client, page):
    before = _listed(client)
    assert before == [("w2", PILE, "Jazz"), ("t1", "Techno", "Jazz")]
    assert _mark(client, True).get_json() == {"ok": True}
    d = client.get("/api/sort/remodel").get_json()
    assert d["to_sort_out"] == [PILE]
    # w2's row is from when the pile was still a class: not a guess to show.
    assert _listed(client) == [("w1", PILE, "Techno"), ("w2", PILE, None), ("w3", PILE, None),
                               ("t1", "Techno", "Jazz")]
    assert [t["waiting"] for t in d["tracks"]] == [True, True, True, False]
    assert _mark(client, False).get_json() == {"ok": True}
    assert _listed(client) == before


def test_marking_needs_a_known_playlist_and_a_plain_choice(client, page):
    assert _mark(client, True, "nope").status_code == 400
    assert _mark(client, "yes").status_code == 400
    assert client.post("/api/sort/remodel/playlist").status_code in (400, 415)


def test_a_renamed_playlist_stays_marked(client, page):
    _mark(client, True)
    lib = _lib()
    lib["playlists"][0]["title"] = "Another name"
    with open(page.VIBE_LIBRARY_FILE, "w") as f:
        json.dump(lib, f)
    assert client.get("/api/sort/remodel").get_json()["to_sort_out"] == ["Another name"]


def test_a_kept_song_is_hidden_but_one_put_back_is_listed_again(client, page):
    _mark(client, True)
    client.post("/api/sort/remodel/keep", json={"videoId": "w1", "current": PILE})
    with open(page.REMODEL_DECISIONS_FILE) as f:
        decided = json.load(f)
    decided["w2"] = {"action": "move", "from": PILE, "to": "Jazz"}   # moved out once, in the pile again
    with open(page.REMODEL_DECISIONS_FILE, "w") as f:
        json.dump(decided, f)
    assert [v for v, c, _ in _listed(client) if c == PILE] == ["w2", "w3"]


def test_the_page_offers_the_choice(client, page):
    html = client.get("/sort/misfiled").get_data(as_text=True)
    assert "Playlists to sort out" in html and "/api/sort/remodel/playlist" in html


class _SureOfThePile:
    """A model from before the mark: certain that everything belongs in the pile."""
    def predict_proba(self, X):
        return np.array([[0.97, 0.02, 0.01]] * len(X))


OLD_BUNDLE = {"backend": "mfcc", "classes": [PILE, "Techno", "Jazz"], "pipeline": _SureOfThePile(),
              "trained_at": "before the mark", "n_train": 7, "top1": 1, "top3": 1}
THRESHOLDS = {PILE: {"threshold": 0.5}, "Techno": {"threshold": 0.5}, "Jazz": {"threshold": 0.5}}


@pytest.mark.parametrize("marked", [False, True])
def test_an_old_model_never_files_into_a_playlist_marked_since(cli, monkeypatch, marked):
    # Training can fail after the mark (too little left to learn from); the old model then stays in use.
    config.ensure_dirs()
    review.save({"PP"} if marked else set())
    monkeypatch.setattr(route, "load_bundle", lambda: (OLD_BUNDLE, THRESHOLDS))
    monkeypatch.setattr(library, "load_library", lambda refresh=True: _lib())
    monkeypatch.setattr(route, "vectors_for", lambda tracks, bundle, **k: {t["videoId"]: np.ones(3) for t in tracks})
    placed = []
    monkeypatch.setattr(route, "place", lambda placements, lib: (placed.extend(placements), (len(placements), 0))[1])
    monkeypatch.setattr("sys.argv", ["vibe_route.py", "--execute"])
    route.main()
    with open(route.queue_path(), encoding="utf-8") as f:
        queued = json.load(f)["tracks"]
    if marked:
        assert placed == [] and [t["videoId"] for t in queued] == ["n1"]
        assert [o["playlist"] for o in queued[0]["options"]] == ["Techno", "Jazz"]
    else:
        assert [(p["videoId"], p["playlist"]) for p in placed] == [("n1", PILE)] and queued == []


@pytest.mark.parametrize("marked", [False, True])
def test_the_local_import_does_not_file_into_it_either(cli, tmp_path, marked):
    from vibe import local_import
    review.save({"PP"} if marked else set())
    (cli / "library.json").write_text(json.dumps(_lib()), encoding="utf-8")
    dirs = {k: tmp_path / k for k in ("import", "review", "music")}
    for d in dirs.values():
        d.mkdir()
    (dirs["import"] / "A - Song.mp3").write_bytes(b"1")
    counts = local_import.run(OLD_BUNDLE, THRESHOLDS, execute=True, import_dir=str(dirs["import"]),
                              review_dir=str(dirs["review"]), library_dir=str(dirs["music"]),
                              embed_fn=lambda path: np.ones(3), log=lambda *_: None)
    assert (counts["filed"], counts["review"]) == ((0, 1) if marked else (1, 0))


def _plan(monkeypatch, lib, guesses):
    """Run `vibe_remodel.py plan` with a stand-in for the model of filed songs."""
    config.ensure_dirs()
    rows = [{**_track(v), "label": "Techno"} for v in ("t1", "t2")]
    os.makedirs(config.EMBED_DIR, exist_ok=True)
    np.savez(os.path.join(config.EMBED_DIR, "effnet.npz"), t1=np.ones(3), t2=np.ones(3))
    monkeypatch.setattr(remodel.sweep, "load_cached", lambda *a, **k: (np.ones((2, 3)), np.array(["Techno"] * 2), {}, {}))
    monkeypatch.setattr(library, "load_library", lambda refresh=False: lib)
    monkeypatch.setattr(library, "labelled_tracks", lambda *a, **k: (rows, {}))
    monkeypatch.setattr(remodel, "find_candidates", lambda *a: [{k: v for k, v in _row("t1", "Techno", "Jazz").items()
                                                                if k != "waiting"}])
    monkeypatch.setattr(remodel, "waiting_candidates", guesses)
    monkeypatch.setattr("sys.argv", ["vibe_remodel.py", "plan"])
    remodel.main()


def test_a_failed_guess_step_keeps_the_guesses_of_last_night(cli, monkeypatch):
    monkeypatch.setattr(config, "EMBED_DIR", str(cli / "embeddings"))
    review.save({"PP"})
    path = os.path.join(config.REPORT_DIR, remodel.REVIEW_FILE)
    _plan(monkeypatch, _lib(), lambda *a: [_row("w1", PILE, "Techno", 1), _row("w2", PILE, "Jazz", 1)])
    assert [r["videoId"] for r in remodel.read_review(path)] == ["w1", "w2", "t1"]

    def fails(*a):
        raise SystemExit("No trained model.")

    lib = _lib()
    lib["playlists"][0]["tracks"].pop(1)     # w2 was sorted since: its guess is not needed any more
    with pytest.raises(SystemExit):
        _plan(monkeypatch, lib, fails)
    assert [(r["videoId"], r["suggested"]) for r in remodel.read_review(path)] == [("w1", "Techno"), ("t1", "Jazz")]


def _keep(client, vid, current):
    assert client.post("/api/sort/remodel/keep", json={"videoId": vid, "current": current}).status_code == 200


def test_a_song_in_two_marked_playlists_is_one_card_and_one_answer(client, page):
    lib = _lib()
    lib["playlists"].append({"id": "P2", "title": "Second pile", "tracks": [_track("w1")]})
    with open(page.VIBE_LIBRARY_FILE, "w") as f:
        json.dump(lib, f)
    _mark(client, True)
    _mark(client, True, "Second pile")
    assert [v for v, _, _ in _listed(client)].count("w1") == 1
    _keep(client, "w1", PILE)
    assert "w1" not in [v for v, _, _ in _listed(client)]


def test_a_keep_in_one_playlist_does_not_undo_the_keep_in_another(client, page):
    # w3 is in the pile and in Techno, where the model thinks it does not belong either.
    with open(page.REMODEL_REVIEW_FILE, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=remodel.FIELDS).writerow(_row("w3", "Techno", "Jazz"))
    _mark(client, True)
    assert [c for v, c, _ in _listed(client) if v == "w3"] == [PILE]
    _keep(client, "w3", PILE)
    assert [c for v, c, _ in _listed(client) if v == "w3"] == ["Techno"]
    _keep(client, "w3", "Techno")
    assert [c for v, c, _ in _listed(client) if v == "w3"] == []


def test_a_move_forgets_only_the_keeps_of_its_own_two_playlists(client, page, monkeypatch):
    import scripts.vibe.moves as moves
    import scripts.ytmusic_auth as auth
    monkeypatch.setattr(auth, "headers_to_ytmusic", lambda: None)
    monkeypatch.setattr(moves, "move_track", lambda *a: None)
    _keep(client, "w3", PILE)
    _keep(client, "w3", "Techno")
    assert client.post("/api/sort/remodel/move",
                       json={"videoId": "w3", "current": "Techno", "target": "Jazz"}).status_code == 200
    with open(page.REMODEL_DECISIONS_FILE) as f:
        assert json.load(f)["w3"]["kept"] == [PILE]
