"""T29 masking, T28 update check."""

import json
import zipfile
from pathlib import Path

from cloudlogpicker.services.diagnostics import StructuredLogger, build_preview, export_zip, sanitize
from cloudlogpicker.services.update import check_for_update, is_newer

SECRETS = [
    "123456789012",
    "AKIAABCDEFGHIJKLMNOP",
    "arn:aws:iam::123456789012:role/ExampleRole",
    "s3://example-log-bucket/AWSLogs/",
    "https://examplestorage.blob.core.windows.net/c?sv=2020&sig=abcdEFGH",
    "/subscriptions/00000000-0000-4000-8000-000000000000/resourceGroups/rg",
    "00000000-0000-4000-8000-000000000000",
    "192.0.2.10",
    "user@example.com",
    "C:\\Users\\someone\\logs",
    "/Users/someone/logs",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc",
    "token=supersecretvalue",
]


def test_sanitize_masks_sensitive_values():
    for s in SECRETS:
        out = sanitize(f"error near {s} end")
        assert s not in out, s


def test_logger_allowlist_even_debug(tmp_path: Path):
    lg = StructuredLogger(tmp_path, "DEBUG")
    lg.event("job_state", state="FAILED", code="ACCESS_DENIED", bucket="example-log-bucket", message="secret")
    lg.event("random_event", state="x")
    lg.event("job_error", code="arn:aws:iam::123456789012:role/x")
    lg.close()
    text = (tmp_path / "diagnostics.log").read_text()
    assert "example-log-bucket" not in text and "secret" not in text and "123456789012" not in text
    assert "unlisted_event" in text
    lines = [json.loads(x) for x in text.splitlines()]
    assert lines[0]["state"] == "FAILED"


def test_diagnostic_zip_contains_only_preview(tmp_path: Path):
    lg = StructuredLogger(tmp_path / "d", "INFO")
    lg.event("app_start")
    lg.close()
    (tmp_path / "d" / "cloudlogpicker.db").write_text("db")
    preview = build_preview(tmp_path / "d")
    z = export_zip(preview, tmp_path / "out.zip")
    with zipfile.ZipFile(z) as zf:
        assert set(zf.namelist()) == set(preview) and "cloudlogpicker.db" not in zf.namelist()


def test_semver():
    assert is_newer("v1.0.1", "1.0.0")
    assert not is_newer("v1.0.0", "1.0.0")
    assert is_newer("1.0.0", "1.0.0-rc.1")
    assert not is_newer("1.0.0-rc.2", "1.0.0")
    assert is_newer("1.0.0-rc.10", "1.0.0-rc.2")
    assert not is_newer("garbage", "1.0.0")


def _fetch(payload):
    def f(url, timeout):
        assert url.startswith("https://api.github.com/repos/owner/CloudLogPicker/")
        return json.dumps(payload).encode()

    return f


def test_update_check_cases():
    rel = {"tag_name": "v1.2.0", "html_url": "https://github.com/owner/CloudLogPicker/releases/tag/v1.2.0"}
    assert check_for_update("owner/CloudLogPicker", "1.0.0", fetch=_fetch(rel)).status == "update"
    assert check_for_update("owner/CloudLogPicker", "1.2.0", fetch=_fetch(rel)).status == "latest"
    pre = [{"tag_name": "v2.0.0-rc.1", "prerelease": True, "html_url": "https://github.com/owner/CloudLogPicker/x"}]
    assert check_for_update("owner/CloudLogPicker", "1.2.0", True, fetch=_fetch(pre)).status == "update"
    evil = {"tag_name": "v9.0.0", "html_url": "https://evil.example/x"}
    assert check_for_update("owner/CloudLogPicker", "1.0.0", fetch=_fetch(evil)).status == "error"

    def offline(url, timeout):
        raise TimeoutError

    assert check_for_update("owner/CloudLogPicker", "1.0.0", fetch=offline).status == "error"
    assert check_for_update(None).status == "disabled"


def test_default_repository_is_the_public_project():
    """F24: the update check targets this project's GitHub Releases by default."""
    from cloudlogpicker.services import update

    assert update.GITHUB_REPO == "masayaWada/CloudLogPicker"
    seen: list[str] = []

    def fetch(url, timeout):
        seen.append(url)
        return json.dumps(
            {"tag_name": "v9.9.9", "html_url": "https://github.com/masayaWada/CloudLogPicker/releases/tag/v9.9.9"}
        ).encode()

    res = check_for_update(current="1.0.0", fetch=fetch)
    assert res.status == "update"
    assert seen == ["https://api.github.com/repos/masayaWada/CloudLogPicker/releases/latest"]
