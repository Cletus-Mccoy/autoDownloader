"""The DJ's own database (data/dj/dj.db). The player's library.db is never written.

Rows are keyed by the player's track id and remember the file's size and
mtime plus the analysis version, so a track is analysed again only when the
file changed or the analysis got better. Failures are remembered the same
way, so one unreadable file is not retried every night.
"""

import json
import os
import sqlite3
import time
from contextlib import contextmanager

from .analysis import ANALYSIS_VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis (
    track_id     INTEGER PRIMARY KEY,
    root         TEXT NOT NULL,
    relpath      TEXT NOT NULL,
    size         INTEGER NOT NULL,
    mtime        REAL NOT NULL,
    version      INTEGER NOT NULL,
    analyzed_at  REAL NOT NULL,
    duration     REAL,
    bpm          REAL,
    camelot      TEXT,
    key          TEXT,
    scale        TEXT,
    key_strength REAL,
    danceability REAL,
    replay_gain  REAL,
    energy       REAL,
    data         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analysis_bpm ON analysis (bpm);
CREATE INDEX IF NOT EXISTS idx_analysis_camelot ON analysis (camelot);
CREATE TABLE IF NOT EXISTS failures (
    track_id INTEGER PRIMARY KEY,
    size     INTEGER NOT NULL,
    mtime    REAL NOT NULL,
    version  INTEGER NOT NULL,
    error    TEXT NOT NULL,
    at       REAL NOT NULL
);
"""

COLUMNS = ("duration", "bpm", "camelot", "key", "scale", "key_strength",
           "danceability", "replay_gain", "energy")


def default_path(data_dir="/app/data"):
    return os.path.join(data_dir, "dj", "dj.db")


class Store:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass  # some bind mounts reject WAL
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def needs(self, track, version=ANALYSIS_VERSION):
        """True when this library row has no current analysis and no current failure."""
        key = (track["id"],)
        with self._conn() as c:
            for table in ("analysis", "failures"):
                row = c.execute(f"SELECT size, mtime, version FROM {table} WHERE track_id=?", key).fetchone()
                if row and row["size"] == track["size"] and row["mtime"] == track["mtime"] \
                        and row["version"] >= version:
                    return False
        return True

    def save(self, track, result):
        values = [result.get(col) for col in COLUMNS]
        with self._conn() as c:
            c.execute("DELETE FROM failures WHERE track_id=?", (track["id"],))
            c.execute(
                f"INSERT OR REPLACE INTO analysis (track_id, root, relpath, size, mtime, version, analyzed_at, "
                f"{', '.join(COLUMNS)}, data) VALUES ({', '.join('?' * (8 + len(COLUMNS)))})",
                [track["id"], track["root"], track["relpath"], track["size"], track["mtime"],
                 result.get("version", ANALYSIS_VERSION), time.time(), *values, json.dumps(result)])

    def fail(self, track, error, version=ANALYSIS_VERSION):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO failures VALUES (?, ?, ?, ?, ?, ?)",
                      (track["id"], track["size"], track["mtime"], version, str(error)[:500], time.time()))

    def get(self, track_id):
        """The full analysis (beat grid included) or None."""
        with self._conn() as c:
            row = c.execute("SELECT data, analyzed_at FROM analysis WHERE track_id=?", (track_id,)).fetchone()
        if not row:
            return None
        return {**json.loads(row["data"]), "track_id": track_id, "analyzed_at": row["analyzed_at"]}

    def summaries(self, track_ids=None):
        """The short columns only, for lists and the planner."""
        sql = f"SELECT track_id, {', '.join(COLUMNS)} FROM analysis"
        args = []
        if track_ids is not None:
            track_ids = list(track_ids)
            if not track_ids:
                return []
            sql += f" WHERE track_id IN ({', '.join('?' * len(track_ids))})"
            args = track_ids
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY track_id", args)]

    def prune(self, existing_ids):
        """Drop rows for tracks that left the library. Returns how many."""
        existing = set(existing_ids)
        removed = 0
        with self._conn() as c:
            for table in ("analysis", "failures"):
                stale = [r[0] for r in c.execute(f"SELECT track_id FROM {table}") if r[0] not in existing]
                for track_id in stale:
                    c.execute(f"DELETE FROM {table} WHERE track_id=?", (track_id,))
                removed += len(stale) if table == "analysis" else 0
        return removed

    def stats(self):
        with self._conn() as c:
            analyzed = c.execute("SELECT COUNT(*) FROM analysis").fetchone()[0]
            failed = c.execute("SELECT COUNT(*) FROM failures").fetchone()[0]
            current = c.execute("SELECT COUNT(*) FROM analysis WHERE version>=?", (ANALYSIS_VERSION,)).fetchone()[0]
        return {"analyzed": analyzed, "current": current, "failed": failed, "version": ANALYSIS_VERSION}
