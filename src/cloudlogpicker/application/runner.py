"""Executes one job through all stages. Runs on a worker thread, never on the GUI thread."""

from __future__ import annotations

import errno
import hashlib
import io
import logging
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cloudlogpicker.application.fsops import rename_no_overwrite
from cloudlogpicker.application.listing import list_candidates
from cloudlogpicker.domain.errors import (
    AuthError,
    CanceledError,
    CloudLogPickerError,
    DiskFullError,
    ErrorCode,
    SourceChangedError,
    WorkspaceDeleteError,
)
from cloudlogpicker.domain.models import JobSpec, JobState, ObjectState, OutputMode, can_transition
from cloudlogpicker.domain.timeutil import SearchWindow, search_window, utc_to_jst
from cloudlogpicker.processors.base import Quarantine, SchemaMismatch
from cloudlogpicker.processors.excel import ExcelResult, export_excel
from cloudlogpicker.processors.rawzip import build_raw_zip
from cloudlogpicker.processors.registry import merger_for
from cloudlogpicker.processors.vpc_text import MissingTimeField
from cloudlogpicker.providers.base import CancelToken, ObjectStore
from cloudlogpicker.services.capacity import (
    MERGED_EXPANSION,
    CapacityPlan,
    estimate_capacity,
    has_room,
    needs_warning,
)
from cloudlogpicker.services.estimate import TimeEstimate, estimate_time
from cloudlogpicker.services.hashing import sha256_file
from cloudlogpicker.services.manifest import ManifestData, write_manifest
from cloudlogpicker.services.naming import safe_relative_path
from cloudlogpicker.services.progress import ProgressTracker
from cloudlogpicker.services.retry import backoff_delay
from cloudlogpicker.services.workspace import Workspace
from cloudlogpicker.storage.repository import JobRecord, JobRepository, ObjectRecord, now_iso

log = logging.getLogger(__name__)

MAX_RECONCILE_ROUNDS = 1  # design proposal (docs/07)
CHUNK = 1024 * 1024


class IllegalTransition(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Preflight:
    object_count: int
    total_bytes: int
    remaining_bytes: int
    capacity: CapacityPlan
    estimate: TimeEstimate
    warn: bool


@dataclass(frozen=True, slots=True)
class RunnerConfig:
    capacity_margin_bytes: int = 1_000_000_000
    capacity_margin_ratio: float = 0.10
    sleep: Callable[[float], None] = time.sleep
    free_space: Callable[[Path], int] | None = None


EventSink = Callable[[str, str, dict[str, Any]], None]


class _HashingWriter(io.RawIOBase):
    def __init__(self, fp: Any, on_bytes: Callable[[int], None], check_room: Callable[[int], None]) -> None:
        self.fp = fp
        self.h = hashlib.sha256()
        self.n = 0
        self._on = on_bytes
        self._check = check_room

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:
        mv = memoryview(b)
        self._check(len(mv))
        try:
            self.fp.write(mv)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise DiskFullError("no space left on device") from exc
            raise
        self.h.update(mv)
        self.n += len(mv)
        self._on(len(mv))
        return len(mv)


class JobRunner:
    def __init__(
        self,
        repo: JobRepository,
        store_factory: Callable[[JobSpec], ObjectStore],
        config: RunnerConfig | None = None,
        events: EventSink | None = None,
    ) -> None:
        self.repo = repo
        self.store_factory = store_factory
        self.cfg = config or RunnerConfig()
        self.events = events or (lambda *_: None)
        self.progress = ProgressTracker()

    # ------------------------------------------------------------------ helpers
    def _state(self, job: JobRecord | str, dst: JobState, **kw: Any) -> None:
        jid = job if isinstance(job, str) else job.job_id
        cur = self.repo.get(jid).state
        if cur != dst and not can_transition(cur, dst):
            raise IllegalTransition(f"{cur} -> {dst}")
        self.repo.set_state(jid, dst, **kw)
        self.progress.set_stage(dst.value)
        self.events(jid, "state", {"state": dst.value, **{k: v for k, v in kw.items() if v is not None}})

    def preflight(self, job: JobRecord) -> Preflight:
        spec = job.spec
        objs = self.repo.objects(job.job_id)
        total = sum(o.size for o in objs)
        remaining = sum(o.size for o in objs if o.state is not ObjectState.SUCCEEDED)
        ws_root = Path(spec.workspace_root)
        cap = estimate_capacity(
            log_type=spec.log_type,
            output_mode=spec.output_mode,
            remaining_source_bytes=remaining,
            total_source_bytes=total,
            file_count=len(objs),
            workspace=ws_root,
            output_dir=Path(spec.output_dir),
            margin_bytes=self.cfg.capacity_margin_bytes,
            margin_ratio=self.cfg.capacity_margin_ratio,
            free_space=self.cfg.free_space,
            excel=spec.excel_output and spec.output_mode is OutputMode.MERGED,
        )
        dl = self.repo.perf_samples(spec.provider.value, spec.log_type.value, "download")
        pr = self.repo.perf_samples(spec.provider.value, spec.log_type.value, "process")
        excel_bytes = (
            int(total * MERGED_EXPANSION[spec.log_type])
            if spec.excel_output and spec.output_mode is OutputMode.MERGED
            else 0
        )
        est = estimate_time(total, len(objs), spec.output_mode, dl, pr, spec.parallelism, excel_bytes)
        return Preflight(len(objs), total, remaining, cap, est, needs_warning(total, est.seconds))

    # ------------------------------------------------------------------ main
    def run(self, job_id: str, cancel: CancelToken) -> JobState:
        job = self.repo.get(job_id)
        ws = Workspace(Path(job.spec.workspace_root), job_id)
        try:
            return self._run(job, ws, cancel)
        except CanceledError:
            return self._handle_cancel(job_id, ws, cancel)
        except AuthError as exc:
            self._state(job_id, JobState.PAUSED, reason="auth", error_code=exc.code.value)
            return JobState.PAUSED
        except DiskFullError as exc:
            self._state(job_id, JobState.PAUSED, reason="disk", error_code=exc.code.value)
            return JobState.PAUSED
        except CloudLogPickerError as exc:
            self.repo.add_attempt(job_id, None, "job", 1, exc.code.value, exc.safe_message)
            self._state(job_id, JobState.FAILED, error_code=exc.code.value)
            return JobState.FAILED
        except Exception:
            log.exception("job_unexpected_error")
            self._state(job_id, JobState.FAILED, error_code=ErrorCode.UNKNOWN.value)
            return JobState.FAILED

    @staticmethod
    def _cleanup(ws: Workspace) -> bool:
        """Delete the job workspace after the outcome is decided; failure never changes the outcome."""
        try:
            ws.delete()
        except WorkspaceDeleteError as exc:
            log.warning("workspace_cleanup_failed", extra={"error_type": exc.safe_message})
            return False
        return True

    def _handle_cancel(self, job_id: str, ws: Workspace, cancel: CancelToken) -> JobState:
        if cancel.reason == "cancel":
            # Worker threads are joined before we get here (executor context exits first).
            # The job is canceled either way; a leftover workspace is reported, not hidden.
            code = None if self._cleanup(ws) else ErrorCode.WORKSPACE_DELETE_FAILED.value
            self._state(job_id, JobState.CANCELED, reason="user", error_code=code)
            return JobState.CANCELED
        reason = cancel.reason if cancel.reason in ("user", "shutdown", "auth", "disk") else "user"
        self._state(job_id, JobState.PAUSED, reason=reason)
        return JobState.PAUSED

    def _run(self, job: JobRecord, ws: Workspace, cancel: CancelToken) -> JobState:
        spec = job.spec
        window = search_window(spec.period, spec.log_type)
        store = self.store_factory(spec)
        ws.create()
        ws.discard_parts()

        if job.state is JobState.QUEUED:
            self._state(job, JobState.DISCOVERING)
        existing = self.repo.objects(job.job_id)
        if not existing:
            found = list_candidates(spec, store, window, cancel)
            self.repo.upsert_objects(job.job_id, found)
            if not found:
                self._state(job, JobState.NO_OBJECTS)
                self._write_empty_manifest(job.job_id, window, "NO_OBJECTS")
                self._cleanup(ws)
                return JobState.NO_OBJECTS
        else:
            self._verify_local(job.job_id)

        while True:
            st = self._preflight_and_download(job.job_id, ws, store, cancel)
            if st is not None:
                return st
            # reconcile
            self._state(job.job_id, JobState.RECONCILING)
            rounds = self.repo.get(job.job_id).reconcile_rounds
            found = list_candidates(spec, store, window, cancel)
            added, changed = self.repo.upsert_objects(job.job_id, found)
            missing = {o.key for o in self.repo.objects(job.job_id)} - {o.key for o in found}
            if missing:
                self.events(job.job_id, "warning", {"code": "objects_disappeared", "count": len(missing)})
            if added or changed:
                if rounds >= MAX_RECONCILE_ROUNDS:
                    self._state(job.job_id, JobState.PARTIAL_FAILED, error_code=ErrorCode.SOURCE_STILL_CHANGING.value)
                    return JobState.PARTIAL_FAILED
                self.repo.update_counters(job.job_id, reconcile_rounds=rounds + 1)
                self.events(job.job_id, "reconcile", {"added": added, "changed": changed})
                continue
            break
        unfinished = [o for o in self.repo.objects(job.job_id) if o.state is not ObjectState.SUCCEEDED]
        if unfinished:
            # Never produce output silently missing objects.
            self._state(job.job_id, JobState.PARTIAL_FAILED, error_code=ErrorCode.SOURCE_STILL_CHANGING.value)
            return JobState.PARTIAL_FAILED
        return self._process(job.job_id, ws, window, cancel)

    def _verify_local(self, job_id: str) -> None:
        """On resume: verify already-downloaded files (size + SHA-256); re-fetch if not intact."""
        for o in self.repo.objects(job_id, (ObjectState.SUCCEEDED,)):
            p = Path(o.local_path) if o.local_path else None
            if p is None or not p.is_file() or p.stat().st_size != o.size or sha256_file(p) != o.sha256:
                self.repo.mark_object(o.object_id, ObjectState.PENDING, error_code="LOCAL_INVALID")

    def _preflight_and_download(
        self, job_id: str, ws: Workspace, store: ObjectStore, cancel: CancelToken
    ) -> JobState | None:
        job = self.repo.get(job_id)
        if job.state is not JobState.PREFLIGHT:
            self._state(job_id, JobState.PREFLIGHT)
        pf = self.preflight(job)
        self.repo.update_counters(job_id, bytes_total=pf.total_bytes, objects_total=pf.object_count)
        self.events(job_id, "preflight", {"preflight": pf})
        if not pf.capacity.ok:
            self._state(job_id, JobState.PAUSED, reason="disk", error_code=ErrorCode.INSUFFICIENT_CAPACITY.value)
            return JobState.PAUSED
        if pf.warn and job.confirmed < pf.total_bytes:
            self._state(job_id, JobState.AWAIT_CONFIRM)
            return JobState.AWAIT_CONFIRM
        self._state(job_id, JobState.DOWNLOADING)
        failed = self._download_all(job_id, ws, store, cancel)
        if failed:
            self._state(job_id, JobState.PARTIAL_FAILED, error_code=failed)
            return JobState.PARTIAL_FAILED
        return None

    # ------------------------------------------------------------------ download
    def _download_all(self, job_id: str, ws: Workspace, store: ObjectStore, cancel: CancelToken) -> str | None:
        job = self.repo.get(job_id)
        spec = job.spec
        todo = self.repo.objects(job_id, (ObjectState.PENDING, ObjectState.CHANGED, ObjectState.FAILED))
        done = self.repo.objects(job_id, (ObjectState.SUCCEEDED,))
        total = sum(o.size for o in self.repo.objects(job_id))
        self.progress.reset_totals(total, len(todo) + len(done), sum(o.size for o in done), len(done))
        reserve = self.cfg.capacity_margin_bytes
        t0 = time.monotonic()
        first_error: str | None = None
        fatal: BaseException | None = None
        dl_bytes = 0
        with ThreadPoolExecutor(max_workers=max(1, min(spec.parallelism, 20))) as pool:
            pending: dict[Future[int], ObjectRecord] = {}
            it = iter(todo)
            while True:
                while fatal is None and not cancel.is_set and len(pending) < spec.parallelism:
                    nxt = next(it, None)
                    if nxt is None:
                        break
                    pending[pool.submit(self._download_one, job_id, ws, store, nxt, cancel, reserve)] = nxt
                if not pending:
                    break
                fin, _ = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for fut in fin:
                    o = pending.pop(fut)
                    try:
                        dl_bytes += fut.result()
                    except (CanceledError, AuthError, DiskFullError) as exc:
                        if fatal is None:
                            fatal = exc
                            if not cancel.is_set:
                                # stop the remaining workers; reason drives pause code
                                cancel.set(
                                    "auth"
                                    if isinstance(exc, AuthError)
                                    else "disk"
                                    if isinstance(exc, DiskFullError)
                                    else cancel.reason
                                )
                    except CloudLogPickerError as exc:
                        first_error = first_error or exc.code.value
                        self.events(job_id, "object_failed", {"key": o.key, "code": exc.code.value})
        self._sync_counters(job_id)
        elapsed = int((time.monotonic() - t0) * 1000)
        if dl_bytes and elapsed > 0:
            self.repo.add_perf_sample(
                spec.provider.value, spec.log_type.value, "download", dl_bytes, len(todo), elapsed
            )
        if fatal is not None:
            if isinstance(fatal, AuthError | DiskFullError) and cancel.reason in ("auth", "disk"):
                raise fatal
            raise CanceledError(cancel.reason)
        if cancel.is_set:
            raise CanceledError(cancel.reason)
        return first_error

    def _sync_counters(self, job_id: str) -> None:
        objs = self.repo.objects(job_id)
        ok = [o for o in objs if o.state is ObjectState.SUCCEEDED]
        self.repo.update_counters(
            job_id,
            bytes_done=sum(o.size for o in ok),
            objects_done=len(ok),
            objects_failed=sum(1 for o in objs if o.state is ObjectState.FAILED),
        )

    def _download_one(
        self, job_id: str, ws: Workspace, store: ObjectStore, o: ObjectRecord, cancel: CancelToken, reserve: int
    ) -> int:
        final = ws.object_path(o.object_id)
        part = ws.part_path(final)
        attempt = 0
        max_retries = self.repo.get(job_id).spec.max_retries
        while True:
            attempt += 1
            cancel.raise_if_set()
            self.repo.mark_object(o.object_id, ObjectState.DOWNLOADING, inc_attempt=True)
            self.progress.begin(o.object_id)
            since_check = [0]

            def check_room(n: int, acc: list[int] = since_check) -> None:
                # re-check free space every ~16 MB written (and before the first write)
                if acc[0] == 0 or acc[0] >= 16 * CHUNK:
                    acc[0] = 0
                    if not has_room(final.parent, max(n, o.size), reserve, self.cfg.free_space):
                        raise DiskFullError("free space below reserve")
                acc[0] += n

            try:
                with part.open("wb") as fp:
                    w = _HashingWriter(fp, lambda n: self.progress.add(o.object_id, n), check_room)
                    store.download(o.to_remote(), w, lambda _n: None, cancel)  # type: ignore[arg-type]
                    fp.flush()
                if w.n != o.size:
                    raise CloudLogPickerError("size mismatch", code=ErrorCode.SIZE_MISMATCH)
                if final.exists():
                    final.unlink()
                part.replace(final)
                self.repo.mark_object(o.object_id, ObjectState.SUCCEEDED, local_path=str(final), sha256=w.h.hexdigest())
                self.progress.complete(o.object_id, o.size)
                return o.size
            except CanceledError:
                self.progress.abort(o.object_id)
                part.unlink(missing_ok=True)
                self.repo.mark_object(o.object_id, ObjectState.PENDING)
                raise
            except (AuthError, DiskFullError) as exc:
                self.progress.abort(o.object_id)
                part.unlink(missing_ok=True)
                self.repo.mark_object(o.object_id, ObjectState.PENDING, error_code=exc.code.value)
                raise
            except SourceChangedError as exc:
                self.progress.abort(o.object_id)
                part.unlink(missing_ok=True)
                self.repo.add_attempt(job_id, o.object_id, "download", attempt, exc.code.value, exc.safe_message)
                # Not a failure: reconcile re-lists and fetches the new version (bounded rounds).
                self.repo.mark_object(o.object_id, ObjectState.CHANGED, error_code=exc.code.value)
                self.events(job_id, "source_changed", {"key": o.key})
                return 0
            except CloudLogPickerError as exc:
                self.progress.abort(o.object_id)
                part.unlink(missing_ok=True)
                self.repo.add_attempt(job_id, o.object_id, "download", attempt, exc.code.value, exc.safe_message)
                if exc.retryable and attempt <= max_retries:
                    self.events(job_id, "retry", {"key": o.key, "attempt": attempt})
                    if cancel.wait(backoff_delay(attempt)) or cancel.is_set:
                        raise CanceledError(cancel.reason) from None
                    continue
                self.repo.mark_object(o.object_id, ObjectState.FAILED, error_code=exc.code.value)
                self.progress.fail(o.object_id)
                raise
            except OSError as exc:
                self.progress.abort(o.object_id)
                part.unlink(missing_ok=True)
                if exc.errno == errno.ENOSPC:
                    raise DiskFullError("no space left on device") from exc
                self.repo.mark_object(o.object_id, ObjectState.FAILED, error_code=ErrorCode.UNKNOWN.value)
                self.progress.fail(o.object_id)
                raise CloudLogPickerError("local I/O error") from exc

    # ------------------------------------------------------------------ processing
    def _object_entries(self, job_id: str) -> list[dict[str, Any]]:
        return [
            {
                "key": o.key,
                "source_id": o.source_id,
                "size": o.size,
                "etag": o.etag,
                "version_id": o.version_id,
                "last_modified": o.last_modified,
                "sha256": o.sha256,
                "status": o.state.value,
                "attempts": o.attempts,
                **({"error_code": o.error_code} if o.error_code and o.state is not ObjectState.SUCCEEDED else {}),
            }
            for o in self.repo.objects(job_id)
        ]

    def _summary(self, job_id: str, extra: dict[str, Any]) -> dict[str, Any]:
        objs = self.repo.objects(job_id)
        return {
            "expected_objects": len(objs),
            "succeeded": sum(1 for o in objs if o.state is ObjectState.SUCCEEDED),
            "failed": sum(1 for o in objs if o.state is ObjectState.FAILED),
            "pending": sum(1 for o in objs if o.state not in (ObjectState.SUCCEEDED, ObjectState.FAILED)),
            "source_bytes": sum(o.size for o in objs),
            **extra,
        }

    def _manifest_bytes(self, data: ManifestData, job_id: str) -> bytes:
        buf = io.StringIO()
        write_manifest(buf, data, self._object_entries(job_id))
        return buf.getvalue().encode("utf-8")

    def _reserve_base(self, out_dir: Path, base: str, suffixes: list[str]) -> str:
        """Pick a base name such that none of ``base + suffix`` exist (no overwrite)."""
        n = 1
        while True:
            cand = base if n == 1 else f"{base} ({n})"
            if not any((out_dir / f"{cand}{s}").exists() for s in suffixes):
                return cand
            n += 1

    def _write_empty_manifest(self, job_id: str, window: SearchWindow, status: str) -> None:
        job = self.repo.get(job_id)
        out_dir = Path(job.spec.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        base = self._reserve_base(out_dir, job.spec.output_basename, [".manifest.json"])
        data = ManifestData(job_id, status, job.spec, window, job.started_at, now_iso(), self._summary(job_id, {}))
        target = out_dir / f"{base}.manifest.json"
        tmp = out_dir / f".{base}.manifest.json.{job_id}.tmp"
        tmp.write_bytes(self._manifest_bytes(data, job_id))
        rename_no_overwrite(tmp, target)
        self.repo.add_artifact(job_id, str(target), "manifest", target.stat().st_size, sha256_file(target))

    def _process(self, job_id: str, ws: Workspace, window: SearchWindow, cancel: CancelToken) -> JobState:
        self._state(job_id, JobState.PROCESSING)
        job = self.repo.get(job_id)
        spec = job.spec
        out_dir = Path(spec.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        objs = self.repo.objects(job_id, (ObjectState.SUCCEEDED,))
        inputs = [(o.key, Path(o.local_path or "")) for o in objs]
        # Integrity: every downloaded file must still match its recorded hash before output.
        for o in objs:
            if sha256_file(Path(o.local_path or "")) != o.sha256:
                raise CloudLogPickerError("workspace file changed", code=ErrorCode.CHECKSUM_MISMATCH)
        total = sum(o.size for o in objs)
        self.progress.reset_totals(total, len(objs), 0, 0)
        done = [0]

        def on_progress(n: int) -> None:
            done[0] += n
            self.events(job_id, "process_progress", {"done": done[0], "total": total})

        t0 = time.monotonic()
        if spec.output_mode is OutputMode.RAW_ZIP:
            state = self._raw_zip(job_id, out_dir, inputs, window, cancel, on_progress)
        else:
            state = self._merged(job_id, out_dir, inputs, window, ws, cancel, on_progress)
        elapsed = int((time.monotonic() - t0) * 1000)
        if total and elapsed:
            self.repo.add_perf_sample(spec.provider.value, spec.log_type.value, "process", total, len(objs), elapsed)
        if state in (JobState.COMPLETED, JobState.NO_RECORDS):
            self._cleanup(ws)
        return state

    def _raw_zip(self, job_id, out_dir, inputs, window, cancel, on_progress) -> JobState:  # type: ignore[no-untyped-def]
        job = self.repo.get(job_id)
        base = self._reserve_base(out_dir, job.spec.output_basename, [".zip", ".zip.sha256"])
        mapping = {str(safe_relative_path(k)): k for k, _ in inputs if str(safe_relative_path(k)) != k}
        data = ManifestData(
            job_id,
            "COMPLETED",
            job.spec,
            window,
            job.started_at,
            None,
            self._summary(job_id, {"records_before": None, "records_after": None, "parse_errors": 0}),
            warnings=["raw_zip_contains_buffer_and_out_of_period_records"],
            path_mapping_note=(
                "Some keys were percent-encoded for Windows-safe entry names: " + str(mapping) if mapping else None
            ),
        )
        data.outputs = [{"name": f"{base}.zip", "sha256": "see external .sha256 file"}]
        manifest = self._manifest_bytes(data, job_id)
        tmp = out_dir / f".{base}.zip.{job_id}.tmp"
        try:
            build_raw_zip(inputs, tmp, manifest, cancel, on_progress)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        self._state(job_id, JobState.VERIFYING)
        import zipfile

        with zipfile.ZipFile(tmp) as zf:
            bad = zf.testzip()
            names = set(zf.namelist())
        expected = {str(safe_relative_path(k)) for k, _ in inputs} | {"manifest.json"}
        if bad is not None or names != expected:
            tmp.unlink(missing_ok=True)
            self._state(job_id, JobState.FAILED, error_code=ErrorCode.CHECKSUM_MISMATCH.value)
            return JobState.FAILED
        final = out_dir / f"{base}.zip"
        rename_no_overwrite(tmp, final)
        digest = sha256_file(final)
        sha_file = out_dir / f"{base}.zip.sha256"
        sha_tmp = out_dir / f".{base}.zip.sha256.{job_id}.tmp"
        sha_tmp.write_text(f"{digest}  {final.name}\n", encoding="utf-8")
        rename_no_overwrite(sha_tmp, sha_file)
        self.repo.add_artifact(job_id, str(final), "raw_zip", final.stat().st_size, digest)
        self._state(job_id, JobState.COMPLETED)
        self.events(job_id, "completed", {"output": str(final)})
        return JobState.COMPLETED

    def _merged(self, job_id, out_dir, inputs, window, ws, cancel, on_progress) -> JobState:  # type: ignore[no-untyped-def]
        job = self.repo.get(job_id)
        spec: JobSpec = job.spec
        errors: list[dict[str, Any]] = []
        try:
            merger = merger_for(spec.log_type, inputs)
        except SchemaMismatch:
            return self._parse_fail(job_id, window, ErrorCode.SCHEMA_MISMATCH)
        tmp_out = ws.path / "merged.tmp"
        quarantine = Quarantine(ws.path / "parse_errors.tmp")
        try:
            res = merger.merge(inputs, spec.period, tmp_out, quarantine, cancel, on_progress)
        except SchemaMismatch:
            quarantine.close()
            return self._parse_fail(job_id, window, ErrorCode.SCHEMA_MISMATCH)
        except MissingTimeField:
            quarantine.close()
            return self._parse_fail(job_id, window, ErrorCode.MISSING_TIME_FIELD)
        finally:
            quarantine.close()
        errors.extend(res.errors)
        self.repo.update_counters(
            job_id, records_before=res.records_before, records_after=res.records_after, parse_errors=res.parse_errors
        )
        ext = res.output_ext
        want_excel = spec.excel_output and res.records_after > 0
        suffixes = [ext, ".manifest.json", ".parse_errors.txt"] + ([".xlsx"] if want_excel else [])
        base = self._reserve_base(out_dir, spec.output_basename, suffixes)
        excel: tuple[Path, ExcelResult] | None = None
        excel_error: str | None = None
        if want_excel:
            excel, excel_error = self._excel(
                job_id,
                spec,
                tmp_out,
                ws,
                out_dir / f".{base}.xlsx.{job_id}.tmp",
                f"{base}{ext}",
                res.records_after,
                cancel,
            )
            if excel_error:
                errors.append({"code": ErrorCode.EXCEL_EXPORT_FAILED.value, "detail": excel_error})
        if res.parse_errors:
            status = JobState.PARSE_ERROR
            errors.append(
                {
                    "code": ErrorCode.PARSE_ERROR.value,
                    "count": res.parse_errors,
                    "quarantine": f"{base}.parse_errors.txt",
                }
            )
        elif res.records_after == 0:
            status = JobState.NO_RECORDS
        else:
            status = JobState.COMPLETED
        if status is JobState.COMPLETED:
            self._state(job_id, JobState.VERIFYING)
        outputs: list[dict[str, Any]] = []
        final = out_dir / f"{base}{ext}"
        if status is not JobState.NO_RECORDS:
            digest = sha256_file(tmp_out)
            rename_no_overwrite(tmp_out, final)
            outputs.append({"name": final.name, "size": final.stat().st_size, "sha256": digest})
            self.repo.add_artifact(job_id, str(final), "merged", final.stat().st_size, digest)
        warnings = set(res.warnings)
        if excel is not None:
            xtmp, xres = excel
            xfinal = out_dir / f"{base}.xlsx"
            xdigest = sha256_file(xtmp)
            rename_no_overwrite(xtmp, xfinal)
            outputs.append(
                {
                    "name": xfinal.name,
                    "size": xfinal.stat().st_size,
                    "sha256": xdigest,
                    "kind": "excel",
                    "rows": xres.rows,
                    "sheets": xres.sheets,
                    "truncated_cells": xres.truncated_cells,
                }
            )
            self.repo.add_artifact(job_id, str(xfinal), "excel", xfinal.stat().st_size, xdigest)
            if xres.truncated_cells:
                warnings.add("excel_cells_truncated_full_values_in_merged_file")
        if quarantine.count:
            qf = out_dir / f"{base}.parse_errors.txt"
            rename_no_overwrite(quarantine.path, qf)
            outputs.append(
                {"name": qf.name, "size": qf.stat().st_size, "sha256": sha256_file(qf), "kind": "quarantine"}
            )
        data = ManifestData(
            job_id,
            status.value,
            spec,
            window,
            job.started_at,
            now_iso(),
            self._summary(
                job_id,
                {
                    "records_before": res.records_before,
                    "records_after": res.records_after,
                    "parse_errors": res.parse_errors,
                },
            ),
            outputs=outputs,
            errors=errors,
            warnings=sorted(warnings),
            record_unit=res.record_unit,
        )
        mpath = out_dir / f"{base}.manifest.json"
        mtmp = out_dir / f".{base}.manifest.json.{job_id}.tmp"
        mtmp.write_bytes(self._manifest_bytes(data, job_id))
        rename_no_overwrite(mtmp, mpath)
        self.repo.add_artifact(job_id, str(mpath), "manifest", mpath.stat().st_size, sha256_file(mpath))
        if status is JobState.PARSE_ERROR:
            self._state(job_id, JobState.PARSE_ERROR, error_code=ErrorCode.PARSE_ERROR.value)
        elif excel_error:
            # Merged output is complete; the requested Excel view is not. Keep it visible.
            self._state(job_id, status, error_code=ErrorCode.EXCEL_EXPORT_FAILED.value)
        else:
            self._state(job_id, status)
        self.events(job_id, "completed", {"output": str(final), "state": status.value})
        return status

    def _excel(
        self,
        job_id: str,
        spec: JobSpec,
        merged: Path,
        ws: Workspace,
        tmp: Path,
        merged_name: str,
        records: int,
        cancel: CancelToken,
    ) -> tuple[tuple[Path, ExcelResult] | None, str | None]:
        """Build the optional .xlsx as a temp name in the output dir (same-volume rename later);
        XlsxWriter scratch stays in the workspace. Cancel/disk-full propagate; other failures are
        returned (merged output is unaffected and the job stays visible as failed-Excel)."""
        self._state(job_id, JobState.EXPORTING)
        scratch = ws.path / "excel-scratch"
        scratch.mkdir(exist_ok=True)
        total = [0]

        def on_total(n: int) -> None:
            total[0] = n
            self.progress.reset_totals(n, 1, 0, 0)
            self.progress.begin(0)

        def on_progress(n: int) -> None:
            self.progress.add(0, n)

        p = spec.period
        info = {
            "source": merged_name,
            "period_jst": f"{utc_to_jst(p.start_utc):%Y/%m/%d %H:%M} - {utc_to_jst(p.end_utc):%Y/%m/%d %H:%M} (JST)",
            "records": f"{records:,}",
        }
        try:
            res = export_excel(
                spec.log_type,
                merged,
                tmp,
                tmpdir=scratch,
                cancel=cancel,
                on_progress=on_progress,
                on_total=on_total,
                info=info,
            )
        except (CanceledError, DiskFullError):
            tmp.unlink(missing_ok=True)
            raise
        except Exception as exc:  # reported in manifest/job, never silently
            log.warning("excel_export_failed", extra={"error_type": type(exc).__name__})
            tmp.unlink(missing_ok=True)
            return None, type(exc).__name__
        self.progress.complete(0, total[0])
        return (tmp, res), None

    def _parse_fail(self, job_id: str, window: SearchWindow, code: ErrorCode) -> JobState:
        self.repo.add_attempt(job_id, None, "process", 1, code.value, "merge not possible; use RAW ZIP")
        self._state(job_id, JobState.PARSE_ERROR, error_code=code.value)
        return JobState.PARSE_ERROR
