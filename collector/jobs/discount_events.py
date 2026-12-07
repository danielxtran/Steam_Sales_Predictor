#!/usr/bin/env python3
"""
Discount events job: rebuild sale events from price_changes.

Usage
-----
  python -m collector.jobs.discount_events                # every game
  python -m collector.jobs.discount_events --app-id 620   # one game (repeatable)

A sale starts when discount_pct goes above 0 and ends when it returns to 0 or the base
(full) price changes. A change in depth during a sale ends one event and starts another.
Steam rows are preferred over ITAD rows: from a game's first steam row on, its ITAD rows
are ignored, and ITAD fills in the history before that. Each game's events are deleted
and rebuilt from its price rows every run, so re-running gives the same result.

during_seasonal_sale says whether an event started inside a seasonal sale in
sale_calendar; it is None for events before the calendar's first seasonal sale.
"""
import argparse
import logging
from datetime import datetime, time, timezone

from sqlalchemy import delete, func, insert, select

from collector.db.models import DiscountEvent, PriceChange, SaleCalendar
from collector.jobs.common import RunSummary, check_db, setup_logging
from collector.settings import Session

# Seasonal sales start and end at 10am Pacific: 17:00 UTC in summer, 18:00 UTC in winter.
# Taking the earlier start and the later end covers both without a time zone database.
SALE_START_UTC = time(17, tzinfo=timezone.utc)
SALE_END_UTC = time(18, tzinfo=timezone.utc)

# Games rebuilt per transaction; keeps each delete/insert and the rows held in memory small.
GAMES_PER_BATCH = 1_000

logger = logging.getLogger(__name__)


def preferred_rows(rows: list) -> list:
    """Drop ITAD rows from the game's first steam row on. Rows must be sorted by time."""
    first_steam = next((r.observed_at for r in rows if r.source == "steam"), None)
    if first_steam is None:
        return rows
    return [r for r in rows if r.source == "steam" or r.observed_at < first_steam]


def build_events(app_id: int, rows: list) -> list[dict]:
    """Turn one game's price rows, sorted by observed_at, into discount_events rows."""
    events: list[dict] = []
    current = None
    for row in preferred_rows(rows):
        same_sale = current is not None and (row.discount_pct, row.initial_cents) == (
            current["discount_pct"], current["base_cents"])
        if current is not None and not same_sale:
            current["ended_at"] = row.observed_at
            current = None
        if row.discount_pct > 0 and current is None:
            current = {"app_id": app_id, "started_at": row.observed_at, "ended_at": None,
                       "discount_pct": row.discount_pct, "final_cents": row.final_cents,
                       "base_cents": row.initial_cents, "source": row.source}
            events.append(current)
    return events


def seasonal_windows(session) -> list[tuple[datetime, datetime]]:
    """Start and end of every seasonal sale in sale_calendar, oldest first."""
    sales = session.execute(
        select(SaleCalendar.starts_on, SaleCalendar.ends_on)
        .where(SaleCalendar.kind == "seasonal", SaleCalendar.ends_on.is_not(None))
        .order_by(SaleCalendar.starts_on)
    ).all()
    return [(datetime.combine(start, SALE_START_UTC), datetime.combine(end, SALE_END_UTC))
            for start, end in sales]


def during_seasonal_sale(started_at: datetime, windows: list[tuple[datetime, datetime]]) -> bool | None:
    if not windows or started_at < windows[0][0]:
        return None   # before the calendar's coverage: unknown, not "no"
    return any(start <= started_at < end for start, end in windows)


def run(app_ids: list[int] | None = None, session_factory=Session) -> RunSummary:
    summary = RunSummary("discount_events")
    summary.extra["open"] = 0
    with session_factory() as session:
        windows = seasonal_windows(session)
        if app_ids is None:
            # Full rebuild: also drop events of games that no longer have any price rows.
            priced = select(PriceChange.app_id).distinct()
            session.execute(delete(DiscountEvent).where(DiscountEvent.app_id.not_in(priced)))
            session.commit()
            app_ids = list(session.scalars(priced.order_by(PriceChange.app_id)))
        logger.info("Rebuilding discount events for %d games", len(app_ids))

        for i in range(0, len(app_ids), GAMES_PER_BATCH):
            batch = app_ids[i:i + GAMES_PER_BATCH]
            rows = session.execute(
                select(PriceChange.app_id, PriceChange.observed_at, PriceChange.initial_cents,
                       PriceChange.final_cents, PriceChange.discount_pct, PriceChange.source)
                .where(PriceChange.app_id.in_(batch))
                .order_by(PriceChange.app_id, PriceChange.observed_at, PriceChange.source.desc())
            ).all()
            by_game: dict[int, list] = {}
            for row in rows:
                by_game.setdefault(row.app_id, []).append(row)

            events = [event for app_id in batch for event in build_events(app_id, by_game.get(app_id, []))]
            for event in events:
                event["during_seasonal_sale"] = during_seasonal_sale(event["started_at"], windows)
            session.execute(delete(DiscountEvent).where(DiscountEvent.app_id.in_(batch)))
            if events:
                session.execute(insert(DiscountEvent), events)
            session.commit()

            summary.checked += len(batch)
            summary.changed += len(events)
            summary.extra["open"] += sum(e["ended_at"] is None for e in events)
            if len(app_ids) > GAMES_PER_BATCH:
                logger.info("Progress: %d/%d games", min(i + GAMES_PER_BATCH, len(app_ids)), len(app_ids))

        summary.extra["total"] = session.scalar(select(func.count()).select_from(DiscountEvent))
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m collector.jobs.discount_events", description="Rebuild sale events from price_changes")
    parser.add_argument("--app-id", type=int, action="append", dest="app_ids",
                        help="Rebuild only this game (repeatable); default: every game")
    args = parser.parse_args(argv)

    setup_logging()
    if not check_db():
        raise SystemExit(1)
    summary = run(app_ids=args.app_ids)
    logger.info(summary.line())


if __name__ == "__main__":
    main()
