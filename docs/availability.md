# Availability

## Two kinds of availability

| | Data availability | Service availability |
|:--|:--|:--|
| Question | Were the data **complete and on time** downloadable? | Were the **access paths** operational? |
| Unit | Dataset | Service: catalogue (STAC API of data.geo.admin.ch incl. file download from data.geo.admin.ch), Download S3 CSCS (`rgw.cscs.ch`) |
| Down when | No new data, delayed or incomplete, file not downloadable, or the service it depends on is down | A probe fails, or every download of a check on the service's hosts fails on the server side |
| Page | Table «Availability of real-time and forecast data» | Table «Availability of the services» |
| Data | `availability` in `status.json`, `availability_30d` in the API | `services.json`, `services[]` in the API |

They are kept apart on purpose: a fresh catalogue with an outdated dataset is a problem of the data delivery, not of the service; a service outage is a problem of the infrastructure. An outage of a service also counts as down for the datasets that depend on it, because users cannot get the data either; the service availability shows the cause.

## Data availability

**Available = the newest data could be downloaded completely and on time** – via the STAC API and data.geo.admin.ch, for model data via the S3 object storage at CSCS. Delayed data and incomplete model runs count as *not* available.

This is stricter than reachability monitoring (e.g. ginko.ch/ogd_monitor), which therefore reports higher values; such monitors are closer to the service availability.

**Errors are attributed by their origin:**

| Error | Status | Counts as |
|:--|:--|:--|
| The STAC API or a file host does not answer, answers with an HTTP error or with invalid JSON | `bad` (reason `check_failed`) | down |
| Error of the monitor itself (e.g. unexpected format, bug) | `unknown` (reason `monitor_error`) | unknown, not counted |
| The monitor cannot reach the STAC API **nor** the reference outside MeteoSwiss and FSDI (runner offline) | nothing written | unknown, not counted |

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

- Each check stands for the time until the next check, **at most 60 minutes**. Longer gaps count as unknown, not as available, and so does the time of a check with status `unknown`.
- Percentages have two decimals and are **rounded down** – 100 % means no downtime at all.
- Winter breaks and suspensions are left out.
- **Resolution is 15 minutes**: an outage shorter than that between two checks is not seen.
- Availability counts by check; the period shown for an incident follows from when the data were due and arrived (`data_from`, `data_until`), so the two can differ by some minutes.
- An incident's duration covers delayed *and* down time, so it is longer than `downtime_min`. One incident can span several datasets.

## Service availability

Measured on every scheduled check (every 15 minutes), independent of how current the data are:

| Service | Probes | Down when |
|:--|:--|:--|
| Catalogue (`svc-catalog`) | `GET /collections?limit=1` and `POST /search` (limit 1) on the STAC API; download tests of the check on `data.geo.admin.ch` | a probe fails (after one retry), or no download succeeds and at least one fails on the server side |
| Download S3 CSCS (`svc-cscs-s3`) | `GET https://rgw.cscs.ch/` (any answer below HTTP 500, e.g. 403 with S3 XML, counts as operational); download tests of the model data on `rgw.cscs.ch` | the gateway does not answer or answers with 5xx, or no download succeeds and at least one fails on the server side |

- **Data-saving:** downloads only fetch the first kilobyte (HTTP `Range`), the gateway probe a few hundred bytes – about 100 KB per day and service, whatever the file size. The files on `rgw.cscs.ch` are reached through signed links that expire, so there is no fixed reference object; the newest model file of each check is used instead.
- **Server side** means timeout, connection or TLS error, or HTTP 5xx. A single missing file (404) is a data problem, not a service outage.
- **Monitor offline:** if a service seems down, the monitor also requests a reference outside MeteoSwiss and FSDI (`reference_url` in `config.json`). If that fails too, the services count as `unknown`.
- Calculation as for the data: time-weighted, at most 60 minutes per check, percentages rounded down. `incidents` counts the outages (runs of down checks); they are also listed among the incidents (`services` in [api.md](api.md#incidentsjson)). Fields as in the table above; there is no «delayed».
- **Response time:** `response_ms` (slowest probe) is recorded but does not change the status yet.
- **Status pages of the operators** (`status_page` per service in `config.json`): [FSDI](https://docs.geo.admin.ch/page/status-page.html) for the catalogue, [CSCS](https://status.cscs.ch/) for the S3 storage. Linked only where a failure points at that service: in the service table (stressed while down), at a dataset «not downloadable from <host>», at incidents of layer `catalog` or `storage`, and in the outage issues. Not for delayed data or missing new data – that is a matter of the data delivery.

## Periods

| Period | Where | Source |
|:--|:--|:--|
| Last 30 days | `availability` in `data/status.json`, `availability_30d` in the API | History |
| Calendar year to date | `availability_year` in `status.json` and the API (not shown on the page) | Closed months from the archive, current month from the history; services under `services` in the archive file |

- While the history covers less than 30 days (e.g. after a reset), the page says «since 13 December 2026» instead of «last 30 days».
- Year values: months missing from both archive and history are listed in `months_missing`. `approximate: true` marks values based on archives written before exact minutes were recorded (2026). Incidents are counted per month. A month recomputed with «rearchive» counts as corrected.

## Provisional figures

Until the day set in `availability_provisional_until` (`config.json`, Europe/Zurich), the page marks the availability figures as provisional: a note above the table and «provisional» in each dataset's info line.

Currently set to **18 January 2027**, because

- the history has no checks from 1 December 2026, 00:54 to 13 December 2026, 20:13 (branch `monitor-data` lost; November was restored from the archive, December could not be). The incident of 11 December 2026 (radar, up to 5 h 20 min late) is therefore not included in the availability figures; it was added by hand to the incident history only;
- since 18 December 2026, 21:23 the radar products are measured per product (TZC and MZC new, hail by BZC latency instead of the age of the newest file), so older radar checks follow other rules.

From 18 January 2027 on, the last 30 days consist entirely of complete checks with the current rules. The note then disappears by itself; the entry can be removed afterwards.

## Scope

Data availability: only datasets with `show_availability: true` appear in the table: ground stations (`smn*`), radar, numerical weather prediction incl. local forecasts and KENDA.

## Targets

Not set yet. They will be defined in Q1 2027 based on the availability measured until then. A dataset with `availability_target_pct` in `config.json` then gets `target_pct`, `meets_target` and a target column.

## Outlook

- **Completeness of station data:** «x of y stations up to date» does not change the status yet. A minimum coverage per collection would make missing stations count as delayed.
- **Limited service:** a slow answer (e.g. more than 10 seconds) could count as a separate level.

For products with a fixed cadence (radar images, forecast runs), punctuality per delivery would be more precise; see `backfill` in [api.md](api.md#incidentsjson).
