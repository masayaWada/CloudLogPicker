"""Build the candidate object list for a job (paged listing + key parsing + selector filter)."""

from __future__ import annotations

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import JobSpec, Provider, RemoteObject
from cloudlogpicker.domain.timeutil import SearchWindow
from cloudlogpicker.providers.base import CancelToken, ObjectStore
from cloudlogpicker.providers.paths import (
    aws_listing_prefixes,
    aws_region_root,
    azure_listing_prefixes,
    azure_path_id_for_resource,
    key_matches,
    parse_key,
    region_from_child_prefix,
)


def discover_regions(spec: JobSpec, store: ObjectStore) -> list[str]:
    acct = spec.selector.aws_account_id
    if not acct:
        raise ValidationError("account id required")
    regions: set[str] = set()
    for root in aws_region_root(spec.log_type, spec.destination.prefix, acct):
        for child in store.list_prefixes(root):
            r = region_from_child_prefix(child)
            if r:
                regions.add(r)
    return sorted(regions)


def list_candidates(
    spec: JobSpec, store: ObjectStore, window: SearchWindow, cancel: CancelToken | None = None
) -> list[RemoteObject]:
    seen: dict[str, RemoteObject] = {}
    if spec.provider is Provider.AWS:
        regions = list(spec.selector.regions) or discover_regions(spec, store)
        prefixes = aws_listing_prefixes(spec.log_type, spec.destination.prefix, spec.selector, regions, window)
    else:
        sel = spec.selector
        if sel.azure_flow_log_path_id:
            path_id = sel.azure_flow_log_path_id
        elif sel.azure_resource_id:
            path_id = azure_path_id_for_resource(sel.azure_resource_id)
        else:
            raise ValidationError("Azure job requires a target resource")
        prefixes = azure_listing_prefixes(spec.destination.prefix, path_id, window)
    for prefix in prefixes:
        for obj in store.list_objects(prefix):
            if cancel is not None:
                cancel.raise_if_set()
            info = parse_key(spec.log_type, obj.key)
            if info is None or not window.contains_unit(info.unit_start):
                continue
            if not key_matches(spec.log_type, info, spec.selector):
                continue
            seen[obj.key] = obj
    return [seen[k] for k in sorted(seen)]
