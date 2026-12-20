"""In-track accents (dj/accents.py): budget, spacing, style bans, positions."""
import random

from dj import accents, planner, rulebook

BAR = 240 / 128


def _track(track_id, playlist="Techno", bpm=128.0, n=240):
    """Groove with a 16-bar breakdown every 64 bars and a fill before each 16-bar phrase."""
    e = [0.3] * 16 + [1.0] * (n - 16)
    for k in range(16, n, 16):
        e[k - 1] = 0.4 if k % 64 else e[k - 1]
    for b in range(80, n - 16, 64):
        e[b:b + 16] = [0.25] * 16
    bar = 240 / bpm
    return {"track_id": track_id, "playlist": playlist, "bpm": bpm, "bar_seconds": bar, "bar_energy": e,
            "downbeats": [k * bar for k in range(n)], "mix_in": 0.0, "camelot": "8A"}


def _set(playlist, energy, n_tracks=12, bpm=128.0):
    by_id, tracks, clock = {}, [], 0.0
    for i in range(n_tracks):
        t = _track(i + 1, playlist, bpm)
        by_id[t["track_id"]] = t
        play_from, mix_out = 0.0, 200 * t["bar_seconds"]
        tracks.append({"track_id": t["track_id"], "set_time": clock, "play_from": play_from, "mix_out": mix_out,
                       "transition": {"technique": "bass_swap", "bars": 16}})
        clock += mix_out - play_from
    event = {"phases": [{"name": "p", "minutes": clock / 60 + 1, "energy": energy}]}
    accents.plan_accents(event, tracks, by_id, random.Random(1), planner.phase_at)
    return tracks, by_id


def _all(tracks):
    return [(t["set_time"] + a["at"] - t["play_from"], a) for t in tracks for a in t["accents"]]


def test_techno_gets_throws_and_kills_on_phrase_ends_never_scratches():
    tracks, by_id = _set("Techno", 0.9)
    found = _all(tracks)
    names = {a["name"] for _, a in found}
    assert found and "echo_throw" in names and not names & {"scratch", "vocal_chop"}
    for t in tracks:
        for a in t["accents"]:
            track = by_id[t["track_id"]]
            assert abs(a["at"] - (rulebook.bar_time(track, a["bar"]) + a["beat"] * track["bar_seconds"] / 4)) < 0.01
            if a["name"] == "echo_throw":
                assert a["beat"] == 3.0                         # the last beat of the bar before a change


def test_spacing_same_trick_never_twice_in_a_row_and_big_ones_apart():
    tracks, _ = _set("Hiphop RnB Rap", 1.0, bpm=92.0)
    found = sorted(_all(tracks), key=lambda f: f[0])
    assert any(a["name"] == "scratch" for _, a in found)
    for (t0, a0), (t1, a1) in zip(found, found[1:]):
        assert a0["name"] != a1["name"] and t1 - t0 >= accents.SMALL_GAP - 1e-6
    bigs = [t for t, a in found if a["big"]]
    assert all(b - a >= accents.BIG_GAP - 1e-6 for a, b in zip(bigs, bigs[1:]))
    assert all(a["pattern"] in accents.SCRATCH_PATTERNS for _, a in found if a["name"] == "scratch")


def test_a_calm_phase_gets_fewer_accents_than_the_peak():
    calm, _ = _set("Techno", 0.1)
    peak, _ = _set("Techno", 1.0)
    assert len(_all(calm)) < len(_all(peak))


def test_styles_without_a_budget_play_none():
    tracks, _ = _set("Classical", 1.0)
    assert all(t["accents"] == [] for t in tracks)


def test_an_echo_throw_exit_is_not_followed_by_an_echo_throw_accent():
    tracks, by_id = _set("Techno", 1.0, n_tracks=2)
    tracks[0]["transition"] = {"technique": "echo_throw", "bars": 2}
    for t in tracks:
        t["accents"] = []
    accents.plan_accents({"phases": [{"name": "p", "minutes": 60, "energy": 1.0}]}, tracks, by_id,
                         random.Random(1), planner.phase_at)
    first = tracks[1]["accents"][:1]
    assert not first or first[0]["name"] != "echo_throw"
