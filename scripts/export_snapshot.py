#!/usr/bin/env python3
"""
Save the main tables from DATABASE_URL as Parquet files, so analysis can run on local
files instead of using Neon compute hours.

Usage
-----
  pip install -e ".[ml]"                                  # needs pyarrow
  python scripts/export_snapshot.py                       # -> data/snapshots/<today, UTC>/
  python scripts/export_snapshot.py --output-dir data/snapshots/test --chunk-size 20000

Each table becomes <table>.parquet. Rows are read in chunks ordered by primary key
(WHERE id > last ORDER BY id LIMIT n), so memory use stays small. On Postgres everything
is read inside one REPEATABLE READ transaction, so all files show the database at the
same moment. Files are written as <table>.parquet.part and renamed when complete.
Read-only: nothing in the database is changed. Prints the database type, never its URL.
"""
import argparse
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import Boolean, Date, Float, Integer, String, Table, select

from collector.db.models import (
    DiscountEvent,
    Game,
    PollState,
    PriceChange,
    SaleCalendar,
    UTCDateTime,
)
from collector.jobs.common import check_db, setup_logging
from collector.settings import PROJECT_ROOT, engine

TABLES: list[Table] = [m.__table__ for m in (Game, PriceChange, DiscountEvent, SaleCalendar, PollState)]
SNAPSHOTS_DIR = PROJECT_ROOT / "data" / "snapshots"
CHUNK_SIZE = 50_000

logger = logging.getLogger(__name__)


def arrow_type(column) -> pa.DataType:
    """Fixed Parquet type per column, so every chunk (even an all-NULL one) matches."""
    t = column.type
    if isinstance(t, UTCDateTime):
        return pa.timestamp("us", tz="UTC")
    if isinstance(t, Boolean):
        return pa.bool_()
    if isinstance(t, Integer):
        return pa.int64()
    if isinstance(t, Float):
        return pa.float64()
    if isinstance(t, Date):
        return pa.date32()
    if isinstance(t, String):
        return pa.string()
    raise TypeError(f"No Parquet type for {column.table.name}.{column.name} ({t!r})")


def arrow_schema(table: Table) -> pa.Schema:
    return pa.schema([pa.field(c.name, arrow_type(c), nullable=c.nullable) for c in table.columns])


def export_table(connection, table: Table, path: Path, chunk_size: int = CHUNK_SIZE) -> int:
    """Write one table to path in primary-key order, chunk by chunk. Returns the row count."""
    (pk,) = table.primary_key.columns
    schema = arrow_schema(table)
    part = path.with_name(path.name + ".part")
    rows_written, last = 0, None
    with pq.ParquetWriter(part, schema) as writer:
        while True:
            query = select(table).order_by(pk).limit(chunk_size)
            if last is not None:
                query = query.where(pk > last)
            rows = connection.execute(query).mappings().all()
            if not rows:
                break
            writer.write_table(pa.Table.from_pylist([dict(r) for r in rows], schema=schema))
            rows_written += len(rows)
            last = rows[-1][pk.name]
            if len(rows) < chunk_size:
                break
    part.replace(path)
    return rows_written


def run(output_dir: Path, chunk_size: int = CHUNK_SIZE, bind=None) -> dict[str, int]:
    bind = bind or engine
    output_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    options = {"isolation_level": "REPEATABLE READ"} if bind.dialect.name == "postgresql" else {}
    with bind.connect().execution_options(**options) as connection:
        for table in TABLES:
            started = time.monotonic()
            counts[table.name] = export_table(connection, table, output_dir / f"{table.name}.parquet", chunk_size)
            logger.info("%-16s %10s rows  (%.1fs)", table.name, f"{counts[table.name]:,}", time.monotonic() - started)
    return counts


def main(argv: list[str] | None = None) -> None:
    today = datetime.now(timezone.utc).date()
    parser = argparse.ArgumentParser(description="Save the main tables as Parquet files")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help=f"Folder for the files (default: data/snapshots/{today.isoformat()})")
    parser.add_argument("--chunk-size", type=int, default=CHUNK_SIZE,
                        help=f"Rows read per query (default: {CHUNK_SIZE:,})")
    args = parser.parse_args(argv)

    setup_logging()
    if not check_db():
        raise SystemExit(1)
    output_dir = args.output_dir or SNAPSHOTS_DIR / today.isoformat()
    logger.info("Exporting from the %s database to %s", engine.dialect.name, output_dir)
    started = time.monotonic()
    counts = run(output_dir, args.chunk_size)
    logger.info("export_snapshot: %s rows in %d tables in %.1fs",
                f"{sum(counts.values()):,}", len(counts), time.monotonic() - started)


if __name__ == "__main__":
    main()
