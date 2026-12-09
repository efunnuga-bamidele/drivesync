"""SQLite state store: sync runs, per-file status and the activity log."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL,
    status TEXT NOT NULL,
    files_new INTEGER NOT NULL DEFAULT 0,
    files_updated INTEGER NOT NULL DEFAULT 0,
    files_deleted INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS runs_folder ON runs(folder_id, started_at);
CREATE TABLE IF NOT EXISTS files (
    folder_id TEXT NOT NULL,
    path TEXT NOT NULL,
    state TEXT NOT NULL,
    size INTEGER,
    last_synced_at REAL,
    last_action TEXT,
    PRIMARY KEY (folder_id, path)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    folder_id TEXT,
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL,
    path TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

MAX_EVENTS = 20_000


class FileState(StrEnum):
    SYNCED = "synced"
    PENDING = "pending"
    LOCAL_ONLY = "local_only"
    REMOTE_ONLY = "remote_only"
    CONFLICT = "conflict"
    ERROR = "error"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class RunRow:
    id: int
    folder_id: str
    kind: str
    started_at: float
    finished_at: float | None
    status: RunStatus
    files_new: int
    files_updated: int
    files_deleted: int
    bytes: int
    error: str | None


@dataclass(frozen=True)
class FileRow:
    folder_id: str
    path: str
    state: FileState
    size: int | None
    last_synced_at: float | None
    last_action: str | None


@dataclass(frozen=True)
class EventRow:
    id: int
    run_id: int | None
    folder_id: str | None
    ts: float
    level: str
    message: str
    path: str | None


class StateDB:
    """Thread-safe wrapper; the agent writes, the GUI reads (WAL allows both)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._conn:
            yield self._conn

    # ---- runs ---------------------------------------------------------
    def start_run(self, folder_id: str, kind: str, now: float | None = None) -> int:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO runs (folder_id, kind, started_at, status) VALUES (?, ?, ?, ?)",
                (folder_id, kind, now or time.time(), RunStatus.RUNNING),
            )
            assert cur.lastrowid is not None
            return cur.lastrowid

    def finish_run(
        self,
        run_id: int,
        status: RunStatus,
        *,
        files_new: int = 0,
        files_updated: int = 0,
        files_deleted: int = 0,
        bytes_: int = 0,
        error: str | None = None,
        now: float | None = None,
    ) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE runs SET finished_at=?, status=?, files_new=?, files_updated=?,"
                " files_deleted=?, bytes=?, error=? WHERE id=?",
                (
                    now or time.time(),
                    status,
                    files_new,
                    files_updated,
                    files_deleted,
                    bytes_,
                    error,
                    run_id,
                ),
            )

    def fail_stale_runs(self) -> None:
        """Mark runs left 'running' by a crashed agent as failed."""
        with self._tx() as c:
            c.execute(
                "UPDATE runs SET status=?, finished_at=?, error=? WHERE status=?",
                (RunStatus.FAILED, time.time(), "Agent stopped during the run", RunStatus.RUNNING),
            )

    def runs(self, limit: int = 200, folder_id: str | None = None) -> list[RunRow]:
        sql = "SELECT * FROM runs"
        args: tuple[object, ...] = ()
        if folder_id:
            sql += " WHERE folder_id=?"
            args = (folder_id,)
        sql += " ORDER BY started_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*args, limit)).fetchall()
        return [RunRow(**{**dict(r), "status": RunStatus(r["status"])}) for r in rows]

    def last_finished(self, folder_id: str, kind: str) -> RunRow | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM runs WHERE folder_id=? AND kind=? AND finished_at IS NOT NULL"
                " ORDER BY finished_at DESC LIMIT 1",
                (folder_id, kind),
            ).fetchone()
        if row is None:
            return None
        return RunRow(**{**dict(row), "status": RunStatus(row["status"])})

    # ---- files --------------------------------------------------------
    def mark_synced(self, folder_id: str, path: str, size: int | None, action: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO files (folder_id, path, state, size, last_synced_at, last_action)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(folder_id, path) DO UPDATE SET state=excluded.state,"
                " size=excluded.size, last_synced_at=excluded.last_synced_at,"
                " last_action=excluded.last_action",
                (folder_id, path, FileState.SYNCED, size, time.time(), action),
            )

    def forget_file(self, folder_id: str, path: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM files WHERE folder_id=? AND path=?", (folder_id, path))

    def apply_scan(self, folder_id: str, entries: Iterable[tuple[str, FileState]]) -> None:
        """Replace file states from a full comparison, keeping last-synced times."""
        entries = list(entries)
        with self._tx() as c:
            c.execute("CREATE TEMP TABLE IF NOT EXISTS scan (path TEXT PRIMARY KEY, state TEXT)")
            c.execute("DELETE FROM scan")
            c.executemany("INSERT OR REPLACE INTO scan VALUES (?, ?)", entries)
            c.execute(
                "DELETE FROM files WHERE folder_id=? AND path NOT IN (SELECT path FROM scan)",
                (folder_id,),
            )
            c.execute(
                "INSERT INTO files (folder_id, path, state)"
                " SELECT ?, path, state FROM scan WHERE true"
                " ON CONFLICT(folder_id, path) DO UPDATE SET state=excluded.state",
                (folder_id,),
            )

    def files(self, folder_id: str) -> list[FileRow]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM files WHERE folder_id=? ORDER BY path", (folder_id,)
            ).fetchall()
        return [FileRow(**{**dict(r), "state": FileState(r["state"])}) for r in rows]

    def delete_folder(self, folder_id: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM files WHERE folder_id=?", (folder_id,))

    # ---- events -------------------------------------------------------
    def add_event(
        self,
        level: str,
        message: str,
        *,
        run_id: int | None = None,
        folder_id: str | None = None,
        path: str | None = None,
    ) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO events (run_id, folder_id, ts, level, message, path)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, folder_id, time.time(), level, message, path),
            )

    def prune_events(self, keep: int = MAX_EVENTS) -> None:
        with self._tx() as c:
            c.execute(
                "DELETE FROM events WHERE id <= (SELECT id FROM events ORDER BY id DESC"
                " LIMIT 1 OFFSET ?)",
                (keep,),
            )

    def events(self, limit: int = 500, run_id: int | None = None) -> list[EventRow]:
        sql = "SELECT * FROM events"
        args: tuple[object, ...] = ()
        if run_id is not None:
            sql += " WHERE run_id=?"
            args = (run_id,)
        sql += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*args, limit)).fetchall()
        return [EventRow(**dict(r)) for r in rows]

    # ---- meta ---------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
