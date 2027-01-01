"""Resident DJ set planner: reading the event (LLM and keywords), ordering, transitions, the API."""
import json
import random
import sqlite3

import pytest

from dj import planner, rulebook
from dj.store import Store

PLAYLISTS = {
    "House": (122, 128), "Techno": (134, 145), "Hiphop_RnB_Rap": (84, 96),
    "Gabber": (175, 190), "Disco_funky_jazzy_groove_house": (114, 121),
}
KEYS = ["8A", "9A", "8B", "7A", "10A", "3B", "11A", "5A"]


def _lock_grids(store_path):
    """A clean set plays a club record only when its beat grid is locked onto the sound (planner.load_pool):
    the made-up library gets such a lock on every record."""
    db = sqlite3.connect(store_path)
    db.execute("UPDATE analysis SET data = json_set(data, '$.grid_lock', 'beat', '$.grid_error_ms', 2.0)")
    db.commit()
    db.close()


def test_house_gets_no_loop_mix_v8(clean_set):
    """v8: tier 1 measured loop mixes outside techno, hard techno and trance failing (10 of 11)."""
    out, inc = _grooving(), _intro_in(intro_bars=16)
    for s in range(40):
        t = planner.choose_transition(out, inc, explore_allowed=False, rng=random.Random(s))
        assert t["technique"] not in planner.LOOPS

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


def test_a_soul_request_finds_the_soul_in_the_downtempo_and_soulful_house_lists(clean_set):
    # the soul list holds one record (2026-12-26): "Late downtempo soul" and "Disco with soulful voices" are
    # where the soul is, so they lead a soul evening too (RELATED, "soulful"); techno stays out
    names = ["Techno", "old soul blues", "Late downtempo soul", "Disco with soulful voices", "Nu disco"]
    primary, secondary = planner.match_playlists_tiered("soul evening", names)
    assert primary == ["old soul blues", "Late downtempo soul"]     # the lists that say soul lead
    assert secondary == ["Disco with soulful voices"]                          # the soulful one is welcome (also)
    # a disco night still leads with the disco lists; the soulful one is among them
    primary, _ = planner.match_playlists_tiered("disco night", names)
    assert primary == ["Disco with soulful voices", "Nu disco"]


def test_a_full_song_follows_any_tempo_and_club_records_within_six_percent(clean_set):
    jazz = {"playlist": "Jazz", "bpm": 90.0}
    house = {"playlist": "House", "bpm": 125.0}
    assert planner._follows(house, jazz) and planner._follows(jazz, house)      # a segue takes any tempo
    assert planner._follows({"playlist": "House", "bpm": 125.0}, {"playlist": "House", "bpm": 131.0})
    assert not planner._follows({"playlist": "House", "bpm": 125.0}, {"playlist": "House", "bpm": 140.0})
    assert planner._follows({"playlist": "House", "bpm": 125.0}, {"playlist": "Hiphop_and_Rap", "bpm": 63.0})   # half time
    assert planner._asks_full_songs({"genres": ["Bossa jazz", "Jazz"]})
    assert not planner._asks_full_songs({"genres": ["Bossa jazz", "Piano disco house"]})
    assert not planner._asks_full_songs({"genres": ["UK house"]}) and not planner._asks_full_songs({"genres": []})
    # downtempo plays out (full) and the soul list is a song style: a soul evening leads with its own songs
    assert planner._asks_full_songs({"genres": ["Late downtempo soul", "old soul blues"]})


def test_a_full_songs_segue_stays_when_its_crossfade_carries_two_vocals():
    # live "soul evening" 2026-12-26: the segue over a fade-out carried two vocals, the vocal rule dropped it and only
    # the cut on the line end was left: a bare cut (the listener: never). A segue is the song's ending, it always stays
    allowed = [("segue", 3), ("cut", 1)]
    verdicts = {("segue", 3): (0.0, [planner.VOCAL_CLASH_NOTE + " 4 bars (measured)"]), ("cut", 1): (0.0, [])}
    kept = planner._vocal_rule(allowed, {}, verdicts, "downtempo", None, lambda *a: None, lambda tb: (0.0, []))
    assert ("segue", 3) in kept
    # a club pair keeps the rule: the clashing blend leaves while the clean move is there
    verdicts = {("blend", 16): (0.0, [planner.VOCAL_CLASH_NOTE + " 4 bars (measured)"]), ("echo_throw", 2): (0.0, [])}
    assert planner._vocal_rule([("blend", 16), ("echo_throw", 2)], {}, verdicts, "hiphop", None, lambda *a: None,
                               lambda tb: (0.0, [])) == [("echo_throw", 2)]


def test_the_asked_playlists_lead_while_their_records_last(tmp_path):
    # hip hop asked, house welcome (also): 30 hip hop records fill 30 minutes, so no house record plays
    lib, store = _make_library(tmp_path)
    pool = planner.load_pool(lib, store)
    raw = {"title": "x", "phases": [{"name": "main", "minutes": 30, "energy": 0.5,
                                     "genres": [next(p for p in PLAYLISTS if p.startswith("Hiphop"))], "also": ["House"]}]}
    event = planner.normalize_event(raw, list(PLAYLISTS), minutes=30)
    assert event["phases"][0]["also"] == ["House"]
    seq = planner.order_tracks(event, pool, planner.NeutralLearner(), random.Random(1))
    assert len(seq) >= 5
    assert {t["playlist"] for t in seq} == set(raw["phases"][0]["genres"])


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
    assert far["technique"] in planner.NO_GRID
    clash = planner.choose_transition(_t(1), _t(2, bpm=125, camelot="2B"))
    assert clash["technique"] == "filter" and not clash["key_ok"]
    shaky = planner.choose_transition(_t(1, conf=0.3), _t(2))
    assert shaky["technique"] in planner.NO_GRID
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


def test_long_tracks_are_mixed_out_on_the_phrase_nearest_the_play_target():
    phrases = [0.5 + i * 15.61 for i in range(56)]              # slightly drifting real-world grid
    seq = [_t(1, duration=900.0, mix_out=880.0, phrases=phrases), _t(2)]
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]}, seq)
    first = tracks[0]
    assert first["mix_out"] in [round(p, 3) for p in phrases]  # exactly on an analysed phrase start
    assert first["mix_out"] - first["play_from"] <= planner.MAX_TRACK_SECONDS
    target = 0.5 + planner.play_target({"energy": 0.5})                 # 4 minutes at energy 0.5
    assert first["mix_out"] == round(min(phrases, key=lambda p: abs(p - target)), 3)
    # the set clock and the beam search use the same length
    assert tracks[1]["set_time"] == pytest.approx(planner.playable_seconds(seq[0]), abs=0.2)


def test_a_cut_enters_where_the_incoming_has_its_groove():
    # the listener on the test player: a cut went "from party to silent" into a quiet build.
    bar = 240 / 140
    phrases = [0.5 + 16 * bar, 0.5 + 32 * bar]
    quiet_build = [0.07] * 16 + [0.9] * 150
    inc = _t(2, bpm=140, phrases=phrases, bar_energy=quiet_build)
    t = planner.choose_transition(_t(1), inc)
    assert t["technique"] in planner.NO_GRID
    assert t["play_from"] == pytest.approx(phrases[0], abs=1e-3)
    # loud from the first beat, or nothing known: it still starts at its mix-in
    assert planner.choose_transition(_t(1), _t(2, bpm=140, phrases=phrases, bar_energy=[0.9] * 166))["play_from"] == 0.5
    assert planner.choose_transition(_t(1), _t(2, bpm=140, phrases=phrases))["play_from"] == 0.5


def test_half_and_double_time_get_a_transition_without_a_shared_grid():
    t = planner.choose_transition(_t(1, bpm=87.0), _t(2, bpm=174.0))
    assert t["technique"] in planner.NO_GRID and t["tempo"] == 174.0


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


def test_a_flipping_grid_gets_no_beat_matched_move_from_its_steady_bars(clean_set):
    """A grid that flips between two hits (a clean set's pool gave it confidence 0) keeps its steady bars but
    gets no beat-matched move from them, not even a chop (1937 -> 1818, 12-23). The default style goes by the
    steady bars (test_steady_bars_around_the_mix_stand_in_for_a_low_confidence)."""
    bar = 240 / 128
    downs = [0.5 + k * bar for k in range(200)]
    out = _t(1, bpm=128.0, conf=0.35, playlist="House", downbeats=downs)
    inc = _t(2, bpm=128.0, conf=0.35, playlist="House", downbeats=downs)
    for pl in ("House", "Techno"):
        steady = {**out, "playlist": pl}
        first = planner.choose_transition(steady, {**inc, "playlist": pl}, explore_allowed=False)
        assert first["technique"] in planner.BEAT_MATCHED
        flips = {**steady, "downbeat_confidence": 0.0, "grid_ambiguous_ms": 86.8}
        for a, b in ((flips, {**inc, "playlist": pl}), ({**inc, "playlist": pl}, flips)):
            for seed in range(10):
                t = planner.choose_transition(a, b, rng=random.Random(seed))
                assert t["technique"] not in planner.BEAT_MATCHED


def test_a_grid_that_flips_between_two_hits_gets_no_beat_matched_mix(tmp_path, clean_set):
    """analysis.lock_grid marks a grid whose beats flip between two hits (grid_ambiguous_ms): a clean
    set's pool gives it no downbeat confidence, so the rulebook offers it no beat-matched mix."""
    lib, store_path = _make_library(tmp_path)
    store = Store(store_path)
    base = {"version": 7, "duration": 300.0, "bpm": 150.0, "camelot": "3A", "energy": -8.0, "danceability": 1.2,
            "mix_in": 10.0, "mix_out": 280.0, "bar_seconds": 1.6, "phrases": [], "downbeat_confidence": 0.9,
            "grid_lock": "beat", "grid_error_ms": 2.0}
    store.save({"id": 1, "root": "/r", "relpath": "House/0.mp3", "size": 10, "mtime": 1.0},
               {**base, "grid_ambiguous_ms": 86.9})
    store.save({"id": 2, "root": "/r", "relpath": "House/1.mp3", "size": 10, "mtime": 1.0},
               {**base, "grid_ambiguous_ms": None})
    pool = {t["track_id"]: t for t in planner.load_pool(lib, store_path)}
    assert pool[1]["downbeat_confidence"] == 0.0 and pool[1]["downbeat_confidence"] < rulebook.MIN_CONF
    assert pool[2]["downbeat_confidence"] == 0.9


def test_recorded_dj_sets_stay_out_of_the_pool(tmp_path):
    """A 2-hour set file, a mixtape or a short live set in the set folder is never one track in a set."""
    lib, store_path = _make_library(tmp_path)
    conn = sqlite3.connect(lib)
    conn.execute("INSERT INTO playlists VALUES (99, 'Setjes in de mix', 'folder', 'Setjes_in_de_mix')")
    names = {1001: ("Setjes_in_de_mix/NA - Awakenings_Festival_2018_Live_set.mp3", 7600.0),
             1002: ("Setjes_in_de_mix/NA - Brutalismus_3000_REWORKED_LIVESET.mp3", 773.0),
             1003: ("Techno/Some long track (Original Mix).mp3", 900.0),
             1004: ("Techno/Mixtape vol 2.mp3", 3600.0)}
    store = Store(store_path)
    for tid, (relpath, duration) in names.items():
        conn.execute("INSERT INTO tracks VALUES (?, '/r', ?, ?, 'x', ?, 10, 1.0)",
                     (tid, relpath, relpath.rsplit("/", 1)[-1][:-4], int(duration)))
        if relpath.startswith("Setjes"):
            conn.execute("INSERT INTO playlist_tracks VALUES (99, ?, 0)", (tid,))
        store.save({"id": tid, "root": "/r", "relpath": relpath, "size": 10, "mtime": 1.0},
                   {"version": 1, "duration": duration, "bpm": 130.0, "camelot": "8A", "energy": -8.0,
                    "danceability": 1.2, "mix_in": 0.5, "mix_out": duration - 20, "bar_seconds": 1.846,
                    "phrases": []})
    conn.commit()
    conn.close()
    ids = {t["track_id"] for t in planner.load_pool(lib, store_path)}
    assert 1003 in ids                       # a 15-minute "Original Mix" is a track
    assert not ids & {1001, 1002, 1004}      # sets and mixtapes are not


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


def test_head_plan_starts_the_set_and_the_rest_follows_on(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib, _ = _make_library(tmp_path)
    monkeypatch.setitem(flask_module.app.config, "get_library",
                        lambda: type("L", (), {"db_path": lib})())
    for junk in (1, 9, "3", True):
        assert client.post("/api/dj/plan", json={"text": "x", "head": junk}).status_code == 400
    head = client.post("/api/dj/plan", json={"text": "house night, 45 minutes", "head": 3}).get_json()
    assert head["partial"] is True and len(head["tracks"]) == 3
    assert head["tracks"][0]["transition"] and head["tracks"][-1]["transition"] is None
    rest = client.post("/api/dj/plan", json={"text": "house night, 45 minutes", "plan_id": head["plan_id"],
                                             "played": [head["tracks"][0]["track_id"]]}).get_json()
    assert "partial" not in rest and rest["tracks"][0]["track_id"] == head["tracks"][0]["track_id"]
    assert len(rest["tracks"]) > 3


def test_plan_api_without_analysis_is_409(client, monkeypatch, tmp_path):
    import app as flask_module
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib, _ = _make_library(tmp_path, analysed=False)
    monkeypatch.setitem(flask_module.app.config, "get_library",
                        lambda: type("L", (), {"db_path": lib})())
    assert client.post("/api/dj/plan", json={"text": "x"}).status_code == 409


# ── tuning from six real evenings (142 analysed tracks) ─────────────────
# Shaped like the real library: playlist names, tempo ranges, loudness, grid confidence.
REAL = {  # name: (tracks, bpm low, bpm high, loudness, share with downbeat confidence >= 0.7)
    "Disco funky jazzy groove house": (18, 121, 130, -9, .83), "Zware Techno House": (14, 131, 160, -7, .71),
    "Rock punk metal Indie stoner": (14, 57, 164, -14, .64), "Hiphop RnB Rap": (16, 80, 100, -11, .87),
    "EDX house deep phonk": (12, 121, 138, -10, .67), "Rally house": (8, 122, 127, -8, .75),
    "Techno": (14, 137, 156, -7, .36), "DNB": (16, 170, 176, -8, .87), "Commercieel": (10, 90, 130, -10, 1.0),
    "House music": (6, 122, 128, -9, .83), "0 Euro dance trance 0": (8, 130, 140, -7, .62),
    "lo-fi hip-hop downtempo and chillout Ish": (4, 70, 90, -16, 1.0), "House": (2, 124, 131, -8, 1.0),
}
ALL_KEYS = [f"{n}{letter}" for n in range(1, 13) for letter in "AB"]


def _real_pool(seed=19, shape=None):
    """Pool dicts (as load_pool gives them) shaped like the real sample: phrases every
    8 bars, the grid ending a little before the duration, mix_out near the end for half
    the tracks (as analysed) and 8-24 bars earlier for the others, intros of 0-32 bars."""
    rng = random.Random(seed)
    pool, tid = [], 0
    for name, (n, lo, hi, loud, conf) in (shape or REAL).items():
        for i in range(n):
            tid += 1
            bpm = rng.uniform(lo, hi)
            bar = 240 / bpm
            duration = rng.uniform(150, 480)
            bars = int((duration - 1) / bar)
            phrases = [0.5 + k * 8 * bar for k in range(bars // 8 + 1)]
            last_beat = 0.5 + (bars * 4 - 1) * bar / 4
            usable = [p for p in phrases if p <= last_beat - 8 * bar]
            mix_out = usable[-1] if rng.random() < .5 else usable[max(0, len(usable) - 1 - rng.choice((1, 2, 3)))]
            pool.append({
                "track_id": tid, "title": f"{name} {i}", "artist": f"{name[:4]} artist {i}", "playlist": name,
                "bpm": round(bpm, 2), "camelot": rng.choice(ALL_KEYS), "energy": loud + rng.uniform(-3, 3),
                "danceability": rng.uniform(0.8, 1.8), "replay_gain": -6, "duration": duration, "mix_in": 0.5,
                "mix_out": mix_out, "intro_end": 0.5 + rng.choice((0, 8, 16, 16, 32)) * bar, "outro_start": mix_out,
                "bar_seconds": bar, "phrases": phrases, "last_beat": last_beat, "last_downbeat": None,
                "downbeat_confidence": rng.uniform(.72, .97) if rng.random() < conf else rng.uniform(.3, .69)})
    return planner.add_energy_scores(pool)


def _evening(pool, text, seed=7, learner=None, **kw):
    names = sorted({t["playlist"] for t in pool})
    event = planner.keyword_event(text, names, bpms=planner.library_bpms(pool), **kw)
    rng = random.Random(seed)
    seq = planner.order_tracks(event, pool, learner, rng)
    return event, planner.build_plan(event, seq, learner, rng)


def _phase_energy(event, tracks, name):
    got = [t["energy"] for t in tracks if planner.phase_at(event, t["set_time"])["name"] == name]
    return sum(got) / len(got)


# A: vocals
def test_nudge_reads_negations_first():
    event = planner.keyword_event("house night", list(PLAYLISTS))
    for nudge in ("no more vocals", "no vocals", "less vocals", "fewer vocals please", "without vocals", "instrumental now"):
        assert all(p["vocals"] == "less" for p in planner.apply_nudge(event, nudge, list(PLAYLISTS))["phases"]), nudge
    assert all(p["vocals"] == "more" for p in planner.apply_nudge(event, "more vocals", list(PLAYLISTS))["phases"])
    no_house = planner.apply_nudge(event, "no more house", list(PLAYLISTS))
    assert "House" in no_house["avoid"]
    assert all("House" not in p["genres"] for p in no_house["phases"])      # "more house" is not read inside it
    calmer = planner.apply_nudge(event, "no more bangers", list(PLAYLISTS))
    assert all(c["energy"] <= e["energy"] for c, e in zip(calmer["phases"], event["phases"]))


def test_vocals_are_kept_but_marked_unsupported_and_never_picked_on():
    event = planner.keyword_event("house night", list(PLAYLISTS))
    assert event["unsupported"] == []
    quiet = planner.apply_nudge(event, "no more vocals", list(PLAYLISTS))
    assert quiet["unsupported"] == ["vocals"]
    llm = planner.normalize_event({"phases": [{"name": "a", "minutes": 30, "vocals": "more"}]}, list(PLAYLISTS))
    assert llm["unsupported"] == ["vocals"]
    track = _t(1)
    any_phase = {"genres": [], "energy": 0.5, "bpm": [100, 140], "vocals": "any"}
    assert planner.fit_score(track, {**any_phase, "vocals": "less"}) == planner.fit_score(track, any_phase)


# B: the grid's end
def test_grid_end_is_the_last_beat():
    assert planner.grid_end({"duration": 300.0, "last_beat": 290.0}) == 290.0
    assert planner.grid_end({"duration": 300.0, "last_downbeat": 280.0, "bar_seconds": 2.0}) == 282.0
    assert planner.grid_end({"duration": 300.0}) == 300.0
    assert planner.grid_end({"duration": 300.0, "last_beat": 310.0}) == 300.0


def test_a_mix_never_runs_past_the_last_beat():
    out = _t(1, duration=400.0, mix_out=300.0, last_beat=316.0, phrases=[0.5 + i * 8 * 240 / 124 for i in range(25)])
    inc = _t(2, bpm=124.5, camelot="8A", intro_end=80.0)
    t = planner.choose_transition(out, inc, explore_allowed=False)
    assert t["start"] + t["bars"] * out["bar_seconds"] <= 316.0 + 0.01
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]}, [out, inc])
    first = tracks[0]
    assert first["mix_out"] + first["transition"]["bars"] * out["bar_seconds"] <= 316.0 + 0.01
    assert "start" not in first["transition"]                 # the contract's transition keys stay as they were
    assert set(first["transition"]) == {"bars", "technique", "tempo", "key_ok", "explore"}


def test_the_pool_reads_the_last_beat(tmp_path):
    lib, store_path = _make_library(tmp_path)
    beats = [0.5 + i * 0.48 for i in range(500)]
    Store(store_path).save({"id": 1, "root": "/r", "relpath": "House/0.mp3", "size": 10, "mtime": 1.0}, {
        "version": 1, "duration": 300.0, "bpm": 125.0, "camelot": "8A", "energy": -10.0, "danceability": 1.0,
        "mix_in": 0.5, "mix_out": 200.0, "intro_end": 31.0, "bar_seconds": 1.92, "downbeat_confidence": 0.9,
        "phrases": [], "beats": beats, "downbeats": beats[::4]})
    track = {t["track_id"]: t for t in planner.load_pool(lib, store_path)}[1]
    assert track["last_beat"] == pytest.approx(beats[-1]) and track["last_downbeat"] == pytest.approx(beats[::4][-1])


# C: transitions
def _outgoing(conf=0.9, room_bars=12, **extra):
    """A track whose grid ends `room_bars` after mix_out (real median: 12.6 bars)."""
    bar = 240 / 124
    phrases = [0.5 + i * 8 * bar for i in range(20)]
    mix_out = phrases[15]
    return _t(1, conf=conf, duration=mix_out + room_bars * bar + 6, mix_out=mix_out,
              last_beat=mix_out + room_bars * bar, phrases=phrases, **extra)


def test_long_blends_start_on_an_earlier_phrase_when_the_grid_ends_soon():
    out = _outgoing()
    inc = _t(2, bpm=124.5, camelot="9A", intro_end=0.5 + 40 * 240 / 124.5)
    t = planner.choose_transition(out, inc, explore_allowed=False)
    assert t["technique"] in ("blend", "bass_swap") and t["bars"] == 32
    assert t["start"] < out["mix_out"] and t["start"] in [round(p, 3) for p in out["phrases"]]
    assert t["start"] + 32 * out["bar_seconds"] <= out["last_beat"] + 0.01
    assert out["mix_out"] - t["start"] <= planner.EARLY_BARS * out["bar_seconds"] + 0.01
    plenty = _outgoing(room_bars=40)
    assert planner.choose_transition(plenty, inc, explore_allowed=False)["start"] == round(plenty["mix_out"], 3)


def test_the_moved_mix_out_of_a_long_track_is_used():
    out = _outgoing(room_bars=60)
    inc = _t(2, bpm=124.5, camelot="9A", intro_end=0.5 + 40 * 240 / 124.5)
    moved = out["phrases"][10]
    t = planner.choose_transition(out, inc, explore_allowed=False, mix_out=moved)
    assert t["start"] == round(moved, 3)


def test_medium_grid_confidence_gets_a_medium_blend():
    inc = _t(2, bpm=124.5, camelot="9A", conf=0.9, intro_end=0.5 + 40 * 240 / 124.5)
    medium = planner.choose_transition(_outgoing(conf=0.6, room_bars=40), inc, explore_allowed=False)
    assert medium["technique"] in ("blend", "bass_swap", "filter") and 8 <= medium["bars"] <= 16
    shaky = planner.choose_transition(_outgoing(conf=0.45, room_bars=40), inc, explore_allowed=False)
    assert shaky["technique"] in planner.NO_GRID
    clash = planner.choose_transition(_outgoing(), _t(2, bpm=124.5, camelot="2B", intro_end=80.0), explore_allowed=False)
    assert clash["technique"] in ("filter",) + planner.NO_GRID and not clash["key_ok"]
    far = planner.choose_transition(_outgoing(), _t(2, bpm=133.0, intro_end=80.0), explore_allowed=False)
    assert far["technique"] in planner.NO_GRID


def test_medium_grid_confidence_gets_a_medium_blend_in_a_clean_set(clean_set):
    inc = _t(2, bpm=124.5, camelot="9A", conf=0.9, intro_end=0.5 + 40 * 240 / 124.5)
    medium = planner.choose_transition(_outgoing(conf=0.6, room_bars=40), inc, explore_allowed=False)
    # v10: a fairly regular grid (confidence 0.5-0.7) gets up to 32 bars where the bars round the mix are regular
    # (grid_regular checks every placement); only the 64-bar blend keeps asking for CONFIDENT
    assert medium["technique"] in ("blend", "bass_swap", "filter") and 8 <= medium["bars"] <= 32
    shaky = planner.choose_transition(_outgoing(conf=0.45, room_bars=40), inc, explore_allowed=False)
    assert shaky["technique"] in planner.NO_GRID
    clash = planner.choose_transition(_outgoing(), _t(2, bpm=124.5, camelot="2B", intro_end=80.0), explore_allowed=False)
    assert clash["technique"] in ("filter",) + planner.NO_GRID and not clash["key_ok"]
    far = planner.choose_transition(_outgoing(), _t(2, bpm=133.0, intro_end=80.0), explore_allowed=False)
    assert far["technique"] in planner.NO_GRID


def test_real_shaped_evenings_get_long_blends_and_stay_on_the_grid():
    pool = _real_pool()
    by_id = {t["track_id"]: t for t in pool}
    bars = []
    for text in ("2 hours house party, start chill, peak at midnight", "90 min techno, build up hard",
                 "warm up 30 min for a DNB set"):
        event, tracks = _evening(pool, text)
        for t in tracks[:-1]:
            tr, src = t["transition"], by_id[t["track_id"]]
            bars.append(tr["bars"])
            if tr["technique"] != "cut":
                assert t["mix_out"] + tr["bars"] * src["bar_seconds"] <= planner.grid_end(src) + 0.05
        end = tracks[-1]["set_time"] + tracks[-1]["mix_out"] - tracks[-1]["play_from"]
        assert end >= event["minutes"] * 60 * 0.94      # later entries (run-up, groove) shorten it; plan() tops up
    assert sum(b >= 16 for b in bars) / len(bars) > 0.4        # was 0 of 103 on the real evenings


def test_plan_tops_the_set_up_when_mixes_start_earlier(tmp_path, monkeypatch):
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    lib, store = _make_library(tmp_path)
    result = planner.plan("house night, 90 minutes", lib, store, seed=2)
    last = result["tracks"][-1]
    assert last["set_time"] + last["mix_out"] - last["play_from"] >= 90 * 60 - 1


# D: reading the description
def test_house_does_not_pull_in_heavy_techno():
    names = list(REAL)
    primary, secondary = planner.match_playlists_tiered("house party", names)
    assert "Zware Techno House" in secondary and "Zware Techno House" not in primary
    assert {"House", "House music", "Rally house", "EDX house deep phonk", "Disco funky jazzy groove house"} <= set(primary)
    techno, _ = planner.match_playlists_tiered("techno", names)
    assert set(techno) == {"Techno", "Zware Techno House"}
    assert planner.match_playlists("some lofi", names) == ["lo-fi hip-hop downtempo and chillout Ish"]
    assert planner.match_playlists("casino", names) == []                    # whole words only

    pool = _real_pool()
    event, tracks = _evening(pool, "2 hours house party, start chill, peak at midnight")
    assert all(p["genres"] and "Zware Techno House" not in p["genres"] for p in event["phases"])
    assert max(t["bpm"] for t in tracks) <= 140                              # the real plan ended on 145-150 BPM
    assert sum(t["playlist"] == "Zware Techno House" for t in tracks) <= 2


def test_bpm_bands_come_from_the_library_and_follow_the_energy():
    pool = _real_pool()
    event, tracks = _evening(pool, "90 min techno, build up hard")
    bands = [p["bpm"] for p in event["phases"]]
    assert all(b != [60, 200] for b in bands)
    assert all(125 <= lo and hi <= 175 for lo, hi in bands)
    assert bands[0][0] <= bands[-1][0] and bands[0][1] <= bands[-1][1]      # a warm-up sits lower than the peak
    # no playlist named and no occasion either ("party" reads as house, pop, disco now)
    unknown = planner.keyword_event("something nice", list(REAL), bpms=planner.library_bpms(pool))
    assert all(p["bpm"] == [60, 200] for p in unknown["phases"])             # nothing to narrow


def test_shapes_follow_the_words():
    names = list(REAL)
    energies = lambda text: [p["energy"] for p in planner.keyword_event(text, names)["phases"]]
    low = energies("1 hour deep house dinner, keep it low")
    assert max(low) <= 0.4
    warm = energies("warm up 30 min for a DNB set")
    assert max(warm) <= 0.55 and warm[-1] > warm[0]
    hard = energies("90 min techno, build up hard")
    assert hard == sorted(hard) and hard[-1] >= 0.9
    rising = energies("build up to techno")
    assert rising == sorted(rising) and rising[-1] < hard[-1]
    assert max(energies("chill")) <= 0.4
    arc = energies("2 hours house party, start chill, peak at midnight")
    assert max(arc) >= 0.8 and arc[-1] < max(arc)                           # warm-up, peak, cool-down


def test_x_then_y_plays_x_first_then_y():
    names = list(REAL)
    event = planner.keyword_event("hiphop then disco, 60 min", names)
    first, last = event["phases"][0], event["phases"][-1]
    assert first["genres"] == ["Hiphop RnB Rap"] and last["genres"] == ["Disco funky jazzy groove house"]
    hiphop = sum(p["minutes"] for p in event["phases"] if "Hiphop RnB Rap" in p["genres"])
    assert hiphop == pytest.approx(30, abs=1)
    timed = planner.keyword_event("30 min hiphop then 60 min disco", names)
    assert timed["minutes"] == 90
    assert sum(p["minutes"] for p in timed["phases"] if "Hiphop RnB Rap" in p["genres"]) == pytest.approx(30, abs=1)

    pool = _real_pool()
    event, tracks = _evening(pool, "hiphop then disco, 60 min")
    # split by time, not by count: hip hop tracks play shorter (rulebook.PLAY_SCALE), so the
    # hip hop half holds more of them
    first = [t for t in tracks if t["set_time"] < 30 * 60]
    second = [t for t in tracks if t["set_time"] >= 30 * 60]
    half = len(first)
    # the hiphop phases' own playlist or their `also` (lo-fi hip-hop): a lo-fi record that mixes
    # in key is a better next record than a hiphop one that clashes
    hiphop = ("Hiphop RnB Rap", "lo-fi hip-hop downtempo and chillout Ish")
    assert sum(t["playlist"] in hiphop for t in first) >= half - 1      # was 0 of 13
    assert sum(t["playlist"] == "Hiphop RnB Rap" for t in first) >= half // 2
    assert sum(t["playlist"] == "Disco funky jazzy groove house" for t in second) >= len(second) - 1
    assert {t["playlist"] for t in tracks} <= {"Hiphop RnB Rap", "Disco funky jazzy groove house",
                                               "lo-fi hip-hop downtempo and chillout Ish"}


def test_slower_lowers_the_bpm_band():
    pool = _real_pool()
    bpms = planner.library_bpms(pool)
    base = planner.keyword_event("house party", list(REAL), bpms=bpms)
    slow = planner.keyword_event("slower house party", list(REAL), bpms=bpms)
    assert all(s["bpm"][1] < b["bpm"][1] for s, b in zip(slow["phases"], base["phases"]))
    nudged = planner.apply_nudge(base, "slower", list(REAL))
    assert all(n["bpm"][0] < b["bpm"][0] and n["energy"] < b["energy"] for n, b in zip(nudged["phases"], base["phases"]))
    faster = planner.apply_nudge(base, "faster", list(REAL))
    assert all(f["bpm"][1] > b["bpm"][1] for f, b in zip(faster["phases"], base["phases"]))


# E: energy
def test_a_peak_gets_the_hottest_tracks_the_pool_has():
    pool = _real_pool()
    event, tracks = _evening(pool, "90 min techno, build up hard")
    peak = event["phases"][-1]
    techno = sorted((t["energy01"] for t in pool if t["playlist"] in peak["genres"]), reverse=True)
    n = sum(1 for t in tracks if planner.phase_at(event, t["set_time"]) is peak)
    best = sum(techno[:n]) / n
    assert _phase_energy(event, tracks, peak["name"]) >= best - 0.1          # was 0.66 for a 0.92 target
    assert _phase_energy(event, tracks, peak["name"]) > _phase_energy(event, tracks, "warm-up") + 0.1
    assert planner.energy_weight(0.95) > planner.energy_weight(0.5) < planner.energy_weight(0.1)


# F: liked pairs
class LikesPair(planner.NeutralLearner):
    def __init__(self, a, b):
        super().__init__()
        self.a, self.b = a, b

    def track_score(self, track_id):
        return 1.0 if track_id == self.a else 0.0

    def pair_score(self, a, b):
        return 0.5 if (a, b) == (self.a, self.b) else 0.0


def test_a_liked_pair_is_played_again_in_that_order():
    pool = _real_pool()
    house = [t for t in pool if t["playlist"] == "Disco funky jazzy groove house"]
    a, b = house[3], house[11]
    learner = LikesPair(a["track_id"], b["track_id"])
    assert planner.mix_score(a, b, learner) - planner.mix_score(a, b, planner.NeutralLearner()) >= 0.9
    assert planner.mix_score(b, a, learner) == planner.mix_score(b, a, planner.NeutralLearner())   # directional
    for seed in range(4):
        _, tracks = _evening(pool, "2 hours house party", seed=seed, learner=learner)
        ids = [t["track_id"] for t in tracks]
        assert a["track_id"] in ids[:-1]
        assert ids[ids.index(a["track_id"]) + 1] == b["track_id"]


# G: small, irregular pools
def test_irregular_pool_takes_the_closest_tempo_and_safe_transitions():
    shape = {"Rock punk metal Indie stoner": (14, 57, 164, -14, .64), "Commercieel": (10, 90, 130, -10, 1.0)}
    for seed in range(5):
        pool = _real_pool(seed, shape)
        event, tracks = _evening(pool, "rock and pop for a BBQ", seed=seed)
        used = set()
        for prev, nxt in zip(tracks, tracks[1:]):
            used.add(prev["track_id"])
            gap = planner.tempo_gap(prev["bpm"], nxt["bpm"])
            if gap > 25:        # only when nothing closer was left
                closer = [t for t in pool if t["track_id"] not in used | {nxt["track_id"]}
                          and planner.tempo_gap(prev["bpm"], t["bpm"]) <= 25]
                assert not closer, (seed, prev["bpm"], nxt["bpm"])
            if abs(nxt["bpm"] - prev["bpm"]) / prev["bpm"] > 0.06:
                assert prev["transition"]["technique"] in planner.NO_GRID
    a = _t(1, bpm=100.0)
    scores = [planner.mix_score(a, _t(2, bpm=100.0 * (1 + g / 100)), planner.NeutralLearner()) for g in (12, 20, 30)]
    assert scores == sorted(scores, reverse=True) and scores[1] - scores[2] > 1


# ── second round on the real library (150 tracks) ───────────────────────
def _beats(bpm, end, start=0.5, extras=(), holes=()):
    """A steady beat grid from `start` to `end`; `extras`: times where a spurious
    beat sits between two real ones (a hi-hat intro), `holes`: beats left out."""
    beat = 60.0 / bpm
    beats = [start + k * beat for k in range(int((end - start) / beat) + 1)]
    beats = [b for b in beats if not any(abs(b - h) < beat / 2 for h in holes)]
    for at in extras:
        i = max(i for i, b in enumerate(beats) if b <= at)
        beats.insert(i + 1, beats[i] + beat * 0.3)
    return [round(b, 3) for b in beats]


def _with_grid(track, **beat_args):
    bar = track["bar_seconds"]
    track = {k: v for k, v in track.items() if k != "_grid"}        # beat_grid caches on the dict
    return {**track, "beats": _beats(track["bpm"], track["duration"], **beat_args),
            "phrases": track.get("phrases") or [0.5 + k * 8 * bar for k in range(int(track["duration"] / (8 * bar)))]}


# 1: the grid must be regular where the mix runs, not only on average
def test_grid_regular_finds_extra_beats_and_holes():
    steady = {"beats": _beats(124, 300)}
    assert planner.grid_regular(steady, 10, 100)
    split = {"beats": _beats(124, 300, extras=[50.0])}               # one beat split in two: the player merges it
    assert planner.grid_regular(split, 10, 100)
    messy = {"beats": _beats(124, 300, extras=[40.0 + k * 1.3 for k in range(30)])}
    assert not planner.grid_regular(messy, 10, 100) and planner.grid_regular(messy, 90, 180)
    stray = [0.5 + k * 0.48 for k in range(600)]
    stray.insert(100, stray[99] + 0.1); stray.insert(101, stray[100] + 0.1)   # 0.1 + 0.1 + 0.28: no whole beat
    del stray[102]
    assert not planner.grid_regular({"beats": stray}, 30, 70)
    holes = {"beats": _beats(124, 300, holes=[40.0, 70.0])}
    assert planner.grid_regular(holes, 10, 100)                        # whole beats missing: the player fills them
    odd = [0.5 + k * 0.48 for k in range(600)]
    odd = odd[:100] + [b + 0.34 for b in odd[100:]]                    # a gap of 1.7 beats: nothing to fill
    odd_two = odd[:200] + [b + 0.34 for b in odd[200:]]                # and a second one
    assert planner.grid_regular({"beats": odd}, 30, 70) and not planner.grid_regular({"beats": odd_two}, 30, 120)
    drift = {"beats": [0.5 + k * 0.48 * (1 + k / 6000) for k in range(600)]}   # a slow tempo drift is fine
    assert planner.grid_regular(drift, 0, 280)
    assert planner.grid_regular({}, 0, 100) and planner.grid_regular({"beats": []}, 0, 100)   # no grid: not judged


def test_a_split_beat_in_the_intro_still_gets_a_blend():
    """the listener on the test player: 127 -> 127 bpm, same key, and an echo-out. The
    incoming intro had two beats the tracker split in two (0.26 + 0.22 s for a
    0.48 s beat); the player merges those, so the mix is beat-matched."""
    out = _with_grid(_t(1, bpm=125.0, duration=400.0, mix_out=300.0, last_beat=399.0))
    beat = 0.48
    beats = [0.12 + k * beat for k in range(800)]
    for i in (13, 17):                                                # split beats 13 and 17
        beats.insert(i + 1 + (i == 17), beats[i + (i == 17)] + 0.26)
    inc = {**_t(2, bpm=125.0, camelot="8A", intro_end=17.0, mix_in=0.12), "beats": beats}
    assert planner.grid_regular(inc, 0.1, 30.2)
    assert planner.choose_transition(out, inc, explore_allowed=False)["technique"] in planner.BEAT_MATCHED


def test_an_irregular_intro_gets_no_beat_matched_mix():
    """Track 2662 (downbeat confidence 0.551) got a beat-matched filter/16 into an
    intro full of extra beats (intervals 0.08-0.26 s against 0.48 s)."""
    out = _with_grid(_t(1, duration=400.0, mix_out=300.0, last_beat=399.0))
    bar = 240 / 124.5
    messy = [0.5 + k * bar * 0.7 for k in range(40)]                  # extra beats all through the intro
    inc = _with_grid(_t(2, bpm=124.5, camelot="9A", conf=0.551, intro_end=0.5 + 20 * bar), extras=messy)
    assert planner.choose_transition(out, {**inc, "beats": None}, explore_allowed=False)["technique"] in planner.BEAT_MATCHED
    t = planner.choose_transition(out, inc, explore_allowed=False)
    assert t["technique"] in planner.NO_GRID
    assert t["play_from"] == round(inc["mix_in"], 3)
    shaky_out = _with_grid(out, extras=[230.0 + k * 4 for k in range(40)])   # extra beats all through the outro
    clean_in = _with_grid(_t(2, bpm=124.5, camelot="9A", intro_end=0.5 + 20 * bar))
    assert planner.choose_transition(shaky_out, clean_in, explore_allowed=False)["technique"] in planner.NO_GRID


def test_a_messy_first_phrase_is_skipped_for_a_clean_one():
    out = _with_grid(_t(1, duration=400.0, mix_out=300.0, last_beat=399.0))
    bar = 240 / 124.5
    inc = _with_grid(_t(2, bpm=124.5, camelot="9A", intro_end=0.5 + 32 * bar), extras=[1.0 + k * 0.9 for k in range(16)])   # a beat split every other beat
    t = planner.choose_transition(out, inc, explore_allowed=False)
    assert t["technique"] in planner.BEAT_MATCHED
    assert t["play_from"] == round(inc["phrases"][1], 3)              # 8 bars in: the first clean phrase
    assert planner.grid_regular(inc, t["play_from"], t["play_from"] + (t["bars"] + planner.LEAD_BARS) * bar)
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]}, [out, inc])
    assert tracks[1]["play_from"] == t["play_from"]
    assert set(tracks[0]["transition"]) == {"bars", "technique", "tempo", "key_ok", "explore"}
    assert tracks[1]["mix_out"] - tracks[1]["play_from"] >= 2 * planner.MIN_MIX_SECONDS


def test_the_pool_judges_the_stored_beats(tmp_path):
    lib, store_path = _make_library(tmp_path)
    beats = _beats(125, 300, extras=[2.0 + k * 1.5 for k in range(25)])
    Store(store_path).save({"id": 1, "root": "/r", "relpath": "House/0.mp3", "size": 10, "mtime": 1.0}, {
        "version": 1, "duration": 300.0, "bpm": 125.0, "camelot": "8A", "energy": -10.0, "danceability": 1.0,
        "mix_in": 0.5, "mix_out": 260.0, "intro_end": 31.0, "bar_seconds": 1.92, "downbeat_confidence": 0.9,
        "phrases": [], "beats": beats, "downbeats": beats[::4]})
    track = {t["track_id"]: t for t in planner.load_pool(lib, store_path)}[1]
    assert not planner.grid_regular(track, 0.5, 40) and planner.grid_regular(track, 100, 200)


def test_real_shaped_evenings_never_beat_match_on_irregular_beats():
    rng = random.Random(5)
    pool = []
    for t in _real_pool():
        messy = rng.random() < 0.27                                    # 40 of 150 real tracks
        where = rng.choice(("intro", "outro"))
        bar = t["bar_seconds"]
        extras = [t["mix_in"] + k * bar * 0.9 for k in range(12)] if messy and where == "intro" else \
            [t["mix_out"] - k * bar * 0.9 for k in range(12)] if messy else []
        pool.append({**t, "beats": _beats(t["bpm"], t["last_beat"], extras=[e for e in extras if e > 1])})
    by_id = {t["track_id"]: t for t in pool}
    techniques = []
    for text in ("2 hours house party, start chill, peak at midnight", "90 min techno, build up hard"):
        _, tracks = _evening(pool, text)
        for a, b in zip(tracks, tracks[1:]):
            tr, out, inc = a["transition"], by_id[a["track_id"]], by_id[b["track_id"]]
            techniques.append(tr["technique"])
            if tr["technique"] in planner.BEAT_MATCHED:
                assert planner.grid_regular(out, a["mix_out"] - 8 * out["bar_seconds"],
                                            a["mix_out"] + tr["bars"] * out["bar_seconds"])
                assert planner.grid_regular(inc, b["play_from"], b["play_from"] + (tr["bars"] + 8) * inc["bar_seconds"])
    assert sum(t in planner.BEAT_MATCHED for t in techniques) / len(techniques) > 0.4   # safe, not all echo


# 2: "more techno" brings the techno tempo
def test_more_techno_gets_the_techno_bpm_band():
    pool = _real_pool()
    bpms = planner.library_bpms(pool)
    house = planner.keyword_event("2 hours house party", list(REAL), bpms=bpms)
    assert all(p["bpm"][1] <= 142 for p in house["phases"])
    techno = planner.apply_nudge(house, "more techno", list(REAL), bpms)
    for p in techno["phases"]:
        assert "Techno" in p["genres"] and p["bpm"][1] >= 150             # techno plays 137-158
    hotter = planner.apply_nudge(house, "more energy", list(REAL), bpms)  # no new playlists: the band stays
    assert [p["bpm"] for p in hotter["phases"]] == [p["bpm"] for p in house["phases"]]
    llm = planner.normalize_event({"phases": [{"name": "a", "minutes": 30, "bpm": [120, 128], "genres": ["House"]}]},
                                  list(REAL))
    assert planner.apply_nudge(llm, "more energy", list(REAL), bpms)["phases"][0]["bpm"] == [120, 128]


# 3: skipped tracks
class Skips(planner.NeutralLearner):
    def __init__(self, skipped):
        super().__init__()
        self.skipped = set(skipped)

    def track_score(self, track_id):
        return -0.5 if track_id in self.skipped else 0.0


def test_a_skipped_track_weighs_more_and_does_not_open_the_set():
    assert planner.learned_weight(-0.5) == pytest.approx(-0.625)
    assert planner.learned_weight(0.5) == pytest.approx(0.25)
    pool = _real_pool()
    openers = []
    for seed in range(3):
        _, tracks = _evening(pool, "2 hours house party, start chill, peak at midnight", seed=seed)
        openers.append(tracks[0]["track_id"])
    learner = Skips(openers)
    for seed in range(3):
        _, tracks = _evening(pool, "2 hours house party, start chill, peak at midnight", seed=seed, learner=learner)
        assert not {t["track_id"] for t in tracks[:planner.OPENING_SLOTS]} & set(openers), seed
    tiny = [t for t in pool if t["playlist"] == "House"]                  # 2 tracks: nothing else to open with
    event = planner.normalize_event({"phases": [{"name": "a", "minutes": 8, "genres": ["House"]}]}, list(REAL))
    seq = planner.order_tracks(event, tiny, Skips([t["track_id"] for t in tiny]), random.Random(1))
    assert len(seq) == 2


# 4: energy
def test_a_calm_evening_takes_the_calmest_tracks():
    pool = _real_pool()
    event, tracks = _evening(pool, "1 hour deep house dinner, keep it low")
    # "deep house" asks for the playlists that say deep first; the other house ones are welcome
    names = set(p for ph in event["phases"] for p in ph["genres"] + ph["also"])
    calm = sorted(t["energy01"] for t in pool if t["playlist"] in names)
    n = len(tracks)
    got = sum(t["energy"] for t in tracks) / n
    assert got <= sum(calm[:n]) / n + 0.1                                 # was 0.15+ above the asked 0.25-0.32
    phase = {"genres": [], "energy": 0.25, "bpm": [60, 200]}
    reach = planner._reachable(phase, [{**_t(i), "energy01": e} for i, e in enumerate([0.3, 0.35, 0.4, 0.5, 0.6, 0.7] * 5)])
    assert reach["energy_side"] == -1 and reach["energy"] == pytest.approx(0.3)
    calmer, warmer = _t(1, energy01=0.3), _t(2, energy01=0.32)
    assert planner.fit_score(calmer, reach) == planner.fit_score(_t(1, energy01=0.3), reach) > planner.fit_score(warmer, reach)


def test_slower_moves_the_tempo_more_than_the_energy():
    pool = _real_pool()
    bpms = planner.library_bpms(pool)
    base = planner.keyword_event("2 hours house party", list(REAL), bpms=bpms)
    for nudge in ("slower", "slow it down", "a bit slower please"):
        slow = planner.apply_nudge(base, nudge, list(REAL), bpms)
        for s, b in zip(slow["phases"], base["phases"]):
            assert s["energy"] == pytest.approx(b["energy"] - planner.TEMPO_ENERGY, abs=0.011), nudge
            assert s["bpm"][0] < b["bpm"][0]
    fast = planner.apply_nudge(base, "speed it up", list(REAL), bpms)
    assert all(f["energy"] == pytest.approx(b["energy"] + planner.TEMPO_ENERGY, abs=0.011)
               for f, b in zip(fast["phases"], base["phases"]))
    calmer = planner.apply_nudge(base, "calm it down", list(REAL), bpms)
    assert all(c["energy"] <= b["energy"] - 0.14 for c, b in zip(calmer["phases"], base["phases"]))


# 5: rock and pop
def test_octave_errors_are_read_at_the_playlists_tempo():
    rock = [{"track_id": i, "playlist": "Rock", "bpm": b, "energy": -10, "danceability": 1.0}
            for i, b in enumerate([57.1, 80.0, 103.0, 110.0, 120.0, 132.0, 136.0, 160.0, 164.0, 206.9])]
    planner.add_energy_scores(rock)
    work = {t["bpm"]: t["bpm_work"] for t in rock}
    assert work[57.1] == pytest.approx(114.2) and work[206.9] == pytest.approx(103.45)
    assert work[160.0] == 160.0 and work[80.0] == 80.0                    # fast punk and a slow ballad stay
    a, b = _t(1, bpm=206.9, bpm_work=103.45), _t(2, bpm=104.0)
    t = planner.choose_transition(a, b, explore_allowed=False)
    assert t["technique"] in planner.NO_GRID                          # the grids are an octave apart
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.5}]}, [a, b])
    assert tracks[0]["bpm"] == 206.9                                      # the plan keeps the analysed tempo


def test_a_bbq_is_a_mild_arc_and_stays_in_its_genres():
    names = list(REAL)
    bbq = [p["energy"] for p in planner.keyword_event("rock and pop for a BBQ", names)["phases"]]
    low = [p["energy"] for p in planner.keyword_event("1 hour deep house dinner, keep it low", names)["phases"]]
    party = [p["energy"] for p in planner.keyword_event("house party", names)["phases"]]
    assert max(low) < max(bbq) < max(party) and bbq[1] > bbq[0] and bbq[1] > bbq[-1]
    assert planner.pick_shape("BBQ with friends, chill") == "flat-low"   # said chill: chill
    for seed in range(4):
        pool = _real_pool(seed)
        event, tracks = _evening(pool, "rock and pop for a BBQ", seed=seed)
        allowed = {n for p in event["phases"] for n in p["genres"] + p["also"]}
        assert allowed and all(t["playlist"] in allowed for t in tracks), (seed, [t["playlist"] for t in tracks])


# ── where a track is mixed out: a DJ's cut, not the whole song ───────────
def _long_track(breakdown_bar=None):
    """7 minutes at 2 s a bar: 16-bar intro, full energy after, phrases every 8 bars,
    analysed outro at bar 192; optional breakdown of 16 bars from `breakdown_bar`."""
    energy = [0.3] * 16 + [1.0] * 194
    if breakdown_bar:
        energy[breakdown_bar:breakdown_bar + 16] = [0.4] * 16
    return {"mix_in": 0.0, "mix_out": 384.0, "duration": 420.0, "intro_end": 32.0, "bar_seconds": 2.0,
            "phrases": [float(b * 2) for b in range(0, 210, 8)], "bar_energy": energy}


def test_a_track_is_cut_shorter_at_the_peak_than_in_the_warm_up():
    t = _long_track()
    _, calm = planner.mix_points(t, {"energy": 0.1})
    _, peak = planner.mix_points(t, {"energy": 0.9})
    assert peak < calm < 384.0                       # neither plays to the outro
    assert abs(peak - planner.play_target({"energy": 0.9})) <= 16
    assert abs(calm - planner.play_target({"energy": 0.1})) <= 16


def test_the_cut_prefers_the_start_of_a_breakdown():
    t = _long_track(breakdown_bar=104)               # 208 s; the peak target is about 198 s
    _, out = planner.mix_points(t, {"energy": 0.9})
    assert out == 208.0


def test_never_mixed_out_before_the_first_main_part():
    t = _long_track(breakdown_bar=48)                # a breakdown right after the intro
    _, out = planner.mix_points(t, {"energy": 1.0})
    assert out >= max(planner.MIN_PLAY_SECONDS, 32.0 + planner.MAIN_BARS * 2.0)


def test_a_short_track_plays_to_its_outro():
    t = {"mix_in": 0.0, "mix_out": 130.0, "intro_end": 16.0, "bar_seconds": 2.0,
         "phrases": [float(b * 2) for b in range(0, 72, 8)], "bar_energy": [1.0] * 72}
    assert planner.mix_points(t, {"energy": 1.0}) == (0.0, 130.0)


# ── loops: the outgoing's last groove bars looped under the mix ──────────
BAR = 240 / 124


def _grooving(breakdown_bar=120, energy=None, **extra):
    """200 bars at 124 BPM: 16-bar quiet intro, full groove after, phrases every 8
    bars, mixed out at bar 120, grid to bar 170; a 16-bar breakdown from
    `breakdown_bar` (None: no breakdown)."""
    if energy is None:
        energy = [0.3] * 16 + [1.0] * 184
        if breakdown_bar:
            energy[breakdown_bar:breakdown_bar + 16] = [0.4] * 16
    phrases = [0.5 + i * 8 * BAR for i in range(25)]
    return _t(1, duration=0.5 + 176 * BAR, mix_out=phrases[15], last_beat=0.5 + 170 * BAR,
              phrases=phrases, bar_energy=energy, **extra)


def _intro_in(bpm=124.5, camelot="9A", intro_bars=40, **extra):
    return _t(2, bpm=bpm, camelot=camelot, intro_end=0.5 + intro_bars * 240 / bpm, **extra)


class LoopFan(planner.NeutralLearner):
    """Picks a loop technique whenever one is offered."""
    def technique_score(self, technique, context=None):
        return 5.0 if technique in planner.LOOPS else 0.0


def test_a_breakdown_at_the_mix_start_gets_a_loop_blend():
    out = _grooving()
    t = planner.choose_transition(out, _intro_in(), explore_allowed=False)
    assert t["technique"] == "loop_blend" and t["loop_bars"] == 8
    assert t["start"] == round(out["mix_out"], 3) and t["bars"] == 32
    assert t["tempo"] == 124.0                                    # beat matched: the outgoing tempo
    assert t["start"] + t["bars"] * BAR <= out["last_beat"] + 0.01


def test_without_a_breakdown_the_usual_mix_leads_and_loop_bass_is_offered():
    out = _grooving(breakdown_bar=None)
    plain = planner.choose_transition(out, _intro_in(), explore_allowed=False, rng=_NoLead())
    assert plain["technique"] in ("blend", "bass_swap") and "loop_bars" not in plain
    looped = planner.choose_transition(out, _intro_in(), LoopFan(), explore_allowed=False)
    assert looped["technique"] in planner.LOOPS and looped["loop_bars"] in (4, 8)
    assert looped["technique"] == "loop_bass" or looped["bars"] >= 16


def test_loop_bass_comes_right_after_the_leader_when_the_intro_is_long_enough():
    seen = []

    class Recorder(planner.NeutralLearner):
        def technique_score(self, technique, context=None):
            seen.append(technique)
            return 0.0
    planner.choose_transition(_grooving(breakdown_bar=None), _intro_in(intro_bars=16), Recorder(), rng=_NoLead(),
                              explore_allowed=False)
    assert seen.index("loop_bass") == 1
    seen.clear()
    planner.choose_transition(_grooving(breakdown_bar=None), _intro_in(intro_bars=4), Recorder(), rng=_NoLead(),
                              explore_allowed=False)
    assert "loop_bass" not in seen[:2] and seen[-1] in planner.LOOPS


def test_no_loop_on_an_irregular_grid_before_the_mix():
    out = _with_grid(_grooving())
    clean = planner.choose_transition(out, _intro_in(), LoopFan(), explore_allowed=False)
    assert clean["technique"] in planner.LOOPS
    # extra beats 10-12 bars before every start: outside a blend's LEAD_BARS, inside the loop's glide
    extras = [p - k * BAR + h * BAR / 4 + 0.05 for p in out["phrases"] for k in (10, 11, 12) for h in range(4)]
    shaky = _with_grid(_grooving(), extras=[e for e in extras if e > 1])
    t = planner.choose_transition(shaky, _intro_in(), LoopFan(), explore_allowed=False)
    assert t["technique"] not in planner.LOOPS and "loop_bars" not in t


def test_no_loop_when_the_groove_is_too_quiet():
    quiet = _grooving(energy=[0.3] * 16 + [0.55] * 184)
    t = planner.choose_transition(quiet, _intro_in(), LoopFan(), explore_allowed=False)
    assert t["technique"] not in planner.LOOPS
    no_energy = {k: v for k, v in _grooving().items() if k != "bar_energy"}
    assert planner.choose_transition(no_energy, _intro_in(), LoopFan(), explore_allowed=False)["technique"] \
        not in planner.LOOPS


def test_a_short_groove_before_the_start_gets_a_four_bar_loop():
    energy = [0.3] * 16 + [1.0] * 184
    energy[111:115] = [0.0] * 4                 # the 8-bar region (111-118) is half silent, the last 4 are groove
    energy[120:136] = [0.4] * 16
    t = planner.choose_transition(_grooving(energy=energy), _intro_in(), explore_allowed=False)
    assert t["technique"] == "loop_blend" and t["loop_bars"] == 4


def test_a_loop_needs_the_outgoing_played_through_the_glide():
    out = _grooving()
    start = out["mix_out"]
    assert planner.loop_ok(out, start, 32, 8, play_from=start - 13 * BAR)
    assert not planner.loop_ok(out, start, 32, 8, play_from=start - 12 * BAR)
    assert planner.loop_ok(out, start, 32, 4, play_from=start - 9 * BAR)
    assert not planner.loop_ok(out, start, 32, 4, play_from=start - 8 * BAR)


def test_no_loop_across_a_tempo_gap_or_a_key_clash():
    out = _grooving()
    for inc in (_intro_in(bpm=128.5), _intro_in(camelot="2B"), _intro_in(bpm=124.5, conf=0.4)):
        t = planner.choose_transition(out, inc, LoopFan(), explore_allowed=False)
        assert t["technique"] not in planner.LOOPS and "loop_bars" not in t


def test_real_shaped_evenings_use_loops_only_where_they_can_be_built():
    rng = random.Random(3)
    pool = []
    for t in _real_pool():
        n = int(t["duration"] / t["bar_seconds"]) + 1
        intro = int(round((t["intro_end"] - t["mix_in"]) / t["bar_seconds"]))
        energy = [0.3] * intro + [rng.uniform(0.75, 1.05) for _ in range(n - intro)]
        for b in range(intro + 32, n - 16, 8):
            if rng.random() < 0.15:                                   # a breakdown now and then
                energy[b:b + 16] = [0.35] * 16
        pool.append({**t, "bar_energy": energy})
    by_id = {t["track_id"]: t for t in pool}
    techniques = []
    for text in ("2 hours house party, start chill, peak at midnight", "90 min techno, build up hard"):
        _, tracks = _evening(pool, text)
        for a, b in zip(tracks, tracks[1:]):
            tr, out = a["transition"], by_id[a["track_id"]]
            techniques.append(tr["technique"])
            assert ("loop_bars" in tr) == (tr["technique"] in planner.LOOPS)
            if tr["technique"] in planner.LOOPS:
                assert planner.loop_ok(out, a["mix_out"], tr["bars"], tr["loop_bars"], a["play_from"])
                assert a["mix_out"] + tr["bars"] * out["bar_seconds"] <= planner.grid_end(out) + 0.05
    assert any(t in planner.LOOPS for t in techniques)
    assert sum(t in planner.LOOPS for t in techniques) / len(techniques) < 0.6    # one option, not the only one



class _NoLead:
    """An rng whose draws never let loop_bass lead (its share is a random 25%)."""
    def random(self):
        return 0.99

    def choice(self, seq):
        return seq[0]


class _Lead(_NoLead):
    def random(self):
        return 0.0


def test_loop_bass_leads_a_share_of_the_time_when_no_breakdown_asks_for_the_loop_blend():
    out, inc = _grooving(breakdown_bar=None), _intro_in(intro_bars=16)
    led = planner.choose_transition(out, inc, explore_allowed=False, rng=_Lead())
    assert led["technique"] == "loop_bass" and led["loop_bars"] in (4, 8)
    not_led = planner.choose_transition(out, inc, explore_allowed=False, rng=_NoLead())
    assert not_led["technique"] != "loop_bass"


# ── hard / industrial techno: fast mixing ────────────────────────────────
def test_hard_phases_are_marked_from_their_playlists_or_the_words():
    ev = {"phases": [{"name": "warm up", "energy": 0.3, "genres": ["Deep house"]},
                     {"name": "peak", "energy": 0.9, "genres": ["Hard_techno_Industrial"]}]}
    planner.mark_hard_phases(ev, "chill start then hard techno")
    assert [p["hard"] for p in ev["phases"]] == [False, True]
    ev = {"phases": [{"name": "all night", "energy": 0.8, "genres": ["Techno"]}]}
    assert planner.mark_hard_phases(ev, "industrial warehouse rave")["phases"][0]["hard"] is True
    # an `also` playlist ("house" also finds "Zware Techno House") does not make a house dinner hard
    ev = {"phases": [{"name": "main", "energy": 0.3, "genres": ["House music"], "also": ["Zware Techno House"]}]}
    assert planner.mark_hard_phases(ev, "deep house dinner")["phases"][0]["hard"] is False


def test_a_hard_phase_plays_tracks_short():
    t = _long_track()
    _, out = planner.mix_points(t, {"energy": 0.9, "hard": True})
    assert out <= 140 and out >= planner.MIN_PLAY_HARD_SECONDS
    _, normal = planner.mix_points(t, {"energy": 0.9})
    assert normal > out


def test_a_hard_phase_chops_matched_tracks():
    out, inc = _grooving(breakdown_bar=None), _intro_in(intro_bars=16)
    # fixed seeds, so every run checks the same mixes; the 2 or 3 % spinbacks (rulebook.HARD_SPINBACK_SHARE) are
    # meant, and once failed this test at random
    seen = set()
    for seed in range(60):
        t = planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=random.Random(seed))
        assert t["technique"] in ("chop", "bass_swap", "cut", "spinback") and t["bars"] <= 16
        seen.add(t["technique"])
    assert {"chop", "cut", "spinback"} <= seen
    # the rule's first move; a cut on the phrase leads now and then (rulebook.HARD_CUT_SHARE, from pro sets)
    keep = random.Random(5)
    keep.random = lambda: 0.99
    assert planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=keep)["technique"] == "chop"
    cut = random.Random(5)
    cut.random = lambda: 0.0
    assert planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=cut)["technique"] == "cut"


def test_a_hard_phase_never_cuts_first_in_a_clean_set(clean_set):
    out, inc = _grooving(breakdown_bar=None), _intro_in(intro_bars=16)
    t = planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=random.Random(1))
    assert t["technique"] in planner.BEAT_MATCHED and t["technique"] != "chop"
    # over many rolls it stays a beat-matched hand-off, never a cut (the default style cuts first now and then:
    # test_a_hard_phase_chops_matched_tracks)
    picks = [planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=random.Random(s))
             for s in range(60)]
    assert all(p["technique"] != "cut" for p in picks)
    assert sum(p["technique"] in planner.BEAT_MATCHED for p in picks) >= 0.9 * len(picks)
    # no roll of the dice puts a cut first (rulebook.CLEAN_HARD_CUT_SHARE 0; the default style's is 0.3,
    # from the pro sets)
    for roll in (0.99, 0.0):
        r = random.Random(5)
        r.random = lambda roll=roll: roll
        assert planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=r)["technique"] != "cut"


# ── set flow: the order is a path a DJ can beat-match ────────────────────
def test_tempo_steps_are_small_and_keys_move_round_the_wheel():
    steps = [planner.tempo_step_score(g) for g in (0.5, 1.5, 2.5, 4, 5.5, 8, 15)]
    assert steps == sorted(steps, reverse=True) and steps[2] > 0 > steps[3]
    assert planner.tempo_step_score(15, switching=True) > planner.tempo_step_score(15)
    # hard techno keeps its tempo steady: a small step gains more, a 4 % step costs more
    assert planner.tempo_step_score(1, hard=True) > planner.tempo_step_score(1)
    assert planner.tempo_step_score(4, hard=True) < planner.tempo_step_score(4)
    h = planner.harmonic_score
    assert h("8A", "8A") >= h("8A", "9A") == h("8A", "7A") > h("8A", "8B") > 0
    assert 0 > h("8A", "10A") == h("8A", "9B") > h("8A", "3A")       # boost / diagonal: a little, a clash: much
    assert h(None, "8A") == 0 and h("3A", "11A") < -1                 # 127 bpm 3A -> 121 bpm 11A: never again
    # the tempo rides one way; a wobble up and down costs
    a, b = _t(1, bpm=124.0), _t(2, bpm=127.0)
    up, down = _t(3, bpm=130.0), _t(4, bpm=124.0)
    n = planner.NeutralLearner()
    assert planner.mix_score(b, up, n, before=a) > planner.mix_score(b, down, n, before=a)


def test_house_evenings_are_beat_matched_from_start_to_end():
    for text in ("2 hours house party", "deep house dinner 90 minutes"):
        for seed in range(3):
            pool = _real_pool(seed + 19)
            by_id = {t["track_id"]: t for t in pool}
            _, tracks = _evening(pool, text, seed=seed)
            pairs = list(zip(tracks, tracks[1:]))
            matched = sum(a["transition"]["technique"] in planner.BEAT_MATCHED for a, _ in pairs)
            assert matched / len(pairs) >= 0.9, (text, seed, matched, len(pairs))       # was 0.74-0.96
            steps = [planner.tempo_gap(planner.work_bpm(by_id[a["track_id"]]), planner.work_bpm(by_id[b["track_id"]]))
                     for a, b in pairs]
            assert max(steps) <= 6, (text, seed, max(steps))                            # was up to 7.7


def test_a_track_with_untrusted_downbeats_waits_for_the_others(monkeypatch):
    # the slow arc this pool was sized for (a 30 min set now starts near the peak: B2 front density)
    monkeypatch.setattr(planner, "SHORT_SET_MINUTES", 0)
    pool = _real_pool()
    disco = [t for t in pool if t["playlist"] == "Disco funky jazzy groove house"]
    unsure = {t["track_id"] for t in disco[::2]}
    for t in disco:
        t["downbeat_confidence"] = 0.3 if t["track_id"] in unsure else 0.9
    _, tracks = _evening(pool, "disco funky 30 min")
    assert len(tracks) >= 5 and not unsure & {t["track_id"] for t in tracks}


def test_the_path_is_polished_where_the_search_could_not_see_ahead():
    event = {"phases": [{"name": "main", "minutes": 30, "energy": 0.5, "genres": ["House"], "also": [],
                         "bpm": (118, 135)}]}
    seq = [_t(i + 1, bpm=bpm, camelot=key) for i, (bpm, key) in
           enumerate([(124.0, "8A"), (131.0, "8A"), (124.5, "8A"), (125.0, "9A"), (130.5, "9A")])]
    zero = {t["track_id"]: 0.0 for t in seq}
    out = planner.refine_path(event, seq, [0] * len(seq), lambda i: zero, planner.NeutralLearner(), {}, seq)
    gaps = [planner.tempo_gap(a["bpm"], b["bpm"]) for a, b in zip(out, out[1:])]
    assert sorted(t["track_id"] for t in out) == [1, 2, 3, 4, 5] and max(gaps) <= 4.5, gaps
    kept = planner.refine_path(event, seq, [0] * len(seq), lambda i: zero, planner.NeutralLearner(), {}, seq,
                               keep_first=True)
    assert kept[0] is seq[0]


# ── what the request asks for: genres, occasions, moods (occasions.py) ───
WIDE = list(REAL) + ["Jazz classics", "Classical piano and orchestra", "Country roads", "Reggaeton hits",
                     "Soul and Motown", "Ambient sleep", "Afrobeats", "Acoustic covers", "Metal", "Trance anthems"]


def _styles_of(event, key="genres"):
    from dj import occasions
    return {occasions.playlist_style(p) for ph in event["phases"] for p in ph[key]}


# (text, styles the phases' main playlists may have, a style that must be among them)
REQUESTS = [
    # the user's real requests
    ("BBQ with friends, chill start, peak around 23:00", {"disco", "house"}, "disco"),
    ("deep house sunset", {"deep_house"}, "deep_house"),
    ("peak with techno, hard", {"techno", "hard_techno"}, "techno"),
    ("afternoon coding lets go disco funky for 1h uptempo fun songs", {"disco"}, "disco"),
    ("techno warehouse 2 hours", {"techno", "hard_techno"}, "techno"),
    ("industrial hard techno fast mixing 1 hour", {"hard_techno"}, "hard_techno"),
    # genres named, English and Dutch
    ("hip hop party", {"hiphop"}, "hiphop"),
    ("sunday morning jazz 1h", {"jazz"}, "jazz"),
    ("classical dinner 90 min", {"classical"}, "classical"),
    ("klassieke muziek bij het diner", {"classical"}, "classical"),
    ("reggaeton pool party", {"latin"}, "latin"),
    ("country road trip", {"country"}, "country"),
    ("drum and bass 1 hour", {"dnb"}, "dnb"),
    ("lo-fi beats to study to", {"lofi"}, "lofi"),
    ("trance night", {"trance"}, "trance"),
    ("metal en rock voor in de garage", {"metal", "rock"}, "rock"),
    ("soul en motown voor een zondag", {"soul"}, "soul"),
    ("afrobeats summer party", {"afro"}, "afro"),
    ("ambient for sleeping", {"ambient"}, "ambient"),
    ("gabber feestje", {"hardcore", "hard_techno"}, "hard_techno"),      # no gabber playlist: the closest style
    # occasions, no genre
    ("dinner party for 8 people", {"jazz", "soul"}, "jazz"),
    ("etentje met vrienden", {"jazz", "soul"}, "jazz"),
    ("workout", {"house", "hiphop"}, "house"),
    ("gym session 45 min", {"house", "hiphop"}, "house"),
    ("hardlopen 30 minuten", {"dnb", "house"}, "dnb"),
    ("yoga class", {"ambient", "downtempo", "classical", "lofi"}, "ambient"),     # lofi: the downtempo stand-in
    ("sauna avond", {"ambient", "downtempo", "classical", "lofi"}, "ambient"),
    ("road trip to france", {"rock", "pop"}, "rock"),
    ("wedding party", {"pop", "disco"}, "pop"),
    ("bruiloft", {"pop", "disco"}, "pop"),
    ("verjaardag van mijn moeder, gezellig", {"pop", "disco"}, "pop"),
    ("kids party", {"pop", "disco"}, "pop"),
    ("christmas dinner", {"jazz", "soul"}, "soul"),
    ("new years eve party", {"pop", "house"}, "pop"),
    ("warehouse rave all night", {"techno", "hard_techno"}, "techno"),
    ("afterparty till late", {"techno", "deep_house"}, "techno"),
    ("coding focus session", {"deep_house", "lofi"}, "deep_house"),
    ("schoonmaken op zaterdag", {"pop", "disco"}, "pop"),
    ("cocktail bar background", {"deep_house", "downtempo", "lofi"}, "deep_house"),
    ("rainy sunday morning coffee", {"jazz", "soul"}, "jazz"),
    ("beach party", {"deep_house", "latin"}, "deep_house"),
    ("sunset drinks", {"deep_house", "downtempo", "lofi"}, "deep_house"),
    ("80s night", {"pop", "disco"}, "pop"),
    ("90s throwback party", {"trance", "pop", "hiphop", "house", "disco"}, "pop"),
    ("romantic date night", {"soul", "jazz"}, "soul"),
    ("dark late night", {"techno", "hard_techno", "deep_house"}, "techno"),
    ("trippy", {"techno", "trance"}, "techno"),
    # adversarial: a genre with a contradictory occasion: the genre wins
    ("techno dinner", {"techno", "hard_techno"}, "techno"),
    ("jazz rave", {"jazz"}, "jazz"),
    ("hip hop yoga", {"hiphop"}, "hiphop"),
]


@pytest.mark.parametrize("text,allowed,must", REQUESTS)
def test_requests_get_the_styles_a_dj_would_play(text, allowed, must):
    event = planner.keyword_event(text, WIDE)
    styles = _styles_of(event)
    assert must in styles and styles <= allowed, (text, styles)
    # never a style from the other end of the room, not even as a welcome extra
    wider = styles | _styles_of(event, "also")
    if must in ("techno", "hard_techno", "hardcore"):
        assert not wider & {"jazz", "classical", "ambient", "soul", "acoustic", "country"}, (text, wider)
    if must in ("jazz", "classical", "ambient", "soul", "acoustic"):
        assert not wider & {"techno", "hard_techno", "hardcore", "dnb", "metal"}, (text, wider)


def test_unknown_words_and_empty_text_still_give_a_plan_with_no_genre_limit():
    for text in ("", "zxqv blorp", "something nice"):
        event = planner.keyword_event(text, WIDE)
        assert event["phases"] and all(not p["genres"] for p in event["phases"])
    mixed = planner.keyword_event("mixed genre party 2h", WIDE)
    assert all(not p["genres"] for p in mixed["phases"]) and mixed["notes"]


def test_unknown_words_and_empty_text_still_give_a_plan_with_no_genre_limit_in_a_clean_set(clean_set):
    for text in ("", "zxqv blorp", "something nice"):
        event = planner.keyword_event(text, WIDE)
        assert event["phases"] and all(not p["genres"] for p in event["phases"])
    mixed = planner.keyword_event("mixed genre party 2h", WIDE)
    assert len(_styles_of(mixed)) >= 4 and all(p["genres"] for p in mixed["phases"]) and mixed["notes"]


CHAPTER_LISTS = {"Bossa jazz": 110, "Late downtempo soul": 95, "Rock and metal": 150,
                 "Hiphop and Rap": 94, "Pop hits": 118, "Nu disco": 120, "Funky disco house": 126,
                 "Deep house grooves": 130, "Techno": 142, "Eurodance trance": 148, "DNB": 174}
CHAPTER_BPMS = {name: [bpm + k % 5 for k in range(20)] for name, bpm in CHAPTER_LISTS.items()}


def _chapters_of(event):
    return [p.get("chapter") for p in event["phases"]]


@pytest.mark.parametrize("text", ["do a random mix diffrent genres 1h", "different genres 1 hour", "a bit of everything 1h",
                                  "random mix 1 hour", "van alles 1 uur", "surprise me 1h"])
def test_different_genres_are_played_in_chapters(text, clean_set):
    """The listener, 2026-12-26: "do a random mix diffrent genres 1h" gave 19 house and techno records."""
    event = planner.keyword_event(text, list(CHAPTER_LISTS), bpms=CHAPTER_BPMS, rng=random.Random(3))
    names = _chapters_of(event)
    assert len(names) == len(set(names)) == 5 and None not in names
    assert all(p["genres"] and {planner.occasions.chapter_name(g) for g in p["genres"]} == {p["chapter"]} for p in event["phases"])
    order = [c for c, _, _ in planner.occasions.CHAPTERS]
    assert names == sorted(names, key=order.index)                                    # calm to wild ...
    assert sum(c in ("techno", "trance", "drum and bass", "hardcore") for c in names) == 1     # ... one hard genre at most
    energies = [p["energy"] for p in event["phases"]]
    assert energies == sorted(energies) and sum(p["minutes"] for p in event["phases"]) == pytest.approx(60, abs=1)


def test_two_mixed_requests_draw_other_genres_and_a_dinner_draws_no_hard_ones(clean_set):
    draws = {tuple(_chapters_of(planner.keyword_event("different genres 1h", list(CHAPTER_LISTS), bpms=CHAPTER_BPMS,
                                                      rng=random.Random(k)))) for k in range(8)}
    assert len(draws) >= 5
    for k in range(8):
        calm = _chapters_of(planner.keyword_event("dinner with different genres 1h", list(CHAPTER_LISTS), bpms=CHAPTER_BPMS,
                                                  rng=random.Random(k)))
        assert not set(calm) & {"techno", "trance", "drum and bass", "hardcore", "rock"}
    # a genre with too few records to carry a chapter sits out
    thin = {**CHAPTER_BPMS, "DNB": [174, 175, 176], "Bossa jazz": [110]}
    assert all(not {"drum and bass", "jazz"} & set(_chapters_of(planner.keyword_event(
        "different genres 2h", list(CHAPTER_LISTS), bpms=thin, rng=random.Random(k)))) for k in range(5))


def test_a_mix_of_named_genres_plays_those_and_one_genre_stays_one_genre(clean_set):
    event = planner.keyword_event("random mix of hip hop, rock and drum and bass 1h", list(CHAPTER_LISTS), bpms=CHAPTER_BPMS)
    assert _chapters_of(event) == ["hip hop", "rock", "drum and bass"]
    disco = planner.keyword_event("random mix of hip hop, rock and disco 1h", list(CHAPTER_LISTS), bpms=CHAPTER_BPMS)
    assert _chapters_of(disco) == ["hip hop", "rock", "disco"]          # the disco house list brings no house chapter
    for text in ("random techno set 1h", "techno 1h", "hip hop then techno mix of genres", "mixed crowd party"):
        assert set(_chapters_of(planner.keyword_event(text, list(CHAPTER_LISTS), bpms=CHAPTER_BPMS))) == {None}, text


def test_a_nudge_in_a_chapter_set_never_opens_a_chapter_to_everything(clean_set):
    event = planner.keyword_event("mix of genres: hip hop, rock and techno 1h", list(CHAPTER_LISTS), bpms=CHAPTER_BPMS)
    nudged = planner.apply_nudge(event, "no more rock", list(CHAPTER_LISTS), CHAPTER_BPMS)
    assert [p["chapter"] for p in nudged["phases"]] == ["hip hop", "techno", "techno"]
    assert all(p["genres"] and "Rock and metal" not in p["genres"] for p in nudged["phases"])


def test_each_chapter_draws_its_own_records_and_rests_the_heard_ones():
    pool = [{"track_id": k, "playlist": "Bossa jazz"} for k in range(24)] + \
           [{"track_id": 100 + k, "playlist": "House music"} for k in range(5)]
    event = {"phases": [{"chapter": "jazz", "genres": ["Bossa jazz"], "minutes": 12}]}
    ids = lambda seed, recent=None, keep=(): {t["track_id"] for t in planner.draw_chapters(
        event, pool, recent or {}, set(keep), random.Random(seed))}
    assert len(ids(1)) == 12 + 5 and ids(1) != ids(2)                          # half the playlist, the rest untouched
    long = {"phases": [dict(event["phases"][0], minutes=17)]}
    assert len(planner.draw_chapters(long, pool, {}, set(), random.Random(1))) == 22 + 5       # a longer chapter draws more
    heard = {k: 1000.0 + k for k in range(10)}
    back = [len(ids(k, heard) & set(heard)) for k in range(40)]
    assert sum(back) / 40 < 3 and len({frozenset(ids(k, heard)) for k in range(40)}) > 30      # heard ones rest, still a draw
    assert all(3 in ids(k, heard, keep=[3]) for k in range(10))                                # this set's own stays


def test_a_genre_change_rings_out_and_never_drops_in(monkeypatch):
    monkeypatch.setenv("DJ_SET_STYLE", "clean")
    def record(track_id, bpm, playlist, n=160):
        bar = 240 / bpm
        return {"track_id": track_id, "bpm": bpm, "camelot": "8A", "downbeat_confidence": 0.9, "bar_seconds": bar,
                "duration": n * bar + 2, "mix_in": 0.0, "mix_out": (n - 8) * bar, "intro_end": 0.0, "energy01": 0.6,
                "playlist": playlist, "artist": f"a{track_id}", "title": f"t{track_id}", "bar_energy": [1.0] * n,
                "downbeats": [k * bar for k in range(n)], "phrases": [k * bar for k in range(0, n, 8)], "last_beat": n * bar}
    out, inc = record(1, 128.0, "Deep house grooves"), record(2, 185.0, "Hardcore and gabber")
    t = planner.choose_transition(out, inc, planner.NeutralLearner(), random.Random(0), phase="house", phase_energy=0.8, change=True)
    assert t["technique"] in ("reverb_wash", "echo_throw")
    assert planner.critic.CLEAN_EXIT_NOTE not in ((t.get("critic") or {}).get("notes") or [])
    inside = planner.choose_transition(out, inc, planner.NeutralLearner(), random.Random(0), phase="house", phase_energy=0.8)
    assert planner.critic.CLEAN_EXIT_NOTE in inside["critic"]["notes"]         # inside a genre it stays a fault


def test_repairs_keep_the_chapters_whole():
    event = {"phases": [{"chapter": "hip hop", "genres": ["Hiphop and Rap"]}, {"chapter": "techno", "genres": ["Techno"]}]}
    a, b, c, d = ({"playlist": p} for p in ("Hiphop and Rap", "Hiphop and Rap", "Techno", "Techno"))
    assert planner._chapters_kept(event, [a, b, c, d], [b, a, d, c]) and planner._chapters_kept(event, [a, b, c, d], [a, c, d])
    assert not planner._chapters_kept(event, [a, b, c, d], [a, c, b, d])          # swapped across the edge
    assert not planner._chapters_kept(event, [a, b, c, d], [a, b])                # a genre gone
    assert planner._chapters_kept({"phases": [{"genres": ["Techno"]}]}, [a, c], [c, a])     # any other set: no rule


def test_placements_put_a_genre_where_it_was_asked():
    event = planner.keyword_event("chill start, then house, peak with techno", WIDE)
    peak = [p for p in event["phases"] if p["name"].startswith("peak")]
    rest = [p for p in event["phases"] if not p["name"].startswith("peak")]
    assert all({planner.occasions.playlist_style(g) for g in p["genres"]} <= {"techno", "hard_techno"} for p in peak)
    assert all("Techno" not in p["genres"] for p in rest) and rest[0]["genres"]
    pre = planner.keyword_event("house party 1h pre party to a hard techno event", WIDE)
    assert "Zware Techno House" in pre["phases"][-1]["genres"] and "House music" in pre["phases"][0]["genres"]
    after = planner.keyword_event("went to a house event during the day well prep doing a small afterparty till "
                                  "the late hours now expecting high bpm firt hour fading out in to dark melancholic "
                                  "techno", WIDE)
    assert "Techno" in after["phases"][-1]["genres"] and "House music" not in after["phases"][0]["genres"]


def test_deep_house_asks_the_deep_playlists_first_and_never_hard_techno():
    event = planner.keyword_event("deep house sunset", WIDE)
    for p in event["phases"]:
        assert set(p["genres"]) == {"EDX house deep phonk"} and "Zware Techno House" not in p["also"]
    assert "Disco funky jazzy groove house" in event["phases"][0]["also"]


def test_a_set_stays_in_its_styles_and_ends_early_rather_than_play_wrong_music():
    pool = _real_pool()
    for t in pool:
        if t["playlist"] == "lo-fi hip-hop downtempo and chillout Ish":
            t["playlist"] = "Classical piano and orchestra"         # 4 classical records only
    event, tracks = _evening(pool, "classical dinner 90 min")
    allowed = {"classical", "ambient", "downtempo", "acoustic"}
    assert all(planner.occasions.playlist_style(t["playlist"]) in allowed for t in tracks)
    assert len(tracks) <= 4
    event, tracks = _evening(pool, "techno warehouse 2 hours")
    assert all(planner.occasions.playlist_style(t["playlist"]) in {"techno", "hard_techno", "house", "trance",
                                                                   "deep_house"} for t in tracks)


def test_the_llm_is_told_the_neighbours_and_the_occasions():
    prompt = planner.event_prompt("bbq with friends", WIDE)
    assert "bbq: disco" in prompt and "techno: hard_techno" in prompt and "Zware Techno House" in prompt
    reply = json.dumps({"title": "x", "minutes": 60, "phases": [{"name": "a", "minutes": 60, "energy": 0.5,
                                                                 "genres": []}]})
    event = planner.parse_event("bbq with friends", WIDE, llm=("u", "m"), ask=lambda *a, **k: reply)
    assert event["source"] == "llm" and _styles_of(event) == {"disco", "house"}


def test_steady_bars_around_the_mix_stand_in_for_a_low_confidence():
    """Techno analyses average 0.56 downbeat confidence; many sit under 0.5 and got
    no beat-matched mix at all. Where the bars around the mix are steady, a medium
    mix is safe; the 64-bar blends still ask for the track-wide confidence."""
    bar = 240 / 128
    downs = [0.5 + k * bar for k in range(200)]
    out = _t(1, bpm=128.0, conf=0.35, playlist="House", downbeats=downs)
    inc = _t(2, bpm=128.0, conf=0.35, playlist="House", downbeats=downs)
    t = planner.choose_transition(out, inc, explore_allowed=False)
    assert t["technique"] in planner.BEAT_MATCHED and t["bars"] <= 16
    wobbly = [d + (0.4 if k % 3 == 0 else 0.0) for k, d in enumerate(downs)]
    t = planner.choose_transition({**out, "downbeats": wobbly}, inc, explore_allowed=False)
    assert t["technique"] not in planner.BEAT_MATCHED
    assert not planner.downbeats_regular({"bar_seconds": bar}, 0, 100)


def test_exploration_skips_key_clashes_and_stays_near_the_rule():
    out, inc = _t(1), _t(2, bpm=125)
    rule = planner.choose_transition(out, inc, Fancy(), explore_allowed=False)
    seen = set()
    for seed in range(40):
        t = planner.choose_transition(out, inc, Fancy(), rng=random.Random(seed))
        if t["explore"]:
            seen.add((t["technique"], t["bars"]))
    assert seen and len(seen) <= planner.EXPLORE_NEAR and (rule["technique"], rule["bars"]) not in seen
    clash = _t(2, bpm=125, camelot="2B")
    assert not any(planner.choose_transition(out, clash, Fancy(), rng=random.Random(s))["explore"] for s in range(20))


def test_current_only_pool_leaves_out_older_analyses(tmp_path, monkeypatch):
    """DJ_POOL_CURRENT_ONLY: tracks analysed by an older ANALYSIS_VERSION stay out of the pool
    (the listener 2026-12-21: only suggest music analysed by the latest version); off by default."""
    lib, store_path = _make_library(tmp_path)
    everyone = {t["track_id"] for t in planner.load_pool(lib, store_path, current_only=False)}
    assert len(everyone) > 2
    old = sorted(everyone)[:2]
    conn = sqlite3.connect(store_path)
    conn.execute("UPDATE analysis SET version = ?", (planner.ANALYSIS_VERSION,))
    conn.executemany("UPDATE analysis SET version = ? WHERE track_id = ?",
                     [(planner.ANALYSIS_VERSION - 1, i) for i in old])
    conn.commit()
    conn.close()
    monkeypatch.delenv("DJ_POOL_CURRENT_ONLY", raising=False)
    assert {t["track_id"] for t in planner.load_pool(lib, store_path)} == everyone
    monkeypatch.setenv("DJ_POOL_CURRENT_ONLY", "on")
    assert {t["track_id"] for t in planner.load_pool(lib, store_path)} == everyone - set(old)


# ── the front of a set (B2, the listener 2026-12-21: "techno set 1h go loco" opened with three plain bass swaps) ──
def test_peak_requests_start_hot():
    names = list(REAL)
    shape = lambda text, **kw: planner.keyword_event(text, names, **kw)
    for text in ("techno set 1h go loco", "banging techno 2h", "hard techno rave 1h", "hip hop party 1h",
                 "techno 1h", "go crazy with dnb 90 min"):
        ev = shape(text)
        assert ev["shape"] == ("short" if text == "techno 1h" else "peak-start"), text
        assert ev["phases"][0]["energy"] >= 0.6 and ev["phases"][0]["minutes"] <= 0.1 * ev["minutes"] + 0.01, text
        assert max(p["energy"] for p in ev["phases"]) >= (0.8 if text == "techno 1h" else 0.85), text
    assert shape("techno rave 3h")["shape"] == "hot-arc"
    for text, want in (("techno warehouse 2h", "arc"), ("techno", "arc"), ("deep house dinner 90 min", "flat-low"),
                       ("2 hours house party, start chill, peak at midnight", "arc"), ("chill 1h", "flat-low"),
                       ("90 min techno, build up hard", "rising-hard"), ("warm up 30 min for a DNB set", "warm-up")):
        assert shape(text)["shape"] == want, text


def test_techno_varies_its_everyday_move():
    """The everyday move (a techno bass swap) is not the third mix in a row at the same length outside
    calm phases; a calm set keeps its habit (no cost there)."""
    pool = _real_pool()
    runs = []
    for seed in range(6):
        _, tracks = _evening(pool, "techno set 1h go loco", seed=seed)
        best = run = 0
        prev = None
        for t in tracks[:-1]:
            key = (t["transition"]["technique"], t["transition"]["bars"])
            run = run + 1 if key == prev else 1
            prev, best = key, max(best, run)
        runs.append(best)
    assert max(runs) <= 2, runs


def test_vary_runs_breaks_runs_without_new_level_faults():
    """A run of three same moves in a lively phase is found, and the swap repair never adds a level fault
    or loses more than VARY_SLACK of the set's critic score; the windowed rebuild equals a full rebuild
    where it rejoins the old set."""
    fake = [{"set_time": 60.0 * k, "transition": {"technique": "cut", "bars": 1}} for k in range(5)] + [{"set_time": 300.0}]
    event = {"phases": [{"name": "peak", "minutes": 60, "energy": 0.9}]}
    assert planner._runs(event, fake) == [2, 3, 4]
    calm = {"phases": [{"name": "easy", "minutes": 60, "energy": 0.3}]}
    assert planner._runs(calm, fake) == []
    pool = _real_pool()
    names = sorted({t["playlist"] for t in pool})
    for seed in range(3):
        ev = planner.keyword_event("hard techno 1h go loco", names, bpms=planner.library_bpms(pool))
        rng = random.Random(seed)
        seq = planner.order_tracks(ev, pool, None, rng)
        tracks = planner.build_plan(ev, seq, None, random.Random(seed))
        seq2, after = planner.vary_runs(ev, seq, tracks, None, seed)
        assert sorted(t["track_id"] for t in seq2) == sorted(t["track_id"] for t in seq)
        b, a = planner._plan_verdict(tracks), planner._plan_verdict(after)
        assert a[0] <= b[0] and a[1] >= b[1] - planner.VARY_SLACK * planner.VARY_TRIES
        assert len(planner._runs(ev, after)) <= len(planner._runs(ev, tracks))
        assert [t["track_id"] for t in after] == [t["track_id"] for t in seq2]


def test_mend_levels_never_adds_faults_or_runs():
    """The level repair swaps tracks (or leaves one out, the set still on time) only when the set gets fewer
    level faults and no more same-move runs (B2: hip hop party holes late in a short set)."""
    pool = _real_pool()
    names = sorted({t["playlist"] for t in pool})
    for text in ("hip hop party 1h", "hard techno 1h go loco"):
        for seed in range(2):
            ev = planner.keyword_event(text, names, bpms=planner.library_bpms(pool))
            seq = planner.order_tracks(ev, pool, None, random.Random(seed))
            tracks = planner.build_plan(ev, seq, None, random.Random(seed))
            seq2, after = planner.mend_levels(ev, seq, tracks, None, seed)
            ids, ids2 = [t["track_id"] for t in seq], [t["track_id"] for t in seq2]
            assert set(ids2) <= set(ids) and len(ids2) == len(set(ids2)) and len(ids2) >= len(ids) - planner.LEVEL_TRIES
            if len(ids2) < len(ids):         # a record left out: the set still ends on time
                assert planner._set_end(after) >= ev["minutes"] * 60 - planner.SHORT_SET_SECONDS - planner.LEVEL_DROP_SLACK
            assert [t["track_id"] for t in after] == [t["track_id"] for t in seq2]
            assert planner._plan_verdict(after)[0] <= planner._plan_verdict(tracks)[0]
            assert len(planner._runs(ev, after)) <= len(planner._runs(ev, tracks)) + (len(ids) - len(ids2))
            assert planner._faulted_at(after) == [i for i, t in enumerate(after[:-1]) if planner._level_faulted(
                ((t.get("transition") or {}).get("critic") or {}).get("notes") or [])]


def test_one_song_kept_as_two_files_plays_once():
    """B2 (critic dump 12-21: Buckshot Roulette twice in an hour): a record the library holds twice (another
    file id, same artist and title) is played once per set."""
    pool = _real_pool()
    twins = []
    for k, t in enumerate(pool[:: max(1, len(pool) // 40)]):
        twin = dict(t, track_id=100000 + k, title=" " + str(t["title"]).upper() + " ")
        twins.append(twin)
    pool2 = pool + twins
    names = sorted({t["playlist"] for t in pool2})
    for text in ("techno set 2h go loco", "hip hop party 1h"):
        ev = planner.keyword_event(text, names, bpms=planner.library_bpms(pool2))
        seq = planner.order_tracks(ev, pool2, None, random.Random(3))
        songs = [planner._song(t) for t in seq]
        assert len(songs) == len(set(songs)), text
    assert planner._song({"track_id": 1, "title": ""}) != planner._song({"track_id": 2, "title": ""})


def test_a_peak_request_mixes_early_and_by_the_measured_lengths():
    """B2 (critic 12-21: first mix at 3.7 min, every overlap 16 bars): a peak request's opening record
    starts late enough that the first mix comes at about FIRST_MIX_SECONDS; techno at the peak never plays
    one length (4+ bars) three times in a row and cuts about as often as the measured share."""
    pool = _real_pool()
    for seed in range(3):
        ev, tracks = _evening(pool, "techno set 1h go loco", seed=seed)
        first = tracks[0]
        assert float(first["mix_out"]) - float(first["play_from"]) <= planner.FIRST_MIX_SECONDS + 60, seed
        bars = [t["transition"]["bars"] for t in tracks[:-1]]
        assert not any(b >= 4 and bars[k - 1] == bars[k - 2] == b for k, b in enumerate(bars) if k >= 2), bars
    calm = _evening(pool, "deep house dinner 90 minutes", seed=0)[1]
    assert float(calm[0]["mix_out"]) - float(calm[0]["play_from"]) > planner.FIRST_MIX_SECONDS + 60
    assert planner._length_bucket(1) == 1 and planner._length_bucket(24) == 32
    assert planner._length_ref("hard_techno", {"bpm": 175}, {"bpm": 172}) is planner.LENGTH_SHARES["hardcore"]


def test_a_set_opens_on_its_first_record_from_the_start(tmp_path, monkeypatch, clean_set):
    """The listener 12-23 ("you are also starting your dj set half way a song"): the opening record played from
    98.4 s / 47.2 s (a groove phrase picked so the first mix came at 2 min). A set opens like a DJ opens it:
    the first record from second 0, in the quick head plan and in the full plan that follows it (played =
    the opener, so the swap keeps the record where it is: same track, same start); a hot start still
    mixes into the second record at about FIRST_MIX_SECONDS (test_a_peak_request_mixes_early...). A re-plan later in the set keeps the playing
    record's entry (not 0: it was mixed into)."""
    monkeypatch.delenv("DJ_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DJ_LLM_MODEL", raising=False)
    lib, store = _make_library(tmp_path, per_playlist=40)
    _lock_grids(store)
    for text in ("techno set 1h go loco", "trance set 30 min", "deep house dinner", "house session 30min"):
        head = planner.plan(text, lib, store, llm=False, seed=5, head=3)
        assert head["tracks"][0]["play_from"] == 0.0, (text, head["tracks"][0]["play_from"])
        full = planner.plan(text, lib, store, llm=False, seed=6, played=[head["tracks"][0]["track_id"]],
                            previous=head["event"])
        a, b = head["tracks"][0], full["tracks"][0]
        assert b["track_id"] == a["track_id"] and b["play_from"] == 0.0 and b["set_time"] == 0, (text, b)
    later = planner.plan("techno set 1h go loco", lib, store, llm=False, seed=7,
                         played=[t["track_id"] for t in full["tracks"][:3]], previous=full["event"])
    assert later["tracks"][0]["set_time"] > 0
    pool = _real_pool()
    for seed in range(3):
        for text in ("techno set 1h go loco", "deep house dinner 90 minutes", "trance set 30 min"):
            assert _evening(pool, text, seed=seed)[1][0]["play_from"] == 0.0, (text, seed)
