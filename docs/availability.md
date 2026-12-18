# Availability

## Definition

**Available = current data could be downloaded.** Delayed data and incomplete model runs count as *not* available.

This is stricter than reachability monitoring (e.g. ginko.ch/ogd_monitor), which therefore reports higher values.

| Field | Page column | Meaning |
|:--|:--|:--|
| `available_pct` | Up to date (%) | Share of time up to date and downloadable |
| `available_incl_delayed_pct` | Up to date or delayed (%) | Same, counting delayed time as available |
| `downtime_min` | Time down | Minutes down |
| `delayed_min` | Time delayed | Minutes delayed |
| `unknown_h` | – | Hours without a check |
| `incidents` | – | Incidents involving the dataset |
| `minutes` | – | Exact minutes `ok`, `warn`, `bad`, `pause`, `unknown` (for adding up periods) |

«Up to date or delayed» and «Time delayed» are hidden on phones.

## Calculation rules

- Each check stands for the time until the next check, **at most 60 minutes**. Longer gaps count as unknown, not as available.
- Percentages have two decimals and are **rounded down** – 100 % means no downtime at all.
- Winter breaks and suspensions are left out.
- **Resolution is 15 minutes**: an outage shorter than that between two checks is not seen.
- An incident's duration covers delayed *and* down time, so it is longer than `downtime_min`. One incident can span several datasets.

## Periods

| Period | Where | Source |
|:--|:--|:--|
| Last 30 days | `availability` in `data/status.json`, `availability_30d` in the API | History |
| Calendar year to date | `availability_year`, column «2027 to date (%)» | Closed months from the archive, current month from the history |

- While the history covers less than 30 days (e.g. after a reset), the page says «since 13 December 2026» instead of «last 30 days».
- Year values: months missing from both archive and history are listed in `months_missing`. `approximate: true` marks values based on archives written before exact minutes were recorded (2026). Incidents are counted per month. A month recomputed with «rearchive» counts as corrected.

## Provisional figures

Until the day set in `availability_provisional_until` (`config.json`, Europe/Zurich), the page marks the availability figures as provisional: a note above the table and «provisional» in each dataset's info line.

Currently set to **18 January 2027**, because

- the history has no checks from 1 December 2026, 00:54 to 13 December 2026, 20:13 (branch `monitor-data` lost; November was restored from the archive, December could not be). The incident of 11 December 2026 (radar, up to 5 h 20 min late) is therefore missing;
- since 18 December 2026, 21:23 the radar products are measured per product (TZC and MZC new, hail by BZC latency instead of the age of the newest file), so older radar checks follow other rules.

From 18 January 2027 on, the last 30 days consist entirely of complete checks with the current rules. The note then disappears by itself; the entry can be removed afterwards.

## Scope

Only datasets with `show_availability: true` appear in the table: ground stations (`smn*`), radar, numerical weather prediction incl. local forecasts and KENDA.

## Targets

Not set yet. They will be defined in Q1 2027 based on the availability measured until then. A dataset with `availability_target_pct` in `config.json` then gets `target_pct`, `meets_target` and a target column.

## Outlook

For products with a fixed cadence (radar images, forecast runs), punctuality per delivery would be more precise; see `backfill` in [api.md](api.md#incidentsjson).
