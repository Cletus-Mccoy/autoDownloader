"""Sub-groups inside a playlist (vibe/groups.py)."""
import numpy as np
import pytest

from vibe import groups


def _tracks(prefix, n):
    return [{"videoId": f"{prefix}{i}", "title": f"{prefix}{i}", "artist": prefix}
            for i in range(n)]


def _cloud(rng, axis, n, spread=0.05, dim=8):
    base = np.zeros(dim)
    base[axis] = 1.0
    return base + rng.normal(0, spread, size=(n, dim))


def _library(rng):
    """H holds three sounds (24 + 20 + 16), O is one sound, S is too small."""
    vectors, playlists = {}, []
    h = []
    for prefix, axis, n in (("u", 0, 24), ("g", 1, 20), ("j", 2, 16)):
        ts = _tracks(prefix, n)
        for t, v in zip(ts, _cloud(rng, axis, n)):
            vectors[t["videoId"]] = v
        h += ts
    playlists.append({"title": "H", "id": "H", "tracks": h})
    o = _tracks("o", 40)
    for t, v in zip(o, _cloud(rng, 4, 40)):
        vectors[t["videoId"]] = v
    playlists.append({"title": "O", "id": "O", "tracks": o})
    s = _tracks("s", 8)
    for t, v in zip(s, _cloud(rng, 5, 8)):
        vectors[t["videoId"]] = v
    playlists.append({"title": "S", "id": "S", "tracks": s})
    return {"playlists": playlists, "liked": []}, groups.track_vectors(vectors)


def test_discover_finds_the_three_sounds_and_leaves_one_sound_alone():
    lib, vectors = _library(np.random.default_rng(0))
    out = groups.discover(lib, vectors)

    assert set(out) == {"H", "O"}            # S is below MIN_TRACKS
    assert out["O"]["verdict"] == "one sound"
    assert out["H"]["verdict"] == "3 groups"
    sizes = [g["size"] for g in out["H"]["groups"]]
    assert sizes == [24, 20, 16]             # biggest first, numbered 1..3
    assert [g["number"] for g in out["H"]["groups"]] == [1, 2, 3]
    first = {e["artist"] for e in out["H"]["groups"][0]["examples"]}
    assert first == {"u"}


def test_clear_groups_are_stable():
    lib, vectors = _library(np.random.default_rng(4))
    out = groups.discover(lib, vectors)
    assert out["H"]["stability"] >= groups.MIN_STABILITY


def test_an_unstable_split_is_not_proposed(monkeypatch):
    lib, vectors = _library(np.random.default_rng(5))
    monkeypatch.setattr(groups, "stability", lambda *a, **k: 0.2)
    out = groups.discover(lib, vectors)
    assert out["H"]["verdict"] == "unstable" and out["H"]["groups"] == []


def test_piece_vectors_are_averaged_to_one_unit_vector():
    raw = {"a": np.array([[1.0, 0.0], [0.0, 1.0]]), "b": np.array([3.0, 4.0])}
    v = groups.track_vectors(raw)
    assert np.allclose(np.linalg.norm(v["a"]), 1.0)
    assert np.allclose(v["a"], [2 ** -0.5, 2 ** -0.5])
    assert np.allclose(v["b"], [0.6, 0.8])


def test_confirmed_group_keeps_its_members_and_a_track_can_join_two_groups(monkeypatch):
    """The old rule (VIBE_GROUP_MARGIN_PERCENTILE=0): a track between two sounds joins both."""
    monkeypatch.setattr(groups, "MARGIN_PERCENTILE", 0)
    lib, vectors = _library(np.random.default_rng(1))
    proposals = groups.discover(lib, vectors)
    confirmed = groups.confirm(proposals, {}, "H", {1: "UK rap", 3: "Boom bap"})
    assert [g["name"] for g in confirmed["H"]] == ["UK rap", "Boom bap"]

    # A track halfway between two sounds joins both groups.
    border = {"videoId": "x0", "title": "x0", "artist": "x"}
    lib["playlists"][0]["tracks"].append(border)
    c1, c3 = (np.asarray(g["centroid"]) for g in confirmed["H"])
    v = c1 / np.linalg.norm(c1) + c3 / np.linalg.norm(c3)
    vectors["x0"] = v / np.linalg.norm(v)
    # widen the cutoffs a little so the border track qualifies
    for g in confirmed["H"]:
        g["cutoff"] = 0.6

    found = groups.memberships(lib, vectors, confirmed)
    uk = {t["videoId"] for t in found["UK rap"]}
    bb = {t["videoId"] for t in found["Boom bap"]}
    assert "x0" in uk and "x0" in bb
    assert all(i.startswith(("u", "x")) for i in uk)
    assert all(i.startswith(("j", "x")) for i in bb)


def _border_case():
    lib, vectors = _library(np.random.default_rng(1))
    proposals = groups.discover(lib, vectors)
    confirmed = groups.confirm(proposals, {}, "H", {1: "UK rap", 3: "Boom bap"})
    border = {"videoId": "x0", "title": "x0", "artist": "x"}
    lib["playlists"][0]["tracks"].append(border)
    c1, c3 = (np.asarray(g["centroid"]) for g in confirmed["H"])
    v = c1 / np.linalg.norm(c1) + c3 / np.linalg.norm(c3)
    vectors["x0"] = v / np.linalg.norm(v)
    for g in confirmed["H"]:
        g["cutoff"] = 0.6
    return lib, vectors, confirmed


def test_margin_rule_keeps_a_track_between_two_sounds_out_of_both():
    lib, vectors, confirmed = _border_case()
    assert all(g["margin"] is not None and g["margin"] > 0 for g in confirmed["H"])
    found = groups.memberships(lib, vectors, confirmed)
    uk = {t["videoId"] for t in found["UK rap"]}
    bb = {t["videoId"] for t in found["Boom bap"]}
    assert "x0" not in uk and "x0" not in bb
    assert not uk & bb                                   # at most one group per track
    assert all(i.startswith("u") for i in uk) and all(i.startswith("j") for i in bb)
    assert len(uk) >= 10 and len(bb) >= 10               # clear members still join


def test_groups_confirmed_before_the_margin_rule_keep_the_old_rule():
    lib, vectors, confirmed = _border_case()
    for g in confirmed["H"]:
        g.pop("margin")                                  # as stored before the rule
    found = groups.memberships(lib, vectors, confirmed)
    assert "x0" in {t["videoId"] for t in found["UK rap"]}
    assert "x0" in {t["videoId"] for t in found["Boom bap"]}


def test_one_kept_group_is_decided_by_its_cutoff_alone():
    lib, vectors = _library(np.random.default_rng(1))
    proposals = groups.discover(lib, vectors)
    confirmed = groups.confirm(proposals, {}, "H", {1: "UK rap"})
    found = groups.memberships(lib, vectors, confirmed)
    assert len(found["UK rap"]) >= 10


def test_a_loose_group_does_not_swallow_a_tight_neighbour():
    """A low cutoff alone would let group 1 take every track; nearest-first stops it."""
    lib, vectors = _library(np.random.default_rng(3))
    proposals = groups.discover(lib, vectors)
    confirmed = groups.confirm(proposals, {}, "H", {1: "Loose", 2: "Tight"})
    confirmed["H"][0]["cutoff"] = -1.0       # loose: everything clears its bar
    found = groups.memberships(lib, vectors, confirmed)
    assert not any(t["videoId"] in {x["videoId"] for x in found["Loose"]} for t in found["Tight"])
    # Tight has 20 tracks; the margin rule leaves out its least clear ~30%.
    assert len(found["Tight"]) >= 12
    assert all(t["videoId"].startswith("g") for t in found["Tight"])


def test_confirm_refuses_unknown_groups_and_duplicate_names():
    lib, vectors = _library(np.random.default_rng(2))
    proposals = groups.discover(lib, vectors)
    with pytest.raises(ValueError):
        groups.confirm(proposals, {}, "H", {9: "Nope"})
    with pytest.raises(ValueError):
        groups.confirm(proposals, {}, "O", {1: "Nope"})      # one sound: nothing to confirm
    with pytest.raises(ValueError):
        groups.confirm(proposals, {}, "H", {1: "Same", 2: "same"})
    other = {"X": [{"name": "Taken", "centroid": [1.0], "cutoff": 0.5}]}
    with pytest.raises(ValueError):
        groups.confirm(proposals, other, "H", {1: "Taken"})
    # an empty selection forgets the playlist
    kept = groups.confirm(proposals, {"H": other["X"]}, "H", {})
    assert "H" not in kept


def test_parse_names():
    assert groups.parse_names("1=Jazzy boom-bap, 3 = 90s gangsta") == {1: "Jazzy boom-bap", 3: "90s gangsta"}
    with pytest.raises(ValueError):
        groups.parse_names("one=x")
    with pytest.raises(ValueError):
        groups.parse_names("1=")


def test_write_playlists_relative_paths_and_cleans_only_its_own(tmp_path):
    music = tmp_path / "music"
    (music / "Hiphop").mkdir(parents=True)
    song = music / "Hiphop" / "A - B.mp3"
    song.write_bytes(b"")
    out = music / "_groups"
    out.mkdir()
    (out / "mine.m3u").write_text("#EXTM3U\nsomething\n")          # not ours: stays
    (out / "Old.m3u").write_text(f"#EXTM3U\n{groups.MARKER} Old\n")  # ours, unconfirmed: goes

    tracks = [{"videoId": "v1", "artist": "A", "title": "B"},
              {"videoId": "v2", "artist": "C", "title": "D"}]       # v2 not downloaded
    written = groups.write_playlists({"Boom/bap": tracks}, {"v1": str(song)}, str(out))

    assert written == {"Boom/bap": 1}
    text = (out / "Boom bap.m3u").read_text().splitlines()
    assert text[0] == "#EXTM3U" and text[1].startswith(groups.MARKER)
    assert text[-1] == "../Hiphop/A - B.mp3"
    assert (out / "mine.m3u").exists()
    assert not (out / "Old.m3u").exists()


def test_name_prompt_and_reply_parsing():
    gs = [{"number": 1, "size": 3, "examples": [{"artist": "Gang Starr", "title": "Moment Of Truth"}]},
          {"number": 2, "size": 2, "examples": [{"artist": "Central Cee", "title": "Sprinter"}]}]
    prompt = groups.name_prompt("Hiphop", gs)
    assert "Gang Starr - Moment Of Truth" in prompt and "Group 2 (2 songs)" in prompt
    reply = 'Sure!\n```json\n{"1": "Jazzy boom-bap", "2": "UK rap", "7": "ghost"}\n```'
    assert groups.parse_name_reply(reply, {1, 2}) == {1: "Jazzy boom-bap", 2: "UK rap"}
    assert groups.parse_name_reply("no json here", {1}) == {}


def _local_rows(prefix, vecs):
    rows = [{"videoId": f"lf-{prefix}{i}", "artist": prefix, "title": f"{prefix}{i}",
             "_source": "local", "_path": f"/lib/{prefix}{i}.mp3"} for i in range(len(vecs))]
    return rows, groups.track_vectors({r["videoId"]: v for r, v in zip(rows, vecs)})


def test_local_files_let_a_playlist_split_that_youtube_alone_cannot():
    rng = np.random.default_rng(6)
    lib, vectors = _library(rng)
    assert groups.discover(lib, vectors)["O"]["verdict"] == "one sound"
    rows, lvec = _local_rows("n", _cloud(rng, 6, 30))       # a second sound, only on disk
    out = groups.discover(lib, vectors, local={"O": rows}, local_vectors=lvec)
    assert out["O"]["verdict"] == "2 groups" and out["O"]["tracks"] == 70
    local_group = next(g for g in out["O"]["groups"] if g["examples"][0]["source"] == "local")
    assert all(e["videoId"].startswith("lf-n") for e in local_group["examples"])


def test_local_files_count_towards_the_minimum_size():
    rng = np.random.default_rng(7)
    lib, vectors = _library(rng)
    assert "S" not in groups.discover(lib, vectors)                # 8 YouTube tracks: too small
    rows, lvec = _local_rows("s-local", _cloud(rng, 5, 25))
    out = groups.discover(lib, vectors, local={"S": rows}, local_vectors=lvec)
    assert out["S"]["tracks"] == 33
