"""Flask endpoint smoke tests — run inside the container with: pytest"""
import json
import os


def test_index_is_player(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Music Player" in resp.data


# ── Auth ─────────────────────────────────────────────────────────────────────

def test_auth_status_unauthenticated(client):
    resp = client.get("/auth/status")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["authenticated"] is False
    assert data["method"] is None
    assert data["reason"] == "no_credentials"


def test_auth_status_detects_revoked_session(client, monkeypatch):
    """Credentials on disk but the session revoked must report expired.

    A revoked cookie doesn't raise — YouTube returns the signed-out page, so
    get_library_playlists() yields [] and the old check called that success.
    """
    from scripts import ytmusic_auth

    class SignedOut:
        def get_library_playlists(self, limit=1):
            return []  # what a revoked session actually returns

        def get_account_info(self):
            raise KeyError("activeAccountHeaderRenderer")

    monkeypatch.setattr(ytmusic_auth, "has_headers", lambda: True)
    monkeypatch.setattr(ytmusic_auth, "headers_to_ytmusic", lambda: SignedOut())

    data = client.get("/auth/status").get_json()
    assert data["authenticated"] is False
    assert data["reason"] == "expired"
    assert data["method"] == "headers"


def test_auth_headers_missing_body_returns_400(client):
    resp = client.post("/auth/headers", data={})
    assert resp.status_code == 400


def test_auth_headers_invalid_content_returns_400(client):
    resp = client.post("/auth/headers", data={"headers_raw": "not valid headers"})
    assert resp.status_code == 400


def test_auth_revoke_when_not_authenticated(client):
    resp = client.post("/auth/revoke")
    assert resp.status_code in (200, 302)


def test_auth_revoke_removes_oauth_files(client):
    """Revoke must clear both header-auth and OAuth files."""
    import app as m
    os.makedirs(m.AUTH_DIR, exist_ok=True)
    for p in (m.HEADERS_AUTH_FILE, m.OAUTH_FILE, m.OAUTH_CLIENT_FILE):
        with open(p, "w") as f:
            f.write("{}")
    resp = client.post("/auth/revoke")
    assert resp.status_code in (200, 302)
    for p in (m.HEADERS_AUTH_FILE, m.OAUTH_FILE, m.OAUTH_CLIENT_FILE):
        assert not os.path.exists(p)


# ── OAuth ────────────────────────────────────────────────────────────────────

def test_auth_oauth_setup_missing_creds_returns_400(client):
    resp = client.post("/auth/oauth/setup", json={}, content_type="application/json")
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_auth_oauth_setup_persists_client_and_returns_device_code(client, monkeypatch):
    """Successful setup must save client_id/secret and return a user_code."""
    fake_code = {
        "device_code": "DEV-123",
        "user_code": "ABCD-EFGH",
        "verification_url": "https://www.google.com/device",
        "interval": 5,
        "expires_in": 1800,
    }

    class FakeCreds:
        def __init__(self, client_id, client_secret):
            self.client_id = client_id
            self.client_secret = client_secret
        def get_code(self):
            return fake_code

    import ytmusicapi.auth.oauth as oauth_mod
    monkeypatch.setattr(oauth_mod, "OAuthCredentials", FakeCreds)

    resp = client.post(
        "/auth/oauth/setup",
        json={"client_id": "cid", "client_secret": "csec"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["user_code"] == "ABCD-EFGH"
    assert body["verification_url"].startswith("https://")
    assert body["device_code"] == "DEV-123"

    import app as m
    with open(m.OAUTH_CLIENT_FILE) as f:
        saved = json.load(f)
    assert saved == {"client_id": "cid", "client_secret": "csec"}


def test_auth_oauth_poll_pending_reports_pending(client, monkeypatch):
    """While Google returns authorization_pending, we must report status=pending
    (not error) so the frontend keeps polling."""
    import app as m
    os.makedirs(os.path.dirname(m.OAUTH_CLIENT_FILE), exist_ok=True)
    with open(m.OAUTH_CLIENT_FILE, "w") as f:
        json.dump({"client_id": "cid", "client_secret": "csec"}, f)

    class FakeCreds:
        def __init__(self, client_id, client_secret):
            pass
        def token_from_code(self, device_code):
            return {"error": "authorization_pending"}

    import ytmusicapi.auth.oauth as oauth_mod
    monkeypatch.setattr(oauth_mod, "OAuthCredentials", FakeCreds)

    resp = client.post(
        "/auth/oauth/poll",
        json={"device_code": "DEV-123"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "pending"
    assert not os.path.exists(m.OAUTH_FILE)


def test_auth_oauth_poll_success_saves_token(client, monkeypatch):
    """On successful poll the token must land in OAUTH_FILE."""
    import app as m
    os.makedirs(os.path.dirname(m.OAUTH_CLIENT_FILE), exist_ok=True)
    with open(m.OAUTH_CLIENT_FILE, "w") as f:
        json.dump({"client_id": "cid", "client_secret": "csec"}, f)

    class FakeCreds:
        def __init__(self, client_id, client_secret):
            pass
        def token_from_code(self, device_code):
            return {
                "access_token": "AT",
                "refresh_token": "RT",
                "expires_in": 3600,
                "token_type": "Bearer",
            }

    import ytmusicapi.auth.oauth as oauth_mod
    monkeypatch.setattr(oauth_mod, "OAuthCredentials", FakeCreds)

    resp = client.post(
        "/auth/oauth/poll",
        json={"device_code": "DEV-123"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "success"
    with open(m.OAUTH_FILE) as f:
        saved = json.load(f)
    assert saved["access_token"] == "AT"
    assert saved["refresh_token"] == "RT"
    # OAuthToken.from_json reads expires_at to decide when to refresh;
    # missing it silently defaults to 0 and forces a refresh every call.
    assert "expires_at" in saved
    assert saved["expires_at"] > saved["expires_in"]
    assert saved["token_type"] == "Bearer"
    assert "scope" in saved


def test_auth_oauth_poll_without_setup_returns_400(client):
    resp = client.post(
        "/auth/oauth/poll",
        json={"device_code": "DEV-123"},
        content_type="application/json",
    )
    assert resp.status_code == 400


# ── Runs ─────────────────────────────────────────────────────────────────────

def test_api_runs_returns_list(client):
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    assert isinstance(resp.get_json(), list)


def test_download_status_returns_known_state(client):
    resp = client.get("/download-status")
    assert resp.status_code == 200
    assert resp.get_json()["status"] in ("running", "idle")


# ── Downloads ────────────────────────────────────────────────────────────────

def test_old_dashboard_and_its_endpoints_are_gone(client):
    # Archived: the player's Downloads view replaces it. The old URL lands on
    # the player; the file browser and the clear-everything buttons are gone.
    resp = client.get("/downloads")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/")
    for path in ("/api/downloads", "/api/downloads/metadata"):
        assert client.get(path).status_code == 404
    for path in ("/clear-runs", "/clear-logs", "/clear-downloads"):
        assert client.post(path).status_code in (404, 405)


# ── Playlists ────────────────────────────────────────────────────────────────

def test_api_playlists_requires_auth(client):
    resp = client.get("/api/playlists")
    assert resp.status_code == 401
    assert "not authenticated" in resp.get_json()["error"]


def test_api_playlist_selection_returns_ids(client):
    resp = client.get("/api/playlists/selection")
    assert resp.status_code == 200
    assert "ids" in resp.get_json()


def test_api_playlist_selection_save(client):
    resp = client.post(
        "/api/playlists/selection",
        json={"ids": ["PLabc123"]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True


# ── Schedule / cron ──────────────────────────────────────────────────────────

def test_api_cron_get(client):
    resp = client.get("/api/cron")
    assert resp.status_code == 200
    assert "expression" in resp.get_json()


def test_api_cron_set_valid(client):
    resp = client.post(
        "/api/cron",
        json={"expression": "0 3 * * *"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True


def test_api_cron_set_invalid_expression(client):
    resp = client.post(
        "/api/cron",
        json={"expression": "not a cron"},
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_api_next_run(client):
    resp = client.get("/api/next-run")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "next_run" in data
    assert "delta" in data


# ── Logs ─────────────────────────────────────────────────────────────────────

def test_api_logs_returns_list(client):
    resp = client.get("/api/logs")
    assert resp.status_code == 200
    assert isinstance(resp.get_json(), list)


def test_api_status_returns_expected_fields(client):
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "tracks" in data
    assert "size" in data
    assert "last_run" in data
    assert "next_run" in data
    assert "running" in data
    # Optionally check types
    assert isinstance(data["tracks"], int)
    assert isinstance(data["running"], bool)


# ── Vibe sorter ──────────────────────────────────────────────────────────────

def test_sort_page_renders(client):
    resp = client.get("/sort")
    assert resp.status_code == 200
    assert b"Sort liked tracks" in resp.data


def test_sort_queue_empty_when_no_file(client):
    data = client.get("/api/sort/queue").get_json()
    assert data["tracks"] == []
    assert data["generated_at"] is None


def test_sort_queue_lists_tracks_and_hides_excluded_playlists(client):
    """The UI must not offer a destination the sorter doesn't know about —
    notably YouTube's generated mixes, which can't be edited at all."""
    import app as m
    os.makedirs(m.VIBE_DIR, exist_ok=True)
    with open(m.VIBE_LIBRARY_FILE, "w", encoding="utf-8") as f:
        json.dump({"playlists": [
            {"title": "25. INDUSTRIAL TECHNO", "id": "PL1", "tracks": []},
            {"title": "House & Techno Hotlist", "id": "RDCLAK5uy", "tracks": []},
            {"title": "2025 Recap", "id": "PL2", "tracks": []},
        ]}, f)
    with open(m.SORT_QUEUE_FILE, "w", encoding="utf-8") as f:
        json.dump({"generated_at": "now", "tracks": [
            {"videoId": "abc123", "title": "T", "artist": "A",
             "options": [{"playlist": "25. INDUSTRIAL TECHNO", "confidence": 0.4}]},
        ]}, f)

    data = client.get("/api/sort/queue").get_json()
    assert len(data["tracks"]) == 1
    assert data["playlists"] == ["25. INDUSTRIAL TECHNO"]


def test_sort_preview_rejects_malformed_id(client):
    assert client.get("/api/sort/preview/not a valid id!").status_code in (400, 404)


def test_sort_preview_missing_snippet_returns_404(client):
    assert client.get("/api/sort/preview/abcdefghijk").status_code == 404


def test_sort_preview_serves_cached_snippet(client):
    import app as m
    path = os.path.join(m.VIBE_DIR, "audio", "abcdefghijk.wav")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"RIFF....WAVEfmt ")
    resp = client.get("/api/sort/preview/abcdefghijk")
    assert resp.status_code == 200
    assert resp.mimetype == "audio/wav"


def test_sort_skip_removes_from_queue(client):
    import app as m
    os.makedirs(m.VIBE_DIR, exist_ok=True)
    with open(m.SORT_QUEUE_FILE, "w", encoding="utf-8") as f:
        json.dump({"generated_at": "now", "tracks": [
            {"videoId": "keepme", "options": []},
            {"videoId": "dropme", "options": []},
        ]}, f)

    assert client.post("/api/sort/skip", json={"videoId": "dropme"}).status_code == 200
    remaining = [t["videoId"] for t in client.get("/api/sort/queue").get_json()["tracks"]]
    assert remaining == ["keepme"]


def test_sort_assign_requires_known_playlist(client):
    import app as m
    os.makedirs(m.VIBE_DIR, exist_ok=True)
    with open(m.VIBE_LIBRARY_FILE, "w", encoding="utf-8") as f:
        json.dump({"playlists": [{"title": "26. ACID TECH", "id": "PL9",
                                  "tracks": []}]}, f)
    resp = client.post("/api/sort/assign",
                       json={"videoId": "abc123", "playlist": "Nope"})
    assert resp.status_code == 400


def test_sort_assign_requires_fields(client):
    assert client.post("/api/sort/assign", json={}).status_code == 400


def test_sort_preview_serves_m4a_when_present(client):
    """New fetches store m4a; the older wav cache must keep working too."""
    import app as m
    audio_dir = os.path.join(m.VIBE_DIR, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    with open(os.path.join(audio_dir, "m4atrackid.m4a"), "wb") as f:
        f.write(b"\x00\x00\x00\x20ftypM4A ")
    resp = client.get("/api/sort/preview/m4atrackid")
    assert resp.status_code == 200
    assert resp.mimetype == "audio/mp4"


# ── Schedule persistence ─────────────────────────────────────────────────────

def test_cron_survives_a_container_recreate(client, tmp_path):
    """The schedule must live on the bind mount, not the writable layer.

    /etc/cron.d is discarded whenever the container is recreated, so a
    schedule that only exists there disappears on the next deploy and the job
    silently never fires.
    """
    import app as m
    m.write_schedule("30 4 * * *")
    m.write_cron_file("30 4 * * *")

    # Simulate the recreate: the cron file is gone, the data volume persists.
    os.remove(m.CRON_FILE)
    assert m.read_schedule() == "30 4 * * *"

    m.ensure_cron()
    assert os.path.exists(m.CRON_FILE)
    with open(m.CRON_FILE) as f:
        assert f.read().startswith("30 4 * * *")


def test_cron_get_reports_persisted_schedule_after_recreate(client):
    import app as m
    m.write_schedule("15 2 * * *")
    if os.path.exists(m.CRON_FILE):
        os.remove(m.CRON_FILE)
    assert client.get("/api/cron").get_json()["expression"] == "15 2 * * *"
    # Reading it also repairs the missing file rather than just reporting.
    assert os.path.exists(m.CRON_FILE)


def test_cron_post_persists_to_the_data_volume(client):
    import app as m
    assert client.post("/api/cron", json={"expression": "5 1 * * *"}).status_code == 200
    with open(m.SCHEDULE_FILE, encoding="utf-8") as f:
        assert json.load(f)["expression"] == "5 1 * * *"


def test_cron_file_is_not_group_writable(client):
    """Debian cron ignores cron.d entries that are group or world writable."""
    import app as m
    import stat
    m.write_cron_file("0 3 * * *")
    mode = os.stat(m.CRON_FILE).st_mode
    assert not mode & stat.S_IWGRP
    assert not mode & stat.S_IWOTH
    with open(m.CRON_FILE) as f:
        assert f.read().endswith("\n")  # cron skips a file without one


def test_ensure_cron_adopts_existing_container_schedule(client):
    """Upgrading must not reset a schedule that only exists in the cron file."""
    import app as m
    if os.path.exists(m.SCHEDULE_FILE):
        os.remove(m.SCHEDULE_FILE)
    m.write_cron_file("45 6 * * *")
    assert m.ensure_cron() == "45 6 * * *"
    with open(m.SCHEDULE_FILE, encoding="utf-8") as f:
        assert json.load(f)["expression"] == "45 6 * * *"


def test_cron_line_uses_absolute_interpreter(client, flask_app):
    """cron runs jobs with PATH=/usr/bin:/bin; the image's python is in
    /usr/local/bin, so a bare `python` fires 'python: not found' at 03:00."""
    import app as flask_module
    r = client.post("/api/cron", json={"expression": "0 3 * * *"})
    assert r.status_code == 200
    with open(flask_module.CRON_FILE) as f:
        line = f.read().strip()
    assert line.startswith("0 3 * * * root /usr/local/bin/python3 /app/scripts/scheduler.py")


def test_sort_pages_wire_playlist_sound_preview(client):
    """Both sorting pages load the typical-track map and render a per-playlist
    'hear it' control next to each candidate."""
    for path in ("/sort", "/sort/misfiled"):
        html = client.get(path).get_data(as_text=True)
        assert "/api/sort/typical" in html
        assert "hearButton(" in html
        assert 'id="playlist-player"' in html
        # header nav is buttons, not bare links, and every page links the other two
        assert html.count("rounded-lg border border-gray-700 bg-gray-800 hover:bg-indigo-600") >= 3


def test_sort_stats_never_emits_nan(client, flask_app):
    """thresholds.json can carry NaN precision (zero accepted tracks); the
    API must still be valid JSON for the browser."""
    import app as flask_module, json, math
    with open(f"{flask_module.VIBE_DIR}/thresholds.json", "w") as f:
        f.write(json.dumps({"backend": "effnet", "trained_at": "t", "n_train": 1,
                            "top1": float("nan"), "top3": 0.5,
                            "thresholds": {"ONE": {"threshold": None, "precision": float("nan"),
                                                   "recall": 0.0, "support": 3}},
                            "nested": [{"playlist": "ONE", "precision": float("nan")}]}))
    r = client.get("/api/sort/stats")
    body = r.get_data(as_text=True)
    assert "NaN" not in body
    d = json.loads(body, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert d["model"]["top1"] is None
    assert d["playlists"][0]["precision"] is None
    assert d["nested"][0]["precision"] is None


def test_player_hosts_the_sorter_pages(client):
    html = client.get("/").get_data(as_text=True)
    for path, label in (("/sort", "New likes"), ("/sort/misfiled", "Misfiled"),
                        ("/sort/duplicates", "Duplicates"), ("/sort/stats", "Sorter")):
        assert f'data-path="{path}"' in html and label in html


def test_tool_pages_support_embed_mode(client):
    for path in ("/sort", "/sort/misfiled", "/sort/duplicates", "/sort/stats"):
        html = client.get(path + "?embed=1").get_data(as_text=True)
        assert "has('embed')" in html and "tool-modal-close" in html


# ── Player-driven downloads ──────────────────────────────────────────────────

def test_download_url_rejects_invalid(client):
    assert client.post("/api/download-url", json={"url": "not a url"}).status_code == 400


def test_download_url_starts_run(client, monkeypatch):
    import app as flask_module
    started = {}
    monkeypatch.setattr(flask_module, "_start_run", lambda args=(): started.setdefault("args", args) or True)
    resp = client.post("/api/download-url", json={"url": "https://music.youtube.com/watch?v=abc"})
    assert resp.status_code == 202
    assert started["args"] == ("--url", "https://music.youtube.com/watch?v=abc")


def test_download_url_conflict_when_running(client, monkeypatch):
    import app as flask_module
    monkeypatch.setattr(flask_module, "_start_run", lambda args=(): False)
    assert client.post("/api/download-url", json={"url": "https://example.com/x"}).status_code == 409


def test_fetch_requests_get_json_not_redirect(client):
    resp = client.post("/auth/revoke", headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 200 and resp.get_json()["ok"] is True


def test_player_hosts_sorter_pages(client):
    html = client.get("/").get_data(as_text=True)
    for path in ("/sort", "/sort/misfiled", "/sort/duplicates", "/sort/stats"):
        assert f'data-path="{path}"' in html
    assert "prompt(" not in html and "confirm(" not in html.replace("askConfirm(", "").replace("confirm: ", "")


def test_sorter_review_marks_the_playing_track(client):
    # Card 18: review rows carry their videoId, and the player marks the row
    # and button of the track it plays after every render.
    html = client.get("/sort/stats").get_data(as_text=True)
    assert 'data-row="${esc(t.videoId)}"' in html
    assert "function markPlaying()" in html and ".row-playing" in html
    assert "addEventListener(ev, markPlaying)" in html
def test_sorter_review_move_dropdown_fits_a_playlist_name(client):
    # Card 15: at 4.5rem the To… dropdown showed a chosen playlist cut to its
    # first letters; 16rem fits "72 · RNB / CHANSON / SWING / RAGGA".
    import re
    html = client.get("/sort/stats").get_data(as_text=True)
    m = re.search(r'<select class="field !py-1 w-\[([\d.]+)rem\]" data-act="moveto"', html)
    assert m and float(m.group(1)) >= 16
