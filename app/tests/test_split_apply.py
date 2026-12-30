"""Splits that take effect: playlists on YouTube Music, songs and own files moved."""
import json
import os
import pathlib

import pytest

from vibe import groups
from tests.test_groups_api import vibe  # noqa: F401  the library with proposals

NAMES = {"1": "Uplift", "2": "Gangsta"}


class YouTube:
    """Playlists by id, with what a move needs; refuses what `refuse` says."""

    def __init__(self, lib):
        self.lists = {p["id"]: [t["videoId"] for t in p["tracks"]] for p in lib["playlists"]}
        self.titles, self.owned, self.refuse = {}, True, set()

    def get_account_info(self):
        return {"accountName": "test"}

    def create_playlist(self, title, description, privacy_status):
        assert privacy_status == "PRIVATE"
        pid = f"new-{len(self.titles)}"
        self.titles[pid], self.lists[pid] = title, []
        return pid

    def get_playlist(self, pid, limit=None):
        return {"owned": self.owned, "tracks": [{"videoId": v, "setVideoId": f"{pid}:{v}"} for v in self.lists[pid]]}

    def add_playlist_items(self, pid, videos, duplicates=False):
        if videos[0] in self.refuse:
            raise RuntimeError("HTTP 403")
        self.lists[pid] += videos

    def remove_playlist_items(self, pid, videos):
        self.lists[pid].remove(videos[0]["videoId"])

    def named(self, title):
        return self.lists[next(i for i, t in self.titles.items() if t == title)]


@pytest.fixture
def yt(flask_app, vibe, monkeypatch):  # noqa: F811
    import app as flask_module
    import sort_api
    from scripts import ytmusic_auth
    tube = YouTube(json.load(open(flask_module.VIBE_LIBRARY_FILE)))
    monkeypatch.setattr(ytmusic_auth, "headers_to_ytmusic", lambda *a, **k: tube)
    monkeypatch.setattr(sort_api, "_split_pause", lambda seconds=None: sort_api._split_stop.is_set())
    monkeypatch.setattr(sort_api, "_split_thread", None)
    monkeypatch.setattr(sort_api, "_relocate_download", lambda *a: {})
    monkeypatch.setattr(sort_api, "_split_local", lambda: (None, {}))
    return tube


def post(client, path, **body):
    import sort_api
    r = client.post("/api/sort/groups/" + path, json=body)
    if sort_api._split_thread:
        sort_api._split_thread.join(20)
        assert not sort_api._split_thread.is_alive()
    return r


def split(client, title="H"):
    return client.get("/api/sort/groups").get_json()["splits"].get(title)


def test_a_dry_run_counts_and_changes_nothing(client, vibe, yt):  # noqa: F811
    r = post(client, "apply", playlist="H", names=NAMES, dry_run=True)
    d = r.get_json()
    assert r.status_code == 200 and set(d["songs"]) == {"Uplift", "Gangsta"} and min(d["songs"].values()) > 0
    assert not yt.titles and split(client) is None and not (vibe / "groups_confirmed.json").exists()


def test_the_split_moves_the_songs_and_undo_brings_them_back(client, vibe, yt):  # noqa: F811
    before = sorted(yt.lists["H"])
    d = post(client, "apply", playlist="H", names=NAMES).get_json()
    assert sorted(yt.titles.values()) == ["Gangsta", "Uplift"]
    assert {n: len(yt.named(n)) for n in NAMES.values()} == d["songs"]
    assert all(v.startswith("u") for v in yt.named("Uplift")) and all(v.startswith("g") for v in yt.named("Gangsta"))
    assert sorted(yt.lists["H"] + yt.named("Uplift") + yt.named("Gangsta")) == before
    s = split(client)
    assert s["state"] == "done" and s["holds"] and s["songs_moved"] == s["songs"] == sum(d["songs"].values())
    lib = json.load(open(vibe / "library.json"))
    assert {t["videoId"] for p in lib["playlists"] if p["title"] == "Uplift" for t in p["tracks"]} == set(yt.named("Uplift"))
    # the names are playlists now
    for path, body in (("rename", {"name": "Uplift", "new_name": "X"}), ("remove", {}), ("confirm", {"names": NAMES}),
                       ("apply", {"names": NAMES})):
        assert post(client, path, playlist="H", **body).status_code == 409

    assert post(client, "apply/undo", playlist="H").status_code == 202
    assert sorted(yt.lists["H"]) == before and not yt.named("Uplift")
    assert split(client)["state"] == "undone" and not split(client)["holds"]
    assert post(client, "rename", playlist="H", name="Uplift", new_name="X").status_code == 200


def test_three_refusals_stop_it_and_continue_goes_on(client, vibe, yt):  # noqa: F811
    yt.refuse = set(yt.lists["H"])
    post(client, "apply", playlist="H", names=NAMES)
    s = split(client)
    assert s["state"] == "stopped" and "refused 3 songs" in s["error"] and s["songs_moved"] == 0
    yt.refuse = set()
    assert post(client, "apply/continue", playlist="H").status_code == 202
    assert split(client)["state"] == "done" and len(yt.titles) == 2     # no second pair of playlists


def test_one_refused_song_is_not_called_done(client, vibe, yt):  # noqa: F811
    yt.refuse = {"u0"}
    post(client, "apply", playlist="H", names={"1": "Uplift"})
    s = split(client)
    assert s["state"] == "stopped" and s["songs_moved"] == s["songs"] - 1 and s["error"].startswith("1 songs")


def test_a_song_the_owner_moved_meanwhile_is_left_alone(client, vibe, yt):  # noqa: F811
    yt.lists["H"].remove("u0")
    lib = json.load(open(vibe / "library.json"))
    assert any(t["videoId"] == "u0" for p in lib["playlists"] for t in p["tracks"])   # the cache still says H
    post(client, "apply", playlist="H", names={"1": "Uplift"})
    assert split(client)["state"] == "done" and "u0" not in yt.named("Uplift")


def test_a_restart_goes_on_with_the_running_split(client, flask_app, vibe, yt):  # noqa: F811
    import sort_api
    post(client, "apply", playlist="H", names=NAMES)
    jobs = json.load(open(vibe / "split_jobs.json"))
    job = jobs["H"]
    for m in job["moves"][:4]:                       # as if it had been cut off before these
        m["done"] = False
        yt.lists[job["playlists"][m["target"]]].remove(m["videoId"])
        yt.lists["H"].append(m["videoId"])
    job["state"] = "running"
    json.dump(jobs, open(vibe / "split_jobs.json", "w"))
    sort_api._split_thread = None
    assert sort_api.resume_splits(flask_app)
    sort_api._split_thread.join(20)
    assert split(client)["state"] == "done" and split(client)["songs_moved"] == len(job["moves"])
    assert not sort_api.resume_splits(flask_app)     # nothing left to go on with


def test_refused_before_anything_changes(client, vibe, yt):  # noqa: F811
    assert "already a playlist" in post(client, "apply", playlist="H", names={"1": "O"}).get_json()["error"]
    assert "download folder" in post(client, "apply", playlist="H", names={"1": "A/B", "2": "A B"}).get_json()["error"]
    assert "leaves playlists named" in post(client, "apply", playlist="H", names={"1": "Recap"}).get_json()["error"]
    assert post(client, "apply", playlist="H").status_code == 400           # nothing kept
    yt.owned = False
    assert "someone else's" in post(client, "apply", playlist="H", names=NAMES).get_json()["error"]
    assert not yt.titles and split(client) is None and not (vibe / "groups_confirmed.json").exists()
    assert post(client, "apply/undo", playlist="H").status_code == 404


@pytest.fixture
def own(vibe, yt, tmp_path, monkeypatch):  # noqa: F811
    """Own files in <library>/Hip, one per group and one in a folder of the owner's."""
    import numpy as np
    import sort_api
    from scripts.vibe import local_train
    base = tmp_path / "own"
    (base / "Hip" / "album").mkdir(parents=True)
    kept = json.load(open(vibe / "groups.json"))["playlists"]["H"]["groups"]
    centre = {g["number"]: np.asarray(g["centroid"], dtype=np.float32) for g in kept}
    vectors = {}
    for name, number in (("one.mp3", 1), ("two.mp3", 2), ("three.mp3", 3), ("album/four.mp3", 1)):
        f = base / "Hip" / name
        f.write_bytes(name.encode())
        vectors[local_train.file_key(str(f))] = centre[number]
    monkeypatch.setattr(sort_api, "_split_local", lambda: (str(base), {"H": "Hip"}))
    monkeypatch.setattr(local_train, "load_cache", lambda *a, **k: (vectors, {}))
    monkeypatch.setattr(local_train, "cache_backend", lambda: "effnet")
    return base


def test_own_files_go_into_a_folder_per_group_and_back(client, own):
    base = own

    def tree():
        return sorted(str(p.relative_to(base / "Hip")) for p in (base / "Hip").rglob("*.mp3"))
    before = tree()
    # group 3 is not kept: with only one and two kept its file is near neither
    post(client, "apply", playlist="H", names=NAMES)
    assert tree() == ["Gangsta/two.mp3", "Uplift/one.mp3", "album/four.mp3", "three.mp3"]
    assert split(client)["files_moved"] == 2
    post(client, "apply", playlist="H")               # a second pass finds nothing new and forgets nothing
    assert split(client)["files_moved"] == 2
    post(client, "apply/undo", playlist="H")
    assert tree() == before and not (base / "Hip" / "Uplift").exists()


def test_a_download_is_not_an_own_file(client, own, monkeypatch, tmp_path):
    import shutil

    import app as flask_module
    (tmp_path / "dl" / "Hip").mkdir(parents=True)     # the same share under another mount
    shutil.copy2(own / "Hip" / "one.mp3", tmp_path / "dl" / "Hip" / "one.mp3")
    monkeypatch.setattr(flask_module, "DOWNLOAD_DIR", str(tmp_path / "dl"))
    post(client, "apply", playlist="H", names=NAMES)
    assert (own / "Hip" / "one.mp3").exists() and (own / "Hip" / "Gangsta" / "two.mp3").exists()


def test_own_files_stay_when_another_backend_embedded_them(client, own, monkeypatch):
    from scripts.vibe import local_train
    monkeypatch.setattr(local_train, "cache_backend", lambda: "mfcc")
    post(client, "apply", playlist="H", names=NAMES)
    s = split(client)
    assert s["state"] == "done" and s["files"] == 0 and s["songs_moved"] > 0 and (own / "Hip" / "one.mp3").exists()


def test_a_file_is_never_overwritten(tmp_path):
    from vibe import split_apply
    (tmp_path / "a").mkdir()
    (tmp_path / "x.mp3").write_text("mine")
    (tmp_path / "a" / "x.mp3").write_text("other")
    assert not split_apply.move_file(str(tmp_path), {"from": "x.mp3", "to": "a/x.mp3"})
    assert (tmp_path / "x.mp3").read_text() == "mine" and (tmp_path / "a" / "x.mp3").read_text() == "other"


def test_the_page_offers_the_split(client, vibe):  # noqa: F811
    page = client.get("/sort/stats").get_data(as_text=True)
    assert "Split the playlist" in page and "Only keep as groups" in page
