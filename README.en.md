# CloudLogPicker

**Pick the logs you need.** — [日本語版 README](README.md)

![CloudLogPicker logo](assets/cloudlogpicker-logo.png)

CloudLogPicker is a local Windows 11 (x64) desktop application that retrieves existing
AWS / Azure WAF and network flow logs from S3 / Azure Blob Storage for the correct target and
period. It is **not** a log analytics tool, collection platform or web service.

> **Status: initial release (0.1.0).** Startup, screens and demo jobs were checked on Windows 11; it has
> **not** been verified against real cloud environments (AWS/Azure). Downloads: [Releases](https://github.com/masayaWada/CloudLogPicker/releases). See [docs/implementation_status.md](docs/implementation_status.md)
> for what is implemented, tested and still unverified.

## Supported logs

| ID | Log | Storage |
|---|---|---|
| L01 | AWS VPC Flow Logs (text / Parquet) | S3 |
| L02 | AWS WAF logs (Regional / CloudFront) | S3 |
| L03 | Azure NSG flow logs | Blob Storage |
| L04 | Azure VNet flow logs | Blob Storage |
| L05 | Azure Application Gateway WAF logs | Blob Storage |
| L06 | Azure Front Door WAF logs | Blob Storage |

## Key behavior

- **Authentication**: AWS CLI `aws login` profile + STS AssumeRole into a 12-digit target account
  (common role name in Settings). If the login credentials already belong to the target account, they are used
  directly without AssumeRole (the account number is still verified). Azure CLI `az login` + explicit `AzureCliCredential`.
  The app never stores credentials, keys, tokens or SAS.
- **Destination**: automatic discovery from the current log configuration, or manual selection
  (also for old/deleted configurations). One destination per job.
- **Period**: entered in JST, processed in UTC, half-open `[start, end)`. One storage unit
  (AWS 5 min / Azure 1 h) is always searched before and after the period (fixed).
- **Output**:
  - *RAW ZIP* — object bytes unchanged, original hierarchy, buffer units included, `manifest.json`
    inside and an external `.sha256` for the ZIP itself.
  - *Merged* — original format/structure preserved; only records in the period are kept
    (VPC TXT/Parquet, WAF JSON Lines, Azure JSON). Unparseable data is quarantined, never dropped silently.
  - *Also write Excel (.xlsx)* (Merged only, optional) — an additional workbook for viewing. Original values are
    kept; `*_jst` columns show times in Japan time and `protocol_name` names protocol codes; frozen header with
    filters; nested objects become `a.b` columns, arrays stay JSON text; a new sheet every 1,000,000 rows. The merged
    file remains the original (values over Excel's 32,767-character cell limit are truncated and counted in the
    `info` sheet and the manifest). Building it needs scratch space of about 16x the merged output in the workspace
    (included in the preflight capacity check).
- **Preflight**: object count, bytes, required/free disk per volume, estimated time.
  Insufficient space blocks the job. Confirmation is required at **≥ 1 GB or ≥ 30 minutes**.
- **Jobs**: persistent FIFO queue, one running job, bounded parallel downloads (default 5),
  bytes-based progress, retry with backoff, pause/resume, re-fetch of failed files only, restore
  after restart. Explicit cancel deletes the job work area only.
- **Integrity**: listing vs. downloaded files, ETag/version conditional downloads, SHA-256,
  re-listing before completion, detailed manifest.

**Limitations.** CloudLogPicker cannot guarantee completeness of cloud-side logs (delivery delay,
retention, filters, unrecorded traffic). SHA-256 values identify retrieved bytes; they are not a
tamper-proof audit trail. No analytics, CSV conversion, field filters, pricing features, telemetry or
automatic updates.

## Required permissions (guideline)

AWS: `sts:AssumeRole`, `sts:GetCallerIdentity`, `s3:ListAllMyBuckets`, `s3:GetBucketLocation`,
`s3:ListBucket`, `s3:GetObject` (+`s3:GetObjectVersion`, `kms:Decrypt` where applicable),
`ec2:DescribeFlowLogs`, `ec2:DescribeRegions`, `wafv2:ListWebACLs`, `wafv2:GetLoggingConfiguration`.
Azure: management-plane read (Reader or the specific read actions) **and** data-plane
`Storage Blob Data Reader`. These are guidelines, not a ready-made policy.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```sh
uv sync
QT_QPA_PLATFORM=offscreen uv run pytest      # unit, mock integration, offscreen UI tests
uv run ruff check src tests tools && uv run mypy
uv run python -m cloudlogpicker --demo        # GUI with synthetic data (clearly labelled DEMO)
uv run python -m cloudlogpicker --self-test   # headless dependency check
```

Windows build (one-folder, see `packaging/`): `./packaging/build_windows.ps1`.

Tests use synthetic fixtures only. Live cloud tests are never run in CI.

## Privacy and diagnostics

Nothing is sent to any service except the cloud APIs you use and (optionally) GitHub release metadata
for update notifications. Diagnostic logs are allowlisted and masked; the diagnostics ZIP is created
manually after you review its exact content. **Review it again before attaching it to a public issue.**

## License

MIT (see [LICENSE](LICENSE)). Third-party components: [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
Design documents: [docs/](docs/00_design_package.md).
