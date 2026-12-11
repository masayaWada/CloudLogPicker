"""Azure auth: ``az login`` + explicit AzureCliCredential pinned to tenant/subscription.

DefaultAzureCredential is intentionally not used (no implicit fallback to other identities).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from azure.identity import AzureCliCredential

from cloudlogpicker.domain.errors import CloudLogPickerError, ErrorCode
from cloudlogpicker.domain.models import validate_guid
from cloudlogpicker.providers.azure.errors import map_azure_error
from cloudlogpicker.providers.cli import find_executable, parse_version, run_cli, start_interactive

MIN_AZ_VERSION = (2, 60, 0)  # design proposal; verify on Windows (validation task V-AZ-CLI)


@dataclass(frozen=True, slots=True)
class AzCliStatus:
    path: Path | None
    version: tuple[int, ...] | None

    @property
    def ok(self) -> bool:
        return self.path is not None and self.version is not None and self.version >= MIN_AZ_VERSION


def detect_cli() -> AzCliStatus:
    exe = find_executable("az")
    if exe is None:
        return AzCliStatus(None, None)
    res = run_cli(exe, ["version", "--output", "json"], timeout=60)
    return AzCliStatus(exe, parse_version(res.stdout, r'"azure-cli":\s*"(\d+\.\d+\.\d+)"'))


def launch_login(status: AzCliStatus, tenant_id: str | None = None) -> Any:
    if status.path is None:
        raise CloudLogPickerError("Azure CLI unavailable", code=ErrorCode.CLI_NOT_FOUND)
    args = ["login"]
    if tenant_id:
        args += ["--tenant", validate_guid(tenant_id)]
    # az 2.61+ asks "Select a subscription and tenant" after sign-in. The app selects the
    # subscription itself and the child has no console input, so turn the selector off for this
    # process only (environment override of `core.login_experience_v2`; user config untouched).
    return start_interactive(status.path, args, env={"AZURE_CORE_LOGIN_EXPERIENCE_V2": "off"})


def credential(tenant_id: str | None = None, subscription_id: str | None = None) -> AzureCliCredential:
    kw: dict[str, Any] = {"process_timeout": 60}
    # az rejects `get-access-token` with both --tenant and --subscription. The tenant pin wins; the
    # subscription id is passed to every management client, and its tenant is the pinned one.
    if tenant_id:
        kw["tenant_id"] = validate_guid(tenant_id)
    elif subscription_id:
        kw["subscription"] = validate_guid(subscription_id)
    return AzureCliCredential(**kw)


@dataclass(frozen=True, slots=True)
class SubscriptionInfo:
    subscription_id: str
    display_name: str
    tenant_id: str


def list_subscriptions(cred: Any, client_factory: Any = None) -> list[SubscriptionInfo]:
    if client_factory is None:
        from azure.mgmt.resource.subscriptions import SubscriptionClient

        client_factory = SubscriptionClient
    try:
        client = client_factory(cred)
        return sorted(
            (
                SubscriptionInfo(s.subscription_id, s.display_name or s.subscription_id, s.tenant_id or "")
                for s in client.subscriptions.list()
            ),
            key=lambda s: s.display_name.lower(),
        )
    except Exception as exc:
        raise map_azure_error(exc) from exc
