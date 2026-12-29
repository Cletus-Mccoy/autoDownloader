"""Resident DJ, reference tracks for a set scan (dj/references.py): the track list of a set,
fetching into a pool apart from the library, scanning with both indexes, and what is counted.
Synthetic audio and a fake downloader only."""
import json
import os

import numpy as np

from dj import references, sets
from tests.test_dj_sets import P, _analysis, world  # noqa: F401  (the synthetic mix of four tracks)


def test_clean_makes_a_search_of_a_listed_line():
    assert references.clean("02:15 - Some One & Other - A Title (Their Remix) [A Label]  - https://x.example/abc") == \
        "Some One & Other - A Title (Their Remix)"
    assert references.clean("7/ SOMEBODY -- A Song  http://x.example/1") == "SOMEBODY - A Song"
    assert references.clean("[1:02:03] Artist – Title") == "Artist - Title"
    assert references.clean("12:00 ID - ID") == "" and references.clean("05:00") == "" and references.clean(None) == ""


def test_entries_from_chapters_a_stamped_list_or_a_numbered_one():
    chapters = {"chapters": [{"title": "A - One", "start_time": 0}, {"title": "B - Two [Label]", "start_time": 200},
                             {"title": "C - Three", "start_time": 420}]}
    assert references.entries(chapters) == [{"name": "A - One", "time": 0.0}, {"name": "B - Two", "time": 200.0},
                                            {"name": "C - Three", "time": 420.0}]
    text = {"description": "A set.\n\nTRACK LIST\n00:00 - A - One\n03:20 - B - Two - https://x.example\n07:00 - C - Three\nFollow us 2024"}
    assert [e["name"] for e in references.entries(text)] == ["A - One", "B - Two", "C - Three"]
    assert references.entries(text)[1]["time"] == 200.0
    numbered = {"description": "TRACKLIST\n1/ A -- One http://x.example\n2/ B -- Two\n3/ C -- Three"}
    assert references.entries(numbered) == [{"name": "A - One", "time": None}, {"name": "B - Two", "time": None},
                                            {"name": "C - Three", "time": None}]
    # chapters that only name parts of the set are no track list; nor are two lines
    assert references.entries({"chapters": [{"title": "Intro", "start_time": 0}, {"title": "Part 2", "start_time": 9},
                                            {"title": "End", "start_time": 20}]}) == []
    assert references.entries({"description": "00:00 A - One\n03:00 B - Two"}) == [] and references.entries(None) == []


def test_fetch_track_asks_the_downloader_for_the_first_hit(tmp_path):
    seen = []

    class Done:
        returncode = 0
        stdout = ""

    def run(cmd, capture_output, text):
        seen.append(cmd)
        path = tmp_path / "abc.m4a"
        path.write_bytes(b"x")
        done = Done()
        done.stdout = f"{path}\tA - One (Official)\n"
        return done

    assert references.fetch_track("A - One", str(tmp_path), run=run) == (str(tmp_path / "abc.m4a"), "A - One (Official)")
    cmd = seen[0]
    assert cmd[0] == "yt-dlp" and cmd[-1] == "ytsearch1:A - One" and cmd[-2] == "--"
    assert "duration>90 & duration<900" in cmd and "--no-playlist" in cmd

    def nothing(cmd, capture_output, text):
        return Done()

    assert references.fetch_track("A - One", str(tmp_path), run=nothing) == (None, "no hit of track length")

    tries = []

    def refused(cmd, capture_output, text):
        tries.append(1)
        done = Done()
        done.returncode, done.stderr = 1, "ERROR: refused\n"
        return done

    assert references.fetch_track("A - One", str(tmp_path), run=refused, pause=(0, 0)) == (None, "ERROR: refused")
    assert len(tries) == 2                                              # tried once more, then said why


def _pool(world, tmp_path, names, limit=None, mb=None):  # noqa: F811
    """A reference pool from a fake downloader: "track N" is the synthetic track N."""
    def fetch(name, folder):
        os.makedirs(folder, exist_ok=True)
        if name == "missing":
            return None, None
        path = os.path.join(folder, name.replace(" ", "") + ".npy")
        np.save(path, world["signals"][int(name.split()[-1])])
        return path, name + " (hit)"

    def load(path, sample_rate):
        return np.load(path)

    said = []
    pool = references.build("My Set", [{"name": n, "time": None} for n in names], str(tmp_path), load, fetch=fetch,
                            analyse=lambda path: _analysis(int(os.path.basename(path)[5:-4])), limit=limit, mb=mb,
                            out=said.append, params=P)
    return pool, load, said


def test_a_set_is_scanned_against_the_library_and_its_own_tracks(world, tmp_path):  # noqa: F811
    library = sets.FingerprintIndex(P)
    library.add(1, world["signals"][1], {"size": 1, "mtime": 1.0})
    alone = sets.analyse_mix(library, world["mix"], world["signals"].get, world["analyses"])
    assert [s["track_id"] for s in alone["tracks"]] == [1] and alone["transitions"] == []      # the library alone

    pool, load, said = _pool(world, tmp_path, ["track 2", "track 3", "track 2", "missing", "track 4", "track 5"])
    assert pool["asked"] == 5 and pool["fetched"] == 4 and sorted(pool["paths"]) == [-4, -3, -2, -1]
    assert any("not fetched: missing" in line for line in said)
    report = references.scan(world["mix"], pool, library=library, library_signal=world["signals"].get,
                             library_analyses=world["analyses"], load=load, name="My Set")
    assert [s["track_id"] for s in report["tracks"]] == [1, -1, -2, -3]
    assert [s.get("name") for s in report["tracks"]] == [None, "track 2", "track 3", "track 4"]
    r = report["references"]
    assert (r["fetched"], r["found"], r["not_found"], r["library_found"]) == (4, 3, 1, 1)
    assert r["not_found_names"] == ["track 5"]                          # fetched, but not in the set: a wrong hit
    assert r["both_known"] == 3 and r["measured"] == 3
    # the same transitions as when every track is in the library
    whole = world["report"]["transitions"]
    assert [t["technique"] for t in report["transitions"]] == [t["technique"] for t in whole]
    assert [t["overlap_bars"] for t in report["transitions"]] == [t["overlap_bars"] for t in whole]
    assert report["transitions"][0]["camelot_to"] == "9A"               # the reference's own analysis is used

    # saved apart from the library index, with negative ids; the audio goes, the fingerprints stay
    folder = references.pool_dir(str(tmp_path), "My Set")
    assert folder.endswith(os.path.join("dj", "sets", "references", "my-set"))
    index, analyses = references.load_pool(str(tmp_path), "My Set", P)
    assert sorted(index.tracks) == [-4, -3, -2, -1] and analyses[-1]["camelot"] == "9A"
    assert not os.path.exists(os.path.join(str(tmp_path), "dj", "sets", sets.FingerprintIndex.META))
    assert references.drop_audio(str(tmp_path), "My Set") > 0
    assert not os.path.exists(os.path.join(folder, "audio")) and os.path.isfile(os.path.join(folder, "fingerprints.npz"))
    later = references.scan(world["mix"], {"index": index, "analyses": analyses}, library=library, name="My Set")
    assert later["references"]["found"] == 3 and later["references"]["measured"] == 0   # found, no audio to measure with
    assert references.load_pool(str(tmp_path), "Another set") == (None, {})


def test_the_limits_cap_what_is_fetched(world, tmp_path, monkeypatch):  # noqa: F811
    pool, _, said = _pool(world, tmp_path, ["track 2", "track 3", "track 4"], limit=2)
    assert pool["fetched"] == 2 and pool["skipped"] == 1 and any("limit reached" in line for line in said)
    small, _, _ = _pool(world, tmp_path / "b", ["track 2", "track 3", "track 4"], mb=0.0001)
    assert small["fetched"] == 1 and small["skipped"] == 2
    monkeypatch.setenv("DJ_REF_MAX_TRACKS", "7")
    monkeypatch.setenv("DJ_REF_MAX_MB", "12.5")
    assert references.max_tracks() == 7 and references.max_mb() == 12.5


def test_merged_refuses_ids_in_two_indexes(world):  # noqa: F811
    a, b = sets.FingerprintIndex(P), sets.FingerprintIndex(P)
    a.add(1, world["signals"][1])
    b.add(1, world["signals"][2])
    try:
        references.merged(a, b)
        assert False, "ids clash"
    except ValueError:
        pass
    assert len(references.merged(a, None).tracks) == 1


def test_a_set_without_a_track_list_says_so(tmp_path):
    from dj.tools import mix_ingest

    said = []
    assert mix_ingest.reference_scan(str(tmp_path / "set.m4a"), str(tmp_path), out=said.append) is None
    (tmp_path / "set.info.json").write_text(json.dumps({"description": "no list here"}))
    assert mix_ingest.reference_scan(str(tmp_path / "set.m4a"), str(tmp_path), out=said.append) is None
    assert "no track list" in said[0] and "blind" in said[0]
