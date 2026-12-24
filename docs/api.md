# JSON endpoints and data files

All endpoints are updated with every scheduled check (every 15 minutes). The live status on the page can be newer. If a check fails, the page is deployed with the endpoints of the last successful check; `checked` shows their age.

## status.json

**https://meteoswiss.github.io/opendata-status/api/v1/status.json**

| Field | Content |
|:--|:--|
| `api_version` | `1` – fields are only ever added within a version |
| `checked` | Time of the check (UTC) |
| `status` | Overall: `ok`, `warn` (≥ 1 delayed) or `bad` (≥ 1 down) |
| `component_status` | The same in the common status-page vocabulary, see [Status vocabulary](#status-vocabulary) |
| `summary` | Datasets up to date (`monitored`, `realtime`) and share of checks in the last 30 days in which all were up to date |
| `groups[]` | Per group A–E: `status`, `component_status`, `total`, `ok` |
| `items[]` | One entry per dataset, see below |
| `services[]` | One entry per service, see below |
| `links` | Page, history files, STAC API |

### `items[]`

| Field | Content |
|:--|:--|
| `key`, `name`, `group`, `collection`, `documentation` | Identification; `name` in de/fr/it/en |
| `metric`, `interval` | See [measurement.md](measurement.md) |
| `status` | `ok`, `warn`, `bad`, `pause`, `static`, `unknown` (error of the monitor) |
| `component_status` | See [Status vocabulary](#status-vocabulary) |
| `value_min`, `target_min`, `limit_min` | Age or latency in minutes, with target and limit |
| `reference_time` | Latency: time the newest data refer to |
| `published` | When the newest data became available on the STAC API |
| `model_run` | Forecast models: reference time of the run |
| `access` | Download test: `ok`, `host`, `http_status` |
| `ok_share_24h_pct`, `ok_share_30d_pct` | Share of checks with status `ok` |
| `availability_30d` | See [availability.md](availability.md) |
| `stations` | Pollen only |

```bash
curl -s https://meteoswiss.github.io/opendata-status/api/v1/status.json \
  | jq '.items[] | select(.status == "warn" or .status == "bad") | .key'
```

### `services[]`

Also in `data/services.json` (`{checked, services}`).

| Field | Content |
|:--|:--|
| `key`, `name`, `kind`, `hosts` | `svc-catalog` (kind `catalog`), `svc-cscs-s3` (kind `s3`) |
| `status` | `ok`, `bad`, `unknown` (monitor offline) |
| `component_status` | See [Status vocabulary](#status-vocabulary) |
| `response_ms` | Slowest probe of the check |
| `downloads` | Download tests of the check on the service's hosts, e.g. `3/3 downloads ok` |
| `detail` | What failed |
| `availability`, `availability_year` | Service availability over 30 days and the calendar year, see [availability.md](availability.md#service-availability) |

## incidents.json

**https://meteoswiss.github.io/opendata-status/api/v1/incidents.json** – incidents of the last 30 days, newest first.

| Field | Content |
|:--|:--|
| `start`, `end`, `duration_min` | First failed check and first good check; `end` is `null` while `ongoing` |
| `data_from`, `data_until`, `data_duration_min` | Period shown on the page: when the first missing data were due (reference time or last update + target) and when current data were there again. Also per dataset. Absent where unknown; then `start` and `end` count. Where the first delivery after a gap is unknown, `data_until` is the newest delivery seen at the first good check (an upper bound). For checks before 21 Dec 2026, the reference time is inferred from the latency |
| `manual` | `true` for an incident entered by hand (`incident-notes.json`, `manual`): no checks, times from the data |
| `severity` | `warn` or `bad`; also per dataset. The page names a dataset's severity where it is milder than the incident's |
| `component_status` | `degradedPerformance` (delayed), `partialOutage` (down), `majorOutage` (down, layer `catalog`) |
| `layer` | Likely layer: `dataset`, `delivery`, `storage` (with `hosts`), `catalog` – derived from what failed, not a confirmed cause |
| `services` | Outages of the services in this incident (`svc-catalog`: data.geo.admin.ch, `svc-cscs-s3`: rgw.cscs.ch): `key`, `start`, `end`, `severity`, `checks`, `details`, `note`; `manual: true` if entered by hand. Absent if no service was down. If only a service was down, `datasets` is empty |
| per dataset | `start`, `end`, `checks`, `reasons`, `details` (e.g. HTTP status, host) |
| `title`, `summary`, `cause`, `note` | Texts written by hand for the incident as a whole, per language (`en`, `de`, `fr`, `it`), from `incident-notes.json`. Absent where none were written; the page then forms title and summary itself |
| `note` (per dataset or service) | Hand-written note from `incident-notes.json` |
| `backfill` | After recovery: which data of the gap arrived late (`late`, `max_delay_min`), incomplete or still `missing` – radar images and local forecasts. Kept after the source files have been deleted (local forecasts after 3 days, radar after 14) |

**Reasons:** `no_new_data`, `late`, `run_incomplete`, `download_failed`, `no_data`, `check_failed` (error of the STAC API or a file host; recorded since 24 Nov 2026). Checks with `monitor_error` (status `unknown`) are not part of incidents.

**Grouping:** failures starting within one hour of each other, or while another failure of the incident is still running, form one incident. A single delayed check is ignored. Outages of the services are grouped in the same way. Events that only coincided are separated by hand (`split` in `incident-notes.json`), e.g. the STAC API outage and the delayed climate analyses of 17 December 2026.

## Status vocabulary

Besides the own values (`status`), every status carries `component_status` in the vocabulary used by common status pages and monitoring tools, so that other tools can read the endpoints without their own mapping.

| `status` | `component_status` | Note |
|:--|:--|:--|
| `ok` | `operational` | |
| `warn` | `degradedPerformance` | |
| `bad` | `majorOutage` | Datasets and services |
| `bad` | `partialOutage` | Groups and overall, when not every rated dataset is down (otherwise `majorOutage`) |
| `pause` | `underMaintenance` | Planned pause, e.g. winter break of phenology |
| `static`, `unknown` | `null` | Not rated |

```bash
# Groups that are not operational
curl -s https://meteoswiss.github.io/opendata-status/api/v1/status.json \
  | jq '.groups[] | select(.component_status != "operational") | .group'
```

## Caching

GitHub Pages serves the endpoints with `Cache-Control: max-age=600`. A response can therefore be up to 10 minutes older than the latest check, on top of the 15 minutes between checks. Guidelines for status APIs recommend 30–60 seconds; for data checked every 15 minutes the difference does not matter. Poll at most every 5 minutes and use `checked` for the age of a status.

## History files

| File | Content |
|:--|:--|
| `data/history.json` | One entry per check |
| `data/history_items.json` | One entry per check and dataset, and per check and service (keys `svc-*`) |
| `data/services.json` | Latest service check with service availability |
| `data/daily.json` | Day view of the page: per day (UTC) of the last 90 days the number of checks and per dataset or service the checks `[ok, warn, bad, other]` (other: `pause`, `unknown`); `first_check` is the earliest check known. Days without any check are missing |
| `data/incidents_history.json` | All incidents since monitoring started (fields as in `incidents.json`), from the monthly archive and the current history; shown on the page [incidents/](https://meteoswiss.github.io/opendata-status/incidents/) |

Available on the page under `data/` and at `https://raw.githubusercontent.com/MeteoSwiss/opendata-status/monitor-data/`. The history covers 35 days, so a full calendar month can be archived; everything on the page refers to the last 30 days.

## Monthly archive

Branch [`monitor-archive`](https://github.com/MeteoSwiss/opendata-status/tree/monitor-archive) – one commit per month, never force-pushed.

| File | Content |
|:--|:--|
| `availability/YYYY-MM.json` | Availability per dataset for the month (as in [availability.md](availability.md), plus `name`, `group`, `realtime`, `show_availability`), service availability under `services` (from January 2027), and incidents started in the month |
| `history/YYYY-MM.json.gz` | Raw checks of the month (`history`, `history_items`) for later recomputation |

`first_check`, `checks` and `complete` show how well a month is covered. `complete: false` means the history did not reach back to the start of the month (e.g. November 2026, monitoring since 10 November).
