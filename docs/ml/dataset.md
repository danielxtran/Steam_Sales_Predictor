# Training dataset (`ml/dataset.py`)

Every Phase 1 model trains and is tested on one table, built from a Parquet snapshot:

```bash
python scripts/export_snapshot.py                     # data/snapshots/<date>/
python -m ml.dataset                                  # data/datasets/<date>/examples.parquet
python -m ml.dataset --snapshot data/snapshots/2026-12-07 --include-review-count
```

To see the effect of an unmerged change to the sale calendar or the `discount_events`
job first, replay them on a snapshot (locally, never on Neon) and build from the result:

```bash
python scripts/replay_snapshot.py data/snapshots/2026-12-07    # -> data/snapshots/2026-12-07-replay/
python -m ml.dataset --snapshot data/snapshots/2026-12-07-replay
```

## One example = one game at one cutoff

A **cutoff** is 00:00 UTC on the 1st or 15th of a month, from 2019-01-01 up to the end of
the data. For each cutoff, a game becomes an example if:

- it has at least one price row before the cutoff (it was being tracked),
- it was not free at the cutoff (its full price or current price was above 0), and
- its `games.type` is `game` (not DLC, software, ...), and
- its price is known for some time after the cutoff (see "Censoring" below).

The `group` column says which data-quality group the game belongs to: `hot`, `itad
history` or `polling only` (Modeling rule c). Report every score per group.

## Why the leak-free rule matters

A model is only useful if it works on the day we use it, when the future is unknown. If a
feature quietly includes anything from after the cutoff (a sale that already happened, a
review count from years later), the model looks brilliant in tests and fails in real
life. So:

- **features use only data from before the cutoff**, and
- **labels use only data from the cutoff on**.

In the code, every feature is computed from a "past view" of the snapshot
(`past_view()`): price rows observed before the cutoff, and discount events started before
it. If an event ended at or after the cutoff, its end is blanked, because on the cutoff
day that sale was still running. Labels only look at events that start at or after the
cutoff. Tests prove that a sale one day after a cutoff changes no feature.

Backtests must also split by time: train on earlier cutoffs, test on later ones, never a
random split (the same game appears at many cutoffs).

## Features

All "days" are fractional days (hours / 24). Money is integer cents. NaN means unknown.

### Price (from price rows before the cutoff)

| Column | Meaning |
| --- | --- |
| `base_cents` | Full (non-sale) price at the cutoff: the latest row that reports one. |
| `final_cents` | Price actually charged at the cutoff. |
| `discount_pct` | Discount at the cutoff (0 = not on sale). |
| `max_discount_pct` | Deepest discount ever seen before the cutoff. |
| `low_cents` | Lowest price ever seen before the cutoff. |

### Sale history (from discount events before the cutoff)

A **sale** is a run of back-to-back discount events: when the depth changes mid-sale,
`discount_events` starts a new event at the moment the old one ends, and that still
counts as the same sale. "Started" is the start of a sale's first event, its depth the
first event's depth.

| Column | Meaning |
| --- | --- |
| `n_sales` | Number of sales that started before the cutoff. |
| `days_since_sale_ended` | Days since the last sale that had ended by the cutoff ended. |
| `days_since_sale_started` | Days since the latest sale started (it may still be running). |
| `gap_median_days` | Median days between consecutive sale starts (needs 2+ sales). |
| `gap_iqr_days` | Spread of those gaps: 75th minus 25th percentile (needs 3+ sales). |
| `last_discount_pct` | Depth of the latest discount event. |
| `seasonal_last_depth` | Deepest discount during the latest Steam seasonal sale that started before the cutoff (only its part before the cutoff); 0 = the game was not discounted in it; NaN = no price data from that sale's start, or no seasonal sale in the calendar yet. |
| `streak_at_max_depth` | How many of the latest discount events in a row were at the deepest discount so far (0 if the latest one wasn't). A long streak means the discount is "stuck". |

### Calendar (from `sale_calendar`)

| Column | Meaning |
| --- | --- |
| `days_to_next_seasonal` | Days until the next seasonal sale starts (17:00 UTC on its first day). |
| `next_seasonal_type` | `lunar_new_year`, `spring`, `summer`, `autumn` or `winter`. |
| `in_seasonal_now` | Whether the cutoff falls inside a seasonal sale. |

Seasonal sales are Valve's four major sales: Lunar New Year, Summer, Autumn and Winter
until 2022, then Spring, Summer, Autumn and Winter. The calendar starts with the Lunar New
Year Sale on 2019-02-04; before that `seasonal_last_depth` is unknown (NaN).

### Game

| Column | Meaning |
| --- | --- |
| `age_days` | Days since the game's release date (negative for pre-orders; NaN without details). |
| `publisher_median_discount` | Median starting depth of the sales of the publisher's **other** games before the cutoff (this game excluded). |
| `publisher_sales_per_year` | Sales per year of tracking across the publisher's other games before the cutoff. |

Both publisher features use the publisher name exactly as Steam gives it, and only
games that are examples at the same cutoff. NaN when the publisher is unknown or has no
other tracked games.

### Data quality

| Column | Meaning |
| --- | --- |
| `tier` | `hot` or `normal`. **Today's** tier, see known leaks. |
| `has_itad_history` | Whether any of the game's price rows before the cutoff came from ITAD. |
| `polling_days` | Days since the game's first Steam row before the cutoff (0 if none). Steam polling started in November 2026, so this is 0 for all earlier cutoffs. |

### Leaky, off by default

| Column | Meaning |
| --- | --- |
| `review_count_LEAKY` | `games.total_reviews`. Only added with `--include-review-count` / `include_review_count=True`. |

## Labels

Each label has three columns: `<label>_days` (days from the cutoff until it happened; NaN
if it didn't happen while we watched), `<label>_observed` (true = happened, false =
censored) and `<label>_followup_days` (days until it happened, or until the data ends if
it didn't: the "duration" survival models need). For labels that don't apply to an
example, all three are empty.

| Label | Applies to | Meaning |
| --- | --- | --- |
| `next_sale` | every example | Days until the next new sale starts (not a depth change of a sale already running). |
| `next_sale_depth` | when `next_sale_observed` | Starting depth of that sale. Shares `next_sale_observed` and `next_sale_followup_days`. |
| `new_max` | `streak_at_max_depth >= 2` (the last 2+ discounts were all at the deepest so far) | Days until a discount deeper than any before the cutoff. |
| `first75` | `max_discount_pct < 75` (never 75% off before the cutoff) | Days until the first discount of 75% or more. |

### Censoring

A label is censored (`observed = false`) when the event hasn't happened by the time our
data for that game ends. That's a real fact ("no sale for at least N days"), so these
examples are kept, and survival methods (e.g. `lifelines`) use them. Dropping them would
make games look like they go on sale sooner than they really do.

A game's data ends at its last price row. A successful Steam check extends it to
`poll_state.last_checked_at`, but only for games with at least one Steam row whose latest
check succeeded. The Prices job stores no row and no error when a game has no price at
all (for example after it was delisted), so for other games the last check doesn't prove
the price was still there.

## Known leaks

These either break the rule or bend it. Know them before trusting a score:

1. **`review_count_LEAKY`**: today's review count, years after older cutoffs. It tells
   the model which games became popular. Off by default.
2. **`tier`**: today's tier. "Hot" means popular now (SteamSpy top lists, Steam featured),
   which an older cutoff couldn't know. Use it to split scores; think twice before using
   it as a model input. The `group` column has the same issue and is metadata only.
3. **Which games exist at older cutoffs.** ITAD history was backfilled only for games
   that are hot or have 500+ reviews *today*, so every example before November 2026 is a
   game that turned out popular. Models learn "how successful games are discounted".
   Fixing this needs ITAD history for a sample of all games.
4. **Current game details**: `publisher`, `release_date`, `type` and `title` are today's
   values (a publisher can change after an acquisition).
5. **Sale calendar dates**: `days_to_next_seasonal` uses the real start date of the next
   seasonal sale. Valve now announces dates months ahead, but before 2022 exact dates were
   sometimes public only weeks ahead.
6. **Publisher features inherit leak 3**: the publisher's "other games" are the ones that
   were backfilled, so they are popular-today games too.

Not leaks, but checked: `discount_events` is built nightly from a game's whole history,
yet cutting it at a cutoff gives exactly the events rebuilt from earlier rows only
(tested, including the ITAD/Steam switch-over); `games.is_free` is not used (it is today's
value), freeness is read from the price at the cutoff instead.
