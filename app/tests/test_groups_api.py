"""The groups on the Sorter page's Splits tab: the endpoints over vibe/groups.py."""
import io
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


def test_the_plot_knows_the_groups(client, vibe):
    def plot(title="H"):
        d = client.get("/api/sort/split", query_string={"playlist": title}).get_json()
        return d["groups"], d["points"]

    # Proposed: the split itself, every track in its nearest group, in the proposal's order.
    state, points = plot()
    proposal = json.load(open(vibe / "groups.json"))["playlists"]["H"]["groups"]
    assert state == "proposed"
    assert [sum(p["g"] == i for p in points) for i in range(3)] == [g["size"] for g in proposal]
    first = {e["videoId"] for e in proposal[0]["examples"]}
    assert {p["g"] for p in points if p["videoId"] in first} == {0}

    # Kept: the kept groups' own members, the rest in none.
    client.post("/api/sort/groups/confirm", json={"playlist": "H", "names": {"3": "Jazz"}})
    state, points = plot()
    m = client.get("/api/sort/groups/members", query_string={"playlist": "H"}).get_json()["groups"]["Jazz"]
    assert state == "kept" and {p["g"] for p in points} == {0, None}
    assert {p["videoId"] for p in points if p["g"] == 0} == {t["videoId"] for t in m}

    assert plot("O")[0] is None and {p["g"] for p in plot("O")[1]} == {None}


def test_the_plot_ignores_groups_of_another_backend(client, vibe):
    doc = json.load(open(vibe / "groups.json"))
    for g in doc["playlists"]["H"]["groups"]:
        g["centroid"] = g["centroid"][:-1]
    json.dump(doc, open(vibe / "groups.json", "w"))
    d = client.get("/api/sort/split", query_string={"playlist": "H"}).get_json()
    assert d["groups"] is None and len(d["points"]) == 60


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


# ── another name for one group ────────────────────────────────────────

@pytest.fixture
def model(monkeypatch, tmp_path):
    """A model that answers from a list; returns (answers, prompts, requests)."""
    key = tmp_path / "key"
    key.write_text("sk-test\n")
    monkeypatch.setenv("VIBE_LLM_URL", "http://llm/v1")
    monkeypatch.setenv("VIBE_LLM_MODEL", "m")
    monkeypatch.setenv("VIBE_LLM_KEY_FILE", str(key))
    answers, prompts, requests = [], [], []

    def urlopen(req, timeout=None):
        prompts.append(json.loads(req.data)["messages"][0]["content"])
        requests.append(req)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer()
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": answer}}]}).encode())
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return answers, prompts, requests


def _group(vibe, number=1):
    return next(g for g in json.load(open(vibe / "groups.json"))["playlists"]["H"]["groups"] if g["number"] == number)


def test_another_name_never_repeats_an_offer(client, vibe, model):
    answers, prompts, requests = model
    answers += ['{"names": ["Jazz hop", "Soul Grit", "Unused"]}', '```json\n{"names": ["SOUL GRIT"]}\n```',
                '{"names": ["soul grit", " Dusty Loops "]}']
    url = "/api/sort/groups/another-name"
    r = client.post(url, json={"playlist": "H", "number": 1, "avoid": ["Jazz Hop"]})
    assert r.status_code == 200 and r.get_json()["name"] == "Soul Grit"
    assert "Jazz Hop" in prompts[0] and requests[0].full_url == "http://llm/v1/chat/completions"
    assert requests[0].get_header("Authorization") == "Bearer sk-test"
    # The second click: the model repeats itself once, the page never sees it.
    assert client.post(url, json={"playlist": "H", "number": 1}).get_json()["name"] == "Dusty Loops"
    assert len(prompts) == 3 and "Soul Grit" in prompts[1]
    g = _group(vibe)
    assert g["proposed_name"] == "Dusty Loops" and g["names_offered"] == ["Soul Grit", "Dusty Loops"]
    assert "proposed_name" in _group(vibe, 2) and _group(vibe, 2)["proposed_name"] is None
    assert not (vibe / "groups_confirmed.json").exists()


def test_another_name_differs_from_the_other_groups(client, vibe, model):
    answers, _, _ = model
    answers += ['{"names": ["Peak Time"]}', '{"names": ["peak time", "Warehouse"]}']
    url = "/api/sort/groups/another-name"
    assert client.post(url, json={"playlist": "H", "number": 1}).get_json()["name"] == "Peak Time"
    assert client.post(url, json={"playlist": "H", "number": 2}).get_json()["name"] == "Warehouse"


def test_another_name_avoids_names_kept_in_other_playlists(client, vibe, model):
    answers, prompts, _ = model
    json.dump({"Other": [{"name": "Taken Name"}]}, open(vibe / "groups_confirmed.json", "w"))
    answers += ['{"names": ["taken name", "Free Name"]}']
    r = client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 2})
    assert r.get_json()["name"] == "Free Name" and "Taken Name" in prompts[0]


@pytest.mark.parametrize("body, needle", [
    ({"playlist": "H"}, "expected"),
    ({"playlist": "H", "number": "x"}, "expected"),
    ({"playlist": "H", "number": 1, "avoid": "x"}, "expected"),
    ({"playlist": "H", "number": 9}, "no group 9"),
    ({"playlist": "O", "number": 1}, "no group 1"),
])
def test_another_name_refuses_bad_input(client, vibe, model, body, needle):
    r = client.post("/api/sort/groups/another-name", json=body)
    assert r.status_code == 400 and needle in r.get_json()["error"]


def test_another_name_when_the_model_fails_or_repeats(client, vibe, model):
    answers, _, _ = model
    before = (vibe / "groups.json").read_text()
    answers += [OSError("refused http://secret-host"), "no json", '{"names": "x"}', '{"names": [5, "  "]}']
    r = client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 1})
    assert r.status_code == 502 and "secret-host" not in r.get_json()["error"]
    r = client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 1})
    assert r.status_code == 502 and "type your own" in r.get_json()["error"]
    assert (vibe / "groups.json").read_text() == before


def test_another_name_leaves_the_file_to_a_run(client, vibe, model):
    import app as flask_module
    answers, _, _ = model
    flask_module._groups_job["state"] = "running"
    assert client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 1}).status_code == 409
    flask_module._groups_job["state"] = "idle"

    # A run finishes while the model is thinking: its new proposals stay as they are.
    new = {"backend": "effnet", "at": "2026-12-29T09:00:00", "playlists": {}}

    def slow():
        groups.save(str(vibe / "groups.json"), new)
        return '{"names": ["Late Name"]}'
    answers.append(slow)
    assert client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 1}).get_json()["name"] == "Late Name"
    assert json.load(open(vibe / "groups.json")) == new


def test_another_name_needs_a_model(client, vibe):
    r = client.post("/api/sort/groups/another-name", json={"playlist": "H", "number": 1})
    assert r.status_code == 400 and "VIBE_LLM_URL" in r.get_json()["error"]
