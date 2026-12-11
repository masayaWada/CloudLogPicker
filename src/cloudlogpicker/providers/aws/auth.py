"""AWS authentication: CLI ``aws login`` profile -> STS AssumeRole into the target account.

Temporary credentials live only in memory (botocore refreshable credentials). Nothing is
persisted by this application. The account returned by GetCallerIdentity must equal the
requested 12-digit account, otherwise the session is rejected.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import boto3
import botocore.session
from botocore.config import Config
from botocore.credentials import DeferredRefreshableCredentials

from cloudlogpicker.domain.errors import AuthError, CloudLogPickerError, ErrorCode
from cloudlogpicker.domain.models import validate_account_id, validate_profile_name, validate_role_name
from cloudlogpicker.providers.aws.errors import map_aws_error
from cloudlogpicker.providers.cli import find_executable, parse_version, run_cli, start_interactive

MIN_CLI_VERSION = (2, 32, 0)  # `aws login` (R01)
SESSION_SECONDS = 3600  # role chaining may cap at 1h; never request more


@dataclass(frozen=True, slots=True)
class CliStatus:
    path: Path | None
    version: tuple[int, ...] | None

    @property
    def ok(self) -> bool:
        return self.path is not None and self.version is not None and self.version >= MIN_CLI_VERSION

    @property
    def error(self) -> ErrorCode | None:
        if self.path is None:
            return ErrorCode.CLI_NOT_FOUND
        if self.version is None or self.version < MIN_CLI_VERSION:
            return ErrorCode.CLI_TOO_OLD
        return None


def detect_cli() -> CliStatus:
    exe = find_executable("aws")
    if exe is None:
        return CliStatus(None, None)
    res = run_cli(exe, ["--version"], timeout=20)
    return CliStatus(exe, parse_version(res.stdout + res.stderr, r"aws-cli/(\d+\.\d+\.\d+)"))


def list_profiles(session_factory: Callable[[], Any] = boto3.Session) -> list[str]:
    return sorted(session_factory().available_profiles)


def launch_login(status: CliStatus, profile: str) -> Any:
    if not status.ok or status.path is None:
        raise CloudLogPickerError("AWS CLI unavailable", code=status.error or ErrorCode.CLI_NOT_FOUND)
    # User decision (2026-12-11): pressing Login means "use the new browser session", so the CLI's
    # "profile is already configured to use session X, overwrite? (y/n)" prompt is answered "y".
    # A session in a different account is still rejected later by the GetCallerIdentity check.
    return start_interactive(status.path, ["login", "--profile", validate_profile_name(profile)], answer="y\n")


def base_session(profile: str) -> boto3.Session:
    return boto3.Session(profile_name=validate_profile_name(profile))


def caller_account(session: boto3.Session) -> str:
    try:
        return str(session.client("sts", config=Config(retries={"mode": "standard"})).get_caller_identity()["Account"])
    except Exception as exc:
        raise map_aws_error(exc) from exc


class AssumedRoleSession:
    """Refreshing assumed-role session bound to a fixed target account."""

    def __init__(self, base: boto3.Session, account_id: str, role_name: str, region: str | None = None) -> None:
        self.account_id = validate_account_id(account_id)
        self.role_arn = f"arn:aws:iam::{self.account_id}:role/{validate_role_name(role_name)}"
        self._base = base
        self._lock = threading.Lock()
        self._sts = base.client("sts", config=Config(retries={"mode": "standard"}))
        self._session_name = f"CloudLogPicker-{uuid.uuid4().hex[:12]}"
        creds = DeferredRefreshableCredentials(refresh_using=self._refresh, method="assume-role")
        bc = botocore.session.Session()
        # Carry CA bundle from the base profile config so the target session validates TLS the
        # same way (never disabled). Proxy settings come from the environment (validation task).
        ca = base._session.get_scoped_config().get("ca_bundle")
        if ca:
            bc.set_config_variable("ca_bundle", ca)
        # PoC item V-AWS-REFRESH: widely used botocore pattern for refreshable assumed-role credentials
        bc._credentials = creds  # type: ignore[attr-defined]
        self.session = boto3.Session(botocore_session=bc, region_name=region or base.region_name)

    def _refresh(self) -> dict[str, str]:
        with self._lock:
            try:
                resp = self._sts.assume_role(
                    RoleArn=self.role_arn, RoleSessionName=self._session_name, DurationSeconds=SESSION_SECONDS
                )
            except Exception as exc:
                err = map_aws_error(exc)
                if err.code in (ErrorCode.AUTH_REQUIRED, ErrorCode.AUTH_EXPIRED):
                    raise AuthError("base session expired; please run aws login again") from exc
                raise err from exc
        c = resp["Credentials"]
        exp = c["Expiration"]
        return {
            "access_key": c["AccessKeyId"],
            "secret_key": c["SecretAccessKey"],
            "token": c["SessionToken"],
            "expiry_time": exp.isoformat() if isinstance(exp, datetime) else str(exp),
        }

    def verify(self) -> None:
        acct = caller_account(self.session)
        if acct != self.account_id:
            raise CloudLogPickerError("assumed account mismatch", code=ErrorCode.ACCOUNT_MISMATCH)

    def client(self, service: str, region: str | None = None, max_pool: int = 10) -> Any:
        cfg = Config(retries={"mode": "standard", "max_attempts": 3}, max_pool_connections=max_pool)
        session: Any = self.session
        return session.client(service, region_name=region, config=cfg)


class DirectSession:
    """The ``aws login`` session is already in the target account: use it without AssumeRole.

    Extension of decision B (2026-12-11, user-approved): when the login itself yields the target
    account's role, AssumeRole to the same role is denied by typical trust policies. Credentials
    still come only from the CLI profile (refreshed by botocore), and the account is verified.
    """

    def __init__(self, base: boto3.Session, account_id: str, region: str | None = None) -> None:
        self.account_id = validate_account_id(account_id)
        self._base = base
        self._region = region or base.region_name
        self.session = base

    def verify(self) -> None:
        if caller_account(self.session) != self.account_id:
            raise CloudLogPickerError("base account no longer matches target", code=ErrorCode.ACCOUNT_MISMATCH)

    def client(self, service: str, region: str | None = None, max_pool: int = 10) -> Any:
        cfg = Config(retries={"mode": "standard", "max_attempts": 3}, max_pool_connections=max_pool)
        session: Any = self.session
        return session.client(service, region_name=region or self._region, config=cfg)


def target_session(
    base: boto3.Session, account_id: str, role_name: str, region: str | None = None
) -> AssumedRoleSession | DirectSession:
    """Session for the target account: direct if the login is already there, else AssumeRole."""
    account_id = validate_account_id(account_id)
    validate_role_name(role_name)
    if caller_account(base) == account_id:
        return DirectSession(base, account_id, region)
    return AssumedRoleSession(base, account_id, role_name, region)
