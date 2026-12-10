"""T24 file names and paths, F17 naming."""

from pathlib import Path

import pytest

from cloudlogpicker.domain.errors import UnsafePathError, ValidationError
from cloudlogpicker.services.naming import (
    auto_basename,
    ensure_within,
    safe_relative_path,
    unique_path,
    validate_basename,
)
from tests.conftest import make_spec


@pytest.mark.parametrize("bad", ["", "  ", "a<b", "x:y", "name.", "name ", "CON", "con.txt", "LPT1", "a" * 151, "a/b"])
def test_invalid_basenames(bad):
    with pytest.raises(ValidationError):
        validate_basename(bad)


def test_valid_basename_japanese():
    assert validate_basename("取得結果_2026") == "取得結果_2026"


def test_unique_path_never_overwrites(tmp_path: Path):
    (tmp_path / "a.zip").write_text("x")
    (tmp_path / "a (2).zip").write_text("x")
    assert unique_path(tmp_path, "a", ".zip").name == "a (3).zip"


def test_safe_relative_path_rejects_traversal():
    for k in ["../x", "a/../../b", "", "a\x00b"]:
        with pytest.raises(UnsafePathError):
            safe_relative_path(k)


def test_safe_relative_path_encodes_windows_chars_and_reserved():
    p = safe_relative_path("a/b:c/CON/d.")
    assert str(p) == "a/b%3Ac/%5FCON/d%2E"
    assert str(safe_relative_path("/leading//slashes/x")) == "leading/slashes/x"
    assert str(safe_relative_path("C:/x")) == "C%3A/x"  # drive letter neutralized


def test_ensure_within(tmp_path: Path):
    (tmp_path / "base").mkdir()
    with pytest.raises(UnsafePathError):
        ensure_within(tmp_path / "base", tmp_path / "base" / ".." / "x")


def test_auto_basename(tmp_path: Path):
    assert auto_basename(make_spec(tmp_path)) == "AWS_VPCFlow_123456789012_20261201T100000_20261201T110000_JST"
