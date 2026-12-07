#!/usr/bin/env python3
"""
Build the leak-free training dataset that every Phase 1 model uses.

Usage
-----
  python -m ml.dataset                                   # newest data/snapshots/<date>/
  python -m ml.dataset --snapshot data/snapshots/2026-12-07 --include-review-count

One example is (app_id, cutoff). Cutoffs are 00:00 UTC on the 1st and 15th of each month
from 2019 on. Features use only data from BEFORE the cutoff, labels only data from the
cutoff ON (see docs/ml/dataset.md and the Modeling rules in CLAUDE.md). Output:
data/datasets/<snapshot folder name>/examples.parquet.

How the rule is enforced: build_examples() loops over cutoffs, and for each one
- past_view() keeps only price rows observed before the cutoff (and applies the ITAD/Steam
  switch-over rule to those rows alone) and only events started before it, blanking any
  ended_at at or after the cutoff (as seen then, that sale was still running);
- every feature function receives only that past view;
- label functions receive only events started at or after the cutoff, plus each game's
  observation end (for censoring).
Nothing here reads the database or collector.settings, so DATABASE_URL isn't needed.
"""
import argparse
import logging
import re
import time as clock
from dataclasses import dataclass
from datetime import date, time, timezone
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOTS_DIR = PROJECT_ROOT / "data" / "snapshots"
DATASETS_DIR = PROJECT_ROOT / "data" / "datasets"
TABLES = ("games", "price_changes", "discount_events", "sale_calendar", "poll_state")

FIRST_CUTOFF = date(2019, 1, 1)
DAY = pd.Timedelta(1, unit="D")
YEAR_DAYS = 365.25
# Same windows as collector.jobs.discount_events (10am Pacific in either daylight-saving
# state); tests/test_ml_dataset.py checks they stay equal.
SALE_START_UTC = time(17, tzinfo=timezone.utc)
SALE_END_UTC = time(18, tzinfo=timezone.utc)
# "Stuck" discount: the last this-many sales were all at the game's deepest discount so far.
STUCK_MIN_STREAK = 2
DEEP_DISCOUNT = 75

META_COLUMNS = ["app_id", "cutoff", "title", "group"]
FEATURE_COLUMNS = [
    # price
    "base_cents", "final_cents", "discount_pct", "max_discount_pct", "low_cents",
    # history
    "n_sales", "days_since_sale_ended", "days_since_sale_started", "gap_median_days", "gap_iqr_days",
    "last_discount_pct", "seasonal_last_depth", "streak_at_max_depth",
    # calendar
    "days_to_next_seasonal", "next_seasonal_type", "in_seasonal_now",
    # game
    "age_days", "publisher_median_discount", "publisher_sales_per_year",
    # data quality
    "tier", "has_itad_history", "polling_days",
]
LEAKY_COLUMNS = ["review_count_LEAKY"]
LABEL_COLUMNS = [
    "next_sale_days", "next_sale_observed", "next_sale_followup_days", "next_sale_depth",
    "new_max_days", "new_max_observed", "new_max_followup_days",
    "first75_days", "first75_observed", "first75_followup_days",
]

logger = logging.getLogger(__name__)


# --- loading -----------------------------------------------------------------

def latest_snapshot(root: Path = SNAPSHOTS_DIR) -> Path:
    """Newest data/snapshots/<YYYY-MM-DD>/ folder."""
    dated = sorted(p for p in root.glob("*") if p.is_dir() and _is_date(p.name))
    if not dated:
        raise FileNotFoundError(f"No snapshots in {root}; run python scripts/export_snapshot.py first")
    return dated[-1]


def _is_date(name: str) -> bool:
    try:
        date.fromisoformat(name)
        return True
    except ValueError:
        return False


def load_snapshot(folder: Path) -> dict[str, pd.DataFrame]:
    return {name: pd.read_parquet(folder / f"{name}.parquet") for name in TABLES}


@dataclass
class Data:
    """One snapshot, sorted and indexed for repeated cutoff slicing."""
    rows: pd.DataFrame      # price_changes, by app_id, observed_at, steam first at equal times
    events: pd.DataFrame    # discount_events, by app_id, started_at; new_sale over full history (labels only)
    windows: pd.DataFrame   # seasonal sales: start, end, type
    games: pd.DataFrame     # indexed by app_id
    ends: pd.Series         # app_id -> last moment the game's price is known (censoring time)
    data_end: pd.Timestamp


def prepare(tables: dict[str, pd.DataFrame]) -> Data:
    rows = tables["price_changes"].sort_values(
        ["app_id", "observed_at", "source"], ascending=[True, True, False], kind="stable").reset_index(drop=True)
    events = tables["discount_events"].sort_values(["app_id", "started_at"], kind="stable").reset_index(drop=True)
    events["new_sale"] = _starts_new_sale(events)

    games = tables["games"].set_index("app_id")
    poll = tables["poll_state"].set_index("app_id")
    games["tier"] = poll["tier"].reindex(games.index)
    has_itad = rows.loc[rows["source"] == "itad", "app_id"].unique()
    # Reporting group for scores (Modeling rule c). Uses today's tier and the whole history,
    # so it is metadata for splitting scores, never a model input.
    games["group"] = np.select([games["tier"].eq("hot"), games.index.isin(has_itad)],
                               ["hot", "itad history"], default="polling only")

    # Censoring time: the latest moment each game's price is known. A successful Steam check
    # confirms an unchanged price up to last_checked_at, but the Prices job also stores no
    # row (and no error) when a game has no price at all, e.g. it was delisted. So polling
    # counts only for games with a steam row (a price was confirmed) whose latest check
    # succeeded; every other game is known only up to its last price row.
    last_row = rows.groupby("app_id")["observed_at"].max()
    has_steam = rows.loc[rows["source"] == "steam", "app_id"].unique()
    confirmed = poll.index.isin(has_steam) & poll["last_error"].isna()
    checked = pd.to_datetime(poll["last_checked_at"], utc=True).where(confirmed)
    ends = pd.concat([last_row, checked], axis=1).max(axis=1)
    return Data(rows=rows, events=events, windows=seasonal_windows(tables["sale_calendar"]),
                games=games, ends=ends, data_end=ends.max())


def seasonal_windows(calendar: pd.DataFrame) -> pd.DataFrame:
    seasonal = calendar[(calendar["kind"] == "seasonal") & calendar["ends_on"].notna()]
    windows = pd.DataFrame({
        "start": pd.to_datetime([pd.Timestamp.combine(d, SALE_START_UTC) for d in seasonal["starts_on"]], utc=True),
        "end": pd.to_datetime([pd.Timestamp.combine(d, SALE_END_UTC) for d in seasonal["ends_on"]], utc=True),
        "type": pd.Series([sale_type(name) for name in seasonal["name"]], dtype=object),
    })
    return windows.sort_values("start").reset_index(drop=True)


def sale_type(name: str) -> str:
    match = re.search(r"Lunar New Year|Spring|Summer|Autumn|Winter", name)
    return match.group(0).lower().replace(" ", "_") if match else "other"


def _starts_new_sale(events: pd.DataFrame) -> pd.Series:
    """True unless the game's previous event ended exactly when this one started (a depth or
    base-price change inside one sale). Looks only at the previous event, never later ones."""
    prev_end = events.groupby("app_id")["ended_at"].shift()
    return ~(prev_end == events["started_at"])


def cutoffs(first: date, data_end: pd.Timestamp) -> list[pd.Timestamp]:
    """00:00 UTC on the 1st and 15th of each month, from `first` to before the data ends."""
    out = []
    for month_start in pd.date_range(pd.Timestamp(first.replace(day=1)), data_end.tz_convert(None), freq="MS"):
        for day in (1, 15):
            cutoff = month_start.replace(day=day).tz_localize("UTC")
            if pd.Timestamp(first, tz="UTC") <= cutoff < data_end:
                out.append(cutoff)
    return out


# --- the past view: everything a feature may see --------------------------------

@dataclass
class Past:
    rows: pd.DataFrame     # preferred price rows observed before the cutoff
    events: pd.DataFrame   # events started before the cutoff, ended_at blanked if not ended by then
    sales: pd.DataFrame    # the events that start a new sale
    windows: pd.DataFrame  # seasonal sales (a published schedule; see docs/ml/dataset.md)


def past_view(data: Data, cutoff: pd.Timestamp) -> Past:
    rows = data.rows[data.rows["observed_at"] < cutoff]
    rows = preferred_rows(rows)

    events = data.events[data.events["started_at"] < cutoff].drop(columns="new_sale")
    events = events.assign(ended_at=events["ended_at"].where(events["ended_at"] < cutoff))
    events["new_sale"] = _starts_new_sale(events)
    next_start = events.groupby("app_id")["started_at"].shift(-1)
    events["ends_sale"] = events["ended_at"].notna() & ~(next_start == events["ended_at"])
    return Past(rows=rows, events=events, sales=events[events["new_sale"]], windows=data.windows)


def preferred_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """ITAD/Steam switch-over, applied to the rows given: from a game's first steam row on,
    its itad rows are dropped. Called on rows before the cutoff only."""
    first_steam = rows[rows["source"] == "steam"].groupby("app_id")["observed_at"].min()
    switch = rows["app_id"].map(first_steam)
    return rows[(rows["source"] == "steam") | switch.isna() | (rows["observed_at"] < switch)]


# --- features (past view only) ----------------------------------------------------

def _days(delta) -> pd.Series:
    return delta / DAY


def price_features(past: Past) -> pd.DataFrame:
    rows = past.rows
    by_game = rows.groupby("app_id")
    latest = by_game.tail(1).set_index("app_id")
    out = pd.DataFrame({
        "final_cents": latest["final_cents"],
        "discount_pct": latest["discount_pct"],
        "max_discount_pct": by_game["discount_pct"].max(),
        "low_cents": by_game["final_cents"].min(),
        "first_row_at": by_game["observed_at"].min(),
    })
    # Full price: the latest row that reports one (some migrated ITAD rows don't).
    out["base_cents"] = rows[rows["initial_cents"].notna()].groupby("app_id")["initial_cents"].last()
    out["first_steam_at"] = rows[rows["source"] == "steam"].groupby("app_id")["observed_at"].min()
    out["has_itad_history"] = out.index.isin(rows.loc[rows["source"] == "itad", "app_id"].unique())
    return out


def history_features(past: Past, cutoff: pd.Timestamp, index: pd.Index) -> pd.DataFrame:
    events, sales = past.events, past.sales
    out = pd.DataFrame(index=index)
    out["n_sales"] = sales.groupby("app_id").size().reindex(index, fill_value=0)
    out["days_since_sale_started"] = _days(cutoff - sales.groupby("app_id")["started_at"].max())
    ended = events[events["ends_sale"]].groupby("app_id")["ended_at"].max()
    out["days_since_sale_ended"] = _days(cutoff - ended)

    gaps = _days(sales.groupby("app_id")["started_at"].diff()).dropna()
    gap_groups = gaps.groupby(sales.loc[gaps.index, "app_id"])
    out["gap_median_days"] = gap_groups.median()
    iqr = gap_groups.quantile(0.75) - gap_groups.quantile(0.25)
    out["gap_iqr_days"] = iqr.where(gap_groups.size() >= 2)

    by_game = events.groupby("app_id")
    out["last_discount_pct"] = by_game["discount_pct"].last()
    # Sales (events) in a row, counting back from the latest, at the deepest discount so far.
    deepest = events["app_id"].map(by_game["discount_pct"].max())
    position = by_game.cumcount()
    last_other = position.where(events["discount_pct"] != deepest).groupby(events["app_id"]).max()
    streak = by_game.size() - (last_other.reindex(by_game.size().index).fillna(-1) + 1)
    out["streak_at_max_depth"] = streak.reindex(index, fill_value=0).astype(int)
    return out


def calendar_features(past: Past, cutoff: pd.Timestamp, first_row_at: pd.Series) -> pd.DataFrame:
    windows, events = past.windows, past.events
    out = pd.DataFrame(index=first_row_at.index)
    started = windows[windows["start"] < cutoff]
    upcoming = windows[windows["start"] >= cutoff]
    out["in_seasonal_now"] = bool(((windows["start"] <= cutoff) & (cutoff < windows["end"])).any())
    if not upcoming.empty:
        out["days_to_next_seasonal"] = _days(upcoming["start"].iloc[0] - cutoff)
        out["next_seasonal_type"] = upcoming["type"].iloc[0]
    else:
        out["days_to_next_seasonal"], out["next_seasonal_type"] = np.nan, None
    if started.empty:
        out["seasonal_last_depth"] = np.nan   # before the calendar's coverage: unknown
        return out
    # The game's deepest discount during the latest seasonal sale that started before the
    # cutoff (only the part before the cutoff); 0 if it wasn't discounted, NaN if we have no
    # price data for it from that sale's start.
    start, end = started["start"].iloc[-1], min(started["end"].iloc[-1], cutoff)
    overlap = events[(events["started_at"] < end) & (events["ended_at"].isna() | (events["ended_at"] > start))]
    depth = overlap.groupby("app_id")["discount_pct"].max().reindex(out.index).fillna(0)
    out["seasonal_last_depth"] = depth.where(first_row_at <= start)
    return out


def publisher_features(past: Past, cutoff: pd.Timestamp, examples: pd.DataFrame) -> pd.DataFrame:
    """Median sale depth and sales per year of the publisher's OTHER games before the cutoff.
    examples: indexed by app_id with publisher, n_sales and first_row_at."""
    out = pd.DataFrame(index=examples.index, columns=["publisher_median_discount", "publisher_sales_per_year"],
                       dtype=float)
    pub = examples["publisher"].astype("string").str.strip()
    have = (pub.str.len() > 0).fillna(False).astype(bool)
    if not have.any():
        return out
    codes, names = pd.factorize(pub[have])
    exposure = _days(cutoff - examples.loc[have, "first_row_at"]).to_numpy() / YEAR_DAYS
    own_sales = examples.loc[have, "n_sales"].to_numpy()
    pub_sales = np.bincount(codes, own_sales, len(names))
    pub_exposure = np.bincount(codes, exposure, len(names))
    other_exposure = pub_exposure[codes] - exposure
    with np.errstate(invalid="ignore", divide="ignore"):
        rate = (pub_sales[codes] - own_sales) / other_exposure
    out.loc[have, "publisher_sales_per_year"] = np.where(other_exposure > 1e-9, rate, np.nan)

    # Medians without the game itself: depth histograms (0-100) per publisher minus the game's own.
    position = pd.Series(np.arange(have.sum()), index=examples.index[have])
    sales = past.sales[past.sales["app_id"].isin(position.index)]
    rows = position[sales["app_id"]].to_numpy()
    depth = sales["discount_pct"].to_numpy().astype(int)
    own = np.zeros((len(position), 101), dtype=np.int32)
    np.add.at(own, (rows, depth), 1)
    per_pub = np.zeros((len(names), 101), dtype=np.int32)
    np.add.at(per_pub, (codes[rows], depth), 1)
    out.loc[have, "publisher_median_discount"] = _histogram_median(per_pub[codes] - own)
    return out


def _histogram_median(hist: np.ndarray) -> np.ndarray:
    n = hist.sum(axis=1)
    cum = hist.cumsum(axis=1)
    low = (cum > ((n - 1) // 2)[:, None]).argmax(axis=1)
    high = (cum > (n // 2)[:, None]).argmax(axis=1)
    return np.where(n > 0, (low + high) / 2, np.nan)


# --- labels (events from the cutoff on, plus each game's observation end) -------

def labels(future: pd.DataFrame, cutoff: pd.Timestamp, ends: pd.Series, feats: pd.DataFrame) -> pd.DataFrame:
    """future: events with started_at >= cutoff. feats: the example's features (for which
    games each label applies to, and the depth a new max must beat)."""
    out = pd.DataFrame(index=feats.index)
    followup = _days(ends.reindex(feats.index) - cutoff)

    def time_to(first_at: pd.Series, eligible: pd.Series, name: str) -> None:
        first_at = first_at.reindex(feats.index)
        observed = first_at.notna() & eligible
        out[f"{name}_days"] = _days(first_at - cutoff).where(observed)
        out[f"{name}_observed"] = observed.where(eligible)
        out[f"{name}_followup_days"] = out[f"{name}_days"].fillna(followup).where(eligible)

    next_sale = future[future["new_sale"]].groupby("app_id").first()
    everyone = pd.Series(True, index=feats.index)
    time_to(next_sale["started_at"], everyone, "next_sale")
    out["next_sale_depth"] = next_sale["discount_pct"].reindex(feats.index).where(out["next_sale_observed"].astype(bool))

    deepest = feats["max_discount_pct"]
    deeper = future[future["discount_pct"] > future["app_id"].map(deepest)]
    time_to(deeper.groupby("app_id")["started_at"].min(), feats["streak_at_max_depth"] >= STUCK_MIN_STREAK,
            "new_max")

    deep = future[future["discount_pct"] >= DEEP_DISCOUNT]
    time_to(deep.groupby("app_id")["started_at"].min(), deepest < DEEP_DISCOUNT, "first75")
    return out


# --- putting it together ----------------------------------------------------------

def examples_at(data: Data, cutoff: pd.Timestamp, include_review_count: bool = False) -> pd.DataFrame:
    past = past_view(data, cutoff)
    feats = price_features(past)
    games = data.games.reindex(feats.index)
    paid = (feats["base_cents"].fillna(0) > 0) | (feats["final_cents"] > 0)
    keep = paid & games["type"].eq("game") & (data.ends.reindex(feats.index) > cutoff)
    feats, games = feats[keep], games[keep]
    if feats.empty:
        return pd.DataFrame()

    feats = feats.join(history_features(past, cutoff, feats.index))
    feats = feats.join(calendar_features(past, cutoff, feats["first_row_at"]))
    release = pd.to_datetime(games["release_date"]).dt.tz_localize("UTC")
    feats["age_days"] = _days(cutoff - release)
    feats["publisher"] = games["publisher"]
    feats = feats.join(publisher_features(past, cutoff, feats))
    feats["tier"] = games["tier"]
    feats["polling_days"] = _days(cutoff - feats["first_steam_at"]).fillna(0)
    if include_review_count:
        feats["review_count_LEAKY"] = games["total_reviews"]

    future = data.events[data.events["started_at"] >= cutoff]
    out = feats.join(labels(future, cutoff, data.ends, feats))
    out["cutoff"] = cutoff
    out["title"] = games["title"]
    out["group"] = games["group"]
    out.index.name = "app_id"
    columns = META_COLUMNS + FEATURE_COLUMNS + (LEAKY_COLUMNS if include_review_count else []) + LABEL_COLUMNS
    return out.reset_index()[columns]


def build_examples(tables: dict[str, pd.DataFrame], first_cutoff: date = FIRST_CUTOFF,
                   include_review_count: bool = False) -> pd.DataFrame:
    data = prepare(tables)
    parts = []
    for cutoff in cutoffs(first_cutoff, data.data_end):
        part = examples_at(data, cutoff, include_review_count)
        if not part.empty:
            parts.append(part)
    if not parts:
        return pd.DataFrame(columns=META_COLUMNS + FEATURE_COLUMNS + LABEL_COLUMNS)
    examples = pd.concat(parts, ignore_index=True)
    for column in ("base_cents", "final_cents", "low_cents"):
        examples[column] = examples[column].round().astype("Int64")   # money stays integer cents
    for column in ("next_sale_observed", "new_max_observed", "first75_observed"):
        examples[column] = examples[column].astype("boolean")
    return examples


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ml.dataset", description="Build the Phase 1 training dataset")
    parser.add_argument("--snapshot", type=Path, default=None,
                        help="Snapshot folder (default: newest dated folder in data/snapshots/)")
    parser.add_argument("--output", type=Path, default=None,
                        help="Output file (default: data/datasets/<snapshot folder name>/examples.parquet)")
    parser.add_argument("--include-review-count", action="store_true",
                        help="Add review_count_LEAKY (today's review count: leaks future popularity)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")

    snapshot = args.snapshot or latest_snapshot()
    output = args.output or DATASETS_DIR / snapshot.name / "examples.parquet"
    started = clock.monotonic()
    logger.info("Building examples from %s", snapshot)
    examples = build_examples(load_snapshot(snapshot), include_review_count=args.include_review_count)
    output.parent.mkdir(parents=True, exist_ok=True)
    examples.to_parquet(output, index=False)
    logger.info("dataset: %s examples, %d cutoffs, %s games -> %s in %.1fs", f"{len(examples):,}",
                examples["cutoff"].nunique(), f"{examples['app_id'].nunique():,}", output,
                clock.monotonic() - started)


if __name__ == "__main__":
    main()
