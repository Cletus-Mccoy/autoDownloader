"""Per-beat band loudness (dj/bands.py) and the engine curves port (dj/levels.py)."""
import math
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
    # v10 (eqBlend): the lows step on the swap downbeat (sw = 4; the engine ramps the step over 25 ms ending 5 ms before it)
    assert levels.value_at(inn["low"], 3.99, 0) == levels.KILL_DB and levels.value_at(inn["low"], 4, 0) == 0
    assert levels.value_at(out["low"], 3.99, 0) == 0 and levels.value_at(out["low"], 4, 0) == levels.KILL_DB
    assert levels.value_at(inn["fader"], 4, 1) == 1 and levels.value_at(out["fader"], 4, 1) == 1
    assert abs(levels.value_at(inn["fader"], 1, 1) - 0.2) < 1e-9 and abs(levels.value_at(inn["fader"], 2, 1) - 0.8) < 1e-9   # heard from bar 1, 0.8 for the phrase before
    assert levels.value_at(out["fader"], 6, 1) == 1 and 0.80 < levels.value_at(out["fader"], 10, 1) < 0.82   # closes after the EQ swapped
    assert levels.value_at(inn["high"], 2, 0) == -9 and levels.value_at(inn["high"], 4, 0) == -3 and levels.value_at(inn["high"], 6, 0) == 0
    assert levels.value_at(inn["mid"], 2, 0) == -4 and levels.value_at(inn["mid"], 4, 0) == 0
    assert levels.value_at(out["high"], 2, 0) == 0 and levels.value_at(out["high"], 4, 0) == -6 and levels.value_at(out["high"], 6, 0) == -9
    assert levels.value_at(out["mid"], 4, 0) == -4 and levels.value_at(inn["fader"], 3, 1) == 1        # tops traded before the swap, equal power
    assert abs(levels.value_at(out["high"], 14, 0) - levels.TOP_OUT_HIGH_DB) < 1e-9 and levels.value_at(out["mid"], 8, 0) == -6
    assert levels.value_at(inn["hp"], 2, levels.HP_OFF) == levels.ISOLATE_HZ and levels.value_at(inn["hp"], 4, levels.HP_OFF) == levels.HP_OFF
    assert levels.value_at(out["hp"], 4, levels.HP_OFF) == levels.HP_OFF and abs(levels.value_at(out["hp"], 4.25, levels.HP_OFF) - 220) < 1e-6
    assert abs(levels.value_at(out["hp"], 8, levels.HP_OFF) - 400) < 1e-6 and abs(levels.value_at(out["hp"], 16, levels.HP_OFF) - 1200) < 1e-6
    assert "lp" not in out                                              # v10: no 700 Hz lowpass exit
    o8, i8 = levels.curves("bass_swap", 8, 0.5)                          # up to 8 bars: a fader blend, lows and highs in one beat
    assert "mid" not in i8 and levels.value_at(i8["high"], 3.74, 0) == -6 and levels.value_at(i8["high"], 4, 0) == 0
    assert levels.value_at(o8["high"], 4, 0) == -9 and levels.value_at(o8["fader"], 4, 1) == 1 and levels.value_at(i8["fader"], 4, 1) == 1
    o, i = levels.curves("chop", 8)
    assert levels.value_at(i["fader"], 0.5, 1) == 1 and levels.value_at(i["fader"], 1.5, 1) == 0
    assert levels.value_at(i["fader"], 4.25, 1) == 1 and levels.value_at(i["fader"], 4.75, 1) == 0
    o, i = levels.curves("chop", 4)                                   # 4 bars: half a bar each throughout
    assert levels.value_at(i["fader"], 0.75, 1) == 0
    o, i = levels.curves("cut", 1)
    assert levels.mix_beats("cut", 1) == 0 and levels.value_at(i["fader"], 0, 0) == 1


def test_a_hotter_incoming_bass_is_trimmed_on_the_swap():
    # v10 (fx.low_trim_db, levels.low_trim): the incoming's lows come in under full and open over the last eighth
    out, inn = levels.curves("bass_swap", 16, 0.25, trim=3.0)
    assert levels.value_at(inn["low"], 3.99, 0) == levels.KILL_DB and levels.value_at(inn["low"], 4, 0) == -3.0
    assert levels.value_at(inn["low"], 13.99, 0) == -3.0 and abs(levels.value_at(inn["low"], 15, 0) + 1.5) < 1e-6
    assert abs(levels.value_at(inn["low"], 16, 0)) < 1e-9
    assert levels.value_at(levels.curves("bass_swap", 16, 0.25)[1]["low"], 4, 0) == 0       # no trim: full on the swap
    assert levels.value_at(levels.curves("blend", 16, trim=2.0)[1]["low"], 8, 0) == -2.0    # a blend: on its middle swap

    # the trim itself: two records at one loudness (K) whose basslines (L) sit apart
    def track(low_db, n=200):
        return {"beats": [i * 0.5 for i in range(n)], "beat_k_db": [-15.0] * n, "beat_low_db": [low_db] * n, "bar_seconds": 2.0}
    assert levels.low_trim(track(-20.0), track(-15.0), 8, 20.0, 20.0, 0.25) == 4.0      # 5 dB hotter: capped at 4
    assert levels.low_trim(track(-20.0), track(-17.5), 8, 20.0, 20.0, 0.25) == 2.5
    assert levels.low_trim(track(-20.0), track(-19.0), 8, 20.0, 20.0, 0.25) == 0.0      # 1 dB: left alone
    assert levels.low_trim(track(-20.0), track(-24.0), 8, 20.0, 20.0, 0.25) == 0.0      # quieter: never boosted


def test_the_knob_table_has_a_value_per_beat():
    (fo, lo, ro), (fi, li, ri) = levels.knob_table("blend", 8)
    assert len(fo) == len(fi) == 32
    assert fo[0] == 1 and fi[0] < 0.05 and fi[-1] > 0.9 and fo[-1] < 0.05


def test_the_analysis_rate_gives_the_same_bands_as_the_fill_rate():
    t44 = np.arange(int(4 * 44100)) / 44100
    rich = sum(np.sin(2 * np.pi * f * t44) for f in (60, 400, 3000, 9000)) * 0.2      # 9 kHz: above BAND_SR's Nyquist
    t11 = np.arange(int(4 * SR)) / SR
    low_rate = sum(np.sin(2 * np.pi * f * t11) for f in (60, 400, 3000)) * 0.2
    beats = np.arange(0, 4, 0.5)
    k44, l44 = bands.beat_bands(rich.astype(np.float32), 44100, beats)
    k11, l11 = bands.beat_bands(low_rate.astype(np.float32), SR, beats)
    assert max(abs(a - b) for a, b in zip(k44[1:-1], k11[1:-1])) < 0.5
    assert max(abs(a - b) for a, b in zip(l44[1:-1], l11[1:-1])) < 0.5


def test_regrid_brings_the_bands_for_its_new_beats():
    from dj import analysis
    data = {"version": 4, "beats": [], "downbeats": []}
    out = analysis.regrid(data, np.zeros(44100 * 2, dtype=np.float32))
    assert out["beat_k_db"] == [] and out["beat_low_db"] == []


def test_the_fill_writes_the_bands_and_skips_done_rows(tmp_path, monkeypatch):
    import json
    import sqlite3
    from dj.tools import bands_fill
    store = str(tmp_path / "dj.db")
    con = sqlite3.connect(store)
    con.execute("CREATE TABLE analysis (track_id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, version INTEGER, data TEXT)")
    beats = [0.0, 0.5, 1.0, 1.5]
    con.execute("INSERT INTO analysis VALUES (1, '/x', 'a.mp3', 5, ?)", (json.dumps({"version": 5, "beats": beats}),))
    con.execute("INSERT INTO analysis VALUES (2, '/x', 'b.mp3', 5, ?)",
                (json.dumps({"version": 5, "beats": beats, "beat_k_db": [0] * 4, "beat_low_db": [0] * 4}),))
    con.commit()
    monkeypatch.setattr(bands, "load", lambda path, sample_rate=None: _tone(100, 2))
    assert bands_fill.main(["--store", store, "--workers", "1", "--no-cooldown"]) == 0
    one = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=1").fetchone()[0])
    two = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=2").fetchone()[0])
    assert one["version"] == 5 and len(one["beat_k_db"]) == 4 and one["beat_k_db"][1] > -20
    assert two["beat_k_db"] == [0] * 4            # already done: left alone


def test_the_fill_waits_out_the_cooldown():
    from dj.tools import bands_fill
    waited = []
    at = lambda m: (lambda: type("T", (), {"tm_min": m, "tm_sec": 0})())
    assert not bands_fill.cooldown(True, waited.append, at(49))
    assert bands_fill.cooldown(True, waited.append, at(55)) and 300 <= waited[0] <= 310
    assert not bands_fill.cooldown(False, waited.append, at(55))


def test_blend_lows_hand_over_at_a_constant_sum():
    """levels.curves mirrors dj_core.js: a blend's low gains add to one (-6 dB each halfway)."""
    for B in (4, 8, 16, 32):
        out, inn = levels.curves("blend", B)
        for b in [x / 4 for x in range(1, 4 * B)]:
            g = 10 ** (levels.value_at(inn["low"], b, 0) / 20) + 10 ** (levels.value_at(out["low"], b, 0) / 20)
            assert abs(g - 1) < 0.06, (B, b, g)       # the KILL_DB floor at the ends adds up to 0.05
        # v10: the lows step on the swap downbeat (one bass at a time; the engine's 25 ms edge takes the click)
        assert levels.value_at(inn["low"], B / 2 - 0.01, 0) == levels.KILL_DB and levels.value_at(inn["low"], B / 2, 0) == 0
        assert levels.value_at(out["low"], B / 2 - 0.01, 0) == 0 and levels.value_at(out["low"], B / 2, 0) == levels.KILL_DB
