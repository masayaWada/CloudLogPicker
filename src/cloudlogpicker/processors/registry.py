from __future__ import annotations

from pathlib import Path

from cloudlogpicker.domain.models import LogType
from cloudlogpicker.processors.azure import AzureWafMerger, NsgFlowMerger, VnetFlowMerger
from cloudlogpicker.processors.base import Merger, SchemaMismatch, sniff
from cloudlogpicker.processors.vpc_parquet import VpcParquetMerger
from cloudlogpicker.processors.vpc_text import VpcTextMerger
from cloudlogpicker.processors.waf_jsonl import WafJsonlMerger


def merger_for(log_type: LogType, inputs: list[tuple[str, Path]]) -> Merger:
    if log_type is LogType.AWS_VPC_FLOW:
        kinds = {sniff(p) == "parquet" for _, p in inputs}
        if len(kinds) > 1:
            raise SchemaMismatch("mixed text and Parquet VPC flow log files")
        return VpcParquetMerger() if kinds == {True} else VpcTextMerger()
    if log_type is LogType.AWS_WAF:
        return WafJsonlMerger()
    if log_type is LogType.AZURE_NSG_FLOW:
        return NsgFlowMerger()
    if log_type is LogType.AZURE_VNET_FLOW:
        return VnetFlowMerger()
    return AzureWafMerger()
