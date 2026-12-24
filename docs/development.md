# Development and operations

## Repository structure

| Path | Purpose |
|:--|:--|
| `config.json` | Single configuration for page and check (see [measurement.md](measurement.md)) |
| `corrections.json`, `incident-notes.json` | Manual corrections and incident notes (see [measurement.md](measurement.md#manual-corrections)) |
| `src/` | Page (React, bundled with esbuild) |
| `static/` | Copied as is: MeteoSwiss logos per language, favicon (from [MeteoSwiss/opendata](https://github.com/MeteoSwiss/opendata)) |
| `scripts/` | Scheduled check (Python standard library only) |
| `tests/` | Tests without network, run before every check |
| `seed/` | Initial history (from 10 Nov 2026), used only if neither `monitor-data` nor `monitor-archive` exists |
| `.github/workflows/status.yml` | Check, history, issues, build and deployment |

### `src/`

| File | Purpose |
|:--|:--|
| `main.jsx` | Frame, language choice |
| `Header.jsx` | Header as on opendatadocs.meteoswiss.ch |
| `OgdMonitor.jsx` | Page content |
| `ApiBanner.jsx`, `apiStatus.mjs` | Banner when the STAC API itself is down or limited, with the state of catalogue, search and download |
| `Strip.jsx` | History strips: hours (72 h) and days (30 / 90 days) |
| `Incidents.jsx` | Incident list |
| `IncidentHistory.jsx` | Incident history page (`incidents/`, same bundle with `window.PAGE = 'incidents'`) |
| `incidentText.mjs` | Title and summary of an incident where none were written by hand |
| `stac.mjs` | Live measurement with time limits |
| `rules.mjs` | Rating rules, validity of measurements |
| `format.jsx`, `strings.js` | Formatting, texts |

### `scripts/`

| File | Purpose |
|:--|:--|
| `ogd_monitor.py` | Check: measures, writes history, incidents and endpoints |
| `restore_history.py` | Restores checks from the archive missing in the history (e.g. after loss of `monitor-data`) |
| `outage_issue.py` | Opens a GitHub issue per outage and closes it afterwards: STAC API > 15 min (label `stac-api-outage`), real-time dataset down > 30 min (label `realtime-outage`) |

## Rules that must stay in sync

The rating rules exist in **two places**: `scripts/ogd_monitor.py` and `src/rules.mjs`.
A rule change needs **both files and a new case in `tests/cases.json`**.

## Local development

```bash
npm install
npm start            # http://localhost:8000 – live status + history from ./data or ./seed
npm run build        # static page in dist/
npm test             # shared cases in Node and Python, plus tests of the check
python3 scripts/ogd_monitor.py --config config.json --data data   # one check into ./data
```

## Live behaviour of the page

- Each dataset is queried separately, with time limits of 20 s per request and 60 s per measurement – a stalled request affects only its own dataset.
- A live result counts for 10 min (two refresh intervals); then the latest scheduled check takes over if it is at most 60 min old. Otherwise the dataset shows «unknown» in grey – never green.
- The page clock advances every 30 s, also without new results.
- **Phones (up to 650 px wide)** – explanatory texts are closed behind «What does this mean?», the service table and the tables in the incidents show one block per row, and ages are shortened («3 h ago»). On touch screens a tap on a history strip opens the popup, which links to the incident; the tap selects the closest failed bar within 12 px.
- If the scheduled check has not run for over an hour, the page says so.
- **STAC API probe** – on load and every refresh, the browser tests three parts of the API in parallel:

  | Part | Request | Timeout |
  |:--|:--|:--|
  | Catalogue | Landing page | 10 s, one retry – decides «reachable» |
  | Search | `POST /search`, one item of `ch.meteoschweiz.ogd-smn` | 35 s, so a 503 after 30 s is still recorded |
  | Download | First kB of `ogd-smn_meta_stations.csv` on data.geo.admin.ch | 35 s |

  The banner (`ApiBanner.jsx`) lists each part as normal, slow (catalogue > 5 s, search and download > 10 s), HTTP error or no response. If downloads work but search or catalogue do not, it says that files can still be downloaded by their URL. It also names the last complete scheduled check and warns when the values shown are older than 45 minutes (GitHub starts the 15-minute check late at times: median about 23 minutes apart). A failing or slow search or download alone is enough to show the banner; «down» is still decided by the catalogue only.

  To keep false alarms out (`apiStatus.mjs`):
  - **Two probes in a row:** a finding (failed, slow, a part failing or slow) shows only when the next probe confirms it (`CONFIRM_PROBES`). A real outage therefore shows after 5 minutes at most.
  - **Waking up:** back on the page after more than 2 minutes (sleep, background tab), the page waits 3 s before querying, starts a new probe streak and ignores failed live queries of the first minute (`WAKE_GRACE_MS`).
  - **Offline device:** with `navigator.onLine` false the page says that the device is offline instead of blaming the STAC API.
  - **Stale incident:** an ongoing incident of layer `catalog` from the scheduled check is ignored while the browser's own probe finds the API normal.
- Deep links: `#group-D`, `#monitor-<key>` (e.g. `#monitor-radar-rzc`), `#incident-<id>`.

## Setup (new fork or repository)

1. Settings › Pages › Source: **GitHub Actions**.
2. Settings › Actions › General › Workflow permissions: **Read and write** (unless only the `permissions` block in the workflow is allowed).
3. Do not protect `monitor-data` – it is force-pushed on every run. Do not delete `monitor-archive`.
4. Actions › «Open Data Status» › **Run workflow**. Afterwards it runs at minutes 7, 22, 37, 52 and on every push to `main`.

## Operations

### Branches

| Branch | Content | Writes |
|:--|:--|:--|
| `monitor-data` | History of the last 35 days | Force-pushed every 15 min |
| `monitor-archive` | One folder per month | One commit per month, never force-pushed |

- The previous month is archived at the first check of a month. If that run fails, the next one does it; the 35-day history leaves a few days. An existing month is never overwritten.
- If `monitor-data` is lost, `restore_history.py` restores the archived months within the 35-day window. **Checks of the current month cannot be restored.**

### Troubleshooting

- **History stops** – GitHub may delay scheduled runs under load and **disables scheduled workflows in public repositories after 60 days without activity**. Check this first.
- **Too much load on the STAC API** – each page view sends about 40 small requests (about 15 for the pollen median, 3 for the API probe), repeated every 5 minutes. Raise `refreshMinutes` in `src/main.jsx` (prop of `OgdMonitor`, default 5).
