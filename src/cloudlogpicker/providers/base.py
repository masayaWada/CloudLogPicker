"""Provider-neutral interfaces (dependency injection seams)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from typing import BinaryIO, Protocol

from cloudlogpicker.domain.errors import CanceledError
from cloudlogpicker.domain.models import RemoteObject


class CancelToken:
    """Cooperative cancellation / pause signal shared with worker threads."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str = ""

    def set(self, reason: str = "cancel") -> None:
        self.reason = reason
        self._event.set()

    @property
    def is_set(self) -> bool:
        return self._event.is_set()

    def raise_if_set(self) -> None:
        if self._event.is_set():
            raise CanceledError(self.reason)

    def wait(self, timeout: float) -> bool:
        return self._event.wait(timeout)


class ObjectStore(Protocol):
    """Read-only access to one destination (S3 bucket or Azure blob container)."""

    def list_objects(self, prefix: str) -> Iterator[RemoteObject]:
        """Paged listing of all objects under ``prefix`` (recursive)."""
        ...

    def list_prefixes(self, prefix: str) -> Iterator[str]:
        """Immediate child 'directories' under ``prefix`` using '/' delimiter."""
        ...

    def download(
        self,
        obj: RemoteObject,
        dest: BinaryIO,
        on_bytes: Callable[[int], None],
        cancel: CancelToken,
    ) -> None:
        """Stream object bytes to ``dest``.

        Must be conditional on ``obj.etag`` / ``obj.version_id`` when available and
        raise SourceChangedError if the object changed since listing.
        """
        ...


class ObjectStoreFactory(Protocol):
    def __call__(self, spec: object) -> ObjectStore: ...
