"""Per-beat band loudness (dj/bands.py) and the engine curves port (dj/levels.py)."""
import numpy as np

from dj import bands, levels

SR = bands.BAND_SR


def _tone(freq, seconds, amp=0.5):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_a_bass_tone_is_in_the_low_band_a_mid_tone_is_not():
    audio = np.concatenate([_tone(60, 4), _tone(1000, 4)])
    beats = np.arange(0, 8, 0.5)
    k, low = bands.beat_bands(audio, SR, beats)
    assert len(k) == len(low) == len(beats)
    first, second = slice(1, 7), slice(9, 15)
    assert np.mean(low[first]) > np.mean(low[second]) + 30          # the 1 kHz tone has no low band
    assert abs(np.mean(k[first]) - np.mean(low[first])) < 3          # the bass tone: K ~ the low band
    assert abs(np.mean(k[second]) - (-9.0)) < 2.5                    # a 0.5 sine: -9 dBFS (+ ~0 dB K at 1 kHz)


def test_silence_reads_as_the_floor():
    k, low = bands.beat_bands(np.zeros(SR * 3, dtype=np.float32), SR, [0.0, 1.0, 2.0])
    assert k == [bands.FLOOR_DB] * 3 and low == [bands.FLOOR_DB] * 3


def test_add_bands_keeps_the_analysis():
    data = {"version": 5, "beats": [0.0, 0.5, 1.0, 1.5]}
    out = bands.add_bands(data, _tone(100, 2), SR)
    assert out["version"] == 5 and len(out["beat_k_db"]) == 4 and len(out["beat_low_db"]) == 4


def test_the_curves_port_matches_the_engine_shapes():
    out, inn = levels.curves("bass_swap", 16, 0.25)
    assert levels.value_at(inn["low"], 3.99, 0) == levels.KILL_DB and levels.value_at(inn["low"], 4, 0) == 0
    assert levels.value_at(inn["fader"], 4, 1) == 1 and levels.value_at(out["fader"], 4, 1) == 1
    assert 0.69 < levels.value_at(out["fader"], 10, 1) < 0.72
    o, i = levels.curves("chop", 8)
    assert levels.value_at(i["fader"], 0.5, 1) == 1 and levels.value_at(i["fader"], 1.5, 1) == 0
    assert levels.value_at(i["fader"], 4.25, 1) == 1 and levels.value_at(i["fader"], 4.75, 1) == 0
    o, i = levels.curves("chop", 4)                                   # 4 bars: half a bar each throughout
    assert levels.value_at(i["fader"], 0.75, 1) == 0
    o, i = levels.curves("cut", 1)
    assert levels.mix_beats("cut", 1) == 0 and levels.value_at(i["fader"], 0, 0) == 1


def test_the_knob_table_has_a_value_per_beat():
    (fo, lo, ro), (fi, li, ri) = levels.knob_table("blend", 8)
    assert len(fo) == len(fi) == 32
    assert fo[0] == 1 and fi[0] < 0.05 and fi[-1] > 0.9 and fo[-1] < 0.05
