#!/usr/bin/env python3
"""
Re-run the sale calendar seed and the discount_events job on a Parquet snapshot, locally,
and save the result as a new snapshot. Use it to see what a change to those two would do
to the real data before it reaches Neon.

Usage
-----
  python scripts/replay_snapshot.py data/snapshots/2026-12-07
      # -> data/snapshots/2026-12-07-replay/, plus how many events changed during_seasonal_sale

The snapshot is loaded into a temporary SQLite file (deleted afterwards), migrated with
Alembic, seeded with scripts/seed_sale_calendar.py, and its discount_events rebuilt with
collector.jobs.discount_events. Then the five tables are exported again. The input
snapshot is only read, and this script never connects to DATABASE_URL: it points the
collector's default engine at a throwaway in-memory database before importing it.
"""
import os
import sys
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite://"   # before any collector import: never the real database
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `scripts.` imports work when run directly

import argparse  # noqa: E402
import logging  # noqa: E402
import tempfile  # noqa: E402

import pandas as pd  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, insert  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from collector.db.models import Game, PollState, PriceChange, SaleCalendar  # noqa: E402
from collector.jobs import discount_events  # noqa: E402
from collector.jobs.common import setup_logging  # noqa: E402
from collector.settings import PROJECT_ROOT  # noqa: E402
from scripts import export_snapshot  # noqa: E402
from scripts.seed_sale_calendar import seed  # noqa: E402

LOADED = [Game, PollState, PriceChange, SaleCalendar]   # discount_events is rebuilt, not loaded
CHUNK = 50_000

logger = logging.getLogger(__name__)


def load(engine, snapshot: Path) -> None:
    with engine.begin() as connection:
        for model in LOADED:
            frame = pd.read_parquet(snapshot / f"{model.__tablename__}.parquet")
            frame = frame.astype(object).where(frame.notna(), None)
            records = frame.to_dict("records")
            for i in range(0, len(records), CHUNK):
                connection.execute(insert(model), records[i:i + CHUNK])
            logger.info("loaded %-14s %10s rows", model.__tablename__, f"{len(records):,}")


def seasonal_flag_changes(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Events matched on (app_id, started_at, discount_pct): counts of before -> after flags."""
    key = ["app_id", "started_at", "discount_pct"]
    label = {True: "true", False: "false"}
    merged = old[key + ["during_seasonal_sale"]].merge(
        new[key + ["during_seasonal_sale"]], on=key, how="outer", suffixes=("_before", "_after"), indicator=True)
    for side in ("before", "after"):
        merged[side] = merged[f"during_seasonal_sale_{side}"].map(label).fillna("unknown")
    merged.loc[merged["_merge"] == "left_only", "after"] = "(event gone)"
    merged.loc[merged["_merge"] == "right_only", "before"] = "(new event)"
    return merged.groupby(["before", "after"]).size().rename("events").reset_index()


def replay(snapshot: Path, output: Path) -> pd.DataFrame:
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 'replay.db'}")
        try:
            with engine.connect() as connection:
                cfg = Config()
                cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
                cfg.attributes["connection"] = connection
                command.upgrade(cfg, "head")
            load(engine, snapshot)
            factory = sessionmaker(engine, expire_on_commit=False)
            with factory() as session:
                added, updated = seed(session)
                session.commit()
            logger.info("sale_calendar: %d added, %d updated", added, updated)
            logger.info(discount_events.run(session_factory=factory).line())
            export_snapshot.run(output, bind=engine)
        finally:
            engine.dispose()
    old = pd.read_parquet(snapshot / "discount_events.parquet")
    new = pd.read_parquet(output / "discount_events.parquet")
    return seasonal_flag_changes(old, new)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Re-run the seed and discount_events on a snapshot")
    parser.add_argument("snapshot", type=Path, help="Snapshot folder, e.g. data/snapshots/2026-12-07")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Where to save the result (default: <snapshot>-replay next to it)")
    args = parser.parse_args(argv)
    setup_logging()
    output = args.output_dir or args.snapshot.with_name(args.snapshot.name + "-replay")
    changes = replay(args.snapshot, output)
    changed = changes[changes["before"] != changes["after"]]
    logger.info("during_seasonal_sale, before -> after:\n%s", changes.to_string(index=False))
    logger.info("replay: %s events changed during_seasonal_sale; wrote %s", f"{changed['events'].sum():,}", output)


if __name__ == "__main__":
    main()
