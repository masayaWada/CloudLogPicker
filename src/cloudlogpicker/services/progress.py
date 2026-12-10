"""Bytes-based download progress without double counting on retry."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    stage: str
    bytes_done: int
    bytes_total: int
    files_done: int
    files_total: int
    files_failed: int
    speed_bps: float
    elapsed_s: float
    remaining_s: float | None

    @property
    def fraction(self) -> float | None:
        """None when the total is unknown or zero (shown as indeterminate/zero-object state)."""
        if self.bytes_total <= 0:
            return None
        return min(1.0, self.bytes_done / self.bytes_total)


class ProgressTracker:
    """verified bytes + in-flight bytes / latest expected total.

    In-flight bytes are tracked per object; a retry resets that object's in-flight
    counter so the same bytes are never counted twice.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._verified = 0
        self._inflight: dict[int, int] = {}
        self._total = 0
        self._files_total = 0
        self._files_done = 0
        self._files_failed = 0
        self._stage = "QUEUED"
        self._start = clock()
        self._samples: deque[tuple[float, int]] = deque(maxlen=50)

    def reset_totals(self, bytes_total: int, files_total: int, verified_bytes: int, files_done: int) -> None:
        with self._lock:
            self._total = bytes_total
            self._files_total = files_total
            self._verified = verified_bytes
            self._files_done = files_done
            self._inflight.clear()

    def set_stage(self, stage: str) -> None:
        with self._lock:
            self._stage = stage

    def begin(self, object_id: int) -> None:
        with self._lock:
            self._inflight[object_id] = 0

    def add(self, object_id: int, n: int) -> None:
        with self._lock:
            self._inflight[object_id] = self._inflight.get(object_id, 0) + n
            self._samples.append((self._clock(), self._done_locked()))

    def abort(self, object_id: int) -> None:
        """Discard in-flight bytes (retry or failure)."""
        with self._lock:
            self._inflight.pop(object_id, None)

    def complete(self, object_id: int, size: int) -> None:
        with self._lock:
            self._inflight.pop(object_id, None)
            self._verified += size
            self._files_done += 1

    def fail(self, object_id: int) -> None:
        with self._lock:
            self._inflight.pop(object_id, None)
            self._files_failed += 1

    def _done_locked(self) -> int:
        return self._verified + sum(self._inflight.values())

    def snapshot(self) -> ProgressSnapshot:
        with self._lock:
            now = self._clock()
            done = min(self._done_locked(), self._total) if self._total else self._done_locked()
            speed = 0.0
            if len(self._samples) >= 2:
                (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
                if t1 > t0:
                    speed = max(0.0, (b1 - b0) / (t1 - t0))
            remaining = (self._total - done) / speed if speed > 0 and self._total else None
            return ProgressSnapshot(
                stage=self._stage,
                bytes_done=done,
                bytes_total=self._total,
                files_done=self._files_done,
                files_total=self._files_total,
                files_failed=self._files_failed,
                speed_bps=speed,
                elapsed_s=now - self._start,
                remaining_s=remaining,
            )
