"""Job pipeline with synthetic in-memory store (T12, T14-T22, T25)."""

import hashlib
import json
import threading
import zipfile
from pathlib import Path

import pytest

from cloudlogpicker.application.manager import JobManager
from cloudlogpicker.application.runner import JobRunner, RunnerConfig
from cloudlogpicker.domain.errors import AccessDeniedError, AuthError, ErrorCode, TransientError
from cloudlogpicker.domain.models import JobState, LogType, ObjectState, OutputMode
from cloudlogpicker.providers.base import CancelToken
from tests.conftest import make_spec, nsg_doc, nsg_key, utc, vpc_gz, vpc_key, vpc_line

S = int(utc(2026, 12, 1, 1).timestamp())


def runner(repo, store, free=10**12, events=None):
    return JobRunner(
        repo,
        lambda spec: store,
        RunnerConfig(capacity_margin_bytes=0, capacity_margin_ratio=0, sleep=lambda s: None, free_space=lambda p: free),
        events,
    )


def fill_vpc(store):
    # window for 01:00-02:00 UTC is 00:55-02:05; put files at 00:50 (outside), 00:55 (buffer), 01:30, 02:05 (outside)
    for ts in [utc(2026, 12, 1, 0, 50), utc(2026, 12, 1, 0, 55), utc(2026, 12, 1, 1, 30), utc(2026, 12, 1, 2, 5)]:
        store.put(vpc_key(ts), vpc_gz([vpc_line(int(ts.timestamp()), int(ts.timestamp()) + 60)]))
    # another flow log id in same bucket path must not be mixed when selected
    store.put(vpc_key(utc(2026, 12, 1, 1, 30), flid="fl-other999"), vpc_gz([]))


def test_raw_zip_bytes_identical_and_buffer_included(tmp_path, repo, store):
    fill_vpc(store)
    from cloudlogpicker.domain.models import SourceSelector

    spec = make_spec(
        tmp_path,
        selector=SourceSelector(aws_account_id="123456789012", regions=("ap-northeast-1",), flow_log_id="fl-0123abcd"),
    )
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    out = Path(spec.output_dir)
    z = out / "result.zip"
    with zipfile.ZipFile(z) as zf:
        names = set(zf.namelist())
        expected = {vpc_key(utc(2026, 12, 1, 0, 55)), vpc_key(utc(2026, 12, 1, 1, 30))}
        assert names == expected | {"manifest.json"}
        for k in expected:
            assert zf.read(k) == store.blobs[k].data  # unchanged bytes
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["summary"]["expected_objects"] == 2 and manifest["summary"]["succeeded"] == 2
    assert manifest["period"]["search_start_utc"] == "2026-12-01T00:55:00Z"
    for o in manifest["objects"]:
        assert o["sha256"] == hashlib.sha256(store.blobs[o["key"]].data).hexdigest()
    sha_line = (out / "result.zip.sha256").read_text()
    assert sha_line.split()[0] == hashlib.sha256(z.read_bytes()).hexdigest()
    assert not (out / ".cloudlogpicker-work" / jid).exists()  # workspace removed on success


def test_merged_vpc_output_and_manifest(tmp_path, repo, store):
    fill_vpc(store)
    spec = make_spec(tmp_path, output_mode=OutputMode.MERGED)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    out = Path(spec.output_dir)
    lines = (out / "result.txt").read_text().splitlines()
    assert len(lines) == 2  # header + 01:30 record (00:55 record ends 00:56 < S)
    m = json.loads((out / "result.manifest.json").read_text())
    assert m["summary"]["records_after"] == 1 and m["status"] == "COMPLETED"


def test_never_overwrites_existing_output(tmp_path, repo, store):
    fill_vpc(store)
    spec = make_spec(tmp_path)
    (Path(spec.output_dir) / "result.zip").write_text("pre-existing")
    jid = repo.create(spec)
    runner(repo, store).run(jid, CancelToken())
    assert (Path(spec.output_dir) / "result.zip").read_text() == "pre-existing"
    assert (Path(spec.output_dir) / "result (2).zip").exists()


def test_no_objects_status_and_manifest(tmp_path, repo, store):
    spec = make_spec(tmp_path)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.NO_OBJECTS
    m = json.loads((Path(spec.output_dir) / "result.manifest.json").read_text())
    assert m["status"] == "NO_OBJECTS" and m["objects"] == []


def test_no_records_distinct_from_no_objects(tmp_path, repo, store):
    store.put(vpc_key(utc(2026, 12, 1, 0, 55)), vpc_gz([vpc_line(S - 300, S - 200)]))
    spec = make_spec(tmp_path, output_mode=OutputMode.MERGED)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.NO_RECORDS


def test_permission_error_is_failure_not_empty(tmp_path, repo, store):
    class Denied:
        def list_objects(self, prefix):
            raise AccessDeniedError("denied")

    spec = make_spec(tmp_path)
    jid = repo.create(spec)
    r = JobRunner(repo, lambda s: Denied(), RunnerConfig(free_space=lambda p: 10**12))
    assert r.run(jid, CancelToken()) is JobState.FAILED
    assert repo.get(jid).error_code == ErrorCode.ACCESS_DENIED.value


def test_capacity_shortage_blocks_start(tmp_path, repo, store):
    fill_vpc(store)
    jid = repo.create(make_spec(tmp_path))
    assert runner(repo, store, free=10).run(jid, CancelToken()) is JobState.PAUSED
    rec = repo.get(jid)
    assert rec.reason_code == "disk" and rec.error_code == "INSUFFICIENT_CAPACITY"
    assert store.download_calls == {}


def test_warning_requires_confirmation(tmp_path, repo, store, monkeypatch):
    fill_vpc(store)
    monkeypatch.setattr("cloudlogpicker.application.runner.needs_warning", lambda b, s: True)
    jid = repo.create(make_spec(tmp_path))
    r = runner(repo, store)
    assert r.run(jid, CancelToken()) is JobState.AWAIT_CONFIRM
    assert store.download_calls == {}
    mgr = JobManager(repo, r)
    mgr.confirm(jid, accept=True)
    assert r.run(jid, CancelToken()) is JobState.COMPLETED


def test_warning_rejected_cancels(tmp_path, repo, store, monkeypatch):
    fill_vpc(store)
    monkeypatch.setattr("cloudlogpicker.application.runner.needs_warning", lambda b, s: True)
    jid = repo.create(make_spec(tmp_path))
    r = runner(repo, store)
    r.run(jid, CancelToken())
    JobManager(repo, r).confirm(jid, accept=False)
    assert repo.get(jid).state is JobState.CANCELED


def test_transient_retry_then_success(tmp_path, repo, store, monkeypatch):
    monkeypatch.setattr("cloudlogpicker.application.runner.backoff_delay", lambda a: 0)
    fill_vpc(store)
    k = vpc_key(utc(2026, 12, 1, 1, 30))
    store.faults[k] = [TransientError("throttled"), TransientError("5xx")]
    jid = repo.create(make_spec(tmp_path))
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    assert store.download_calls[k] == 3


def test_permanent_failure_partial_then_retry_only_failed(tmp_path, repo, store, monkeypatch):
    monkeypatch.setattr("cloudlogpicker.application.runner.backoff_delay", lambda a: 0)
    fill_vpc(store)
    bad = vpc_key(utc(2026, 12, 1, 1, 30))
    good = vpc_key(utc(2026, 12, 1, 0, 55))
    store.faults[bad] = [AccessDeniedError("403")]
    jid = repo.create(make_spec(tmp_path))
    r = runner(repo, store)
    assert r.run(jid, CancelToken()) is JobState.PARTIAL_FAILED
    assert not (Path(make_spec(tmp_path).output_dir) / "result.zip").exists()  # no false completion
    JobManager(repo, r).retry_failed(jid)
    assert r.run(jid, CancelToken()) is JobState.COMPLETED
    assert store.download_calls[good] == 1 and store.download_calls[bad] == 2


def test_etag_change_during_job_refetched(tmp_path, repo, store):
    fill_vpc(store)
    k = vpc_key(utc(2026, 12, 1, 1, 30))
    new = vpc_gz([vpc_line(S + 10, S + 20), vpc_line(S + 30, S + 40)])
    store.mutate_on_download[k] = new
    jid = repo.create(make_spec(tmp_path))
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    with zipfile.ZipFile(Path(make_spec(tmp_path).output_dir) / "result.zip") as zf:
        assert zf.read(k) == new
    assert repo.get(jid).reconcile_rounds == 1


def test_new_object_after_listing_reconciled(tmp_path, repo, store):
    fill_vpc(store)
    late = vpc_key(utc(2026, 12, 1, 1, 45))
    jid = repo.create(make_spec(tmp_path))
    orig = store.download

    def download(obj, dest, on_bytes, cancel):
        if late not in store.blobs:
            store.put(late, vpc_gz([]))
        return orig(obj, dest, on_bytes, cancel)

    store.download = download  # type: ignore[method-assign]
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    assert any(o.key == late and o.state is ObjectState.SUCCEEDED for o in repo.objects(jid))


def test_source_keeps_changing_not_reported_complete(tmp_path, repo, store):
    fill_vpc(store)
    jid = repo.create(make_spec(tmp_path))
    orig = store.download
    n = [0]

    def download(obj, dest, on_bytes, cancel):
        n[0] += 1
        store.put(vpc_key(utc(2026, 12, 1, 1, 0)), vpc_gz([vpc_line(S, S + n[0])]))
        return orig(obj, dest, on_bytes, cancel)

    store.download = download  # type: ignore[method-assign]
    st = runner(repo, store).run(jid, CancelToken())
    assert st is JobState.PARTIAL_FAILED
    assert repo.get(jid).error_code == "SOURCE_STILL_CHANGING"


def test_auth_expiry_pauses_and_resumes(tmp_path, repo, store):
    fill_vpc(store)
    store.faults[vpc_key(utc(2026, 12, 1, 1, 30))] = [AuthError("expired")]
    jid = repo.create(make_spec(tmp_path, parallelism=1))
    r = runner(repo, store)
    assert r.run(jid, CancelToken()) is JobState.PAUSED
    assert repo.get(jid).reason_code == "auth"
    JobManager(repo, r).resume(jid)
    assert r.run(jid, CancelToken()) is JobState.COMPLETED


def test_cancel_deletes_workspace_only(tmp_path, repo, store):
    fill_vpc(store)
    spec = make_spec(tmp_path)
    other = Path(spec.output_dir) / "keep.txt"
    other.write_text("x")
    jid = repo.create(spec)
    tok = CancelToken()
    orig = store.download

    def download(obj, dest, on_bytes, cancel):
        tok.set("cancel")
        return orig(obj, dest, on_bytes, cancel)

    store.download = download  # type: ignore[method-assign]
    assert runner(repo, store).run(jid, tok) is JobState.CANCELED
    assert not (Path(spec.workspace_root) / jid).exists()
    assert other.exists()
    with pytest.raises(Exception):
        JobManager(repo, runner(repo, store)).resume(jid)


def test_pause_keeps_and_resume_verifies(tmp_path, repo, store):
    fill_vpc(store)
    jid = repo.create(make_spec(tmp_path, parallelism=1))
    tok = CancelToken()
    orig = store.download
    calls = [0]

    def download(obj, dest, on_bytes, cancel):
        calls[0] += 1
        if calls[0] == 2:
            tok.set("user")
        return orig(obj, dest, on_bytes, cancel)

    store.download = download  # type: ignore[method-assign]
    r = runner(repo, store)
    assert r.run(jid, tok) is JobState.PAUSED
    done = repo.objects(jid, (ObjectState.SUCCEEDED,))
    assert len(done) == 1 and Path(done[0].local_path).exists()
    # tamper with downloaded file: resume must detect and re-fetch
    Path(done[0].local_path).write_bytes(b"corrupt")
    store.download = orig  # type: ignore[method-assign]
    JobManager(repo, r).resume(jid)
    assert r.run(jid, CancelToken()) is JobState.COMPLETED
    assert store.download_calls[done[0].key] == 2


def test_restart_recovery_resumes(tmp_path, repo, store):
    fill_vpc(store)
    jid = repo.create(make_spec(tmp_path))
    repo.set_state(jid, JobState.DOWNLOADING)  # simulated crash mid-run
    mgr = JobManager(repo, runner(repo, store))
    assert mgr.recover() == [jid]
    mgr.resume(jid)
    mgr.start()
    assert mgr.wait_idle(10)
    mgr.shutdown()
    assert repo.get(jid).state is JobState.COMPLETED


def test_fifo_single_running_job(tmp_path, repo, store):
    fill_vpc(store)
    running = []
    max_concurrent = [0]
    lock = threading.Lock()
    events = []

    def ev(jid, kind, payload):
        if kind == "state":
            with lock:
                if payload["state"] == "DISCOVERING":
                    running.append(jid)
                    max_concurrent[0] = max(max_concurrent[0], len(running))
                if payload["state"] in ("COMPLETED", "FAILED", "PAUSED"):
                    running.remove(jid) if jid in running else None
                events.append((jid, payload["state"]))

    r = runner(repo, store, events=ev)
    mgr = JobManager(repo, r)
    ids = [mgr.submit(make_spec(tmp_path)) for _ in range(3)]
    mgr.start()
    assert mgr.wait_idle(20)
    mgr.shutdown()
    assert max_concurrent[0] == 1
    starts = [j for j, s in events if s == "DISCOVERING"]
    assert starts == ids


def test_azure_nsg_merged_end_to_end(tmp_path, repo, store):
    store.put(nsg_key(utc(2026, 12, 1, 1)), nsg_doc([S + 5, S - 5]))
    store.put(nsg_key(utc(2026, 12, 1, 1), mac="000D3AF8801B"), nsg_doc([S + 6]))
    spec = make_spec(tmp_path, LogType.AZURE_NSG_FLOW, OutputMode.MERGED)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    doc = json.loads((Path(spec.output_dir) / "result.json").read_text())
    assert len(doc["records"]) == 2
    m = json.loads((Path(spec.output_dir) / "result.manifest.json").read_text())
    assert m["summary"]["record_unit"] == "flow_tuple" and m["summary"]["records_after"] == 2


def test_parse_errors_not_completed(tmp_path, repo, store):
    store.put(vpc_key(utc(2026, 12, 1, 1, 0)), vpc_gz(["2 x eni - - - - - - - - - - SKIPDATA"]))
    spec = make_spec(tmp_path, output_mode=OutputMode.MERGED)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.PARSE_ERROR
    assert (Path(spec.output_dir) / "result.parse_errors.txt").exists()


def test_schema_mismatch_guides_raw_zip(tmp_path, repo, store):
    store.put(vpc_key(utc(2026, 12, 1, 1, 0)), vpc_gz([]))
    store.put(vpc_key(utc(2026, 12, 1, 1, 5)), vpc_gz([], header="version start end"))
    jid = repo.create(make_spec(tmp_path, output_mode=OutputMode.MERGED))
    assert runner(repo, store).run(jid, CancelToken()) is JobState.PARSE_ERROR
    assert repo.get(jid).error_code == "SCHEMA_MISMATCH"


def test_parallelism_bound(tmp_path, repo, store):
    for m in range(0, 60, 5):
        store.put(vpc_key(utc(2026, 12, 1, 1, m)), vpc_gz([]))
    active = [0]
    peak = [0]
    lock = threading.Lock()
    orig = store.download

    def download(obj, dest, on_bytes, cancel):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        try:
            import time

            time.sleep(0.02)
            return orig(obj, dest, on_bytes, cancel)
        finally:
            with lock:
                active[0] -= 1

    store.download = download  # type: ignore[method-assign]
    jid = repo.create(make_spec(tmp_path, parallelism=2))
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    assert peak[0] <= 2


def test_long_hive_keys_with_prefix_complete_and_keep_key_in_zip(tmp_path, repo, store):
    """Regression: local workspace paths used to mirror the key and exceeded Windows MAX_PATH (260)."""
    from dataclasses import replace

    from cloudlogpicker.domain.models import Destination, Provider, SourceSelector

    prefix = "org-wide/network/flow-logs/production-like/"
    ts = utc(2026, 12, 1, 1, 30)
    key = (
        f"{prefix}AWSLogs/aws-account-id=123456789012/aws-service=vpcflowlogs/aws-region=ap-northeast-1/"
        f"year=2026/month=12/day=01/hour=01/"
        f"123456789012_vpcflowlogs_ap-northeast-1_fl-0123456789abcdef0_{ts:%Y%m%dT%H%MZ}_abcd1234.log.gz"
    )
    data = vpc_gz([vpc_line(int(ts.timestamp()), int(ts.timestamp()) + 60)])
    store.put(key, data)
    spec = replace(
        make_spec(tmp_path, selector=SourceSelector(aws_account_id="123456789012", regions=("ap-northeast-1",))),
        destination=Destination(Provider.AWS, "example-log-bucket", "", prefix),
    )
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    with zipfile.ZipFile(Path(spec.output_dir) / "result.zip") as zf:
        assert zf.read(key) == data


# ---------------------------------------------------------------- optional Excel output (2026-12-11)
def _excel_spec(tmp_path, **kw):
    from dataclasses import replace

    return replace(make_spec(tmp_path, output_mode=OutputMode.MERGED), excel_output=True, **kw)


def test_merged_with_excel_writes_xlsx_and_records_it_in_manifest(tmp_path, repo, store):
    import openpyxl

    fill_vpc(store)
    spec = _excel_spec(tmp_path)
    jid = repo.create(spec)
    events = []
    assert runner(repo, store, events=lambda j, k, d: events.append((k, d))).run(jid, CancelToken()) is (
        JobState.COMPLETED
    )
    out = Path(spec.output_dir)
    states = [d["state"] for k, d in events if k == "state"]
    assert states.index("PROCESSING") < states.index("EXPORTING") < states.index("VERIFYING")
    wb = openpyxl.load_workbook(out / "result.xlsx")
    assert wb["data_1"].max_row == 2  # header + the single in-period record (same as result.txt)
    m = json.loads((out / "result.manifest.json").read_text())
    xl = [o for o in m["outputs"] if o.get("kind") == "excel"]
    assert xl and xl[0]["name"] == "result.xlsx"
    assert xl[0]["sha256"] == hashlib.sha256((out / "result.xlsx").read_bytes()).hexdigest()
    assert xl[0]["rows"] == 1 and xl[0]["sheets"] == 1
    assert (out / "result.txt").exists()  # merged original is still produced
    assert not list(out.glob(".*.tmp")) and not list(out.glob("*.tmp"))


def test_excel_flag_is_ignored_for_raw_zip(tmp_path, repo, store):
    from dataclasses import replace

    fill_vpc(store)
    spec = replace(make_spec(tmp_path), excel_output=True)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    assert not list(Path(spec.output_dir).glob("*.xlsx"))


def test_excel_failure_keeps_merged_output_and_is_visible(tmp_path, repo, store, monkeypatch):
    import cloudlogpicker.application.runner as runner_mod
    from cloudlogpicker.processors.excel import ExcelLimitError

    def boom(*a, **k):
        raise ExcelLimitError("too many columns")

    monkeypatch.setattr(runner_mod, "export_excel", boom)
    fill_vpc(store)
    spec = _excel_spec(tmp_path)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    out = Path(spec.output_dir)
    assert (out / "result.txt").exists() and not list(out.glob("*.xlsx"))
    assert repo.get(jid).error_code == ErrorCode.EXCEL_EXPORT_FAILED.value
    m = json.loads((out / "result.manifest.json").read_text())
    assert any(e["code"] == "EXCEL_EXPORT_FAILED" for e in m["errors"])


def test_excel_not_written_when_no_records(tmp_path, repo, store):
    store.put(vpc_key(utc(2026, 12, 1, 0, 55)), vpc_gz([]))
    spec = _excel_spec(tmp_path)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.NO_RECORDS
    assert not list(Path(spec.output_dir).glob("*.xlsx"))


def test_cancel_during_excel_leaves_no_partial_workbook(tmp_path, repo, store, monkeypatch):
    import cloudlogpicker.application.runner as runner_mod

    tok = CancelToken()
    real = runner_mod.export_excel

    def cancel_then_export(*a, **k):
        tok.set("cancel")
        return real(*a, **k)

    monkeypatch.setattr(runner_mod, "export_excel", cancel_then_export)
    fill_vpc(store)
    spec = _excel_spec(tmp_path)
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, tok) is JobState.CANCELED
    out = Path(spec.output_dir)
    assert not list(out.glob("*.xlsx")) and not list(out.glob("*.txt"))


def test_existing_xlsx_is_never_overwritten(tmp_path, repo, store):
    fill_vpc(store)
    spec = _excel_spec(tmp_path)
    (Path(spec.output_dir) / "result.xlsx").write_text("pre-existing")
    jid = repo.create(spec)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
    out = Path(spec.output_dir)
    assert (out / "result.xlsx").read_text() == "pre-existing"
    assert (out / "result (2).xlsx").exists() and (out / "result (2).txt").exists()


def test_jobspec_excel_flag_round_trip_and_old_specs_default_false(tmp_path):
    from dataclasses import replace

    from cloudlogpicker.domain.models import JobSpec

    spec = replace(make_spec(tmp_path, output_mode=OutputMode.MERGED), excel_output=True)
    assert JobSpec.from_json_dict(spec.to_json_dict()).excel_output is True
    old = spec.to_json_dict()
    del old["excel_output"]
    assert JobSpec.from_json_dict(old).excel_output is False


def test_cancel_paused_job_with_read_only_workspace(tmp_path, repo, store):
    """Regression (2026-12-11): OneDrive marked the workspace folder read-only; cancel of a
    recovered/paused job failed silently and the job stayed PAUSED."""
    import os
    import stat

    from cloudlogpicker.services.workspace import MARKER, Workspace

    spec = make_spec(tmp_path)
    jid = repo.create(spec)
    ws = Workspace(Path(spec.workspace_root), jid)
    ws.create()
    repo.set_state(jid, JobState.PAUSED, reason="recovered")
    os.chmod(ws.path / MARKER, stat.S_IREAD)
    os.chmod(ws.path, stat.S_IREAD)
    JobManager(repo, runner(repo, store)).cancel(jid)
    assert repo.get(jid).state is JobState.CANCELED
    assert not ws.path.exists()


def test_cancel_keeps_job_and_reports_when_workspace_cannot_be_deleted(tmp_path, repo, store, monkeypatch):
    from cloudlogpicker.domain.errors import WorkspaceDeleteError
    from cloudlogpicker.services.workspace import Workspace

    spec = make_spec(tmp_path)
    jid = repo.create(spec)
    Workspace(Path(spec.workspace_root), jid).create()
    repo.set_state(jid, JobState.PAUSED, reason="user")

    def locked(*a, **k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr("cloudlogpicker.services.workspace.shutil.rmtree", locked)
    with pytest.raises(WorkspaceDeleteError):
        JobManager(repo, runner(repo, store)).cancel(jid)
    assert repo.get(jid).state is JobState.PAUSED  # unchanged, so the user can retry


def test_running_cancel_still_ends_canceled_when_workspace_cannot_be_deleted(tmp_path, repo, store, monkeypatch):
    fill_vpc(store)
    spec = make_spec(tmp_path)
    jid = repo.create(spec)
    tok = CancelToken()
    orig = store.download

    def download(obj, dest, on_bytes, cancel):
        tok.set("cancel")
        return orig(obj, dest, on_bytes, cancel)

    store.download = download  # type: ignore[method-assign]

    def locked(*a, **k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr("cloudlogpicker.services.workspace.shutil.rmtree", locked)
    assert runner(repo, store).run(jid, tok) is JobState.CANCELED
    rec = repo.get(jid)
    assert rec.error_code == ErrorCode.WORKSPACE_DELETE_FAILED.value  # leftover is visible, not silent


def test_completed_job_stays_completed_when_workspace_cleanup_fails(tmp_path, repo, store, monkeypatch):
    fill_vpc(store)
    spec = make_spec(tmp_path)
    jid = repo.create(spec)

    def locked(*a, **k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr("cloudlogpicker.services.workspace.shutil.rmtree", locked)
    assert runner(repo, store).run(jid, CancelToken()) is JobState.COMPLETED
