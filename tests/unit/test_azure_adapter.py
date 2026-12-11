"""T03/T04/T05/T09/T10 Azure adapters with fakes (no network)."""

from types import SimpleNamespace as NS

from azure.core.exceptions import ClientAuthenticationError, HttpResponseError, ResourceModifiedError

from cloudlogpicker.application.browse import azure_targets
from cloudlogpicker.domain.errors import AccessDeniedError, AuthError, SourceChangedError, TransientError
from cloudlogpicker.domain.models import LogType
from cloudlogpicker.providers.azure.discovery import (
    arm_parts,
    discover_flow_logs,
    discover_waf_destinations,
    list_waf_resources,
    vnet_path_id,
)
from cloudlogpicker.providers.azure.errors import map_azure_error
from cloudlogpicker.providers.memory import MemoryObjectStore
from tests.conftest import NSG_ID, SUB, nsg_key, utc

OTHER_SUB = "11111111-1111-4111-8111-111111111111"
STORAGE = f"/subscriptions/{SUB}/resourceGroups/rg-logs/providers/Microsoft.Storage/storageAccounts/examplestorage"
STORAGE_OTHER = STORAGE.replace(SUB, OTHER_SUB)
WATCHER = f"/subscriptions/{SUB}/resourceGroups/NetworkWatcherRG/providers/Microsoft.Network/networkWatchers/NetworkWatcher_japaneast"
VNET = f"/subscriptions/{SUB}/resourceGroups/rg-net/providers/Microsoft.Network/virtualNetworks/vnet-example"


def err(status):
    e = HttpResponseError(message="x")
    e.status_code = status
    return e


def test_error_mapping():
    assert isinstance(map_azure_error(ClientAuthenticationError("x")), AuthError)
    assert isinstance(map_azure_error(ResourceModifiedError("x")), SourceChangedError)
    assert isinstance(map_azure_error(err(403)), AccessDeniedError)
    assert isinstance(map_azure_error(err(429)), TransientError)
    assert isinstance(map_azure_error(err(412)), SourceChangedError)


class FakeNetwork:
    def __init__(self, flow_logs):
        self.network_watchers = NS(list_all=lambda: [NS(id=WATCHER, name="NetworkWatcher_japaneast")])
        self.flow_logs = NS(list=lambda rg, name: flow_logs)


def fl(name, target, storage):
    return NS(
        id=f"{WATCHER}/flowLogs/{name}",
        name=name,
        target_resource_id=target,
        storage_id=storage,
        enabled=True,
        format=NS(version=2),
    )


def test_flow_log_discovery_separate_rg_and_other_subscription_rejected():
    net = FakeNetwork([fl("fl-nsg", NSG_ID, STORAGE), fl("fl-vnet", VNET, STORAGE), fl("fl-x", NSG_ID, STORAGE_OTHER)])
    nsg = discover_flow_logs(net, SUB, LogType.AZURE_NSG_FLOW)
    assert len(nsg) == 2
    assert nsg[0].supported and nsg[0].selector.azure_resource_id == NSG_ID
    assert nsg[0].destination.container == "insights-logs-networksecuritygroupflowevent"
    assert not nsg[1].supported and nsg[1].reason == "storage_in_other_subscription"
    vnet = discover_flow_logs(net, SUB, LogType.AZURE_VNET_FLOW)
    assert vnet[0].selector.azure_flow_log_path_id == vnet_path_id(f"{WATCHER}/flowLogs/fl-vnet")


def test_waf_diagnostic_settings():
    rid = f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.Network/applicationGateways/agw"
    settings = [
        NS(
            name="ds-storage",
            storage_account_id=STORAGE,
            logs=[NS(category="applicationgatewayfirewalllog", category_group=None, enabled=True)],
        ),
        NS(name="ds-la", storage_account_id=None, logs=[NS(category=None, category_group="allLogs", enabled=True)]),
        NS(
            name="ds-off",
            storage_account_id=STORAGE,
            logs=[NS(category="ApplicationGatewayAccessLog", category_group=None, enabled=True)],
        ),
    ]
    mon = NS(diagnostic_settings=NS(list=lambda r: settings))
    res = discover_waf_destinations(mon, rid, SUB, LogType.AZURE_APPGW_WAF)
    assert res[0].supported and res[0].destination.container == "insights-logs-applicationgatewayfirewalllog"
    assert res[1].reason == "unsupported_destination_type"  # Log Analytics only
    assert res[2].reason == "category_not_enabled"


def test_front_door_resource_types_distinguished():
    cdn = NS(
        profiles=NS(
            list=lambda: [
                NS(id="/x/afd", name="afd", sku=NS(name="Premium_AzureFrontDoor")),
                NS(id="/x/cdn", name="cdn", sku=NS(name="Standard_Microsoft")),
            ]
        )
    )
    fd = NS(front_doors=NS(list=lambda: [NS(id="/x/classic", name="classic")]))
    res = list_waf_resources(LogType.AZURE_FRONTDOOR_WAF, cdn=cdn, frontdoor=fd)
    assert {r["kind"] for r in res} == {"afd_std_premium", "afd_classic"}


def test_arm_parts_case():
    assert arm_parts(NSG_ID.upper())["resourcegroups"] == "RG-EXAMPLE"


def test_manual_browse_finds_targets_including_deleted():
    store = MemoryObjectStore()
    store.put(nsg_key(utc(2026, 12, 1, 1)), b"{}")
    store.put(
        "resourceId=/SUBSCRIPTIONS/X/RESOURCEGROUPS/OLD/PROVIDERS/MICROSOFT.NETWORK/NETWORKSECURITYGROUPS/"
        "DELETED/y=2025/m=01/d=01/h=00/m=00/macAddress=000000000000/PT1H.json",
        b"{}",
    )
    t = azure_targets(store)
    assert len(t) == 2 and any(x.endswith("/DELETED") for x in t)


def test_az_login_skips_cli_subscription_selector(monkeypatch, tmp_path):
    """Regression (2026-12-11): az 2.64 asked "Select a subscription and tenant" after sign-in and,
    with no console input, exited 1 (EOFError), shown as a login failure. The app selects the
    subscription itself, so the CLI selector is turned off for this child process only."""
    from cloudlogpicker.providers.azure import auth

    calls: list = []
    monkeypatch.setattr(
        auth, "start_interactive", lambda exe, args, answer=None, env=None: calls.append((args, answer, env))
    )
    status = auth.AzCliStatus(tmp_path / "az.cmd", (2, 64, 0))
    auth.launch_login(status)
    auth.launch_login(status, "00000000-0000-4000-8000-000000000001")
    env = {"AZURE_CORE_LOGIN_EXPERIENCE_V2": "off"}
    assert calls == [
        (["login"], None, env),
        (["login", "--tenant", "00000000-0000-4000-8000-000000000001"], None, env),
    ]


def test_cli_credential_never_passes_both_tenant_and_subscription(monkeypatch):
    """Regression (2026-12-11): az 2.64 rejects `get-access-token` with both --tenant and --subscription
    ("Please specify only one of subscription and tenant"), so every Azure call from the GUI (which
    pins the subscription's tenant) failed as AUTH_REQUIRED. The tenant pin wins; the subscription is
    still passed to each management client."""
    from cloudlogpicker.providers.azure import auth

    seen: list[dict] = []
    monkeypatch.setattr(auth, "AzureCliCredential", lambda **kw: seen.append(kw))
    tenant, sub = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
    auth.credential(tenant, sub)
    auth.credential(None, sub)
    auth.credential(tenant, None)
    auth.credential(None, None)
    assert [{k: v for k, v in kw.items() if k != "process_timeout"} for kw in seen] == [
        {"tenant_id": tenant},
        {"subscription": sub},
        {"tenant_id": tenant},
        {},
    ]
