"""The sound experiment (dj/sound.py): the sorter's vectors as one more score in the set planner."""
import json
import os
import random
import sqlite3
import statistics

import numpy as np
import pytest

from dj import planner, setflow, sound
from dj.tools import sound_compare
from tests.test_dj_planner import PLAYLISTS, _make_library, _real_pool
from tests.test_dj_setflow import _built

TEXT = "house night, 1 hour"
HOT = "techno warehouse 1 hour"      # a hot club request: built by setflow.build_peak, not by the search
SHAPED = "house night, 1 hour"       # ... and this one gets a shaped peak: ripen and arc_repair run on it


def _with_vectors(tmp_path, per_playlist=40, dim=32, share=1.0, groups=True):
    """The planner tests' library, every track a download with a YouTube id, plus a sorter folder:
    three sounds per playlist (the kept groups), one vector per track near one of them."""
    lib, store = _make_library(tmp_path, per_playlist=per_playlist)
    conn = sqlite3.connect(lib)
    conn.execute("ALTER TABLE tracks ADD COLUMN ext_provider TEXT")
    conn.execute("ALTER TABLE tracks ADD COLUMN ext_id TEXT")
    rng = np.random.default_rng(5)
    vectors, confirmed, tid = {}, {}, 0
    for name in PLAYLISTS:
        base = rng.normal(size=dim)
        centres = [base + 0.9 * rng.normal(size=dim) for _ in range(3)]
        confirmed[name] = [{"name": f"{name[:5]} {'abc'[g]}", "centroid": (c / np.linalg.norm(c)).tolist(),
                            "cutoff": 0.5, "margin": 0.05} for g, c in enumerate(centres)]
        for i in range(per_playlist):
            tid += 1
            if rng.random() > share:
                continue
            conn.execute("UPDATE tracks SET ext_provider='youtube', ext_id=? WHERE id=?", (f"vid{tid:08d}", tid))
            vectors[f"vid{tid:08d}"] = (centres[i % 3] + 0.35 * rng.normal(size=dim)).astype(np.float32)
    conn.commit()
    conn.close()
    vibe = tmp_path / "vibe"
    (vibe / "embeddings").mkdir(parents=True)
    np.savez(vibe / "embeddings" / "effnet.npz", **vectors)
    (vibe / "thresholds.json").write_text(json.dumps({"vectors_backend": "effnet"}))
    if groups:
        (vibe / "groups_confirmed.json").write_text(json.dumps(confirmed))
    return lib, store, str(vibe)


def _ids(result):
    return [t["track_id"] for t in result["tracks"]]


@pytest.fixture(autouse=True)
def _no_settings(monkeypatch):
    for name in ("DJ_SOUND_WEIGHT", "DJ_SOUND_SHAPE", "DJ_SOUND_DIR", "DJ_LLM_BASE_URL", "DJ_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    # the path polish stops on a clock: on a busy host two plans of one seed would differ by that alone
    monkeypatch.setattr(planner, "REFINE_SECONDS", 60.0)


# ── off, or nothing to go on: the plan of today ──────────────────────────
def test_off_by_default_and_a_bad_setting_is_off(monkeypatch):
    assert sound.settings() == (0.0, "contrast")
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "0.8")
    monkeypatch.setenv("DJ_SOUND_SHAPE", "Drift")
    assert sound.settings() == (0.8, "drift")
    monkeypatch.setenv("DJ_SOUND_SHAPE", "sideways")
    assert sound.settings()[0] == 0.0
    monkeypatch.setenv("DJ_SOUND_SHAPE", "close")
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "lots")
    assert sound.settings()[0] == 0.0
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "-1")
    assert sound.settings()[0] == 0.0


def test_without_vectors_the_plan_is_the_same(tmp_path, monkeypatch):
    lib, store = _make_library(tmp_path)        # a library.db without ids, and no sorter folder at all
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "2")
    monkeypatch.setenv("DJ_SOUND_SHAPE", "close")
    monkeypatch.setenv("DJ_SOUND_DIR", str(tmp_path / "nothing-here"))
    turned_on = planner.plan(TEXT, lib, store, llm=False, seed=3)
    assert turned_on["tracks"] == plain["tracks"]


def test_with_vectors_but_the_term_off_the_plan_is_the_same(tmp_path, monkeypatch):
    lib, store, vibe = _with_vectors(tmp_path)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)
    monkeypatch.setenv("DJ_SOUND_DIR", vibe)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "0")
    monkeypatch.setenv("DJ_SOUND_SHAPE", "close")
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]
    # ... and vectors that match no track of the pool change nothing either
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "2")
    conn = sqlite3.connect(lib)
    conn.execute("UPDATE tracks SET ext_id = 'x' || ext_id")
    conn.commit()
    conn.close()
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]


def test_a_broken_sorter_folder_never_costs_a_set(tmp_path, monkeypatch, capsys):
    lib, store, vibe = _with_vectors(tmp_path)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)
    monkeypatch.setenv("DJ_SOUND_DIR", vibe)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "1")
    monkeypatch.setattr(sound, "build", lambda *a, **k: 1 / 0)
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]
    assert "ZeroDivisionError" in capsys.readouterr().err


# ── the bridge: a planner track to a sorter vector ───────────────────────
def test_a_download_maps_by_its_youtube_id_and_an_own_file_by_the_sorters_file_key(tmp_path):
    from vibe import local_train
    own = tmp_path / "Own" / "song.mp3"
    own.parent.mkdir()
    own.write_bytes(b"x" * 321)
    st = os.stat(own)
    lib = tmp_path / "library.db"
    conn = sqlite3.connect(lib)
    conn.execute("CREATE TABLE tracks (id INTEGER PRIMARY KEY, root TEXT, relpath TEXT, size INTEGER, mtime REAL, "
                 "ext_provider TEXT, ext_id TEXT)")
    conn.execute("INSERT INTO tracks VALUES (1, 'downloads', 'House/a.mp3', 10, 5.5, 'youtube', 'abcdefghijk')")
    conn.execute("INSERT INTO tracks VALUES (2, 'music', 'Own/song.mp3', ?, ?, NULL, '')", (st.st_size, st.st_mtime))
    conn.commit()
    conn.close()
    keys = sound.track_keys(str(lib))
    assert keys[1][0] == "abcdefghijk"
    assert keys[2] == [local_train.file_key(str(own))]
    assert sound.track_keys(str(tmp_path / "no.db")) == {}


def test_the_playlist_folder_rule_is_the_downloaders():
    import download
    for title in ("28. UNSORTED TECH", "Disco / funky & jazzy", "  spaced   out  ", "Hiphop_RnB_Rap"):
        assert sound.folder_name(title) == download.folder_name(title)


def test_vectors_are_unit_length_and_two_models_do_not_compare(tmp_path):
    vibe = tmp_path / "vibe"
    (vibe / "embeddings").mkdir(parents=True)
    (vibe / "local").mkdir()
    np.savez(vibe / "embeddings" / "effnet.npz", a=np.array([3.0, 4.0, 0.0]), b=np.array([0.0, 5.0, 0.0]),
             pieces=np.array([[2.0, 0.0, 0.0], [0.0, 2.0, 0.0]]), zero=np.zeros(3), unasked=np.ones(3))
    np.savez(vibe / "local" / "vectors.npz", **{"lf-1": np.array([1.0, 1.0]), "lf-2": np.array([2.0, 0.0])})
    found = sound.load_vectors({"a", "b", "pieces", "zero", "lf-1", "lf-2", "missing"}, str(vibe))
    assert set(found) == {"a", "b", "pieces", "lf-1", "lf-2"}          # no zero vector, nothing unasked
    assert all(np.linalg.norm(v) == pytest.approx(1.0) for _, v in found.values())
    assert found["a"][0] == ("effnet", 3) and found["lf-1"][0] == ("effnet", 2)
    model = sound.Sound({1: found["a"], 2: found["b"], 3: found["lf-1"], 4: found["lf-2"]}, shape="close")
    assert model.similarity(1, 2) == pytest.approx(0.8)
    assert model.similarity(3, 4) == pytest.approx(2 ** -0.5)
    assert model.similarity(1, 3) is None and model.similarity(1, 99) is None      # another length, no vector
    assert model.score([{"track_id": 1}], {"track_id": 3}) == 0.0
    assert model.score([{"track_id": 1}], {"track_id": 99}) == 0.0
    # the same length from another backend is another model too
    other = sound.Sound({1: (("effnet", 3), found["a"][1]), 2: (("mfcc", 3), found["b"][1])})
    assert other.similarity(1, 2) is None


def test_a_cache_that_is_not_an_npz_is_as_if_it_was_not_there(tmp_path):
    vibe = tmp_path / "vibe"
    (vibe / "embeddings").mkdir(parents=True)
    (vibe / "embeddings" / "effnet.npz").write_text("half written")
    assert sound.load_vectors({"a"}, str(vibe)) == {}


# ── the shapes, on a pool built for them ─────────────────────────────────
def _toy(shape, weight=1.0):
    """Ten records on an arc (1 next to 2 next to 3 ...): record 1 has a twin (2), a neighbour at a
    middle distance (5) and a far one (10)."""
    angle = {i: (i - 1) * 0.16 for i in range(1, 11)}
    vectors = {i: (("effnet", 2), np.array([np.cos(a), np.sin(a)], dtype=np.float32)) for i, a in angle.items()}
    return sound.Sound(vectors, weight, shape, {i: "House" for i in vectors})


def _rank(model, after, candidates):
    seq = [{"track_id": i} for i in after]
    return sorted(candidates, key=lambda i: model.score(seq, {"track_id": i}), reverse=True)


def test_close_likes_the_twin_and_contrast_the_middle_distance():
    assert _rank(_toy("close"), [1], [10, 5, 2]) == [2, 5, 10]
    contrast = _toy("contrast")
    assert _rank(contrast, [1], [10, 5, 2])[0] == 5
    one = [{"track_id": 1}]
    assert contrast.score(one, {"track_id": 2}) < 0 and contrast.score(one, {"track_id": 10}) < 0
    assert contrast.score(one, {"track_id": 5}) == 1.0
    assert _toy("contrast", 0.4).score(one, {"track_id": 5}) == pytest.approx(0.4)      # the weight scales it
    assert _toy("close").score([], {"track_id": 5}) == 0.0                              # the first record


def test_the_contrast_band_comes_from_the_librarys_own_pairs():
    tight = sound.Sound({i: (("effnet", 2), np.array([np.cos(i * 0.01), np.sin(i * 0.01)], dtype=np.float32))
                         for i in range(1, 11)}, shape="contrast")
    wide = _toy("contrast")
    assert tight.band(("effnet", 2))[0] > wide.band(("effnet", 2))[1]      # two libraries, two bands
    # the same middle-of-the-library pair is liked in both, whatever its raw similarity
    assert tight.score([{"track_id": 1}], {"track_id": 5}) == wide.score([{"track_id": 1}], {"track_id": 5}) == 1.0
    few = sound.Sound({i: (("effnet", 2), np.array([1.0, float(i)], dtype=np.float32)) for i in (1, 2, 3)})
    assert few.distribution(("effnet", 2)) is None and few.score([{"track_id": 1}], {"track_id": 2}) == 0.0


def _grouped(shape="drift"):
    """Three kept groups along a line (a next to b next to c), four records in each."""
    centre = {"a": 0.0, "b": 0.5, "c": 1.0}
    vectors, groups, tid = {}, {}, 0
    for name, at in centre.items():
        for k in range(4):
            tid += 1
            angle = at + 0.02 * k
            vectors[tid] = (("effnet", 2), np.array([np.cos(angle), np.sin(angle)], dtype=np.float32))
            groups[tid] = name
    centres = {n: np.array([np.cos(a), np.sin(a)], dtype=np.float32) for n, a in centre.items()}
    return sound.Sound(vectors, 1.0, shape, {i: "House" for i in vectors}, groups, centres)


def test_drift_stays_in_a_group_then_moves_to_the_nearest_other():
    model = _grouped()                    # records 1-4 in a, 5-8 in b, 9-12 in c
    assert model.reach == sound.DRIFT_STAY
    assert _rank(model, [1], [2, 5, 9])[0] == 2                    # one record in: stay
    assert _rank(model, [1, 2], [3, 5, 9])[0] == 3
    assert _rank(model, [1, 2, 3], [4, 5, 9]) == [5, 9, 4]         # three in: on to the nearest group, then the next
    assert _rank(model, [9, 10, 11], [12, 5, 1]) == [5, 1, 12]     # from c the nearest is b
    assert _rank(model, [1, 2, 3, 5], [4, 6, 9])[0] == 6           # and the new group gets its own run
    assert model.score([{"track_id": 1}], {"track_id": 2}) == 1.0


def test_drift_without_kept_groups_scores_as_contrast():
    drift, contrast = _toy("drift"), _toy("contrast")
    assert drift.reach == 1
    for after, track in (([1], 2), ([1], 5), ([1], 10), ([3, 4], 9)):
        seq = [{"track_id": i} for i in after]
        assert drift.score(seq, {"track_id": track}) == contrast.score(seq, {"track_id": track})
    grouped = _grouped()
    del grouped.groups[2]                 # a record between two sounds is in no group: that pair is contrast
    assert grouped.score([{"track_id": 1}], {"track_id": 2}) == \
        _grouped("contrast").score([{"track_id": 1}], {"track_id": 2})


def test_kept_groups_are_read_with_the_sorters_own_membership_rule(tmp_path):
    lib, store, vibe = _with_vectors(tmp_path)
    pool = planner.load_pool(lib, store)
    model = sound.build(pool, lib, vibe, weight=1.0, shape="drift")
    assert len(model.vectors) == len(pool) and len(model.centres) == 3 * len(PLAYLISTS)
    by_id = {t["track_id"]: t for t in pool}
    assert len(model.groups) > 0.8 * len(pool)
    assert all(name.startswith(by_id[tid]["playlist"][:5]) for tid, name in model.groups.items())
    # centroids of another length than the vectors: that playlist has no groups, the rest is untouched
    path = os.path.join(vibe, "groups_confirmed.json")
    confirmed = json.load(open(path))
    for g in confirmed["House"]:
        g["centroid"] = g["centroid"][:5]
    json.dump(confirmed, open(path, "w"))
    again = sound.build(pool, lib, vibe, weight=1.0, shape="drift")
    assert not any(by_id[tid]["playlist"] == "House" for tid in again.groups) and again.groups
    assert sound.build(pool, lib, vibe, weight=1.0, shape="close").groups == {}      # only drift reads them
    assert sound.build(pool, lib, vibe, weight=0, shape="close") is None


# ── in the planner: the search and the polish both count it ──────────────
def _pool_with_sound(shape, weight=1.5):
    pool = _real_pool(seed=19, shape={"Techno": (60, 132, 142, -6, 1.0)})
    rng = np.random.default_rng(3)
    centres = [rng.normal(size=16) for _ in range(3)]
    vectors, groups = {}, {}
    for t in pool:
        g = t["track_id"] % 3
        v = centres[g] + 0.5 * rng.normal(size=16)
        vectors[t["track_id"]] = (("effnet", 16), (v / np.linalg.norm(v)).astype(np.float32))
        groups[t["track_id"]] = "abc"[g]
    model = None
    if shape:
        unit = {n: (c / np.linalg.norm(c)).astype(np.float32) for n, c in zip("abc", centres)}
        model = sound.Sound(vectors, weight, shape, {t["track_id"]: t["playlist"] for t in pool}, groups, unit)
        sound.attach(pool, model)
    return pool, sound.Sound(vectors, 1.0, shape or "close", groups=groups), model


def _order(shape, seed=7, polish=True, monkeypatch=None):
    pool, measure, _ = _pool_with_sound(shape)
    if not polish:
        monkeypatch.setattr(planner, "refine_path", lambda event, seq, *a, **k: seq)
    event = planner.keyword_event("techno night, 1 hour", ["Techno"], bpms=planner.library_bpms(pool))
    seq = planner.order_tracks(event, pool, None, random.Random(seed))
    ids = [t["track_id"] for t in seq]
    return ids, statistics.fmean(measure.neighbours(ids)), "".join(measure.groups[i] for i in ids)


def test_the_planner_orders_by_the_shape(monkeypatch):
    plain, plain_sim, _ = _order(None)
    close, close_sim, _ = _order("close")
    contrast, contrast_sim, _ = _order("contrast")
    assert close != plain and contrast != plain
    assert close_sim > plain_sim + 0.05 and close_sim > contrast_sim + 0.05
    _, _, runs = _order("drift")
    _, _, plain_runs = _order(None)
    same = lambda s: sum(1 for a, b in zip(s, s[1:]) if a == b)
    assert same(runs) > same(plain_runs)                   # drift stays in a group for a while ...
    assert "aaaa" not in runs and "bbbb" not in runs and "cccc" not in runs      # ... and then moves on


def test_the_polish_counts_the_term_too(monkeypatch):
    """What refine_path changes must not cost the shape: polished, the set scores at least as
    well on the term as the searched order did (it is part of the path score it climbs)."""
    for shape in ("close", "contrast", "drift"):
        pool, _, model = _pool_with_sound(shape)
        by_id = {t["track_id"]: t for t in pool}
        total = lambda ids: sum(model.raw([by_id[i] for i in ids[:k]], by_id[ids[k]]) for k in range(1, len(ids)))
        with monkeypatch.context() as m:
            searched, _, _ = _order(shape, polish=False, monkeypatch=m)
        polished, _, _ = _order(shape)
        assert total(polished) >= total(searched) - 1.0, shape
    # the polish of a plain set is the polish of today: the reach is the old two places
    assert planner._sound_reach(_pool_with_sound(None)[0]) == 0
    assert planner._sound_reach(_pool_with_sound("drift")[0]) == sound.DRIFT_STAY
    assert planner.sound_score([{"track_id": 1}], {"track_id": 2}) == 0.0


def test_the_same_seed_gives_the_same_set_with_the_term_on(tmp_path, monkeypatch):
    lib, store, vibe = _with_vectors(tmp_path)
    monkeypatch.setenv("DJ_SOUND_DIR", vibe)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "1")
    monkeypatch.setenv("DJ_SOUND_SHAPE", "drift")
    first = planner.plan(TEXT, lib, store, llm=False, seed=3)
    assert _ids(planner.plan(TEXT, lib, store, llm=False, seed=3)) == _ids(first)
    json.dumps(first)                     # the model on the pool never reaches the plan
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "0")
    assert _ids(planner.plan(TEXT, lib, store, llm=False, seed=3)) != _ids(first)


# ── the set-flow rules after the search ──────────────────────────────────
class _Likes:
    """A stand-in for the model: the links in `liked` (pairs of records) score +1, any other -1."""
    weight = 1.0

    def __init__(self, records, liked):
        self.liked = {(id(a), id(b)) for a, b in liked}
        for t in records:
            t["_sound"] = self

    def raw(self, seq, track):
        return 1.0 if (id(seq[-1]), id(track)) in self.liked else -1.0


def _block(heats, moment="top"):
    ev = {"phases": [{"name": "peak", "moment": moment}]}
    seq = [{"n": i + 1, "bpm_work": 140.0, "bpm": 140.0, "heat": h, "camelot": "8A"} for i, h in enumerate(heats)]
    return ev, seq


def _ripen(ev, seq):
    out = setflow.ripen(ev, seq, lambda t: t["bpm_work"], lambda a, b: 0.0)
    return None if out is None else [t["n"] for t in out]


def test_ripen_takes_the_better_sounding_way_round_for_records_about_as_hot():
    ev, seq = _block([0.54, 0.50, 0.52, 0.9])
    assert _ripen(ev, seq) == [2, 3, 1, 4]                  # today: calm to hot
    a, b, c, d = seq
    _Likes(seq, [(c, b), (b, a), (a, d)])
    assert _ripen(ev, seq) == [3, 2, 1, 4]                  # 2 and 3 are as hot as each other: the liked link first
    ev, seq = _block([0.54, 0.30, 0.52, 0.9])
    a, b, c, d = seq
    _Likes(seq, [(c, b), (b, a), (a, d)])
    assert _ripen(ev, seq) == [2, 3, 1, 4]                  # 2 is clearly calmer: no tie, calm to hot stands


def test_ripen_keeps_only_its_hard_rules_when_the_order_costs_too_much_sound():
    heats = [0.2, 0.9, 0.1, 0.5]
    ev, seq = _block(heats)
    assert _ripen(ev, seq) == [3, 1, 4, 2]                  # today
    a, b, c, d = seq
    _Likes(seq, [(a, b), (b, c), (c, d), (a, c)])           # the order as it came is what sounds right
    assert _ripen(ev, seq) == [1, 3, 4, 2]                  # a top still ends on its hottest record, no more
    ev, seq = _block(heats, moment="lift")
    a, b, c, d = seq
    _Likes(seq, [(a, b), (b, c), (c, d)])
    assert _ripen(ev, seq) is None                          # a lift has no such rule: it stays as searched
    ev, seq = _block(heats, moment="lift")
    seq[3]["bpm"] = 70.0                                    # a half-time record goes first whatever it costs
    a, b, c, d = seq
    _Likes(seq, [(a, b), (b, c), (c, d)])
    assert _ripen(ev, seq) == [4, 1, 2, 3]
    ev, seq = _block(heats)
    a, b, c, d = seq
    _Likes(seq, [(c, a), (a, d), (d, b)])                   # the calm-to-hot order sounds better than what came
    assert _ripen(ev, seq) == [3, 1, 4, 2]


def test_arc_repair_clears_arc_faults_whatever_they_cost_but_no_soft_swap_past_the_margin():
    bpm = lambda t: t["bpm_work"]
    quiet = lambda a, b: False
    faults = lambda ev, seq, tracks: setflow.fault_count(setflow.arc_faults(ev, seq, tracks, bpm))
    # no arc fault, only a hotter record that would sit better in the top: today it is swapped in
    ranks, moments = [0.3, 0.5, 0.45, 0.9, 0.2, 0.8, 0.95], ["lift", "lift", "top", "top", "breath", "final", "final"]
    ev, seq, tracks = _built(ranks, moments)
    assert faults(ev, seq, tracks) == 0
    assert [t["heat"] for t in setflow.arc_repair(ev, seq, tracks, bpm, quiet)] == [0.3, 0.45, 0.5, 0.95, 0.2, 0.8, 0.9]
    ev, seq, tracks = _built(ranks, moments)
    _Likes(seq, zip(seq, seq[1:]))                          # every swap breaks links that sound right
    assert setflow.arc_repair(ev, seq, tracks, bpm, quiet) is None
    assert setflow.sound_total(seq) == len(seq) - 1
    # arc faults are the hard rule: cleared all the same
    ev, seq, tracks = _built([0.9, 0.3, 0.8, 0.5, 0.95, 0.2], ["lift", "top", "breath", "top", "final", "final"])
    _Likes(seq, zip(seq, seq[1:]))
    assert faults(ev, seq, tracks) == 4
    fixed = setflow.arc_repair(ev, seq, tracks, bpm, quiet)
    assert faults(ev, fixed, tracks) == 0


def test_the_set_flow_helpers_say_nothing_when_the_experiment_is_off():
    ev, seq = _block([0.2, 0.9])
    assert setflow.sound_model(seq) is None and setflow.sound_model([]) is None
    assert setflow.sound_total(seq) == 0.0 and setflow.sound_bonus(seq[:1], seq[1:]) == 0.0
    a, b = seq
    model = _Likes(seq, [(a, b)])
    assert setflow.sound_bonus([a], [b]) == setflow.SOUND_SLOT and setflow.sound_bonus([b], [a]) == -setflow.SOUND_SLOT
    model.weight = 50.0                                     # bounded: the weight counts up to SOUND_SLOT_WEIGHT
    assert setflow.sound_bonus([a], [b]) == setflow.SOUND_SLOT * setflow.SOUND_SLOT_WEIGHT
    assert setflow.sound_bonus([], [a]) == 0.0              # the first record follows nothing


def test_the_plan_as_it_plays_keeps_the_shape_through_the_set_flow_rules(tmp_path):
    """A shaped set (ripen and arc_repair run after the search): the plan as it plays scores clearly
    better on the shape than the plan without the term. Not all of what the search found: the arc
    faults are cleared whatever they cost."""
    lib, store, vibe = _with_vectors(tmp_path)
    rows, _, _, _ = sound_compare.compare(SHAPED, lib, store, seed=3, weight=1.0, vibe=vibe)
    for shape in ("close", "drift"):
        r = rows[shape]
        assert r["search"] > r["plain"] + 0.2, (shape, r["plain"], r["search"])
        assert r["shape"] > r["plain"] + 0.2, (shape, r["plain"], r["shape"])


# ── the comparison ───────────────────────────────────────────────────────
def test_the_comparison_plans_four_variants_and_counts(tmp_path, monkeypatch):
    lib, store, vibe = _with_vectors(tmp_path, share=0.6)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "9")           # the tool sets its own and puts this back
    rows, names, model, pool_size = sound_compare.compare(TEXT, lib, store, seed=3, weight=1.0, vibe=vibe)
    assert os.environ["DJ_SOUND_WEIGHT"] == "9" and "DJ_SOUND_DIR" not in os.environ
    assert list(rows) == ["off", "close", "contrast", "drift"]
    assert 0 < len(model.vectors) < pool_size            # coverage: some records have no vector
    monkeypatch.delenv("DJ_SOUND_WEIGHT")
    assert rows["off"]["ids"] == _ids(planner.plan(TEXT, lib, store, llm=False, seed=3))
    assert rows["off"]["differ"] is None and rows["off"]["shape"] is None
    for shape in sound.SHAPES:
        r = rows[shape]
        assert r["differ"] > 0 and r["vectors"] <= r["tracks"] and r["known"] <= r["pairs"]
        assert -1.0 <= r["shape"] <= 1.0 and r["search"] is not None
    assert rows["close"]["mean"] > rows["contrast"]["mean"]
    text = sound_compare.render(TEXT, rows, names, model, pool_size, 3, 1.0)
    assert "sim mean" in text and "contrast band" in text and "*" in text and "~" in text
    assert "hot club set" not in text


def test_a_hot_club_set_takes_the_term_into_its_picks_and_the_comparison_names_it(tmp_path, monkeypatch):
    """A hot club set is built by construction (setflow.build_peak), with no order search: the term is a
    bounded bonus on the picks that keep a slot's rules. A big crate, so the rules leave a choice."""
    lib, store, vibe = _with_vectors(tmp_path, per_playlist=120, share=0.9)
    plain = planner.plan(HOT, lib, store, llm=False, seed=3)
    assert any(p.get("moment") for p in plain["event"]["phases"]) and plain["event"].get("_shaped")
    monkeypatch.setenv("DJ_SOUND_DIR", vibe)
    monkeypatch.setenv("DJ_SOUND_WEIGHT", "0")
    assert planner.plan(HOT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]      # off: the set of today
    monkeypatch.delenv("DJ_SOUND_DIR")
    rows, names, model, pool_size = sound_compare.compare(HOT, lib, store, seed=3, weight=2.0, vibe=vibe)
    assert rows["off"]["ids"] == _ids(plain)
    assert any(rows[s]["differ"] for s in sound.SHAPES)                # the term reaches the set now
    assert all(rows[s]["search"] is None for s in rows)                # ... but there was no search
    text = sound_compare.render(HOT, rows, names, model, pool_size, 3, 2.0)
    assert "hot club set" in text and "tips the picks" in text
    for shape in sound.SHAPES:          # the anchors stand: the set still ends on the same last record
        assert rows[shape]["ids"][-1] == rows["off"]["ids"][-1]


def test_the_comparison_without_vectors_says_so(tmp_path):
    lib, store = _make_library(tmp_path)
    rows, names, model, pool_size = sound_compare.compare(TEXT, lib, store, seed=3, vibe=str(tmp_path / "none"))
    assert model is None and all(rows[s]["ids"] == rows["off"]["ids"] for s in rows)
    assert "no record of the pool has a sorter vector" in sound_compare.render(TEXT, rows, names, model, pool_size, 3, 1.0)


# ── the layering ─────────────────────────────────────────────────────────
def test_the_sorter_never_imports_the_dj():
    import re
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
    files = [os.path.join(root, "vibe", f) for f in os.listdir(os.path.join(root, "vibe"))] + \
            [os.path.join(root, f) for f in os.listdir(root) if f.startswith("vibe_")]
    for path in files:
        if path.endswith(".py"):
            source = open(path, encoding="utf-8").read()
            assert not re.search(r"^\s*(?:from|import)\s+(?:scripts\.)?dj\b|^\s*from\s+\.\.?\s*dj\b|^\s*from\s+\.\.\s+import\s+dj\b",
                                 source, re.M), path
