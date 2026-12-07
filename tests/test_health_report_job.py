from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from collector.db.models import Game, PollState, PriceChange
from collector.jobs import health_report

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


@pytest.fixture
def db(migrated_engine):
    hours = lambda n: NOW - timedelta(hours=n)   # noqa: E731
    with sessionmaker(migrated_engine)() as session:
        session.add_all([
            Game(app_id=1, title="Hot recent"), PollState(app_id=1, tier="hot", last_checked_at=hours(2),
                                                          next_check_at=hours(-4)),
            Game(app_id=2, title="Hot stale"), PollState(app_id=2, tier="hot", last_checked_at=hours(30),
                                                         next_check_at=hours(24)),
            Game(app_id=3, title="Normal | failed"), PollState(app_id=3, tier="normal", last_checked_at=hours(100),
                                                               next_check_at=hours(52), last_error="HTTP 500"),
            Game(app_id=4, title="Never checked"), PollState(app_id=4, tier="normal"),
            Game(app_id=5, title="A DLC", type="dlc"), PollState(app_id=5, tier="normal", last_checked_at=hours(1),
                                                                 last_error="HTTP 500"),
        ])
        session.add_all([
            PriceChange(app_id=1, observed_at=hours(3), source="steam", initial_cents=999, final_cents=499,
                        discount_pct=50),
            PriceChange(app_id=1, observed_at=hours(24 * 30), source="itad", initial_cents=999, final_cents=999,
                        discount_pct=0),
            PriceChange(app_id=2, observed_at=hours(24 * 2), source="itad", initial_cents=999, final_cents=249,
                        discount_pct=75),
        ])
        session.commit()
    return sessionmaker(migrated_engine)


def test_report_sections_and_numbers(db, tmp_path):
    out = tmp_path / "health" / "latest.md"

    report = health_report.run(output=out, now=NOW, session_factory=db)

    assert out.read_text(encoding="utf-8") == report
    assert report.startswith("# Data health report\n\nGenerated 2026-12-07 12:00 UTC from the sqlite database")
    assert "| hot | 2 | 2 |" in report
    assert "| normal | 3 | 2 |" in report
    assert "| **total** | **5** | **4** |" in report
    assert "**1 of 2 hot games (50.0%)**" in report
    assert "| itad | 1 |" in report and "| steam | 1 |" in report   # the 30-day-old ITAD row is outside the week
    assert "**2 apps (40.0%)** failed their latest check" in report
    assert "| `HTTP 500` | 2 |" in report
    assert "- Never checked: **1** apps" in report
    assert "More than a day overdue (`next_check_at` over 24 h ago): **1** apps" in report
    assert "**2 of 4 games (50.0%)** have no `price_changes` rows" in report


def test_longest_gaps_lists_oldest_checks_first(db, tmp_path):
    report = health_report.run(output=tmp_path / "r.md", now=NOW, session_factory=db)

    table = report.split("checked longest ago:")[1]
    assert table.index("Normal / failed") < table.index("Hot stale") < table.index("Hot recent")
    assert "| 3 | Normal / failed | normal | 2026-12-03 08:00 | 4 d 4 h |" in table   # "|" in titles escaped


def test_empty_database_still_writes_a_report(migrated_engine, tmp_path):
    report = health_report.run(output=tmp_path / "r.md", now=NOW, session_factory=sessionmaker(migrated_engine))

    assert "**0 of 0 hot games (n/a)**" in report
    assert "| (none) | 0 |" in report


def test_report_never_contains_the_database_url(db, tmp_path):
    report = health_report.run(output=tmp_path / "r.md", now=NOW, session_factory=db)

    assert "://" not in report   # every database URL has one; Neon's also holds the password
