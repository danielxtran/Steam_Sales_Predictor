# Steam Sales Predictor

A Steam price tracker that records US prices for Steam games and will use that
history to predict sales: when the next sale starts, how deep the discount will be,
when a stuck discount deepens, and how long until a game hits 75% off.

Current status: **Phase 1 — sale predictions.** The Phase 0 collector keeps running on
GitHub Actions: it pulls game details and prices from the Steam store, popular-game
lists from SteamSpy, and historical prices from [IsThereAnyDeal](https://isthereanydeal.com/).
Analysis and models work on Parquet snapshots of the database. A website, API, and alerts
come later.

## Setup

Requires Python 3.12.

```bash
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate

pip install -e ".[dev,ml,notebooks]"
cp .env.example .env
```

Then fill in `.env`:

- `ITAD_API_KEY` — needed for price history. Get one at <https://isthereanydeal.com/dev/app/>.
- `STEAM_API_KEY` — needed by the catalog job to fetch the full game list. Get one at <https://steamcommunity.com/dev/apikey>.
- `DATABASE_URL` — **required**; nothing runs without it. Use the Neon URL from the
  Neon dashboard (`postgresql://...?sslmode=require`, used with the pure-Python pg8000
  driver over SSL), or a local SQLite file such as `sqlite:///data/v2.db` (relative paths
  resolve from the project root). To use a different database for one PowerShell window
  only: `$env:DATABASE_URL = "sqlite:///data/v2.db"`.

Create the tables:

```bash
alembic upgrade head
```

### Moving data from the old database

Databases made before the Alembic schema can't be upgraded in place. Copy one into a
new database instead (the old file is only read):

```bash
# with DATABASE_URL=sqlite:///data/v2.db in .env
alembic upgrade head
python scripts/migrate_sqlite.py data/old_copy.db
```

## Running the collector

Collection is split into jobs. Each ends by logging a one-line summary
(`checked=... changed=... failed=... in ...s`).

```bash
python -m collector.jobs.catalog            # add new games, mark hot games (daily)
python -m collector.jobs.prices --limit 50  # re-check due games, save price changes
python -m collector.jobs.itad --limit 100   # backfill Steam-store history from ITAD (once per game)
python -m collector.jobs.reviews --pages 2  # fill in review counts from SteamSpy (daily)
python -m collector.jobs.discount_events    # rebuild sale events from price_changes (nightly)
python -m collector.jobs.health_report      # write docs/health/latest.md (weekly)
python -m collector.cli prices --limit 50   # same jobs through one entry point
```

The prices job checks due games hot tier first. Prices are fetched in batches of 100
per call, and full details are fetched only for new games or games whose details are
over 30 days old (`--details-limit` per run). Requests are spaced to stay under
Steam's limit of about 200 per 5 minutes, and the job backs off on HTTP 429. Hot games
are re-checked every 6 hours, normal games every 2 days. See `docs/data.md`.

### Scheduled runs (GitHub Actions)

`.github/workflows/catalog.yml` runs daily (and then re-seeds the sale calendar with
`scripts/seed_sale_calendar.py`), `.github/workflows/prices.yml` every
hour, `.github/workflows/itad.yml` daily (up to 1,000 ITAD lookups in 40 minutes,
for hot games and games with 500+ reviews, most popular first), and
`.github/workflows/reviews.yml` daily (SteamSpy review counts for the ~2,400
most-owned games), and `.github/workflows/discount_events.yml` nightly (rebuilds
`discount_events`). `.github/workflows/health_report.yml` runs weekly and opens a pull
request with an updated `docs/health/latest.md` (it needs "Allow GitHub Actions to create
and approve pull requests" under Settings > Actions > General). GitHub often starts
scheduled runs late or skips some. All of them
run `alembic upgrade head` first and need these repository secrets
(Settings > Secrets and variables > Actions): `DATABASE_URL` (the Neon Postgres URL),
`STEAM_API_KEY`, and `ITAD_API_KEY`. To run one now: Actions tab > pick the workflow >
**Run workflow**.

## Snapshots for analysis

Analysis reads local Parquet files instead of querying Neon, so it costs no Neon compute:

```bash
python scripts/export_snapshot.py     # data/snapshots/<today>/{games,price_changes,...}.parquet
```

It saves `games`, `price_changes`, `discount_events`, `sale_calendar`, and `poll_state`,
reading in chunks of 50,000 rows, and prints the row counts. `notebooks/data_exploration.ipynb`
loads the newest snapshot (set `SNAPSHOT_DIR` to pick another folder).

## Training dataset

```bash
python -m ml.dataset     # newest snapshot -> data/datasets/<date>/examples.parquet
```

One row per game per cutoff (the 1st and 15th of each month since 2019), with features
from before the cutoff and labels (next sale, its depth, a new deepest discount, first
75% off) from after it. See `docs/ml/dataset.md` for every column and the known leaks.
`python scripts/replay_snapshot.py data/snapshots/<date>` re-runs the sale calendar seed
and the `discount_events` job on a snapshot locally, to preview a change before Neon.

## Running tests and lint

```bash
pytest
ruff check .
```

Tests use saved API responses in `tests/fixtures/` and never call real APIs.
CI runs both on every pull request and on pushes to `main`.

## Layout

```
collector/
  cli.py          command-line entry point
  settings.py     reads .env and DATABASE_URL, creates the database engine
  db/models.py    database tables (see docs/data.md)
  jobs/           catalog, prices, itad, reviews, discount_events, and health_report jobs
  sources/        Steam, SteamSpy, and IsThereAnyDeal API clients
migrations/       Alembic migrations
ml/               Phase 1: training dataset (dataset.py)
scripts/          snapshot export and replay, sale calendar seed, old database migration, appdetails experiment
tests/            pytest tests and fixtures
notebooks/        exploratory analysis
docs/data.md      tables, columns, and data sources
docs/ml/          training dataset: features, labels, known leaks
docs/decisions.md design decision log
```
