# Data health report

Generated 2026-12-21 21:50 UTC from the postgresql database by `python -m collector.jobs.health_report`.

## Games tracked by tier

| Tier | Apps |
| --- | --- |
| hot | 139 |
| normal | 210,078 |
| **total** | **210,217** |

## Hot games checked in the last 12 hours

**139 of 139 hot games (100.0%)** were checked since 2026-12-21 09:50 UTC. Hot games are due every 6 h, so this should be close to 100%; lower means the Prices workflow is running late or skipped.

## Price changes in the last 7 days

| Source | Rows |
| --- | --- |
| itad | 412 |
| steam | 43,420 |

Counted by `observed_at`. ITAD rows carry ITAD's own (usually older) dates, so this mostly reflects Steam polling.

## Failed checks

**266 apps (0.1%)** failed their latest check.

| Error (first 80 characters) | Apps |
| --- | --- |
| `not available in the US store (success=false)` | 266 |

## Longest gaps between checks

- Never checked: **3,371** apps
- More than a day overdue (`next_check_at` over 24 h ago): **120,599** apps

The 10 apps checked longest ago:

| App ID | Title | Tier | Last checked (UTC) | Gap | Next due (UTC) |
| --- | --- | --- | --- | --- | --- |
| 1634340 | Open Bar | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634360 | EMUUROM | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634380 | COCKEYED HELICOPTERS | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634390 | Ages of Cataria | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634410 | Animal Rivals: Up In The Air | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634430 | Equilibrium | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634450 | B-17 Flying Fortress: World War II Bombers in Action | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634540 | Children's Jigsaw Puzzles - Beautifully Illustrated | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634600 | Let's Turn Pick-Up Beach to a Nudist Fucking Beach! | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |
| 1634740 | Nanoscape VR | normal | 2026-12-11 18:33 | 10 d 3 h | 2026-12-13 18:33 |

## Games with no price history

**85,492 of 210,217 games (40.7%)** have no `price_changes` rows from either source. Free games and games not sold in the US store stay at zero.
