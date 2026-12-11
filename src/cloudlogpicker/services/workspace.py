"""Per-job workspace. Deletion is restricted to marked job folders only."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cloudlogpicker.domain.errors import UnsafePathError, WorkspaceDeleteError
from cloudlogpicker.services.naming import ensure_within

MARKER = ".cloudlogpicker-job"
WORK_DIRNAME = ".cloudlogpicker-work"


def workspace_root_for(output_dir: str, configured: str) -> Path:
    return Path(configured) if configured else Path(output_dir) / WORK_DIRNAME


class Workspace:
    def __init__(self, root: Path, job_id: str) -> None:
        self.root = root
        self.job_id = job_id
        self.path = root / job_id
        self.objects_dir = self.path / "objects"

    def create(self) -> None:
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        (self.path / MARKER).write_text(self.job_id, encoding="utf-8")

    def object_path(self, object_id: int) -> Path:
        """Store each object as ``objects/<object_id>.obj``; verified inside the workspace.

        The source key is deliberately not part of the local path: real keys are ~150-250 chars and
        mirroring them exceeded Windows MAX_PATH (260) under ordinary output folders. The key is kept
        in the DB and used for ZIP entry names / manifests; processors sniff content, not file names.
        """
        p = self.objects_dir / f"{int(object_id)}.obj"
        p.parent.mkdir(parents=True, exist_ok=True)
        ensure_within(self.objects_dir, p)
        return p

    def part_path(self, final: Path) -> Path:
        return final.with_name(final.name + ".part")

    def discard_parts(self) -> int:
        n = 0
        if self.objects_dir.exists():
            for p in self.objects_dir.rglob("*.part"):
                if p.is_file() and not p.is_symlink():
                    p.unlink()
                    n += 1
        return n

    def delete(self) -> None:
        """Delete only if this is a marked job workspace for this job id (never other folders)."""
        if not self.path.exists():
            return
        marker = self.path / MARKER
        if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != self.job_id:
            raise UnsafePathError("workspace marker missing; refusing to delete")
        if self.path.is_symlink():
            raise UnsafePathError("workspace is a link; refusing to delete")
        try:
            shutil.rmtree(self.path, onexc=_retry_writable(self.path))
        except OSError as exc:
            raise WorkspaceDeleteError(type(exc).__name__) from exc
        try:
            self.root.rmdir()  # only if empty
        except OSError:
            pass


def _retry_writable(top: Path) -> Callable[[Callable[..., Any], str, BaseException], None]:
    """rmtree hook: on PermissionError clear the read-only attribute (OneDrive marks synced folders
    read-only on Windows) of the item and of its parent folder, then retry once. Attributes are only
    changed inside ``top`` (the job workspace); any other failure propagates."""
    root = os.path.normcase(os.path.abspath(top))

    def inside(p: str) -> bool:
        q = os.path.normcase(os.path.abspath(p))
        return q == root or q.startswith(root + os.sep)

    def hook(func: Callable[..., Any], path: str, exc: BaseException) -> None:
        if not isinstance(exc, PermissionError):
            raise exc
        for target in (path, os.path.dirname(path)):
            if inside(target):
                try:
                    os.chmod(target, stat.S_IREAD | stat.S_IWRITE | stat.S_IEXEC)
                except OSError:
                    pass
        func(path)

    return hook
