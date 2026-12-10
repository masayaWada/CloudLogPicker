"""Manual-mode browsing of provider-standard hierarchies (supports deleted/old configurations)."""

from __future__ import annotations

from cloudlogpicker.domain.models import LogType
from cloudlogpicker.providers.base import CancelToken, ObjectStore
from cloudlogpicker.providers.paths import region_from_child_prefix

MAX_DEPTH = 14
MAX_TARGETS = 5000


def aws_accounts(store: ObjectStore, base_prefix: str) -> list[str]:
    root = f"{base_prefix.strip('/')}/AWSLogs/" if base_prefix.strip("/") else "AWSLogs/"
    out = set()
    for child in store.list_prefixes(root):
        seg = child.rstrip("/").rsplit("/", 1)[-1]
        if seg.startswith("aws-account-id="):
            seg = seg.split("=", 1)[1]
        if seg.isdigit() and len(seg) == 12:
            out.add(seg)
    return sorted(out)


def aws_regions(store: ObjectStore, log_type: LogType, base_prefix: str, account: str) -> list[str]:
    from cloudlogpicker.providers.paths import aws_region_root

    out: set[str] = set()
    for root in aws_region_root(log_type, base_prefix, account):
        for child in store.list_prefixes(root):
            r = region_from_child_prefix(child)
            if r:
                out.add(r)
    return sorted(out)


def aws_web_acls(store: ObjectStore, base_prefix: str, account: str, region: str) -> list[str]:
    root = f"{base_prefix.strip('/')}/" if base_prefix.strip("/") else ""
    root += f"AWSLogs/{account}/WAFLogs/{region}/"
    return sorted(c.rstrip("/").rsplit("/", 1)[-1] for c in store.list_prefixes(root))


def azure_targets(store: ObjectStore, cancel: CancelToken | None = None) -> list[str]:
    """Return path ids (e.g. ``resourceId=/SUBSCRIPTIONS/.../NAME``) found in a container."""
    found: list[str] = []
    stack: list[tuple[str, int]] = [("", 0)]
    while stack and len(found) < MAX_TARGETS:
        prefix, depth = stack.pop()
        if cancel is not None:
            cancel.raise_if_set()
        children = list(store.list_prefixes(prefix))
        if any(c.rstrip("/").rsplit("/", 1)[-1].startswith("y=") for c in children):
            found.append(prefix.rstrip("/"))
            continue
        if depth < MAX_DEPTH:
            stack.extend((c, depth + 1) for c in children)
    return sorted(found)
