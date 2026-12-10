"""Job / object / history persistence."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from cloudlogpicker import __version__
from cloudlogpicker.domain.models import JobSpec, JobState, ObjectState, RemoteObject
from cloudlogpicker.storage.db import Database


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class JobRecord:
    job_id: str
    spec: JobSpec
    queue_order: int
    state: JobState
    reason_code: str | None
    workspace: str
    created_at: str
    started_at: str | None
    ended_at: str | None
    bytes_total: int
    bytes_done: int
    objects_total: int
    objects_done: int
    objects_failed: int
    records_before: int | None
    records_after: int | None
    parse_errors: int
    error_code: str | None
    confirmed: int  # bytes total the user approved (0 = not approved)
    reconcile_rounds: int


@dataclass(frozen=True, slots=True)
class ObjectRecord:
    object_id: int
    job_id: str
    source_id: str
    key: str
    size: int
    etag: str | None
    version_id: str | None
    last_modified: str | None
    state: ObjectState
    attempts: int
    local_path: str | None
    sha256: str | None
    error_code: str | None

    def to_remote(self) -> RemoteObject:
        return RemoteObject(
            key=self.key,
            size=self.size,
            etag=self.etag,
            last_modified=datetime.fromisoformat(self.last_modified) if self.last_modified else None,
            version_id=self.version_id,
            source_id=self.source_id,
        )


def _job(row: Any) -> JobRecord:
    return JobRecord(
        job_id=row["job_id"],
        spec=JobSpec.from_json_dict(json.loads(row["spec_json"])),
        queue_order=row["queue_order"],
        state=JobState(row["state"]),
        reason_code=row["reason_code"],
        workspace=row["workspace"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        bytes_total=row["bytes_total"],
        bytes_done=row["bytes_done"],
        objects_total=row["objects_total"],
        objects_done=row["objects_done"],
        objects_failed=row["objects_failed"],
        records_before=row["records_before"],
        records_after=row["records_after"],
        parse_errors=row["parse_errors"],
        error_code=row["error_code"],
        confirmed=int(row["confirmed"]),
        reconcile_rounds=row["reconcile_rounds"],
    )


def _obj(row: Any) -> ObjectRecord:
    return ObjectRecord(
        object_id=row["object_id"],
        job_id=row["job_id"],
        source_id=row["source_id"],
        key=row["object_key"],
        size=row["size_bytes"],
        etag=row["etag"],
        version_id=row["version_id"],
        last_modified=row["last_modified"],
        state=ObjectState(row["state"]),
        attempts=row["attempts"],
        local_path=row["local_path"],
        sha256=row["sha256"],
        error_code=row["error_code"],
    )


class JobRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---- jobs -------------------------------------------------------------
    def create(self, spec: JobSpec, workspace: str | None = None, job_id: str | None = None) -> str:
        jid = job_id or str(uuid.uuid4())
        workspace = workspace or spec.workspace_root
        with self.db.tx() as c:
            nxt = c.execute("SELECT COALESCE(MAX(queue_order), 0) + 1 FROM jobs").fetchone()[0]
            c.execute(
                """INSERT INTO jobs(job_id, spec_json, queue_order, state, requested_start_utc,
                   requested_end_utc, workspace, output_dir, created_at, app_version)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    jid,
                    json.dumps(spec.to_json_dict(), ensure_ascii=False),
                    nxt,
                    JobState.QUEUED.value,
                    spec.period.start_utc.isoformat(),
                    spec.period.end_utc.isoformat(),
                    workspace,
                    spec.output_dir,
                    now_iso(),
                    __version__,
                ),
            )
        return jid

    def get(self, job_id: str) -> JobRecord:
        rows = self.db.query("SELECT * FROM jobs WHERE job_id=?", (job_id,))
        if not rows:
            raise KeyError(job_id)
        return _job(rows[0])

    def list_all(self) -> list[JobRecord]:
        return [_job(r) for r in self.db.query("SELECT * FROM jobs ORDER BY queue_order")]

    def next_queued(self) -> JobRecord | None:
        rows = self.db.query("SELECT * FROM jobs WHERE state=? ORDER BY queue_order LIMIT 1", (JobState.QUEUED.value,))
        return _job(rows[0]) if rows else None

    def set_state(
        self, job_id: str, state: JobState, *, reason: str | None = None, error_code: str | None = None
    ) -> None:
        ended = now_iso() if state.is_terminal or state.is_resumable else None
        with self.db.tx() as c:
            c.execute(
                """UPDATE jobs SET state=?, reason_code=?, error_code=?,
                   started_at=COALESCE(started_at, CASE WHEN ? THEN ? END),
                   ended_at=? WHERE job_id=?""",
                (state.value, reason, error_code, int(state.is_active), now_iso(), ended, job_id),
            )

    def requeue(self, job_id: str) -> None:
        """Resume keeps FIFO fairness: move to end of the queue."""
        with self.db.tx() as c:
            nxt = c.execute("SELECT COALESCE(MAX(queue_order), 0) + 1 FROM jobs").fetchone()[0]
            c.execute(
                "UPDATE jobs SET state=?, reason_code=NULL, error_code=NULL, queue_order=?, ended_at=NULL "
                "WHERE job_id=?",
                (JobState.QUEUED.value, nxt, job_id),
            )

    def update_counters(self, job_id: str, **values: int | None) -> None:
        allowed = {
            "bytes_total",
            "bytes_done",
            "objects_total",
            "objects_done",
            "objects_failed",
            "records_before",
            "records_after",
            "parse_errors",
            "confirmed",
            "reconcile_rounds",
        }
        cols = [k for k in values if k in allowed]
        if not cols:
            return
        sets = ", ".join(f"{k}=?" for k in cols)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE job_id=?", (*[values[k] for k in cols], job_id))  # noqa: S608

    def delete(self, job_id: str) -> None:
        self.db.execute("DELETE FROM jobs WHERE job_id=?", (job_id,))

    def recover_active(self) -> list[str]:
        """Convert crashed active jobs to PAUSED(recovered) at startup."""
        active = [s.value for s in JobState if s.is_active]
        q = ",".join("?" * len(active))
        rows = self.db.query(f"SELECT job_id FROM jobs WHERE state IN ({q})", tuple(active))  # noqa: S608
        ids = [r["job_id"] for r in rows]
        for jid in ids:
            self.set_state(jid, JobState.PAUSED, reason="recovered")
        # objects mid-download are reset to pending; .part files are discarded by the runner
        self.db.execute(
            "UPDATE objects SET state=?, bytes_done=0 WHERE state=?",
            (ObjectState.PENDING.value, ObjectState.DOWNLOADING.value),
        )
        return ids

    # ---- objects ----------------------------------------------------------
    def upsert_objects(self, job_id: str, objs: list[RemoteObject]) -> tuple[int, int]:
        """Insert new objects; mark changed ones. Returns (added, changed)."""
        added = changed = 0
        with self.db.tx() as c:
            for o in objs:
                lm = o.last_modified.isoformat() if o.last_modified else None
                row = c.execute(
                    "SELECT object_id, etag, size_bytes, version_id, state FROM objects "
                    "WHERE job_id=? AND source_id=? AND object_key=?",
                    (job_id, o.source_id, o.key),
                ).fetchone()
                if row is None:
                    c.execute(
                        """INSERT INTO objects(job_id, source_id, object_key, size_bytes, etag, version_id,
                           last_modified, state) VALUES (?,?,?,?,?,?,?,?)""",
                        (job_id, o.source_id, o.key, o.size, o.etag, o.version_id, lm, ObjectState.PENDING.value),
                    )
                    added += 1
                elif (row["etag"], row["size_bytes"], row["version_id"]) != (o.etag, o.size, o.version_id):
                    c.execute(
                        """UPDATE objects SET size_bytes=?, etag=?, version_id=?, last_modified=?, state=?,
                           sha256=NULL, bytes_done=0, error_code=? WHERE object_id=?""",
                        (
                            o.size,
                            o.etag,
                            o.version_id,
                            lm,
                            ObjectState.CHANGED.value,
                            "SOURCE_CHANGED",
                            row["object_id"],
                        ),
                    )
                    changed += 1
        return added, changed

    def objects(self, job_id: str, states: tuple[ObjectState, ...] | None = None) -> list[ObjectRecord]:
        if states:
            q = ",".join("?" * len(states))
            rows = self.db.query(
                f"SELECT * FROM objects WHERE job_id=? AND state IN ({q}) ORDER BY object_key",  # noqa: S608
                (job_id, *[s.value for s in states]),
            )
        else:
            rows = self.db.query("SELECT * FROM objects WHERE job_id=? ORDER BY object_key", (job_id,))
        return [_obj(r) for r in rows]

    def mark_object(
        self,
        object_id: int,
        state: ObjectState,
        *,
        local_path: str | None = None,
        sha256: str | None = None,
        error_code: str | None = None,
        size: int | None = None,
        etag: str | None = None,
        inc_attempt: bool = False,
    ) -> None:
        self.db.execute(
            """UPDATE objects SET state=?, local_path=COALESCE(?, local_path), sha256=?,
               error_code=?, attempts=attempts+?, size_bytes=COALESCE(?, size_bytes),
               etag=COALESCE(?, etag) WHERE object_id=?""",
            (state.value, local_path, sha256, error_code, int(inc_attempt), size, etag, object_id),
        )

    def reset_failed(self, job_id: str) -> int:
        rows = self.db.query(
            "SELECT COUNT(*) AS n FROM objects WHERE job_id=? AND state IN (?,?)",
            (job_id, ObjectState.FAILED.value, ObjectState.DOWNLOADING.value),
        )
        self.db.execute(
            "UPDATE objects SET state=?, error_code=NULL, bytes_done=0 WHERE job_id=? AND state IN (?,?)",
            (ObjectState.PENDING.value, job_id, ObjectState.FAILED.value, ObjectState.DOWNLOADING.value),
        )
        return int(rows[0]["n"])

    def add_attempt(
        self, job_id: str, object_id: int | None, stage: str, attempt_no: int, error_code: str | None, msg: str
    ) -> None:
        self.db.execute(
            "INSERT INTO attempts(job_id, object_id, stage, attempt_no, time, error_code, safe_message) "
            "VALUES (?,?,?,?,?,?,?)",
            (job_id, object_id, stage, attempt_no, now_iso(), error_code, msg[:500]),
        )

    def add_artifact(self, job_id: str, path: str, kind: str, size: int, sha256: str) -> None:
        self.db.execute(
            "INSERT INTO artifacts(job_id, path, kind, size, sha256) VALUES (?,?,?,?,?)",
            (job_id, path, kind, size, sha256),
        )

    def artifacts(self, job_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.query("SELECT * FROM artifacts WHERE job_id=?", (job_id,))]

    # ---- performance samples ---------------------------------------------
    def add_perf_sample(
        self, provider: str, log_type: str, stage: str, nbytes: int, files: int, elapsed_ms: int
    ) -> None:
        self.db.execute(
            "INSERT INTO performance_samples(provider, log_type, stage, bytes, file_count, elapsed_ms, recorded_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (provider, log_type, stage, nbytes, files, elapsed_ms, now_iso()),
        )

    def perf_samples(self, provider: str, log_type: str, stage: str, limit: int = 20) -> list[tuple[int, int, int]]:
        rows = self.db.query(
            "SELECT bytes, file_count, elapsed_ms FROM performance_samples WHERE provider=? AND log_type=? "
            "AND stage=? ORDER BY sample_id DESC LIMIT ?",
            (provider, log_type, stage, limit),
        )
        return [(r["bytes"], r["file_count"], r["elapsed_ms"]) for r in rows]

    # ---- history ----------------------------------------------------------
    def history(self) -> list[JobRecord]:
        """Finished jobs (terminal or resumable), newest first."""
        return [
            j
            for j in reversed(self.list_all())
            if j.state.is_terminal or j.state in (JobState.PARTIAL_FAILED, JobState.FAILED, JobState.PARSE_ERROR)
        ]

    def delete_history(self, job_ids: list[str]) -> int:
        """Delete only terminal jobs. Unfinished/resumable jobs are kept. Output files untouched."""
        n = 0
        for jid in job_ids:
            try:
                rec = self.get(jid)
            except KeyError:
                continue
            if rec.state.is_terminal:
                self.delete(jid)
                n += 1
        return n

    def purge_history_older_than(self, days: int, now: datetime | None = None) -> int:
        if days <= 0:
            return 0
        cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
        old = [
            j.job_id
            for j in self.list_all()
            if j.state.is_terminal and j.ended_at and datetime.fromisoformat(j.ended_at) < cutoff
        ]
        return self.delete_history(old)
