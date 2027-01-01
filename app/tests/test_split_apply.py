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
        self.keep, self.quiet, self.unreadable, self.calls = set(), set(), set(), []     # keep: a remove of these fails

    def get_account_info(self):
        return {"accountName": "test"}

    def create_playlist(self, title, description, privacy_status):
        assert privacy_status == "PRIVATE"
        assert not {"<", ">"} & set(title)
        pid = f"new-{len(self.titles)}"
        self.titles[pid], self.lists[pid] = title, []
        return pid

    def get_library_playlists(self, limit=None):
        return [{"playlistId": i, "title": self.titles.get(i, i)} for i in self.lists]

    def get_playlist(self, pid, limit=None):
        if pid in self.unreadable or pid not in self.lists:
            raise KeyError("contents")
        return {"owned": self.owned, "tracks": [{"videoId": v, "setVideoId": f"{pid}:{v}"} for v in self.lists[pid]]}

    def add_playlist_items(self, pid, videos, duplicates=False):
        self.calls.append(videos[0])
        if videos[0] in self.refuse:
            raise RuntimeError("HTTP 403")
        if videos[0] in self.lists[pid]:
            raise RuntimeError("HTTP 400: Precondition check failed.")
        if videos[0] in self.quiet:             # a refusal inside an HTTP 200 reply
            return {"status": "STATUS_FAILED"}
        self.lists[pid] += videos
        return {"status": "STATUS_SUCCEEDED"}

    def remove_playlist_items(self, pid, videos):
        if videos[0]["videoId"] in self.keep:
            raise RuntimeError("HTTP 500")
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
    """One request, and the end of the split it starts. names keeps the groups first, as the page does."""
    import sort_api
    if path == "apply" and body.get("names"):
        kept = client.post("/api/sort/groups/confirm", json=body)
        if kept.status_code != 200:
            return kept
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
    assert not yt.titles and split(client) is None


def test_only_kept_groups_can_be_split(client, vibe, yt):  # noqa: F811
    r = client.post("/api/sort/groups/apply", json={"playlist": "H", "names": NAMES})
    assert r.status_code == 400 and "keep the groups" in r.get_json()["error"]
    assert not yt.titles and not (vibe / "groups_confirmed.json").exists()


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
    yt.owned = False
    assert "someone else's" in post(client, "apply", playlist="H", names=NAMES).get_json()["error"]
    assert "< or >" in post(client, "apply", playlist="H", names={"1": "90s > 00s"}).get_json()["error"]
    assert not yt.titles and split(client) is None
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
    assert "Split the playlist" in page and "Keep the ticked groups" in page and "grp-split-kept" in page


# ── What can go wrong halfway ──

class CutOff(BaseException):
    """The container stops: nothing after this line runs."""


def cut_off_at(monkeypatch, client, name, nth, before=False):
    """Run until the nth call of sort_api.<name> and stop dead there (after it, or before it)."""
    import sort_api
    real, count = getattr(sort_api, name), [0]

    def stop(*a, **k):
        count[0] += 1
        if count[0] == nth and before:
            raise CutOff
        out = real(*a, **k)
        if count[0] == nth:
            raise CutOff
        return out
    monkeypatch.setattr(sort_api, name, stop)
    monkeypatch.setattr("threading.excepthook", lambda args: None)
    return lambda: monkeypatch.setattr(sort_api, name, real)


def everywhere(yt):
    """{song: playlists it is in on YouTube} for the split playlist and its groups."""
    out = {}
    for pid in ["H", *yt.titles]:
        for v in yt.lists[pid]:
            out.setdefault(v, []).append(yt.titles.get(pid, pid))
    return out


@pytest.mark.parametrize("then", ["continue", "undo"])
@pytest.mark.parametrize("where", [("_move_between_playlists", False), ("_record_move", True), ("_relocate_download", True)])
def test_a_restart_in_the_middle_of_a_move(client, flask_app, vibe, yt, monkeypatch, where, then):  # noqa: F811
    import sort_api
    before = sorted(yt.lists["H"])
    put_back = cut_off_at(monkeypatch, client, where[0], 3, before=where[1])
    post(client, "apply", playlist="H", names=NAMES)
    put_back()
    job = json.load(open(vibe / "split_jobs.json"))["H"]
    cut = [m["videoId"] for m in job["moves"] if m.get("moving")]
    assert job["state"] == "running" and len(cut) == 1 and everywhere(yt)[cut[0]] != ["H"]
    if then == "continue":
        sort_api._split_thread = None
        assert sort_api.resume_splits(flask_app)
        sort_api._split_thread.join(20)
        s = split(client)
        assert s["state"] == "done" and s["songs_moved"] == s["songs"] and cut[0] not in yt.lists["H"]
        lib = json.load(open(vibe / "library.json"))
        assert [p["title"] for p in lib["playlists"] for t in p["tracks"] if t["videoId"] == cut[0]] == everywhere(yt)[cut[0]]
        ledger = [json.loads(l) for l in open(vibe / "reports" / "moves.jsonl")] if (vibe / "reports" / "moves.jsonl").exists() else []
        assert sum(r["videoId"] == cut[0] for r in ledger) <= 1
    post(client, "apply/undo", playlist="H")
    assert sorted(yt.lists["H"]) == before and split(client)["state"] == "undone" and not split(client)["holds"]


@pytest.mark.parametrize("then", ["continue", "undo"])
def test_an_add_that_worked_with_a_remove_that_failed(client, vibe, yt, then):  # noqa: F811
    before = sorted(yt.lists["H"])
    yt.keep = {"u0"}
    post(client, "apply", playlist="H", names=NAMES)
    assert split(client)["state"] == "stopped" and everywhere(yt)["u0"] == ["H", "Uplift"]
    yt.keep = set()
    post(client, "apply/" + then, playlist="H")
    if then == "continue":
        assert split(client)["state"] == "done" and everywhere(yt)["u0"] == ["Uplift"]
        post(client, "apply/undo", playlist="H")
    assert sorted(yt.lists["H"]) == before and not split(client)["holds"] and not yt.named("Uplift")


@pytest.mark.parametrize("how", ["refuse", "quiet"])
def test_an_add_youtube_refused_leaves_the_song_where_it_was(client, vibe, yt, how):  # noqa: F811
    setattr(yt, how, {"u0"})
    post(client, "apply", playlist="H", names=NAMES)
    assert everywhere(yt)["u0"] == ["H"]
    post(client, "apply/undo", playlist="H")
    assert split(client)["state"] == "undone" and everywhere(yt)["u0"] == ["H"] and not split(client)["holds"]


def test_an_undo_that_cannot_bring_everything_back_lets_go(client, vibe, yt):  # noqa: F811
    post(client, "apply", playlist="H", names=NAMES)
    yt.named("Uplift").remove("u0")                                 # the owner took it out
    post(client, "apply/undo", playlist="H")
    s = split(client)
    assert s["state"] == "undone" and not s["holds"] and s["songs_kept_out"] == 1 and "u0" not in yt.lists["H"]
    assert post(client, "rename", playlist="H", name="Uplift", new_name="X").status_code == 200


@pytest.mark.parametrize("which", ["a group", "the source"])
def test_an_undo_lets_go_when_a_playlist_was_deleted(client, vibe, yt, which):  # noqa: F811
    d = post(client, "apply", playlist="H", names=NAMES).get_json()
    pid = "H" if which == "the source" else next(i for i, t in yt.titles.items() if t == "Uplift")
    left = len(yt.lists.pop(pid))
    post(client, "apply/undo", playlist="H")
    s = split(client)
    assert s["state"] == "undone" and not s["holds"]
    if which == "a group":
        assert s["songs_kept_out"] == left == d["songs"]["Uplift"] and not yt.named("Gangsta")


def test_a_file_whose_old_place_is_taken_does_not_lock_the_groups(client, own):
    post(client, "apply", playlist="H", names=NAMES)
    (own / "Hip" / "one.mp3").write_bytes(b"another file")
    post(client, "apply/undo", playlist="H")
    s = split(client)
    assert s["state"] == "undone" and not s["holds"] and s["files_kept_out"] == 1
    assert (own / "Hip" / "Uplift" / "one.mp3").exists() and (own / "Hip" / "one.mp3").read_bytes() == b"another file"


@pytest.mark.parametrize("then", ["continue", "undo"])
def test_a_restart_right_after_a_file_moved(client, flask_app, vibe, own, yt, monkeypatch, then):  # noqa: F811
    import sort_api
    put_back = cut_off_at(monkeypatch, client, "_tell_player", 1, before=True)
    post(client, "apply", playlist="H", names=NAMES)
    put_back()
    assert sum(f.get("moving", False) for f in json.load(open(vibe / "split_jobs.json"))["H"]["files"]) == 1
    sort_api._split_thread = None
    if then == "continue":
        assert sort_api.resume_splits(flask_app)
        sort_api._split_thread.join(20)
        assert split(client)["files_moved"] == 2 and (own / "Hip" / "Uplift" / "one.mp3").exists()
    post(client, "apply/undo", playlist="H")
    assert (own / "Hip" / "one.mp3").exists() and (own / "Hip" / "two.mp3").exists() and not split(client)["holds"]


def test_stop_ends_it_after_the_current_song_and_undo_takes_back_what_moved(client, vibe, yt, monkeypatch):  # noqa: F811
    import sort_api
    before, pauses = sorted(yt.lists["H"]), [0]

    def pause(seconds=None):
        pauses[0] += seconds is None
        if pauses[0] == 2:      # the owner presses Stop
            assert client.post("/api/sort/groups/apply/stop", json={"playlist": "H"}).status_code == 200
        return sort_api._split_stop.is_set()
    monkeypatch.setattr(sort_api, "_split_pause", pause)
    post(client, "apply", playlist="H", names=NAMES)
    s = split(client)
    assert s["state"] == "stopped" and s["error"] is None and s["songs_moved"] == 2 and s["holds"]
    post(client, "apply/undo", playlist="H")
    assert sorted(yt.lists["H"]) == before and not split(client)["holds"]


def drop_from_cache(vibe, title):  # noqa: F811
    lib = json.load(open(vibe / "library.json"))
    lib["playlists"] = [p for p in lib["playlists"] if p["title"] != title]
    json.dump(lib, open(vibe / "library.json", "w"))


def test_a_playlist_a_refresh_failed_to_read_is_not_made_again(client, vibe, yt):  # noqa: F811
    post(client, "apply", playlist="H", names=NAMES)
    pid = next(i for i, t in yt.titles.items() if t == "Uplift")
    yt.lists["H"] += yt.lists[pid][:2]
    del yt.lists[pid][:2]
    lib = json.load(open(vibe / "library.json"))
    for p in lib["playlists"]:
        p["tracks"] = [{"videoId": v, "title": v, "artist": "A"} for v in yt.lists.get(p["id"], [])]
    json.dump(lib, open(vibe / "library.json", "w"))
    drop_from_cache(vibe, "Uplift")
    yt.unreadable = {pid}                                           # also now, but it is in the list
    assert post(client, "apply", playlist="H", dry_run=True).status_code == 200
    yt.unreadable = set()
    post(client, "apply", playlist="H")
    assert len(yt.titles) == 2 and split(client)["state"] == "done"

    drop_from_cache(vibe, "Uplift")
    yt.lists["H"] += yt.lists.pop(pid)                              # really deleted: it may be made again
    lib = json.load(open(vibe / "library.json"))
    lib["playlists"][[p["id"] for p in lib["playlists"]].index("H")]["tracks"] = [
        {"videoId": v, "title": v, "artist": "A"} for v in yt.lists["H"]]
    json.dump(lib, open(vibe / "library.json", "w"))
    post(client, "apply", playlist="H")
    assert sorted(yt.titles.values()) == ["Gangsta", "Uplift", "Uplift"] and split(client)["state"] == "done"


def test_a_playlist_made_right_before_a_restart_is_used(client, flask_app, vibe, yt, monkeypatch):  # noqa: F811
    import sort_api
    real = yt.create_playlist

    def made_and_cut(*a, **k):
        real(*a, **k)
        raise CutOff
    monkeypatch.setattr("threading.excepthook", lambda args: None)
    yt.create_playlist = made_and_cut
    post(client, "apply", playlist="H", names={"1": "Uplift"})
    yt.create_playlist = real
    sort_api._split_thread = None
    assert sort_api.resume_splits(flask_app)
    sort_api._split_thread.join(20)
    assert list(yt.titles.values()) == ["Uplift"] and split(client)["state"] == "done"


def test_the_split_waits_for_the_nightly_run(client, vibe, yt, monkeypatch):  # noqa: F811
    import sort_api
    from scripts.vibe import nightlock
    run = nightlock.take(str(vibe), exclusive=True)
    seen = []

    def pause(seconds=None):
        if seconds == sort_api.SPLIT_NIGHT_WAIT:
            seen.append((split(client)["paused"], list(yt.calls)))
            if len(seen) == 3:
                run.close()
        return sort_api._split_stop.is_set()
    monkeypatch.setattr(sort_api, "_split_pause", pause)
    post(client, "apply", playlist="H", names=NAMES)
    assert seen == [(True, [])] * 3
    assert split(client)["state"] == "done" and not split(client)["paused"]


def test_the_nightly_run_waits_for_the_edit_that_is_going_on(tmp_path, monkeypatch):
    from vibe import config, nightlock
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    edit = nightlock.take()
    assert nightlock.take() is not None and nightlock.take(exclusive=True) is None
    naps = []
    monkeypatch.setattr(nightlock.time, "sleep", lambda s: (naps.append(s), edit.close()))
    run = nightlock.for_the_run()
    assert run is not None and len(naps) == 1 and nightlock.take() is None
    assert nightlock.for_the_run(wait=0) is None                    # never longer than it may
    run.close()
    assert nightlock.take() is not None


def test_a_move_saved_meanwhile_is_not_lost(client, vibe, yt, monkeypatch):  # noqa: F811
    """A click on the Misfiled page while YouTube answers the split."""
    from scripts.vibe import moves
    real, other = moves.move_track, []

    def slow(ytmusic, lib, video_id, source, target):
        real(ytmusic, lib, video_id, source, target)
        if not other:
            other.append("o0")
            assert client.post("/api/sort/remodel/move", json={"videoId": "o0", "current": "O", "target": "H"}).status_code == 200
    monkeypatch.setattr(moves, "move_track", slow)
    post(client, "apply", playlist="H", names=NAMES)
    lib = {p["title"]: {t["videoId"] for t in p["tracks"]} for p in json.load(open(vibe / "library.json"))["playlists"]}
    assert "o0" in lib["H"] and "o0" not in lib["O"] and lib["Uplift"] == set(yt.named("Uplift"))


def test_the_group_lists_keep_the_songs_that_moved(client, vibe, yt):  # noqa: F811
    import numpy as np

    from vibe import split_apply
    with np.load(vibe / "embeddings" / "effnet.npz") as z:
        vectors = groups.track_vectors({k: z[k] for k in z.files})

    def lists(joined):
        lib = json.load(open(vibe / "library.json"))
        confirmed = json.load(open(vibe / "groups_confirmed.json"))
        if joined:
            lib = split_apply.joined(lib, json.load(open(vibe / "split_jobs.json")), confirmed)
        doc = groups.group_playlists(lib, vectors, confirmed, {}, {})
        return {g["name"]: sorted(t["id"] for t in g["tracks"]) for g in doc["groups"]}
    client.post("/api/sort/groups/confirm", json={"playlist": "H", "names": NAMES})
    before = lists(False)
    post(client, "apply", playlist="H")
    assert lists(False) != before and lists(True) == before
    post(client, "apply/undo", playlist="H")
    assert lists(True) == lists(False) == before


def test_the_player_keeps_an_own_file_it_knows(client, own, monkeypatch):
    import sort_api
    told = []

    class Player:
        roots = [(str(own.parent / "elsewhere"), "ytmusic"), (str(own), "import")]

        def note_moved(self, root, old, new):
            told.append((root, old, new))

        def scan_async(self):
            told.append("scan")
    monkeypatch.setattr(sort_api, "get_library", Player)
    post(client, "apply", playlist="H", names={"1": "Uplift"})
    assert told == [(str(own), "Hip/one.mp3", "Hip/Uplift/one.mp3"), "scan"]
    post(client, "apply/undo", playlist="H")
    assert told[2:] == [(str(own), "Hip/Uplift/one.mp3", "Hip/one.mp3"), "scan"]
