"""Manual-distribution update check via GitHub Releases (metadata only, notification only).

No credentials, history, logs or settings are sent. Failures never block startup.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from cloudlogpicker import __version__

#: GitHub repository whose Releases are checked (metadata only). None disables update checks.
GITHUB_REPO: str | None = "masayaWada/CloudLogPicker"
TIMEOUT_S = 5.0

_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def parse_semver(v: str) -> tuple[int, int, int, tuple[tuple[int, int | str], ...] | None] | None:
    m = _SEMVER.match(v.strip())
    if not m:
        return None
    pre = None
    if m.group(4):
        pre = tuple((0, int(p)) if p.isdigit() else (1, p) for p in m.group(4).split("."))
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), pre


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_semver(candidate), parse_semver(current)
    if a is None or b is None:
        return False
    if a[:3] != b[:3]:
        return a[:3] > b[:3]
    if a[3] is None:
        return b[3] is not None  # release > pre-release of same version
    if b[3] is None:
        return False
    return a[3] > b[3]


@dataclass(frozen=True, slots=True)
class UpdateResult:
    status: str  # "update" | "latest" | "disabled" | "error"
    latest: str | None = None
    url: str | None = None
    notes: str | None = None


Fetcher = Callable[[str, float], bytes]


def _default_fetch(url: str, timeout: float) -> bytes:
    ctx = ssl.create_default_context()  # TLS verification always on
    req = urllib.request.Request(  # noqa: S310 - fixed https URL
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "CloudLogPicker-update-check"}
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:  # noqa: S310
        return bytes(r.read(1_000_000))


def check_for_update(
    repo: str | None = GITHUB_REPO,
    current: str = __version__,
    include_prerelease: bool = False,
    fetch: Fetcher = _default_fetch,
) -> UpdateResult:
    if not repo:
        return UpdateResult("disabled")
    try:
        if include_prerelease:
            data = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=20", TIMEOUT_S))
            releases = [r for r in data if not r.get("draft")]
        else:
            releases = [json.loads(fetch(f"https://api.github.com/repos/{repo}/releases/latest", TIMEOUT_S))]
        best = None
        for r in releases:
            tag = str(r.get("tag_name", ""))
            if r.get("prerelease") and not include_prerelease:
                continue
            if parse_semver(tag) and (best is None or is_newer(tag, best["tag_name"])):
                best = r
        if best is None:
            return UpdateResult("latest")
        tag = best["tag_name"]
        url = str(best.get("html_url", ""))
        if not url.startswith(f"https://github.com/{repo}/"):
            return UpdateResult("error")
        if is_newer(tag, current):
            return UpdateResult("update", tag, url, str(best.get("body", ""))[:5000])
        return UpdateResult("latest", tag)
    except Exception:
        return UpdateResult("error")
