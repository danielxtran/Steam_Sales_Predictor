#!/usr/bin/env python3
"""
Reviews job: fill in review counts from SteamSpy for games without Steam details.

Usage
-----
  python -m collector.jobs.reviews              # the ~2,400 most-owned games (3 pages)
  python -m collector.jobs.reviews --pages 2
  python -m collector.jobs.reviews --max-minutes 25   # stop starting new pages after 25 min

The ITAD job backfills only games with enough reviews, and the prices job fetches details
for the most-reviewed games first, but most games' review counts would otherwise wait
for their full Steam details, which take months to fill in. SteamSpy's all-games list
gives positive + negative review counts for 1,000 games per request (one request a
minute). Games that already have Steam details keep Steam's own count. SteamSpy is often
overloaded, so a failed page is skipped and picked up on the next run.
"""
import argparse
import logging
import time

from sqlalchemy import select, update

from collector.db.models import Game
from collector.jobs.common import RunSummary, check_db, setup_logging
from collector.settings import Session
from collector.sources.steamspy import ALL_PAGE_DELAY, SteamSpyError, get_review_counts

# SteamSpy pages past the third (about 2,400 games in all) fail with "Too many connections".
PAGES = 3

logger = logging.getLogger(__name__)


def apply_review_counts(session, counts: dict[int, int]) -> int:
    """Set total_reviews for known games without Steam details. Returns games changed."""
    current = session.execute(
        select(Game.app_id, Game.total_reviews)
        .where(Game.app_id.in_(counts), Game.details_checked_at.is_(None))
    ).all()
    rows = [{"app_id": app_id, "total_reviews": counts[app_id]}
            for app_id, reviews in current if reviews != counts[app_id]]
    if rows:
        session.execute(update(Game), rows)
    return len(rows)


def run(pages: int = PAGES, max_seconds: float | None = None, session_factory=Session,
        sleep=time.sleep, clock=time.monotonic) -> RunSummary:
    summary = RunSummary("reviews")
    summary.extra["pages"] = 0
    deadline = clock() + max_seconds if max_seconds else None
    with session_factory() as session:
        for page in range(pages):
            if page:
                sleep(ALL_PAGE_DELAY)
            if deadline and clock() >= deadline:
                summary.extra["stopped"] = "time limit"
                break
            try:
                counts = get_review_counts(page)
            except SteamSpyError as exc:
                logger.warning("%s", exc)
                summary.failed += 1
                continue
            if not counts:
                break  # past the end of SteamSpy's list
            changed = apply_review_counts(session, counts)
            session.commit()
            summary.checked += len(counts)
            summary.changed += changed
            summary.extra["pages"] += 1
            logger.info("Page %d: %d games, %d review counts updated", page, len(counts), changed)
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m collector.jobs.reviews", description="Fill in review counts from SteamSpy")
    parser.add_argument("--pages", type=int, default=PAGES,
                        help=f"Pages of 1,000 games to fetch, most-owned first (default: {PAGES})")
    parser.add_argument("--max-minutes", type=float, default=None,
                        help="Stop starting new pages after this many minutes")
    args = parser.parse_args(argv)

    setup_logging()
    if not check_db():
        raise SystemExit(1)
    summary = run(pages=args.pages, max_seconds=args.max_minutes * 60 if args.max_minutes else None)
    logger.info(summary.line())
    if summary.failed and not summary.extra["pages"]:
        raise SystemExit(1)  # nothing fetched: make the workflow run show as failed


if __name__ == "__main__":
    main()
