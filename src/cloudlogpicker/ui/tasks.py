"""Run blocking work off the GUI thread; drop stale results (generation tokens)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from cloudlogpicker.domain.errors import CloudLogPickerError, ErrorCode

log = logging.getLogger(__name__)


class _Signals(QObject):
    done = Signal(object, object)  # (result, error)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _Signals) -> None:
        super().__init__()
        self.fn = fn
        self.signals = signals

    @Slot()
    def run(self) -> None:
        try:
            res = self.fn()
        except CloudLogPickerError as exc:
            self.signals.done.emit(None, exc)
            return
        except Exception as exc:
            log.debug("task_error %s", type(exc).__name__)
            self.signals.done.emit(None, CloudLogPickerError(type(exc).__name__, code=ErrorCode.UNKNOWN))
            return
        self.signals.done.emit(res, None)


class TaskRunner(QObject):
    """Each ``channel`` keeps only the latest request; late results of older requests are ignored."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool.globalInstance()
        self._gen: dict[str, int] = {}
        self._keep: set[_Signals] = set()

    def run(
        self,
        channel: str,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], object],
        on_err: Callable[[CloudLogPickerError], object],
    ) -> None:
        gen = self._gen.get(channel, 0) + 1
        self._gen[channel] = gen
        sig = _Signals()
        self._keep.add(sig)

        def finished(res: Any, err: Any) -> None:
            self._keep.discard(sig)
            if self._gen.get(channel) != gen:
                return  # stale
            if err is not None:
                on_err(err)
            else:
                on_ok(res)

        sig.done.connect(finished)
        self.pool.start(_Task(fn, sig))

    def invalidate(self, channel: str) -> None:
        self._gen[channel] = self._gen.get(channel, 0) + 1
