"""dj.tools.endings_fill: the measured ending of a full song from its RMS tail (the planner reads it before the beat grid)."""
import json

import numpy as np
import pytest

from dj import planner, rulebook
from dj.tools import endings_fill as ef


def _tail(levels):
    """times and RMS dB from a list of (seconds, dB) plateaus, HOP_S apart, starting at 100 s."""
    rms = np.concatenate([np.full(int(round(sec / ef.HOP_S)), db, dtype=float) for sec, db in levels])
    return 100.0 + np.arange(len(rms)) * ef.HOP_S, rms


def test_a_gradual_fall_is_a_fade_out_with_its_6_db_point():
    # 40 s at -10 dB, then a 12 s fall in 3 dB steps to silence
    t, r = _tail([(40, -10.0), (3, -14.0), (3, -18.0), (3, -24.0), (3, -32.0), (10, -60.0)])
    e = ef.ending(t, r, duration=t[-1] + ef.HOP_S)
    assert e["kind"] == "fade"
    assert e["fade_start"] == 140.0            # the last 0.25 s within 3 dB of -10
    assert e["down6"] == 143.0                 # the last 0.25 s within 6 dB (the -14 step)
    assert e["sound_end"] == 152.0             # the last 0.25 s above -40 dBFS (the -32 step ends there)
    assert e["level_db"] == -10.0


def test_a_last_hit_with_a_ring_out_is_a_hard_ending():
    t, r = _tail([(40, -8.0), (1, -14.0), (1, -22.0), (1, -30.0), (10, -70.0)])
    e = ef.ending(t, r, duration=t[-1] + ef.HOP_S)
    assert e["kind"] == "hard" and e["fade_start"] == e["down6"] == e["sound_end"] == 143.0


def test_the_sound_starts_after_the_leading_silence():
    _, r = _tail([(1.5, -70.0), (0.5, -45.0), (20, -12.0)])
    assert ef.start_of_sound(r) == 2.0
    _, r = _tail([(20, -12.0)])
    assert ef.start_of_sound(r) == 0.0


def test_the_planner_reads_the_tool_file(tmp_path):
    t, r = _tail([(40, -10.0), (3, -14.0), (3, -18.0), (3, -24.0), (3, -32.0), (10, -60.0)])
    e = dict(ef.ending(t, r, duration=t[-1] + ef.HOP_S), sound_start=1.75)
    (tmp_path / "endings.json").write_text(json.dumps({"_version": ef.VERSION, "5": e}))
    track = {"track_id": 5, "duration": e["duration"], "bar_seconds": 2.0, "mix_in": 0.0, "bar_energy": [1.0] * 70}
    assert planner.attach_endings([track], str(tmp_path / "dj.db")) == 1
    assert rulebook.natural_ending(track) == (143.0, 152.0, "fade")
    assert rulebook.segue_point(track, "rock") == (143.0, 8.0, 0.0)    # from the 6 dB point, over 8 s of the fall at most
    assert planner.song_points(track, "full") == (1.75, 143.0)        # from its first sound to the crossfade start


def test_unreadable_files_do_not_stall_a_limited_run(tmp_path, monkeypatch):
    import sqlite3
    store, out = tmp_path / "dj.db", tmp_path / "endings.json"
    con = sqlite3.connect(store)
    con.execute("CREATE TABLE analysis (track_id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, size INTEGER)")
    con.executemany("INSERT INTO analysis VALUES (?, ?, ?, 100)", [(k, str(tmp_path), f"{k}.mp3") for k in range(1, 7)])
    con.commit()
    for k in range(1, 6):                                                   # 6 is not there
        (tmp_path / f"{k}.mp3").write_bytes(b"")
    pool = [{"track_id": k, "playlist": "Rock", "duration": 200.0} for k in range(1, 7)]
    monkeypatch.setattr(ef.planner, "load_pool", lambda *a, **k: pool)
    bad = {"1.mp3", "2.mp3"}
    monkeypatch.setattr(ef, "measure", lambda path, d: None if path[-5:] in bad else {"kind": "hard", "sound_end": d})
    args = ["--library", "x", "--store", str(store), "--out", str(out), "--no-cooldown", "--limit", "2", "--styles", "rock"]
    nights = []
    for _ in range(4):
        assert ef.main(args) == 0
        nights.append(sorted(k for k in ef.read(str(out)) if not k.startswith("_")))
    assert nights == [[], ["3", "4"], ["3", "4", "5"], ["3", "4", "5"]]
    assert set(ef.read(str(out))["_failed"]) == {"1", "2"}
    assert planner.attach_endings([dict(pool[2])], str(store)) == 1             # the planner reads past the failures
    bad.clear()
    con.execute("UPDATE analysis SET size = 101 WHERE track_id = 1")            # replaced: tried again
    con.commit()
    con.close()
    assert ef.main(args) == 0 and "1" in ef.read(str(out)) and set(ef.read(str(out))["_failed"]) == {"2"}


@pytest.mark.parametrize("tool", ["timbre", "endings"])
def test_a_night_on_which_nothing_can_be_measured_sets_no_file_aside(tmp_path, monkeypatch, capsys, tool):
    """Ten failures in a row, or no ffmpeg at all: not the files' fault."""
    import sqlite3
    from dj.tools import timbre_fill
    store, out = tmp_path / "dj.db", tmp_path / "out.json"
    con = sqlite3.connect(store)
    con.execute("CREATE TABLE analysis (track_id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, size INTEGER)")
    con.executemany("INSERT INTO analysis VALUES (?, ?, ?, 100)", [(k, str(tmp_path), f"{k}.mp3") for k in range(1, 31)])
    con.commit()
    con.close()
    for k in range(1, 31):
        (tmp_path / f"{k}.mp3").write_bytes(b"")
    pool = [{"track_id": k, "playlist": "Rock", "duration": 200.0, "bpm": 120.0} for k in range(1, 31)]
    good, asked, error = set(), [], [OSError("read error")]

    def measure(path, _):
        k = int(path.rsplit("/", 1)[1][:-4])
        asked.append(k)
        if k not in good:
            raise error[0]
        return {"kind": "hard", "sound_end": 1.0} if tool == "endings" else {"slices": [{"t": 0.0}]}
    mod = ef if tool == "endings" else timbre_fill
    monkeypatch.setattr(mod.planner, "load_pool", lambda *a, **k: pool)
    monkeypatch.setattr(*((ef, "measure") if tool == "endings" else (timbre_fill.timbre, "measure")), measure)
    args = ["--library", "x", "--store", str(store), "--out", str(out), "--no-cooldown", "--styles", "rock"]
    aside = lambda: {int(k) for k in mod.read(str(out))["_failed" if tool == "endings" else "failed"]}
    assert mod.main(args) == 1 and asked == list(range(1, 11)) and aside() == set()
    assert "10 files in a row" in capsys.readouterr().out
    asked.clear()
    good.update({3, 5})                                      # 1, 2 and 4 are the files' own; then the share goes away
    assert mod.main(args) == 1 and asked == list(range(1, 16)) and aside() == {1, 2, 4}
    asked.clear()
    error[0] = FileNotFoundError(2, "No such file or directory", "ffmpeg")
    assert mod.main(args) == 1 and asked == [6] and aside() == {1, 2, 4}
    good.update(range(1, 31))                                # all is well again: the others are measured, those three rest
    asked.clear()
    assert mod.main(args) == 0 and asked == list(range(6, 31)) and aside() == {1, 2, 4}
