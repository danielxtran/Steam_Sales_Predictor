from datetime import date, datetime, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from collector.db.models import (
    DiscountEvent,
    Game,
    PollState,
    PriceChange,
    SaleCalendar,
)

pq = pytest.importorskip("pyarrow.parquet", reason="needs the ml extra: pip install -e '.[ml]'")
from scripts import export_snapshot  # noqa: E402

T = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)


@pytest.fixture
def engine(migrated_engine):
    with sessionmaker(migrated_engine)() as session:
        session.add_all([Game(app_id=i, title=f"Game {i}", release_date=date(2020, 1, i)) for i in (10, 20, 30)])
        session.add_all([PollState(app_id=10, tier="hot", last_checked_at=T), PollState(app_id=20)])
        session.add_all([
            PriceChange(app_id=10, observed_at=T, source="steam", initial_cents=1999, final_cents=999,
                        discount_pct=50),
            PriceChange(app_id=10, observed_at=T.replace(day=28), source="steam", initial_cents=1999,
                        final_cents=1999, discount_pct=0),
            PriceChange(app_id=20, observed_at=T, source="itad", initial_cents=None, final_cents=499,
                        discount_pct=0),
        ])
        session.add(DiscountEvent(app_id=10, started_at=T, discount_pct=50, final_cents=999, base_cents=1999,
                                  during_seasonal_sale=None, source="steam"))
        session.add(SaleCalendar(name="Steam Autumn Sale 2026", kind="seasonal",
                                 starts_on=date(2026, 11, 24), ends_on=date(2026, 12, 1)))
        session.commit()
    return migrated_engine


def test_every_table_is_written_with_its_row_count(engine, tmp_path):
    out = tmp_path / "snapshots" / "2026-12-07"   # created if missing

    counts = export_snapshot.run(out, chunk_size=2, bind=engine)

    assert counts == {"games": 3, "price_changes": 3, "discount_events": 1, "sale_calendar": 1, "poll_state": 2}
    assert sorted(p.name for p in out.iterdir()) == sorted(f"{name}.parquet" for name in counts)


def test_chunks_join_into_one_table_in_primary_key_order(engine, tmp_path):
    export_snapshot.run(tmp_path, chunk_size=2, bind=engine)

    games = pq.read_table(tmp_path / "games.parquet").to_pylist()
    assert [g["app_id"] for g in games] == [10, 20, 30]
    assert games[0]["release_date"] == date(2020, 1, 10)


def test_types_survive_including_nulls_and_utc_times(engine, tmp_path):
    export_snapshot.run(tmp_path, chunk_size=2, bind=engine)

    prices = pq.read_table(tmp_path / "price_changes.parquet")
    assert str(prices.schema.field("observed_at").type) == "timestamp[us, tz=UTC]"
    assert prices.column("initial_cents").to_pylist() == [1999, 1999, None]   # money stays integer cents
    assert prices.column("observed_at").to_pylist()[0] == T
    events = pq.read_table(tmp_path / "discount_events.parquet").to_pylist()
    assert events[0]["ended_at"] is None and events[0]["during_seasonal_sale"] is None
    poll = pq.read_table(tmp_path / "poll_state.parquet")   # the second chunk is all NULL times
    assert poll.column("last_checked_at").to_pylist() == [T, None]


def test_empty_tables_still_get_a_file_with_columns(migrated_engine, tmp_path):
    counts = export_snapshot.run(tmp_path, bind=migrated_engine)

    assert set(counts.values()) == {0}
    assert "discount_pct" in pq.read_table(tmp_path / "discount_events.parquet").column_names
