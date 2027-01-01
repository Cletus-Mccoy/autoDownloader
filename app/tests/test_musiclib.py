"""Library index + streaming tests. Audio fixtures are tiny generated files."""
import os
import struct
import pytest

from scripts.musiclib import Library, read_tags


def _wav(path, seconds=1, rate=8000):
    n = rate * seconds
    data = b"\x00\x00" * n
    hdr = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " +
           struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) +
           b"data" + struct.pack("<I", len(data)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hdr + data)


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "dl"
    _wav(root / "PL" / "Daft Punk - Around the World.wav")
    _wav(root / "PL" / "Boards of Canada - Roygbiv.wav", seconds=2)
    (root / "PL" / "notes.txt").write_text("ignore me")
    return Library(str(tmp_path / "data" / "library.db"), [(str(root), "ytmusic")]), root


def test_filename_fallback_tags(lib):
    _, root = lib
    t = read_tags(str(root / "PL" / "Daft Punk - Around the World.wav"))
    assert (t["artist"], t["title"]) == ("Daft Punk", "Around the World")


def test_scan_adds_updates_removes(lib):
    library, root = lib
    assert library.scan() == {"added": 2, "updated": 0, "removed": 0, "total": 2}
    assert library.scan()["added"] == 0                      # unchanged → skipped
    ids = {t["title"]: t["id"] for t in library.list_tracks()["tracks"]}
    os.remove(root / "PL" / "Boards of Canada - Roygbiv.wav")
    r = library.scan()
    assert r["removed"] == 1 and r["total"] == 1
    assert library.list_tracks()["tracks"][0]["id"] == ids["Around the World"]  # ids stable


def test_a_file_moved_to_another_folder_keeps_its_track_id(lib):
    """The playlist reorganisation moved 87 songs: a rescan gave them new ids and lost their DJ analysis."""
    library, root = lib
    library.scan()
    ids = {t["title"]: t["id"] for t in library.list_tracks()["tracks"]}
    (root / "Vocal house").mkdir()
    os.rename(root / "PL" / "Daft Punk - Around the World.wav",
              root / "Vocal house" / "Daft Punk - Around the World.wav")
    assert library.scan() == {"added": 0, "updated": 1, "removed": 0, "total": 2}
    after = {t["title"]: t["id"] for t in library.list_tracks()["tracks"]}
    assert after == ids and library.list_tracks(q="vocal house")["total"] == 1
    # the same name and size in two new places is not guessed: both are new, the old row goes
    _wav(root / "A" / "Boards of Canada - Roygbiv.wav", seconds=2)
    _wav(root / "B" / "Boards of Canada - Roygbiv.wav", seconds=2)
    os.remove(root / "PL" / "Boards of Canada - Roygbiv.wav")
    r = library.scan()
    assert (r["added"], r["removed"], r["total"]) == (2, 1, 3)


def test_a_song_in_two_playlists_keeps_both_ids_when_both_folders_are_renamed(lib):
    """Two copies of one song, written at two moments: the modification time tells which copy went where."""
    library, root = lib
    for folder, stamp in (("First", 1_700_000_000), ("Second", 1_700_000_029)):
        _wav(root / folder / "Shared Artist - Shared Song.wav")
        os.utime(root / folder / "Shared Artist - Shared Song.wav", (stamp, stamp))
    library.scan()
    before = {t["relpath"].split("/")[0]: t["id"] for t in library.list_tracks(q="shared song")["tracks"]}
    os.rename(root / "First", root / "First renamed")
    os.rename(root / "Second", root / "Second renamed")
    r = library.scan()
    assert (r["added"], r["updated"], r["removed"]) == (0, 2, 0)
    after = {t["relpath"].split("/")[0]: t["id"] for t in library.list_tracks(q="shared song")["tracks"]}
    assert len(before) == 2 and after == {f"{folder} renamed": track_id for folder, track_id in before.items()}


def test_another_file_with_the_name_and_size_of_a_deleted_one_is_a_new_song(lib):
    """Same name, same size, another modification time: not a move, so nothing of the old row is inherited."""
    library, root = lib
    library.scan()
    old = next(t for t in library.list_tracks()["tracks"] if t["title"] == "Around the World")
    gone, new = root / "PL" / "Daft Punk - Around the World.wav", root / "Other" / "Daft Punk - Around the World.wav"
    st = gone.stat()
    new.parent.mkdir()
    new.write_bytes(gone.read_bytes())
    os.utime(new, (st.st_atime, st.st_mtime + 60))
    gone.unlink()
    r = library.scan()
    assert (r["added"], r["updated"], r["removed"]) == (1, 0, 1)
    assert old["id"] not in {t["id"] for t in library.list_tracks()["tracks"]}


def test_search_and_sort(lib):
    library, _ = lib
    library.scan()
    assert library.list_tracks(q="roygbiv")["total"] == 1
    assert library.list_tracks(q="daft around")["total"] == 1
    assert library.list_tracks(q="50%")["total"] == 0        # % is escaped, not a wildcard
    titles = [t["title"] for t in library.list_tracks(sort="title")["tracks"]]
    assert titles == sorted(titles, key=str.lower)


def test_artists_and_stats(lib):
    library, _ = lib
    library.scan()
    assert {a["name"] for a in library.artists()} == {"Daft Punk", "Boards of Canada"}
    assert library.stats()["tracks"] == 2


def test_resolve_blocks_traversal(lib):
    library, root = lib
    library.scan()
    row = dict(library.get_track(1))
    row["relpath"] = "../../etc/passwd"
    assert library.resolve(row) is None


# ── HTTP ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def lib_client(client, data_dir):
    dl = data_dir / "downloads"
    _wav(dl / "PL" / "Artist - Song.wav")
    import app as flask_module
    flask_module.get_library().scan()
    return client


def test_api_tracks_and_stream_range(lib_client):
    data = lib_client.get("/api/library/tracks").get_json()
    assert data["total"] >= 1
    tid = data["tracks"][0]["id"]
    full = lib_client.get(f"/api/stream/{tid}")
    assert full.status_code == 200
    part = lib_client.get(f"/api/stream/{tid}", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.data) == 10


def test_stream_unknown_id_404(lib_client):
    assert lib_client.get("/api/stream/999999").status_code == 404


def test_download_name_is_readable_and_safe():
    from scripts.musiclib import download_name
    row = {"artist": "240 KM/H, Kø:lab", "title": "Čas ¿? 夜", "relpath": "PL/x.MP3"}
    assert download_name(row) == "240 KM_H, Kø_lab - Čas ¿_ 夜.mp3"
    assert download_name({**row, "artist": ""}) == "Čas ¿_ 夜.mp3"                        # no artist, no loose dash
    assert download_name({**row, "artist": "R.E.M.", "title": "Stand"}) == "R.E.M. - Stand.mp3"
    assert download_name({**row, "artist": "../..", "title": "a/../b\r\nX: 1"}) == "_.. - a_.._b__X_ 1.mp3"
    assert download_name({**row, "artist": "", "title": " . "}) == "Untitled.mp3"


def test_download_saves_the_file_under_artist_and_title(lib_client, data_dir):
    from urllib.parse import quote
    import app as flask_module
    f = data_dir / "downloads" / "PL" / "Kølsch - Grey 夜.wav"
    _wav(f)
    lib = flask_module.get_library()
    lib.scan()
    tid = lib.list_tracks(q="kølsch")["tracks"][0]["id"]
    r = lib_client.get(f"/api/download/{tid}")
    assert r.status_code == 200 and r.data == f.read_bytes()
    assert r.mimetype in ("audio/wav", "audio/x-wav")
    disposition = r.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert "filename*=UTF-8''" + quote("Kølsch - Grey 夜.wav") in disposition
    # the stream still plays in the page instead of being saved
    assert "attachment" not in lib_client.get(f"/api/stream/{tid}").headers.get("Content-Disposition", "")
    f.unlink()
    for route in ("stream", "download"):       # gone from disk since the last scan
        assert lib_client.get(f"/api/{route}/{tid}").status_code == 404


def test_download_never_leaves_the_library(lib_client, data_dir):
    import app as flask_module
    (data_dir / "secret.wav").write_bytes(b"private")
    lib = flask_module.get_library()
    tid = lib.list_tracks()["tracks"][0]["id"]
    rel = lib.get_track(tid)["relpath"]
    with lib._conn() as c:
        c.execute("UPDATE tracks SET relpath='../secret.wav' WHERE id=?", (tid,))
    assert lib_client.get(f"/api/download/{tid}").status_code == 404
    with lib._conn() as c:
        c.execute("UPDATE tracks SET relpath=? WHERE id=?", (rel, tid))
    assert lib_client.get("/api/download/999999").status_code == 404
    assert lib_client.get("/api/download/..%2Fsecret.wav").status_code == 404


def test_player_has_download_buttons(client):
    html = client.get("/").get_data(as_text=True)
    assert 'id="dl-btn"' in html and 'href="/api/download/${t.id}" download' in html


def test_art_missing_404(lib_client):
    tid = lib_client.get("/api/library/tracks").get_json()["tracks"][0]["id"]
    assert lib_client.get(f"/api/art/{tid}").status_code == 404


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_art_thumbnail_is_small_and_kept(lib_client, data_dir, monkeypatch):
    import subprocess
    import musiclib_api
    big = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1200x1200",
                          "-frames:v", "1", "-q:v", "1", "-f", "image2", "-c:v", "mjpeg", "pipe:1"],
                         capture_output=True, check=True).stdout
    monkeypatch.setattr(musiclib_api, "extract_art", lambda path: (big, "image/jpeg"))
    import app as flask_module
    with flask_module.get_library()._conn() as c:
        c.execute("UPDATE tracks SET has_art=1")
    tid = lib_client.get("/api/library/tracks").get_json()["tracks"][0]["id"]
    assert len(lib_client.get(f"/api/art/{tid}").data) == len(big)          # no size asked: as it is
    calls = []
    real = subprocess.run
    monkeypatch.setattr(musiclib_api.subprocess, "run", lambda *a, **k: calls.append(1) or real(*a, **k))
    r = lib_client.get(f"/api/art/{tid}?s=96")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert r.data[:2] == b"\xff\xd8" and len(r.data) < len(big) / 5
    assert lib_client.get(f"/api/art/{tid}?s=96").data == r.data and len(calls) == 1   # made once


def test_a_cover_that_takes_too_long_is_tried_once(monkeypatch, tmp_path):
    from collections import OrderedDict
    import musiclib_api as api
    monkeypatch.setattr(api, "_THUMBS", OrderedDict())
    monkeypatch.setattr(api, "_thumbs_bytes", 0)
    tries = []

    def ffmpeg(*a, **k):
        tries.append(1)
        raise api.subprocess.TimeoutExpired("ffmpeg", 15)
    monkeypatch.setattr(api.subprocess, "run", ffmpeg)
    song = tmp_path / "song.mp3"
    song.write_bytes(b"")
    assert not api._thumb(str(song), b"y" * 5000, 96) and not api._thumb(str(song), b"y" * 5000, 96)      # the cover itself is sent
    assert len(tries) == 1


def test_thumbnails_run_two_at_a_time_and_stay_within_their_bytes(monkeypatch, tmp_path):
    import threading
    import time
    from collections import OrderedDict
    from types import SimpleNamespace
    import musiclib_api as api
    monkeypatch.setattr(api, "_THUMBS", OrderedDict())
    monkeypatch.setattr(api, "_thumbs_bytes", 0)
    monkeypatch.setattr(api, "_THUMBS_MAX_BYTES", 1000)
    lock, running, most, made = threading.Lock(), [0], [0], []

    def ffmpeg(*a, **k):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
            made.append(1)
        time.sleep(0.03)
        with lock:
            running[0] -= 1
        return SimpleNamespace(stdout=b"x" * 300)
    monkeypatch.setattr(api.subprocess, "run", ffmpeg)
    files = [tmp_path / f"{k}.mp3" for k in range(8)]
    for f in files:
        f.write_bytes(b"")

    def ask(paths):
        got = []
        threads = [threading.Thread(target=lambda p=p: got.append(api._thumb(str(p), b"y" * 5000, 96))) for p in paths]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert got == [b"x" * 300] * len(paths)
    ask(files)
    assert most[0] == 2 and len(made) == 8
    assert len(api._THUMBS) == 3 and api._thumbs_bytes == 900        # the oldest went first
    made.clear()
    new = tmp_path / "new.mp3"
    new.write_bytes(b"")
    ask([new] * 6)
    assert len(made) <= 2        # one cover asked six times at once: those that waited take the one that was made


def test_rescan_and_status(lib_client):
    assert lib_client.post("/api/library/rescan").status_code in (200, 202)
    assert "running" in lib_client.get("/api/library/scan-status").get_json()


def test_default_library_includes_music_root_when_present(tmp_path):
    from scripts.musiclib import default_library
    dl, music = tmp_path / "dl", tmp_path / "music"
    dl.mkdir(); music.mkdir()
    _wav(dl / "a - one.wav"); _wav(music / "b - two.wav")
    lib = default_library(str(tmp_path / "data"), str(dl), str(music))
    assert lib.scan()["total"] == 2
    # a second scan from any entry point must not drop the other root
    assert default_library(str(tmp_path / "data"), str(dl), str(music)).scan()["removed"] == 0


def test_flac_stream_mimetype(lib_client, data_dir):
    import musiclib_api  # noqa: F401  (registers audio mime types)
    import mimetypes
    assert mimetypes.guess_type("x.flac")[0] == "audio/flac"


# ── Playlists + sorting ──────────────────────────────────────────────────────

def test_folder_playlists_derived_from_download_folders(lib):
    library, root = lib
    library.scan()
    pls = library.playlists()
    assert [(p["name"], p["kind"], p["tracks"]) for p in pls] == [("PL", "folder", 2)]
    os.remove(root / "PL" / "Boards of Canada - Roygbiv.wav")
    library.scan()
    assert library.playlists()[0]["tracks"] == 1


def test_local_playlist_lifecycle_survives_organize_style_updates(lib):
    library, _ = lib
    library.scan()
    ids = [t["id"] for t in library.list_tracks()["tracks"]]
    pid = library.create_playlist("Mix")
    assert library.add_to_playlist(pid, ids + ids) == 2          # duplicates ignored
    assert [t["id"] for t in library.playlist_tracks(pid)] == ids
    library.remove_from_playlist(pid, ids[0])
    assert len(library.playlist_tracks(pid)) == 1
    library.scan()                                               # rescan must not touch local playlists
    assert len(library.playlist_tracks(pid)) == 1
    library.rename_playlist(pid, "Renamed")
    library.delete_playlist(pid)
    assert library.get_playlist(pid) is None


def test_folder_playlists_are_read_only(lib):
    library, _ = lib
    library.scan()
    folder_id = library.playlists()[0]["id"]
    with pytest.raises(PermissionError):
        library.delete_playlist(folder_id)


def test_sort_direction(lib):
    library, _ = lib
    library.scan()
    asc = [t["duration"] for t in library.list_tracks(sort="duration", direction="asc")["tracks"]]
    desc = [t["duration"] for t in library.list_tracks(sort="duration", direction="desc")["tracks"]]
    assert asc == sorted(asc) and desc == sorted(desc, reverse=True) and asc != desc


def test_playlist_api(lib_client):
    r = lib_client.post("/api/library/playlists", json={"name": "Road trip"})
    assert r.status_code == 201
    pid = r.get_json()["id"]
    tid = lib_client.get("/api/library/tracks").get_json()["tracks"][0]["id"]
    assert lib_client.post(f"/api/library/playlists/{pid}/tracks", json={"track_ids": [tid]}).get_json()["added"] == 1
    assert len(lib_client.get(f"/api/library/playlists/{pid}").get_json()["tracks"]) == 1
    assert lib_client.post("/api/library/playlists", json={"name": " "}).status_code == 400
    folder = next(p for p in lib_client.get("/api/library/playlists").get_json() if p["kind"] == "folder")
    assert lib_client.delete(f"/api/library/playlists/{folder['id']}").status_code == 403
    assert lib_client.delete(f"/api/library/playlists/{pid}").status_code == 200
    assert lib_client.get(f"/api/library/playlists/{pid}").status_code == 404


# ── Starting points: YT-only, unsorted local, mixed ──────────────────────────

def _mixed(tmp_path):
    dl, music = tmp_path / "dl", tmp_path / "music"
    _wav(dl / "Road_Trip" / "Daft Punk - Around the World.wav")        # downloaded, untagged wav → filename guess
    _wav(music / "dump" / "random_file_01.wav")                         # unsorted, no artist anywhere
    _wav(music / "dump" / "Boards of Canada - Roygbiv.wav")
    (music / "dump" / "corrupt.mp3").write_bytes(b"not audio at all")  # unreadable but must not break the scan
    (music / "dump" / "cover.jpg").write_bytes(b"\xff\xd8")
    from scripts.musiclib import default_library
    return default_library(str(tmp_path / "data"), str(dl), str(music))


def test_mixed_sources_scan_without_errors(tmp_path):
    lib = _mixed(tmp_path)
    r = lib.scan()
    assert r["total"] == 4 and r["removed"] == 0         # corrupt mp3 indexed by filename, jpg ignored
    st = lib.stats()
    assert st["sources"] == {"ytmusic": 1, "import": 3}


def test_only_download_folders_become_playlists(tmp_path):
    lib = _mixed(tmp_path)
    lib.scan()
    assert [(p["name"], p["kind"]) for p in lib.playlists()] == [("Road Trip", "folder")]


def test_needs_tags_flags_unsorted_files(tmp_path):
    lib = _mixed(tmp_path)
    lib.scan()
    assert lib.stats()["needs_tags"] == 4                # generated wavs carry no tags at all
    assert lib.list_tracks(needs_tags=True)["total"] == 4
    names = {t["title"] for t in lib.list_tracks()["tracks"]}
    assert "random_file_01" in names                     # title falls back to the filename


def test_empty_library_is_fine(tmp_path):
    from scripts.musiclib import default_library
    lib = default_library(str(tmp_path / "data"), str(tmp_path / "nope"), str(tmp_path / "nomusic"))
    assert lib.scan()["total"] == 0
    assert lib.list_tracks()["tracks"] == [] and lib.playlists() == [] and lib.artists() == []


def test_yt_playlist_removed_when_folder_emptied_but_local_playlists_stay(tmp_path):
    lib = _mixed(tmp_path)
    lib.scan()
    pid = lib.create_playlist("Mine")
    lib.add_to_playlist(pid, [t["id"] for t in lib.list_tracks()["tracks"]][:2])
    import shutil
    shutil.rmtree(tmp_path / "dl" / "Road_Trip")
    lib.scan()
    kinds = {p["kind"] for p in lib.playlists()}
    assert kinds == {"local"}


# ── A music folder that is away must not empty the index ─────────────────────
def _big(tmp_path, songs=60):
    root = tmp_path / "dl"
    for i in range(songs):
        _wav(root / ("PL%d" % (i % 3)) / ("Artist - Song %02d.wav" % i))
    library = Library(str(tmp_path / "data" / "library.db"), [(str(root), "ytmusic")])
    assert library.scan()["added"] == songs
    return library, root, {t["relpath"]: t["id"] for t in library.list_tracks(limit=500)["tracks"]}


def test_a_share_that_is_not_mounted_does_not_empty_the_index(tmp_path):
    library, root, ids = _big(tmp_path)
    os.rename(root, tmp_path / "away")
    root.mkdir()                                              # what an unmounted share leaves: an empty folder
    r = library.scan()
    assert (r["removed"], r["kept"], r["total"]) == (0, 60, 60)
    assert len(library.playlists()) == 3                      # the folder playlists stay too
    root.rmdir()
    os.rename(tmp_path / "away", root)                        # the share is back
    r = library.scan()
    assert (r["added"], r["removed"], r["total"]) == (0, 0, 60) and "kept" not in r
    assert {t["relpath"]: t["id"] for t in library.list_tracks(limit=500)["tracks"]} == ids     # every song kept its id


def test_a_root_that_is_gone_keeps_its_rows_whatever_the_size(lib):
    library, root = lib
    library.scan()
    os.rename(root, root.parent / "away")
    r = library.scan()
    assert (r["removed"], r["kept"], r["unread"], r["total"]) == (0, 2, 2, 2)
    assert library.scan(force=True)["kept"] == 2              # a forced scan does not remove them either


def test_songs_under_a_folder_that_cannot_be_read_are_kept(tmp_path, monkeypatch):
    library, root, ids = _big(tmp_path, songs=9)
    os.remove(root / "PL1" / "Artist - Song 01.wav")          # really deleted: goes
    real = os.scandir

    def scandir(path="."):
        if os.path.basename(os.fspath(path)) == "PL2":          # a network drop while this folder is listed
            raise OSError(112, "Host is down", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    r = library.scan()
    assert (r["removed"], r["kept"], r["unread"], r["total"]) == (1, 3, 3, 8)
    monkeypatch.undo()
    r = library.scan()
    assert (r["added"], r["removed"]) == (0, 0) and "kept" not in r
    left = {t["relpath"]: t["id"] for t in library.list_tracks(limit=500)["tracks"]}
    assert left == {rel: i for rel, i in ids.items() if rel != "PL1/Artist - Song 01.wav"}


def test_most_of_a_library_is_only_removed_by_a_forced_scan(tmp_path):
    library, root, _ = _big(tmp_path)
    for i in range(45):
        os.remove(root / ("PL%d" % (i % 3)) / ("Artist - Song %02d.wav" % i))
    r = library.scan()                                        # 45 of 60: under MASS_REMOVAL_MIN, removed as before
    assert (r["removed"], r["total"]) == (45, 15) and "kept" not in r

    library, root, _ = _big(tmp_path / "second", songs=120)
    for i in range(100):
        os.remove(root / ("PL%d" % (i % 3)) / ("Artist - Song %02d.wav" % i))
    r = library.scan()
    assert (r["removed"], r["kept"], r["total"]) == (0, 100, 120) and "unread" not in r
    r = library.scan(force=True)
    assert (r["removed"], r["total"]) == (100, 20) and "kept" not in r


def test_moved_songs_keep_their_id_and_do_not_count_as_missing(tmp_path):
    library, root, ids = _big(tmp_path, songs=120)
    for old, name in (("PL0", "New0"), ("PL1", "New1"), ("PL2", "New2")):
        os.rename(root / old, root / name)                    # every song moved: no mass removal, nothing is missing
    r = library.scan()
    assert (r["added"], r["updated"], r["removed"], r["total"]) == (0, 120, 0, 120) and "kept" not in r
    now = {t["relpath"]: t["id"] for t in library.list_tracks(limit=500)["tracks"]}
    assert now == {rel.replace("PL", "New"): i for rel, i in ids.items()}


def test_a_copy_of_a_song_under_an_unread_folder_is_a_new_song(tmp_path, monkeypatch):
    library, root, ids = _big(tmp_path, songs=9)
    _wav(root / "Extra" / "Artist - Song 02.wav")             # the same name and size as PL2's song
    real = os.scandir

    def scandir(path="."):
        if os.path.basename(os.fspath(path)) == "PL2":
            raise OSError(112, "Host is down", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    r = library.scan()
    assert (r["added"], r["removed"], r["kept"], r["total"]) == (1, 0, 3, 10)
    now = {t["relpath"]: t["id"] for t in library.list_tracks(limit=500)["tracks"]}
    assert {rel: i for rel, i in now.items() if rel in ids} == ids and "Extra/Artist - Song 02.wav" in now


def test_rescan_can_be_forced(lib_client):
    assert lib_client.post("/api/library/rescan?force=1").status_code in (200, 202)
    page = lib_client.get("/").get_data(as_text=True)         # the player offers it when songs were kept
    assert "/api/library/rescan?force=1" in page and 'id="scan-remove"' in page


# ── Organize (sorter) ────────────────────────────────────────────────────────
from scripts import musiclib as L


def _tagged_lib(tmp_path):
    """Two import-root files with real tags (via mutagen) in a messy layout, plus an untagged one."""
    from mutagen.wave import WAVE
    music = tmp_path / "music"
    for rel, tags in (("dump/a.wav", ("Song One", "Band", "Debut", "1")),
                      ("dump/deep/b.wav", ("Song Two", "Band", "Debut", "2")),
                      ("dump/c.wav", ("Single: Odd/Name?", "Solo", "", ""))):
        _wav(music / rel)
        w = WAVE(str(music / rel)); w.add_tags()
        from mutagen.id3 import TIT2, TPE1, TALB, TRCK
        w.tags.add(TIT2(encoding=3, text=tags[0])); w.tags.add(TPE1(encoding=3, text=tags[1]))
        if tags[2]: w.tags.add(TALB(encoding=3, text=tags[2]))
        if tags[3]: w.tags.add(TRCK(encoding=3, text=tags[3]))
        w.save()
    _wav(music / "dump" / "mystery.wav")                  # untagged: must be left alone
    lib = L.default_library(str(tmp_path / "data"), str(tmp_path / "dl"), str(music))
    lib.scan()
    return lib, music


def test_organize_preview_plans_and_skips_untagged(tmp_path):
    lib, music = _tagged_lib(tmp_path)
    plan = lib.organize_preview()
    targets = {m["from"]: m["to"] for m in plan["moves"]}
    assert targets["dump/a.wav"] == "Band/Debut/01 - Song One.wav"
    assert targets["dump/deep/b.wav"] == "Band/Debut/02 - Song Two.wav"
    assert targets["dump/c.wav"] == "Solo/Single_ Odd_Name_.wav"      # unsafe chars sanitised, no album → Artist/Title
    assert plan["untagged"] == 1 and not plan["conflicts"]
    assert (music / "dump" / "a.wav").exists()                         # preview touched nothing


def test_organize_apply_keeps_ids_and_playlists_then_undo(tmp_path):
    lib, music = _tagged_lib(tmp_path)
    ids = {t["relpath"]: t["id"] for t in lib.list_tracks()["tracks"]}
    pid = lib.create_playlist("Mine"); lib.add_to_playlist(pid, [ids["dump/a.wav"]])
    res = lib.organize_apply()
    assert res["moved"] == 3 and not res["errors"]
    assert (music / "Band" / "Debut" / "01 - Song One.wav").exists() and not (music / "dump" / "a.wav").exists()
    assert not (music / "dump" / "deep").exists()                      # emptied dir removed
    assert (music / "dump" / "mystery.wav").exists()                   # untagged untouched
    assert [t["id"] for t in lib.playlist_tracks(pid)] == [ids["dump/a.wav"]]   # same id, playlist intact
    assert lib.scan()["added"] == 0                                    # rescan sees moved files as known
    assert lib.organize_preview()["moves"] == []                       # idempotent
    undo = lib.organize_undo()
    assert undo["restored"] == 3 and (music / "dump" / "a.wav").exists()
    assert lib.get_track(ids["dump/a.wav"])["relpath"] == "dump/a.wav"


def test_organize_conflict_is_skipped_not_overwritten(tmp_path):
    lib, music = _tagged_lib(tmp_path)
    _wav(music / "Band" / "Debut" / "01 - Song One.wav")               # target already occupied
    lib.scan()
    plan = lib.organize_preview()
    assert any(c["from"] == "dump/a.wav" for c in plan["conflicts"])
    assert lib.organize_apply()["conflicts"] >= 1
    assert (music / "dump" / "a.wav").exists()


def test_roots_info(tmp_path):
    lib, _ = _tagged_lib(tmp_path)
    info = {r["source"]: r for r in lib.roots_info()}
    assert info["import"]["tracks"] == 4 and info["import"]["folders"][0]["name"] == "dump"
    assert info["ytmusic"]["exists"] is False


def test_media_endpoints(lib_client):
    assert lib_client.get("/api/library/roots").status_code == 200
    assert "moves" in lib_client.get("/api/library/organize/preview").get_json()


def test_playlists_carry_up_to_four_covers_in_order(tmp_path):
    # Card 3: the playlist card shows a 2x2 mosaic of its first four covers.
    root = tmp_path / "dl"
    for i in range(6):
        _wav(root / "PL" / f"Artist - Track {i}.wav")
    library = Library(str(tmp_path / "data" / "library.db"), [(str(root), "ytmusic")])
    library.scan()
    with library._conn() as c:                    # wavs carry no art: mark some
        c.execute("UPDATE tracks SET has_art=1 WHERE title != 'Track 1'")
    pid = library.create_playlist("Mix")
    ids = {t["title"]: t["id"] for t in library.list_tracks(limit=50)["tracks"]}
    order = [ids[f"Track {i}"] for i in (5, 1, 4, 3, 2, 0)]
    library.add_to_playlist(pid, order)
    mix = next(p for p in library.playlists() if p["id"] == pid)
    assert mix["art_track_ids"] == [ids["Track 5"], ids["Track 4"], ids["Track 3"], ids["Track 2"]]
    empty = library.create_playlist("Empty")
    assert next(p for p in library.playlists() if p["id"] == empty)["art_track_ids"] == []
