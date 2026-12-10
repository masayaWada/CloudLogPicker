"""SQLite database with versioned migrations (WAL, foreign keys, backup before migrate)."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # v1
    """
    CREATE TABLE schema_meta (version INTEGER NOT NULL);
    INSERT INTO schema_meta(version) VALUES (0);
    CREATE TABLE jobs (
        job_id TEXT PRIMARY KEY,
        spec_json TEXT NOT NULL,
        queue_order INTEGER NOT NULL,
        state TEXT NOT NULL,
        reason_code TEXT,
        requested_start_utc TEXT NOT NULL,
        requested_end_utc TEXT NOT NULL,
        workspace TEXT NOT NULL,
        output_dir TEXT NOT NULL,
        created_at TEXT NOT NULL,
        started_at TEXT,
        ended_at TEXT,
        bytes_total INTEGER NOT NULL DEFAULT 0,
        bytes_done INTEGER NOT NULL DEFAULT 0,
        objects_total INTEGER NOT NULL DEFAULT 0,
        objects_done INTEGER NOT NULL DEFAULT 0,
        objects_failed INTEGER NOT NULL DEFAULT 0,
        records_before INTEGER,
        records_after INTEGER,
        parse_errors INTEGER NOT NULL DEFAULT 0,
        error_code TEXT,
        confirmed INTEGER NOT NULL DEFAULT 0,
        reconcile_rounds INTEGER NOT NULL DEFAULT 0,
        app_version TEXT NOT NULL
    );
    CREATE INDEX jobs_queue ON jobs(queue_order);
    CREATE TABLE objects (
        object_id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        object_key TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        etag TEXT,
        version_id TEXT,
        last_modified TEXT,
        state TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        local_path TEXT,
        sha256 TEXT,
        error_code TEXT,
        bytes_done INTEGER NOT NULL DEFAULT 0,
        UNIQUE(job_id, source_id, object_key)
    );
    CREATE INDEX objects_job_state ON objects(job_id, state);
    CREATE TABLE attempts (
        attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
        object_id INTEGER REFERENCES objects(object_id) ON DELETE CASCADE,
        stage TEXT NOT NULL,
        attempt_no INTEGER NOT NULL,
        time TEXT NOT NULL,
        error_code TEXT,
        safe_message TEXT
    );
    CREATE TABLE artifacts (
        artifact_id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        kind TEXT NOT NULL,
        size INTEGER NOT NULL,
        sha256 TEXT NOT NULL
    );
    CREATE TABLE performance_samples (
        sample_id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        log_type TEXT NOT NULL,
        stage TEXT NOT NULL,
        bytes INTEGER NOT NULL,
        file_count INTEGER NOT NULL,
        elapsed_ms INTEGER NOT NULL,
        recorded_at TEXT NOT NULL
    );
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


class MigrationError(RuntimeError):
    pass


class Database:
    """Thread-safe wrapper: one connection guarded by a lock (single writer)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._connect()
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def current_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_meta'"
            ).fetchone()
            if row is None:
                return 0
            return int(self._conn.execute("SELECT version FROM schema_meta").fetchone()[0])

    def migrate(self, migrations: list[str] | None = None) -> None:
        migs = MIGRATIONS if migrations is None else migrations
        current = self.current_version()
        if current > len(migs):
            raise MigrationError("database is newer than this application")
        if current == len(migs):
            return
        backup: Path | None = None
        if current > 0:
            backup = self.path.with_name(f"{self.path.name}.v{current}.bak")
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(FULL)")
            shutil.copy2(self.path, backup)
        try:
            with self._lock:
                for idx in range(current, len(migs)):
                    # migration SQL is static code; idx is an int
                    self._conn.executescript(
                        "BEGIN;" + migs[idx] + f"; UPDATE schema_meta SET version={int(idx) + 1}; COMMIT;"  # noqa: S608
                    )
        except sqlite3.Error as exc:
            with self._lock:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            log.error("db_migration_failed")
            raise MigrationError(f"migration failed; backup kept at {backup.name if backup else 'n/a'}") from exc

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
        with self.tx() as c:
            c.execute(sql, params)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
