"""Builds ObjectStores for job specs using live, in-memory credentials (never persisted)."""

from __future__ import annotations

import threading
from typing import Any

from cloudlogpicker.domain.errors import AuthError, ValidationError
from cloudlogpicker.domain.models import JobSpec, Provider
from cloudlogpicker.providers.base import ObjectStore


class CloudStoreFactory:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._aws: dict[tuple[str, str, str], Any] = {}
        self._azure: dict[tuple[str, str], Any] = {}

    def aws_session(self, profile: str, account_id: str, role_name: str) -> Any:
        from cloudlogpicker.providers.aws.auth import AssumedRoleSession, base_session

        key = (profile, account_id, role_name)
        with self._lock:
            sess = self._aws.get(key)
            if sess is None:
                sess = AssumedRoleSession(base_session(profile), account_id, role_name)
                sess.verify()
                self._aws[key] = sess
            return sess

    def azure_credential(self, tenant_id: str, subscription_id: str) -> Any:
        from cloudlogpicker.providers.azure.auth import credential

        key = (tenant_id, subscription_id)
        with self._lock:
            if key not in self._azure:
                self._azure[key] = credential(tenant_id, subscription_id)
            return self._azure[key]

    def forget(self) -> None:
        with self._lock:
            self._aws.clear()
            self._azure.clear()

    def __call__(self, spec: JobSpec) -> ObjectStore:
        if spec.provider is Provider.AWS:
            from cloudlogpicker.providers.aws.discovery import bucket_region
            from cloudlogpicker.providers.aws.s3store import S3ObjectStore

            if not (spec.aws_profile and spec.aws_role_name and spec.selector.aws_account_id):
                raise AuthError("AWS profile/role/account not configured")
            sess = self.aws_session(spec.aws_profile, spec.selector.aws_account_id, spec.aws_role_name)
            region = spec.destination.region or bucket_region(sess.client("s3"), spec.destination.account)
            return S3ObjectStore(sess.client("s3", region, max_pool=spec.parallelism + 2), spec.destination.account)
        from cloudlogpicker.providers.azure.blobstore import BlobObjectStore

        if not (spec.azure_tenant_id and spec.azure_subscription_id):
            raise ValidationError("Azure tenant/subscription not selected")
        cred = self.azure_credential(spec.azure_tenant_id, spec.azure_subscription_id)
        return BlobObjectStore.create(spec.destination.account, spec.destination.container, cred)
