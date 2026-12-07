from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from collector.db.models import SaleCalendar
from scripts.seed_sale_calendar import EVENTS, SOURCES, seed


def rows(session):
    return {r.name: r for r in session.scalars(select(SaleCalendar))}


def test_events_are_well_formed():
    names = [name for name, *_ in EVENTS]
    assert len(names) == len(set(names))
    for name, kind, starts_on, ends_on, source in EVENTS:
        assert kind in ("seasonal", "fest"), name
        assert starts_on < ends_on, name
        assert (ends_on - starts_on).days <= 20, name     # no typo'd year or month
        assert source in SOURCES, name


def test_seasonal_sales_and_fests_never_overlap_themselves():
    for kind in ("seasonal", "fest"):
        events = sorted((s, e, n) for n, k, s, e, _ in EVENTS if k == kind)
        for (_, prev_end, prev), (start, _, name) in zip(events, events[1:]):
            assert prev_end <= start, f"{prev} overlaps {name}"


def test_only_pre_autumn_2022_sales_come_from_press_coverage():
    for name, _, starts_on, _, source in EVENTS:
        if source.startswith("press_"):
            assert starts_on < date(2022, 11, 22), f"{name}: a Valve post covers this date"


def test_cancelled_next_fest_is_left_out():
    assert not any(s == date(2027, 2, 22) for _, _, s, _, _ in EVENTS)


def test_seed_twice_gives_the_same_rows(migrated_engine):
    with Session(migrated_engine) as session:
        assert seed(session) == (len(EVENTS), 0)
        session.commit()
        assert seed(session) == (0, 0)
        session.commit()

        summer = rows(session)["Steam Summer Sale 2025"]
        assert (summer.kind, summer.starts_on, summer.ends_on) == ("seasonal", date(2025, 6, 26), date(2025, 7, 10))
        assert len(rows(session)) == len(EVENTS)


def test_seed_fixes_changed_dates_and_keeps_other_rows(migrated_engine):
    with Session(migrated_engine) as session:
        session.add(SaleCalendar(name="Steam Summer Sale 2025", kind="seasonal",
                                 starts_on=date(2025, 6, 1), ends_on=date(2025, 6, 2)))
        session.add(SaleCalendar(name="Hand-added event", kind="other", starts_on=date(2020, 1, 1)))
        session.commit()

        assert seed(session) == (len(EVENTS) - 1, 1)
        session.commit()

        assert rows(session)["Steam Summer Sale 2025"].starts_on == date(2025, 6, 26)
        assert "Hand-added event" in rows(session)


def test_lunar_new_year_was_the_fourth_seasonal_sale_until_spring_replaced_it():
    # Valve replaced the Lunar New Year Sale with the Spring Sale from 2023 (post sw_2022_09).
    seasonal = {name: starts_on for name, kind, starts_on, _, _ in EVENTS if kind == "seasonal"}
    lunar = sorted(s.year for n, s in seasonal.items() if "Lunar New Year" in n)
    spring = sorted(s.year for n, s in seasonal.items() if "Spring" in n)
    assert lunar == [2019, 2020, 2021, 2022]
    assert min(spring) == 2023
