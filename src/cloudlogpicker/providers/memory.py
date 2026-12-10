"""In-memory ObjectStore for tests and the explicit ``--demo`` mode.

Demo mode is always visibly marked in the UI; it is never used silently in production.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import BinaryIO

from cloudlogpicker.domain.errors import CloudLogPickerError, SourceChangedError
from cloudlogpicker.domain.models import RemoteObject
from cloudlogpicker.providers.base import CancelToken


@dataclass
class _Blob:
    data: bytes
    etag: str
    last_modified: datetime


@dataclass
class MemoryObjectStore:
    source_id: str = "memory://demo"
    page_size: int = 2
    blobs: dict[str, _Blob] = field(default_factory=dict)
    #: key -> list of exceptions to raise on successive download attempts
    faults: dict[str, list[BaseException]] = field(default_factory=dict)
    #: key -> bytes to swap in after the first listing (simulates an update during the job)
    mutate_on_download: dict[str, bytes] = field(default_factory=dict)
    chunk: int = 7
    download_calls: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def put(self, key: str, data: bytes) -> None:
        self.blobs[key] = _Blob(data, hashlib.md5(data).hexdigest(), datetime.now(UTC))  # noqa: S324 - etag sim

    def list_objects(self, prefix: str) -> Iterator[RemoteObject]:
        keys = sorted(k for k in self.blobs if k.startswith(prefix))
        # simulate paging
        for i in range(0, len(keys), self.page_size):
            for k in keys[i : i + self.page_size]:
                b = self.blobs[k]
                yield RemoteObject(k, len(b.data), b.etag, b.last_modified, None, self.source_id)

    def list_prefixes(self, prefix: str) -> Iterator[str]:
        seen: set[str] = set()
        for k in sorted(self.blobs):
            if k.startswith(prefix):
                rest = k[len(prefix) :]
                if "/" in rest:
                    child = prefix + rest.split("/", 1)[0] + "/"
                    if child not in seen:
                        seen.add(child)
                        yield child

    def download(self, obj: RemoteObject, dest: BinaryIO, on_bytes: Callable[[int], None], cancel: CancelToken) -> None:
        with self._lock:
            self.download_calls[obj.key] = self.download_calls.get(obj.key, 0) + 1
            if obj.key in self.mutate_on_download:
                self.put(obj.key, self.mutate_on_download.pop(obj.key))
            faults = self.faults.get(obj.key)
            if faults:
                exc = faults.pop(0)
                raise exc
            blob = self.blobs.get(obj.key)
        if blob is None:
            raise CloudLogPickerError("object vanished")
        if obj.etag is not None and blob.etag != obj.etag:
            raise SourceChangedError("etag changed")
        for i in range(0, len(blob.data), self.chunk):
            cancel.raise_if_set()
            part = blob.data[i : i + self.chunk]
            dest.write(part)
            on_bytes(len(part))
