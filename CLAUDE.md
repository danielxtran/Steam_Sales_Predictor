# CLAUDE.md

Guidance for Claude (and any other contributor) working in this repository.

## What this project is

A Steam price tracker, similar in spirit to SteamDB, that will add machine-learning
predictions about sales:

- when a game's next sale will start,
- how deep the next discount will be,
- when a discount that has been stuck at one level will deepen,
- how long until the game reaches 75% off.

Later phases add a Next.js website, a FastAPI API, Steam sign-in, wishlist sync,
and email alerts.

**Current phase: Phase 1 — sale predictions.** Phase 0 (data collection) is done and
its scheduled jobs keep running. Build models from Parquet snapshots
(`scripts/export_snapshot.py`), not by querying Neon. Do not start API or website work
unless a task explicitly asks for it.

## Fixed decisions

These are settled. Do not change them without being asked; record any change in
`docs/decisions.md`.

- **Python 3.12.**
- **SQLAlchemy** for all database access.
- **US prices only** — always request Steam data with `cc=us` (ITAD with `country=US`).
- **Free tiers only** — no paid services, APIs, or hosting.
- **GitHub Actions** runs scheduled jobs (collection, backfills).
- **Database:** Neon Postgres in production, SQLite locally. The choice is made by a
  single `DATABASE_URL` setting; code must work with both.
- **Price history backfill** comes from the IsThereAnyDeal (ITAD) API.
- **Do not scrape SteamDB.**

## Data rules

- **Money is stored as integer cents** (e.g. `1999`, never `19.99`).
- **Store a price row only when the price changes.** Track a separate
  last-checked time per game so we know a price was confirmed unchanged.
- **From ITAD, keep only Steam-store history.** Discard other shops.

## Modeling rules

- **No leakage across time.** Every training example has a cutoff date: features use
  only data from before it, labels only data after it. Backtests split by time (train
  on earlier cutoffs, test on later ones), never randomly.
- **Keep censored outcomes.** A game whose next sale (or 75% discount) hasn't happened
  yet by the end of the data is still an example: handle it with survival methods
  (e.g. `lifelines`), never drop it.
- **Report every score separately for three groups:** hot games, games with ITAD
  history, and polling-only games (Steam rows only). Their data quality differs a lot.
- **Predict windows, not exact dates** (within 7 / 30 / 90 days, or by week). Timing of
  normal-tier games is only accurate to about 2 days, their check interval.
- **Every prediction stores a probability or a range**, never a bare point.
- **Respect the source rules.** Use ITAD rows only before a game's first Steam row (as
  `discount_events` does). Treat `during_seasonal_sale` as unknown before February 2019
  (the calendar's first seasonal sale, Lunar New Year 2019); it is NULL there, so don't
  read NULL as "no".
- **Use the shared dataset.** Models train and test on `ml/dataset.py`'s examples
  (`docs/ml/dataset.md`), and its "known leaks" list applies to every score.

## Working rules

- One branch and one focused change per task. Small, clearly named commits.
- Never read, print, or commit `.env` or any API key. Use `.env.example` to learn
  which settings exist.
- Never commit anything in `data/` or any `.db` file.
- Never modify or delete `data/steam_prices.db`. If you need real data, work on a
  copy outside the repo (or a gitignored path) and point `DATABASE_URL` at the copy.
- Tests must never call real APIs. Use saved sample responses in `tests/fixtures/`.
- Before finishing a task, run the linter and the tests and fix what fails:
  ```bash
  ruff check .
  pytest
  ```
  Install them with `pip install -e ".[dev,ml]"` (use a `.venv`). CI runs both.
- Add one line to `CHANGELOG.md` for each change.
- Add a dated line to `docs/decisions.md` for any design decision.
- When done, summarize what changed and why in plain language for a learner, and
  list how the user can check it themselves.

## Current files

| Path | What it does |
| --- | --- |
| `collector/cli.py` | Single entry point that runs a job: `python -m collector.cli catalog|prices|itad [job options]`. |
| `collector/jobs/catalog.py` | Daily job: adds new games from IStoreService/GetAppList to `games` and `poll_state`; marks games in SteamSpy top lists or Steam featured categories as hot. |
| `collector/jobs/prices.py` | Hourly job: checks due games (hot first) in batches of 100, writes `price_changes` only on change, reschedules (hot 6 h, normal 2 days), fetches full details for new/stale games. |
| `collector/jobs/reviews.py` | Daily job: fills `games.total_reviews` from SteamSpy's all-games list (3 pages, about 2,400 games; later pages fail on SteamSpy's side) for games without Steam details. |
| `collector/jobs/itad.py` | Daily job: looks each hot game or game with 500+ reviews up on ITAD once (`poll_state.itad_checked_at`), hot and most-reviewed first, and stores its Steam-store history. |
| `collector/jobs/discount_events.py` | Nightly job: rebuilds `discount_events` from `price_changes` (a sale starts when the discount goes above 0, ends at 0 or a base-price change; a depth change starts a new event; steam rows win over itad from a game's first steam row; `during_seasonal_sale` from `sale_calendar`). Deletes and rebuilds per batch of games, so re-runs give the same result. |
| `collector/jobs/health_report.py` | Weekly job: writes `docs/health/latest.md` (games by tier, hot games checked in 12 h, price changes per source in 7 days, failed checks, longest gaps since last check, games with no history). Names the database type, never its URL. |
| `collector/jobs/common.py` | Shared helpers: schema check, run summary line, applying details, change detection. |
| `collector/settings.py` | Loads `.env`, exposes `STEAM_API_KEY` / `ITAD_API_KEY`, reads `DATABASE_URL` (required: stops with instructions if missing; `postgresql://` and `postgres://` URLs use the pure-Python pg8000 driver with checked SSL; relative SQLite paths resolve from the project root), builds the SQLAlchemy `engine` and `Session`. |
| `collector/db/models.py` | SQLAlchemy tables: `games`, `genres`, `game_genres`, `price_changes`, `poll_state`, `itad_games`, `sale_calendar`, `discount_events`; `UTCDateTime` type. Documented in `docs/data.md`. |
| `alembic.ini`, `migrations/` | Alembic config and migrations. `env.py` reads `DATABASE_URL` from settings and refuses to run on an old-schema database. Create tables with `alembic upgrade head`. |
| `scripts/migrate_sqlite.py` | One-off copy of an old-schema SQLite file (opened read-only) into the database at `DATABASE_URL`. |
| `scripts/seed_sale_calendar.py` | Fills `sale_calendar` with Steam's seasonal sales (Lunar New Year until 2022, Spring from 2023) and Next Fests (dates and sources listed in the script; Valve posts, press coverage before Autumn 2022); safe to re-run, run after each catalog job. |
| `scripts/export_snapshot.py` | Saves `games`, `price_changes`, `discount_events`, `sale_calendar`, `poll_state` from `DATABASE_URL` as Parquet in `data/snapshots/<date>/` (read in chunks, read-only). Phase 1 analysis reads these files. |
| `scripts/replay_snapshot.py` | Re-runs the sale calendar seed and the `discount_events` job on a snapshot in a temporary SQLite file (never `DATABASE_URL`), saves `<snapshot>-replay/`, and counts events whose `during_seasonal_sale` changed. |
| `ml/dataset.py` | Builds the leak-free Phase 1 training set from a snapshot: one row per (game, cutoff on the 1st/15th since 2019), features from before the cutoff, censored labels from after it; writes `data/datasets/<snapshot>/examples.parquet`. Documented in `docs/ml/dataset.md`. |
| `scripts/appdetails_batch_experiment.py` | Calls Steam to test how many app IDs `appdetails` accepts per call (result: up to 200 with `filters=price_overview`). |
| `collector/sources/steam.py` | Steam Store / Web API client: `get_app_list()`, `get_featured_app_ids()`, batched `get_prices()`, `get_app_details()`; a rate limiter (1 request / 1.5 s) and 429 back-off; `parse_game()`, `parse_price()`, `parse_release_date()`. Never logs query strings (API key). |
| `collector/sources/itad.py` | ITAD API client: `lookup_game()` (Steam app ID → ITAD game) and `get_price_history()` (prices in cents). |
| `collector/sources/steamspy.py` | SteamSpy client: `get_top_list_app_ids()` from the three top-100 lists; `get_review_counts(page)` from the all-games list. |
| `tests/` | pytest tests. `conftest.py` blocks HTTP and uses an in-memory DB; `fixtures/` holds saved API responses. |
| `notebooks/data_exploration.ipynb` | Exploratory analysis and draft ML features from the latest Parquet snapshot (needs no database). |
| `pyproject.toml` | Package metadata, pinned runtime dependencies, `notebooks`, `ml` and `dev` extras, ruff and pytest config. |
| `.github/workflows/health_report.yml` | Weekly: writes the health report and opens or updates one pull request from the `health-report` branch (never pushes to `main`). |
| `.github/workflows/ci.yml` | Runs ruff and pytest on pull requests and pushes to `main`. |
| `.github/workflows/catalog.yml`, `prices.yml`, `itad.yml`, `reviews.yml`, `discount_events.yml` | Scheduled jobs (daily / hourly / daily / daily / nightly, plus manual runs; GitHub often starts them late or skips some). Run `alembic upgrade head` first; read secrets `DATABASE_URL`, `STEAM_API_KEY`, `ITAD_API_KEY`. |
| `.env.example` | Template listing the settings `.env` should define. |
| `data/` | Gitignored. `snapshots/<date>/` holds Parquet exports of Neon. `steam_prices.db` is the old-schema original: never touch it. `v2.db` is a local copy made in Phase 0; Neon is the up-to-date database. |
| `CHANGELOG.md` | One line per change. |
| `docs/decisions.md` | Dated log of design decisions. |
| `docs/health/latest.md` | Latest data health report, updated by the weekly health report pull request. |
| `docs/data.md` | Every table and column, and where its data comes from. |
| `docs/ml/dataset.md` | Every feature and label of the training dataset, the leak-free rule, and its known leaks. |

## Known gaps between current code and the rules above

The existing code predates some fixed decisions. Fix these only in tasks that ask
for them, one at a time:

- CI tests run on SQLite only; the Postgres path (pg8000, Neon) is exercised by the
  scheduled jobs, not by tests.
- `sale_calendar` has no Next Fest June 2022, and the 2019 to Summer 2022 seasonal sales
  except Lunar New Year 2020 come from press coverage, not Valve.
- The Prices job writes no row and no error when Steam returns no price (e.g. a delisted
  game), so "not sold any more" can't be told apart from "price unchanged". The dataset
  works around it (see `docs/ml/dataset.md`, Censoring).
- The first catalog run adds every Steam game (200k+) with only a name; at
  `--details-limit 150` per prices run (about 3 runs a day in practice) their full details
  take more than a year to fill in. Their prices are still checked meanwhile, and the most
  popular games get details first via SteamSpy review counts.
- Price history depth is uneven: games with ITAD history go back years, polling-only
  games (most of the catalog) have history only since Phase 0 polling began (Nov 2026).
- `games.total_reviews` is filled only for SteamSpy's ~2,400 most-owned games and games
  with Steam details, so it is missing for most games.
- ITAD rows migrated from the old DB have no `initial_cents` and timestamps that may
  be off by ITAD's UTC offset (see `docs/data.md`).
- `Optional[...]` type hints could be modernized to `X | None`.
