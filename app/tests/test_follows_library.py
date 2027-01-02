"""Songs whose video YouTube replaced come in, and the sorter hears what is on the disk."""
import json
import os
import subprocess
import sys

import pytest

import download as dl
from vibe import audio, config, pieces


# ── A video YouTube replaced ─────────────────────────────────────────────

def test_replaced_ids_pairs_even_stretches_and_keeps_candidates_for_the_rest():
    assert dl.replaced_ids(list("abcdef"), list("abXdef")) == ({"X": "c"}, {})
    assert dl.replaced_ids(list("abcde"), list("aXYe")) == ({}, {"X": ["b", "c", "d"], "Y": ["b", "c", "d"]})
    assert dl.replaced_ids(list("abc"), list("ac")) == ({}, {})        # a dead video only
    assert dl.replaced_ids(list("ab"), list("aZb")) == ({}, {"Z": []})


class _YT:
    def __init__(self, tracks):
        self.tracks = tracks

    def get_playlist(self, pid, limit=None):
        return {"tracks": self.tracks}


def _follow(tmp_path, monkeypatch, stored, tracks, have=(), files=(), **kw):
    folder = tmp_path / "Mix"
    folder.mkdir()
    (folder / "downloaded.txt").write_text("".join(f"youtube {v}\n" for v in have))
    for name in files:
        (folder / name).write_bytes(b"x")
    asked = []
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "REPLACED_FILE", str(tmp_path / "replaced.json"))
    monkeypatch.setattr(dl, "stored_ids", lambda url: list(stored))
    monkeypatch.setattr(dl, "download_playlist", lambda p: asked.extend(p["urls"]))
    n = dl.follow_replaced({"id": "P", "title": "Mix", "url": "u"}, _YT(tracks), **kw)
    return n, [u[-1] for u in asked]


def _t(vid, title="", **kw):
    return {"videoId": vid, "title": title or vid, **kw}


def test_the_new_video_is_fetched_once(tmp_path, monkeypatch):
    n, asked = _follow(tmp_path, monkeypatch, "abcd", [_t("a"), _t("X"), _t("c"), _t("Y")], have="abc")
    assert (n, asked) == (1, ["Y"])          # X: its song came in before b was replaced
    assert dl.load_replaced() == {"X": "b", "Y": "d"}


def test_gone_and_already_downloaded_songs_are_left_alone(tmp_path, monkeypatch):
    tracks = [_t("a"), _t("X", isAvailable=False), _t("Y")]
    assert _follow(tmp_path, monkeypatch, "abc", tracks, have="aY") == (0, [])


def test_an_uneven_stretch_goes_by_title(tmp_path, monkeypatch):
    tracks = [_t("a"), _t("X", "Night Ride (Original Mix)"), _t("Y", "Other"), _t("e")]
    got = _follow(tmp_path, monkeypatch, "abcde", tracks, have="ae", files=["NA - Somebody_-_Night_Ride.mp3"])
    assert got == (1, ["Y"])


def test_the_limit_holds(tmp_path, monkeypatch):
    got = _follow(tmp_path, monkeypatch, "abc", [_t("X"), _t("Y"), _t("Z")], limit=2)
    assert got == (2, ["X", "Y"])


def test_a_failed_check_does_not_stop_the_other_playlists(tmp_path, monkeypatch, capsys):
    done = []
    monkeypatch.setattr(dl, "get_playlists", lambda: [{"id": i, "title": i, "url": i} for i in ("A", "B")])
    monkeypatch.setattr(dl, "get_selection", lambda: [])
    monkeypatch.setattr(dl, "get_cookie_header", lambda: "x=y")
    monkeypatch.setattr(dl, "headers_to_ytmusic", lambda: object())
    monkeypatch.setattr(dl, "download_playlist", lambda p: done.append(p["title"]))
    monkeypatch.setattr(dl, "follow_replaced", lambda *a, **k: (_ for _ in ()).throw(KeyError("tracks")))
    monkeypatch.setattr(dl.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="1"))
    monkeypatch.setattr(sys, "argv", ["download.py"])
    dl.main()
    assert done == ["A", "B"] and "not checked" in capsys.readouterr().out


def test_several_urls_in_one_download(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(dl.subprocess, "run", lambda cmd, **k: seen.update(cmd=cmd) or subprocess.CompletedProcess(cmd, 0))
    dl.download_playlist({"title": "T", "url": "list", "urls": ["one", "two"]})
    assert "one" in seen["cmd"] and "two" in seen["cmd"] and "list" not in seen["cmd"]


# ── The sorter hears what is on the disk ─────────────────────────────────

@pytest.fixture
def disk(tmp_path, monkeypatch):
    for name, sub in (("DATA_DIR", "vibe"), ("AUDIO_DIR", "vibe/audio"), ("EMBED_DIR", "vibe/emb"), ("REPORT_DIR", "vibe/rep")):
        monkeypatch.setattr(config, name, str(tmp_path / sub))
    config.ensure_dirs()
    monkeypatch.setattr(dl, "REPLACED_FILE", str(tmp_path / "replaced.json"))
    monkeypatch.setattr(audio, "yt_dlp_binary", lambda: "/bin/true")
    monkeypatch.setattr(audio, "_prepare_cookies", lambda: None)
    return tmp_path


def test_downloaded_songs_are_cut_from_their_file_outside_the_cap(disk, monkeypatch):
    monkeypatch.setattr(pieces, "downloaded_files", lambda: {"a": "/x/a.mp3", "b": "/x/b.mp3", "bad": "/x/bad.mp3"})
    monkeypatch.setattr(audio, "cut_from_file", lambda path, vid: None if vid == "bad" else f"/cut/{vid}")
    asked = []
    monkeypatch.setattr(audio, "fetch_one", lambda t, c=None: asked.append(t["videoId"]) or f"/net/{t['videoId']}")
    # a dead video whose song is on the disk is heard too
    json.dump({"b": {"retry_after": "2999"}}, open(disk / "vibe" / "unavailable.json", "w"))
    got = audio.fetch_many([{"videoId": v} for v in ("a", "b", "bad", "n1", "n2")], workers=1, max_new=2)
    assert got == {"a": "/cut/a", "b": "/cut/b", "bad": "/net/bad", "n1": "/net/n1"}
    assert asked == ["bad", "n1"]


def test_a_large_first_night_is_spread_and_does_not_go_to_youtube(disk, monkeypatch):
    monkeypatch.setattr(audio, "MAX_FROM_DOWNLOADS", 2)
    monkeypatch.setattr(pieces, "downloaded_files", lambda: {v: v for v in "abcd"})
    monkeypatch.setattr(audio, "cut_from_file", lambda path, vid: vid)
    monkeypatch.setattr(audio, "fetch_one", lambda t, c=None: pytest.fail("asked YouTube"))
    assert set(audio.fetch_many([{"videoId": v} for v in "abcd"], workers=1, max_new=50)) == {"a", "b"}


def test_cut_from_file_takes_the_middle(disk):
    song = str(disk / "song.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=100", song], check=True)
    out = audio.cut_from_file(song, "vid")
    assert out == audio.snippet_path("vid") and audio.is_cached("vid")
    length = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out],
                            capture_output=True, text=True).stdout
    assert abs(float(length) - config.SNIPPET_SECONDS) < 1
    (disk / "broken.mp3").write_bytes(b"no music")
    assert audio.cut_from_file(str(disk / "broken.mp3"), "broken") is None
    assert os.listdir(config.AUDIO_DIR) == [os.path.basename(out)]      # no half files


def test_downloaded_files_opens_a_file_once_and_knows_the_new_id(disk, monkeypatch):
    import housekeeping
    (disk / "dl" / "Mix").mkdir(parents=True)
    song = disk / "dl" / "Mix" / "s.mp3"
    song.write_bytes(b"1")
    opened = []
    monkeypatch.setattr(housekeeping, "video_id", lambda p: opened.append(p) or "old")
    json.dump({"new": "old", "other": "absent"}, open(dl.REPLACED_FILE, "w"))
    for _ in range(2):
        assert pieces.downloaded_files(str(disk / "dl")) == {"old": str(song), "new": str(song)}
    assert len(opened) == 1
    song.write_bytes(b"22")
    pieces.downloaded_files(str(disk / "dl"))
    assert len(opened) == 2
