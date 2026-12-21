"""Holes in MP3 streams (dj/streamcheck.py), its fill tool and the pool guard."""
import json
import sqlite3

from dj import streamcheck

# one MPEG-1 layer III frame header: 320 kbps, 48 kHz, no padding -> 960 bytes, 1152 samples
HEADER = bytes([0xFF, 0xFB, 0xE4, 0x00])
FRAME = HEADER + bytes(range(256)) * 3 + bytes(956 - 768)


def _id3(size=300):
    body = b"\x01" * size
    s = size
    return b"ID3\x03\x00\x00" + bytes([(s >> 21) & 127, (s >> 14) & 127, (s >> 7) & 127, s & 127]) + body


def _mp3(frames, holes=(), tail=b"TAG" + b"x" * 125):
    """Frames with a hole (bytes) after frame index i for each (i, bytes) in holes."""
    at = dict(holes)
    out = _id3()
    for i in range(frames):
        out += FRAME + at.get(i, b"")
    return out + tail


def test_the_frame_header_reads_size_and_rate():
    assert len(FRAME) == 960
    assert streamcheck.frame_header(HEADER) == (960, 48000, 1152)
    assert streamcheck.frame_header(b"\x00\x00\x00\x00") is None


def test_a_clean_stream_with_tags_is_clean():
    out = streamcheck.check_bytes(_mp3(200))
    assert out == {"blocks": 0, "zero_blocks": 0, "junk": 0, "first_s": None, "bytes": 0}


def test_a_zero_block_is_found_with_its_place():
    # a broken download: zeros, then the cut-off start of a frame
    out = streamcheck.check_bytes(_mp3(200, holes=[(49, bytes(500_000) + FRAME[:300])]))
    assert out["blocks"] == out["zero_blocks"] == 1 and out["junk"] == 0
    assert out["bytes"] == 500_300
    assert abs(out["first_s"] - 50 * 1152 / 48000) < 0.01          # after 50 frames: 1.2 s


def test_junk_between_frames_counts_apart_from_zeros():
    out = streamcheck.check_bytes(_mp3(100, holes=[(10, b"rs some tag text" * 200), (60, bytes(5000))]))
    assert out["blocks"] == 2 and out["junk"] == 1 and out["zero_blocks"] == 1
    assert abs(out["first_s"] - 11 * 1152 / 48000) < 0.01


def test_zero_padding_or_a_short_tail_at_the_end_is_no_hole():
    assert streamcheck.check_bytes(_mp3(50, tail=bytes(100_000)))["blocks"] == 0
    assert streamcheck.check_bytes(_mp3(50, tail=b"\x12" * 500))["blocks"] == 0


def test_a_file_that_is_not_mp3_reads_clean(tmp_path):
    p = tmp_path / "a.flac"
    p.write_bytes(b"fLaC" + bytes(1000))
    assert streamcheck.check(str(p))["blocks"] == 0


def _store(tmp_path, rows):
    store = str(tmp_path / "dj.db")
    con = sqlite3.connect(store)
    con.execute("CREATE TABLE analysis (track_id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, version INTEGER, data TEXT)")
    for tid, rel, data in rows:
        con.execute("INSERT INTO analysis VALUES (?, ?, ?, 6, ?)", (tid, str(tmp_path), rel, json.dumps(data)))
    con.commit()
    return store, con


def test_the_fill_flags_damaged_files_and_skips_done_rows(tmp_path):
    from dj.tools import stream_fill
    (tmp_path / "ok.mp3").write_bytes(_mp3(100))
    (tmp_path / "bad.mp3").write_bytes(_mp3(100, holes=[(20, bytes(200_000))]))
    done = {"blocks": 9, "zero_blocks": 9, "junk": 0, "first_s": 1.0, "bytes": 1}
    store, con = _store(tmp_path, [(1, "ok.mp3", {"version": 6, "beats": [0.5]}),
                                   (2, "bad.mp3", {"version": 6, "beats": [0.5]}),
                                   (3, "bad.mp3", {"version": 6, "stream_damaged": done})])
    assert stream_fill.main(["--store", store, "--workers", "1", "--no-cooldown"]) == 0
    get = lambda t: json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (t,)).fetchone()[0])
    assert get(1)["stream_damaged"]["blocks"] == 0 and get(1)["version"] == 6 and get(1)["beats"] == [0.5]
    assert get(2)["stream_damaged"]["zero_blocks"] == 1
    assert get(3)["stream_damaged"] == done                 # already filled: left alone


def test_the_fill_can_take_a_list_of_ids(tmp_path):
    from dj.tools import stream_fill
    (tmp_path / "ok.mp3").write_bytes(_mp3(20))
    store, con = _store(tmp_path, [(1, "ok.mp3", {}), (2, "ok.mp3", {})])
    (tmp_path / "ids").write_text("2\n")
    assert stream_fill.main(["--store", store, "--ids-file", str(tmp_path / "ids"), "--workers", "1", "--no-cooldown"]) == 0
    get = lambda t: json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (t,)).fetchone()[0])
    assert "stream_damaged" not in get(1) and get(2)["stream_damaged"]["blocks"] == 0


def test_a_damaged_track_stays_out_of_the_pool(tmp_path):
    from dj import planner
    from dj.store import Store
    from tests.test_dj_planner import _make_library
    lib, store_path = _make_library(tmp_path)
    store = Store(store_path)
    base = {"version": 1, "duration": 300.0, "bpm": 124.0, "camelot": "8A", "energy": -10.0,
            "danceability": 1.0, "mix_in": 10.0, "mix_out": 280.0, "bar_seconds": 1.935, "phrases": []}
    store.save({"id": 1, "root": "/r", "relpath": "House/0.mp3", "size": 10, "mtime": 1.0},
               {**base, "stream_damaged": {"blocks": 1, "zero_blocks": 1, "junk": 0, "first_s": 13.1, "bytes": 9}})
    store.save({"id": 2, "root": "/r", "relpath": "House/1.mp3", "size": 10, "mtime": 1.0},
               {**base, "stream_damaged": {"blocks": 0, "zero_blocks": 0, "junk": 0, "first_s": None, "bytes": 0}})
    ids = {t["track_id"]: t for t in planner.load_pool(lib, store_path)}
    assert 1 not in ids and 2 in ids and "stream_damaged" not in ids[2]
