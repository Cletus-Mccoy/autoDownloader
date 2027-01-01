"""Resident DJ learning: event checks, the self-check of a mix on made-up
analyses, turning a set's events into scores, the nightly command and step,
and the two endpoints."""
import importlib
import io
import json
import random
import sqlite3
import sys
import time

import pytest

from dj import learning
from dj.learning import (Learner, NeutralLearner, check_transition, context_keys, load_learner,
                         shrink, validate_event, words)
from dj.store import Store

NOW = 1_800_000_000.0


# ── made-up analyses ─────────────────────────────────────────────────────
def _analysis(bpm=124.0, camelot="8A", gain=-6.0, quiet_ends=True, conf=0.9, n_bars=160):
    """A track with downbeats every bar, phrases every 8 bars, a 16-bar quiet
    intro and a quiet outro from bar 136 (both loud all the way when quiet_ends=False)."""
    bar = 240.0 / bpm
    downbeats = [round(i * bar, 3) for i in range(n_bars)]
    energy = [1.0] * n_bars
    if quiet_ends:
        energy = [0.3 if i < 16 or i >= 136 else 1.0 for i in range(n_bars)]
    return {"bpm": bpm, "camelot": camelot, "replay_gain": gain, "energy": -9.0,
            "duration": n_bars * bar, "bar_seconds": bar, "downbeats": downbeats,
            "phrases": downbeats[::8], "bar_energy": energy, "downbeat_confidence": conf,
            "phrase_confidence": 0.6, "mix_in": 0.0, "mix_out": downbeats[136]}


def _save(store, track_id, result):
    store.save({"id": track_id, "root": "/r", "relpath": f"{track_id}.mp3", "size": 1, "mtime": 1.0},
               {"version": 1, **result})


def _plan_table(path, plan_id, plan, text=""):
    """dj_plans as the planner writes it."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS dj_plans (plan_id TEXT PRIMARY KEY, created_at REAL, "
                 "request TEXT, plan TEXT)")
    conn.execute("INSERT OR REPLACE INTO dj_plans VALUES (?, ?, ?, ?)",
                 (plan_id, NOW, json.dumps({"text": text}), json.dumps({"plan_id": plan_id, **plan})))
    conn.commit()
    conn.close()


def _ev(**kw):
    kw.setdefault("at", NOW - 100)
    event, error = validate_event(kw, now=NOW)
    assert error is None, error
    return event


# ── events in ────────────────────────────────────────────────────────────
def test_validate_accepts_the_contract_events():
    for raw in ({"type": "track_start", "track_id": 1, "plan_id": "p-1"},
                {"type": "skip", "track_id": 1, "position": 12.5},
                {"type": "transition_start", "track_id": 1, "next_track_id": 2, "technique": "bass_swap", "bars": 32},
                {"type": "feedback", "track_id": 1, "next_track_id": 2, "value": "good"},
                {"type": "feedback", "track_id": 1, "value": -0.5},
                {"type": "volume", "track_id": 1, "value": 0.8},
                {"type": "nudge", "value": "more energy"},
                {"type": "replan"}):
        event, error = validate_event(raw, now=NOW)
        assert error is None and event["type"] == raw["type"]


@pytest.mark.parametrize("raw", [
    None, [], {"type": "dance", "track_id": 1}, {"type": "skip"}, {"type": "skip", "track_id": True},
    {"type": "skip", "track_id": -3}, {"type": "skip", "track_id": "7"},
    {"type": "transition_start", "track_id": 1},
    {"type": "volume", "track_id": 1, "value": 5}, {"type": "volume", "track_id": 1, "value": "loud"},
    {"type": "feedback", "track_id": 1, "value": "meh"}, {"type": "feedback", "track_id": 1, "value": 3},
    {"type": "skip", "track_id": 1, "position": float("nan")},
    {"type": "skip", "track_id": 1, "position": -1},
    {"type": "transition_end", "track_id": 1, "next_track_id": 2, "technique": "scratch"},
    {"type": "transition_end", "track_id": 1, "next_track_id": 2, "bars": 0},
    {"type": "skip", "track_id": 1, "plan_id": "x" * 100},
    {"type": "nudge", "value": {"a": 1}},
    {"type": "skip", "track_id": 0}, {"type": "skip", "track_id": 10 ** 20},
    {"type": "transition_start", "track_id": 1, "next_track_id": 2 ** 31},
])
def test_validate_rejects_junk(raw):
    event, error = validate_event(raw, now=NOW)
    assert event is None and error


def test_validate_caps_text_and_fixes_a_broken_clock():
    event, _ = validate_event({"type": "nudge", "value": "x" * 1000, "at": NOW + 10 * 86400}, now=NOW)
    assert len(event["value"]) == learning.MAX_TEXT
    assert event["at"] == NOW


# ── maths ────────────────────────────────────────────────────────────────
def test_one_skip_does_not_ban_a_track_but_many_do():
    assert shrink(-1.0, 1.0, 3.0) == pytest.approx(-0.25)
    assert shrink(-20.0, 20.0, 3.0) < -0.85
    assert shrink(0.0, 0.0, 3.0) == 0.0


def test_context_keys_go_from_coarse_to_fine():
    keys = context_keys("blend", {"bpm_gap_pct": 1.5, "key_ok": True, "energy_step": 0.2, "phase": "Warm-up"})
    assert keys == ["blend", "blend|gap:0-2", "blend|gap:0-2|key:ok", "blend|gap:0-2|key:ok|step:up",
                    "blend|gap:0-2|key:ok|step:up|phase:warm-up"]
    assert context_keys("cut")[-1] == "cut|gap:?|key:?|step:?|phase:?"
    assert context_keys("cut", {"bpm_gap_pct": -9, "key_ok": False, "energy_step": "down"})[3] == \
        "cut|gap:8+|key:clash|step:down"


def test_tempo_gap_allows_half_and_double_time():
    assert learning.tempo_gap(87.0, 174.0) == 0.0
    assert learning.tempo_gap(174.0, 87.0) == 0.0
    assert learning.tempo_gap(124.0, 128.0) == pytest.approx(3.226, abs=0.001)
    assert learning.tempo_gap(None, 128.0) == 100.0


def test_words_drop_short_and_filler_words():
    assert words("BBQ with friends, chill start") == ["bbq", "friends"]


# ── self-check ───────────────────────────────────────────────────────────
def test_self_check_likes_a_clean_mix():
    a, b = _analysis(), _analysis(bpm=125.0, camelot="9A", gain=-6.5)
    result = check_transition(a, b, "blend", 16)
    assert result["score"] > 0.7
    assert result["parts"]["key"] == 1.0 and result["parts"]["overlap"] == 1.0
    assert result["notes"] == []


def test_self_check_flags_a_clashing_mix():
    a = _analysis(quiet_ends=False)
    b = _analysis(bpm=136.0, camelot="11B", gain=2.0, quiet_ends=False)
    result = check_transition(a, b, "blend", 16, mix_out=a["downbeats"][100] + 0.9)
    assert result["score"] < -0.5
    assert result["parts"]["overlap"] == -1.0 and result["parts"]["grid"] < 0
    assert any("key clash" in n for n in result["notes"])
    assert any("tempo gap" in n for n in result["notes"])
    assert any("loudness jump" in n for n in result["notes"])


def test_self_check_cut_ignores_the_overlap_and_minds_key_less():
    a = _analysis(quiet_ends=False)
    b = _analysis(camelot="11B", quiet_ends=False)
    cut = check_transition(a, b, "cut", 1)
    blend = check_transition(a, b, "blend", 16)
    assert "overlap" not in cut["parts"]
    assert cut["score"] > blend["score"]


def test_self_check_treats_double_time_as_no_gap():
    assert check_transition(_analysis(bpm=87.0), _analysis(bpm=174.0), "cut", 1)["parts"]["tempo"] == 1.0
    near = check_transition(_analysis(bpm=124.0), _analysis(bpm=128.0), "cut", 1)
    assert near["parts"]["tempo"] == pytest.approx(1 - 2 * (3.226 - 1) / 7, abs=0.001)


def test_self_check_without_anything_known_is_none():
    assert check_transition({}, {}) is None


def test_loop_techniques_are_valid_events_and_judged_as_their_base_mix():
    for name in ("loop_blend", "loop_bass"):
        event, error = validate_event({"type": "transition_start", "track_id": 1, "next_track_id": 2,
                                       "technique": name, "bars": 16}, now=NOW)
        assert error is None and event["technique"] == name
    _, error = validate_event({"type": "transition_start", "track_id": 1, "next_track_id": 2,
                               "technique": "loop_echo"}, now=NOW)
    assert error and "loop_blend" in error
    a = _analysis(quiet_ends=False)
    b = _analysis(camelot="9A", quiet_ends=False)
    assert check_transition(a, b, "loop_blend", 16) == check_transition(a, b, "blend", 16)
    assert check_transition(a, b, "loop_bass", 16) == check_transition(a, b, "bass_swap", 16)
    assert check_transition(a, b, "loop_bass", 16)["score"] > check_transition(a, b, "loop_blend", 16)["score"]


def test_a_liked_loop_mix_scores_its_own_technique(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(plan_id="p-1", type="transition_start", track_id=1, next_track_id=2,
                            technique="loop_bass", bars=16, at=NOW - 300),
                        _ev(plan_id="p-1", type="transition_end", track_id=1, next_track_id=2, at=NOW - 270),
                        _ev(plan_id="p-1", type="feedback", track_id=1, next_track_id=2, value="good",
                            technique="loop_bass", at=NOW - 260)])
    assert learner.technique_score("loop_bass") > 0
    assert learner.technique_score("loop_blend") == 0.0


# ── learner ──────────────────────────────────────────────────────────────
def _setup(tmp_path):
    path = str(tmp_path / "dj" / "dj.db")
    store = Store(path)
    for track_id, kw in ((1, {}), (2, {"bpm": 125.0, "camelot": "9A"}), (3, {"camelot": "2B", "gain": 3.0}),
                         (4, {}), (5, {})):
        _save(store, track_id, _analysis(**kw))
    plan = {"event": {"title": "BBQ with friends", "phases": [{"name": "warm-up", "minutes": 30},
                                                              {"name": "peak", "minutes": 30}]},
            "tracks": [
                {"track_id": 1, "title": "One", "artist": "A", "playlist": "Disco", "energy": 0.3, "set_time": 0,
                 "transition": {"technique": "blend", "bars": 16, "key_ok": True, "explore": False}},
                {"track_id": 2, "title": "Two", "artist": "B", "playlist": "Disco", "energy": 0.35, "set_time": 280,
                 "transition": {"technique": "blend", "bars": 16, "key_ok": False, "explore": True}},
                {"track_id": 3, "title": "Three", "artist": "C", "playlist": "Gabber", "energy": 0.9,
                 "set_time": 560, "transition": None}]}
    _plan_table(path, "p-1", plan, "BBQ with friends")
    return path, Learner(path)


def _set_events(at=NOW - 3600):
    """A set: 1 plays and mixes into 2 (said good), 2 mixes into 3, 3 gets skipped early,
    4 is replayed."""
    e = []

    def add(**kw):
        e.append(_ev(plan_id="p-1", at=at + len(e), **kw))
    add(type="track_start", track_id=1)
    add(type="transition_start", track_id=1, next_track_id=2, technique="blend", bars=16, position=263.2)
    add(type="transition_end", track_id=1, next_track_id=2)
    add(type="feedback", track_id=1, next_track_id=2, value="good")
    add(type="track_end", track_id=1)
    add(type="transition_start", track_id=2, next_track_id=3, technique="blend", bars=16)
    add(type="transition_end", track_id=2, next_track_id=3)
    add(type="skip", track_id=3, position=20.0)
    add(type="replay", track_id=4)
    return e


def test_a_set_turns_into_scores(tmp_path):
    path, learner = _setup(tmp_path)
    learner.add_events(_set_events())
    assert learner.pair_score(1, 2) > 0.4             # clean mix, played out, said good
    assert learner.pair_score(2, 3) < learner.pair_score(1, 2)
    assert learner.track_score(3) < 0                 # skipped 20 s in
    assert learner.track_score(4) > 0                 # replayed
    assert learner.track_score(99) == 0.0 and learner.pair_score(5, 4) == 0.0
    ctx = {"bpm_gap_pct": 0.8, "key_ok": True, "energy_step": 0.05, "phase": "warm-up"}
    assert learner.technique_score("blend", ctx) > 0
    assert learner.technique_score("echo_out", ctx) == 0.0
    learner.rebuild()                                 # the nightly run stores the self-checks
    with sqlite3.connect(path) as c:
        checks = c.execute("SELECT track_id, next_track_id, score FROM dj_checks ORDER BY track_id").fetchall()
    assert [(a, b) for a, b, _ in checks] == [(1, 2), (2, 3)]
    assert checks[0][2] > checks[1][2]                # 2 -> 3 has a key clash and a loudness jump


def test_rebuild_is_idempotent(tmp_path):
    path, learner = _setup(tmp_path)
    learner.add_events(_set_events())

    def table():
        with sqlite3.connect(path) as c:
            return c.execute("SELECT kind, key, round(total, 9), round(weight, 9), count FROM dj_scores "
                             "ORDER BY kind, key").fetchall()
    learner.rebuild(now=NOW)
    first = table()
    learner.rebuild(now=NOW)
    learner.rebuild(now=NOW, recheck=True)
    assert table() == first and first


def test_scores_follow_new_events_without_a_nightly_run(tmp_path):
    _, learner = _setup(tmp_path)
    assert learner.track_score(5) == 0.0
    learner.add_events([_ev(type="skip", track_id=5, position=5.0)])
    assert learner.track_score(5) == pytest.approx(-0.25, abs=0.01)
    fresh = Learner(learner.path)
    assert fresh.track_score(5) == learner.track_score(5)


def test_requests_never_rebuild(tmp_path, monkeypatch):
    path, learner = _setup(tmp_path)
    learner.add_events(_set_events())
    learner.rebuild(now=NOW)
    stored = Learner(path).pair_score(1, 2)
    monkeypatch.setattr(Learner, "rebuild", lambda *a, **kw: pytest.fail("a request rebuilt"))
    learner.add_events([_ev(type="skip", track_id=5, position=5.0)])
    fresh = Learner(path)
    assert fresh.track_score(5) == pytest.approx(-0.25, abs=0.01)     # counts before the night
    assert fresh.pair_score(1, 2) == stored
    assert fresh.summary(now=NOW)["events"]["total"] == 10
    assert load_learner(path).track_score(5) == fresh.track_score(5)
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT value FROM dj_state WHERE key='built_upto'").fetchone()[0] == "9"
        assert c.execute("SELECT COUNT(*) FROM dj_scores WHERE kind='track' AND key='5'").fetchone()[0] == 0


def test_live_events_are_bounded(tmp_path, monkeypatch):
    _, learner = _setup(tmp_path)
    monkeypatch.setattr(learning, "MAX_LIVE_EVENTS", 2)
    learner.add_events([_ev(type="replay", track_id=4, at=NOW - 30),
                        _ev(type="skip", track_id=5, position=5.0, at=NOW - 20),
                        _ev(type="replay", track_id=1, at=NOW - 10)])
    fresh = Learner(learner.path)
    assert fresh.track_score(4) == 0.0                # the oldest waits for the nightly run
    assert fresh.track_score(5) < 0 < fresh.track_score(1)
    learner.rebuild(now=NOW)
    assert Learner(learner.path).track_score(4) > 0


def test_context_gap_allows_half_and_double_time(tmp_path):
    path, learner = _setup(tmp_path)
    store = Store(path)
    for track_id, bpm in ((6, 87.0), (7, 174.0), (8, 124.0), (9, 128.0)):
        _save(store, track_id, _analysis(bpm=bpm))
    learner.add_events([_ev(type="transition_end", track_id=6, next_track_id=7, at=NOW - 20),
                        _ev(type="transition_end", track_id=8, next_track_id=9, at=NOW - 10)])
    learner.rebuild(now=NOW)
    with sqlite3.connect(path) as c:
        keys = {r[0] for r in c.execute("SELECT key FROM dj_scores WHERE kind='technique'")}
    assert "blend|gap:0-2" in keys and "blend|gap:2-5" in keys
    assert "blend|gap:8+" not in keys


def test_old_evidence_fades(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(type="replay", track_id=4, at=NOW - 3600),
                        _ev(type="replay", track_id=5, at=NOW - 365 * 86400)])
    learner.rebuild(now=NOW)
    assert learner.track_score(4) > learner.track_score(5) > 0


def test_said_bad_outweighs_doing_nothing(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(type="transition_end", track_id=4, next_track_id=5, at=NOW - 10),
                        _ev(type="feedback", track_id=4, next_track_id=5, value="bad", at=NOW - 5)])
    assert learner.pair_score(4, 5) < -0.3


def test_volume_down_during_a_mix_counts_against_the_pair(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(type="volume", track_id=4, value=0.8, at=NOW - 30),
                        _ev(type="transition_start", track_id=4, next_track_id=5, at=NOW - 20),
                        _ev(type="volume", track_id=4, value=0.5, at=NOW - 15)])
    learner.rebuild(now=NOW)
    with sqlite3.connect(learner.path) as c:
        why = json.loads(c.execute("SELECT why FROM dj_scores WHERE kind='pair' AND key='4>5'").fetchone()[0])
    assert why["volume down during the mix"] == 1


def test_nudge_and_replan_lean_on_the_playing_track_once(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(type="track_start", track_id=5, at=NOW - 30),
                        _ev(type="nudge", value="more energy", at=NOW - 20),
                        _ev(type="replan", at=NOW - 18)])
    learner.rebuild(now=NOW)
    with sqlite3.connect(learner.path) as c:
        why = json.loads(c.execute("SELECT why FROM dj_scores WHERE kind='track' AND key='5'").fetchone()[0])
    assert why == {"nudged while it played": 1}       # the replan came from the nudge


def test_explored_transition_that_works_gets_promoted(tmp_path):
    _, learner = _setup(tmp_path)
    # 2 -> 3 was planned with explore=True; 4 -> 5 is the same story without a plan
    learner.add_events([_ev(plan_id="p-1", type="transition_end", track_id=2, next_track_id=3),
                        _ev(plan_id="p-1", type="feedback", track_id=2, next_track_id=3, value="good"),
                        _ev(type="transition_end", track_id=4, next_track_id=5),
                        _ev(type="feedback", track_id=4, next_track_id=5, value="good")])
    assert learner.pair_score(2, 3) > learner.pair_score(4, 5) > 0
    learner.rebuild(now=NOW)                          # the panel shows the last build
    assert learner.summary(now=NOW)["promoted"][0]["from"] == 2


def test_event_preferences_by_word(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events(_set_events())
    prefs = learner.event_preferences("Summer BBQ")
    assert prefs["observations"] > 0
    assert prefs["playlists"]["Gabber"] < 0 < prefs["playlists"]["Disco"]
    assert prefs["energy"]["high"] < 0
    assert learner.event_preferences("wedding") == {"playlists": {}, "energy": {}, "observations": 0}



def _house_evening(tmp_path, text, name="dj"):
    """An evening described by `text`: five tracks of the playlist House, no analyses."""
    path = str(tmp_path / name / "dj.db")
    learner = Learner(path)
    _plan_table(path, "p-h", {"event": {"title": text},
                              "tracks": [{"track_id": i, "playlist": "House", "energy": 0.6} for i in range(1, 6)]},
                text)
    return learner


@pytest.mark.parametrize("text", ["house", "house garage", "house garage disco funk soul"])
def test_three_skips_of_one_song_barely_move_its_playlist(tmp_path, text):
    learner = _house_evening(tmp_path, text)
    learner.add_events([_ev(plan_id="p-h", type="skip", track_id=1, position=5.0, at=NOW - 100 + i) for i in range(3)])
    prefs = learner.event_preferences(text)
    # the same small effect however many words the evenings share (was -0.43, -0.60, -0.79)
    assert prefs["playlists"]["House"] == pytest.approx(-0.2, abs=0.01)
    assert prefs["energy"]["mid"] == pytest.approx(-0.2, abs=0.01)
    assert learner.track_score(1) == pytest.approx(-0.5, abs=0.01)    # the song itself does go down
    assert prefs["observations"] == 3


def test_skips_spread_over_a_playlist_lower_it_clearly(tmp_path):
    learner = _house_evening(tmp_path, "house garage")
    learner.add_events([_ev(plan_id="p-h", type="skip", track_id=i, position=5.0) for i in range(1, 5)])
    spread = learner.event_preferences("house garage")["playlists"]["House"]
    assert spread < -0.4
    one = _house_evening(tmp_path, "house garage", name="one")
    one.add_events([_ev(plan_id="p-h", type="skip", track_id=1, position=5.0, at=NOW - 100 + i) for i in range(4)])
    assert spread < 2 * one.event_preferences("house garage")["playlists"]["House"]


def test_error_events_never_reach_the_event_preferences(tmp_path):
    learner = _house_evening(tmp_path, "house")
    learner.add_events([_ev(plan_id="p-h", type="error", track_id=i, value="stream failed") for i in range(1, 5)])
    assert learner.event_preferences("house") == {"playlists": {}, "energy": {}, "observations": 0}
    learner.rebuild(now=NOW)
    assert Learner(learner.path).event_preferences("house") == {"playlists": {}, "energy": {}, "observations": 0}


def test_one_bad_mix_counts_once_across_the_context_levels(tmp_path):
    """Every event lands on all five context levels; it must not be counted five times."""
    _, learner = _setup(tmp_path)
    learner.add_events([_ev(type="feedback", track_id=4, next_track_id=5, value="bad")])
    alone = -learning.W_SAID / (learning.W_SAID + learning.PRIOR_TECHNIQUE)
    assert learner.technique_score("blend") == pytest.approx(alone, abs=0.001)      # was -0.905
    assert learner.technique_score("blend", {"bpm_gap_pct": 0.0, "key_ok": True}) == pytest.approx(alone, abs=0.001)


def test_technique_evidence_from_other_contexts_still_backs_off(tmp_path):
    path, learner = _setup(tmp_path)
    store = Store(path)
    for track_id, bpm in ((6, 124.0), (7, 124.5), (8, 124.0), (9, 140.0)):
        _save(store, track_id, _analysis(bpm=bpm))
    learner.add_events([_ev(type="feedback", track_id=8, next_track_id=9, value="bad", at=NOW - 100 + i)
                        for i in range(3)] +
                       [_ev(type="feedback", track_id=6, next_track_id=7, value="good", at=NOW - 50 + i)
                        for i in range(3)])
    near = {"bpm_gap_pct": 0.4, "key_ok": True, "energy_step": None, "phase": None}
    far = {"bpm_gap_pct": 12.9, "key_ok": True, "energy_step": None, "phase": None}
    alone = learning.W_SAID * 3 / (learning.W_SAID * 3 + learning.PRIOR_TECHNIQUE)
    # each context learns its own sign, pulled toward what blends did elsewhere
    assert -alone < learner.technique_score("blend", far) < -0.2
    assert 0.2 < learner.technique_score("blend", near) < alone
    assert learner.technique_score("blend", {"bpm_gap_pct": 6.0}) == pytest.approx(0.0, abs=0.001)   # even overall


def test_the_learner_and_its_fallback_explore_a_small_share(tmp_path):
    from dj import planner
    assert learning.NeutralLearner is planner.NeutralLearner and learning.tempo_gap is planner.tempo_gap
    for learner in (load_learner(str(tmp_path / "missing.db")), Learner(str(tmp_path / "dj.db"))):
        rng = random.Random(1)
        picks = [learner.should_explore(rng) for _ in range(5000)]
        assert 0.07 < sum(picks) / len(picks) < 0.13
    assert not any(planner.NeutralLearner().should_explore(random.Random(2)) for _ in range(100))


def test_load_learner_is_neutral_without_data(tmp_path):
    assert isinstance(load_learner(str(tmp_path / "missing.db")), NeutralLearner)
    assert load_learner(str(tmp_path / "missing.db")).pair_score(1, 2) == 0.0
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"not a database at all" * 100)
    learner = load_learner(str(broken))
    assert learner.technique_score("blend", {}) == 0.0
    path, _ = _setup(tmp_path)
    assert load_learner(path).track_score(1) == 0.0


def test_summary_and_what_changed(tmp_path):
    _, learner = _setup(tmp_path)
    empty = learner.summary(now=NOW)
    assert empty["events"]["total"] == 0 and "Nothing learned yet" in empty["sentences"][0]
    learner.rebuild(now=NOW, snapshot=True)
    learner.add_events(_set_events(at=NOW - 3600))
    result = learner.rebuild(now=NOW, snapshot=True)
    assert any("went up" in line and "\"A - One\" into \"B - Two\"" in line for line in result["changes"])
    summary = learner.summary(now=NOW)
    assert summary["sets_this_week"] == 1
    assert summary["top_pairs"][0]["from"] == 1 and summary["top_pairs"][0]["from_name"] == "A - One"
    assert summary["self_check"]["checked"] == 2
    assert summary["changes"] == result["changes"]
    assert any("works" in s for s in summary["sentences"])
    again = learner.rebuild(now=NOW, snapshot=True)
    assert again["changes"] == []                     # nothing new, nothing changed


def test_error_events_are_stored_but_never_scored(tmp_path):
    _, learner = _setup(tmp_path)
    ids = learner.add_events([_ev(type="error", track_id=5, plan_id="p-1", value="stream failed"),
                              _ev(type="error", track_id=5, plan_id="p-1", value="stream failed")])
    assert len(ids) == 2
    assert learner.track_score(5) == 0.0
    learner.rebuild(now=NOW)
    assert Learner(learner.path).track_score(5) == 0.0
    assert learner.summary(now=NOW)["events"]["by_type_this_week"]["error"] == 2


def test_a_rescued_mix_gives_no_evidence(tmp_path):
    """The engine lost the beat match and finished as an echo out: the grid failed, not the listener's taste.
    A rescued mix scores exactly like a mix that started and never got its "played out" credit."""
    def start(a, b, at):
        return _ev(plan_id="p-1", at=at, type="transition_start", track_id=a, next_track_id=b, technique="blend", bars=16)
    _, rescued = _setup(tmp_path / "rescued")
    rescued.add_events([start(2, 3, NOW - 200),
                        _ev(plan_id="p-1", at=NOW - 199, type="error", track_id=2, next_track_id=3, value="mix rescued",
                            technique="blend", bars=16),
                        _ev(plan_id="p-1", at=NOW - 198, type="transition_end", track_id=2, next_track_id=3)])
    _, started = _setup(tmp_path / "started")
    started.add_events([start(2, 3, NOW - 200)])
    _, played = _setup(tmp_path / "played")
    played.add_events([start(2, 3, NOW - 200),
                       _ev(plan_id="p-1", at=NOW - 198, type="transition_end", track_id=2, next_track_id=3)])
    assert rescued.pair_score(2, 3) == started.pair_score(2, 3) < played.pair_score(2, 3)
    rescued.rebuild(now=NOW)
    assert Learner(rescued.path).pair_score(2, 3) == started.pair_score(2, 3)


def test_old_plans_that_never_played_are_pruned(tmp_path):
    path, learner = _setup(tmp_path)              # plan p-1 has events below
    learner.add_events(_set_events())
    _plan_table(path, "p-old-unplayed", {"tracks": []})
    _plan_table(path, "p-new-unplayed", {"tracks": []})
    with sqlite3.connect(path) as c:
        c.execute("UPDATE dj_plans SET created_at=? WHERE plan_id IN ('p-1', 'p-old-unplayed')", (NOW - 40 * 86400,))
    assert learner.prune_plans(now=NOW) == 1
    with sqlite3.connect(path) as c:
        left = {r[0] for r in c.execute("SELECT plan_id FROM dj_plans")}
    assert left == {"p-1", "p-new-unplayed"}      # played or recent: kept
    assert Learner(str(tmp_path / "other" / "dj.db")).prune_plans(now=NOW) == 0     # no dj_plans table yet


def test_summary_reads_only_the_plans_it_names(tmp_path, monkeypatch):
    path, learner = _setup(tmp_path)
    learner.add_events(_set_events(at=NOW - 3600))
    learner.rebuild(now=NOW, snapshot=True)
    for i in range(30):
        _plan_table(path, f"p-other-{i}", {"tracks": [{"track_id": 900 + i, "artist": "X", "title": str(i)}]})
    seen = []
    real = learning._read_plans
    monkeypatch.setattr(learning, "_read_plans", lambda c, plan_ids=None: seen.append(plan_ids) or real(c, plan_ids))
    summary = learner.summary(now=NOW)
    assert summary["top_pairs"][0]["from_name"] == "A - One"
    assert seen and all(ids is not None and set(ids) <= {"p-1"} for ids in seen)


# ── nightly ──────────────────────────────────────────────────────────────
def test_dj_learn_command(tmp_path, capsys):
    import dj_learn
    path, learner = _setup(tmp_path)
    learner.add_events(_set_events(at=time.time() - 3600))
    assert dj_learn.main(["--data-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "9 events" in out and "2 mixes self-checked" in out
    assert dj_learn.main(["--data-dir", str(tmp_path), "--summary"]) == 0


def _scheduler(monkeypatch, mode=None):
    if mode is None:
        monkeypatch.delenv("DJ_LEARN_NIGHTLY", raising=False)
    else:
        monkeypatch.setenv("DJ_LEARN_NIGHTLY", mode)
    import scheduler
    return importlib.reload(scheduler)


def test_nightly_dj_learning_off_by_default(monkeypatch):
    assert _scheduler(monkeypatch).dj_learn_argv() is None
    assert _scheduler(monkeypatch, "later").dj_learn_argv() is None
    assert _scheduler(monkeypatch, "On").dj_learn_argv() == [sys.executable, "/app/scripts/dj_learn.py"]


# ── API ──────────────────────────────────────────────────────────────────
def test_events_api_stores_and_rejects(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))

    one = client.post("/api/dj/events", json={"type": "skip", "track_id": 3, "position": 10.0, "plan_id": "p-1"})
    assert one.status_code == 200 and one.get_json()["stored"] == 1
    many = client.post("/api/dj/events", json=[{"type": "track_start", "track_id": 4},
                                               {"type": "replay", "track_id": 4}])
    assert many.get_json()["stored"] == 2
    assert client.post("/api/dj/events", json={"type": "dance"}).status_code == 400
    assert client.post("/api/dj/events", json=[{"type": "replay", "track_id": 4}, {"type": "skip"}]).status_code == 400
    assert client.post("/api/dj/events", data="not json", content_type="application/json").status_code == 400
    assert client.post("/api/dj/events", json=[]).status_code == 400
    assert client.post("/api/dj/events", json=[{"type": "replan"}] * 201).status_code == 400

    with sqlite3.connect(str(tmp_path / "dj" / "dj.db")) as c:
        assert c.execute("SELECT COUNT(*) FROM dj_events").fetchone()[0] == 3

    learned = client.get("/api/dj/learned").get_json()
    assert learned["events"]["total"] == 3
    assert learned["sentences"]


def test_events_api_caps_ids_and_the_real_body_length(client, monkeypatch, tmp_path):
    import app as flask_module
    import dj_api
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    huge = {"type": "transition_start", "track_id": 10 ** 20, "next_track_id": 2}
    assert client.post("/api/dj/events", json=huge).status_code == 400
    assert client.post("/api/dj/events", json={**huge, "track_id": 1, "next_track_id": 10 ** 20}).status_code == 400

    big = json.dumps([{"type": "nudge", "value": "x" * 150}] * 500).encode()
    assert len(big) > dj_api.MAX_EVENTS_BODY
    assert client.post("/api/dj/events", data=big, content_type="application/json").status_code == 413
    chunked = {"HTTP_TRANSFER_ENCODING": "chunked", "wsgi.input_terminated": True}   # no Content-Length to trust
    res = client.post("/api/dj/events", input_stream=io.BytesIO(big), content_type="application/json",
                      environ_overrides=chunked)
    assert res.status_code == 413
    small = json.dumps({"type": "replay", "track_id": 4}).encode()
    res = client.post("/api/dj/events", input_stream=io.BytesIO(small), content_type="application/json",
                      environ_overrides=chunked)
    assert res.status_code == 200 and res.get_json()["stored"] == 1


# ── notes: what you wrote about a transition ─────────────────────────────
from dj.learning import parse_note   # noqa: E402


@pytest.mark.parametrize("text, sign, tags", [
    ("great mix, so smooth", 1, []),
    ("that was a train wreck", -1, []),
    ("muddy and messy", -1, []),
    ("not bad at all", 1, []),
    ("not good", -1, []),
    ("no clash, nice", 1, []),
    ("too long", -1, ["too_long"]),
    ("way too long but smooth", 0, ["too_long"]),
    ("not too long, perfect", 1, []),
    ("basses clashing", -1, ["bass_clash"]),
    ("the vocals clash", -1, ["vocal_clash"]),
    ("keys sound off", -1, ["key_clash"]),
    ("energy dropped", -1, ["energy_drop"]),
    ("what a great drop!", 1, ["great_drop"]),
    ("came in too early", -1, ["too_early"]),
    ("goed", 1, []), ("mooi gedaan", 1, []), ("slecht", -1, []), ("lelijk", -1, []),
    ("niet goed", -1, []), ("niet slecht", 1, []),
    ("te lang", -1, ["too_long"]), ("te kort", -1, ["too_short"]),
    ("te vroeg", -1, ["too_early"]), ("te laat", -1, ["too_late"]),
])
def test_parse_note_reads_words_negations_and_tags(text, sign, tags):
    verdict, found = parse_note(text)
    assert verdict is not None and (verdict > 0 if sign > 0 else verdict < 0 if sign < 0 else verdict == 0), verdict
    assert found == tags


def test_parse_note_without_an_opinion():
    assert parse_note("the second track was the remix") == (None, [])
    assert parse_note("") == (None, []) and parse_note(None) == (None, [])
    assert parse_note("no, it was great")[0] > 0          # a clause ends the negation


def test_note_events_are_validated():
    raw = {"type": "note", "track_id": 1, "next_track_id": 2, "technique": "loop_bass", "bars": 16,
           "position": 210.5, "value": "  " + "y" * 400}
    event, error = validate_event(raw, now=NOW)
    assert error is None and event["value"] == "y" * 300 and learning.MAX_TEXT == 300
    for bad in ({**raw, "next_track_id": None}, {**raw, "track_id": None}, {**raw, "value": "   "},
                {**raw, "value": 3}, {k: v for k, v in raw.items() if k != "value"}):
        assert validate_event(bad, now=NOW)[1]


def _note(text, at=NOW - 200, a=1, b=2, technique="blend"):
    return _ev(plan_id="p-1", type="note", track_id=a, next_track_id=b, technique=technique, bars=16,
               value=text, at=at)


def test_a_note_with_a_verdict_counts_like_feedback_and_one_without_only_stores(tmp_path):
    _, liked = _setup(tmp_path / "liked")
    liked.add_events([_note("really smooth, loved it")])
    _, said = _setup(tmp_path / "said")
    said.add_events([_ev(plan_id="p-1", type="feedback", track_id=1, next_track_id=2, value="good", at=NOW - 200)])
    assert 0 < liked.pair_score(1, 2) < said.pair_score(1, 2)          # weight 0.8 of a good press
    assert liked.technique_score("blend") > 0
    _, hated = _setup(tmp_path / "hated")
    hated.add_events([_note("niet goed, te lang")])
    assert hated.pair_score(1, 2) < 0
    _, plain = _setup(tmp_path / "plain")
    ids = plain.add_events([_note("the remix of the second one")])
    assert ids and plain.pair_score(1, 2) == 0.0 and plain.technique_score("blend") == 0.0
    assert plain.notes()[0]["text"] == "the remix of the second one"


def test_note_tags_reach_the_summary_from_three_of_a_kind(tmp_path):
    _, learner = _setup(tmp_path)
    learner.add_events([_note("too long", at=NOW - 300 + i, technique="bass_swap") for i in range(2)])
    assert not any("too long" in s for s in learner.summary(now=NOW)["sentences"])
    learner.add_events([_note("te lang!", at=NOW - 100, technique="bass_swap"),
                        _note("way too long", at=NOW - 90, technique="bass_swap")])
    summary = learner.summary(now=NOW)
    assert "You found 4 bass swaps too long." in summary["sentences"]
    assert summary["note_tags"][0] == {"technique": "bass_swap", "tag": "too_long", "count": 4,
                                       "sentence": "You found 4 bass swaps too long."}


def test_notes_api_lists_newest_first_with_titles(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib = tmp_path / "library.db"
    with sqlite3.connect(lib) as c:
        c.execute("CREATE TABLE tracks (id INTEGER PRIMARY KEY, title TEXT, artist TEXT)")
        c.executemany("INSERT INTO tracks VALUES (?, ?, ?)", [(1, "One", "A"), (2, "Two", "B")])
    monkeypatch.setitem(flask_module.app.config, "get_library", lambda: type("L", (), {"db_path": str(lib)})())
    assert client.get("/api/dj/notes").get_json() == {"notes": []}
    sent = [{"type": "note", "plan_id": "p-1", "track_id": 1, "next_track_id": 2, "technique": "loop_blend",
             "bars": 32, "position": 200.0, "value": "great loop"},
            {"type": "note", "plan_id": "p-1", "track_id": 2, "next_track_id": 9, "technique": "cut",
             "bars": 1, "value": "te vroeg"}]      # arrival order
    assert client.post("/api/dj/events", json=sent).status_code == 200
    notes = client.get("/api/dj/notes").get_json()["notes"]
    assert [n["text"] for n in notes] == ["te vroeg", "great loop"]
    first, second = notes
    assert first["tags"] == ["too_early"] and first["verdict"] < 0 and first["next_title"] is None
    assert second["title"] == "One" and second["artist"] == "A" and second["next_title"] == "Two"
    assert second["technique"] == "loop_blend" and second["bars"] == 32 and second["position"] == 200.0
    assert second["verdict"] > 0 and second["plan_id"] == "p-1"
    assert len(client.get("/api/dj/notes?limit=1").get_json()["notes"]) == 1
    assert client.get("/api/dj/notes?limit=x").status_code == 400
    assert client.post("/api/dj/notes").status_code == 405


def test_chop_is_a_valid_technique_without_an_overlap_part():
    from dj import learning
    assert "chop" in learning.TECHNIQUES
    a = {"bpm": 140, "camelot": "8A", "replay_gain": -8, "bar_energy": [1.0] * 64, "downbeats": [i * 1.7 for i in range(64)], "mix_out": 20.0}
    b = {"bpm": 140, "camelot": "3B", "replay_gain": -8, "bar_energy": [1.0] * 64, "downbeats": [i * 1.7 for i in range(64)], "mix_in": 0.0}
    r = learning.check_transition(a, b, technique="chop", bars=8)
    assert "overlap" not in r["parts"]


# ── evidence from outside the user's own sets (dj/sets.py) ──────────────
def _ext(kind, key, value=1.0, weight=0.5, **kw):
    return {"kind": kind, "key": key, "value": value, "weight": weight, "at": NOW - 100, **kw}


def test_external_evidence_is_validated_and_stores_nothing_on_error(tmp_path):
    learner = Learner(str(tmp_path / "dj.db"))
    for bad in (_ext("pair", "1-2"), _ext("track", "abc"), _ext("mood", "x"), _ext("pair", "1>2", value=2),
                _ext("pair", "1>2", weight=0), _ext("length", "a|b|c", value=200), "nope"):
        with pytest.raises(ValueError):
            learner.add_external_evidence("mix:x", [_ext("pair", "3>4"), bad], now=NOW)
    with pytest.raises(ValueError):
        learner.add_external_evidence("", [], now=NOW)
    assert learner.external_sources() == {}


def test_external_evidence_counts_less_than_the_user_and_replaces_per_source(tmp_path):
    path = str(tmp_path / "dj.db")
    learner = Learner(path)
    assert learner.add_external_evidence("mix:a", [_ext("pair", "1>2", weight=50)], now=NOW) == 1
    learner.rebuild(now=NOW)
    capped = learner.pair_score(1, 2)
    assert capped == pytest.approx(learning.W_EXTERNAL_MAX / (learning.W_EXTERNAL_MAX + learning.PRIOR_PAIR), abs=1e-3)
    learner.add_external_evidence("mix:a", [_ext("pair", "1>2", weight=50)], now=NOW)    # same mix again
    learner.rebuild(now=NOW)
    assert learner.pair_score(1, 2) == capped
    learner.add_events([_ev(type="feedback", track_id=1, next_track_id=2, value="bad")])
    learner.rebuild(now=NOW)
    assert learner.pair_score(1, 2) < 0                                                   # the user wins
    learner.add_external_evidence("mix:a", [], now=NOW)                                  # removes the source
    assert learner.external_sources() == {}


def test_external_evidence_changes_nothing_when_absent(tmp_path):
    a, b = Learner(str(tmp_path / "a.db")), Learner(str(tmp_path / "b.db"))
    events = [_ev(type="feedback", track_id=1, next_track_id=2, value="good"), _ev(type="skip", track_id=3)]
    a.add_events(events)
    b.add_events(events)
    b.add_external_evidence("mix:empty", [], now=NOW)
    a.rebuild(now=NOW)
    b.rebuild(now=NOW)
    assert (a.pair_score(1, 2), a.track_score(3)) == (b.pair_score(1, 2), b.track_score(3))


def test_external_evidence_counts_from_the_next_rebuild(tmp_path):
    path = str(tmp_path / "dj.db")
    learner = Learner(path)
    learner.rebuild(now=NOW)
    learner.add_external_evidence("mix:b", [_ext("pair", "5>6")], now=NOW)
    assert Learner(path).pair_score(5, 6) == 0.0        # reading never rebuilds
    learner.rebuild(now=NOW)
    assert Learner(path).pair_score(5, 6) > 0


def test_transition_lengths_back_off(tmp_path):
    learner = Learner(str(tmp_path / "dj.db"))
    assert NeutralLearner().transition_lengths("House", 124)["count"] == 0
    assert learner.transition_lengths()["level"] is None
    items = [_ext("length", "House|120-130|blend", value=v, weight=1.0) for v in (16, 32, 30)]
    items += [_ext("length", "House|120-130|bass_swap", value=8, weight=1.0),
              _ext("length", "Techno|130-140|cut", value=0, weight=1.0)]
    learner.add_external_evidence("mix:c", items, now=NOW)
    exact = learner.transition_lengths("House", 125)
    assert exact["level"] == "playlist+bpm" and exact["count"] == 4 and exact["median_bars"] == 16
    assert exact["bars"] == {"8": 0.25, "16": 0.25, "32": 0.5}
    assert exact["techniques"] == {"bass_swap": 0.25, "blend": 0.75}
    assert learner.transition_lengths("Techno", 135)["level"] == "all"                   # only 1 techno row
    assert learner.transition_lengths(bpm=125)["level"] == "bpm"
    assert learning.bpm_band(124) == "120-130" and learning.bpm_band(None) == "?"
    assert learning.bar_bucket(0.4) == 0 and learning.bar_bucket(5.8) == 8


def test_sound_health_events_are_stored_never_scored(tmp_path):
    """starve / gap (the view's sound watch): valid events with a text value, and a set that
    has them scores exactly as one without them."""
    path, plain = _setup(tmp_path / "a")
    plain.add_events(_set_events())
    _, noisy = _setup(tmp_path / "b")
    events = _set_events()
    events.insert(2, _ev(plan_id="p-1", at=NOW - 3590, type="starve", track_id=1, next_track_id=2, position=265.0,
                         value="420 ms (3x), decks A+B, next track loading"))
    events.insert(4, _ev(plan_id="p-1", at=NOW - 3580, type="gap", track_id=1, position=270.0, value="650 ms, decks A"))
    noisy.add_events(events)
    for a, b in ((1, 2), (2, 3)):
        assert noisy.pair_score(a, b) == plain.pair_score(a, b)
    for t in (1, 2, 3, 4):
        assert noisy.track_score(t) == plain.track_score(t)
    assert validate_event({"type": "starve", "value": "1 ms"})[1]          # needs the track that played
