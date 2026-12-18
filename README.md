# Open Data Status MeteoSwiss (beta)

**Is MeteoSwiss open data up to date right now?** This page answers that question for every dataset on the [STAC API](https://data.geo.admin.ch/api/stac/v1) of the Federal Spatial Data Infrastructure (FSDI).

**https://meteoswiss.github.io/opendata-status/** (German, French, Italian, English)

Documentation of the data itself: [opendatadocs.meteoswiss.ch](https://opendatadocs.meteoswiss.ch)

## What you see

| Status | Meaning |
|:--|:--|
| Up to date | Current data can be downloaded within the target time |
| Delayed | Data arrive late, or a forecast run is incomplete |
| Down | No new data, or the download fails |
| Unknown / paused | No current measurement, or seasonal break (e.g. phenology in winter) |

- **Current status** – checked live in your browser, every 5 minutes.
- **STAC API banner** – if the API itself is down or slow, a banner shows which parts still work (catalogue, search, file download) and how current the values on the page are.
- **Last 72 hours** – one bar per hour for each group (A–E) and each dataset.
- **Incidents** – outages of the last 30 days, with affected datasets and likely cause.
- **Availability** – share of time each real-time and forecast dataset was up to date over 30 days (the calendar year is in the JSON data).
- **Availability of the services** – separately: share of time the catalogue (STAC API, data.geo.admin.ch) and the S3 object storage at CSCS were operational.
  **Provisional until 18 January 2027:** the history has no checks from 1 to 13 December 2026, and since 18 December 2026 radar data are measured per product. Only from 18 January 2027 on do the 30 days consist of complete checks with the current rules ([details](docs/availability.md#provisional-figures)).

«Up to date» means *current data could be downloaded completely and on time* – not just that the server answered. Figures are therefore lower than those of pure reachability monitors. Whether the services themselves were operational is measured separately ([details](docs/availability.md#two-kinds-of-availability)).

## Use the data

Machine-readable status, updated every 15 minutes:

```bash
# Datasets that are not up to date right now
curl -s https://meteoswiss.github.io/opendata-status/api/v1/status.json \
  | jq '.items[] | select(.status != "ok") | .key'
```

| Endpoint | Content |
|:--|:--|
| [`api/v1/status.json`](https://meteoswiss.github.io/opendata-status/api/v1/status.json) | Status of all datasets and groups |
| [`api/v1/incidents.json`](https://meteoswiss.github.io/opendata-status/api/v1/incidents.json) | Incidents of the last 30 days |
| [`monitor-archive` branch](https://github.com/MeteoSwiss/opendata-status/tree/monitor-archive) | Monthly availability and raw checks |

Field reference: [docs/api.md](docs/api.md)

## How it works

```
GitHub Actions (every 15 min)            Browser (every 5 min)
  scripts/ogd_monitor.py                   src/stac.mjs
  ├─ query STAC API + download test        └─ query STAC API
  ├─ history (35 days) → monitor-data
  ├─ month archive    → monitor-archive
  └─ build + deploy page → GitHub Pages ──► page combines both
```

The page always shows how old a status is and never shows green without a current measurement.

## Further documentation

| Topic | File |
|:--|:--|
| What is measured, thresholds, configuration options | [docs/measurement.md](docs/measurement.md) |
| How availability is calculated | [docs/availability.md](docs/availability.md) |
| JSON endpoints and history files | [docs/api.md](docs/api.md) |
| Repository structure, development, operations | [docs/development.md](docs/development.md) |
