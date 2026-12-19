"""Resident DJ set planner: reading the event (LLM and keywords), ordering, transitions, the API."""
import json
import random
import sqlite3

import pytest

from dj import planner
from dj.store import Store

PLAYLISTS = {
    "House": (122, 128), "Techno": (134, 145), "Hiphop_RnB_Rap": (84, 96),
    "Gabber": (175, 190), "Disco_funky_jazzy_groove_house": (114, 121),
}
KEYS = ["8A", "9A", "8B", "7A", "10A", "3B", "11A", "5A"]


def _make_library(tmp_path, per_playlist=30, analysed=True):
    """library.db with folder playlists, and dj.db with an analysis per track."""
    rng = random.Random(4)
    lib = tmp_path / "library.db"
    conn = sqlite3.connect(lib)
    conn.executescript("""
        CREATE TABLE tracks (id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, title TEXT, artist TEXT,
                             duration INTEGER, size INTEGER, mtime REAL);
        CREATE TABLE playlists (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, folder TEXT);
        CREATE TABLE playlist_tracks (playlist_id INTEGER, track_id INTEGER, position INTEGER);
    """)
    store = Store(str(tmp_path / "dj" / "dj.db"))
    tid = 0
    for pid, (name, (lo, hi)) in enumerate(PLAYLISTS.items(), 1):
        conn.execute("INSERT INTO playlists VALUES (?, ?, 'folder', ?)", (pid, name, name))
        for i in range(per_playlist):
            tid += 1
            artist = f"{name[:3]} artist {i % 12}"
            conn.execute("INSERT INTO tracks VALUES (?, '/r', ?, ?, ?, 300, 10, 1.0)",
                         (tid, f"{name}/{i}.mp3", f"{name} song {i}", artist))
            conn.execute("INSERT INTO playlist_tracks VALUES (?, ?, ?)", (pid, tid, i))
            if not analysed:
                continue
            bpm = rng.uniform(lo, hi)
            loud = {"Hiphop_RnB_Rap": -14, "Disco_funky_jazzy_groove_house": -12, "House": -10,
                    "Techno": -8, "Gabber": -6}[name] + rng.uniform(-3, 3)
            store.save({"id": tid, "root": "/r", "relpath": f"{name}/{i}.mp3", "size": 10, "mtime": 1.0}, {
                "version": 1, "duration": 300.0, "bpm": round(bpm, 2), "camelot": rng.choice(KEYS),
                "key": "A", "scale": "minor", "energy": round(loud, 2),
                "danceability": rng.uniform(0.8, 1.8) + (0.4 if name in ("Techno", "Gabber") else 0),
                "replay_gain": -6.0, "mix_in": 0.5, "mix_out": 260.0, "intro_end": 31.0,
                "outro_start": 260.0, "bar_seconds": round(240.0 / bpm, 3), "downbeat_confidence": 0.9,
                "beats": [], "downbeats": []})
    conn.commit()
    conn.close()
    return str(lib), store.path


# ── reading the event ────────────────────────────────────────────────────
def test_match_playlists_knows_synonyms():
    names = list(PLAYLISTS)
    assert planner.match_playlists("some hip-hop", names) == ["Hiphop_RnB_Rap"]
    assert planner.match_playlists("disco and funk", names) == ["Disco_funky_jazzy_groove_house"]
    assert "House" in planner.match_playlists("house", names)
    assert planner.match_playlists("polka", names) == []
    lofi = names + ["lo-fi hip-hop downtempo and chillout Ish", "Future_deep_and_other_house"]
    assert planner.match_playlists("chill start and then build up to a peak", lofi) == []   # mood, not genre
    assert planner.match_playlists("some lofi", lofi) == ["lo-fi hip-hop downtempo and chillout Ish"]


def test_normalize_event_clamps_scales_and_drops_unknown_playlists():
    raw = {"title": "x", "phases": [
        {"name": "a", "minutes": 10, "energy": 7, "bpm": [200, 90], "genres": ["House", "Polka"]},
        {"name": "b", "minutes": 30, "energy": "loud", "genres": ["techno"], "vocals": "loads"},
        "junk"], "avoid": ["gabber", 3]}
    event = planner.normalize_event(raw, list(PLAYLISTS), minutes=80)
    a, b = event["phases"]
    assert event["minutes"] == 80 and a["minutes"] + b["minutes"] == pytest.approx(80, abs=0.2)
    assert a["energy"] == 1.0 and a["bpm"] == [90, 200] and a["genres"] == ["House"]
    assert b["energy"] == 0.5 and b["genres"] == ["Techno"] and b["vocals"] == "any"
    assert event["avoid"] == ["Gabber"]
    with pytest.raises(ValueError):
        planner.normalize_event({"phases": []}, list(PLAYLISTS))


def test_keyword_event_reads_length_mood_end_and_avoid():
    event = planner.keyword_event("BBQ with friends, chill, 2 hours, no gabber, end on hip-hop", list(PLAYLISTS))
    assert event["minutes"] == 120 and event["source"] == "keywords"
    assert event["phases"][-1]["genres"] == ["Hiphop_RnB_Rap"]
    assert event["avoid"] == ["Gabber"]
    party = planner.keyword_event("techno party", list(PLAYLISTS))
    assert max(p["energy"] for p in party["phases"]) > max(p["energy"] for p in event["phases"])
    assert party["phases"][0]["genres"] == ["Techno"]


def test_parse_event_uses_the_llm_and_falls_back_on_nonsense():
    reply = json.dumps({"title": "Garden", "minutes": 90, "phases": [
        {"name": "warm", "minutes": 30, "energy": 0.3, "bpm": [100, 120], "genres": ["Disco_funky_jazzy_groove_house"]},
        {"name": "peak", "minutes": 60, "energy": 0.8, "bpm": [120, 130], "genres": ["House"]}]})
    seen = {}

    def ask(prompt, url, model, key):
        seen["prompt"] = prompt
        return "Sure! " + reply
    event = planner.parse_event("garden party", list(PLAYLISTS), llm=("http://x", "m", None), ask=ask)
    assert event["source"] == "llm" and event["minutes"] == 90
    assert "Hiphop_RnB_Rap" in seen["prompt"]                 # the LLM is told the real playlist names
    broken = planner.parse_event("garden party", list(PLAYLISTS), llm=("http://x", "m", None),
                                 ask=lambda *a: "no idea")
    assert broken["source"] == "keywords"

    def boom(*a):
        raise OSError("down")
    assert planner.parse_event("x", list(PLAYLISTS), llm=("http://x", "m", None), ask=boom)["source"] == "keywords"


def test_a_failing_llm_logs_only_the_error_type(capsys):
    def leaky(*a):
        raise OSError("401 for Bearer sk-secret at http://gw/v1")
    planner.parse_event("x", list(PLAYLISTS), llm=("http://gw/v1", "m", "sk-secret"), ask=leaky)
    err = capsys.readouterr().err
    assert "OSError" in err
    assert "sk-secret" not in err and "Bearer" not in err and "http://gw" not in err


def test_genres_given_as_one_string_are_one_playlist():
    event = planner.normalize_event({"phases": [{"name": "a", "minutes": 30, "genres": "House"}],
                                     "avoid": "Techno"}, list(PLAYLISTS))
    assert event["phases"][0]["genres"] == ["House"]
    assert event["avoid"] == ["Techno"]


def test_llm_config_reads_the_key_from_a_file_only(monkeypatch, tmp_path):
    for k in ("DJ_LLM_BASE_URL", "DJ_LLM_MODEL", "DJ_LLM_KEY_FILE", "DJ_LLM_API_KEY", "VIBE_LLM_URL", "VIBE_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert planner.llm_config() is None
    monkeypatch.setenv("VIBE_LLM_URL", "http://gw/v1")          # the sorter's settings are not borrowed
    monkeypatch.setenv("VIBE_LLM_MODEL", "utility")
    assert planner.llm_config() is None
    monkeypatch.setenv("DJ_LLM_BASE_URL", "http://gw/v1")
    monkeypatch.setenv("DJ_LLM_MODEL", "utility")
    monkeypatch.setenv("DJ_LLM_API_KEY", "sk-from-env")          # ignored: keys come from a file
    assert planner.llm_config() == ("http://gw/v1", "utility", None)
    key = tmp_path / "key"
    key.write_text("sk-test\n")
    monkeypatch.setenv("DJ_LLM_KEY_FILE", str(key))
    assert planner.llm_config() == ("http://gw/v1", "utility", "sk-test")


def test_replan_keeps_the_event_and_nudges_change_it():
    event = planner.keyword_event("house night", list(PLAYLISTS))
    assert planner.parse_event("house night", list(PLAYLISTS), previous=event, llm=False) is event
    hotter = planner.parse_event("house night", list(PLAYLISTS), previous=event, nudge="more energy", llm=False)
    assert all(h["energy"] > e["energy"] or h["energy"] == 1.0 for h, e in zip(hotter["phases"], event["phases"]))
    techno = planner.apply_nudge(event, "more techno please", list(PLAYLISTS))
    assert all(p["genres"][0] == "Techno" for p in techno["phases"])
    no_house = planner.apply_nudge(event, "no more house", list(PLAYLISTS))
    assert "House" in no_house["avoid"]
    vocals = planner.apply_nudge(event, "no vocals for a bit", list(PLAYLISTS))
    assert vocals["phases"][0]["vocals"] == "less"


def test_nudge_words_match_whole_words_only():
    event = planner.keyword_event("house night", list(PLAYLISTS))
    supper = planner.apply_nudge(event, "keep it nice for supper", list(PLAYLISTS))      # "up" inside a word
    assert [p["energy"] for p in supper["phases"]] == [p["energy"] for p in event["phases"]]
    assert planner.apply_nudge(event, "turn it up", list(PLAYLISTS))["phases"][0]["energy"] > event["phases"][0]["energy"] \
        or event["phases"][0]["energy"] == 1.0
    casino = planner.apply_nudge(event, "casino house vibes", list(PLAYLISTS))            # "no house" inside "casino house"
    assert "House" not in casino["avoid"]


# ── mixing rules ─────────────────────────────────────────────────────────
def _t(track_id=1, bpm=124.0, camelot="8A", conf=0.9, **extra):
    base = {"track_id": track_id, "bpm": bpm, "camelot": camelot, "downbeat_confidence": conf,
            "bar_seconds": 240 / bpm, "duration": 400.0, "mix_in": 0.5, "mix_out": 300.0,
            "intro_end": 60.0, "energy01": 0.5, "playlist": "House", "artist": f"a{track_id}", "title": "t"}
    return {**base, **extra}


def test_tempo_gap_allows_half_and_double_time():
    assert planner.tempo_gap(174, 87) == pytest.approx(0)
    assert planner.tempo_gap(124, 128) == pytest.approx(3.23, abs=0.01)
    assert planner.tempo_gap(124, 0) == 100.0


def test_transition_rules():
    long = planner.choose_transition(_t(1), _t(2, bpm=125, camelot="9A", intro_end=80.0))
    assert long["technique"] in ("bass_swap", "blend") and long["bars"] >= 32 and long["key_ok"]
    short_intro = planner.choose_transition(_t(1), _t(2, bpm=125, camelot="9A", intro_end=60.0))
    assert short_intro["bars"] == 16                           # 31 bars of intro: the 16-bar phrase that fits
    assert long["tempo"] == 124.0
    far = planner.choose_transition(_t(1), _t(2, bpm=140))
    assert far["technique"] in ("echo_out", "cut")
    clash = planner.choose_transition(_t(1), _t(2, bpm=125, camelot="2B"))
    assert clash["technique"] == "filter" and not clash["key_ok"]
    shaky = planner.choose_transition(_t(1, conf=0.3), _t(2))
    assert shaky["technique"] in ("echo_out", "cut")
    cut = planner.choose_transition(_t(1), _t(2, bpm=90))
    if cut["technique"] == "cut":
        assert cut["tempo"] == 90.0 and cut["bars"] == 1


def test_transition_never_longer_than_the_room():
    tight = planner.choose_transition(_t(1, duration=320.0), _t(2, bpm=125, intro_end=8.0))
    assert tight["bars"] <= 16 and tight["bars"] in (1, 4, 8, 16)


class Fancy(planner.NeutralLearner):
    """A learner that loves filters and always wants to explore."""

    def technique_score(self, technique, context):
        return 1.0 if technique == "filter" else -1.0

    def should_explore(self, rng):
        return True


def test_learner_tips_the_choice_and_exploration_is_never_twice_in_a_row():
    picked = planner.choose_transition(_t(1), _t(2, bpm=125), Fancy(), explore_allowed=False)
    assert picked["technique"] == "filter"
    seq = [_t(i, bpm=124 + i * 0.2) for i in range(1, 9)]
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]},
                                seq, Fancy(), random.Random(1))
    flags = [t["transition"]["explore"] for t in tracks[:-1]]
    assert any(flags)
    assert not any(a and b for a, b in zip(flags, flags[1:]))
    assert tracks[-1]["transition"] is None


def test_neutral_learner_explores_only_when_told_to():
    rng = random.Random(3)
    assert not any(planner.NeutralLearner().should_explore(rng) for _ in range(200))
    share = sum(planner.NeutralLearner(explore_share=0.1).should_explore(rng) for _ in range(2000)) / 2000
    assert 0.06 < share < 0.14


class Prefers(planner.NeutralLearner):
    def __init__(self, prefs=None, lengths=None):
        super().__init__()
        self.prefs, self.lengths, self.asked = prefs, lengths, []

    def event_preferences(self, kind):
        self.asked.append(kind)
        return self.prefs

    def transition_lengths(self, genre=None, bpm=None, min_count=None):
        return self.lengths


def test_event_preferences_tip_the_fit_but_stay_bounded():
    phase = {"genres": [], "energy": 0.5, "bpm": [100, 140]}
    house, techno = _t(1, playlist="House"), _t(2, playlist="Techno")
    assert planner.fit_score(house, phase) == planner.fit_score(techno, phase)
    prefs = {"playlists": {"House": 0.9, "Techno": -0.9}, "energy": {"mid": 5.0}, "observations": 12}
    assert planner.fit_score(house, phase, prefs) > planner.fit_score(techno, phase, prefs)
    for t in (house, techno):
        assert abs(planner.fit_score(t, phase, prefs) - planner.fit_score(t, phase)) <= planner.PREF_WEIGHT + 1e-9
    assert planner.pref_score(house, {"playlists": {}, "energy": {}, "observations": 0}) == 0.0


def test_plan_asks_the_learner_for_this_descriptions_preferences(tmp_path):
    lib, store = _make_library(tmp_path)
    learner = Prefers({"playlists": {"Techno": 1.0}, "energy": {}, "observations": 20})
    result = planner.plan("party", lib, store, minutes=30, learner=learner, llm=False, seed=1)
    neutral = planner.plan("party", lib, store, minutes=30, llm=False, seed=1)
    assert learner.asked == ["party"]
    share = lambda r: sum(t["playlist"] == "Techno" for t in r["tracks"]) / len(r["tracks"])
    assert share(result) >= share(neutral)


def test_learned_lengths_set_the_blend_length_only_with_evidence():
    out, inc = _t(1, duration=600.0, mix_out=400.0), _t(2, bpm=124.5, camelot="8A", intro_end=200.0)
    rule = planner.choose_transition(out, inc, explore_allowed=False)
    assert rule["technique"] in ("blend", "bass_swap") and rule["bars"] >= 32
    none = Prefers(lengths={"level": None, "count": 1, "median_bars": None, "bars": {}, "techniques": {}})
    assert planner.choose_transition(out, inc, none, explore_allowed=False)["bars"] == rule["bars"]
    short = Prefers(lengths={"level": "playlist", "count": 9, "median_bars": 7.0, "bars": {}, "techniques": {}})
    learned = planner.choose_transition(out, inc, short, explore_allowed=False)
    assert learned["technique"] in ("blend", "bass_swap") and learned["bars"] == 8
    clash = planner.choose_transition(out, _t(2, bpm=124.5, camelot="2B", intro_end=200.0), short, explore_allowed=False)
    assert clash["technique"] == "filter" and clash["bars"] == 16          # key clash: the rule stays


def test_long_tracks_are_mixed_out_on_the_last_phrase_before_six_minutes():
    phrases = [0.5 + i * 15.61 for i in range(56)]              # slightly drifting real-world grid
    seq = [_t(1, duration=900.0, mix_out=880.0, phrases=phrases), _t(2)]
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]}, seq)
    first = tracks[0]
    assert first["mix_out"] in [round(p, 3) for p in phrases]  # exactly on an analysed phrase start
    assert first["mix_out"] - first["play_from"] <= planner.MAX_TRACK_SECONDS
    assert first["mix_out"] == round(max(p for p in phrases if p <= 0.5 + planner.MAX_TRACK_SECONDS), 3)
    # the set clock and the beam search use the same length
    assert tracks[1]["set_time"] == pytest.approx(planner.playable_seconds(seq[0]), abs=0.2)


def test_half_and_double_time_get_a_transition_without_a_shared_grid():
    t = planner.choose_transition(_t(1, bpm=87.0), _t(2, bpm=174.0))
    assert t["technique"] in ("echo_out", "cut") and t["tempo"] == 174.0


def test_no_long_blend_into_a_track_without_an_intro():
    t = planner.choose_transition(_t(1, duration=600.0), _t(2, bpm=125, camelot="9A", intro_end=0.5))
    assert t["bars"] <= 16


def test_the_phase_reaches_the_learner():
    seen = []

    class Watch(planner.NeutralLearner):
        def technique_score(self, technique, context):
            seen.append(context["phase"])
            return 0.0
    planner.build_plan({"phases": [{"name": "peak", "minutes": 60, "genres": [], "energy": 0.8}]},
                       [_t(1), _t(2, bpm=125)], Watch())
    assert seen and set(seen) == {"peak"}


# ── ordering ─────────────────────────────────────────────────────────────
def test_order_fills_the_time_follows_the_phases_and_varies_artists(tmp_path):
    lib, store = _make_library(tmp_path)
    pool = planner.load_pool(lib, store)
    assert len(pool) == 150 and all(0 <= t["energy01"] <= 1 for t in pool)
    event = planner.normalize_event({"phases": [
        {"name": "warm-up", "minutes": 20, "energy": 0.25, "genres": ["Disco_funky_jazzy_groove_house"]},
        {"name": "peak", "minutes": 30, "energy": 0.85, "genres": ["Techno"]}],
        "avoid": ["Gabber"]}, list(PLAYLISTS), minutes=50)
    seq = planner.order_tracks(event, pool, rng=random.Random(2))
    total = sum(planner.playable_seconds(t) for t in seq)
    assert total >= 50 * 60
    assert all(t["playlist"] != "Gabber" for t in seq)
    assert seq[0]["playlist"] == "Disco_funky_jazzy_groove_house"
    assert seq[-1]["playlist"] == "Techno"
    for i in range(len(seq)):
        window = [t["artist"] for t in seq[max(0, i - planner.ARTIST_GAP):i]]
        assert seq[i]["artist"] not in window
    gaps = [planner.tempo_gap(a["bpm"], b["bpm"]) for a, b in zip(seq, seq[1:])
            if a["playlist"] == b["playlist"]]
    assert sum(g <= 6 for g in gaps) / len(gaps) > 0.8         # within a genre the tempo flows


def test_plan_end_to_end_and_replan_from_the_playing_track(tmp_path, monkeypatch):
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    lib, store = _make_library(tmp_path)
    first = planner.plan("chill disco start then a techno peak, 1 hour, no gabber", lib, store, seed=3)
    assert first["event"]["source"] == "keywords" and first["event"]["minutes"] == 60
    tracks = first["tracks"]
    assert tracks and tracks[0]["set_time"] == 0
    assert all(t["playlist"] != "Gabber" for t in tracks)
    assert all(tracks[i]["set_time"] < tracks[i + 1]["set_time"] for i in range(len(tracks) - 1))
    for t in tracks[:-1]:
        assert t["transition"]["technique"] in planner.TECHNIQUES
        assert t["mix_out"] > t["play_from"]
    played = [t["track_id"] for t in tracks[:3]]
    again = planner.plan("chill disco start then a techno peak, 1 hour, no gabber", lib, store,
                         played=played, previous=first["event"], seed=4)
    assert again["tracks"][0]["track_id"] == played[-1]        # continues from what is playing
    assert not {t["track_id"] for t in again["tracks"][1:]} & set(played)
    assert again["tracks"][0]["set_time"] > 0


def test_replan_when_the_playing_track_has_no_analysis(tmp_path, monkeypatch):
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    lib, store = _make_library(tmp_path)
    first = planner.plan("house night, 1 hour", lib, store, seed=3)
    played = [t["track_id"] for t in first["tracks"][:2]] + [99999]   # now playing: unknown to the DJ
    again = planner.plan("house night, 1 hour", lib, store, played=played, previous=first["event"], seed=4)
    ids = [t["track_id"] for t in again["tracks"]]
    assert not set(ids) & set(played)                          # nothing that already played comes back
    assert again["tracks"][0]["set_time"] > 0


def test_tracks_too_short_to_mix_stay_out_of_the_pool(tmp_path):
    lib, store_path = _make_library(tmp_path)
    store = Store(store_path)
    store.save({"id": 1, "root": "/r", "relpath": "House/0.mp3", "size": 10, "mtime": 1.0},
               {"version": 1, "duration": 40.0, "bpm": 124.0, "camelot": "8A", "energy": -10.0,
                "danceability": 1.0, "mix_in": 0.5, "mix_out": 0.5, "bar_seconds": 1.935, "phrases": []})
    assert 1 not in {t["track_id"] for t in planner.load_pool(lib, store_path)}


def test_plan_without_analysis_says_so(tmp_path):
    lib, store = _make_library(tmp_path, analysed=False)
    with pytest.raises(LookupError):
        planner.plan("anything", lib, store)


def test_plans_are_saved_and_found_again(tmp_path):
    path = str(tmp_path / "dj.db")
    planner.save_plan(path, {"text": "x"}, {"plan_id": "p-1", "event": {"minutes": 60}, "tracks": []})
    assert planner.load_plan(path, "p-1")["event"]["minutes"] == 60
    assert planner.load_plan(path, "p-2") is None
    assert planner.load_plan(str(tmp_path / "missing.db"), "p-1") is None


# ── API ──────────────────────────────────────────────────────────────────
def test_plan_api(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib, _ = _make_library(tmp_path)
    monkeypatch.setitem(flask_module.app.config, "get_library",
                        lambda: type("L", (), {"db_path": lib})())

    assert client.post("/api/dj/plan", json={}).status_code == 400
    for junk in ([1, 2], "text", 7, None):          # not an object: a 400, never a 500
        assert client.post("/api/dj/plan", json=junk).status_code == 400
    assert client.post("/api/dj/plan", json={"text": "x", "minutes": 3}).status_code == 400
    assert client.post("/api/dj/plan", json={"text": "x", "played": ["a"]}).status_code == 400
    assert client.post("/api/dj/plan", json={"text": "x", "nudge": "y" * 400}).status_code == 400

    res = client.post("/api/dj/plan", json={"text": "house night, 45 minutes"})
    assert res.status_code == 200
    body = res.get_json()
    assert body["plan_id"].startswith("p-") and body["event"]["minutes"] == 45 and body["tracks"]
    played = [t["track_id"] for t in body["tracks"][:2]]
    nudged = client.post("/api/dj/plan", json={"text": "house night, 45 minutes", "plan_id": body["plan_id"],
                                               "played": played, "nudge": "more energy"}).get_json()
    assert nudged["tracks"][0]["track_id"] == played[-1]
    assert nudged["event"]["phases"][0]["energy"] > body["event"]["phases"][0]["energy"]


def test_plan_api_without_analysis_is_409(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib, _ = _make_library(tmp_path, analysed=False)
    monkeypatch.setitem(flask_module.app.config, "get_library",
                        lambda: type("L", (), {"db_path": lib})())
    assert client.post("/api/dj/plan", json={"text": "x"}).status_code == 409
