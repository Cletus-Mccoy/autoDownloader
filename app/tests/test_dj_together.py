"""Planner and learner together: feedback sent through the API changes what the planner sees."""
import time

from dj import learning, planner
from tests.test_dj_planner import _make_library


def test_bad_feedback_on_a_transition_lowers_that_pair_for_the_planner(client, monkeypatch, tmp_path):
    import app as flask_module
    for k in ("DJ_LLM_BASE_URL", "VIBE_LLM_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(flask_module, "DATA_DIR", str(tmp_path))
    lib, store_path = _make_library(tmp_path)
    monkeypatch.setitem(flask_module.app.config, "get_library", lambda: type("L", (), {"db_path": lib})())

    plan = client.post("/api/dj/plan", json={"text": "house night, 45 minutes"}).get_json()
    a, b = plan["tracks"][0], plan["tracks"][1]
    before = learning.load_learner(store_path).pair_score(a["track_id"], b["track_id"])
    now = time.time()
    events = [{"plan_id": plan["plan_id"], "type": "transition_start", "track_id": a["track_id"],
               "next_track_id": b["track_id"], "technique": a["transition"]["technique"],
               "bars": a["transition"]["bars"], "position": a["mix_out"], "at": now}]
    events += [{"plan_id": plan["plan_id"], "type": "feedback", "track_id": a["track_id"],
                "next_track_id": b["track_id"], "value": "bad", "at": now + i} for i in range(1, 4)]
    res = client.post("/api/dj/events", json=events)
    assert res.status_code == 200, res.get_json()

    learner = learning.load_learner(store_path)
    after = learner.pair_score(a["track_id"], b["track_id"])
    assert after < before and after < 0
    pool = {t["track_id"]: t for t in planner.load_pool(lib, store_path)}
    assert planner.mix_score(pool[a["track_id"]], pool[b["track_id"]], learner) < \
        planner.mix_score(pool[a["track_id"]], pool[b["track_id"]], planner.NeutralLearner())
    assert client.get("/api/dj/learned").status_code == 200
