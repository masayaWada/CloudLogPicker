"""Write <file>.sha256 next to each given file (sha256sum-compatible format)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def main(paths: list[str]) -> int:
    for p in map(Path, paths):
        h = hashlib.sha256()
        with p.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        line = f"{h.hexdigest()}  {p.name}\n"
        p.with_name(p.name + ".sha256").write_bytes(line.encode("utf-8"))  # LF only: sha256sum -c compatible
        print(line, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
