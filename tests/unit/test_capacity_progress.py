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
