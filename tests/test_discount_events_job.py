from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from collector.db.models import DiscountEvent, Game, PriceChange, SaleCalendar
from collector.jobs import discount_events

T0 = datetime(2025, 3, 1, 12, tzinfo=timezone.utc)


def day(n: int) -> datetime:
    return T0 + timedelta(days=n)


@pytest.fixture
def db(migrated_engine):
    return sessionmaker(migrated_engine)


def history(db, app_id, rows):
    """rows: (day, base_cents, final_cents, discount_pct[, source])"""
    with db() as session:
        if session.get(Game, app_id) is None:
            session.add(Game(app_id=app_id, title=f"Game {app_id}"))
        for n, base, final, pct, *source in rows:
            session.add(PriceChange(app_id=app_id, observed_at=day(n), initial_cents=base,
                                    final_cents=final, discount_pct=pct, source=source[0] if source else "steam"))
        session.commit()


def events(db, app_id=None):
    with db() as session:
        query = select(DiscountEvent).order_by(DiscountEvent.app_id, DiscountEvent.started_at)
        if app_id is not None:
            query = query.where(DiscountEvent.app_id == app_id)
        return [(e.app_id, e.started_at, e.ended_at, e.discount_pct, e.final_cents, e.base_cents,
                 e.during_seasonal_sale, e.source) for e in session.scalars(query)]


def short(rows):
    """(started day, ended day or None, pct, base) for readable asserts."""
    to_day = lambda t: None if t is None else (t - T0).days   # noqa: E731
    return [(to_day(start), to_day(end), pct, base) for _, start, end, pct, _, base, _, _ in rows]


# --- the four histories from the spec ---------------------------------------

def test_single_sale(db):
    history(db, 1, [(0, 1999, 1999, 0), (5, 1999, 999, 50), (12, 1999, 1999, 0)])

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(5, 12, 50, 1999)]
    assert events(db)[0][4] == 999   # final_cents


def test_back_to_back_sales_at_different_depths(db):
    history(db, 1, [(0, 1999, 1999, 0), (3, 1999, 1499, 25), (8, 1999, 999, 50), (10, 1999, 1999, 0)])

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(3, 8, 25, 1999), (8, 10, 50, 1999)]


def test_base_price_change_ends_the_sale(db):
    history(db, 1, [(0, 1999, 1599, 20), (4, 2499, 1999, 20), (9, 2499, 2499, 0),
                    (15, 2999, 2999, 0)])   # a base change outside a sale starts nothing

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(0, 4, 20, 1999), (4, 9, 20, 2499)]


def test_sale_still_running_has_no_end(db):
    history(db, 1, [(0, 1999, 1999, 0), (6, 1999, 1199, 40)])

    summary = discount_events.run(session_factory=db)

    assert short(events(db)) == [(6, None, 40, 1999)]
    assert summary.extra["open"] == 1


# --- source preference, re-runs, seasonal flag -------------------------------

def test_steam_rows_win_where_both_sources_cover_the_time(db):
    history(db, 1, [
        (0, 1999, 999, 50, "itad"), (4, 1999, 1999, 0, "itad"),        # before Steam polling: kept
        (10, 1999, 1999, 0, "steam"),                                    # first steam row
        (12, 1999, 499, 75, "itad"),                                     # ITAD after that: ignored
        (14, 1999, 1499, 25, "steam"), (20, 1999, 1999, 0, "steam"),
    ])

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(0, 4, 50, 1999), (14, 20, 25, 1999)]
    assert [e[7] for e in events(db)] == ["itad", "steam"]


def test_same_state_from_both_sources_continues_one_event(db):
    history(db, 1, [(0, 1999, 999, 50, "itad"), (3, 1999, 999, 50, "steam"), (7, 1999, 1999, 0, "steam")])

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(0, 7, 50, 1999)]
    assert events(db)[0][7] == "itad"   # the row that started it


def test_rerun_gives_the_same_events(db):
    history(db, 1, [(0, 1999, 1499, 25), (8, 1999, 999, 50), (10, 1999, 1999, 0)])
    history(db, 2, [(1, 999, 499, 50)])

    first = discount_events.run(session_factory=db)
    before = events(db)
    second = discount_events.run(session_factory=db)

    assert events(db) == before
    assert (first.changed, second.changed) == (3, 3)
    assert second.extra["total"] == 3


def test_new_price_rows_are_picked_up_on_the_next_run(db):
    history(db, 1, [(0, 1999, 999, 50)])
    discount_events.run(session_factory=db)
    history(db, 1, [(6, 1999, 1999, 0)])

    discount_events.run(session_factory=db)

    assert short(events(db)) == [(0, 6, 50, 1999)]


def test_games_without_price_rows_lose_their_events(db):
    history(db, 1, [(0, 1999, 999, 50)])
    discount_events.run(session_factory=db)
    with db() as session:
        session.query(PriceChange).delete()
        session.commit()

    discount_events.run(session_factory=db)

    assert events(db) == []


def test_app_id_option_rebuilds_only_that_game(db):
    history(db, 1, [(0, 1999, 999, 50)])
    history(db, 2, [(0, 999, 499, 50)])

    discount_events.run(app_ids=[2], session_factory=db)

    assert [e[0] for e in events(db)] == [2]


def test_seasonal_flag_from_the_sale_calendar(db):
    with db() as session:
        session.add_all([
            SaleCalendar(name="Steam Spring Sale 2025", kind="seasonal",
                         starts_on=date(2025, 3, 13), ends_on=date(2025, 3, 20)),
            SaleCalendar(name="Steam Next Fest: June 2025", kind="fest",
                         starts_on=date(2025, 6, 9), ends_on=date(2025, 6, 16)),
        ])
        session.commit()
    sale_start = datetime(2025, 3, 13, 17, 0, 5, tzinfo=timezone.utc)   # 10am Pacific (PDT)
    with db() as session:
        session.add(Game(app_id=1, title="Game 1"))
        session.add_all([
            PriceChange(app_id=1, observed_at=datetime(2025, 1, 5, tzinfo=timezone.utc), source="itad",
                        initial_cents=1999, final_cents=999, discount_pct=50),   # before the calendar
            PriceChange(app_id=1, observed_at=datetime(2025, 1, 9, tzinfo=timezone.utc), source="itad",
                        initial_cents=1999, final_cents=1999, discount_pct=0),
            PriceChange(app_id=1, observed_at=sale_start, source="itad",
                        initial_cents=1999, final_cents=499, discount_pct=75),    # in the Spring Sale
            PriceChange(app_id=1, observed_at=datetime(2025, 3, 20, 17, tzinfo=timezone.utc), source="itad",
                        initial_cents=1999, final_cents=1999, discount_pct=0),
            PriceChange(app_id=1, observed_at=datetime(2025, 6, 10, tzinfo=timezone.utc), source="itad",
                        initial_cents=1999, final_cents=1499, discount_pct=25),   # Next Fest isn't a sale
        ])
        session.commit()

    discount_events.run(session_factory=db)

    assert [e[6] for e in events(db)] == [None, True, False]


def test_sale_window_edges_cover_both_pacific_offsets():
    windows = [(datetime(2025, 12, 18, 17, tzinfo=timezone.utc), datetime(2026, 1, 5, 18, tzinfo=timezone.utc))]
    flag = discount_events.during_seasonal_sale

    assert flag(datetime(2025, 12, 18, 16, 59, tzinfo=timezone.utc), windows) is None   # before coverage
    assert flag(datetime(2025, 12, 18, 18, 0, tzinfo=timezone.utc), windows) is True    # 10am PST start
    assert flag(datetime(2026, 1, 5, 17, 59, tzinfo=timezone.utc), windows) is True     # 10am PST end
    assert flag(datetime(2026, 1, 5, 18, 0, tzinfo=timezone.utc), windows) is False
