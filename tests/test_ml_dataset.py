from datetime import date
from types import SimpleNamespace

import pytest

pd = pytest.importorskip("pandas", reason="needs the ml extra: pip install -e '.[ml]'")
from collector.jobs import discount_events  # noqa: E402
from ml import dataset  # noqa: E402

T0 = pd.Timestamp("2025-01-01", tz="UTC")
END = 100   # day the data ends (poll_state.last_checked_at)


def day(n: float) -> pd.Timestamp:
    return T0 + pd.Timedelta(n, unit="D")


def snapshot(histories: dict, publishers: dict | None = None, calendar=(), end: float = END,
             tiers: dict | None = None, errors: dict | None = None) -> dict:
    """histories: {app_id: [(day, base_cents, final_cents, discount_pct[, source])]}.
    Events are built by the real discount_events job code from the whole history, as on Neon."""
    rows, events = [], []
    for app_id, history in histories.items():
        game_rows = [SimpleNamespace(app_id=app_id, observed_at=day(n), initial_cents=base, final_cents=final,
                                     discount_pct=pct, source=src[0] if src else "steam")
                     for n, base, final, pct, *src in history]
        game_rows.sort(key=lambda r: (r.observed_at, r.source != "steam"))
        rows += [vars(r) for r in game_rows]
        events += discount_events.build_events(app_id, game_rows)
    publishers = publishers or {}
    ids = list(histories)
    return {
        "price_changes": pd.DataFrame(rows),
        "discount_events": pd.DataFrame(events, columns=["app_id", "started_at", "ended_at", "discount_pct",
                                                         "final_cents", "base_cents", "source"]),
        "games": pd.DataFrame({"app_id": ids, "title": [f"Game {i}" for i in ids], "type": "game",
                               "publisher": [publishers.get(i) for i in ids],
                               "release_date": date(2020, 1, 1), "total_reviews": 1000}),
        "poll_state": pd.DataFrame({"app_id": ids, "tier": [(tiers or {}).get(i, "normal") for i in ids],
                                    "last_checked_at": day(end), "last_error": [(errors or {}).get(i) for i in ids],
                                    "itad_checked_at": pd.NaT}),
        "sale_calendar": pd.DataFrame(list(calendar), columns=["name", "kind", "starts_on", "ends_on"]),
    }


def at(tables, cutoff_day: float, **kwargs) -> pd.Series | pd.DataFrame:
    rows = dataset.examples_at(dataset.prepare(tables), day(cutoff_day), **kwargs).set_index("app_id")
    return rows.iloc[0] if len(rows) == 1 else rows


BASE = [(0, 1999, 1999, 0), (5, 1999, 999, 50), (12, 1999, 1999, 0)]


# --- the four required proofs ----------------------------------------------------

def test_a_sale_one_day_after_the_cutoff_changes_no_feature():
    before = snapshot({1: BASE})
    after = snapshot({1: BASE + [(32, 1999, 499, 75), (40, 1999, 1999, 0)]})

    a, b = at(before, 31), at(after, 31)

    assert a[dataset.FEATURE_COLUMNS].equals(b[dataset.FEATURE_COLUMNS])
    assert (a["next_sale_observed"], b["next_sale_observed"]) == (False, True)
    assert b["next_sale_days"] == 1 and b["next_sale_depth"] == 75


def test_whole_dataset_features_ignore_later_data():
    early = snapshot({1: BASE}, end=50)
    later = snapshot({1: BASE + [(52, 1999, 499, 75), (60, 2999, 2999, 0)]}, end=END)

    a, b = (dataset.build_examples(t, first_cutoff=date(2025, 1, 1)) for t in (early, later))

    shared = a["cutoff"].unique()
    b = b[b["cutoff"].isin(shared)].reset_index(drop=True)
    assert len(shared) == 3   # Jan 15, Feb 1, Feb 15 (Jan 1: the first row is at the cutoff, not before)
    assert a[dataset.FEATURE_COLUMNS].equals(b[dataset.FEATURE_COLUMNS])


def test_a_sale_running_at_the_cutoff_is_seen_as_still_running():
    ends_soon = snapshot({1: [(0, 1999, 1999, 0), (25, 1999, 999, 50), (33, 1999, 1999, 0)]})
    ends_late = snapshot({1: [(0, 1999, 1999, 0), (25, 1999, 999, 50), (80, 1999, 1999, 0)]})

    a, b = at(ends_soon, 31), at(ends_late, 31)

    assert a[dataset.FEATURE_COLUMNS].equals(b[dataset.FEATURE_COLUMNS])
    assert pd.isna(a["days_since_sale_ended"])     # its end (day 33) is after the cutoff
    assert a["discount_pct"] == 50


def test_publisher_features_exclude_the_game_itself():
    histories = {
        1: [(0, 999, 999, 0), (5, 999, 499, 50), (8, 999, 999, 0)],
        2: [(0, 999, 999, 0), (3, 999, 799, 20), (6, 999, 999, 0), (9, 999, 699, 30), (12, 999, 999, 0)],
        3: [(0, 999, 999, 0), (4, 999, 99, 90), (7, 999, 999, 0)],
    }
    pubs = {1: "Pub", 2: "Pub", 3: "Solo"}
    rows = at(snapshot(histories, pubs), 20)

    assert rows.loc[1, "publisher_median_discount"] == 25       # game 2's sales: 20% and 30%
    assert rows.loc[2, "publisher_median_discount"] == 50       # game 1's sale only
    assert rows.loc[1, "publisher_sales_per_year"] == pytest.approx(2 / (20 / 365.25))
    assert pd.isna(rows.loc[3, "publisher_median_discount"])   # no other games
    assert pd.isna(rows.loc[3, "publisher_sales_per_year"])

    histories[1] = histories[1] + [(10, 999, 99, 90), (14, 999, 999, 0)]   # game 1's own history changes
    again = at(snapshot(histories, pubs), 20)
    assert again.loc[1, ["publisher_median_discount", "publisher_sales_per_year"]].equals(
        rows.loc[1, ["publisher_median_discount", "publisher_sales_per_year"]])


def test_no_sale_before_the_data_ends_is_censored_with_the_right_follow_up():
    row = at(snapshot({1: BASE}, end=90), 31)

    assert row["next_sale_observed"] == False   # noqa: E712
    assert pd.isna(row["next_sale_days"]) and pd.isna(row["next_sale_depth"])
    assert row["next_sale_followup_days"] == 59                  # day 31 to day 90, not a made-up date
    assert row["first75_observed"] == False and row["first75_followup_days"] == 59   # noqa: E712


def test_itad_steam_switch_over_rule_holds():
    history = [
        (0, 1999, 999, 50, "itad"), (4, 1999, 1999, 0, "itad"),   # before Steam polling: used
        (10, 1999, 1999, 0, "steam"),                              # first steam row
        (12, 1999, 199, 90, "itad"),                               # ITAD after that: ignored
        (14, 1999, 1499, 25, "steam"), (20, 1999, 1999, 0, "steam"),
    ]
    tables = snapshot({1: history})

    before_switch = at(tables, 8)
    assert before_switch["has_itad_history"] and before_switch["polling_days"] == 0
    assert before_switch["max_discount_pct"] == 50

    after = at(tables, 31)
    assert after["max_discount_pct"] == 50 and after["low_cents"] == 999   # the 90% ITAD row is ignored
    assert after["polling_days"] == 21 and after["n_sales"] == 2
    assert after["last_discount_pct"] == 25


@pytest.mark.parametrize("cutoff", [3, 8, 11, 13, 15, 31])
def test_cut_events_equal_events_rebuilt_from_earlier_rows_only(cutoff):
    # The dataset cuts the stored discount_events (built from the whole history) at the
    # cutoff. That must equal rebuilding them from only the rows before the cutoff.
    history = [(0, 1999, 999, 50, "itad"), (4, 1999, 1999, 0, "itad"), (6, 1999, 499, 75, "itad"),
               (10, 1999, 1999, 0, "steam"), (12, 1999, 199, 90, "itad"), (14, 1999, 1499, 25, "steam"),
               (16, 1999, 999, 50, "steam"), (20, 1999, 1999, 0, "steam")]
    cut = dataset.past_view(dataset.prepare(snapshot({1: history})), day(cutoff)).events
    earlier = snapshot({1: [r for r in history if r[0] < cutoff]})["discount_events"]
    ended = pd.to_datetime(earlier["ended_at"], utc=True)
    earlier["ended_at"] = ended.where(ended < day(cutoff))

    columns = ["started_at", "ended_at", "discount_pct", "source"]
    assert cut[columns].reset_index(drop=True).equals(earlier[columns].reset_index(drop=True))


# --- labels and other features ----------------------------------------------------

def test_time_to_75_exists_only_for_games_not_yet_at_75():
    histories = {1: [(0, 999, 999, 0), (5, 999, 199, 80), (8, 999, 999, 0), (40, 999, 99, 90)],
                 2: [(0, 999, 999, 0), (5, 999, 499, 50), (8, 999, 999, 0), (40, 999, 249, 75)]}
    rows = at(snapshot(histories), 31)

    assert rows.loc[1, ["first75_days", "first75_observed", "first75_followup_days"]].isna().all()
    assert rows.loc[2, "first75_days"] == 9 and rows.loc[2, "first75_observed"] == True   # noqa: E712


def test_new_max_label_needs_a_stuck_discount():
    stuck = [(0, 999, 999, 0), (3, 999, 499, 50), (6, 999, 999, 0), (9, 999, 499, 50), (12, 999, 999, 0),
             (45, 999, 249, 75)]
    once = [(0, 999, 999, 0), (3, 999, 499, 50), (6, 999, 999, 0), (45, 999, 249, 75)]
    rows = at(snapshot({1: stuck, 2: once}), 31)

    assert rows.loc[1, "streak_at_max_depth"] == 2 and rows.loc[1, "new_max_days"] == 14
    assert rows.loc[2, "streak_at_max_depth"] == 1 and pd.isna(rows.loc[2, "new_max_observed"])


def test_back_to_back_depth_changes_are_one_sale():
    history = [(0, 999, 999, 0), (5, 999, 749, 25), (7, 999, 499, 50), (9, 999, 999, 0), (40, 999, 499, 50)]
    row = at(snapshot({1: history}), 31)

    assert row["n_sales"] == 1 and row["days_since_sale_started"] == 26 and row["days_since_sale_ended"] == 22
    assert row["next_sale_days"] == 9 and row["next_sale_depth"] == 50


def test_gap_features():
    history = [(0, 999, 999, 0), (1, 999, 499, 50), (2, 999, 999, 0), (11, 999, 499, 50), (12, 999, 999, 0),
               (31, 999, 499, 50), (32, 999, 999, 0)]
    row = at(snapshot({1: history}), 40)

    assert row["gap_median_days"] == 15 and row["gap_iqr_days"] == 5   # gaps of 10 and 20 days


def test_seasonal_features():
    calendar = [("Steam Lunar New Year Sale 2025", "seasonal", date(2025, 1, 10), date(2025, 1, 15)),
                ("Steam Spring Sale 2025", "seasonal", date(2025, 3, 13), date(2025, 3, 20)),
                ("Steam Next Fest: February 2025", "fest", date(2025, 2, 24), date(2025, 3, 3))]
    histories = {1: [(0, 999, 999, 0), (9.8, 999, 499, 50), (14.8, 999, 999, 0)],   # 50% during the sale
                 2: [(0, 999, 999, 0)],                                            # not discounted
                 3: [(12, 999, 999, 0)]}                                           # no data at its start
    rows = at(snapshot(histories, calendar=calendar), 31)

    assert list(rows["seasonal_last_depth"].fillna(-1)) == [50, 0, -1]
    assert rows.loc[1, "next_seasonal_type"] == "spring" and not rows.loc[1, "in_seasonal_now"]
    assert rows.loc[1, "days_to_next_seasonal"] == pytest.approx(40 + 17 / 24)   # Feb 1 to Mar 13 17:00 UTC
    assert at(snapshot(histories, calendar=calendar), 11.5).loc[1, "in_seasonal_now"]
    assert pd.isna(at(snapshot(histories, calendar=calendar), 5).loc[1, "seasonal_last_depth"])   # before coverage


def test_free_games_and_games_without_earlier_rows_are_not_examples():
    rows = at(snapshot({1: BASE, 2: [(0, 0, 0, 0)], 3: [(40, 999, 999, 0)]}), 31)
    assert rows.name == 1   # a single example


def test_review_count_only_behind_the_flag():
    tables = snapshot({1: BASE})
    assert "review_count_LEAKY" not in at(tables, 31).index
    assert at(tables, 31, include_review_count=True)["review_count_LEAKY"] == 1000


def test_cutoffs_are_the_1st_and_15th_before_the_data_ends():
    got = dataset.cutoffs(date(2025, 1, 1), pd.Timestamp("2025-02-20", tz="UTC"))
    assert [c.strftime("%m-%d") for c in got] == ["01-01", "01-15", "02-01", "02-15"]


def test_sale_windows_match_the_discount_events_job():
    assert (dataset.SALE_START_UTC, dataset.SALE_END_UTC) == (discount_events.SALE_START_UTC,
                                                              discount_events.SALE_END_UTC)


def test_polling_extends_follow_up_only_for_games_with_a_confirmed_price():
    histories = {1: BASE,                                                          # steam rows, check ok
                 2: [(0, 1999, 1999, 0, "itad"), (5, 1999, 999, 50, "itad"), (12, 1999, 1999, 0, "itad")],
                 3: BASE}                                                          # latest check failed
    tables = snapshot(histories, errors={3: "not available in the US store"}, end=90)

    # Game 2 may have been delisted (no price gives no row and no error): known only to day 12.
    assert list(at(tables, 10)["next_sale_followup_days"]) == [80, 2, 2]
    assert at(tables, 20).name == 1   # games 2 and 3: no data after day 12, so no example
