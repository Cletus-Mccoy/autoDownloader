"""Resolving a duplicate takes the losing copy's file along (card 17): into
housekeeping's quarantine, and only when another copy is on disk."""
import json
import os
import shutil

import pytest

from tests.test_duplicates_api import FakeYT, _t



@pytest.fixture
def files_env(flask_app, tmp_path, monkeypatch):
    import app as flask_module
    import scripts.housekeeping as hk
    import scripts.ytmusic_auth as auth
    from scripts.musiclib import Library

    base = tmp_path / "downloads"
    monkeypatch.setattr(flask_module, "DOWNLOAD_DIR", str(base))
    monkeypatch.setattr(hk, "QUARANTINE", str(tmp_path / "orphans"))
    # Real downloads carry their watch URL in a tag; here the file holds its id.
    monkeypatch.setattr(hk, "video_id", lambda p: open(p).read().strip() or None)
    monkeypatch.setattr(Library, "scan_async", lambda self: False)

    def put(folder, **files):
        (base / folder).mkdir(parents=True, exist_ok=True)
        for name, vid in files.items():
            (base / folder / f"{name}.mp3").write_text(vid)
        (base / folder / hk.ARCHIVE).write_text(
            "".join(f"youtube {v}\n" for v in files.values()))

    put("ONE", shared="v2", song="v3")
    put("TWO", shared="v2", video="v4", other="v5")
    os.makedirs(f"{flask_module.VIBE_DIR}/reports", exist_ok=True)
    for stale in (flask_module.REMOVALS_LEDGER_FILE, flask_module.DUPES_DECISIONS_FILE):
        if os.path.exists(stale):
            os.remove(stale)
    with open(flask_module.VIBE_LIBRARY_FILE, "w") as f:
        json.dump({"playlists": [
            {"id": "p1", "title": "ONE", "tracks": [_t("v2", "s2", "Shared"),
                                                    _t("v3", "s3", "Same Song")]},
            {"id": "p2", "title": "TWO", "tracks": [_t("v2", "s2x", "Shared"),
                                                    _t("v4", "s4", "Same Song (Official Video)"),
                                                    _t("v5", "s5", "Other")]},
        ], "liked": []}, f)
    monkeypatch.setattr(auth, "headers_to_ytmusic", lambda: FakeYT())
    return flask_module, hk, base, tmp_path / "orphans"


def _resolve(client, key, keep):
    return client.post("/api/sort/duplicates/resolve", json={"key": key, "keep": keep})


def _quarantined(orphans):
    return sorted(p.relative_to(orphans).as_posix().split("/", 1)[1]
                  for p in orphans.rglob("*.mp3"))


def _ledger(orphans):
    return [row for p in orphans.rglob("housekeeping.json") for row in json.loads(p.read_text())]


def _plan(flask_module, hk, base):
    with open(flask_module.VIBE_LIBRARY_FILE) as f:
        library = json.load(f)
    return hk.scan(library, base=str(base), removed_ids={"v2", "v4"})["counts"]


def test_the_losing_playlists_file_is_quarantined(client, files_env):
    flask_module, hk, base, orphans = files_env
    r = _resolve(client, "B:v2", "ONE")
    assert r.get_json() == {"ok": True, "removed": 1, "quarantined": 1}
    assert not (base / "TWO/shared.mp3").exists()
    assert (base / "ONE/shared.mp3").exists() and (base / "TWO/other.mp3").exists()
    assert _quarantined(orphans) == ["TWO/shared.mp3"]
    # What housekeeping itself would have left: its ledger row, the id out of
    # the old archive, and nothing more for it to do.
    assert _ledger(orphans) == [{"kind": "spare", "videoId": "v2",
                                 "file": "shared.mp3", "from": "TWO"}]
    assert hk.read_archive(str(base / "TWO" / hk.ARCHIVE)) == ["v4", "v5"]
    assert hk.read_archive(str(base / "ONE" / hk.ARCHIVE)) == ["v2", "v3"]
    assert not any(_plan(flask_module, hk, base).values())


def test_the_losing_uploads_file_is_quarantined(client, files_env):
    flask_module, hk, base, orphans = files_env
    r = _resolve(client, "C:v3,v4", "v3")
    assert r.get_json()["quarantined"] == 1
    assert _quarantined(orphans) == ["TWO/video.mp3"]
    assert _ledger(orphans)[0]["kind"] == "removed"
    assert (base / "ONE/song.mp3").exists()


def test_both_uploads_in_one_playlist(client, files_env):
    """The kept copy may sit in the very folder the loser leaves."""
    flask_module, hk, base, orphans = files_env
    with open(flask_module.VIBE_LIBRARY_FILE) as f:
        lib = json.load(f)
    lib["playlists"][0]["tracks"].append(lib["playlists"][1]["tracks"].pop(1))
    with open(flask_module.VIBE_LIBRARY_FILE, "w") as f:
        json.dump(lib, f)
    shutil.move(str(base / "TWO/video.mp3"), str(base / "ONE/video.mp3"))
    assert _resolve(client, "C:v3,v4", "v3").get_json()["quarantined"] == 1
    assert _quarantined(orphans) == ["ONE/video.mp3"]
    assert (base / "ONE/song.mp3").exists()


@pytest.mark.parametrize("key,keep,lost,left", [
    ("B:v2", "ONE", "ONE/shared.mp3", "TWO/shared.mp3"),
    ("C:v3,v4", "v3", "ONE/song.mp3", "TWO/video.mp3"),
])
def test_the_only_copy_on_disk_stays(client, files_env, key, keep, lost, left):
    _, hk, base, orphans = files_env
    (base / lost).unlink()            # listed in ONE's archive, but not on disk
    before = hk.read_archive(str(base / "TWO" / hk.ARCHIVE))
    d = _resolve(client, key, keep).get_json()
    assert d["ok"] and "quarantined" not in d
    assert d["files_kept"] == [left.replace("/", ": ")]
    assert (base / left).exists() and not orphans.exists()
    assert hk.read_archive(str(base / "TWO" / hk.ARCHIVE)) == before


@pytest.mark.parametrize("other", ["empty", "link"])
def test_an_empty_or_linked_file_is_not_another_copy(client, files_env, monkeypatch, other):
    _, hk, base, orphans = files_env
    (base / "ONE/shared.mp3").unlink()
    if other == "empty":
        (base / "ONE/shared.mp3").write_text("")
        monkeypatch.setattr(hk, "video_id", lambda p: "v2" if p.endswith("shared.mp3") else None)
    else:
        (base / "ONE/shared.mp3").symlink_to(base / "TWO/shared.mp3")
    assert _resolve(client, "B:v2", "ONE").get_json()["files_kept"] == ["TWO: shared.mp3"]
    assert (base / "TWO/shared.mp3").exists() and not orphans.exists()


def test_a_failed_playlist_call_leaves_the_file(client, files_env, monkeypatch):
    _, _, base, orphans = files_env
    import scripts.ytmusic_auth as auth
    monkeypatch.setattr(auth, "headers_to_ytmusic", lambda: FakeYT(fail=True))
    assert _resolve(client, "B:v2", "ONE").status_code == 500
    assert (base / "TWO/shared.mp3").exists() and not orphans.exists()


def test_only_the_playlist_that_succeeded_loses_its_file(client, files_env, monkeypatch):
    flask_module, _, base, orphans = files_env
    with open(flask_module.VIBE_LIBRARY_FILE) as f:
        lib = json.load(f)
    lib["playlists"].append({"id": "p3", "title": "THREE", "tracks": [_t("v2", "s2y", "Shared")]})
    with open(flask_module.VIBE_LIBRARY_FILE, "w") as f:
        json.dump(lib, f)
    (base / "THREE").mkdir()
    (base / "THREE/shared.mp3").write_text("v2")

    class Half(FakeYT):
        def remove_playlist_items(self, pid, items):
            if pid == "p3":
                raise RuntimeError("session rejected")
    import scripts.ytmusic_auth as auth
    monkeypatch.setattr(auth, "headers_to_ytmusic", lambda: Half())
    r = _resolve(client, "B:v2", "ONE")
    assert r.status_code == 500 and r.get_json()["quarantined"] == 1
    assert _quarantined(orphans) == ["TWO/shared.mp3"]
    assert (base / "THREE/shared.mp3").exists()


def test_a_file_already_gone_is_fine(client, files_env):
    _, _, base, orphans = files_env
    (base / "TWO/shared.mp3").unlink()
    assert _resolve(client, "B:v2", "ONE").get_json() == {"ok": True, "removed": 1}
    assert not orphans.exists()


def test_a_failed_file_step_is_told(client, files_env, monkeypatch):
    flask_module, hk, base, _ = files_env

    def full(*a, **k):
        raise OSError("No space left on device")
    monkeypatch.setattr(hk.shutil, "move", full)
    r = _resolve(client, "B:v2", "ONE")
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "removed": 1,
                            "file_errors": ["TWO: No space left on device"]}
    assert (base / "TWO/shared.mp3").exists()
    # The archive still names it, so housekeeping picks it up as a spare.
    assert "v2" in hk.read_archive(str(base / "TWO" / hk.ARCHIVE))
    assert _plan(flask_module, hk, base)["spare"] == 1


def test_a_folder_outside_the_library_is_refused(client, files_env, tmp_path):
    _, _, base, orphans = files_env
    shutil.move(str(base / "TWO"), str(tmp_path / "elsewhere"))
    (base / "TWO").symlink_to(tmp_path / "elsewhere")
    d = _resolve(client, "B:v2", "ONE").get_json()
    assert d["ok"] and "music library" in d["file_errors"][0]
    assert (tmp_path / "elsewhere/shared.mp3").exists() and not orphans.exists()


def test_the_page_shows_what_happened_to_the_file(client):
    page = client.get("/sort/duplicates").get_data(as_text=True)
    assert 'id="file-notice"' in page and "showFileNotice(d)" in page
