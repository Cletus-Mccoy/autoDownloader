"""The sorter's kept groups as read-only playlists in the player (scripts/group_playlists.py)."""
import json
import os
import types

import pytest

from scripts import group_playlists
from tests.test_group_playlists import _kept
from tests.test_musiclib import _wav
from vibe import groups as sorter_groups

URL = "/api/library/group-playlists"


def _yt(vid, title, path=None):
    return {"id": vid, "source": "youtube", "artist": "A", "title": title, "path": path, "similarity": 0.9}


@pytest.fixture
def env(client, flask_app, data_dir, tmp_path, monkeypatch):
    """Two downloads that carry a YouTube id, one that does not, one own file, and a writer for the nightly file."""
    import app as m
    import scripts.housekeeping as hk
    import housekeeping as hk_cron
    dl, music = tmp_path / "dl", tmp_path / "music"
    monkeypatch.setattr(m, "DOWNLOAD_DIR", str(dl))
    for name in ("HOUSE/A - One.wav", "HOUSE/A - Two.wav", "HOUSE/A - NoId.wav"):
        _wav(dl / name)
    _wav(music / "Deep" / "Me - Own.wav")
    ids = {"A - One.wav": "v1", "A - Two.wav": "v2"}
    for mod in (hk, hk_cron):
        monkeypatch.setattr(mod, "video_id", lambda p: ids.get(os.path.basename(p)))
    lib = m.get_library()
    lib.scan()

    def write(groups, version=1):
        doc = {"version": version, "computed_at": "2026-12-19T03:41:07Z",
               "roots": {"youtube": str(dl), "local": str(music)}, "groups": groups}
        with open(f"{m.VIBE_DIR}/group_playlists.json", "w") as f:
            json.dump(doc, f)
    yield types.SimpleNamespace(client=client, lib=lib, dl=dl, write=write, file=f"{m.VIBE_DIR}/group_playlists.json")
    for p in list(dl.rglob("*.wav")) + list(music.rglob("*.wav")):      # the library is shared by the session
        p.unlink()
    lib.scan(force=True)


def test_no_file_means_no_groups(env):
    assert env.client.get(URL).get_json() == []
    assert env.client.get(f"{URL}/abc").status_code == 404


@pytest.mark.parametrize("text", ["{broken", "[]", '{"version": 1}', '{"version": 1, "groups": ["x", {"name": "a"}]}',
                                  '{"version": 2, "groups": [{"name": "a", "playlist": "P", "tracks": []}]}'])
def test_a_file_the_player_cannot_use_means_no_groups(env, text):
    with open(env.file, "w") as f:
        f.write(text)
    assert env.client.get(URL).get_json() == []


def test_groups_come_with_their_playlist_and_what_is_missing(env):
    env.write([{"name": "Peak", "playlist": "TECHNO", "tracks": []},
               {"name": "Warm", "playlist": "HOUSE", "tracks": [_yt("v1", "One"), _yt("v9", "Nine")]},
               {"name": "Deep", "playlist": "HOUSE", "tracks": [_yt("v2", "Two")]}])
    got = env.client.get(URL).get_json()
    assert [(g["playlist"], g["name"], g["kind"], g["tracks"], g["missing"]) for g in got] == [
        ("HOUSE", "Deep", "group", 1, 0), ("HOUSE", "Warm", "group", 1, 1), ("TECHNO", "Peak", "group", 0, 0)]
    assert got[1]["duration"] == 1 and len({g["id"] for g in got}) == 3


def test_a_group_lists_its_tracks_in_order_with_the_missing_one_marked(env):
    env.write([{"name": "Warm", "playlist": "HOUSE", "tracks": [
        _yt("v9", "Nine"), _yt("v2", "Two"),
        _yt("v7", "NoId", "HOUSE/A - NoId.wav"),                       # found by its path
        {"id": "lf-1", "source": "local", "artist": "Me", "title": "Own", "path": "Deep/Me - Own.wav"}]}])
    gid = env.client.get(URL).get_json()[0]["id"]
    d = env.client.get(f"{URL}/{gid}").get_json()
    assert (d["name"], d["playlist"], d["kind"]) == ("Warm", "HOUSE", "group")
    assert [(t["title"], t["available"]) for t in d["tracks"]] == [
        ("Nine", False), ("Two", True), ("NoId", True), ("Own", True)]
    assert d["tracks"][0]["id"] is None
    assert all(env.client.get(f"/api/stream/{t['id']}").status_code == 200 for t in d["tracks"][1:])


def test_a_file_moved_since_the_night_is_still_found(env):
    env.write([{"name": "Warm", "playlist": "HOUSE", "tracks": [_yt("v1", "One", "HOUSE/A - One.wav")]}])
    (env.dl / "TECHNO").mkdir()
    os.rename(env.dl / "HOUSE" / "A - One.wav", env.dl / "TECHNO" / "A - One.wav")
    env.lib.note_moved(str(env.dl), "HOUSE/A - One.wav", "TECHNO/A - One.wav")
    gid = env.client.get(URL).get_json()[0]["id"]
    track = env.client.get(f"{URL}/{gid}").get_json()["tracks"][0]
    assert track["available"] and track["relpath"] == "TECHNO/A - One.wav"


def test_groups_are_read_only_and_stay_out_of_the_normal_playlists(env):
    env.write([{"name": "Warm", "playlist": "HOUSE", "tracks": [_yt("v1", "One")]}])
    gid = env.client.get(URL).get_json()[0]["id"]
    assert {env.client.open(f"{URL}/{gid}", method=m).status_code for m in ("POST", "PATCH", "DELETE")} == {405}
    assert "group" not in {p["kind"] for p in env.client.get("/api/library/playlists").get_json()}


def test_the_player_reads_what_the_nightly_step_writes(env):
    lib, vectors, confirmed = _kept()
    roots = {"youtube": str(env.dl)}
    member = sorter_groups.group_playlists(lib, vectors, confirmed, {}, roots)["groups"][0]["tracks"][0]["id"]
    doc = sorter_groups.group_playlists(lib, vectors, confirmed, {member: str(env.dl / "HOUSE" / "A - NoId.wav")}, roots)
    sorter_groups.save(env.file, doc)
    got = group_playlists.overview(env.lib, env.file)
    assert [g["name"] for g in got] == ["Boom bap", "UK rap"]
    assert sum(g["tracks"] for g in got) == 1 and all(g["missing"] for g in got)
