"""Unit tests for download.py utility functions."""
import json
import subprocess
import download as dl


def test_get_cookie_header_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "HEADERS_AUTH_FILE", str(tmp_path / "nonexistent.json"))
    assert dl.get_cookie_header() is None


def test_get_cookie_header_capitalised_key(tmp_path, monkeypatch):
    auth_file = tmp_path / "headers_auth.json"
    auth_file.write_text(json.dumps({"Cookie": "foo=bar; baz=qux"}))
    monkeypatch.setattr(dl, "HEADERS_AUTH_FILE", str(auth_file))
    assert dl.get_cookie_header() == "foo=bar; baz=qux"


def test_get_cookie_header_lowercase_key(tmp_path, monkeypatch):
    auth_file = tmp_path / "headers_auth.json"
    auth_file.write_text(json.dumps({"cookie": "foo=bar"}))
    monkeypatch.setattr(dl, "HEADERS_AUTH_FILE", str(auth_file))
    assert dl.get_cookie_header() == "foo=bar"


def test_get_cookie_header_invalid_json(tmp_path, monkeypatch):
    auth_file = tmp_path / "headers_auth.json"
    auth_file.write_text("not json {{")
    monkeypatch.setattr(dl, "HEADERS_AUTH_FILE", str(auth_file))
    assert dl.get_cookie_header() is None


def test_get_cookie_header_no_cookie_key(tmp_path, monkeypatch):
    auth_file = tmp_path / "headers_auth.json"
    auth_file.write_text(json.dumps({"User-Agent": "Mozilla/5.0"}))
    monkeypatch.setattr(dl, "HEADERS_AUTH_FILE", str(auth_file))
    assert dl.get_cookie_header() is None


def test_postprocessor_args_scoped_to_extract_audio(tmp_path, monkeypatch):
    """--postprocessor-args must target ExtractAudio, not ffmpeg, so that
    metadata/thumbnail embedding steps don't re-encode and strip tags."""
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(subprocess, "run", fake_run)

    dl.download_playlist({"title": "Test", "url": "https://example.com", "count": 1})

    cmd = captured["cmd"]
    pp_index = cmd.index("--postprocessor-args")
    pp_value = cmd[pp_index + 1]

    assert pp_value.startswith("ExtractAudio:"), (
        f"postprocessor-args must be scoped to 'ExtractAudio:' to avoid "
        f"re-encoding during metadata/thumbnail embedding, got: {pp_value!r}"
    )


def test_write_cookies_file_produces_netscape_format(tmp_path):
    path = str(tmp_path / "cookies.txt")
    result = dl.write_cookies_file("SID=abc; __Secure-1PSID=def; YSC=xyz", path)
    assert result == path
    content = open(path).read()
    assert content.startswith("# Netscape HTTP Cookie File")
    lines = [l for l in content.splitlines() if l and not l.startswith("#")]
    assert len(lines) == 3
    for line in lines:
        fields = line.split("\t")
        assert len(fields) == 7
        assert fields[0] == ".youtube.com"
        assert fields[1] == "TRUE"
        assert fields[2] == "/"
    # SID and __Secure-1PSID must be marked Secure; YSC must not.
    by_name = {l.split("\t")[5]: l.split("\t")[3] for l in lines}
    assert by_name["SID"] == "TRUE"
    assert by_name["__Secure-1PSID"] == "TRUE"
    assert by_name["YSC"] == "FALSE"


def test_write_cookies_file_skips_host_prefix(tmp_path):
    """__Host- cookies can't be scoped to .youtube.com without breaking the
    prefix contract, so they must be omitted from the file."""
    path = str(tmp_path / "cookies.txt")
    dl.write_cookies_file("__Host-foo=bar; SID=ok", path)
    content = open(path).read()
    assert "__Host-foo" not in content
    assert "SID\tok" in content


def test_write_cookies_file_empty_input(tmp_path):
    assert dl.write_cookies_file("", str(tmp_path / "cookies.txt")) is None


def test_download_uses_cookies_flag_not_add_header(tmp_path, monkeypatch):
    """yt-dlp deprecated `--add-header Cookie:` — we must pass `--cookies FILE`."""
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    cookies_target = tmp_path / "cookies.txt"
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "COOKIES_FILE", str(cookies_target))
    monkeypatch.setattr(dl, "get_cookie_header", lambda: "SID=abc; SAPISID=def")
    monkeypatch.setattr(subprocess, "run", fake_run)

    dl.download_playlist({"title": "Test", "url": "https://example.com", "count": 1})

    cmd = captured["cmd"]
    assert "--cookies" in cmd
    cookies_arg = cmd[cmd.index("--cookies") + 1]
    assert cookies_arg == str(cookies_target)
    assert cookies_target.exists()
    # Regression guard: the deprecated header form must not sneak back in.
    for i, arg in enumerate(cmd):
        if arg == "--add-header":
            assert not cmd[i + 1].lower().startswith("cookie:"), (
                "must not pass Cookie via --add-header (deprecated by yt-dlp)"
            )


def test_main_fails_when_library_empty_but_cookies_present(tmp_path, monkeypatch, capsys):
    """A signed-out session returns an empty library rather than an error.
    With cookies on disk that means they are dead, and the run must fail
    instead of reporting 'Downloading 0 playlist(s)' as success."""
    import pytest

    monkeypatch.setattr(dl, "get_cookie_header", lambda: "SID=abc")
    monkeypatch.setattr(dl, "get_playlists", lambda: [])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="2026.07.04"))

    with pytest.raises(SystemExit) as exc:
        dl.main()
    assert exc.value.code == 1
    assert "expired or revoked" in capsys.readouterr().out


def test_main_tolerates_empty_library_without_cookies(tmp_path, monkeypatch):
    """No cookies at all is the first-run state: warn, download nothing, succeed."""
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(dl, "get_playlists", lambda: [])
    monkeypatch.setattr(dl, "get_selection", lambda: [])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="2026.07.04"))

    dl.main()  # no SystemExit


def test_scheduler_steps_use_own_interpreter(monkeypatch, tmp_path):
    """cron's PATH resolves python3 to Debian's bare interpreter; every step
    must run with the interpreter the scheduler itself runs under."""
    import sys, subprocess
    import scheduler
    monkeypatch.setattr(scheduler, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(scheduler, "RUNS_FILE", str(tmp_path / "runs.json"))
    seen = []
    monkeypatch.setattr(subprocess, "run",
                        lambda argv, **k: seen.append(argv) or subprocess.CompletedProcess(argv, 0))
    scheduler.run_downloader()
    assert seen and all(argv[0] == sys.executable for argv in seen)


def test_yt_dlp_resolves_next_to_interpreter(tmp_path, monkeypatch):
    """cron's PATH hides /usr/local/bin; the binary beside sys.executable wins."""
    import sys, os
    fake_bin = tmp_path / "bin"; fake_bin.mkdir()
    (fake_bin / "yt-dlp").write_text("#!/bin/sh\n")
    monkeypatch.setattr(sys, "executable", str(fake_bin / "python3"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert dl.yt_dlp_binary() == str(fake_bin / "yt-dlp")


def test_download_playlist_invokes_resolved_binary(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(dl, "yt_dlp_binary", lambda: "/opt/venv/bin/yt-dlp")
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: seen.setdefault("cmd", cmd) or subprocess.CompletedProcess(cmd, 0))
    dl.download_playlist({"title": "T", "url": "https://example.com", "count": 1})
    assert seen["cmd"][0] == "/opt/venv/bin/yt-dlp"


def test_download_url_targets_singles_and_honours_quality(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "AUDIO_QUALITY", "192")
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: captured.update(cmd=cmd) or subprocess.CompletedProcess(cmd, 0))

    dl.download_url("https://music.youtube.com/watch?v=abc")

    cmd = captured["cmd"]
    assert "https://music.youtube.com/watch?v=abc" in cmd
    assert any("/Singles/" in c for c in cmd)
    assert "-b:a 192k" in cmd[cmd.index("--postprocessor-args") + 1]


def test_player_client_args_default_lets_ytdlp_choose(monkeypatch):
    monkeypatch.delenv("YTDLP_PLAYER_CLIENT", raising=False)
    assert dl.player_client_args() == []


def test_player_client_args_site_override(monkeypatch):
    monkeypatch.setenv("YTDLP_PLAYER_CLIENT", " web,web_music ")
    assert dl.player_client_args() == ["--extractor-args", "youtube:player_client=web,web_music"]


def test_audio_quality_passed_to_ytdlp(tmp_path, monkeypatch):
    """yt-dlp's own default --audio-quality is 5, which it turns into "-q:a 5"
    (VBR ~130 kbps) ahead of our postprocessor args; libmp3lame then ignores
    "-b:a". The quality must reach yt-dlp itself as a bitrate."""
    captured = {}
    monkeypatch.setattr(dl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dl, "AUDIO_QUALITY", "320")
    monkeypatch.setattr(dl, "get_cookie_header", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: captured.update(cmd=cmd) or subprocess.CompletedProcess(cmd, 0))

    dl.download_playlist({"title": "T", "url": "https://example.com", "count": 1})

    cmd = captured["cmd"]
    assert cmd[cmd.index("--audio-quality") + 1] == "320K"
    assert "-b:a 320k" in cmd[cmd.index("--postprocessor-args") + 1]
