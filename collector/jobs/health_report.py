#!/usr/bin/env python3
"""
Health report job: write a Markdown summary of how well data collection is going.

Usage
-----
  python -m collector.jobs.health_report                          # writes docs/health/latest.md
  python -m collector.jobs.health_report --output report.md

Sections: games tracked by tier, the share of hot games checked in the last 12 hours,
price changes per source in the last 7 days, failed checks, the longest gaps between
checks, and games with no price history. Only poll_state's latest check is stored, not
every past check, so "gaps" are the time since each game was last checked. The report
names the database type only, never its URL (which holds the password).
"""
import argparse
import logging
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import case, exists, func, select

from collector.db.models import Game, PollState, PriceChange, utcnow
from collector.jobs.common import check_db, setup_logging
from collector.jobs.prices import CHECK_INTERVALS
from collector.settings import PROJECT_ROOT, Session, engine

DEFAULT_OUTPUT = PROJECT_ROOT / "docs" / "health" / "latest.md"
HOT_WINDOW = timedelta(hours=12)
CHANGES_WINDOW = timedelta(days=7)
TOP_N = 10

logger = logging.getLogger(__name__)


def _ago(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    days, hours = divmod(hours, 24)
    return f"{days} d {hours} h" if days else f"{hours} h"


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def _table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return lines


def tiers_section(session) -> list[str]:
    rows = session.execute(
        select(PollState.tier, func.count(), func.sum(case((Game.type == "game", 1), else_=0)))
        .join(Game, Game.app_id == PollState.app_id)
        .group_by(PollState.tier).order_by(PollState.tier)
    ).all()
    total = sum(n for _, n, _ in rows)
    body = [[tier, f"{n:,}", f"{games or 0:,}"] for tier, n, games in rows]
    body.append(["**total**", f"**{total:,}**", f"**{sum(g or 0 for *_, g in rows):,}**"])
    return ["## Games tracked by tier", "",
            *_table(["Tier", "Apps", "Of which type \"game\""], body), ""]


def hot_section(session, now: datetime) -> list[str]:
    hot = session.scalar(select(func.count()).select_from(PollState).where(PollState.tier == "hot"))
    recent = session.scalar(select(func.count()).select_from(PollState).where(
        PollState.tier == "hot", PollState.last_checked_at >= now - HOT_WINDOW))
    target = _ago(CHECK_INTERVALS["hot"])
    return ["## Hot games checked in the last 12 hours", "",
            f"**{recent:,} of {hot:,} hot games ({_pct(recent, hot)})** were checked since "
            f"{(now - HOT_WINDOW):%Y-%m-%d %H:%M} UTC. Hot games are due every {target}, so this "
            "should be close to 100%; lower means the Prices workflow is running late or skipped.", ""]


def changes_section(session, now: datetime) -> list[str]:
    rows = session.execute(
        select(PriceChange.source, func.count())
        .where(PriceChange.observed_at >= now - CHANGES_WINDOW)
        .group_by(PriceChange.source).order_by(PriceChange.source)
    ).all()
    body = [[source, f"{n:,}"] for source, n in rows] or [["(none)", "0"]]
    return ["## Price changes in the last 7 days", "",
            *_table(["Source", "Rows"], body), "",
            "Counted by `observed_at`. ITAD rows carry ITAD's own (usually older) dates, so "
            "this mostly reflects Steam polling.", ""]


def failures_section(session) -> list[str]:
    errors = list(session.scalars(select(PollState.last_error).where(PollState.last_error.is_not(None))))
    total = session.scalar(select(func.count()).select_from(PollState))
    lines = ["## Failed checks", "",
             f"**{len(errors):,} apps ({_pct(len(errors), total)})** failed their latest check.", ""]
    if errors:
        common = Counter(e[:80] for e in errors).most_common(5)
        lines += [*_table(["Error (first 80 characters)", "Apps"], [[f"`{e}`", f"{n:,}"] for e, n in common]), ""]
    return lines


def gaps_section(session, now: datetime) -> list[str]:
    never = session.scalar(select(func.count()).select_from(PollState).where(PollState.last_checked_at.is_(None)))
    overdue = session.scalar(select(func.count()).select_from(PollState).where(
        PollState.next_check_at < now - timedelta(days=1)))
    oldest = session.execute(
        select(PollState.app_id, Game.title, PollState.tier, PollState.last_checked_at, PollState.next_check_at)
        .join(Game, Game.app_id == PollState.app_id)
        .where(PollState.last_checked_at.is_not(None))
        .order_by(PollState.last_checked_at, PollState.app_id).limit(TOP_N)
    ).all()
    body = [[app_id, title.replace("|", "/"), tier, f"{checked:%Y-%m-%d %H:%M}", _ago(now - checked),
             f"{due:%Y-%m-%d %H:%M}" if due else "-"] for app_id, title, tier, checked, due in oldest]
    return ["## Longest gaps between checks", "",
            f"- Never checked: **{never:,}** apps",
            f"- More than a day overdue (`next_check_at` over 24 h ago): **{overdue:,}** apps", "",
            f"The {TOP_N} apps checked longest ago:", "",
            *_table(["App ID", "Title", "Tier", "Last checked (UTC)", "Gap", "Next due (UTC)"], body), ""]


def no_history_section(session) -> list[str]:
    has_rows = exists().where(PriceChange.app_id == Game.app_id)
    games = session.scalar(select(func.count()).select_from(Game).where(Game.type == "game"))
    empty = session.scalar(select(func.count()).select_from(Game).where(Game.type == "game", ~has_rows))
    return ["## Games with no price history", "",
            f"**{empty:,} of {games:,} games ({_pct(empty, games)})** have no `price_changes` rows from "
            "either source. Free games and games not sold in the US store stay at zero.", ""]


def build_report(session, now: datetime) -> str:
    lines = ["# Data health report", "",
             f"Generated {now:%Y-%m-%d %H:%M} UTC from the {engine.dialect.name} database by "
             "`python -m collector.jobs.health_report`.", ""]
    for section in (tiers_section(session), hot_section(session, now), changes_section(session, now),
                    failures_section(session), gaps_section(session, now), no_history_section(session)):
        lines += section
    return "\n".join(lines).rstrip() + "\n"


def run(output: Path = DEFAULT_OUTPUT, now: datetime | None = None, session_factory=Session) -> str:
    with session_factory() as session:
        report = build_report(session, now or utcnow())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding="utf-8", newline="\n")
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m collector.jobs.health_report", description="Write a data health report")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help=f"Where to write the report (default: {DEFAULT_OUTPUT.relative_to(PROJECT_ROOT)})")
    args = parser.parse_args(argv)

    setup_logging()
    if not check_db():
        raise SystemExit(1)
    run(output=args.output)
    logger.info("health_report: wrote %s", args.output)


if __name__ == "__main__":
    main()
