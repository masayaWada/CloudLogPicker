"""T01/T02/T05/T08 AWS adapters with botocore Stubber (no network)."""

import io
import sys
from datetime import UTC, datetime
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber

from cloudlogpicker.domain.errors import (
    AccessDeniedError,
    AuthError,
    ErrorCode,
    NotFoundError,
    SourceChangedError,
    TransientError,
    ValidationError,
)
from cloudlogpicker.domain.models import WafScope
from cloudlogpicker.providers.aws import auth
from cloudlogpicker.providers.aws.discovery import (
    bucket_region,
    discover_vpc_flow_logs,
    discover_waf_destination,
    list_web_acls,
    parse_s3_arn,
)
from cloudlogpicker.providers.aws.errors import map_aws_error
from cloudlogpicker.providers.aws.s3store import S3ObjectStore
from cloudlogpicker.providers.base import CancelToken
from cloudlogpicker.providers.cli import find_executable, validate_args

ACCT = "123456789012"


def client(svc, region="us-east-1"):
    return boto3.client(svc, region_name=region, aws_access_key_id="testing", aws_secret_access_key="testing")


def ce(code, status=400):
    return ClientError({"Error": {"Code": code, "Message": "m"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Op")


@pytest.mark.parametrize(
    "exc,cls,code",
    [
        (ce("ExpiredToken"), AuthError, ErrorCode.AUTH_EXPIRED),
        (ce("AccessDenied", 403), AccessDeniedError, ErrorCode.ACCESS_DENIED),
        (ce("SlowDown", 503), TransientError, ErrorCode.THROTTLED),
        (ce("InternalError", 500), TransientError, ErrorCode.TRANSIENT),
        (ce("PreconditionFailed", 412), SourceChangedError, ErrorCode.SOURCE_CHANGED),
        (ce("NoSuchKey", 404), NotFoundError, ErrorCode.NOT_FOUND),
    ],
)
def test_error_mapping(exc, cls, code):
    e = map_aws_error(exc)
    assert isinstance(e, cls) and e.code is code
    assert ACCT not in e.safe_message


def test_parse_s3_arn():
    assert parse_s3_arn("arn:aws:s3:::bucket/a/b/") == ("bucket", "a/b/")
    assert parse_s3_arn("arn:aws:s3:::bucket") == ("bucket", "")
    assert parse_s3_arn("arn:aws:logs:us-east-1:1:log-group:x") is None
    assert parse_s3_arn("arn:aws-cn:s3:::bucket") is None  # special partitions out of scope


def test_s3_listing_paged_and_conditional_download():
    s3 = client("s3")
    st = Stubber(s3)
    st.add_response(
        "list_objects_v2",
        {
            "Contents": [{"Key": "a", "Size": 3, "ETag": '"e1"', "LastModified": datetime(2026, 1, 1, tzinfo=UTC)}],
            "IsTruncated": True,
            "NextContinuationToken": "t",
        },
        {"Bucket": "b", "Prefix": "p/"},
    )
    st.add_response(
        "list_objects_v2",
        {"Contents": [{"Key": "b", "Size": 1, "ETag": '"e2"'}], "IsTruncated": False},
        {"Bucket": "b", "Prefix": "p/", "ContinuationToken": "t"},
    )
    st.add_response(
        "get_object", {"Body": StreamingBody(io.BytesIO(b"abc"), 3)}, {"Bucket": "b", "Key": "a", "IfMatch": '"e1"'}
    )
    st.add_client_error(
        "get_object",
        "PreconditionFailed",
        http_status_code=412,
        expected_params={"Bucket": "b", "Key": "a", "IfMatch": '"e1"'},
    )
    with st:
        store = S3ObjectStore(s3, "b")
        objs = list(store.list_objects("p/"))
        assert [o.key for o in objs] == ["a", "b"]
        buf = io.BytesIO()
        store.download(objs[0], buf, lambda n: None, CancelToken())
        assert buf.getvalue() == b"abc"
        with pytest.raises(SourceChangedError):
            store.download(objs[0], io.BytesIO(), lambda n: None, CancelToken())


def test_vpc_discovery_marks_unsupported_destinations():
    ec2 = client("ec2", "ap-northeast-1")
    st = Stubber(ec2)
    st.add_response(
        "describe_flow_logs",
        {
            "FlowLogs": [
                {
                    "FlowLogId": "fl-1",
                    "ResourceId": "vpc-1",
                    "LogDestinationType": "s3",
                    "LogDestination": "arn:aws:s3:::example-log-bucket/pre",
                    "LogFormat": "${version} ${start} ${end}",
                    "DestinationOptions": {
                        "FileFormat": "parquet",
                        "HiveCompatiblePartitions": True,
                        "PerHourPartition": True,
                    },
                },
                {
                    "FlowLogId": "fl-2",
                    "ResourceId": "vpc-2",
                    "LogDestinationType": "cloud-watch-logs",
                    "LogDestination": "arn:aws:logs:ap-northeast-1:123456789012:log-group:x",
                },
            ]
        },
        {},
    )
    with st:
        res = discover_vpc_flow_logs(ec2, ACCT, "ap-northeast-1")
    assert res[0].supported and res[0].destination.prefix == "pre/" and res[0].selector.flow_log_id == "fl-1"
    assert not res[1].supported and res[1].reason == "unsupported_destination_type"


def test_waf_discovery_regional_and_cloudfront():
    waf = client("wafv2")
    st = Stubber(waf)
    arn = "arn:aws:wafv2:us-east-1:123456789012:global/webacl/acl1/0000"
    st.add_response(
        "list_web_acls",
        {"WebACLs": [{"Name": "acl1", "ARN": arn, "Id": "0000"}]},
        {"Scope": "CLOUDFRONT", "Limit": 100},
    )
    st.add_response(
        "get_logging_configuration",
        {"LoggingConfiguration": {"ResourceArn": arn, "LogDestinationConfigs": ["arn:aws:s3:::aws-waf-logs-example"]}},
        {"ResourceArn": arn},
    )
    st.add_response(
        "get_logging_configuration",
        {
            "LoggingConfiguration": {
                "ResourceArn": arn,
                "LogDestinationConfigs": ["arn:aws:firehose:us-east-1:123456789012:deliverystream/x"],
            }
        },
        {"ResourceArn": arn},
    )
    st.add_client_error(
        "get_logging_configuration", "WAFNonexistentItemException", expected_params={"ResourceArn": arn}
    )
    with st:
        acls = list_web_acls(waf, WafScope.CLOUDFRONT)
        d = discover_waf_destination(waf, acls[0], ACCT, WafScope.CLOUDFRONT, "us-east-1")
        assert d.supported and d.destination.account == "aws-waf-logs-example" and d.selector.regions == ()
        d2 = discover_waf_destination(waf, acls[0], ACCT, WafScope.CLOUDFRONT, "us-east-1")
        assert not d2.supported and d2.reason == "unsupported_destination_type"
        d3 = discover_waf_destination(waf, acls[0], ACCT, WafScope.CLOUDFRONT, "us-east-1")
        assert d3.reason == "logging_not_configured"


def test_bucket_region_none_is_us_east_1():
    s3 = client("s3")
    st = Stubber(s3)
    st.add_response("get_bucket_location", {}, {"Bucket": "b"})
    with st:
        assert bucket_region(s3, "b") == "us-east-1"


def test_assumed_role_account_mismatch(monkeypatch):
    base = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1")
    s = auth.AssumedRoleSession(base, ACCT, "ExampleReadOnlyRole")
    assert s.role_arn == f"arn:aws:iam::{ACCT}:role/ExampleReadOnlyRole"
    monkeypatch.setattr(auth, "caller_account", lambda sess: "210987654321")
    from cloudlogpicker.domain.errors import CloudLogPickerError

    with pytest.raises(CloudLogPickerError) as ei:
        s.verify()
    assert ei.value.code is ErrorCode.ACCOUNT_MISMATCH


def test_assumed_role_refresh_uses_sts_and_maps_expiry():
    base = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1")
    s = auth.AssumedRoleSession(base, ACCT, "ExampleReadOnlyRole")
    st = Stubber(s._sts)
    st.add_response(
        "assume_role",
        {
            "Credentials": {
                "AccessKeyId": "AKIAEXAMPLEEXAMPLE00",
                "SecretAccessKey": "x" * 40,
                "SessionToken": "tok",
                "Expiration": datetime(2030, 1, 1, tzinfo=UTC),
            }
        },
        {"RoleArn": s.role_arn, "RoleSessionName": ANY, "DurationSeconds": 3600},
    )
    st.add_client_error("assume_role", "ExpiredToken")
    with st:
        assert s._refresh()["token"] == "tok"
        with pytest.raises(AuthError):
            s._refresh()


def test_invalid_inputs_rejected():
    with pytest.raises(ValidationError):
        auth.AssumedRoleSession(boto3.Session(region_name="us-east-1"), "12345", "role")
    with pytest.raises(ValidationError):
        validate_args(["login", "--profile", "x & calc"])


def test_cli_detection_ignores_relative_path(tmp_path: Path, monkeypatch):
    import sys

    exe = tmp_path / ("aws.exe" if sys.platform == "win32" else "aws")  # Windows: extensions only
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    assert find_executable("aws", path_env=".") is None
    assert find_executable("aws", path_env=str(tmp_path)) == exe


def test_cli_status_versions():
    assert not auth.CliStatus(None, None).ok and auth.CliStatus(None, None).error is ErrorCode.CLI_NOT_FOUND
    assert auth.CliStatus(Path("/x"), (2, 31, 9)).error is ErrorCode.CLI_TOO_OLD
    assert auth.CliStatus(Path("/x"), (2, 32, 0)).ok


def test_assume_role_denied_keeps_access_denied_code_through_verify():
    """Regression: a denied AssumeRole surfaced from verify() was re-mapped to UNKNOWN."""
    base = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1")
    s = auth.AssumedRoleSession(base, ACCT, "ExampleReadOnlyRole")
    st = Stubber(s._sts)
    st.add_client_error("assume_role", "AccessDenied", http_status_code=403)
    with st, pytest.raises(AccessDeniedError) as ei:
        s.verify()
    assert ei.value.code is ErrorCode.ACCESS_DENIED


def test_error_mapping_passes_through_already_mapped_errors():
    original = AccessDeniedError("access denied (AccessDenied)")
    assert map_aws_error(original) is original


def _base() -> boto3.Session:
    return boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1")


def test_target_session_uses_base_directly_when_already_in_target_account(monkeypatch):
    """aws login may already yield the target account's role; AssumeRole to itself is then denied."""
    base = _base()
    monkeypatch.setattr(auth, "caller_account", lambda sess: ACCT)
    s = auth.target_session(base, ACCT, "ExampleReadOnlyRole")
    assert isinstance(s, auth.DirectSession)
    assert s.account_id == ACCT and s.session is base
    s.verify()  # still checks the account (no AssumeRole call)


def test_target_session_assumes_role_for_other_account(monkeypatch):
    monkeypatch.setattr(auth, "caller_account", lambda sess: "210987654321")
    s = auth.target_session(_base(), ACCT, "ExampleReadOnlyRole")
    assert isinstance(s, auth.AssumedRoleSession)
    assert s.role_arn == f"arn:aws:iam::{ACCT}:role/ExampleReadOnlyRole"


def test_direct_session_verify_detects_account_change(monkeypatch):
    monkeypatch.setattr(auth, "caller_account", lambda sess: ACCT)
    s = auth.target_session(_base(), ACCT, "ExampleReadOnlyRole")
    monkeypatch.setattr(auth, "caller_account", lambda sess: "210987654321")
    from cloudlogpicker.domain.errors import CloudLogPickerError

    with pytest.raises(CloudLogPickerError) as ei:
        s.verify()
    assert ei.value.code is ErrorCode.ACCOUNT_MISMATCH


def test_target_session_validates_inputs_before_any_call(monkeypatch):
    def boom(sess):
        raise AssertionError("must not call STS")

    monkeypatch.setattr(auth, "caller_account", boom)
    with pytest.raises(ValidationError):
        auth.target_session(_base(), "12345", "ExampleReadOnlyRole")
    with pytest.raises(ValidationError):
        auth.target_session(_base(), ACCT, "bad role name!")


def test_interactive_login_does_not_inherit_std_handles(monkeypatch, tmp_path: Path):
    """Regression: from a windowless GUI (pythonw / windowed EXE) inherited stdout is invalid and
    `aws login` exited 120 right after printing; stdio must be detached and no console shown."""
    import subprocess

    from cloudlogpicker.providers import cli

    seen: dict = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen["argv"], seen["kw"] = argv, kw
            self.stdin = _RecordingStdin()
            seen["stdin"] = self.stdin

    monkeypatch.setattr(cli.subprocess, "Popen", FakePopen)
    exe = tmp_path / "aws.exe"
    cli.start_interactive(exe, ["login", "--profile", "example"])
    kw = seen["kw"]
    assert seen["argv"] == [str(exe), "login", "--profile", "example"]
    # Not DEVNULL: on Windows NUL reports isatty() True, so CLIs (az 2.61+) show prompts and then
    # fail with EOFError. A pipe closed at once is non-interactive and any prompt gets EOF.
    assert kw["stdin"] is subprocess.PIPE
    assert seen["stdin"].written == b"" and seen["stdin"].closed
    assert kw.get("env") is None
    assert kw["stdout"] is subprocess.DEVNULL
    assert kw["stderr"] is subprocess.DEVNULL
    assert kw.get("shell", False) is False
    if sys.platform == "win32":
        assert kw["creationflags"] & subprocess.CREATE_NO_WINDOW


class _RecordingStdin(io.BytesIO):
    written = b""

    def close(self) -> None:
        self.written = self.getvalue()
        super().close()


def test_interactive_answer_is_written_to_stdin_then_closed(monkeypatch, tmp_path: Path):
    import subprocess

    from cloudlogpicker.providers import cli

    procs: list = []

    class FakePopen:
        def __init__(self, argv, **kw):
            self.kw = kw
            self.stdin = _RecordingStdin() if kw["stdin"] is subprocess.PIPE else None
            procs.append(self)

    monkeypatch.setattr(cli.subprocess, "Popen", FakePopen)
    cli.start_interactive(tmp_path / "aws.exe", ["login"], answer="y\n")
    p = procs[-1]
    assert p.kw["stdin"] is subprocess.PIPE
    assert p.kw["stdout"] is subprocess.DEVNULL and p.kw["stderr"] is subprocess.DEVNULL
    assert p.stdin.written == b"y\n" and p.stdin.closed


def test_aws_login_always_confirms_overwrite_of_existing_session(monkeypatch, tmp_path: Path):
    """User decision (2026-12-11): pressing Login means overwrite the profile's existing login session.
    Without an answer `aws login` hit EOF at its (y/n) prompt and exited 255 after browser auth."""
    calls: list = []
    monkeypatch.setattr(auth, "start_interactive", lambda exe, args, answer=None: calls.append((args, answer)))
    status = auth.CliStatus(tmp_path / "aws.exe", (2, 32, 7))
    auth.launch_login(status, "example")
    assert calls == [(["login", "--profile", "example"], "y\n")]


def test_interactive_env_overrides_apply_to_child_only(monkeypatch, tmp_path: Path):
    import os

    from cloudlogpicker.providers import cli

    seen: dict = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen.update(kw)
            self.stdin = _RecordingStdin()

    monkeypatch.setattr(cli.subprocess, "Popen", FakePopen)
    monkeypatch.setenv("CLP_TEST_KEEP", "1")
    cli.start_interactive(tmp_path / "az.cmd", ["login"], env={"AZURE_CORE_LOGIN_EXPERIENCE_V2": "off"})
    assert seen["env"]["AZURE_CORE_LOGIN_EXPERIENCE_V2"] == "off"
    assert seen["env"]["CLP_TEST_KEEP"] == "1"  # inherits the rest of the environment
    assert "AZURE_CORE_LOGIN_EXPERIENCE_V2" not in os.environ
