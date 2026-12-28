"""A track by several artists is listed under each of them, and real names stay whole (card 20)."""
import json
import os

import pytest

from scripts.artists import known_names, split_artists, track_artists
from scripts.musiclib import default_library
from tests.test_full_song_preview import _wav


@pytest.mark.parametrize("name", [
    "Earth, Wind & Fire", "Tyler, The Creator", "Simon & Garfunkel", "Crosby, Stills, Nash & Young",
    "Emerson, Lake & Palmer", "Blood, Sweat & Tears", "Peter, Paul and Mary", "Above & Beyond", "10,000 Maniacs",
    "AC/DC", "Harry Connick, Jr.", "Beatles, The", "Florence + The Machine", "Nick Cave and the Bad Seeds",
    "240 KM/H", "Kø:lab", "zwilling.", "Skrillex x Diplo", "Soft Cell"])
def test_real_names_stay_whole(name):
    assert split_artists(name) == [name]


@pytest.mark.parametrize("text, artists", [
    ("240 KM/H, Kø:lab, zwilling., Zwilling", ["240 KM/H", "Kø:lab", "zwilling.", "Zwilling"]),
    ("A$AP Rocky, Tyler, The Creator", ["A$AP Rocky", "Tyler, The Creator"]),
    ("Simon & Garfunkel, Kø:lab", ["Simon & Garfunkel", "Kø:lab"]),
    ("Kø:lab feat. Simon & Garfunkel", ["Kø:lab", "Simon & Garfunkel"]),
    ("Kø:lab (ft. zwilling.)", ["Kø:lab", "zwilling."]),
    ("A; B", ["A", "B"]), ("A, a", ["A"]), ("", []), (None, [])])
def test_texts_that_split(text, artists):
    assert split_artists(text) == artists


def test_known_names_settle_the_doubtful_ones():
    assert split_artists("Kø:lab, Simon & Garfunkel") == ["Kø:lab, Simon & Garfunkel"]       # one band or two acts?
    assert split_artists("Kø:lab, Simon & Garfunkel", {"simon & garfunkel"}) == ["Kø:lab", "Simon & Garfunkel"]
    assert split_artists("Moderat, The Prodigy") == ["Moderat, The Prodigy"]
    assert split_artists("Moderat, The Prodigy", {"the prodigy"}) == ["Moderat", "The Prodigy"]
    assert split_artists("Slow, Loris, Kø:lab", {"slow, loris"}) == ["Slow, Loris", "Kø:lab"]
    # a band called Earth in the library does not break up the other one
    assert split_artists("Earth, Wind & Fire", {"earth"}) == ["Earth, Wind & Fire"]


def test_youtube_lists_beat_the_text():
    listed = [{"name": "Slow, Loris", "id": "UC1"}, {"name": "B", "id": "UC2"}]
    assert track_artists("Slow, Loris, B", "", listed, set()) == ["Slow, Loris", "B"]
    # without an artist page a name can be several names in one text
    assert track_artists("x", "", [{"name": "240 KM/H, Kø:lab", "id": None}], set()) == ["240 KM/H", "Kø:lab"]
    assert track_artists("", "", None, set()) == ["Unknown Artist"]
    assert track_artists("B", "Various Artists", None, set()) == ["B", "Various Artists"]
    assert known_names({"A", "C, D"}, {"v": listed}) == {"a", "slow, loris", "b"}


def test_the_cached_library_keeps_each_artist():
    from scripts.vibe.library import _track
    t = _track({"videoId": "v", "title": "T", "artists": [{"name": "A, B", "id": "UC1"}, {"name": "C"}]})
    assert t["artist"] == "A, B, C"                     # what the sorter reads, as before
    assert t["artists"] == [{"name": "A, B", "id": "UC1"}, {"name": "C", "id": None}]


# ── in the player's library ──────────────────────────────────────────────────

def _song(root, name, artist, video_id=None, album=""):
    from mutagen.id3 import TALB, TIT2, TPE1
    from mutagen.wave import WAVE
    path = str(root / "PL" / f"{name}.wav")
    _wav(path, 1, video_id)
    w = WAVE(path)
    if w.tags is None:
        w.add_tags()
    w.tags.add(TIT2(encoding=3, text=name))
    w.tags.add(TPE1(encoding=3, text=artist))
    if album:
        w.tags.add(TALB(encoding=3, text=album))
    w.save()
    return path


@pytest.fixture
def library(tmp_path):
    dl = tmp_path / "dl"
    files = [_song(dl, "One", "240 KM/H, Kø:lab, zwilling."), _song(dl, "Two", "Kø:lab", album="Solo"),
             _song(dl, "Three", "KØ:LAB"), _song(dl, "Four", "Slow, Loris, Kø:lab", "listed00001"),
             _song(dl, "Five", "Earth, Wind & Fire", album="Hits")]
    vibe = tmp_path / "data" / "vibe"
    vibe.mkdir(parents=True)
    (vibe / "library.json").write_text(json.dumps({"liked": [], "playlists": [{"id": "p", "title": "PL", "tracks": [
        {"videoId": "listed00001", "artist": "Slow, Loris, Kø:lab",
         "artists": [{"name": "Slow, Loris", "id": "UC1"}, {"name": "Kø:lab", "id": "UC2"}]},
        {"videoId": "oldcache001", "artist": "X"}]}]}), encoding="utf-8")
    return default_library(str(tmp_path / "data"), str(dl), str(tmp_path / "none")), files


def _titles(lib, **kw):
    return {t["title"] for t in lib.list_tracks(**kw)["tracks"]}


def test_each_artist_lists_the_shared_track(library):
    lib, files = library
    before = [open(f, "rb").read() for f in files]
    lib.scan()
    assert {a["name"]: (a["tracks"], a["albums"]) for a in lib.artists()} == {
        "240 KM/H": (1, 0), "zwilling.": (1, 0), "Kø:lab": (4, 1), "Slow, Loris": (1, 0), "Earth, Wind & Fire": (1, 1)}
    assert _titles(lib, by="Kø:lab") == {"One", "Two", "Three", "Four"}
    assert _titles(lib, by="240 KM/H") == {"One"}
    assert [a["album"] for a in lib.albums(artist="Kø:lab")] == ["Solo"]
    assert _titles(lib, credit="Earth, Wind & Fire", album="Hits") == {"Five"}        # an album card
    # grouping only: files, names and the track's own artist text are as they were
    assert [open(f, "rb").read() for f in files] == before
    assert lib.list_tracks(q="one")["tracks"][0]["artist"] == "240 KM/H, Kø:lab, zwilling."


def test_an_existing_database_shows_artists_before_its_next_scan(library, tmp_path):
    lib, _ = library
    lib.scan()
    want = lib.artists()
    with lib._conn() as c:
        c.execute("DROP TABLE track_artists")
    again = default_library(str(tmp_path / "data"), str(tmp_path / "dl"), str(tmp_path / "none"))
    assert want and again.artists() == want


def test_a_removed_file_takes_its_artists_along(library):
    lib, files = library
    lib.scan()
    os.remove(files[0])
    lib.scan()
    assert "240 KM/H" not in {a["name"] for a in lib.artists()}


def test_api_filters_by_one_artist(client):
    r = client.get("/api/library/tracks?by=Nobody%20At%20All")
    assert r.status_code == 200 and r.get_json()["total"] == 0
    html = client.get("/").get_data(as_text=True)
    assert 'data-by="${esc(a.name)}"' in html
