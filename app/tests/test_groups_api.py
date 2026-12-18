"""The Sorter page's Groups tab: the endpoints over vibe/groups.py."""
import json
import pathlib
import subprocess

import numpy as np
import pytest

from vibe import groups
from tests.test_groups import _library


@pytest.fixture
def vibe(flask_app, monkeypatch):
    """A library where H holds three sounds and O one, embedded, with proposals."""
    import app as flask_module
    monkeypatch.setattr(flask_module, "_groups_job", {"state": "idle", "steps": [], "started": None,
                                                      "finished": None, "error": None})
    monkeypatch.delenv("VIBE_LLM_URL", raising=False)
    monkeypatch.delenv("VIBE_LLM_MODEL", raising=False)
    root = pathlib.Path(flask_module.VIBE_DIR)
    (root / "embeddings").mkdir(exist_ok=True)
    lib, vectors = _library(np.random.default_rng(0))
    np.savez_compressed(root / "embeddings" / "effnet.npz", **vectors)
    json.dump(lib, open(flask_module.VIBE_LIBRARY_FILE, "w"))
    json.dump({"backend": "effnet", "thresholds": {}}, open(root / "thresholds.json", "w"))
    (root / "audio" / "u0.m4a").write_bytes(b"\x00")
    groups.save(str(root / "groups.json"), {"backend": "effnet", "at": "2026-12-18T22:00:00",
                                            "playlists": groups.discover(lib, vectors)})
    return root


def test_nothing_yet(client, flask_app, monkeypatch):
    import app as flask_module
    monkeypatch.setattr(flask_module, "_groups_job", {"state": "idle", "steps": [], "started": None,
                                                      "finished": None, "error": None})
    d = client.get("/api/sort/groups").get_json()
    assert d["playlists"] == {} and d["confirmed"] == {} and d["job"]["state"] == "idle"


def test_proposals_are_served_without_centroids(client, vibe):
    d = client.get("/api/sort/groups").get_json()
    assert d["at"] == "2026-12-18T22:00:00" and d["llm"] is False
    assert d["playlists"]["O"]["verdict"] == "one sound"
    h = d["playlists"]["H"]
    assert [g["size"] for g in h["groups"]] == [24, 20, 16]
    assert all("centroid" not in g for g in h["groups"])
    first = h["groups"][0]["examples"]
    assert {e["has_preview"] for e in first if e["videoId"] == "u0"} == {True}
    assert all("has_preview" in e for g in h["groups"] for e in g["examples"])


def test_keep_rename_remove_round_trip(client, vibe):
    r = client.post("/api/sort/groups/confirm", json={"playlist": "H", "names": {"1": " Uplift ", "3": "Jazz"}})
    assert r.status_code == 200 and r.get_json()["groups"] == ["Uplift", "Jazz"]
    stored = json.load(open(vibe / "groups_confirmed.json"))
    assert [g["name"] for g in stored["H"]] == ["Uplift", "Jazz"] and "centroid" in stored["H"][0]
    assert client.get("/api/sort/groups").get_json()["confirmed"]["H"][0]["name"] == "Uplift"

    m = client.get("/api/sort/groups/members", query_string={"playlist": "H"}).get_json()
    assert {t["artist"] for t in m["groups"]["Uplift"]} == {"u"}
    assert {t["artist"] for t in m["groups"]["Jazz"]} == {"j"}
    assert client.get("/api/sort/groups/members", query_string={"playlist": "O"}).status_code == 404

    r = client.post("/api/sort/groups/rename", json={"playlist": "H", "name": "Jazz", "new_name": "Jazzy"})
    assert r.get_json()["groups"] == ["Uplift", "Jazzy"]
    r = client.post("/api/sort/groups/rename", json={"playlist": "H", "name": "Jazzy", "new_name": "uplift"})
    assert r.status_code == 400 and "already used" in r.get_json()["error"]
    assert client.post("/api/sort/groups/rename", json={"playlist": "H", "name": "nope", "new_name": "x"}).status_code == 404

    r = client.post("/api/sort/groups/remove", json={"playlist": "H", "name": "Jazzy"})
    assert r.get_json()["groups"] == ["Uplift"]
    r = client.post("/api/sort/groups/remove", json={"playlist": "H"})
    assert r.get_json()["groups"] == [] and "H" not in json.load(open(vibe / "groups_confirmed.json"))
    assert client.post("/api/sort/groups/remove", json={"playlist": "H"}).status_code == 404


@pytest.mark.parametrize("body, needle", [
    ({"playlist": "H", "names": {}}, "at least one"),
    ({"playlist": "H", "names": {"1": "   "}}, "needs a name"),
    ({"playlist": "H", "names": {"1": "x" * 61}}, "at most"),
    ({"playlist": "H", "names": {"one": "x"}}, "number expected"),
    ({"playlist": "H", "names": {"9": "x"}}, "no group 9"),
    ({"playlist": "O", "names": {"1": "x"}}, "no groups proposed"),
    ({"playlist": "H", "names": {"1": "Same", "2": "same"}}, "already used"),
])
def test_keep_refuses_bad_input(client, vibe, body, needle):
    r = client.post("/api/sort/groups/confirm", json=body)
    assert r.status_code == 400 and needle in r.get_json()["error"]
    assert not (vibe / "groups_confirmed.json").exists()


def _fake_run(calls, rc=0):
    def run(argv, **kw):
        calls.append((argv, kw["env"]["VIBE_DATA_DIR"]))
        return subprocess.CompletedProcess(argv, rc, stdout="", stderr="" if rc == 0 else "boom\nlast line")
    return run


def test_discover_runs_in_the_background(client, vibe, monkeypatch):
    import app as flask_module
    calls = []
    monkeypatch.setattr(flask_module.subprocess, "run", _fake_run(calls))
    r = client.post("/api/sort/groups/discover", json={})
    assert r.status_code == 202 and r.get_json()["started"] == ["discover"]
    flask_module._groups_thread.join(5)
    assert [c[0][-1] for c in calls] == ["discover"] and calls[0][1] == str(vibe)
    assert calls[0][0][-2].endswith("vibe_groups.py")
    job = client.get("/api/sort/groups").get_json()["job"]
    assert job["state"] == "done" and job["error"] is None


def test_discover_names_when_a_model_is_set_and_redo(client, vibe, monkeypatch):
    import app as flask_module
    calls = []
    monkeypatch.setattr(flask_module.subprocess, "run", _fake_run(calls))
    monkeypatch.setenv("VIBE_LLM_URL", "http://llm/v1")
    monkeypatch.setenv("VIBE_LLM_MODEL", "m")
    assert client.post("/api/sort/groups/discover", json={"redo": True}).get_json()["started"] == ["discover --redo", "name"]
    flask_module._groups_thread.join(5)
    assert [c[0][-2:] for c in calls] == [["discover", "--redo"], [calls[1][0][-2], "name"]]
    assert calls[1][0][-2].endswith("vibe_groups.py")


def test_naming_alone_needs_a_model(client, vibe):
    r = client.post("/api/sort/groups/discover", json={"only": "name"})
    assert r.status_code == 400 and "VIBE_LLM_URL" in r.get_json()["error"]


def test_a_failed_run_reports_its_last_lines(client, vibe, monkeypatch):
    import app as flask_module
    monkeypatch.setattr(flask_module.subprocess, "run", _fake_run([], rc=1))
    client.post("/api/sort/groups/discover", json={})
    flask_module._groups_thread.join(5)
    job = client.get("/api/sort/groups").get_json()["job"]
    assert job["state"] == "failed" and job["error"] == "discover: boom / last line"


def test_one_run_at_a_time(client, vibe, monkeypatch):
    import app as flask_module
    flask_module._groups_job["state"] = "running"
    r = client.post("/api/sort/groups/discover", json={})
    assert r.status_code == 409
