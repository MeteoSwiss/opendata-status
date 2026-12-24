# What is measured

All monitored datasets are defined in [`config.json`](../config.json): collection, group A–E, metric, interval, thresholds, names in de/fr/it/en and documentation link. The same file drives the page and the scheduled check.

## Rating

Each dataset gets a value in minutes and two thresholds:

| Value | Status |
|:--|:--|
| ≤ `ok_max_min` (target) | `ok` – up to date |
| ≤ `warn_max_min` (limit, usually 3 × target) | `warn` – delayed |
| > `warn_max_min`, or download failed | `bad` – down |

The rating rules exist twice – in `scripts/ogd_monitor.py` and `src/rules.mjs` – and are kept in sync by shared test cases in `tests/cases.json`.

## Metrics

Per dataset one of two metrics (`metric`):

### `age` – time since the newest data were published

Usually the item's last update. With `"source": {"kind": "newest_asset"}`: creation time of the newest file, whatever its product (currently not used: in a collection with several products, a punctual product hides a delayed one).

**Forecast models** (ICON-CH1/-CH2, KENDA-CH1; `run_check`, scheduled check only):

- A run counts as complete when its last forecast horizon (`last_horizon`, per UTC hour in `last_horizon_by_hour`, e.g. +45 h for ICON-CH1 03 UTC) has as many files as there are parameters. Files published twice (same parameter, control/perturbed) count once.
- Within `complete_max_min` after the reference time, the newest run counts as still being published and the previous run is rated (ICON-CH1 180 min, 03 UTC 210, ICON-CH2 300, KENDA 195; provisional values).
- An incomplete run turns an up-to-date dataset into `warn` (reason `run_incomplete`).
- `status.json` contains `run_ref`, `run_files`, `run_files_expected`, `run_complete`.

### `latency` – time from reference time to availability

- **Reference time**: from the file name (radar, local forecasts) or the newest `reference_timestamp` in a station's `*_now.csv` (single stations, pollen).
- **One entry per product**: collections with several products (radar precipitation RZC/TZC/CPC, radar hail BZC/MZC) get one entry per file name prefix, so that a delay of one product is not hidden by another.
- **Availability**: `created` / `updated` time of the file on the STAC API. HTTP `Last-Modified` is only a fallback, as some files are rewritten without new data.
- `"complete_run": true` – latency until the *last* file of a model run is available. A run with missing files counts as delayed at most, not as down, until the next run is missing too.
- `"aggregate": "median"` – latency of the median station among all current stations (pollen).
- If no new data arrive (reference time older than interval + limit), the dataset counts as down.

## Download test

On every scheduled check, the newest file of each dataset is requested (first kilobyte, one retry) – on data.geo.admin.ch and, for model data, on the CSCS object storage (`rgw.cscs.ch`). If it fails, the dataset counts as down even if the catalogue looks fresh. The page uses this result for up to one hour; the browser itself only reads the catalogue.

## Errors of the check

An error of the STAC API or a file host (no answer, HTTP error, invalid JSON) makes the dataset down (reason `check_failed`, `detail` e.g. `HTTP 503`), but only if the measurement fails again when repeated after 10 seconds: a single failed request is not an outage. Once two datasets have failed twice in a check, the others are no longer repeated (the STAC API is down). An error of the monitor itself (e.g. unexpected format) makes the check `unknown` (reason `monitor_error`): it says nothing about the data, so its time does not count.

## Services

Separately from the datasets, every check measures whether the catalogue (STAC API with data.geo.admin.ch) and the S3 object storage at CSCS are operational. Rules: [availability.md](availability.md#service-availability). Configured under `services` in `config.json`; the rows are stored with the keys `svc-*` in `history_items.json`.

## Special cases

- **Placeholder items** without files (e.g. for next month) are skipped.
- **Daily collections** (`YYYYMMDD-ch`) are read by item date, not last update: an empty item for the next day appears early in the morning, and items from about a week ago are touched again.

## Options per dataset

| Option | Effect |
|:--|:--|
| `"realtime": true` | Marked «real-time»; counted separately (`realtime_ok`, `realtime_total`) |
| `"show_availability": true` | Shown in the availability table |
| `"source": {"coverage": true}` | Extra line «x of y stations up to date»; does not change the status |
| `"season": {"pause_months": [12, 1, 2]}` | Not rated in these months (UTC), shown as «paused»; afterwards the interval runs from the end of the break |
| `"monitoring_pending": true` | «Monitoring to follow» instead of the history strip |
| `"availability_target_pct"` | Adds `target_pct` and `meets_target` (targets planned for Q1 2027) |

Paused datasets are still measured and shown in grey, but do not count towards group status or availability.

## Manual corrections

| File | Purpose |
|:--|:--|
| [`corrections.json`](../corrections.json) | Fixes history entries that were measured wrongly. Status `unknown` excludes a check from availability, incidents and key figures (e.g. start-up checks of radar hail on 10 Nov 2026). Entries older than 35 days can be removed. |
| [`incident-notes.json`](../incident-notes.json) | Hand-written notes per incident and dataset (e.g. known cause), per language. Shown under the incident. Keyed by incident id (`#incident-<id>`) and dataset key. Optional `from` and `until` (UTC): when the data were due and there again, for incidents where the monitor could not record it. `manual`: incidents entered by hand where the monitor did not run (e.g. 11 Dec 2026), shown in the incident history marked as entered by hand; they do not count towards the availability. The key can also be a service (`svc-catalog`, `svc-cscs-s3`): with `from` and `until`, an outage the monitor did not record is added to the incident (e.g. STAC API on 17 Dec 2026). Its severity counts for the incident. `details` replaces details that were measured wrongly. `incidents`: texts for the incident as a whole, all optional: `title`, `summary` (what users noticed), `cause`, `note`; `split` moves datasets (`keys`) that belong to another event to an incident of their own (`id`). Entries stay, because they are also applied to archived incidents. |
