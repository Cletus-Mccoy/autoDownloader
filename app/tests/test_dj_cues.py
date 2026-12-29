"""Resident DJ, cues in a mix (dj/cues.py): finding the frames that carry burned-in text,
contact sheets, what a cue text says, the transition a cue timeline describes, cues lined up
with audio levels, and change times from chapters or a track list. Generated frames only."""
import numpy as np

from dj import cues

H, W = 64, 48


def _frame(seed, text=False, legend=False):
    y, x = np.mgrid[0:H, 0:W]
    cx = 10 + (seed * 7) % 28                                        # a smooth bright light that moves: no text
    glow = 215.0 * np.exp(-((x - cx) ** 2 + (y - 15) ** 2) / 60.0)
    f = np.repeat((40 + glow).astype(np.uint8)[:, :, None], 3, axis=2)
    if text:
        f[30:40, 8:40] = 0
        f[32:38, 10:38:2] = 255                                                   # white strokes on black
    if legend:
        f[2:6, 2:20] = 0
        f[3:5, 3:19:2] = 255
    return f


def test_text_mask_wants_white_next_to_a_hard_edge():
    plain, texted = cues.text_mask(_frame(1)), cues.text_mask(_frame(1, text=True))
    assert texted[30:40].sum() > 60
    assert plain.sum() == 0 and int(_frame(1).max()) > cues.WHITE


def test_text_frames_keep_cue_frames_and_drop_a_static_legend():
    frames = np.stack([_frame(i, text=i in (4, 5, 11), legend=True) for i in range(14)])
    assert cues.text_frames(frames) == [3, 4, 5, 6, 10, 11, 12]
    assert cues.text_frames(np.stack([_frame(i, legend=True) for i in range(6)])) == []
    assert cues.text_frames(np.zeros((0, H, W, 3), dtype=np.uint8)) == []


def test_frozen_spans_find_a_paused_picture():
    frames = np.stack([_frame(i if i < 4 or i > 9 else 100) for i in range(14)])
    assert cues.frozen_spans(frames, fps=2.0, least=1.0) == [(2.0, 4.5)]
    assert cues.frozen_spans(frames[:1]) == []


def test_sheets_stamp_every_tile_with_its_frame_number():
    frames = np.stack([_frame(i) for i in range(5)])
    made = cues.sheets(frames, [0, 2, 4], cols=2, rows=1)
    assert [s.shape for s in made] == [(H, 2 * W, 3), (H, 2 * W, 3)]
    assert (made[0][:19, :16] == 0).any() and (made[0][2:17, 2:11] == (255, 255, 0)).all(axis=2).any()
    assert not np.array_equal(cues.stamp(frames[0], 7), cues.stamp(frames[0], 8))
    assert cues.sheets(frames, []) == []


def test_parse_action_reads_the_usual_cue_words():
    def p(text):
        a = cues.parse_action(text)
        return a["control"], a["band"], a["direction"]

    assert p("low-cut") == ("eq", "low", "out") and p("brings in low-end") == ("eq", "low", "in")
    assert p("low-mid decrease") == ("eq", "mid", "out") and p("high-eq increase") == ("eq", "high", "in")
    assert p("resets low-eq") == ("eq", "low", "out")
    assert p("cuts in fader") == ("fader", None, "in") and p("cuts fader") == ("fader", None, "out")
    assert p("*fade-in*") == ("fader", None, "in") and p("fade out") == ("fader", None, "out")
    assert p("high pass filter") == ("filter", None, "in") and p("cuts filter") == ("filter", None, "out")
    assert p("opening filter") == ("filter", None, "out")
    assert p("sets loop") == ("loop", None, "in") and p("exits loop") == ("loop", None, "out")
    assert p("delay send")[0] == "fx" and cues.parse_action("delay send")["fx"] == "delay"
    assert p("reverb") == ("fx", None, "in") and p("cuts fx") == ("fx", None, "out")
    assert p("back spin")[0] == "spin" and p("slow-down (brake)")[0] == "brake" and p("beat match")[0] == "tempo"
    assert p("trim increase") == ("trim", None, "in")
    assert cues.parse_action("master low-cut")["master"] and not cues.parse_action("low-cut")["master"]
    assert cues.parse_action("high pass filter")["fx"] == "high_pass"
    assert cues.parse_action("hello there")["control"] is None


def _cue(a, b, text, deck, kind="label"):
    return {"from": a, "to": b, "text": text, "colour": deck, "kind": kind}


SWAP = [_cue(0, 6, "let's look at this transition", "white", "comment"),
        _cue(10, 14, "fade in", "orange"), _cue(16, 16, "beat match", "orange"),
        _cue(30, 31, "low-cut", "blue"), _cue(32, 32, "brings in low-end", "orange"),
        _cue(40, 48, "high pass filter", "blue"), _cue(44, 44, "reverb", "blue"),
        _cue(50, 55, "fade out", "blue"), _cue(56, 56, "cuts fader", "blue"), _cue(57, 57, "cuts fx", "white")]


def test_a_cue_timeline_becomes_one_described_transition():
    acts = cues.actions(SWAP, fps=2.0)
    assert [a["text"] for a in acts][:2] == ["fade in", "beat match"] and all(a["control"] for a in acts)
    assert acts[0]["t0"] == 5.0 and acts[0]["t1"] == 7.5
    told = cues.describe(acts)
    assert (told["out_deck"], told["in_deck"]) == ("blue", "orange")
    assert told["label"] == "bass_swap" and told["start"] == 5.0 and told["swap"] == 16.0 and told["end"] == 28.5
    assert told["used"]["filter_out"] and told["used"]["fx"] == ["reverb"] and told["decks"] == 2


def test_labels_for_a_filter_blend_a_cut_and_a_chop():
    blend = [_cue(4, 8, "fade in", "orange"), _cue(20, 30, "high pass filter", "blue"), _cue(32, 40, "fade out", "blue")]
    assert cues.describe(cues.actions(blend))["label"] == "filter"
    plain = [_cue(4, 8, "fade in", "orange"), _cue(32, 40, "fade out", "blue")]
    assert cues.describe(cues.actions(plain))["label"] == "blend"
    cut = [_cue(4, 4, "cuts in fader", "orange"), _cue(4, 4, "cuts fader", "blue")]
    assert cues.describe(cues.actions(cut))["label"] == "cut"
    chops = []
    for k in range(6):
        chops += [_cue(4 + 2 * k, 4 + 2 * k, "cuts in fader", ("orange", "green")[k % 2]),
                  _cue(5 + 2 * k, 5 + 2 * k, "cuts fader", "blue")]
    assert cues.describe(cues.actions(chops))["label"] == "chop"
    assert cues.describe([])["label"] == "blend" and cues.roles([]) == (None, None)


def test_cues_line_up_with_the_audio_levels():
    beats = np.arange(0, 60, 0.5)                       # 120 BPM
    idx = np.arange(0, len(beats), 4)
    assert cues.bar_position(16.0, beats, idx) == (8, 0.0)
    assert cues.bar_position(17.25, beats, idx) == (8, 2.5)
    assert cues.bar_position(-1.0, beats, idx) is None
    times = np.arange(0, 60, 0.05)
    low = np.where((times >= 15.0) & (times < 16.0), -30.0, 0.0)       # the lows drop for the bar before the swap
    flat = np.zeros(len(times))
    acts = cues.actions(SWAP, fps=2.0)
    got = cues.align(cues.describe(acts), acts, beats, idx, times, {"low": low, "mid": flat, "high": flat})
    assert got["bpm"] == 120.0 and got["bars"] == round(23.5 / 2.0, 1) and got["swap_after_bars"] == 5.5
    assert got["swap_beats_from_bar"] == 0.0
    by_text = {s["text"]: s for s in got["steps"]}
    assert by_text["low-cut"]["heard"] is True and by_text["brings in low-end"]["heard"] is True
    assert by_text["cuts fader"]["heard"] is False and "heard" not in by_text["fade in"]
    assert got["cues_heard"] == [2, 4]
    assert cues.level_step(times, low, 0.05, 2.0) is None
    assert cues.align({}, [], beats[:4], idx[:1], times, {"low": low, "mid": flat, "high": flat}) == {}


def test_change_times_from_chapters_and_track_lists():
    assert cues.chapter_times([{"start_time": 0}, {"start_time": 95.5}, {"start_time": 301}]) == [0.0, 95.5, 301.0]
    assert cues.chapter_times([{"start_time": 0}]) == [] and cues.chapter_times(None) == []
    text = "Track list\n00:00 One - First\n03:15 Two - Second\n[1:02:03] Three - Third\nno stamp here"
    assert cues.tracklist_times(text) == [0.0, 195.0, 3723.0]
    assert cues.tracklist_times("0:10 a\n0:05 b\n0:20 c") == [] and cues.tracklist_times("") == []
