"""The sorter pages play the whole downloaded song, and the snippet only without one (card 16)."""
import json
import os
import shutil
import struct

import pytest

from scripts.musiclib import Library

VID, NEW = "fullsong001", "newlike0001"


def _wav(path, seconds, video_id=None):
    from mutagen.id3 import TXXX
    from mutagen.wave import WAVE
    data = b"\x01\x02" * 8000 * seconds
    hdr = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " +
           struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", len(data)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(hdr + data)
    if video_id:            # what yt-dlp --embed-metadata leaves in a download
        w = WAVE(path)
        w.add_tags()
        w.tags.add(TXXX(encoding=3, desc="purl", text=f"https://music.youtube.com/watch?v={video_id}"))
        w.save()


@pytest.fixture
def songs(client, data_dir):
    import app as m
    folder = data_dir / "downloads" / "Full_Songs"
    song = str(folder / "Artist - Whole.wav")
    _wav(song, 3, VID)
    for vid in (VID, NEW):
        _wav(os.path.join(m.VIBE_DIR, "audio", f"{vid}.wav"), 1)
    m.get_library().scan()
    yield m, song
    shutil.rmtree(folder, ignore_errors=True)      # data_dir is shared by the session
    m.get_library().scan()


def test_preview_plays_the_whole_song_with_seeking(client, songs):
    _, song = songs
    size = os.path.getsize(song)
    r = client.get(f"/api/sort/preview/{VID}")
    assert r.status_code == 200 and len(r.data) == size
    assert r.mimetype in ("audio/wav", "audio/x-wav")
    part = client.get(f"/api/sort/preview/{VID}", headers={"Range": f"bytes={size - 10}-"})
    assert part.status_code == 206 and len(part.data) == 10
    assert part.headers["Content-Range"] == f"bytes {size - 10}-{size - 1}/{size}"


def test_preview_falls_back_to_the_snippet(client, songs):
    m, song = songs
    snippet = os.path.getsize(os.path.join(m.VIBE_DIR, "audio", f"{NEW}.wav"))
    assert len(client.get(f"/api/sort/preview/{NEW}").data) == snippet      # never downloaded
    part = client.get(f"/api/sort/preview/{NEW}", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.data) == 10
    os.remove(song)                                                         # gone since the last scan
    assert len(client.get(f"/api/sort/preview/{VID}").data) == snippet


def test_preview_never_leaves_the_library(client, songs, data_dir):
    m, song = songs
    (data_dir / "outside.wav").write_bytes(b"private")
    with m.get_library()._conn() as c:
        c.execute("UPDATE tracks SET relpath='../outside.wav' WHERE ext_id=?", (VID,))
    assert client.get(f"/api/sort/preview/{VID}").data != b"private"


def test_review_lists_say_what_will_play(client, songs):
    m, _ = songs
    os.makedirs(os.path.dirname(m.REMODEL_REVIEW_FILE), exist_ok=True)
    rows = [{"videoId": VID}, {"videoId": NEW}, {"videoId": "nothing0001"}]
    with open(m.SORT_QUEUE_FILE, "w") as f:
        json.dump({"tracks": rows}, f)
    with open(m.REMODEL_REVIEW_FILE, "w") as f:
        f.write("videoId,current,suggested\n" + "".join(f"{r['videoId']},A,B\n" for r in rows))
    with open(m.VIBE_LIBRARY_FILE, "w") as f:
        json.dump({"playlists": [{"id": p, "title": p, "tracks": [{**r, "title": r["videoId"], "artist": "X"}
                                                                  for r in rows]} for p in ("A", "B")]}, f)
    want = {VID: (True, True), NEW: (False, True), "nothing0001": (False, False)}
    for url, key in (("/api/sort/queue", "tracks"), ("/api/sort/remodel", "tracks"), ("/api/sort/duplicates", "groups")):
        got = {t["videoId"]: (t["full_song"], t["has_preview"]) for t in client.get(url).get_json()[key]}
        assert got == want, url


def test_pages_name_what_plays(client):
    for path in ("/sort", "/sort/misfiled", "/sort/duplicates"):
        html = client.get(path).get_data(as_text=True)
        assert "previewNote(" in html and "60s from the middle of the track" not in html


def test_the_sorter_still_uses_its_snippets(songs, monkeypatch):
    m, _ = songs
    from scripts.vibe import audio, config
    monkeypatch.setattr(config, "AUDIO_DIR", os.path.join(m.VIBE_DIR, "audio"))
    assert audio.snippet_path(VID) == os.path.join(m.VIBE_DIR, "audio", f"{VID}.wav")


# ── the YouTube id in the library index ──────────────────────────────────────

def test_scan_records_video_ids_once(tmp_path, monkeypatch):
    import housekeeping
    root = tmp_path / "dl"
    _wav(str(root / "PL" / "A - One.wav"), 1, VID)
    _wav(str(root / "PL" / "B - No id.wav"), 1)
    lib = Library(str(tmp_path / "library.db"), [(str(root), "ytmusic")])
    lib.scan()
    assert lib.video_ids() == {VID}
    assert lib.path_for_video(VID) == os.path.realpath(root / "PL" / "A - One.wav")
    assert lib.path_for_video("") is None                      # files without an id are never matched
    read, real = [], housekeeping.video_id
    monkeypatch.setattr(housekeeping, "video_id", lambda p: read.append(p) or real(p))
    lib.scan()
    assert read == []                                          # nothing read twice
    with lib._conn() as c:                                     # a database from before this change
        c.execute("UPDATE tracks SET ext_id=NULL, ext_provider=NULL")
    ids = {t["title"]: t["id"] for t in lib.list_tracks()["tracks"]}
    assert lib.scan()["updated"] == 0 and len(read) == 2       # filled in without touching the rows' tags
    assert lib.video_ids() == {VID}
    assert {t["title"]: t["id"] for t in lib.list_tracks()["tracks"]} == ids


def test_a_replaced_file_gets_its_new_id(tmp_path):
    path = str(tmp_path / "dl" / "PL" / "A - One.wav")
    _wav(path, 1, VID)
    lib = Library(str(tmp_path / "library.db"), [(str(tmp_path / "dl"), "ytmusic")])
    lib.scan()
    _wav(path, 2, NEW)
    lib.scan()
    assert lib.video_ids() == {NEW}


def test_the_bigger_of_two_copies_plays(tmp_path):
    for name, sec in (("A", 1), ("B", 3), ("C", 2)):
        _wav(str(tmp_path / "dl" / name / "Song.wav"), sec, VID)
    lib = Library(str(tmp_path / "library.db"), [(str(tmp_path / "dl"), "ytmusic")])
    lib.scan()
    assert lib.path_for_video(VID).endswith(os.path.join("B", "Song.wav"))


# ── the owner's own files (local library) ────────────────────────────────────

@pytest.fixture
def own_file(client, tmp_path, monkeypatch):
    """One own file with a vector, in a mapped folder; returns (sort_api module, path, key)."""
    import sort_api as m
    from scripts.vibe import config, local_import, local_train
    base = tmp_path / "own"
    path = str(base / "Techno" / "sub" / "A - Mine.wav")
    _wav(path, 2)
    (tmp_path / "map.json").write_text(json.dumps({"— Techno —": "Techno"}))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "vibe"))
    monkeypatch.setattr(local_import, "LIBRARY_DIR", str(base))
    monkeypatch.setattr(local_import, "FOLDER_MAP", str(tmp_path / "map.json"))
    monkeypatch.setattr(m, "_local_finder", {"key": None, "finder": None})
    key = local_train.file_key(path)
    local_train.save_cache({}, {key: {"name": "A - Mine.wav", "first_folder": "Techno"}})
    return m, path, key


def test_an_own_file_plays_with_seeking(client, own_file):
    _, path, key = own_file
    size = os.path.getsize(path)
    r = client.get(f"/api/sort/preview/{key}")
    assert r.status_code == 200 and len(r.data) == size
    part = client.get(f"/api/sort/preview/{key}", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.data) == 10


def test_an_own_file_is_found_again_after_a_move_and_never_mixed_up(client, own_file):
    m, path, key = own_file
    assert client.get(f"/api/sort/preview/{key}").status_code == 200
    moved = os.path.join(os.path.dirname(os.path.dirname(path)), os.path.basename(path))
    os.rename(path, moved)
    assert client.get(f"/api/sort/preview/{key}").status_code == 404      # names were read a moment ago
    m._local_finder["finder"].min_age = 0
    assert client.get(f"/api/sort/preview/{key}").status_code == 200
    _wav(moved, 3)                                                        # same name, another song
    assert client.get(f"/api/sort/preview/{key}").status_code == 404
    assert client.get("/api/sort/preview/lf-0000000000000000").status_code == 404


def test_own_files_are_marked_playable_only_with_a_library(client, own_file, monkeypatch):
    m, _, key = own_file
    from scripts.vibe import local_import

    def flags():
        t = m._mark_playable([{"videoId": key, "source": "local"}])[0]
        return t["full_song"], t["has_preview"]
    assert flags() == (True, True)
    monkeypatch.setattr(local_import, "LIBRARY_DIR", "")
    assert flags() == (False, False)
    assert client.get(f"/api/sort/preview/{key}").status_code == 404
