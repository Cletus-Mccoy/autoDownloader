"""The proposed groups and the list of the Splits tab follow the library, without a button."""
import json

import numpy as np

from tests.test_groups import _library
from tests.test_groups_api import vibe  # noqa: F401 (fixture)
from vibe import groups


def test_refresh_looks_only_at_what_changed():
    lib, vectors = _library(np.random.default_rng(0))
    first, again = groups.refresh({}, lib, vectors, "1")
    assert again == ["H", "O"] and first["H"]["verdict"] == "3 groups" and first["H"]["at"] == "1"
    first["H"]["groups"][0]["proposed_name"] = "Mine"

    same, again = groups.refresh(first, lib, vectors, "2")
    assert again == [] and same["H"]["groups"][0]["proposed_name"] == "Mine" and same["H"]["at"] == "1"

    lib["playlists"][1]["tracks"] = lib["playlists"][1]["tracks"][:30]       # O: 40 -> 30
    lib["playlists"][0]["tracks"].pop()                                       # H: one song less
    later, again = groups.refresh(first, lib, vectors, "3")
    assert again == ["O"] and later["O"]["tracks"] == 30 and later["H"]["at"] == "1"


def test_refresh_drops_renamed_and_kept_playlists():
    lib, vectors = _library(np.random.default_rng(0))
    first, _ = groups.refresh({}, lib, vectors, "1")
    lib["playlists"][1]["title"] = "O2"
    now, again = groups.refresh(first, lib, vectors, "2", skip=("H",))
    assert set(now) == {"O2"} and again == ["O2"]


def test_refresh_gives_the_same_answer_as_discover():
    lib, vectors = _library(np.random.default_rng(0))
    got, _ = groups.refresh({}, lib, vectors, "1")
    plain = {t: {k: v for k, v in p.items() if k not in ("at", "songs")} for t, p in got.items()}
    assert plain == groups.discover(lib, vectors)


def test_the_page_lists_the_library_as_it_is(client, vibe):  # noqa: F811
    d = client.get("/api/sort/groups").get_json()
    assert d["library"] == {"H": 60, "O": 40, "S": 8}         # S too: small, but it exists
    stored = json.load(open(vibe / "groups.json"))
    stored["playlists"]["H"]["songs"] = ["u0"]
    json.dump(stored, open(vibe / "groups.json", "w"))
    assert "songs" not in client.get("/api/sort/groups").get_json()["playlists"]["H"]


def test_the_nightly_run_renews_the_splits_tab(monkeypatch):
    import scheduler
    monkeypatch.delenv("VIBE_LLM_URL", raising=False)
    assert [a[2:] for _, a in scheduler.splits_steps()] == [["refresh"]]
    monkeypatch.setenv("VIBE_LLM_URL", "http://x/v1")
    monkeypatch.setenv("VIBE_LLM_MODEL", "m")
    assert [a[2:] for _, a in scheduler.splits_steps()] == [["refresh"], ["name", "--missing"]]
