# Data health report

Generated 2026-12-07 19:06 UTC from the postgresql database by `python -m collector.jobs.health_report`.

## Games tracked by tier

| Tier | Apps | Of which type "game" |
| --- | --- | --- |
| hot | 142 | 142 |
| normal | 204,429 | 204,429 |
| **total** | **204,571** | **204,571** |

## Hot games checked in the last 12 hours

**102 of 142 hot games (71.8%)** were checked since 2026-12-07 07:06 UTC. Hot games are due every 6 h, so this should be close to 100%; lower means the Prices workflow is running late or skipped.

## Price changes in the last 7 days

| Source | Rows |
| --- | --- |
| itad | 346 |
| steam | 20,274 |

Counted by `observed_at`. ITAD rows carry ITAD's own (usually older) dates, so this mostly reflects Steam polling.

## Failed checks

**255 apps (0.1%)** failed their latest check.

| Error (first 80 characters) | Apps |
| --- | --- |
| `not available in the US store (success=false)` | 255 |

## Longest gaps between checks

- Never checked: **184** apps
- More than a day overdue (`next_check_at` over 24 h ago): **0** apps

The 10 apps checked longest ago:

| App ID | Title | Tier | Last checked (UTC) | Gap | Next due (UTC) |
| --- | --- | --- | --- | --- | --- |
| 5041880 | Liminal Space Holiday | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041900 | My Gym Crush: Private Workout | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041930 | Shalvatian - The Witches of Renewal | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041940 | Seemed Logical | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041950 | Beyond The Mist: Beginnings | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041960 | Desert Survivors | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041970 | StarL 9 Ashes Of The Past | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5041990 | Project September | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5042020 | War Wolves | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |
| 5042030 | 北湾协议 | normal | 2026-12-05 08:10 | 2 d 10 h | 2026-12-07 08:10 |

## Games with no price history

**82,216 of 204,571 games (40.2%)** have no `price_changes` rows from either source. Free games and games not sold in the US store stay at zero.
