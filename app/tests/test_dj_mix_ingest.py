"""Resident DJ, learning from mixes (dj/tools/mix_ingest.py): one record shape for a set
measured blind, a set with known changes and a clip whose cues name the transition; where the
guidance comes from; the genre only when given; the summary per genre. Synthetic audio only."""
import json

import numpy as np
import pytest

from dj import setstats
from dj.tools import mix_ingest
from tests.test_dj_setstats import BAR, BARS, _tracker, synthetic  # noqa: F401  (the synthetic set fixture)


def _load(signal):
    return lambda path: signal


CUES = {"fps": 2, "cues": [
    {"from": 0, "to": 4, "text": "a transition", "colour": "white", "kind": "comment"},
    {"from": 2 * int(2 * BARS * BAR), "to": 2 * int(2 * BARS * BAR) + 3, "text": "fade in", "colour": "orange", "kind": "label"},
    {"from": 2 * int((2 * BARS + 8) * BAR) - 1, "to": 2 * int((2 * BARS + 8) * BAR) - 1, "text": "low-cut", "colour": "blue",
     "kind": "label"},
    {"from": 2 * int((2 * BARS + 8) * BAR), "to": 2 * int((2 * BARS + 8) * BAR), "text": "brings in low-end",
     "colour": "orange", "kind": "label"},
    {"from": 2 * int((2 * BARS + 12) * BAR), "to": 2 * int((2 * BARS + 16) * BAR) - 1, "text": "fade out", "colour": "blue",
     "kind": "label"}]}


def test_a_plain_set_is_measured_blind_and_saved(synthetic, tmp_path):  # noqa: F811
    signal, beats = synthetic
    lines = []
    record = mix_ingest.measure("/nowhere/My Set.m4a", _tracker(beats), _load(signal), out_dir=str(tmp_path),
                                out=lines.append)
    assert record["kind"] == "set" and record["guidance"] == ["none"] and record["changes_from"] == "blind"
    assert record["genre"] is None and record["genre_from"] is None           # never guessed
    assert all(t["evidence"] == {"technique": "audio", "bars": "audio", "change": "audio"}
               for t in record["transitions"])
    saved = json.loads((tmp_path / "my-set.json").read_text())
    assert saved["name"] == "My Set" and len(saved["transitions"]) == len(record["transitions"])
    assert "signal" not in saved and any("changes" in line for line in lines)


def test_chapters_next_to_the_file_give_the_changes(synthetic, tmp_path):  # noqa: F811
    signal, beats = synthetic
    path = tmp_path / "set.m4a"
    (tmp_path / "set.info.json").write_text(json.dumps({"chapters": [
        {"start_time": 0}, {"start_time": BARS * BAR}, {"start_time": (2 * BARS + 8) * BAR}]}))
    assert mix_ingest.sidecar_changes(str(path))[1] == "chapters"
    record = mix_ingest.measure(str(path), _tracker(beats), _load(signal), genre="house", out=lambda *_: None)
    assert record["guidance"] == ["chapters"] and record["changes_from"] == "track list"
    assert record["genre"] == "house" and record["genre_from"] == "argument"
    assert [t["evidence"]["change"] for t in record["transitions"]] == ["chapters", "chapters"]
    blind = mix_ingest.measure(str(path), _tracker(beats), _load(signal), out=lambda *_: None, blind=True)
    assert blind["guidance"] == ["none"] and blind["changes_from"] != "track list"      # the marks left unused
    (tmp_path / "set.info.json").write_text(json.dumps({"description": "0:00 a\n1:20 b\n2:56 c"}))
    assert mix_ingest.sidecar_changes(str(path)) == ([0.0, 80.0, 176.0], "track list")
    (tmp_path / "set.info.json").write_text("not json")
    assert mix_ingest.sidecar_changes(str(path)) == ([], None)
    assert mix_ingest.sidecar_changes(str(tmp_path / "other.m4a")) == ([], None)


def test_a_clip_with_cues_is_one_labelled_transition(synthetic, tmp_path):  # noqa: F811
    signal, beats = synthetic
    record = mix_ingest.measure("clip.mp4", _tracker(beats), _load(signal), genre="ukg", cue_file=CUES,
                                out_dir=str(tmp_path), out=lambda *_: None)
    assert record["kind"] == "clip" and record["guidance"] == ["cues"] and len(record["transitions"]) == 1
    t = record["transitions"][0]
    assert t["label"] == "bass_swap" and t["evidence"]["label"] == "cue" and t["evidence"]["bars"] == "audio"
    assert t["bpm"] == pytest.approx(120.0, abs=0.5) and t["bars"] == pytest.approx(16.0, abs=0.6)
    assert t["swap_after_bars"] == pytest.approx(8.0, abs=0.3) and abs(t["swap_beats_from_bar"]) < 0.3
    assert t["detected"]["technique"] == "bass_swap" and t["agrees"] is True
    assert [a["text"] for a in record["cue_actions"]] == ["fade in", "low-cut", "brings in low-end", "fade out"]
    summary = mix_ingest.summary(mix_ingest.load_records(str(tmp_path)))
    assert summary["ukg"]["clips"]["label"] == {"bass_swap": 1}
    assert summary["ukg"]["clips"]["detection_agrees"] == [1, 1]


def test_summary_groups_by_the_given_genre(synthetic):  # noqa: F811
    signal, beats = synthetic
    a = mix_ingest.measure("a", _tracker(beats), _load(signal), genre="house", out=lambda *_: None)
    b = mix_ingest.measure("b", _tracker(beats), _load(signal), out=lambda *_: None)
    got = mix_ingest.summary([a, b])
    assert set(got) == {"house", "unset"} and got["house"]["sets"]["sets"] == 1
    assert got["house"]["sets"] == setstats.summary([a])


def test_fetch_passes_only_urls_to_the_downloader(tmp_path):
    calls = []

    class Done:
        returncode = 0

    def run(cmd):
        calls.append(cmd)
        return Done()

    assert mix_ingest.fetch(["/local/file.m4a"], str(tmp_path), run=run) == 0 and calls == []
    assert mix_ingest.fetch(["https://example.org/watch?v=1", "/local/file.m4a"], str(tmp_path), video=True, run=run) == 0
    cmd = calls[0]
    assert cmd[0] == "yt-dlp" and cmd[-1] == "https://example.org/watch?v=1" and cmd[-2] == "--"
    assert "--write-info-json" in cmd and "--no-playlist" in cmd and "mp4" in cmd


def test_small_helpers():
    assert mix_ingest.slug("Some DJ @ A Club, 2026!") == "some-dj-a-club-2026" and mix_ingest.slug("") == "mix"
    assert mix_ingest.agree("chop", "cut") and mix_ingest.agree("bass_swap", "bass_swap")
    assert not mix_ingest.agree("filter", "blend") and not mix_ingest.agree("unknown", "cut")
    assert mix_ingest.main(["measure", "a", "b", "--name", "x"]) == 2
