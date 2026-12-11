"""T15 capacity, T16 warning boundaries, T18 progress."""

from pathlib import Path

from cloudlogpicker.domain.models import LogType, OutputMode
from cloudlogpicker.services.capacity import estimate_capacity, needs_warning
from cloudlogpicker.services.estimate import estimate_time
from cloudlogpicker.services.progress import ProgressTracker


def test_warning_boundaries():
    assert not needs_warning(999_999_999, 1799)
    assert needs_warning(1_000_000_000, 0)
    assert needs_warning(0, 1800)
    assert not needs_warning(0, 1799.99)


def _plan(tmp_path, free, same=True):
    return estimate_capacity(
        log_type=LogType.AWS_VPC_FLOW,
        output_mode=OutputMode.RAW_ZIP,
        remaining_source_bytes=1000,
        total_source_bytes=1000,
        file_count=2,
        workspace=tmp_path / "w",
        output_dir=tmp_path / "o",
        margin_bytes=100,
        margin_ratio=0.0,
        free_space=lambda p: free,
        vol_id=(lambda p: 1) if same else (lambda p: 1 if "w" in p.name else 2),
    )


def test_capacity_same_volume(tmp_path: Path):
    plan = _plan(tmp_path, free=10**9)
    assert plan.ok and len(plan.volumes) == 1
    short = _plan(tmp_path, free=10)
    assert not short.ok and short.volumes[0].shortfall > 0


def test_capacity_separate_volumes(tmp_path: Path):
    plan = _plan(tmp_path, free=1500, same=False)
    assert len(plan.volumes) == 2
    assert plan.volumes[0].required == 1100  # W + margin


def test_merged_capacity_marked_uncertain(tmp_path: Path):
    plan = estimate_capacity(
        log_type=LogType.AWS_WAF,
        output_mode=OutputMode.MERGED,
        remaining_source_bytes=10,
        total_source_bytes=10,
        file_count=1,
        workspace=tmp_path,
        output_dir=tmp_path,
        margin_bytes=0,
        margin_ratio=0,
        free_space=lambda p: 10**12,
    )
    assert plan.uncertain


def test_progress_no_double_count_on_retry():
    clock = iter(range(100))
    t = ProgressTracker(clock=lambda: next(clock))
    t.reset_totals(100, 2, 0, 0)
    t.begin(1)
    t.add(1, 30)
    t.abort(1)  # retry
    t.begin(1)
    t.add(1, 50)
    t.complete(1, 50)
    snap = t.snapshot()
    assert snap.bytes_done == 50 and snap.files_done == 1 and snap.fraction == 0.5


def test_progress_zero_total_is_indeterminate():
    assert ProgressTracker().snapshot().fraction is None


def test_estimate_uses_samples():
    slow = estimate_time(10**9, 10, OutputMode.RAW_ZIP, [(10**6, 1, 1000)] * 3)
    fast = estimate_time(10**9, 10, OutputMode.RAW_ZIP, [(10**9, 1, 1000)] * 3, [(10**9, 1, 1000)] * 3)
    assert slow.seconds > fast.seconds and not fast.low_confidence
    assert estimate_time(1, 1, OutputMode.MERGED).low_confidence


def _merged_plan(tmp_path, excel, same=True):
    return estimate_capacity(
        log_type=LogType.AWS_VPC_FLOW,
        output_mode=OutputMode.MERGED,
        remaining_source_bytes=1000,
        total_source_bytes=1000,
        file_count=1,
        workspace=tmp_path / "w",
        output_dir=tmp_path / "o",
        margin_bytes=0,
        margin_ratio=0.0,
        free_space=lambda p: 10**12,
        vol_id=(lambda p: 1) if same else (lambda p: 1 if "w" in p.name else 2),
        excel=excel,
    )


def test_excel_adds_scratch_on_workspace_and_xlsx_on_output(tmp_path: Path):
    from cloudlogpicker.services.capacity import EXCEL_SCRATCH_RATIO, MERGED_EXPANSION, XLSX_RATIO

    merged = int(1000 * MERGED_EXPANSION[LogType.AWS_VPC_FLOW])
    base = _merged_plan(tmp_path, excel=False, same=False)
    xl = _merged_plan(tmp_path, excel=True, same=False)
    assert xl.volumes[0].required - base.volumes[0].required == int(merged * EXCEL_SCRATCH_RATIO)  # workspace
    assert xl.volumes[1].required - base.volumes[1].required == int(merged * XLSX_RATIO)  # output
    same = _merged_plan(tmp_path, excel=True)
    assert same.volumes[0].required == _merged_plan(tmp_path, excel=False).volumes[0].required + int(
        merged * (EXCEL_SCRATCH_RATIO + XLSX_RATIO)
    )
    assert EXCEL_SCRATCH_RATIO >= 16 and XLSX_RATIO >= 0.8  # measured 2026-12-11: 15.8x / 0.78x


def test_excel_time_is_added_to_estimate():
    from cloudlogpicker.services.estimate import DEFAULT_EXCEL_BPS

    base = estimate_time(10**6, 1, OutputMode.MERGED)
    xl = estimate_time(10**6, 1, OutputMode.MERGED, excel_merged_bytes=12 * 10**6)
    assert abs((xl.seconds - base.seconds) - 12 * 10**6 / DEFAULT_EXCEL_BPS) < 1e-6
    assert xl.low_confidence
