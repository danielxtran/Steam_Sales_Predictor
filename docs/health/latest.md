# Data health report

Generated 2026-12-15 10:58 UTC from the postgresql database by `python -m collector.jobs.health_report`.

## Games tracked by tier

| Tier | Apps |
| --- | --- |
| hot | 174 |
| normal | 207,272 |
| **total** | **207,446** |

## Hot games checked in the last 12 hours

**174 of 174 hot games (100.0%)** were checked since 2026-12-14 22:58 UTC. Hot games are due every 6 h, so this should be close to 100%; lower means the Prices workflow is running late or skipped.

## Price changes in the last 7 days

| Source | Rows |
| --- | --- |
| itad | 285 |
| steam | 5,996 |

Counted by `observed_at`. ITAD rows carry ITAD's own (usually older) dates, so this mostly reflects Steam polling.

## Failed checks

**253 apps (0.1%)** failed their latest check.

| Error (first 80 characters) | Apps |
| --- | --- |
| `not available in the US store (success=false)` | 253 |

## Longest gaps between checks

- Never checked: **2,869** apps
- More than a day overdue (`next_check_at` over 24 h ago): **173,438** apps

The 10 apps checked longest ago:

| App ID | Title | Tier | Last checked (UTC) | Gap | Next due (UTC) |
| --- | --- | --- | --- | --- | --- |
| 2627030 | Love Alone Death | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627040 | Uncontained | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627070 | Ukemeowy | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627150 | My Next Life as a Bird | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627200 | Potter About | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627210 | Corked | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627240 | Escape from Death | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627260 | NINJA GAIDEN 4 | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627270 | The Method of Hiding a Body | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |
| 2627280 | Harem of Gods | normal | 2026-12-06 08:02 | 9 d 2 h | 2026-12-08 08:02 |

## Games with no price history

**84,399 of 207,446 games (40.7%)** have no `price_changes` rows from either source. Free games and games not sold in the US store stay at zero.
