"""Per-job workspace. Deletion is restricted to marked job folders only."""

from __future__ import annotations

import shutil
from pathlib import Path

from cloudlogpicker.domain.errors import UnsafePathError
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
        shutil.rmtree(self.path)
        try:
            self.root.rmdir()  # only if empty
        except OSError:
            pass
