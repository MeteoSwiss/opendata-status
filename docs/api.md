# JSON endpoints and data files

All endpoints are updated with every scheduled check (every 15 minutes). The live status on the page can be newer.

## status.json

**https://meteoswiss.github.io/opendata-status/api/v1/status.json**

| Field | Content |
|:--|:--|
| `api_version` | `1` – fields are only ever added within a version |
| `checked` | Time of the check (UTC) |
| `status` | Overall: `ok`, `warn` (≥ 1 delayed) or `bad` (≥ 1 down) |
| `summary` | Datasets up to date (`monitored`, `realtime`) and share of checks in the last 30 days in which all were up to date |
| `groups[]` | Per group A–E: status, `total`, `ok` |
| `items[]` | One entry per dataset, see below |
| `services[]` | One entry per service, see below |
| `links` | Page, history files, STAC API |

### `items[]`

| Field | Content |
|:--|:--|
| `key`, `name`, `group`, `collection`, `documentation` | Identification; `name` in de/fr/it/en |
| `metric`, `interval` | See [measurement.md](measurement.md) |
| `status` | `ok`, `warn`, `bad`, `pause`, `static`, `unknown` (error of the monitor) |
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
  | jq '.items[] | select(.status != "ok") | .key'
```

### `services[]`

Also in `data/services.json` (`{checked, services}`).

| Field | Content |
|:--|:--|
| `key`, `name`, `kind`, `hosts` | `svc-catalog` (kind `catalog`), `svc-cscs-s3` (kind `s3`) |
| `status` | `ok`, `bad`, `unknown` (monitor offline) |
| `response_ms` | Slowest probe of the check |
| `downloads` | Download tests of the check on the service's hosts, e.g. `3/3 downloads ok` |
| `detail` | What failed |
| `availability`, `availability_year` | Service availability over 30 days and the calendar year, see [availability.md](availability.md#service-availability) |

## incidents.json

**https://meteoswiss.github.io/opendata-status/api/v1/incidents.json** – incidents of the last 30 days, newest first.

| Field | Content |
|:--|:--|
| `start`, `end`, `duration_min` | `end` is `null` while `ongoing` |
| `severity` | `warn` or `bad` |
| `layer` | Likely layer: `dataset`, `delivery`, `storage` (with `hosts`), `catalog` – derived from what failed, not a confirmed cause |
| per dataset | `start`, `end`, `checks`, `reasons`, `details` (e.g. HTTP status, host) |
| `note` | Hand-written note from `incident-notes.json` |
| `backfill` | After recovery: which data of the gap arrived late (`late`, `max_delay_min`), incomplete or still `missing` – radar images and local forecasts |

**Reasons:** `no_new_data`, `late`, `run_incomplete`, `download_failed`, `no_data`, `check_failed` (error of the STAC API or a file host; recorded since 24 Nov 2026). Checks with `monitor_error` (status `unknown`) are not part of incidents.

**Grouping:** failures starting within one hour of each other, or while another failure of the incident is still running, form one incident. A single delayed check is ignored.

## History files

| File | Content |
|:--|:--|
| `data/history.json` | One entry per check |
| `data/history_items.json` | One entry per check and dataset, and per check and service (keys `svc-*`) |
| `data/services.json` | Latest service check with service availability |

Available on the page under `data/` and at `https://raw.githubusercontent.com/MeteoSwiss/opendata-status/monitor-data/`. The history covers 35 days, so a full calendar month can be archived; everything on the page refers to the last 30 days.

## Monthly archive

Branch [`monitor-archive`](https://github.com/MeteoSwiss/opendata-status/tree/monitor-archive) – one commit per month, never force-pushed.

| File | Content |
|:--|:--|
| `availability/YYYY-MM.json` | Availability per dataset for the month (as in [availability.md](availability.md), plus `name`, `group`, `realtime`, `show_availability`), service availability under `services` (from January 2027), and incidents started in the month |
| `history/YYYY-MM.json.gz` | Raw checks of the month (`history`, `history_items`) for later recomputation |

`first_check`, `checks` and `complete` show how well a month is covered. `complete: false` means the history did not reach back to the start of the month (e.g. November 2026, monitoring since 10 November).
