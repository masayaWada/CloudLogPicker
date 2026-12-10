"""Provider-neutral discovery facade used by the UI (called on worker threads only)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import (
    Destination,
    DiscoveredDestination,
    LogType,
    Provider,
    SourceSelector,
    WafScope,
)


@dataclass(frozen=True, slots=True)
class Context:
    log_type: LogType
    aws_profile: str = ""
    aws_account_id: str = ""
    aws_role_name: str = ""
    region: str = ""
    waf_scope: WafScope = WafScope.REGIONAL
    azure_tenant_id: str = ""
    azure_subscription_id: str = ""
    azure_resource_group: str = ""


@dataclass(frozen=True, slots=True)
class ManualTarget:
    label: str
    destination: Destination
    selector: SourceSelector
    details: dict[str, str] = field(default_factory=dict)


class DiscoveryService(Protocol):
    demo: bool

    def aws_profiles(self) -> list[str]: ...
    def check_aws(self, ctx: Context) -> str: ...
    def aws_regions(self, ctx: Context) -> list[str]: ...
    def azure_subscriptions(self, tenant_id: str) -> list[tuple[str, str, str]]: ...
    def auto_candidates(self, ctx: Context) -> list[DiscoveredDestination]: ...
    def manual_containers(self, ctx: Context) -> list[str]: ...
    def manual_targets(self, ctx: Context, container: str, prefix: str) -> list[ManualTarget]: ...


class LiveDiscoveryService:
    demo = False

    def __init__(self, stores: Any) -> None:
        self.stores = stores  # CloudStoreFactory (credential cache)

    # --- AWS
    def aws_profiles(self) -> list[str]:
        from cloudlogpicker.providers.aws.auth import list_profiles

        return list_profiles()

    def _aws(self, ctx: Context) -> Any:
        if not ctx.aws_role_name:
            raise ValidationError("AWS role name is not configured (Settings)")
        return self.stores.aws_session(ctx.aws_profile, ctx.aws_account_id, ctx.aws_role_name)

    def check_aws(self, ctx: Context) -> str:
        return str(self._aws(ctx).account_id)

    def aws_regions(self, ctx: Context) -> list[str]:
        from cloudlogpicker.providers.aws.discovery import list_regions

        return list_regions(self._aws(ctx).client("ec2", "us-east-1"))

    def azure_subscriptions(self, tenant_id: str) -> list[tuple[str, str, str]]:
        from cloudlogpicker.providers.azure.auth import credential, list_subscriptions

        return [
            (s.subscription_id, s.display_name, s.tenant_id) for s in list_subscriptions(credential(tenant_id or None))
        ]

    def auto_candidates(self, ctx: Context) -> list[DiscoveredDestination]:
        lt = ctx.log_type
        if lt is LogType.AWS_VPC_FLOW:
            from cloudlogpicker.providers.aws.discovery import discover_vpc_flow_logs

            return discover_vpc_flow_logs(self._aws(ctx).client("ec2", ctx.region), ctx.aws_account_id, ctx.region)
        if lt is LogType.AWS_WAF:
            from cloudlogpicker.providers.aws.discovery import (
                CLOUDFRONT_API_REGION,
                discover_waf_destination,
                list_web_acls,
            )

            region = CLOUDFRONT_API_REGION if ctx.waf_scope is WafScope.CLOUDFRONT else ctx.region
            waf = self._aws(ctx).client("wafv2", region)
            return [
                discover_waf_destination(waf, acl, ctx.aws_account_id, ctx.waf_scope, region)
                for acl in list_web_acls(waf, ctx.waf_scope)
            ]
        cred = self.stores.azure_credential(ctx.azure_tenant_id, ctx.azure_subscription_id)
        sub = ctx.azure_subscription_id
        if lt in (LogType.AZURE_NSG_FLOW, LogType.AZURE_VNET_FLOW):
            from azure.mgmt.network import NetworkManagementClient

            from cloudlogpicker.providers.azure.discovery import discover_flow_logs

            return discover_flow_logs(NetworkManagementClient(cred, sub), sub, lt)
        from azure.mgmt.monitor import MonitorManagementClient

        from cloudlogpicker.providers.azure.discovery import discover_waf_destinations, list_waf_resources

        kw: dict[str, Any] = {}
        if lt is LogType.AZURE_APPGW_WAF:
            from azure.mgmt.network import NetworkManagementClient

            kw["network"] = NetworkManagementClient(cred, sub)
        else:
            from azure.mgmt.cdn import CdnManagementClient
            from azure.mgmt.frontdoor import FrontDoorManagementClient

            kw["cdn"] = CdnManagementClient(cred, sub)
            kw["frontdoor"] = FrontDoorManagementClient(cred, sub)
        mon = MonitorManagementClient(cred, sub)
        out: list[DiscoveredDestination] = []
        for r in list_waf_resources(lt, **kw):
            if (
                ctx.azure_resource_group
                and f"/resourcegroups/{ctx.azure_resource_group.lower()}/" not in r["id"].lower()
            ):
                continue
            for d in discover_waf_destinations(mon, r["id"], sub, lt):
                out.append(
                    DiscoveredDestination(
                        f"{r['name']} / {d.label}",
                        d.destination,
                        d.selector,
                        d.supported,
                        d.reason,
                        {**d.details, "resource_kind": r["kind"]},
                    )
                )
        return out

    def manual_containers(self, ctx: Context) -> list[str]:
        if ctx.log_type.provider is Provider.AWS:
            from cloudlogpicker.providers.aws.discovery import list_buckets

            return list_buckets(self._aws(ctx).client("s3"))
        from azure.mgmt.storage import StorageManagementClient

        from cloudlogpicker.providers.azure.discovery import list_storage_accounts

        cred = self.stores.azure_credential(ctx.azure_tenant_id, ctx.azure_subscription_id)
        accts = list_storage_accounts(StorageManagementClient(cred, ctx.azure_subscription_id))
        if ctx.azure_resource_group:
            accts = [a for a in accts if a["resource_group"].lower() == ctx.azure_resource_group.lower()]
        return [a["name"] for a in accts]

    def manual_targets(self, ctx: Context, container: str, prefix: str) -> list[ManualTarget]:
        return manual_targets_from_store(ctx, self._store(ctx, container), container, prefix)

    def _store(self, ctx: Context, container: str) -> Any:
        if ctx.log_type.provider is Provider.AWS:
            from cloudlogpicker.providers.aws.discovery import bucket_region
            from cloudlogpicker.providers.aws.s3store import S3ObjectStore

            sess = self._aws(ctx)
            return S3ObjectStore(sess.client("s3", bucket_region(sess.client("s3"), container)), container)
        from cloudlogpicker.providers.azure.blobstore import BlobObjectStore
        from cloudlogpicker.providers.paths import AZURE_CONTAINERS

        cred = self.stores.azure_credential(ctx.azure_tenant_id, ctx.azure_subscription_id)
        return BlobObjectStore.create(container, AZURE_CONTAINERS[ctx.log_type], cred)


def manual_targets_from_store(ctx: Context, store: Any, container: str, prefix: str) -> list[ManualTarget]:
    from cloudlogpicker.application.browse import aws_regions, aws_web_acls, azure_targets
    from cloudlogpicker.providers.paths import AZURE_CONTAINERS

    lt = ctx.log_type
    out: list[ManualTarget] = []
    if lt.provider is Provider.AWS:
        acct = ctx.aws_account_id
        dest = Destination(Provider.AWS, container, "", prefix)
        for region in aws_regions(store, lt, prefix, acct):
            if lt is LogType.AWS_VPC_FLOW:
                out.append(
                    ManualTarget(f"{acct} / {region}", dest, SourceSelector(aws_account_id=acct, regions=(region,)))
                )
            else:
                for acl in aws_web_acls(store, prefix, acct, region):
                    out.append(
                        ManualTarget(
                            f"{acct} / {region} / {acl}",
                            dest,
                            SourceSelector(aws_account_id=acct, regions=(region,), web_acl_name=acl),
                        )
                    )
        return out
    dest = Destination(Provider.AZURE, container, AZURE_CONTAINERS[lt])
    for path_id in azure_targets(store):
        label = path_id.rstrip("/").rsplit("/", 1)[-1]
        out.append(ManualTarget(f"{label}  ({path_id})", dest, SourceSelector(azure_flow_log_path_id=path_id)))
    return out
