"""S3 ObjectStore (read only). Conditional GET via IfMatch/VersionId to detect changes."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, BinaryIO

from cloudlogpicker.domain.models import RemoteObject
from cloudlogpicker.providers.aws.errors import map_aws_error
from cloudlogpicker.providers.base import CancelToken

CHUNK = 1024 * 1024


class S3ObjectStore:
    def __init__(self, s3_client: Any, bucket: str) -> None:
        self.s3 = s3_client
        self.bucket = bucket
        self.source_id = f"s3://{bucket}"

    def list_objects(self, prefix: str) -> Iterator[RemoteObject]:
        try:
            pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
            for page in pages:
                for o in page.get("Contents", []):
                    yield RemoteObject(
                        key=o["Key"],
                        size=int(o["Size"]),
                        etag=o.get("ETag"),
                        last_modified=o.get("LastModified"),
                        version_id=None,
                        source_id=self.source_id,
                    )
        except Exception as exc:
            raise map_aws_error(exc) from exc

    def list_prefixes(self, prefix: str) -> Iterator[str]:
        try:
            pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix, Delimiter="/")
            for page in pages:
                for cp in page.get("CommonPrefixes", []):
                    yield cp["Prefix"]
        except Exception as exc:
            raise map_aws_error(exc) from exc

    def download(self, obj: RemoteObject, dest: BinaryIO, on_bytes: Callable[[int], None], cancel: CancelToken) -> None:
        kwargs: dict[str, Any] = {"Bucket": self.bucket, "Key": obj.key}
        if obj.etag:
            kwargs["IfMatch"] = obj.etag
        if obj.version_id:
            kwargs["VersionId"] = obj.version_id
        try:
            resp = self.s3.get_object(**kwargs)
            body = resp["Body"]
            try:
                for chunk in body.iter_chunks(CHUNK):
                    cancel.raise_if_set()
                    dest.write(chunk)
                    on_bytes(len(chunk))
            finally:
                body.close()
        except Exception as exc:
            from cloudlogpicker.domain.errors import CloudLogPickerError

            if isinstance(exc, CloudLogPickerError):
                raise
            raise map_aws_error(exc) from exc
