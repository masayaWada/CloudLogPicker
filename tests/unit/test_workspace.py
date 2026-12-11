"""Workspace object paths must stay short on Windows (MAX_PATH 260) regardless of the source key."""

from pathlib import Path

from cloudlogpicker.services.workspace import Workspace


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
