"""cron starts jobs without the container's environment; cron_run puts it back."""
import os
import sys

from scripts import cron_run


def test_container_env_parses_pid1_environ(tmp_path):
    f = tmp_path / "environ"
    f.write_bytes(b"DJ_ANALYZE_NIGHTLY=on\0URL=http://h/?a=b\0EMPTY=\0junk\0")
    assert cron_run.container_env(str(f)) == {
        "DJ_ANALYZE_NIGHTLY": "on", "URL": "http://h/?a=b", "EMPTY": ""}


def test_container_env_unreadable_falls_back_to_defaults(tmp_path):
    assert cron_run.container_env(str(tmp_path / "missing")) == {}


def test_main_execs_scheduler_with_container_settings(monkeypatch):
    calls = []
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # what cron gives a job
    monkeypatch.setenv("ONLY_CRON", "1")
    monkeypatch.setattr(cron_run, "container_env",
                        lambda: {"PATH": "/usr/local/bin:/usr/bin", "DJ_ANALYZE_NIGHTLY": "on"})
    monkeypatch.setattr(os, "execve", lambda *a: calls.append(a))
    cron_run.main()
    (exe, argv, env), = calls
    assert exe == sys.executable and argv == [sys.executable, "/app/scripts/scheduler.py"]
    assert env["DJ_ANALYZE_NIGHTLY"] == "on" and env["PATH"].startswith("/usr/local/bin")
    assert env["ONLY_CRON"] == "1"
