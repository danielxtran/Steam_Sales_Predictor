import pytest
from sqlalchemy.orm import sessionmaker

from collector.db.models import Game, utcnow
from collector.jobs import reviews
from collector.sources import steamspy
from tests.conftest import FakeResponse, load_fixture


@pytest.fixture
def db(migrated_engine):
    with sessionmaker(migrated_engine)() as session:
        session.add_all([
            Game(app_id=570, title="Dota 2"),                                 # no details yet
            Game(app_id=730, title="CS", total_reviews=10),                   # stale SteamSpy count
            Game(app_id=440, title="TF2", total_reviews=999, details_checked_at=utcnow()),  # has Steam details
        ])                                                                    # 774801 isn't in our catalog
        session.commit()
    return sessionmaker(migrated_engine)


@pytest.fixture
def spy_pages(monkeypatch):
    """Queue fake SteamSpy responses; no real requests, and sleeps are recorded, not waited."""
    queue, calls, sleeps = [], [], []

    def fake_get(url, params=None, timeout=None):
        calls.append(params)
        return queue.pop(0)

    monkeypatch.setattr(steamspy.requests, "get", fake_get)
    monkeypatch.setattr(steamspy.time, "sleep", sleeps.append)   # retry waits inside the client
    return queue, calls, sleeps


def page0():
    return FakeResponse(200, load_fixture("steamspy_all_page0.json"))


def review_counts(db):
    with db() as session:
        return {g.app_id: g.total_reviews for g in session.query(Game)}


def test_get_review_counts_adds_positive_and_negative(spy_pages):
    queue, calls, _ = spy_pages
    queue.append(page0())

    counts = steamspy.get_review_counts(0)

    assert counts[570] == 2278372 + 557732
    assert len(counts) == 4
    assert calls == [{"request": "all", "page": 0}]


def test_failed_page_raises(spy_pages):
    queue, _, _ = spy_pages
    queue += [FakeResponse(500)] * 3

    with pytest.raises(steamspy.SteamSpyError, match="page 3"):
        steamspy.get_review_counts(3)


def test_fills_games_without_steam_details_only(db, spy_pages):
    queue, _, sleeps = spy_pages
    queue += [page0(), FakeResponse(200, {})]    # page 1 is past the end of the list

    summary = reviews.run(pages=5, session_factory=db, sleep=sleeps.append)

    assert review_counts(db) == {570: 2278372 + 557732, 730: 8581731 + 1427467, 440: 999}
    assert (summary.checked, summary.changed, summary.failed) == (4, 2, 0)
    assert summary.extra["pages"] == 1
    assert sleeps == [reviews.ALL_PAGE_DELAY]    # one wait, between page 0 and page 1


def test_rerun_with_same_counts_changes_nothing(db, spy_pages):
    queue, _, sleeps = spy_pages
    queue += [page0(), page0()]

    reviews.run(pages=1, session_factory=db, sleep=sleeps.append)
    summary = reviews.run(pages=1, session_factory=db, sleep=sleeps.append)

    assert summary.changed == 0


def test_failed_page_is_skipped_and_the_run_continues(db, spy_pages):
    queue, _, sleeps = spy_pages
    queue += [FakeResponse(503)] * 3 + [page0()]

    summary = reviews.run(pages=2, session_factory=db, sleep=sleeps.append)

    assert summary.failed == 1
    assert summary.extra["pages"] == 1
    assert review_counts(db)[570] == 2278372 + 557732


def test_overloaded_reply_is_retried_a_minute_later(db, spy_pages, caplog):
    queue, _, sleeps = spy_pages
    queue += [FakeResponse(200, text="Connection failed: Too many connections"), page0()]

    summary = reviews.run(pages=1, session_factory=db, sleep=sleeps.append)

    assert summary.failed == 0
    assert sleeps == [steamspy.ALL_PAGE_DELAY]   # one-request-a-minute rule, even on retries
    assert "Too many connections" in caplog.text


def test_time_limit_stops_starting_pages(db, spy_pages):
    queue, calls, sleeps = spy_pages
    queue += [page0(), page0()]
    now = [0.0]

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    summary = reviews.run(pages=5, max_seconds=90, session_factory=db, sleep=sleep, clock=lambda: now[0])

    assert summary.extra["stopped"] == "time limit"
    assert summary.extra["pages"] == 2   # pages 0 and 1 start before the 90 s limit; page 2 doesn't
