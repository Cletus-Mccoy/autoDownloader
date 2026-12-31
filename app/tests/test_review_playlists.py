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
