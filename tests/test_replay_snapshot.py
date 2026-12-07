from datetime import datetime, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from collector.db.models import DiscountEvent, Game, PollState, PriceChange

pytest.importorskip("pyarrow", reason="needs the ml extra: pip install -e '.[ml]'")
pd = pytest.importorskip("pandas")
from scripts import export_snapshot, replay_snapshot  # noqa: E402
from scripts.seed_sale_calendar import EVENTS  # noqa: E402

LNY_2020 = datetime(2020, 1, 24, 12, tzinfo=timezone.utc)   # inside the Lunar New Year Sale 2020


def test_replay_reseeds_rebuilds_and_counts_flag_changes(migrated_engine, tmp_path):
    with sessionmaker(migrated_engine)() as session:
        session.add_all([Game(app_id=1, title="Game"), PollState(app_id=1)])
        session.add_all([
            PriceChange(app_id=1, observed_at=LNY_2020, source="itad", initial_cents=999, final_cents=499,
                        discount_pct=50),
            PriceChange(app_id=1, observed_at=LNY_2020.replace(day=27), source="itad", initial_cents=999,
                        final_cents=999, discount_pct=0),
        ])
        # As stored before the calendar had Lunar New Year Sales: outside a seasonal sale.
        session.add(DiscountEvent(app_id=1, started_at=LNY_2020, ended_at=LNY_2020.replace(day=27),
                                  discount_pct=50, final_cents=499, base_cents=999, during_seasonal_sale=False,
                                  source="itad"))
        session.commit()
    snapshot = tmp_path / "2020-02-01"
    export_snapshot.run(snapshot, bind=migrated_engine)

    changes = replay_snapshot.replay(snapshot, tmp_path / "out")

    assert changes.to_dict("records") == [{"before": "false", "after": "true", "events": 1}]
    assert len(pd.read_parquet(tmp_path / "out" / "sale_calendar.parquet")) == len(EVENTS)
    assert len(pd.read_parquet(snapshot / "sale_calendar.parquet")) == 0   # the input is only read
