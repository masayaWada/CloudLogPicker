"""Workspace object paths must stay short on Windows (MAX_PATH 260) regardless of the source key."""

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from cloudlogpicker.domain.errors import ErrorCode, UnsafePathError, WorkspaceDeleteError
from cloudlogpicker.services.workspace import MARKER, Workspace


def test_object_path_is_short_and_flat(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "work", "00000000-0000-4000-8000-000000000000")
    ws.create()
    p = ws.object_path(7)
    assert p.parent == ws.objects_dir
    assert p.name == "7.obj"
    assert len(str(p)) - len(str(ws.objects_dir)) <= 32


def test_object_path_is_inside_workspace(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "work", "job")
    ws.create()
    p = ws.object_path(1)
    assert p.resolve().is_relative_to(ws.objects_dir.resolve())


def test_object_paths_are_unique_per_object_id(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "work", "job")
    ws.create()
    assert ws.object_path(1) != ws.object_path(2)
    assert ws.part_path(ws.object_path(1)).name == "1.obj.part"


# --- deletion of read-only items (OneDrive sync folders mark folders read-only on Windows) ---


def _make_read_only(path: Path) -> None:
    os.chmod(path, stat.S_IREAD)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows read-only attribute semantics")
def test_delete_removes_read_only_folder_and_files(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "work", "job")
    ws.create()
    obj = ws.object_path(1)
    obj.write_bytes(b"x")
    _make_read_only(obj)
    _make_read_only(ws.path / MARKER)
    _make_read_only(ws.objects_dir)
    _make_read_only(ws.path)
    assert os.stat(ws.path).st_file_attributes & stat.FILE_ATTRIBUTE_READONLY  # type: ignore[attr-defined]
    ws.delete()
    assert not ws.path.exists()


def test_delete_failure_is_a_visible_domain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = Workspace(tmp_path / "work", "job")
    ws.create()

    def locked(path: object, *a: object, **k: object) -> None:
        raise PermissionError(13, "in use")

    monkeypatch.setattr(shutil, "rmtree", locked)
    with pytest.raises(WorkspaceDeleteError) as ei:
        ws.delete()
    assert ei.value.code is ErrorCode.WORKSPACE_DELETE_FAILED
    assert ws.path.exists()


def test_delete_still_refuses_unmarked_folder(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "work", "job")
    ws.path.mkdir(parents=True)
    with pytest.raises(UnsafePathError):
        ws.delete()
    assert ws.path.exists()
