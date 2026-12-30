"""The nightly membership step: group_playlists.json and the .m3u export (vibe/groups.py)."""
import datetime
import importlib
import json
import os
import types

import numpy as np
import pytest

from vibe import groups
from tests.test_groups import _library

NOW = datetime.datetime(2026, 12, 19, 3, 41, 7, tzinfo=datetime.timezone.utc)


def _kept(rng_seed=1, names=None):
    lib, vectors = _library(np.random.default_rng(rng_seed))
    proposals = groups.discover(lib, vectors)
    confirmed = groups.confirm(proposals, {}, "H", names or {1: "UK rap", 3: "Boom bap"})
    return lib, vectors, confirmed


def _no_clustering(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the nightly step must not cluster again")
    monkeypatch.setattr(groups, "_kmeans", boom)


def _near(centroid, rng, spread=0.02):
    v = np.asarray(centroid) + rng.normal(0, spread, size=len(centroid))
    return v / np.linalg.norm(v)


def test_shape_and_a_new_track_joins_by_centre_without_clustering(monkeypatch):
    lib, vectors, confirmed = _kept()
    new = {"videoId": "new1", "title": "Fresh", "artist": "Someone"}
    lib["playlists"][0]["tracks"].append(new)
    vectors["new1"] = _near(confirmed["H"][0]["centroid"], np.random.default_rng(9))
    before = json.dumps(confirmed, sort_keys=True)
    _no_clustering(monkeypatch)

    doc = groups.group_playlists(lib, vectors, confirmed, {"new1": "/dl/H/Someone - Fresh.mp3"},
                                 {"youtube": "/dl", "local": None}, now=NOW)

    assert doc["version"] == 1 and doc["computed_at"] == "2026-12-19T03:41:07Z"
    assert doc["roots"] == {"youtube": "/dl"}
    assert [(g["playlist"], g["name"]) for g in doc["groups"]] == [("H", "Boom bap"), ("H", "UK rap")]
    uk = next(g for g in doc["groups"] if g["name"] == "UK rap")
    track = next(t for t in uk["tracks"] if t["id"] == "new1")
    assert track == {"id": "new1", "source": "youtube", "artist": "Someone", "title": "Fresh",
                     "path": os.path.join("H", "Someone - Fresh.mp3"), "similarity": track["similarity"]}
    assert track["similarity"] > 0.9
    sims = [t["similarity"] for t in uk["tracks"]]
    assert sims == sorted(sims, reverse=True)                      # nearest first
    assert all(t["path"] is None for t in uk["tracks"] if t["id"] != "new1")   # not downloaded
    assert json.dumps(confirmed, sort_keys=True) == before          # kept groups untouched


def test_a_track_between_two_sounds_can_join_two_groups():
    lib, vectors, confirmed = _kept()
    for g in confirmed["H"]:
        g.pop("margin", None)       # the BORDER rule: a track between two sounds joins both
        g["cutoff"] = 0.6
    c1, c3 = (np.asarray(g["centroid"]) for g in confirmed["H"])
    v = c1 / np.linalg.norm(c1) + c3 / np.linalg.norm(c3)
    lib["playlists"][0]["tracks"].append({"videoId": "x0", "title": "x0", "artist": "x"})
    vectors["x0"] = v / np.linalg.norm(v)
    doc = groups.group_playlists(lib, vectors, confirmed, {}, {"youtube": "/dl"}, now=NOW)
    holders = [g["name"] for g in doc["groups"] if any(t["id"] == "x0" for t in g["tracks"])]
    assert sorted(holders) == ["Boom bap", "UK rap"]


def test_local_files_join_through_the_folder_map(tmp_path, monkeypatch):
    from vibe import local_train
    lib, vectors, confirmed = _kept()
    music = tmp_path / "music"
    (music / "Hiphop").mkdir(parents=True)
    (music / "Other").mkdir()
    tagged = music / "Hiphop" / "Grime Guy - Big Tune.mp3"
    tagged.write_bytes(b"not really audio")
    stray = music / "Other" / "Nobody - Elsewhere.mp3"
    stray.write_bytes(b"x")
    centre = confirmed["H"][0]["centroid"]
    # Local files pass the same cutoff and margin rule as YouTube tracks, so the
    # tagged file sits clearly inside "UK rap" (a small spread), not on its edge.
    local_vectors = {local_train.file_key(str(tagged)): _near(centre, np.random.default_rng(4), spread=0.005),
                     local_train.file_key(str(stray)): _near(centre, np.random.default_rng(5))}

    local = groups.local_tracks(str(music), {"H": "Hiphop"}, local_vectors)
    doc = groups.group_playlists(lib, vectors, confirmed, {}, {"youtube": "/dl", "local": str(music)},
                                 local=local, local_vectors=local_vectors, now=NOW)

    uk = next(g for g in doc["groups"] if g["name"] == "UK rap")
    mine = [t for t in uk["tracks"] if t["source"] == "local"]
    assert mine == [{"id": local_train.file_key(str(tagged)), "source": "local",
                     "artist": "Grime Guy", "title": "Big Tune",
                     "path": os.path.join("Hiphop", "Grime Guy - Big Tune.mp3"),
                     "similarity": mine[0]["similarity"]}]
    assert doc["roots"]["local"] == str(music)                     # Other is not mapped: not offered


def test_nothing_confirmed_writes_an_empty_document(tmp_path, monkeypatch):
    import vibe_groups
    out = tmp_path / "group_playlists.json"
    monkeypatch.setattr(groups, "GROUP_PLAYLISTS_FILE", str(out))
    vibe_groups.nightly({}, types.SimpleNamespace(backend=None, exclude=[], downloads=str(tmp_path),
                                                  m3u_dir=""))
    doc = json.loads(out.read_text())
    assert doc["version"] == 1 and doc["groups"] == []


def test_a_failure_keeps_the_previous_file(tmp_path, monkeypatch):
    import vibe_groups
    out = tmp_path / "group_playlists.json"
    out.write_text('{"version": 1, "groups": ["yesterday"]}')
    monkeypatch.setattr(groups, "GROUP_PLAYLISTS_FILE", str(out))
    lib, vectors, confirmed = _kept()
    monkeypatch.setattr(vibe_groups, "_inputs", lambda backend: (lib, vectors))
    monkeypatch.setattr(vibe_groups, "_backend", lambda arg: "effnet")

    def broken(*a, **k):
        raise RuntimeError("vectors went missing")
    monkeypatch.setattr(groups, "group_playlists", broken)
    with pytest.raises(RuntimeError):
        vibe_groups.nightly(confirmed, types.SimpleNamespace(backend=None, exclude=[],
                                                             downloads=str(tmp_path), m3u_dir=""))
    assert json.loads(out.read_text())["groups"] == ["yesterday"]


def test_m3u_export_reads_the_document(tmp_path):
    music, dl = tmp_path / "music", tmp_path / "dl"
    (music / "Hiphop").mkdir(parents=True)
    (dl / "H").mkdir(parents=True)
    doc = {"version": 1, "roots": {"youtube": str(dl), "local": str(music)}, "groups": [
        {"name": "UK rap", "playlist": "H", "tracks": [
            {"id": "v1", "source": "youtube", "artist": "A", "title": "B", "path": "H/A - B.mp3"},
            {"id": "lf-1", "source": "local", "artist": "C", "title": "D", "path": "Hiphop/C - D.flac"},
            {"id": "v2", "source": "youtube", "artist": "E", "title": "F", "path": None}]}]}
    out = music / "_groups"
    written = groups.export_m3u(doc, str(out))
    assert written == {"UK rap": 2}                                 # not downloaded: left out
    lines = (out / "UK rap.m3u").read_text().splitlines()
    assert lines[1].startswith(groups.MARKER)
    assert os.path.join("..", "Hiphop", "C - D.flac") in lines
    assert os.path.relpath(str(dl / "H" / "A - B.mp3"), str(out)) in lines


def test_m3u_export_can_see_the_downloads_through_the_library(tmp_path):
    # On the NAS the downloads are library/youtube, but the container mounts them
    # apart at /app/downloads: the .m3u must point at ../youtube/..., which the
    # media server (seeing only the library) can follow.
    library = tmp_path / "library"
    (library / "youtube" / "H").mkdir(parents=True)
    doc = {"version": 1, "roots": {"youtube": "/app/downloads", "local": str(library)}, "groups": [
        {"name": "UK rap", "playlist": "H", "tracks": [
            {"id": "v1", "source": "youtube", "artist": "A", "title": "B", "path": "H/A - B.mp3"}]}]}
    out = library / "_groups"
    groups.export_m3u(doc, str(out), youtube_dir=str(library / "youtube"))
    assert os.path.join("..", "youtube", "H", "A - B.mp3") in (out / "UK rap.m3u").read_text().splitlines()
    assert doc["roots"]["youtube"] == "/app/downloads"              # the document keeps the real root


def test_scheduler_runs_the_step_after_downloads_and_records_a_failure(monkeypatch, tmp_path):
    import scheduler
    scheduler = importlib.reload(scheduler)
    calls, limits = [], {}

    def step(name, argv, log, timeout=None):
        calls.append(name)
        limits[name] = timeout
        return name != "Updating group playlists"
    monkeypatch.setattr(scheduler, "_step", step)
    monkeypatch.setattr(scheduler, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(scheduler, "RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(scheduler, "SORTER_ENABLED", True)
    monkeypatch.setattr(scheduler, "local_train_argv", lambda: None)
    monkeypatch.setattr(scheduler, "local_import_argv", lambda: None)
    scheduler.run_downloader()
    assert calls.index("Updating group playlists") == calls.index("Downloading playlists") + 1
    assert scheduler.group_playlists_argv()[1:] == ["/app/scripts/vibe_groups.py", "nightly"]
    assert limits["Updating group playlists"] == scheduler.GROUP_PLAYLISTS_TIMEOUT      # a hung NAS read ends
    run = json.loads((tmp_path / "runs.json").read_text())[0]
    assert run["status"] == "success" and run["failed_steps"] == ["group playlists"]


def _local_site(tmp_path, monkeypatch, vectors, backend=None):
    """A local library with a folder map, and a vector cache made with this backend."""
    from vibe import config, local_import, local_train
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    folder_map = tmp_path / "map.json"
    folder_map.write_text('{"H": "Hiphop"}')
    monkeypatch.setattr(local_import, "FOLDER_MAP", str(folder_map))
    monkeypatch.setattr(local_import, "LIBRARY_DIR", str(tmp_path / "music"))
    local_train.save_cache(vectors, {})
    if backend:
        with open(local_train.model_paths()[1], "w", encoding="utf-8") as fh:
            json.dump({"backend": backend, "vectors_backend": backend}, fh)


def _song(folder, name, content=b"audio", mtime=1_700_000_000):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))
    return str(path)


def test_local_files_take_part_only_with_the_same_embedding_backend(tmp_path, monkeypatch, capsys):
    import vibe_groups
    from vibe import local_train
    key = local_train.file_key(_song(tmp_path / "music" / "Hiphop", "A - B.mp3"))
    none = str(tmp_path / "no-downloads")

    _local_site(tmp_path, monkeypatch, {key: np.ones(8)})          # no model yet: the default backend
    assert [r["videoId"] for r in vibe_groups._local_inputs("effnet", none)[0]["H"]] == [key]
    assert vibe_groups._local_inputs("effnet-meanstd", none) == ({}, {})
    assert "their vectors are effnet, the YouTube ones effnet-meanstd" in capsys.readouterr().out

    _local_site(tmp_path, monkeypatch, {key: np.ones(16)}, backend="effnet-meanstd")
    assert vibe_groups._local_inputs("effnet", none) == ({}, {})
    assert vibe_groups._local_inputs("effnet-meanstd", none)[0]["H"]


@pytest.mark.parametrize("command", ["nightly", "discover"])
def test_another_backend_does_not_break_the_step(tmp_path, monkeypatch, command):
    # Local vectors of another length used to end in np.vstack's ValueError, every night.
    import vibe_groups
    from vibe import local_train
    lib, vectors, confirmed = _kept()
    key = local_train.file_key(_song(tmp_path / "music" / "Hiphop", "A - B.mp3"))
    _local_site(tmp_path, monkeypatch, {key: np.ones(16)})
    out = {n: str(tmp_path / f"{n}.json") for n in ("GROUPS_FILE", "CONFIRMED_FILE", "GROUP_PLAYLISTS_FILE")}
    for name, path in out.items():
        monkeypatch.setattr(groups, name, path)
    groups.save(out["CONFIRMED_FILE"], confirmed)
    monkeypatch.setattr(vibe_groups, "_inputs", lambda backend: (lib, vectors))
    monkeypatch.setattr(vibe_groups, "_backend", lambda arg: "effnet-meanstd")
    extra = ["--redo"] if command == "discover" else ["--downloads", str(tmp_path / "none"), "--m3u-dir", ""]
    monkeypatch.setattr("sys.argv", ["vibe_groups.py", command, *extra])
    vibe_groups.main()
    if command == "nightly":
        doc = json.loads(open(out["GROUP_PLAYLISTS_FILE"], encoding="utf-8").read())
        assert {g["name"] for g in doc["groups"]} == {"UK rap", "Boom bap"} and all(g["tracks"] for g in doc["groups"])
    else:
        assert groups.load(out["GROUPS_FILE"], {})["playlists"]["H"]["tracks"] == 60


def test_a_download_inside_the_library_counts_once(tmp_path):
    # The downloads as a second mount of a folder in the library: other paths, same files.
    from vibe import local_train
    download = _song(tmp_path / "downloads" / "H", "A - Song.mp3")
    in_library = _song(tmp_path / "music" / "youtube" / "H", "A - Song.mp3")
    own = _song(tmp_path / "music" / "youtube" / "H", "B - Own.mp3", b"other")
    again = _song(tmp_path / "music" / "youtube" / "H" / "sub", "B - Own.mp3", b"other")
    assert local_train.file_key(download) == local_train.file_key(in_library)
    assert local_train.file_key(own) == local_train.file_key(again)
    vectors = {local_train.file_key(p): np.ones(8) for p in (in_library, own)}
    where = (str(tmp_path / "music"), {"H": "youtube/H"}, vectors)

    assert [r["title"] for r in groups.local_tracks(*where)["H"]] == ["Song", "Own"]
    rows = groups.local_tracks(*where, str(tmp_path / "downloads"))["H"]
    assert [(r["title"], r["_path"]) for r in rows] == [("Own", own)]


def test_a_library_below_the_downloads_keeps_its_own_files(tmp_path):
    from vibe import local_train
    own = _song(tmp_path / "downloads" / "library" / "Hiphop", "B - Own.mp3")
    rows = groups.local_tracks(str(tmp_path / "downloads" / "library"), {"H": "Hiphop"},
                               {local_train.file_key(own): np.ones(8)}, str(tmp_path / "downloads"))
    assert [r["_path"] for r in rows["H"]] == [own]
