"""AWS VPC Flow Logs Parquet merger (row-group streaming, schema/types preserved)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from cloudlogpicker.domain.models import Period
from cloudlogpicker.processors.base import MergeResult, Quarantine, SchemaMismatch
from cloudlogpicker.processors.vpc_text import MissingTimeField
from cloudlogpicker.providers.base import CancelToken


class VpcParquetMerger:
    def merge(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
    ) -> MergeResult:
        res = MergeResult(record_unit="record", output_ext=".parquet")
        s_epoch = int(period.start_utc.timestamp())
        e_epoch = int(period.end_utc.timestamp())
        writer: pq.ParquetWriter | None = None
        schema: pa.Schema | None = None
        try:
            for key, path in inputs:
                cancel.raise_if_set()
                pf = pq.ParquetFile(path)
                if schema is None:
                    schema = pf.schema_arrow
                    if "start" not in schema.names or "end" not in schema.names:
                        raise MissingTimeField("Parquet schema lacks start/end")
                    writer = pq.ParquetWriter(out_path, schema)
                elif not pf.schema_arrow.equals(schema, check_metadata=False):
                    raise SchemaMismatch("VPC Parquet schema differs between files")
                for i in range(pf.num_row_groups):
                    cancel.raise_if_set()
                    tbl = pf.read_row_group(i)
                    res.records_before += tbl.num_rows
                    start = pc.cast(tbl["start"], pa.int64(), safe=False)
                    end = pc.cast(tbl["end"], pa.int64(), safe=False)
                    null_mask = pc.or_(pc.is_null(start), pc.is_null(end))
                    nulls = tbl.filter(null_mask)
                    if nulls.num_rows:
                        # quarantine rows lacking time; keep them visible as JSON lines
                        for row in nulls.to_pylist():
                            quarantine.put(key, repr(row).encode("utf-8"))
                        res.parse_errors += nulls.num_rows
                    keep = pc.and_(
                        pc.and_(pc.less(start, e_epoch), pc.greater_equal(end, s_epoch)),
                        pc.invert(null_mask),
                    )
                    kept = tbl.filter(pc.fill_null(keep, False))
                    res.records_after += kept.num_rows
                    if kept.num_rows:
                        assert writer is not None
                        writer.write_table(kept)
                on_progress(path.stat().st_size)
            if writer is None and schema is None:
                res.warnings.append("no_input_files")
        finally:
            if writer is not None:
                writer.close()
        if schema is None:
            out_path.write_bytes(b"")
        return res
