"""Azure automatic destination discovery (management plane, read only)."""

from __future__ import annotations

from typing import Any

from cloudlogpicker.domain.models import (
    Destination,
    DiscoveredDestination,
    LogType,
    Provider,
    SourceSelector,
)
from cloudlogpicker.providers.azure.errors import map_azure_error
from cloudlogpicker.providers.paths import AZURE_CONTAINERS

WAF_CATEGORIES: dict[LogType, str] = {
    LogType.AZURE_APPGW_WAF: "ApplicationGatewayFirewallLog",
    LogType.AZURE_FRONTDOOR_WAF: "FrontDoorWebApplicationFirewallLog",
}


def arm_parts(resource_id: str) -> dict[str, str]:
    """Parse ARM id into lower-cased keys: subscriptions, resourcegroups, providers..., name."""
    segs = [s for s in resource_id.strip("/").split("/") if s]
    out: dict[str, str] = {}
    for i in range(0, len(segs) - 1, 2):
        out[segs[i].lower()] = segs[i + 1]
    if segs:
        out["name"] = segs[-1]
    return out


def same_subscription(a: str, b: str) -> bool:
    return arm_parts(a).get("subscriptions", "").lower() == arm_parts(b).get("subscriptions", "").lower()


def _storage_destination(storage_id: str, log_type: LogType) -> Destination:
    name = arm_parts(storage_id)["name"]
    return Destination(Provider.AZURE, name, AZURE_CONTAINERS[log_type], "", None, storage_resource_id=storage_id)


def flow_log_kind(target_resource_id: str) -> LogType:
    t = target_resource_id.lower()
    if "/microsoft.network/networksecuritygroups/" in t:
        return LogType.AZURE_NSG_FLOW
    return LogType.AZURE_VNET_FLOW  # VNet / subnet / NIC targets


def vnet_path_id(flow_log_id: str) -> str:
    """Blob path id for VNet flow logs. Layout per R10 is a validation task (V-AZ-VNET-PATH)."""
    return "flowLogResourceID=/" + flow_log_id.strip("/").upper()


def discover_flow_logs(network: Any, subscription_id: str, log_type: LogType) -> list[DiscoveredDestination]:
    out: list[DiscoveredDestination] = []
    try:
        watchers = list(network.network_watchers.list_all())
        for w in watchers:
            rg = arm_parts(w.id)["resourcegroups"]
            for fl in network.flow_logs.list(rg, w.name):
                target = fl.target_resource_id or ""
                if flow_log_kind(target) is not log_type:
                    continue
                details = {
                    "flow_log_id": fl.id,
                    "target_resource_id": target,
                    "enabled": str(fl.enabled),
                    "format_version": str(getattr(getattr(fl, "format", None), "version", "")),
                    "network_watcher": w.name,
                }
                label = f"{arm_parts(target).get('name', target)} ({fl.name})"
                storage_id = fl.storage_id or ""
                if not storage_id:
                    out.append(DiscoveredDestination(label, None, SourceSelector(), False, "no_storage", details))
                    continue
                if arm_parts(storage_id).get("subscriptions", "").lower() != subscription_id.lower():
                    out.append(
                        DiscoveredDestination(
                            label, None, SourceSelector(), False, "storage_in_other_subscription", details
                        )
                    )
                    continue
                sel = (
                    SourceSelector(azure_resource_id=target)
                    if log_type is LogType.AZURE_NSG_FLOW
                    else SourceSelector(azure_flow_log_path_id=vnet_path_id(fl.id))
                )
                out.append(
                    DiscoveredDestination(label, _storage_destination(storage_id, log_type), sel, True, details=details)
                )
    except Exception as exc:
        raise map_azure_error(exc) from exc
    return out


def _category_enabled(setting: Any, category: str) -> bool:
    for lg in setting.logs or []:
        if not lg.enabled:
            continue
        if (lg.category or "").lower() == category.lower():
            return True
        if (getattr(lg, "category_group", None) or "").lower() == "alllogs":
            return True
    return False


def discover_waf_destinations(
    monitor: Any, resource_id: str, subscription_id: str, log_type: LogType
) -> list[DiscoveredDestination]:
    category = WAF_CATEGORIES[log_type]
    out: list[DiscoveredDestination] = []
    try:
        settings = list(monitor.diagnostic_settings.list(resource_id))
    except Exception as exc:
        raise map_azure_error(exc) from exc
    for s in settings:
        label = s.name
        if not _category_enabled(s, category):
            out.append(DiscoveredDestination(label, None, SourceSelector(), False, "category_not_enabled"))
            continue
        if not s.storage_account_id:
            out.append(DiscoveredDestination(label, None, SourceSelector(), False, "unsupported_destination_type"))
            continue
        if arm_parts(s.storage_account_id).get("subscriptions", "").lower() != subscription_id.lower():
            out.append(DiscoveredDestination(label, None, SourceSelector(), False, "storage_in_other_subscription"))
            continue
        out.append(
            DiscoveredDestination(
                label,
                _storage_destination(s.storage_account_id, log_type),
                SourceSelector(azure_resource_id=resource_id),
                True,
                details={"category": category},
            )
        )
    if not settings:
        out.append(
            DiscoveredDestination(
                resource_id.rsplit("/", 1)[-1], None, SourceSelector(), False, "no_diagnostic_settings"
            )
        )
    return out


def list_waf_resources(
    log_type: LogType, network: Any = None, cdn: Any = None, frontdoor: Any = None
) -> list[dict[str, str]]:
    """Targets for WAF log types: App Gateways, or Front Door Standard/Premium + classic."""
    out: list[dict[str, str]] = []
    try:
        if log_type is LogType.AZURE_APPGW_WAF and network is not None:
            out += [{"id": g.id, "name": g.name, "kind": "appgw"} for g in network.application_gateways.list_all()]
        if log_type is LogType.AZURE_FRONTDOOR_WAF:
            if cdn is not None:
                for p in cdn.profiles.list():
                    sku = (getattr(getattr(p, "sku", None), "name", "") or "").lower()
                    if "frontdoor" in sku:
                        out.append({"id": p.id, "name": p.name, "kind": "afd_std_premium"})
            if frontdoor is not None:
                out += [{"id": f.id, "name": f.name, "kind": "afd_classic"} for f in frontdoor.front_doors.list()]
    except Exception as exc:
        raise map_azure_error(exc) from exc
    return sorted(out, key=lambda x: x["name"].lower())


def list_storage_accounts(storage: Any) -> list[dict[str, str]]:
    try:
        return sorted(
            (
                {"id": a.id, "name": a.name, "resource_group": arm_parts(a.id).get("resourcegroups", "")}
                for a in storage.storage_accounts.list()
            ),
            key=lambda x: x["name"].lower(),
        )
    except Exception as exc:
        raise map_azure_error(exc) from exc
