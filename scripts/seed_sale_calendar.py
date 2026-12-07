#!/usr/bin/env python3
"""
Fill sale_calendar with Steam's major seasonal sales and Next Fests.

Usage
-----
  python scripts/seed_sale_calendar.py

Safe to re-run: rows are matched by name, so changed dates are updated and nothing is
duplicated. Rows not listed here are left alone. Add new events to EVENTS as Valve
announces them.

Dates come from Valve posts wherever one gives them; SOURCES maps each source key to its
URL. Valve's posts don't date the seasonal sales before the Autumn Sale 2022 (except the
Lunar New Year Sale 2020, a Valve sale event with its own start and end), so those come
from press coverage (source keys starting "press_") and are used only where a dated
source supports them and no source contradicts them.

The four major seasonal sales were Lunar New Year, Summer, Autumn and Winter until 2022;
Valve replaced Lunar New Year with the Spring Sale from 2023, so there was no Spring Sale
before 2023. Still missing: Next Fest June 2022 (see docs/decisions.md). Events start and
end at 10am Pacific on the dates given, so ends_on is the day the event ends (at 10am),
not the last full day.
"""
import logging
from datetime import date

from sqlalchemy import select

from collector.db.models import SaleCalendar
from collector.jobs.common import check_db, setup_logging
from collector.settings import Session

logger = logging.getLogger(__name__)

_STEAMWORKS = "https://store.steampowered.com/news/group/4145017/view/"   # Steamworks Development
_STEAM = "https://store.steampowered.com/news/group/4/view/"              # Steam

SOURCES = {
    "steam_2019_12": _STEAM + "1702854380389713063",           # The Steam Game Festival
    "steam_2020_03": _STEAM + "1696107224077118344",           # Steam Game Festival: Spring Edition
    "steam_2020_06": _STEAM + "4534507336203365605",           # Steam Game Festival, Summer Edition On Now
    "steam_2020_10": _STEAM + "2845666883497316109",           # The Steam Game Festival: Autumn Edition On Now
    "steam_2020_01": _STEAM + "1688218948706304519",           # Lunar New Year 2020 Sale (event: Jan 23 - 27)
    "sw_2020_11": _STEAMWORKS + "2957137317345106954",         # Opt-in ... Steam Game Festival: February 2021
    "sw_2021_05": _STEAMWORKS + "3074248029696169272",         # Steamworks 2021 Year-to-Date Recap
    "sw_2021_07": _STEAMWORKS + "3001069789761631204",         # Registration ... Next Fest, October Edition
    "sw_2021_11": _STEAMWORKS + "3104662546546456973",         # Registration ... Next Fest, February Edition
    "sw_2022_02": _STEAMWORKS + "3104662546564716821",         # Four major seasonal sales: Lunar New Year, ...
    "sw_2022_07": _STEAMWORKS + "3325360490871207515",         # Next Fest October 2022 Registration
    "sw_2022_09": _STEAMWORKS + "3282583269823858400",         # Changes to Four Major Seasonal Steam Sales
    "sw_2022_10": _STEAMWORKS + "3314110913455931220",         # Next Fest February 2023 Registration
    "sw_2023_02": _STEAMWORKS + "3645136358931000680",         # 2023 Official Steam Sales and Fests Schedule
    "sw_2024_02": _STEAMWORKS + "3970553774441642998",         # Full list of official 2024 Steam events
    "sw_2025_02": _STEAMWORKS + "497187349280587903",          # Official dates ... 2nd half of 2025 (and 1st half)
    "sw_2026_01": _STEAMWORKS + "493837645658461607",          # Steam events ... 2nd half of 2026 (and 1st half)
    "sw_2026_07": _STEAMWORKS + "668369251018480124",          # Steam sales and events ... for 2027
    # Not Valve: press coverage, for seasonal sales no readable Valve post dates.
    "press_2019": "https://steambase.io/sales/2019",
    "press_2019_q4": "https://www.thefpsreview.com/2019/10/20/here-are-the-dates-for-steams-halloween-autumn-and-winter-sales/",
    "press_2020": "https://steambase.io/sales/2020",
    "press_2020_autumn": "https://gamerant.com/steam-autumn-sale-november-december-2020/",
    "press_2021": "https://www.pcgamer.com/valve-confirms-steam-sale-dates-for-the-rest-of-2021/",
    "press_2021_q4": "https://www.videogameschronicle.com/news/steams-halloween-autumn-and-winter-2021-sales-have-been-dated/",
    "press_2022": "https://www.pcgamer.com/steam-reveals-2022-sale-dates-and-discount-policy-changes/",
    "press_lny_2019": "https://www.pcgamer.com/the-steam-lunar-new-year-sale-2019-is-live-now/",
    "press_lny_2021": "https://www.pcgamer.com/steam-lunar-new-year-sale-2021/",
    "press_lny_2022": "https://www.pcgamer.com/steam-lunar-new-year-sale-2022/",
}

# (name, kind, starts_on, ends_on, source key)
EVENTS = [
    # Steam Game Festival, renamed Steam Next Fest in 2021.
    ("Steam Game Festival: December 2019", "fest", date(2019, 12, 12), date(2019, 12, 14), "steam_2019_12"),
    ("Steam Game Festival: Spring 2020", "fest", date(2020, 3, 18), date(2020, 3, 23), "steam_2020_03"),
    ("Steam Game Festival: Summer 2020", "fest", date(2020, 6, 16), date(2020, 6, 22), "steam_2020_06"),
    ("Steam Game Festival: Autumn 2020", "fest", date(2020, 10, 7), date(2020, 10, 13), "steam_2020_10"),
    ("Steam Game Festival: February 2021", "fest", date(2021, 2, 3), date(2021, 2, 9), "sw_2020_11"),
    ("Steam Next Fest: June 2021", "fest", date(2021, 6, 16), date(2021, 6, 22), "sw_2021_05"),
    ("Steam Next Fest: October 2021", "fest", date(2021, 10, 1), date(2021, 10, 7), "sw_2021_07"),
    ("Steam Next Fest: February 2022", "fest", date(2022, 2, 21), date(2022, 2, 28), "sw_2021_11"),
    ("Steam Next Fest: October 2022", "fest", date(2022, 10, 3), date(2022, 10, 10), "sw_2022_07"),
    ("Steam Next Fest: February 2023", "fest", date(2023, 2, 6), date(2023, 2, 13), "sw_2022_10"),
    ("Steam Next Fest: June 2023", "fest", date(2023, 6, 19), date(2023, 6, 26), "sw_2023_02"),
    ("Steam Next Fest: October 2023", "fest", date(2023, 10, 9), date(2023, 10, 16), "sw_2023_02"),
    ("Steam Next Fest: February 2024", "fest", date(2024, 2, 5), date(2024, 2, 12), "sw_2024_02"),
    ("Steam Next Fest: June 2024", "fest", date(2024, 6, 10), date(2024, 6, 17), "sw_2024_02"),
    ("Steam Next Fest: October 2024", "fest", date(2024, 10, 14), date(2024, 10, 21), "sw_2024_02"),
    ("Steam Next Fest: February 2025", "fest", date(2025, 2, 24), date(2025, 3, 3), "sw_2025_02"),
    ("Steam Next Fest: June 2025", "fest", date(2025, 6, 9), date(2025, 6, 16), "sw_2025_02"),
    ("Steam Next Fest: October 2025", "fest", date(2025, 10, 13), date(2025, 10, 20), "sw_2025_02"),
    ("Steam Next Fest: February 2026", "fest", date(2026, 2, 23), date(2026, 3, 2), "sw_2026_01"),
    ("Steam Next Fest: June 2026", "fest", date(2026, 6, 15), date(2026, 6, 22), "sw_2026_01"),
    ("Steam Next Fest: October 2026", "fest", date(2026, 10, 19), date(2026, 10, 26), "sw_2026_07"),
    # Next Fest: February 2027 (February 22 - March 1) was cancelled by Valve, so it's left out.
    ("Steam Next Fest: June 2027", "fest", date(2027, 6, 14), date(2027, 6, 21), "sw_2026_07"),

    # Major seasonal sales: Lunar New Year, Summer, Autumn, Winter until 2022 (sw_2022_02), then
    # Spring replaced Lunar New Year (sw_2022_09). Mostly press coverage until the Autumn Sale 2022.
    ("Steam Lunar New Year Sale 2019", "seasonal", date(2019, 2, 4), date(2019, 2, 11), "press_lny_2019"),
    ("Steam Summer Sale 2019", "seasonal", date(2019, 6, 25), date(2019, 7, 9), "press_2019"),
    ("Steam Autumn Sale 2019", "seasonal", date(2019, 11, 26), date(2019, 12, 3), "press_2019_q4"),
    ("Steam Winter Sale 2019", "seasonal", date(2019, 12, 19), date(2020, 1, 2), "press_2019_q4"),
    ("Steam Lunar New Year Sale 2020", "seasonal", date(2020, 1, 23), date(2020, 1, 27), "steam_2020_01"),
    ("Steam Summer Sale 2020", "seasonal", date(2020, 6, 25), date(2020, 7, 9), "press_2020"),
    ("Steam Autumn Sale 2020", "seasonal", date(2020, 11, 25), date(2020, 12, 1), "press_2020_autumn"),
    ("Steam Winter Sale 2020", "seasonal", date(2020, 12, 22), date(2021, 1, 5), "press_2020"),
    ("Steam Lunar New Year Sale 2021", "seasonal", date(2021, 2, 11), date(2021, 2, 15), "press_lny_2021"),
    ("Steam Summer Sale 2021", "seasonal", date(2021, 6, 24), date(2021, 7, 8), "press_2021"),
    ("Steam Autumn Sale 2021", "seasonal", date(2021, 11, 24), date(2021, 11, 30), "press_2021_q4"),
    ("Steam Winter Sale 2021", "seasonal", date(2021, 12, 22), date(2022, 1, 5), "press_2021_q4"),
    ("Steam Lunar New Year Sale 2022", "seasonal", date(2022, 1, 27), date(2022, 2, 3), "press_lny_2022"),
    ("Steam Summer Sale 2022", "seasonal", date(2022, 6, 23), date(2022, 7, 7), "press_2022"),
    ("Steam Autumn Sale 2022", "seasonal", date(2022, 11, 22), date(2022, 11, 29), "sw_2022_09"),
    ("Steam Winter Sale 2022", "seasonal", date(2022, 12, 22), date(2023, 1, 5), "sw_2022_09"),
    ("Steam Spring Sale 2023", "seasonal", date(2023, 3, 16), date(2023, 3, 23), "sw_2023_02"),
    ("Steam Summer Sale 2023", "seasonal", date(2023, 6, 29), date(2023, 7, 13), "sw_2023_02"),
    ("Steam Autumn Sale 2023", "seasonal", date(2023, 11, 21), date(2023, 11, 28), "sw_2023_02"),
    ("Steam Winter Sale 2023", "seasonal", date(2023, 12, 21), date(2024, 1, 4), "sw_2023_02"),
    ("Steam Spring Sale 2024", "seasonal", date(2024, 3, 14), date(2024, 3, 21), "sw_2024_02"),
    ("Steam Summer Sale 2024", "seasonal", date(2024, 6, 27), date(2024, 7, 11), "sw_2024_02"),
    ("Steam Autumn Sale 2024", "seasonal", date(2024, 11, 27), date(2024, 12, 4), "sw_2024_02"),
    ("Steam Winter Sale 2024", "seasonal", date(2024, 12, 19), date(2025, 1, 2), "sw_2024_02"),
    ("Steam Spring Sale 2025", "seasonal", date(2025, 3, 13), date(2025, 3, 20), "sw_2025_02"),
    ("Steam Summer Sale 2025", "seasonal", date(2025, 6, 26), date(2025, 7, 10), "sw_2025_02"),
    ("Steam Autumn Sale 2025", "seasonal", date(2025, 9, 29), date(2025, 10, 6), "sw_2025_02"),
    ("Steam Winter Sale 2025", "seasonal", date(2025, 12, 18), date(2026, 1, 5), "sw_2025_02"),
    ("Steam Spring Sale 2026", "seasonal", date(2026, 3, 19), date(2026, 3, 26), "sw_2026_01"),
    ("Steam Summer Sale 2026", "seasonal", date(2026, 6, 25), date(2026, 7, 9), "sw_2026_01"),
    ("Steam Autumn Sale 2026", "seasonal", date(2026, 10, 1), date(2026, 10, 8), "sw_2026_07"),
    ("Steam Winter Sale 2026", "seasonal", date(2026, 12, 17), date(2027, 1, 4), "sw_2026_07"),
    ("Steam Spring Sale 2027", "seasonal", date(2027, 3, 18), date(2027, 3, 25), "sw_2026_07"),
    ("Steam Summer Sale 2027", "seasonal", date(2027, 6, 24), date(2027, 7, 8), "sw_2026_07"),
]


def seed(session) -> tuple[int, int]:
    """Insert missing events and update changed ones. Returns (added, updated)."""
    existing = {row.name: row for row in session.scalars(select(SaleCalendar))}
    added = updated = 0
    for name, kind, starts_on, ends_on, _ in EVENTS:
        row = existing.get(name)
        if row is None:
            session.add(SaleCalendar(name=name, kind=kind, starts_on=starts_on, ends_on=ends_on))
            added += 1
        elif (row.kind, row.starts_on, row.ends_on) != (kind, starts_on, ends_on):
            row.kind, row.starts_on, row.ends_on = kind, starts_on, ends_on
            updated += 1
    return added, updated


def main() -> None:
    setup_logging()
    if not check_db():
        raise SystemExit(1)
    with Session() as session:
        added, updated = seed(session)
        session.commit()
    logger.info("sale_calendar: %d events listed, %d added, %d updated", len(EVENTS), added, updated)


if __name__ == "__main__":
    main()
