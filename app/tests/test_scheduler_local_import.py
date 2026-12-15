"""The nightly local import step: off by default, a dry run or an execute run with a cap,
and skipped when the import folder is not mounted."""
import importlib
import sys


def _scheduler(monkeypatch, tmp_path, mode=None, limit=None, mounted=True):
    for key, value in (("LOCAL_IMPORT_NIGHTLY", mode), ("LOCAL_IMPORT_NIGHTLY_LIMIT", limit)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    folder = tmp_path / "import"
    if mounted:
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCAL_IMPORT_DIR", str(folder))
    import scheduler
    return importlib.reload(scheduler)


def test_off_by_default(monkeypatch, tmp_path):
    assert _scheduler(monkeypatch, tmp_path).local_import_argv() is None


def test_dry_run_reports_only_and_execute_moves_with_the_cap(monkeypatch, tmp_path):
    dry = _scheduler(monkeypatch, tmp_path, "dry-run").local_import_argv()
    assert dry[1:] == ["/app/scripts/vibe_local_import.py", "--limit", "200"]
    run = _scheduler(monkeypatch, tmp_path, "Execute", "25").local_import_argv()
    assert run[0] == sys.executable
    assert run[1:] == ["/app/scripts/vibe_local_import.py", "--limit", "25", "--execute"]


def test_skipped_without_an_import_folder_or_with_an_unknown_mode(monkeypatch, tmp_path):
    assert _scheduler(monkeypatch, tmp_path, "execute", mounted=False).local_import_argv() is None
    assert _scheduler(monkeypatch, tmp_path / "x", "yes").local_import_argv() is None
