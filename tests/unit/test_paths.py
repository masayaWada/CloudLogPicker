"""T07/T08/T09/T10 path parsing and selection, T06 no mixing of other targets."""

from cloudlogpicker.domain.models import LogType, Period, SourceSelector
from cloudlogpicker.domain.timeutil import search_window
from cloudlogpicker.providers.paths import (
    aws_listing_prefixes,
    azure_path_id_for_resource,
    key_matches,
    parse_key,
)
from tests.conftest import ACCT, NSG_ID, nsg_key, utc, vpc_key, waf_key


def test_vpc_standard_key():
    info = parse_key(LogType.AWS_VPC_FLOW, vpc_key(utc(2026, 12, 1, 1, 5)))
    assert info and info.unit_start == utc(2026, 12, 1, 1, 5)
    assert info.flow_log_id == "fl-0123abcd" and info.region == "ap-northeast-1"


def test_vpc_hive_hourly_key():
    k = (
        f"p/AWSLogs/aws-account-id={ACCT}/aws-service=vpcflowlogs/aws-region=us-east-1/year=2026/month=12/"
        f"day=01/hour=01/{ACCT}_vpcflowlogs_us-east-1_fl-1234abcd_20261201T0120Z_fe123456.log.parquet"
    )
    info = parse_key(LogType.AWS_VPC_FLOW, k)
    assert info and info.unit_start == utc(2026, 12, 1, 1, 20)


def test_doc_example_names():
    assert parse_key(
        LogType.AWS_VPC_FLOW,
        "AWSLogs/123456789012/vpcflowlogs/us-east-1/2018/06/20/"
        "123456789012_vpcflowlogs_us-east-1_fl-1234abcd_20180620T1620Z_fe123456.log.gz",
    )
    waf = parse_key(
        LogType.AWS_WAF,
        "AWSLogs/11111111111/WAFLogs/us-east-1/TEST-WEBACL/2021/10/28/19/50/"
        "111111111111_waflogs_us-east-1_TEST-WEBACL_20211028T1950Z_e0ca43b5.log.gz",
    )
    assert waf and waf.web_acl_name == "TEST-WEBACL"


def test_waf_acl_with_underscore():
    info = parse_key(LogType.AWS_WAF, waf_key(utc(2026, 12, 1, 1, 0), acl="my_acl_1"))
    assert info and info.web_acl_name == "my_acl_1"


def test_non_log_keys_ignored():
    assert parse_key(LogType.AWS_VPC_FLOW, "AWSLogs/x/vpcflowlogs/readme.txt") is None
    assert parse_key(LogType.AZURE_NSG_FLOW, "resourceId=/X/y=2026/m=13/d=01/h=00/m=00/PT1H.json") is None


def test_selector_prevents_mixing():
    sel = SourceSelector(aws_account_id=ACCT, regions=("ap-northeast-1",), flow_log_id="fl-0123abcd")
    other = parse_key(LogType.AWS_VPC_FLOW, vpc_key(utc(2026, 12, 1, 1), flid="fl-9999ffff"))
    mine = parse_key(LogType.AWS_VPC_FLOW, vpc_key(utc(2026, 12, 1, 1)))
    assert other and mine
    assert key_matches(LogType.AWS_VPC_FLOW, mine, sel)
    assert not key_matches(LogType.AWS_VPC_FLOW, other, sel)


def test_azure_key_and_selector_case_insensitive_arm():
    info = parse_key(LogType.AZURE_NSG_FLOW, nsg_key(utc(2026, 12, 1, 3)))
    assert info and info.mac == "000D3AF8801A" and info.unit_start == utc(2026, 12, 1, 3)
    assert key_matches(LogType.AZURE_NSG_FLOW, info, SourceSelector(azure_resource_id=NSG_ID.lower()))
    assert not key_matches(LogType.AZURE_NSG_FLOW, info, SourceSelector(azure_resource_id=NSG_ID + "2"))
    assert not key_matches(LogType.AZURE_NSG_FLOW, info, SourceSelector())  # must be pinned
    assert azure_path_id_for_resource(NSG_ID).startswith("resourceId=/SUBSCRIPTIONS/")


def test_vpc_prefixes_cover_days_both_layouts():
    p = Period(utc(2026, 12, 31, 23, 50), utc(2027, 1, 1, 0, 10))
    w = search_window(p, LogType.AWS_VPC_FLOW)
    prefixes = aws_listing_prefixes(LogType.AWS_VPC_FLOW, "pre/", SourceSelector(aws_account_id=ACCT), ["us-east-1"], w)
    assert f"pre/AWSLogs/{ACCT}/vpcflowlogs/us-east-1/2026/12/31/" in prefixes
    assert f"pre/AWSLogs/{ACCT}/vpcflowlogs/us-east-1/2027/01/01/" in prefixes
    assert any("aws-region=us-east-1/year=2027/month=01/day=01/" in x for x in prefixes)
