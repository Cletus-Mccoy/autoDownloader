"""Step 0 of the perform push (dj-perform-contract.md section 7): the placement
pass with stub steps changes no plan, place_tricks' skip/busy, retime, the new
event types, the stub assets, and the engine plugin page."""

import random

import pytest

from scripts.dj import learning, perform, tricks
from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def _track(i, bpm=126.0, n_bars=96):
    bar = 240.0 / bpm
    return {"track_id": i, "title": f"T{i}", "artist": "A", "playlist": "techno", "bpm": bpm, "bar_seconds": bar,
            "downbeats": [k * bar for k in range(n_bars)], "beats": [k * bar / 4 for k in range(4 * n_bars)],
            "bar_energy": [1.0 if (k // 16) % 2 == 0 or k < 4 else 0.3 for k in range(n_bars)], "duration": n_bars * bar}


def _set():
    seq = [_track(i) for i in range(1, 5)]
    tracks, clock = [], 0.0
    for i, t in enumerate(seq):
        tr = {"technique": "bass_swap", "bars": 16, "tempo": 126.0} if i < 3 else None
        play_from, mix_out = 8 * t["bar_seconds"], 80 * t["bar_seconds"]
        tracks.append({"track_id": t["track_id"], "playlist": "techno", "bpm": 126.0, "set_time": round(clock, 1),
                       "play_from": play_from, "mix_out": mix_out, "transition": tr, "reasons": []})
        clock += mix_out - play_from
    return seq, tracks


def _phase(event, seconds):
    return {"name": "peak", "energy": 0.9, "hard": False}


def test_place_with_stubs_is_place_tricks(monkeypatch):
    import copy
    from scripts.dj import layers
    monkeypatch.setattr(layers, "plan_layers", lambda ctx: {})   # HOOK(B4): layers.py is no stub any more
    from scripts.dj import fx                                   # HOOK(B2): fx.py is no stub any more;
    monkeypatch.setattr(fx, "TRICK_NAMES", ())                  # with its stub behaviour put back the
    monkeypatch.setattr(fx, "place_effects", lambda ctx: {})    # pass must still equal place_tricks
    from scripts.dj import moves                                # moves.py is no stub any more: cues and jumps
    monkeypatch.setattr(moves, "plan_moves", lambda ctx: {})
    seq, a = _set()
    b = copy.deepcopy(a)
    tricks.place_tricks({"x": 1}, seq, a, random.Random("tricks-7"), {}, {}, phase_at=_phase)
    out = perform.place({"x": 1}, seq, b, 7, {}, {}, _phase)
    assert a == b
    assert out["notes"] == [] and not any(out["counts"][k] for k in ("keys", "moves", "layers", "fx"))


def test_place_tricks_skip_and_busy():
    seq, a = _set()
    n = tricks.place_tricks({"x": 1}, seq, a, random.Random(1), {}, {}, phase_at=_phase)
    names = {k["name"] for t in a for k in t.get("tricks") or []}
    assert n["in_track"] > 0 and names
    seq, b = _set()
    tricks.place_tricks({"x": 1}, seq, b, random.Random(1), {}, {}, phase_at=_phase, skip=names)
    assert not any(k["name"] in names for t in b for k in t.get("tricks") or [])
    seq, c = _set()
    m = tricks.place_tricks({"x": 1}, seq, c, random.Random(1), {}, {}, phase_at=_phase, busy=lambda t0, t1, deck: True)
    assert m == {"in_track": 0, "transition": 0}


def test_ledger_and_set_time_and_retime():
    seq, tracks = _set()
    ctx = perform.Context({}, seq, tracks, 3, {}, {}, None)
    t = tracks[1]
    t["jumps"] = [{"at": t["play_from"] + 40.0, "to": t["play_from"] + 20.0}]     # 20 s more of this track
    assert ctx.set_time(1, t["play_from"] + 10.0) == pytest.approx(t["set_time"] + 10.0)
    assert ctx.set_time(1, t["play_from"] + 50.0) == pytest.approx(t["set_time"] + 70.0)
    before = tracks[2]["set_time"]
    perform.retime(tracks)
    assert tracks[2]["set_time"] == pytest.approx(before + 20.0, abs=0.11)
    ctx.ledger.add(10, 20, "t1", "echo", "echo", ref={"effect": True})
    assert ctx.ledger.busy_for_tricks(15, 16, "t1") and not ctx.ledger.busy_for_tricks(15, 16, "t2")
    assert ctx.ledger.wet_channels(0, 30) == {"t1"} and ctx.ledger.count(0, 30, family="echo") == 1
    assert ctx.rng("a").random() == random.Random("a-3").random()


@pytest.mark.parametrize("kind, extra", [("trick", {"value": "scratch"}), ("beat_jump", {"bars": -16, "value": 12.5}),
                                         ("fx", {"value": "echo"}), ("layer", {"value": "L1"})])
def test_new_event_types_are_stored(kind, extra):
    event, err = learning.validate_event({"type": kind, "track_id": 3, **extra})
    assert err is None and event["type"] == kind


def test_beat_jump_bars_zero_refused():
    assert learning.validate_event({"type": "beat_jump", "track_id": 3, "bars": 0})[1]
    assert learning.validate_event({"type": "transition_start", "track_id": 3, "next_track_id": 4, "bars": -2})[1]


@pytest.mark.parametrize("name", ["dj_fx.js", "dj_decks.js", "dj_moves.js", "dj_keys.js"])
def test_perform_assets_served_and_in_the_page(client, name):
    assert client.get(f"/dj/assets/{name}").status_code == 200
    assert f"/dj/assets/{name}" in client.get("/").get_data(as_text=True)


def test_engine_plugins_page(chrome):
    """Step 0 in the real engine: hooks in order, a throwing plugin counted and
    harmless, kicks together with and without plugins, the FX points, deckTimeAt, jumpAt."""
    result = _run_page(chrome, "dj_perform_base_test.html", 150)
    assert result.startswith("PASS"), result[:3000]
