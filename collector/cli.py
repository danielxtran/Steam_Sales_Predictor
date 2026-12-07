#!/usr/bin/env python3
"""
Steam price data collector — runs one of the collection jobs.

Run "alembic upgrade head" once before first use to create the tables.

Usage
-----
  python -m collector.cli catalog                 # same as python -m collector.jobs.catalog
  python -m collector.cli prices --limit 50       # same as python -m collector.jobs.prices
  python -m collector.cli itad --limit 100        # same as python -m collector.jobs.itad
  python -m collector.cli reviews --pages 2       # same as python -m collector.jobs.reviews
  python -m collector.cli discount_events         # same as python -m collector.jobs.discount_events
  python -m collector.cli health_report           # same as python -m collector.jobs.health_report

Each job takes its own options; see e.g. "python -m collector.cli prices --help".
"""
import argparse

from collector.jobs import (
    catalog,
    discount_events,
    health_report,
    itad,
    prices,
    reviews,
)

JOBS = {
    "catalog": (catalog.main, "add new games and update hot tiers (daily)"),
    "prices": (prices.main, "re-check due games and save price changes (every 3 hours)"),
    "itad": (itad.main, "backfill Steam-store price history from IsThereAnyDeal"),
    "reviews": (reviews.main, "fill in review counts from SteamSpy (daily)"),
    "discount_events": (discount_events.main, "rebuild sale events from price_changes (nightly)"),
    "health_report": (health_report.main, "write docs/health/latest.md (weekly)"),
}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m collector.cli",
        description="Steam price data collector",
        epilog="Run 'python -m collector.cli JOB --help' for a job's options.",
    )
    sub = parser.add_subparsers(dest="job", required=True, metavar="JOB")
    for name, (_, help_text) in JOBS.items():
        sub.add_parser(name, help=help_text, add_help=False)
    args, rest = parser.parse_known_args(argv)
    JOBS[args.job][0](rest)


if __name__ == "__main__":
    main()
