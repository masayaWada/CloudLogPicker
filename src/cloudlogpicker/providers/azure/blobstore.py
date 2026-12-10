"""Azure Blob ObjectStore using Entra ID (AzureCliCredential). No keys/SAS."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, BinaryIO

from cloudlogpicker.domain.errors import CloudLogPickerError
from cloudlogpicker.domain.models import RemoteObject
from cloudlogpicker.providers.azure.errors import map_azure_error
from cloudlogpicker.providers.base import CancelToken


class BlobObjectStore:
    def __init__(self, container_client: Any, account: str, container: str) -> None:
        self.cc = container_client
        self.source_id = f"https://{account}.blob.core.windows.net/{container}"

    @classmethod
    def create(cls, account: str, container: str, cred: Any, max_conn: int = 10) -> BlobObjectStore:
        from azure.storage.blob import ContainerClient

        url = f"https://{account}.blob.core.windows.net"
        cc = ContainerClient(url, container_name=container, credential=cred, connection_data_block_size=1024 * 1024)
        return cls(cc, account, container)

    def list_objects(self, prefix: str) -> Iterator[RemoteObject]:
        try:
            for b in self.cc.list_blobs(name_starts_with=prefix):
                yield RemoteObject(
                    key=b.name,
                    size=int(b.size),
                    etag=b.etag,
                    last_modified=b.last_modified,
                    version_id=getattr(b, "version_id", None),
                    source_id=self.source_id,
                )
        except Exception as exc:
            raise map_azure_error(exc) from exc

    def list_prefixes(self, prefix: str) -> Iterator[str]:
        try:
            for item in self.cc.walk_blobs(name_starts_with=prefix, delimiter="/"):
                name = item.name
                if name.endswith("/"):
                    yield name
        except Exception as exc:
            raise map_azure_error(exc) from exc

    def download(self, obj: RemoteObject, dest: BinaryIO, on_bytes: Callable[[int], None], cancel: CancelToken) -> None:
        from azure.core import MatchConditions

        kw: dict[str, Any] = {}
        if obj.etag:
            kw["etag"] = obj.etag
            kw["match_condition"] = MatchConditions.IfNotModified
        if obj.version_id:
            kw["version_id"] = obj.version_id
        try:
            stream = self.cc.get_blob_client(obj.key).download_blob(max_concurrency=1, **kw)
            for chunk in stream.chunks():
                cancel.raise_if_set()
                dest.write(chunk)
                on_bytes(len(chunk))
        except CloudLogPickerError:
            raise
        except Exception as exc:
            raise map_azure_error(exc) from exc
