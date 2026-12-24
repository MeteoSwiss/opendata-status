#!/usr/bin/env python3
"""OGD monitor: checks how up to date the MeteoSwiss OGD products are on the FSDI STAC API.

Usage:
    python3 scripts/ogd_monitor.py --config config.json --data <data-dir>

Two kinds of checks, set per item in the configuration:
  metric "age"      minutes since the collection's most recently updated item was updated
  metric "latency"  publication latency: time from the data's reference time to its availability
                    - source "asset_name":      reference time from the asset file name, availability = asset creation on STAC
                    - source "station_now_csv": newest reference_timestamp in <station>_*_now.csv, availability = "updated" of that
                      asset on the STAC API (the file's Last-Modified only as fallback: some files are
                      rewritten without new data). source.coverage: also count the stations whose file is current
                    A latency item also counts as down when its newest reference time is older than
                    interval_min + warn_max_min (no new data arriving).

Reads the existing history files from <data-dir> (if present) and writes:
    status.json         latest check, one row per item
    api-status.json     public JSON endpoint (published as api/v1/status.json), see README
    incidents.json      incidents of the last 30 days (published as api/v1/incidents.json)
    history.json        one row per check: how many real-time / monitored items were up to date
    history_items.json  one row per check and monitored item (datasets and services svc-*): status and measured minutes
    services.json       service availability: latest check of the catalog and the S3 at CSCS, availability
    daily.json          one entry per day (UTC) of the last DAILY_DAYS days: checks per dataset and status,
                        for the day view of the page (from the history and, with --archive, the archived months)
    incidents_history.json  all incidents known: the archived months (with --archive) and the current history
History is kept for RETENTION_DAYS (more than a month, so that a whole calendar month can be archived).

With --archive <dir>, the first check of a month archives the previous calendar month there:
    availability/YYYY-MM.json   availability per dataset and incidents of the month
    history/YYYY-MM.json.gz     the raw checks of the month (history and history_items)
Existing files are not overwritten. Only the Python standard library is used.
"""
import argparse
import datetime as dt
import email.utils
import gzip
import http.client
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

RETENTION_DAYS = 35
# day view of the page (30 and 90 days): days kept in daily.json
DAILY_DAYS = 90
TIMEOUT_S = 60
FILES = "https://data.geo.admin.ch"
UA = {"User-Agent": "MeteoSwiss-OGD-monitor"}
UTC = dt.timezone.utc


def iso(t):
    """ISO 8601 in UTC; strings (already formatted) and None pass through unchanged."""
    return t if t is None or isinstance(t, str) else t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def minutes(a, b):
    return round((a - b).total_seconds() / 60, 1)


def search(api, query):
    """POST a STAC item search and return its features."""
    req = urllib.request.Request(api.rstrip("/") + "/search", data=json.dumps(query).encode(),
                                 headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.load(r).get("features", [])


def newest_items(api, collection, n=1):
    return search(api, {"collections": [collection], "limit": n,
                        "sortby": [{"field": "properties.updated", "direction": "desc"}]})


def dated_items(api, collection, n=1):
    """Newest non-empty items of a collection with one item per day ("YYYYMMDD-ch"), newest first.

    The last update alone does not name the newest data: early in the morning an empty item for the
    next day appears, and items from about a week ago are touched again. Both made radar data look
    stalled. So: take the recently updated items, drop empty ones and order them by id (= date)."""
    feats = [f for f in newest_items(api, collection, 6) if f.get("assets")]
    return sorted(feats, key=lambda f: f["id"], reverse=True)[:n]


FILLED_RETRY_S = 60


def newest_filled_item(api, collection, retry_s=None):
    """Most recently updated item that holds files (empty placeholder items, e.g. for the next
    month, are created ahead of time and would make the data look fresh).

    ICON was rated down on 1 Dec 2026 for single checks (01:59 and 07:48 UTC) that found no item with
    files, each while a run was being written to the catalogue (newest items still without files, or
    an empty answer). So: look at the newest 6, then the newest 50, and if there is still none, ask
    again after `retry_s` seconds."""
    retry_s = FILLED_RETRY_S if retry_s is None else retry_s
    for attempt in range(2):
        for n in (6, 50):
            f = next((f for f in newest_items(api, collection, n) if f.get("assets")), None)
            if f:
                return f
        if attempt == 0 and retry_s:
            print(f"note: {collection}: no item with files among the newest 50, asking again in {retry_s} s",
                  file=sys.stderr)
            time.sleep(retry_s)
    return None


def newest_asset_time(api, collection):
    """Creation time of the newest file in the newest dated item (age of e.g. radar hail)."""
    times = [parse_iso(a.get("created") or a.get("updated"))
             for f in dated_items(api, collection, 1) for a in f["assets"].values()
             if a.get("created") or a.get("updated")]
    return max(times) if times else None


def ref_time_from_name(name, src):
    """Reference time (UTC) encoded in an asset file name, or None. Same rules as refFromName in src/rules.mjs."""
    if not name.startswith(src["prefix"]):
        return None
    rest = name[len(src["prefix"]):]
    if src["time"] == "yyjjjhhmm":  # e.g. rzc263141550vl.001.h5 -> 2026, day 314, 15:50
        m = re.match(r"(\d{2})(\d{3})(\d{2})(\d{2})", rest)
        if not m:
            return None
        y, j, hh, mm = (int(g) for g in m.groups())
        # 2400 = midnight at the end of that day
        return dt.datetime(2000 + y, 1, 1, tzinfo=UTC) + dt.timedelta(days=j - 1, hours=hh, minutes=mm)
    if src["time"] == "yyyymmddhhmm":  # e.g. vnut12.lssw.202611101500.tre200h0.csv
        m = re.search(r"(\d{12})", rest)
        return dt.datetime.strptime(m.group(1), "%Y%m%d%H%M").replace(tzinfo=UTC) if m else None
    raise ValueError(f"unknown time format {src['time']}")


def latency_from_assets(api, item_cfg, now):
    """(reference time, available time, run info) of the newest matching data.

    With source.complete_run, a model run counts as available when its last file is there
    (all parameters). If the newest run is still incomplete within the target, the previous
    complete run is used; if it is incomplete beyond the target, the latency so far
    (now - reference time) is reported and the run is marked incomplete."""
    src = item_cfg["source"]
    if not src.get("complete_run"):
        best = None
        for f in dated_items(api, item_cfg["collection"], 2):  # today and, after midnight, yesterday
            for name, a in f["assets"].items():
                ref = ref_time_from_name(name, src)
                if ref and (best is None or ref > best[0]):
                    best = (ref, parse_iso(a.get("created") or a.get("updated")))
        return (best[0], best[1], None) if best else (None, None, None)

    runs = {}
    for f in dated_items(api, item_cfg["collection"], 2):  # today and, around midnight, the previous day
        for name, a in f["assets"].items():
            ref = ref_time_from_name(name, src)
            if ref:
                runs.setdefault(ref, []).append(parse_iso(a.get("created") or a.get("updated")))
    return select_run(runs, now, item_cfg["ok_max_min"])


def select_run(runs, now, ok_max_min):
    """(reference time, available time, run info) of the model run to rate.

    runs: {reference time: [availability time of each file]}. A run is complete when it has as many
    files as the largest run (all parameters). Same rules as selectRun in src/rules.mjs."""
    if not runs:
        return None, None, None
    expected = max(len(v) for v in runs.values())
    order = sorted(runs, reverse=True)
    newest = order[0]

    def result(ref, complete):
        info = {"files": len(runs[ref]), "expected": expected, "complete": complete}
        return ref, (max(runs[ref]) if complete else now), info

    if len(runs[newest]) >= expected:
        return result(newest, True)
    if minutes(now, newest) > ok_max_min:
        return result(newest, False)
    prev = next((ref for ref in order[1:] if len(runs[ref]) >= expected), None)
    return result(prev, True) if prev else result(newest, False)


def count_files(api, collection, ref, horizon):
    """Number of files of a model run (reference time) at one forecast horizon: distinct pairs of
    parameter and control/perturbed. A file published twice (two items, e.g. horizon 0 of the ICON-CH1
    run of 20 Dec 2026, 15 UTC) counts once. Follows the paging of the search."""
    query = {"collections": [collection], "forecast:reference_datetime": iso(ref),
             "forecast:horizon": horizon, "limit": 100}
    files = set()
    for _ in range(20):
        req = urllib.request.Request(api.rstrip("/") + "/search", data=json.dumps(query).encode(),
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            page = json.load(r)
        for f in page.get("features", []):
            p = f.get("properties", {})
            variable = p.get("forecast:variable")
            # without a parameter name the item cannot be matched with others: count it on its own
            files.add((variable, p.get("forecast:perturbed")) if variable else f.get("id"))
        nxt = next((l for l in page.get("links", []) if l.get("rel") == "next"), None)
        if not nxt or not page.get("features"):
            break
        query = {**query, **nxt.get("body", {})}
    return len(files)


def run_completeness(api, item_cfg, newest_ref, now, count=None):
    """Is the newest model run complete? For forecast models with the age metric (config run_check).

    A run is complete when it has as many files at its last forecast horizon as there are parameters:
    the files at horizon 0 of the run, or at the last horizon of the previous run, whichever is more.
    Within complete_max_min after the reference time the newest run counts as still being published,
    and the previous run is rated instead. Returns {"ref", "files", "expected", "complete"} or None
    (nothing to rate, e.g. no files found at all)."""
    spec = item_cfg["run_check"]
    if not newest_ref:
        return None
    count = count or (lambda ref, horizon: count_files(api, item_cfg["collection"], ref, horizon))
    by_hour = lambda key, ref: spec.get(key + "_by_hour", {}).get(str(ref.hour), spec[key])
    last = lambda ref: by_hour("last_horizon", ref)
    prev = newest_ref - dt.timedelta(minutes=spec["interval_min"])
    files = count(newest_ref, last(newest_ref))
    files_prev = count(prev, last(prev))
    expected = max(count(newest_ref, "P0DT00H00M00S"), files_prev)
    if not expected:
        return None
    if files >= expected:
        return {"ref": iso(newest_ref), "files": files, "expected": expected, "complete": True}
    if minutes(now, newest_ref) <= by_hour("complete_max_min", newest_ref):
        # still being published: rate the previous run
        return {"ref": iso(prev), "files": files_prev, "expected": expected, "complete": files_prev >= expected}
    return {"ref": iso(newest_ref), "files": files, "expected": expected, "complete": False}


def newest_file(api, item_cfg):
    """Download URL of the newest file of an item (None where the measurement already read a file)."""
    src = item_cfg.get("source", {})
    coll = item_cfg["collection"]
    if src.get("kind") == "station_now_csv":
        return None
    if src.get("kind") == "asset_name":
        feats, key = dated_items(api, coll, 2), lambda name, a: (ref_time_from_name(name, src), a.get("created") or "")
    elif src.get("kind") == "newest_asset":
        feats, key = dated_items(api, coll, 1), lambda name, a: (True, a.get("created") or a.get("updated") or "")
    else:
        feats, key = [f for f in [newest_filled_item(api, coll)] if f], lambda name, a: (True, a.get("created") or a.get("updated") or "")
    best = None
    for f in feats:
        for name, a in f.get("assets", {}).items():
            k = key(name, a)
            if k[0] and a.get("href") and (best is None or k > best[0]):
                best = (k, a["href"])
    return best[1] if best else None


def check_access(url, tries=2):
    """Fetch the first kilobyte of a file, as a user would: is it actually downloadable?

    Returns {"ok", "host", "http_status"} (plus "error"); signed URLs are never stored."""
    host = urllib.parse.urlsplit(url).hostname
    result = {}
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-1023"})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                body = r.read(1024)
                return {"ok": r.status in (200, 206) and len(body) > 0, "host": host, "http_status": r.status}
        except urllib.error.HTTPError as e:
            result = {"ok": False, "host": host, "http_status": e.code, "error": f"HTTP {e.code}"}
        except Exception as e:  # timeout, DNS, TLS, connection refused
            result = {"ok": False, "host": host, "http_status": None, "error": type(e).__name__}
        if attempt + 1 < tries:
            time.sleep(5)
    return result


# Errors of a service (STAC API, file host): the server did not answer, answered with an HTTP error or with
# something that is not JSON. Everything else (KeyError, TypeError, ...) is an error of the monitor itself.
SERVICE_ERRORS = (OSError, http.client.HTTPException, json.JSONDecodeError)


def error_origin(e):
    """'service' if the exception comes from a service users also depend on, else 'monitor'."""
    return "service" if isinstance(e, SERVICE_ERRORS) else "monitor"


def probe(url, method="GET", json_body=None, accept=lambda status, body: status == 200, tries=2):
    """Small request to a service endpoint. Returns {"ok", "http_status", "response_ms"} (plus "error").
    `accept(status, first bytes)` decides whether an answer counts as operational; HTTP errors are
    passed to it too (e.g. 403 of an S3 gateway without credentials)."""
    data = json.dumps(json_body).encode() if json_body is not None else None
    headers = {**UA, **({"Content-Type": "application/json"} if data else {})}
    result = {}
    for attempt in range(tries):
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                status, body = r.status, r.read(4096)
        except urllib.error.HTTPError as e:
            status, body = e.code, b""
        except Exception as e:  # timeout, DNS, TLS, connection refused
            result = {"ok": False, "http_status": None, "error": type(e).__name__}
            status = None
        ms = round((time.monotonic() - t0) * 1000)
        if status is not None:
            ok = bool(accept(status, body))
            result = {"ok": ok, "http_status": status, "response_ms": ms, **({} if ok else {"error": f"HTTP {status}"})}
        if result.get("ok"):
            return result
        if attempt + 1 < tries:
            time.sleep(5)
    return result


def server_side(access):
    """A failed download that points at the storage service (timeout, connection, HTTP 5xx), not at a
    single missing file (404)."""
    return not access["ok"] and (access.get("http_status") is None or access["http_status"] >= 500)


def downloads_verdict(rows, hosts):
    """Download tests of this check on the given hosts: (False, detail) if none succeeded and at least one
    failed on the server side, else (True, detail or None). No test on these hosts: (True, None)."""
    tests = [r["access"] for r in rows if r.get("access") and r["access"].get("host") in hosts]
    if not tests or any(a["ok"] for a in tests):
        return True, (f"{sum(a['ok'] for a in tests)}/{len(tests)} downloads ok" if tests else None)
    bad = [a for a in tests if server_side(a)]
    if not bad:
        return True, f"0/{len(tests)} downloads ok (file errors only)"
    a = bad[0]
    return False, f"{len(bad)}/{len(tests)} downloads failed ({a.get('error') or 'HTTP ' + str(a.get('http_status'))}, {a['host']})"


def check_services(cfg, api, rows, probes=None):
    """Service availability: are the access paths themselves operational, independent of how current
    the data are? One row per service in cfg["services"]:
      kind "catalog": STAC API (collections and item search) and its file host (downloads of this check)
      kind "s3":      S3 gateway answers (any status below 500) and serves files (downloads of this check)
    A service is "bad" if a probe fails or all downloads on its hosts fail on the server side. If a
    service is bad and the reference URL (cfg["reference_url"], outside MeteoSwiss and FSDI) cannot be
    reached either, the monitor itself is offline: all services are "unknown"."""
    probes = probes or {}
    do = lambda name, *a, **kw: probes[name] if name in probes else probe(*a, **kw)
    out = []
    for s in cfg.get("services", []):
        checks, problems = {}, []
        if s["kind"] == "catalog":
            base = api.rstrip("/")
            checks["collections"] = do("collections", base + "/collections?limit=1",
                                       accept=lambda st, b: st == 200 and b"collections" in b)
            checks["search"] = do("search", base + "/search", method="POST", json_body={"limit": 1},
                                  accept=lambda st, b: st == 200 and b"features" in b)
        elif s["kind"] == "s3":
            checks["endpoint"] = do("endpoint:" + s["key"], s["url"], accept=lambda st, b: st < 500)
        for name, c in checks.items():
            if not c["ok"]:
                problems.append(f"{name}: {c.get('error')}")
        dl_ok, dl_detail = downloads_verdict(rows, set(s.get("hosts", [])))
        if not dl_ok:
            problems.append(dl_detail)
        times = [c["response_ms"] for c in checks.values() if c.get("response_ms") is not None]
        out.append({"key": s["key"], "status": "bad" if problems else "ok",
                    "response_ms": max(times) if times else None,
                    **({"downloads": dl_detail} if dl_detail else {}),
                    **({"detail": "; ".join(problems)} if problems else {})})
    if any(r["status"] == "bad" for r in out) and cfg.get("reference_url"):
        ref = do("reference", cfg["reference_url"], accept=lambda st, b: st < 500)
        if not ref["ok"]:
            for r in out:
                r["status"], r["detail"] = "unknown", f"monitor offline (reference: {ref.get('error')})"
    return out


def failure_reason(c, now, status, updated, ref, run, access, error):
    """(reason code, short detail) for a check that is not ok, else (None, None)."""
    if status not in ("warn", "bad"):
        return None, None
    if access and not access.get("ok"):
        return "download_failed", f"{access.get('error') or 'HTTP ' + str(access.get('http_status'))}, {access.get('host')}"
    if error:
        return "check_failed", error
    if c["metric"] == "age":
        if updated and run and not run["complete"] and status == "warn":
            return "run_incomplete", f"{run['files']}/{run['expected']}"
        return ("no_new_data", None) if updated else ("no_data", None)
    if not ref:
        return "no_data", None
    if minutes(now, ref) > c["interval_min"] + c["warn_max_min"]:
        return "no_new_data", None
    if run and not run["complete"]:
        return "run_incomplete", f"{run['files']}/{run['expected']}"
    return "late", None


def assess_backfill(api, c, episode, cache):
    """After an episode has ended: which data of the gap came late, which are still missing.

    Only for datasets whose file names carry their reference time (radar images, local forecast
    runs); config `backfill` names prefix, time format and interval where `source` does not.
    Expected are all reference times after the last one delivered on time before the episode began,
    that should have been available (reference time + target) by its end. `from` and `until`: when the
    first data affected were due, and when current data were there again. None if the items of the
    episode are no longer (or just not) on the STAC API; see keep_backfill."""
    spec = c.get("backfill") or (c["source"] if c.get("source", {}).get("kind") == "asset_name" else None)
    if not spec or not episode.get("end"):
        return None
    start, end = parse_iso(episode["start"]), parse_iso(episode["end"])
    step = dt.timedelta(minutes=spec.get("interval_min") or c["interval_min"])
    target = c["ok_max_min"]
    refs = {}  # reference time -> creation times of its files
    day = (start - dt.timedelta(days=1)).date()
    while day <= end.date():
        key = (c["collection"], day)
        if key not in cache:
            try:
                cache[key] = get_item(api, c["collection"], day.strftime("%Y%m%d") + "-ch")
            except Exception:
                cache[key] = None
        if cache[key] is None and day >= start.date():
            return None  # e.g. deleted: an assessment with part of the data would be wrong
        for name, a in ((cache[key] or {}).get("assets") or {}).items():
            ref = ref_time_from_name(name, spec)
            created = a.get("created") or a.get("updated")
            if ref and created:
                refs.setdefault(ref, []).append(parse_iso(created))
        day += dt.timedelta(days=1)
    if not refs:  # items of that time no longer on the STAC API
        return None
    full = max(len(cs) for cs in refs.values()) if spec.get("complete_run") else 1
    # a run is there with its last file; an image with its first copy
    delivered = lambda r: max(refs[r]) if spec.get("complete_run") else min(refs[r])
    # last data delivered completely and on time before the episode began; the gap starts after them
    # (a late run can already be there when the first check notices it)
    before = [r for r, cs in refs.items() if len(cs) >= full and delivered(r) <= start
              and minutes(delivered(r), r) <= target]
    if not before:
        return None
    late, missing, incomplete, on_time, worst = [], [], [], 0, 0.0
    r = max(before) + step
    while r + dt.timedelta(minutes=target) <= end:
        cs = refs.get(r)
        if not cs:
            missing.append(iso(r))
        elif len(cs) < full:
            incomplete.append({"ref": iso(r), "files": len(cs)})
        else:
            delay = minutes(delivered(r), r)
            if delay > target:
                late.append(iso(r))
                worst = max(worst, delay)
            else:
                on_time += 1
        r += step
    failed = [parse_iso(x) for x in late + missing + [i["ref"] for i in incomplete]]
    period = {}
    if failed:
        # data that never came (completely) are replaced by the next complete ones
        lost = [parse_iso(x) for x in missing + [i["ref"] for i in incomplete]]
        following = [x for x in refs if lost and x > max(lost) and len(refs[x]) >= full]
        there = [delivered(parse_iso(x)) for x in late] + ([delivered(min(following)) if following else end] if lost else [])
        period = {"from": iso(min(failed) + dt.timedelta(minutes=target)), "until": iso(min(max(there), end))}
    return {**period, "unit": spec.get("unit") or ("run" if spec.get("complete_run") else "image"), "files_expected": full,
            "interval_min": int(step.total_seconds() // 60), "late": late, "missing": missing,
            "incomplete": incomplete, "on_time": on_time, "max_delay_min": worst, "assessed": iso(dt.datetime.now(UTC))}


def keep_backfill(incidents, previous):
    """Source files are deleted after some days (local forecasts 3, radar 14), after which the gap can no
    longer be assessed: take over the assessment of the previous check ({(dataset, start): backfill})."""
    for inc in incidents:
        for d in inc["datasets"]:
            old = previous.get((d["key"], d["start"]))
            if old and not d.get("backfill"):
                d["backfill"] = old


PERIOD_FIELDS = ("data_from", "data_until", "data_duration_min")
INCIDENT_TEXTS = ("title", "summary", "cause", "note")


def manual_incidents(path):
    """Incidents entered by hand in incident-notes.json (`manual`), for disruptions the monitor could
    not record, e.g. while it did not run. Built like the others, marked `manual`; times are those of the
    data (from: when the first late data were due, until: when the last were there)."""
    data = load(path) if path and os.path.exists(path) else {}
    out = []
    for m in data.get("manual", []) if isinstance(data, dict) else []:
        ds, svcs = [[{"key": d["key"], "start": d["from"], "end": d["until"], "severity": d.get("severity", m["severity"]),
                      "checks": 0, "reasons": d.get("reasons", []), "details": []} for d in m.get(part, [])]
                    for part in ("datasets", "services")]
        start, end = min(d["start"] for d in ds + svcs), max(d["end"] for d in ds + svcs)
        out.append({"id": m["id"], "start": start, "end": end, "ongoing": False, "manual": True,
                    "duration_min": minutes(parse_iso(end), parse_iso(start)), "severity": m["severity"],
                    "layer": m.get("layer", "delivery"), **({"services": svcs} if svcs else {}), "datasets": ds})
    return out


def keep_periods(archived, previous):
    """Incidents archived without their period (November 2026) keep the one of the previous check.
    previous: {incident id: incident}."""
    for inc in archived:
        old = previous.get(inc["id"])
        if not old or "data_from" in inc:
            continue
        inc.update({k: old[k] for k in PERIOD_FIELDS if k in old})
        by_key = {(d["key"], d["start"]): d for d in old["datasets"]}
        for d in inc["datasets"]:
            o = by_key.get((d["key"], d["start"]), {})
            d.update({k: o[k] for k in PERIOD_FIELDS if k in o})


def episode_period(c, rows, end_row, before=()):
    """(from, until) of an episode according to the data instead of the checks, where the checks tell:
    from = when the missing data were due, until = when current data were there again. None where unknown
    (e.g. failed requests). Checks before 21 Dec 2026 have no `ref`: it is then taken as the newest
    reference time that fits the latency: checked − latency, rounded down to the interval, at the first of
    the checks (`before` included) that saw the same latency, i.e. the same data. Where the
    first delivery after a gap is not known, until is the newest delivery at the first good check
    (an upper bound)."""
    first, last = rows[0], rows[-1]
    okm = dt.timedelta(minutes=c.get("ok_max_min") or 0)
    value = lambda r: r.get("value_min")
    ago = lambda r: parse_iso(r["checked"]) - dt.timedelta(minutes=value(r))
    if c.get("metric") == "age":
        start = until = None
        if value(first) is not None and value(first) > c["ok_max_min"] and not c.get("season"):
            start = ago(first) + okm
        # after an incomplete run, the age says nothing about when a complete one was there
        if end_row and value(end_row) is not None and last.get("reason") != "run_incomplete":
            until = max(ago(end_row), parse_iso(last["checked"]))
        return start, until
    if c.get("metric") != "latency" or not c.get("interval_min"):
        return None, None
    step = dt.timedelta(minutes=c["interval_min"])

    seq = [*before, *rows, *([end_row] if end_row else [])]

    def ref(r):
        if r.get("ref"):
            return parse_iso(r["ref"])
        if value(r) is None:
            return None
        i = next(j for j, x in enumerate(seq) if x is r)
        while i and value(seq[i - 1]) == value(r) and not seq[i - 1].get("ref"):
            i -= 1  # unchanged latency: still the same data
        t = ago(seq[i])
        return t - dt.timedelta(seconds=(t - t.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()
                                % step.total_seconds())

    if ref(first) is None:
        return None, None
    # no new data: the next reference time was due; reason not recorded before 24 Nov 2026
    stalled = first.get("reason") == "no_new_data" or (not first.get("reason") and value(first) <= c["ok_max_min"])
    start = ref(first) + (step if stalled else dt.timedelta(0)) + okm
    until = None
    if end_row and ref(last) is not None and last.get("reason") in ("late", None) and value(last) > c["ok_max_min"] \
            and parse_iso(last["checked"]) <= ref(last) + step + okm:
        # the late data were there at the last failed check, and the next ones were not due yet
        until = ref(last) + dt.timedelta(minutes=value(last))
    elif end_row and ref(end_row) is not None:
        there = ref(end_row) + dt.timedelta(minutes=value(end_row))
        until = there if there > parse_iso(last["checked"]) else None
    return start, until


def set_periods(incidents, now):
    """data_from, data_until and data_duration_min of incidents: the period in which current data were
    missing. Per dataset from its backfill (exact) or else from the checks (episode_period); times given
    by hand in incident-notes.json come first. Without either, start and end of the checks count."""
    for inc in incidents:
        for d in inc["datasets"]:
            known = {**d.pop("period", {}), **{k: v for k, v in (d.get("backfill") or {}).items() if k in ("from", "until")},
                     **d.pop("by_hand", {})}
            a, b = known.get("from"), known.get("until")
            if (a or b) and (not d["end"] or parse_iso(a or d["start"]) < parse_iso(b or d["end"])):
                d.update({**({"data_from": a} if a else {}), **({"data_until": b} if b and d["end"] else {})})
        services = inc.get("services", [])  # their period is start and end
        if not any("data_from" in d or "data_until" in d for d in inc["datasets"]) and not any(s.get("manual") for s in services):
            continue
        parts = inc["datasets"] + services
        a = min(d.get("data_from") or d["start"] for d in parts)
        b = None if inc["ongoing"] else max(d.get("data_until") or d["end"] for d in parts)
        inc.update({"data_from": a, "data_until": b,
                    "data_duration_min": minutes(parse_iso(b) if b else now, parse_iso(a))})


def build_incidents(cfg, history_items, now, join_min=60, api=None):
    """Incidents of the history window, newest first.

    An episode is a run of consecutive checks of one dataset that are not ok; it ends with the next
    ok check. Episodes that start within `join_min` minutes of each other, or a failure that starts
    while another failure of the incident still runs, form one incident. Single
    delayed checks are left out as noise. The likely layer follows from what failed and how much:
    only downloads from one storage host, nearly all datasets (STAC API), several datasets (data
    delivery) or a single dataset.

    Outages of the services (cfg["services"]: data.geo.admin.ch, S3 at CSCS) are episodes too, listed
    under `services` of the incident, also when no dataset failed (`datasets` is then empty and the
    layer follows from the kind of service)."""
    rated = {c["key"] for c in cfg["items"] if c.get("ok_max_min") is not None}
    cfg_by_key = {c["key"]: c for c in cfg["items"]}
    svc_by_key = {s["key"]: s for s in cfg.get("services", [])}
    by_key = {}
    for r in sorted(history_items, key=lambda r: r["checked"]):
        if r["key"] in rated or r["key"] in svc_by_key:
            by_key.setdefault(r["key"], []).append(r)
    episodes = []
    for key, rs in by_key.items():
        cur = None
        for i, r in enumerate(rs):
            if r["status"] in ("warn", "bad"):
                if cur is None:
                    cur = {"key": key, "start": r["checked"], "end": None, "severity": "warn", "checks": 0,
                           "reasons": [], "details": [], "rows": [], "before": rs[max(0, i - 12):i]}
                cur["checks"] += 1
                cur["rows"].append(r)
                cur["last_seen"] = r["checked"]
                if r["status"] == "bad":
                    cur["severity"] = "bad"
                if r.get("reason") and r["reason"] not in cur["reasons"]:
                    cur["reasons"].append(r["reason"])
                if r.get("detail") and r["detail"] not in cur["details"]:
                    cur["details"].append(r["detail"])
            elif cur is not None:
                cur["end"] = r["checked"]
                cur["end_row"] = r if r["status"] == "ok" else None
                episodes.append(cur)
                cur = None
        if cur is not None:
            episodes.append(cur)
    episodes = [e for e in episodes if e["severity"] == "bad" or e["checks"] >= 2]
    svc_episodes = [e for e in episodes if e["key"] in svc_by_key]
    episodes = [e for e in episodes if e["key"] not in svc_by_key]
    for e in episodes:
        a, b = episode_period(cfg_by_key[e["key"]], e["rows"], e.get("end_row"), e["before"])
        e["period"] = {**({"from": iso(a)} if a else {}), **({"until": iso(b)} if b else {})}
    if api:
        cache = {}
        for e in episodes:
            try:
                e["backfill"] = assess_backfill(api, cfg_by_key[e["key"]], e, cache)
            except Exception as err:  # the incident list works without it
                print(f"warning: backfill {e['key']}: {err}", file=sys.stderr)

    incidents = []
    for e in sorted(episodes + svc_episodes, key=lambda e: e["start"]):
        inc = incidents[-1] if incidents else None
        # same incident: starts close to it, or a failure that starts while one of its failures still runs
        running = inc and e["severity"] == "bad" and any(
            x["severity"] == "bad" and x["start"] <= e["start"] and (x["end"] is None or e["start"] < x["end"])
            for x in inc["datasets"])
        if inc and (running or minutes(parse_iso(e["start"]), parse_iso(inc["start"])) <= join_min):
            inc["datasets"].append(e)
        else:
            incidents.append({"start": e["start"], "datasets": [e]})

    out = []
    for inc in incidents:
        parts = inc["datasets"]
        ds = [e for e in parts if e["key"] not in svc_by_key]
        svcs = [e for e in parts if e["key"] in svc_by_key]
        ongoing = any(e["end"] is None for e in parts)
        end = None if ongoing else max(e["end"] for e in parts)
        reasons = [r for e in ds for r in e["reasons"]]
        hosts = sorted({d.split(", ")[-1] for e in ds for d in e["details"] if ", " in d})
        if not ds:
            catalog = any(svc_by_key[e["key"]]["kind"] == "catalog" for e in svcs)
            layer = "catalog" if catalog else "storage"
            hosts = sorted({h for e in svcs for h in svc_by_key[e["key"]].get("hosts", [])})
        elif reasons and all(r == "download_failed" for r in reasons) and len(hosts) == 1:
            layer = "storage"
        elif len(ds) >= 0.8 * len(rated):
            layer = "catalog"
        elif len(ds) >= 2:
            layer = "delivery"
        else:
            layer = "dataset"
        out.append({
            "id": inc["start"].replace(":", "").replace("-", "") + "-" + parts[0]["key"],
            "start": inc["start"],
            "end": end,
            "ongoing": ongoing,
            "duration_min": round(minutes(parse_iso(end) if end else now, parse_iso(inc["start"])), 1),
            "severity": "bad" if any(e["severity"] == "bad" for e in parts) else "warn",
            "layer": layer,
            **({"hosts": hosts} if layer == "storage" else {}),
            **({"services": [{k: e[k] for k in ("key", "start", "end", "severity", "checks", "details")}
                             for e in svcs]} if svcs else {}),
            "datasets": [{**{k: e[k] for k in ("key", "start", "end", "severity", "checks", "reasons", "details")},
                          **({"period": e["period"]} if e["period"] else {}),
                          **({"backfill": e["backfill"]} if e.get("backfill") else {})} for e in ds],
        })
    return {"generated": iso(now), "check_interval_min": 15, "incidents": sorted(out, key=lambda i: i["start"], reverse=True)}


def parse_ref(s):
    """Reference time (UTC) of a CSV value. Same rules as parseRef in src/rules.mjs."""
    s = s.strip()
    for fmt in ("%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y%m%d%H%M"):
        try:
            return dt.datetime.strptime(s[:16], fmt).replace(tzinfo=UTC)
        except ValueError:
            pass
    return None


def station_items(api, collection):
    """All station items of a collection (one search request, at most 100 items)."""
    return search(api, {"collections": [collection], "limit": 100})


def get_item(api, collection, item_id):
    url = f"{api.rstrip('/')}/collections/{collection}/items/{item_id}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT_S) as r:
        return json.load(r)


def now_asset(feature, suffix):
    """The station's *_<suffix>.csv asset (dict) or None."""
    for name, a in (feature or {}).get("assets", {}).items():
        if name.endswith(f"_{suffix}.csv"):
            return a
    return None


def asset_updated(a):
    v = a and (a.get("updated") or a.get("created"))
    return parse_iso(v) if v else None


def latency_from_station_csv(api, item_cfg, now):
    """(newest reference_timestamp, availability, station coverage or None) of a station's *_now.csv.

    station "latest": the most recently updated station; with source.aggregate "median" the station
    with the median latency among all current stations.

    Availability is the "updated" time of the asset on the STAC API. The file's Last-Modified is not
    reliable for every collection: pollen files are rewritten between updates without new data, which
    made the latency look up to 50 minutes longer than it was.
    """
    src = item_cfg["source"]
    coll = item_cfg["collection"]
    short = coll.replace("ch.meteoschweiz.", "")
    suffix = src.get("suffix", "t_now")
    station = src["station"]
    feats = station_items(api, coll) if station == "latest" or src.get("coverage") else None

    coverage = None
    if src.get("coverage"):
        limit = item_cfg["interval_min"] + item_cfg["warn_max_min"]
        with_file = [(f, asset_updated(now_asset(f, suffix))) for f in feats if now_asset(f, suffix)]
        stale = sorted((f["properties"].get("title") or f["id"].upper()) for f, u in with_file
                       if not u or minutes(now, u) > limit)
        coverage = {"total": len(with_file), "ok": len(with_file) - len(stale), "stale": stale}

    def measure_station(feature):
        sid = feature["id"]
        url = f"{FILES}/{coll}/{sid}/{short}_{sid}_{suffix}.csv"
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT_S) as r:
            lm = r.headers.get("Last-Modified")
            text = r.read().decode("utf-8", errors="replace")
        lines = [l for l in text.splitlines() if l.strip()]
        i = lines[0].split(";").index("reference_timestamp")
        refs = [parse_ref(l.split(";")[i]) for l in lines[1:] if len(l.split(";")) > i]
        refs = [r for r in refs if r]
        ref = max(refs) if refs else None
        available = asset_updated(now_asset(feature, suffix))
        modified = email.utils.parsedate_to_datetime(lm).astimezone(UTC) if lm else None
        if not available:
            return ref, modified
        # The CDN keeps some files for up to two hours (pollen: Cache-Control max-age=7200), so the copy
        # we get can be older than the update on the STAC API. Then the newest reference time is not in
        # our copy: estimate it as the start of the interval in which the update happened.
        if modified and (available - modified).total_seconds() > 60:
            step = item_cfg["interval_min"] * 60
            estimate = dt.datetime.fromtimestamp(available.timestamp() // step * step, UTC)
            if not ref or estimate > ref:
                ref = estimate
        return ref, available

    if station != "latest":
        ref, available = measure_station(get_item(api, coll, station))
        return ref, available, coverage

    cands = [f for f in feats if asset_updated(now_asset(f, suffix))]
    if not cands:
        return None, None, coverage
    if src.get("aggregate") != "median":
        ref, available = measure_station(max(cands, key=lambda f: asset_updated(now_asset(f, suffix))))
        return ref, available, coverage

    # median over the current stations: one late station does not make the whole dataset late
    # (it shows up in the station coverage instead)
    limit = item_cfg["interval_min"] + item_cfg["warn_max_min"]
    current = [f for f in cands if minutes(now, asset_updated(now_asset(f, suffix))) <= limit] or cands
    measured = []
    for f in current:
        try:
            ref, available = measure_station(f)
        except Exception as e:  # one unreadable station file does not stop the measurement
            print(f"warning: {item_cfg['key']}/{f['id']}: {e}", file=sys.stderr)
            continue
        if ref and available:
            measured.append((minutes(available, ref), ref, available))
    if not measured:
        return None, None, coverage
    measured.sort(key=lambda m: m[0])
    _, ref, available = measured[(len(measured) - 1) // 2]
    return ref, available, coverage


def pause_end(item_cfg, now):
    """Start of the first month after the most recent seasonal break (None without a break)."""
    months = set(item_cfg.get("season", {}).get("pause_months", []))
    if not months:
        return None
    y, m = now.year, now.month
    for _ in range(12):
        prev = 12 if m == 1 else m - 1
        if m not in months and prev in months:
            return dt.datetime(y, m, 1, tzinfo=UTC)
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return None


def classify(item_cfg, now, updated=None, ref=None, available=None, run=None):
    """Return (status, measured minutes). status: ok, warn, bad, pause, static.
    An incomplete run (run["complete"] false) counts as delayed at most: most of its files are there.
    Same rules as classify in src/rules.mjs; shared test cases in tests/cases.json."""
    okm, warnm = item_cfg["ok_max_min"], item_cfg["warn_max_min"]
    if okm is None:
        return "static", None
    if now.month in item_cfg.get("season", {}).get("pause_months", []):
        # seasonal break (e.g. phenology in winter): measured, but not rated and not counted
        return "pause", (max(0.0, minutes(now, updated)) if updated else None)
    if item_cfg["metric"] == "age":
        if not updated:
            return "bad", None
        age = max(0.0, minutes(now, updated))
        # after a seasonal break, the expected interval runs from the end of the break
        start = pause_end(item_cfg, now)
        rated = min(age, minutes(now, start)) if start and updated < start else age
        return ("ok" if rated <= okm else "warn" if rated <= warnm else "bad"), age
    if not ref or not available:
        return "bad", None
    lat = max(0.0, minutes(available, ref))
    if minutes(now, ref) > item_cfg["interval_min"] + warnm:
        return "bad", lat  # no new data
    if run and not run["complete"] and lat > okm:
        return "warn", lat
    return ("ok" if lat <= okm else "warn" if lat <= warnm else "bad"), lat


def split_incidents(path, incidents):
    """Separate incidents that the grouping by time joined although they are different events (e.g. an
    outage of the STAC API and climate analyses waiting for input data, 17 Dec 2026).

    incident-notes.json lists them under `incidents`: {incident, split: [{id, keys}]}. The datasets and
    services in `keys` move to an incident of their own with the given `id`; the rest keeps its id. Applying
    it again changes nothing. Returns the incidents, newest first."""
    data = load(path) if path and os.path.exists(path) else {}
    splits = {n["incident"]: n["split"] for n in (data.get("incidents", []) if isinstance(data, dict) else []) if n.get("split")}
    out = []

    def part_of(inc, new_id, ds, svcs):
        parts = ds + svcs
        start = min(p["start"] for p in parts)
        ongoing = any(p["end"] is None for p in parts)
        end = None if ongoing else max(p["end"] for p in parts)
        x = {k: v for k, v in inc.items() if k not in ("services", *PERIOD_FIELDS)}
        x.update({"id": new_id, "start": start, "end": end, "ongoing": ongoing,
                  "severity": "bad" if any(p["severity"] == "bad" for p in parts) else "warn",
                  **({"services": svcs} if svcs else {}), "datasets": ds})
        if end:
            x["duration_min"] = round(minutes(parse_iso(end), parse_iso(start)), 1)
        else:  # still running: the common «now» follows from the duration of the whole incident
            x["duration_min"] = round(inc["duration_min"] - minutes(parse_iso(start), parse_iso(inc["start"])), 1)
        if x["layer"] in ("delivery", "dataset") and ds:
            x["layer"] = "delivery" if len(ds) >= 2 else "dataset"
        # the period follows from the parts, as in set_periods (archived incidents have theirs already)
        if any("data_from" in p or "data_until" in p for p in ds):
            a = min(p.get("data_from") or p["start"] for p in parts)
            b = None if ongoing else max(p.get("data_until") or p["end"] for p in parts)
            x.update({"data_from": a, "data_until": b,
                      "data_duration_min": minutes(parse_iso(b), parse_iso(a)) if b else x["duration_min"]})
        return x

    for inc in incidents:
        ds, svcs = inc["datasets"], inc.get("services", [])
        cut = False
        for sp in splits.get(inc["id"], []):
            take = [[p for p in ps if p["key"] in sp["keys"]] for ps in (ds, svcs)]
            rest = [[p for p in ps if p["key"] not in sp["keys"]] for ps in (ds, svcs)]
            if not any(take) or not any(rest):
                continue
            out.append(part_of(inc, sp["id"], *take))
            ds, svcs = rest
            cut = True
        out.append(part_of(inc, inc["id"], ds, svcs) if cut else inc)
    return sorted(out, key=lambda x: x["start"], reverse=True)


def apply_incident_notes(path, incidents):
    """Attach notes written by hand (e.g. the known cause) to the datasets of incidents.

    incident-notes.json lists entries {incident, key, text}: `incident` is the incident id
    (also the deep link #incident-<id>), `key` the dataset, `text` the note per language
    (de/fr/it/en; missing languages fall back to en). Optional `from` and `until`: when the data were due
    and there again, where the monitor could not record it (see set_periods). Also applied
    to archived incidents, so the entries stay in the file.

    `key` can also be a service (svc-*): the note goes to its outage in the incident. With `from` and
    `until`, an outage the monitor did not record is added to the incident, marked `manual`. The incident
    then takes its severity if that is worse, as with an outage the monitor recorded.

    `details` replaces the details of a dataset that were measured wrongly (e.g. ["50/200"] files).

    Texts for the incident as a whole are listed under `incidents`: {incident, title, summary, cause, note},
    each per language. The page forms title and summary itself where they are missing."""
    if not path or not os.path.exists(path):
        return
    data = load(path)
    notes = {(n["incident"], n["key"]): n for n in (data.get("items", []) if isinstance(data, dict) else [])}
    texts = {n["incident"]: n for n in (data.get("incidents", []) if isinstance(data, dict) else [])}
    for inc in incidents:
        inc.update({k: v for k, v in texts.get(inc["id"], {}).items() if k in INCIDENT_TEXTS})
        for d in inc["datasets"]:
            n = notes.get((inc["id"], d["key"]), {})
            if n.get("text"):
                d["note"] = n["text"]
            if n.get("details"):
                d["details"] = n["details"]
            times = {k: n[k] for k in ("from", "until") if n.get(k)}
            if times:
                d["by_hand"] = times
        for (inc_id, key), n in notes.items():
            if inc_id != inc["id"] or not key.startswith("svc-"):
                continue
            s = next((s for s in inc.get("services", []) if s["key"] == key), None)
            if s is None:
                if not (n.get("from") and n.get("until")):
                    continue
                s = {"key": key, "start": n["from"], "end": n["until"], "severity": n.get("severity", "bad"),
                     "checks": 0, "details": [], "manual": True}
                inc.setdefault("services", []).append(s)
                if s["severity"] == "bad":
                    inc["severity"] = "bad"
            if n.get("text"):
                s["note"] = n["text"]


def apply_corrections(cfg, path, history, history_items):
    """Overwrite history entries that were measured wrongly, and recount their checks.

    corrections.json lists entries {key, checked, status, value_min} for one check, or
    {key, from, until, status} for all checks of a dataset in a period (from inclusive, until
    exclusive; e.g. a pause set up after the fact). Status "unknown" excludes a check (start-up
    effects, wrong measurements without a true value): it counts neither for the availability, nor for
    incidents, nor for the key figures; "pause" likewise. Applying them is idempotent, so the file can
    stay in the repository until its entries have left the history."""
    if not path or not os.path.exists(path):
        return
    data = load(path)
    entries = data.get("items", []) if isinstance(data, dict) else []
    fixes = {(c["key"], c["checked"]): c for c in entries if "checked" in c}
    ranges = [c for c in entries if "from" in c and "until" in c]

    def fix_for(r):
        fix = fixes.get((r.get("key"), r.get("checked")))
        if fix:
            return fix
        return next((c for c in ranges if c["key"] == r.get("key")
                     and parse_iso(c["from"]) <= parse_iso(r["checked"]) < parse_iso(c["until"])), None)

    touched = set()
    for r in history_items:
        fix = fix_for(r)
        if not fix:
            continue
        value = fix["value_min"] if "value_min" in fix else r["value_min"]  # a period keeps the measured value
        if (r["status"], r["value_min"]) != (fix["status"], value):
            r["status"], r["value_min"] = fix["status"], value
            touched.add(r["checked"])
    if not touched:
        return
    realtime = {c["key"] for c in cfg["items"] if c.get("realtime")}
    for h in history:
        if h["checked"] not in touched:
            continue
        rs = [r for r in history_items if r["checked"] == h["checked"] and r["status"] in ("ok", "warn", "bad")]
        h["monitored_total"] = len(rs)
        h["monitored_ok"] = sum(r["status"] == "ok" for r in rs)
        h["realtime_total"] = sum(r["key"] in realtime for r in rs)
        h["realtime_ok"] = sum(r["status"] == "ok" and r["key"] in realtime for r in rs)
    print(f"corrections applied to {len(touched)} checks")


DOCS = "https://opendatadocs.meteoswiss.ch"
API_VERSION = 1


def rated(entries):
    """Entries with an availability: rated datasets (thresholds set) and services."""
    return [c for c in entries if c.get("ok_max_min") is not None or c.get("kind")]


def outage_count(checks, start, now):
    """Number of outages of a service: runs of consecutive bad checks starting in [start, now)."""
    n, prev = 0, None
    for ts, status in checks:
        if status == "bad" and prev != "bad" and start <= ts < now:
            n += 1
        if status != "unknown":
            prev = status
    return n


def availability(cfg, history_items, incidents, now, days=30, cap_min=60, start=None, entries=None):
    """Time-based availability per rated dataset over the last `days` days (or from `start` to `now`).

    Each check stands for the time until the next check, at most `cap_min` minutes; longer gaps
    (the scheduled check did not run) count as unknown, not as available. Paused periods are
    left out. available = time up to date / observed time; incl. delayed also counts
    delayed time. Targets are not set yet (planned for Q1 2027 from the measured values); an item
    with `availability_target_pct` gets target_pct and meets_target.

    Checks with status unknown (error of the monitor, or excluded by a correction) count as unknown
    for their time. `entries`: cfg["items"] by default; cfg["services"] for the service availability,
    whose «incidents» are its outages (runs of down checks)."""
    entries = cfg["items"] if entries is None else entries
    if start is None:
        start = now - dt.timedelta(days=days)
    else:
        days = round((now - start).total_seconds() / 86400)
    by_key = {}
    for r in history_items:
        if r["status"] in ("ok", "warn", "bad", "pause", "unknown"):
            ts = parse_iso(r["checked"])
            if start <= ts < now:
                by_key.setdefault(r["key"], []).append((ts, r["status"]))
    out = {}
    for c in rated(entries):
        if c["key"] not in by_key:
            continue
        checks = sorted(by_key[c["key"]])
        mins = {"ok": 0.0, "warn": 0.0, "bad": 0.0, "pause": 0.0, "unknown": 0.0}
        for i, (ts, status) in enumerate(checks):
            span = minutes(checks[i + 1][0] if i + 1 < len(checks) else now, ts)
            mins[status] += min(span, cap_min)
            mins["unknown"] += max(0.0, span - cap_min)
        observed = mins["ok"] + mins["warn"] + mins["bad"]
        if not observed:
            continue
        target = c.get("availability_target_pct")
        # rounded down, so that 100 % means no downtime at all
        floor2 = lambda v: math.floor(v * 100) / 100
        pct = floor2(100 * mins["ok"] / observed)
        out[c["key"]] = {
            "days": days,
            # first check that says something; unknown checks at the start only add unknown time
            "since": iso(next((ts for ts, st in checks if st != "unknown"), checks[0][0])),
            "observed_h": round(observed / 60, 1),
            "available_pct": pct,
            "available_incl_delayed_pct": floor2(100 * (mins["ok"] + mins["warn"]) / observed),
            "downtime_min": round(mins["bad"]),
            "delayed_min": round(mins["warn"]),
            "unknown_h": round(mins["unknown"] / 60, 1),
            # exact minutes, so that months can be added up to a year (availability_year)
            "minutes": {k: round(mins[k], 2) for k in ("ok", "warn", "bad", "pause", "unknown")},
            "incidents": outage_count(checks, start, now) if c.get("kind") else
                         sum(1 for x in incidents
                             if start <= parse_iso(x["start"]) < now and any(d["key"] == c["key"] for d in x["datasets"])),
            **({"target_pct": target, "meets_target": pct >= target} if target is not None else {}),
        }
    return out


def month_start(t):
    return t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_minutes(a):
    """Minutes up to date, delayed, down and unknown of a monthly availability entry. Archives
    written before the minutes were recorded (2026-11, 2026-12) only hold rounded values; the
    minutes are then derived from them (to about 6 minutes) and marked approximate."""
    if "minutes" in a:
        return a["minutes"], False
    bad, warn = a["downtime_min"], a["delayed_min"]
    return {"ok": max(0.0, a["observed_h"] * 60 - bad - warn), "warn": warn, "bad": bad}, True


def availability_year(cfg, history_items, incidents, now, archive_dir=None, cap_min=60, entries=None,
                      section="datasets"):
    """Availability per rated dataset from 1 January of the current year (UTC) until now.

    Months that are over come from the monthly archive (availability/YYYY-MM.json, so corrections
    made with --rearchive count); a month not archived (yet) is computed from the history as long as
    it still holds it; the current month always comes from the history. Months for which neither is
    available are listed in months_missing. All time since the dataset's first check that is
    neither observed nor paused counts as unknown (unknown_h), including such missing months and
    periods before the history starts within a month. `entries` and `section` (key in the archive
    file): cfg["items"] / "datasets" by default, cfg["services"] / "services" for the services."""
    entries = cfg["items"] if entries is None else entries
    year = now.year
    start_year = dt.datetime(year, 1, 1, tzinfo=UTC)
    first_hist = min((parse_iso(r["checked"]) for r in history_items), default=None)
    sums, since, approx, n_inc = {}, {}, set(), {}
    months_missing = []
    month = start_year
    while month < now:
        end = min(month_start(month + dt.timedelta(days=32)), now)
        name = month.strftime("%Y-%m")
        path = os.path.join(archive_dir, "availability", name + ".json") if archive_dir else None
        per_key = None
        doc = load(path) if end < now and path else None
        if isinstance(doc, dict) and doc.get(section):
            per_key = {k: (*month_minutes(a), a.get("since"), a.get("incidents", 0))
                       for k, a in doc[section].items()}
        elif isinstance(doc, dict) and doc.get("datasets"):
            per_key = {}  # archived before this section existed: not missing, but nothing to add
        elif first_hist and first_hist < end:
            per_key = {k: (a["minutes"], False, a["since"], a["incidents"])
                       for k, a in availability(cfg, history_items, incidents, end, cap_min=cap_min, start=month,
                                                entries=entries).items()}
        if per_key is None:
            if sums:  # months before monitoring started are not missing
                months_missing.append(name)
        for k, (mins, is_approx, first, inc) in (per_key or {}).items():
            acc = sums.setdefault(k, {"ok": 0.0, "warn": 0.0, "bad": 0.0, "pause": 0.0})
            for x in acc:
                acc[x] += mins.get(x, 0.0)
            if first and k not in since:
                since[k] = first
            n_inc[k] = n_inc.get(k, 0) + inc
            if is_approx:
                approx.add(k)
        month = end
    floor2 = lambda v: math.floor(v * 100) / 100
    out = {}
    for c in rated(entries):
        k = c["key"]
        mins = sums.get(k)
        observed = mins and mins["ok"] + mins["warn"] + mins["bad"]
        if not observed:
            continue
        pct = floor2(100 * mins["ok"] / observed)
        target = c.get("availability_target_pct")
        span = minutes(now, parse_iso(since[k])) if since.get(k) else observed + mins["pause"]
        mins = {**mins, "unknown": max(0.0, span - observed - mins["pause"])}
        out[k] = {
            "year": year,
            "since": since.get(k),
            "observed_h": round(observed / 60, 1),
            "available_pct": pct,
            "available_incl_delayed_pct": floor2(100 * (mins["ok"] + mins["warn"]) / observed),
            "downtime_min": round(mins["bad"]),
            "delayed_min": round(mins["warn"]),
            "unknown_h": round(mins["unknown"] / 60, 1),
            "minutes": {x: round(v, 2) for x, v in mins.items()},
            "incidents": n_inc.get(k, 0),
            **({"months_missing": months_missing} if months_missing else {}),
            **({"approximate": True} if k in approx else {}),
            **({"target_pct": target, "meets_target": pct >= target} if target is not None else {}),
        }
    return out


def archive_month(cfg, history, history_items, incidents, now, archive_dir, cap_min=60, month=None):
    """Archive the previous calendar month (UTC) once, for later analysis.

    With `month` ("YYYY-MM", e.g. after corrections), that month is computed again and its files are
    overwritten, but only if the history still reaches back as far as the archived version did.

    Writes availability/YYYY-MM.json (availability per rated dataset, computed as on the page but for
    the calendar month, and the incidents that started in it) and history/YYYY-MM.json.gz (the raw
    checks). Does nothing if the file exists or the history holds no check of that month. `complete`
    is false if the history does not reach back to the start of the month (e.g. monitoring started
    later or the history was shorter). Returns the path written, or None."""
    if month:
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise ValueError(f"--rearchive: month {month!r} is not YYYY-MM")
        start = dt.datetime.strptime(month + "-01", "%Y-%m-%d").replace(tzinfo=UTC)
        end = month_start(start + dt.timedelta(days=32))
        if end > month_start(now):
            raise ValueError(f"--rearchive: month {month} is not over yet")
    else:
        end = month_start(now)
        start = month_start(end - dt.timedelta(days=1))
    name = start.strftime("%Y-%m")
    path = os.path.join(archive_dir, "availability", name + ".json")
    if os.path.exists(path) and not month:
        return None
    in_month = lambda r: start <= parse_iso(r["checked"]) < end
    items = [r for r in history_items if in_month(r)]
    if not items:
        if month:
            raise ValueError(f"--rearchive: the history holds no check of {month} any more")
        return None
    if month and os.path.exists(path):
        old_first = load(path).get("first_check")
        if old_first and min(r["checked"] for r in items) > old_first:
            raise ValueError(f"--rearchive: the history starts at {min(r['checked'] for r in items)}, "
                             f"later than the archived {old_first}; {name} is left as it is")
    checks = sorted({r["checked"] for r in items})
    avail = availability(cfg, items, incidents, end, cap_min=cap_min, start=start)
    svc = availability(cfg, items, incidents, end, cap_min=cap_min, start=start, entries=cfg.get("services", []))
    doc = {
        "month": name,
        "start": iso(start),
        "end": iso(end),
        "generated": iso(now),
        **({"recomputed": True} if month else {}),
        "first_check": checks[0],
        "last_check": checks[-1],
        "checks": len(checks),
        "complete": parse_iso(checks[0]) <= start + dt.timedelta(minutes=cap_min),
        "method": "time-weighted: each check counts until the next one, at most %d min; longer gaps are "
                  "unknown; paused periods left out; percentages rounded down" % cap_min,
        "datasets": {c["key"]: {"name": c.get("name"), "group": c.get("group"), "collection": c.get("collection"),
                                "realtime": bool(c.get("realtime")), "show_availability": bool(c.get("show_availability")),
                                **avail[c["key"]]}
                     for c in cfg["items"] if c["key"] in avail},
        "services": {s["key"]: {"name": s.get("name"), "kind": s["kind"], **svc[s["key"]]}
                     for s in cfg.get("services", []) if s["key"] in svc},
        "incidents": sorted((x for x in incidents if start <= parse_iso(x["start"]) < end), key=lambda x: x["start"]),
    }
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    raw = {"month": name, "history": [r for r in history if in_month(r)], "history_items": items}
    os.makedirs(os.path.join(archive_dir, "history"), exist_ok=True)
    with open(os.path.join(archive_dir, "history", name + ".json.gz"), "wb") as f:
        with gzip.GzipFile(filename=name + ".json", mode="wb", fileobj=f, mtime=0) as g:
            g.write(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return path


def services_doc(cfg, services, checked, avail, year):
    """services.json (and «services» in api/v1/status.json): the latest service check with names and
    the service availability over 30 days and the current year."""
    by_key = {s["key"]: s for s in services}
    out = []
    for s in cfg.get("services", []):
        r = by_key.get(s["key"], {"key": s["key"], "status": "unknown"})
        out.append({**r, "component_status": component_status(r.get("status")),
                    "name": s.get("name"), "kind": s["kind"], "hosts": s.get("hosts", []),
                    **({"availability": avail[s["key"]]} if s["key"] in avail else {}),
                    **({"availability_year": year[s["key"]]} if s["key"] in year else {})})
    return {"checked": checked, "services": out}


# Status vocabulary of common status pages and monitoring tools (component status), next to the own
# values ok / warn / bad. Datasets and services: one value per status; groups and overall: «bad» is a
# majorOutage only when every rated dataset is down, otherwise a partialOutage.
COMPONENT_STATUS = {"ok": "operational", "warn": "degradedPerformance", "bad": "majorOutage",
                    "pause": "underMaintenance"}


def component_status(status, rated=None):
    """Component status for an own status; `rated` (list of own statuses) for groups and overall."""
    if status == "bad" and rated is not None and not all(s == "bad" for s in rated):
        return "partialOutage"
    return COMPONENT_STATUS.get(status)


def incident_component_status(x):
    """Component status of an incident: delayed = degradedPerformance; down = majorOutage when the
    whole catalog failed, otherwise partialOutage."""
    if x["severity"] == "warn":
        return "degradedPerformance"
    return "majorOutage" if x.get("layer") == "catalog" else "partialOutage"


def archived_items(archive_dir, since):
    """Checks per dataset (history_items) of the archived months that end after `since`."""
    out = []
    if not archive_dir:
        return out
    folder = os.path.join(archive_dir, "history")
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json.gz"):
            continue
        try:
            start = dt.datetime.strptime(name[:7], "%Y-%m").replace(tzinfo=UTC)
        except ValueError:
            continue
        end = (start + dt.timedelta(days=32)).replace(day=1)
        if end <= since:
            continue
        with gzip.open(os.path.join(folder, name), "rt", encoding="utf-8") as f:
            out += json.load(f).get("history_items", [])
    return out


def daily_summary(history_items, now, archive_dir=None, days=DAILY_DAYS):
    """daily.json: per day (UTC) of the last `days` days the number of checks and per dataset (and
    service svc-*) the checks [ok, warn, bad, other] (other: pause, unknown). Days without any check
    are left out. first_check: the earliest check known, before it the page shows «before monitoring
    started»."""
    since = (now - dt.timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    seen = set()
    first = None
    by_day = {}
    slot = {"ok": 0, "warn": 1, "bad": 2}
    for r in archived_items(archive_dir, since) + list(history_items):
        if "key" not in r:
            continue
        k = (r["checked"], r["key"])
        if k in seen:
            continue
        seen.add(k)
        first = r["checked"] if first is None or r["checked"] < first else first
        t = parse_iso(r["checked"])
        if t < since:
            continue
        d = by_day.setdefault(t.strftime("%Y-%m-%d"), {"checks": set(), "items": {}})
        d["checks"].add(r["checked"])
        d["items"].setdefault(r["key"], [0, 0, 0, 0])[slot.get(r["status"], 3)] += 1
    return {
        "generated": iso(now),
        "days": days,
        "first_check": first,
        "daily": [{"day": day, "checks": len(v["checks"]), "items": v["items"]} for day, v in sorted(by_day.items())],
    }


def incident_history(archive_dir, incidents, history_items):
    """All incidents known, newest first: the archived months (incidents started in the month) up to
    the start of the current history, then the incidents built from the history. An incident of the
    history that overlaps a kept archived one of the same dataset (cut off by the retention) is left out."""
    cutoff = min((r["checked"] for r in history_items), default=None)
    archived = []
    folder = os.path.join(archive_dir, "availability") if archive_dir else None
    if folder and os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                archived += json.load(f).get("incidents", [])
    kept = [x for x in archived if cutoff is None or x["start"] < cutoff]
    ids = {x["id"] for x in kept}

    def overlaps(a, b):
        a_end, b_end = a["end"] or "9999", b["end"] or "9999"
        parts = lambda x: {d["key"] for d in x["datasets"] + x.get("services", [])}
        keys = parts(a) & parts(b)
        return keys and a["start"] < b_end and b["start"] < a_end

    current = [x for x in incidents if x["id"] not in ids and not any(overlaps(x, k) for k in kept)]
    return sorted(kept + current, key=lambda x: x["start"], reverse=True)


def api_status(cfg, rows, history, history_items, now, checked, avail=None):
    """Public status document (api/v1/status.json): the latest check with names, links and targets,
    plus the share of checks with status ok per item over the last 24 hours and 30 days."""
    by_key = {c["key"]: c for c in cfg["items"]}
    # absolute links on GitHub Pages (owner.github.io/repo/), relative ones elsewhere
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    base = f"https://{repo.split('/')[0].lower()}.github.io/{repo.split('/')[1]}/" if "/" in repo else "../../"

    def share(key, hours):
        rs = [r for r in history_items if r["key"] == key and r["status"] not in ("pause", "unknown")
              and (now - parse_iso(r["checked"])).total_seconds() <= hours * 3600]
        return round(100 * sum(r["status"] == "ok" for r in rs) / len(rs), 1) if rs else None

    items = []
    for r in rows:
        c = by_key[r["key"]]
        rated = r["status"] not in ("static", "pause")
        item = {
            "key": c["key"],
            "name": c["name"],
            "group": c["group"],
            "collection": c["collection"],
            "documentation": (DOCS + c["doc"]) if c.get("doc") else None,
            "realtime": bool(c.get("realtime")),
            "metric": c["metric"],
            "interval": c.get("interval"),
            "status": r["status"],
            "component_status": component_status(r["status"]),
            "value_min": r["value_min"],
            "target_min": c.get("ok_max_min"),
            "limit_min": c.get("warn_max_min"),
            # latency: reference time of the newest data and when it became available;
            # age: when the newest files were published (not the time the data refer to)
            "reference_time": iso(r["ref_time"]),
            "published": iso(r["available"] if c["metric"] == "latency" else r["updated"]),
            "ok_share_24h_pct": share(c["key"], 24) if rated else None,
            "ok_share_30d_pct": share(c["key"], 24 * 30) if rated else None,
        }
        if (avail or {}).get(c["key"]):
            item["availability_30d"] = avail[c["key"]]
        if r.get("availability_year"):
            item["availability_year"] = r["availability_year"]
        if r.get("model_run"):
            item["model_run"] = r["model_run"]
        if r.get("access"):
            item["access"] = r["access"]
        if "stations_total" in r:
            item["stations"] = {"total": r["stations_total"], "ok": r["stations_ok"], "not_up_to_date": r["stations_stale"]}
        items.append(item)

    rated = [i for i in items if i["status"] in ("ok", "warn", "bad")]
    worst = lambda xs: "bad" if any(x["status"] == "bad" for x in xs) else "warn" if any(x["status"] == "warn" for x in xs) else "ok"
    groups = []
    for g in sorted({i["group"] for i in items}):
        gi = [i for i in rated if i["group"] == g]
        if gi:
            groups.append({"group": g, "status": worst(gi),
                           "component_status": component_status(worst(gi), [i["status"] for i in gi]),
                           "total": len(gi), "ok": sum(i["status"] == "ok" for i in gi)})
    rt = [i for i in rated if i["realtime"]]
    last = history[-1] if history else {}
    month = [h for h in history if (now - parse_iso(h["checked"])).days < 30 and h.get("monitored_total")]
    return {
        "api_version": API_VERSION,
        "checked": checked,
        "status": worst(rated),
        "component_status": component_status(worst(rated), [i["status"] for i in rated]),
        "summary": {
            "monitored": {"total": len(rated), "ok": sum(i["status"] == "ok" for i in rated)},
            "realtime": {"total": len(rt), "ok": sum(i["status"] == "ok" for i in rt)},
            "all_ok_share_30d_pct": round(100 * sum(h["monitored_ok"] == h["monitored_total"] for h in month) / len(month), 1) if month else None,
        },
        "groups": groups,
        "items": items,
        "links": {
            "page": base,
            "history": base + "data/history.json",
            "history_items": base + "data/history_items.json",
            "daily": base + "data/daily.json",
            "incidents_history": base + "data/incidents_history.json",
            "stac_api": cfg.get("stac_api", "https://data.geo.admin.ch/api/stac/v1"),
        },
    }


def measure_item(api, c, now):
    """Measures one configured item on the STAC API (network). Returns the measured values:
    updated (age), ref / available (latency), run (model runs), coverage (stations), model_run."""
    m = {}
    if c["metric"] == "age":
        if c.get("source", {}).get("kind") == "newest_asset":
            m["updated"] = newest_asset_time(api, c["collection"])
        else:
            f = newest_filled_item(api, c["collection"])
            m["updated"] = parse_iso(f["properties"]["updated"]) if f else None
            # forecast models: the run the newest files belong to
            m["model_run"] = (f or {}).get("properties", {}).get("forecast:reference_datetime")
            if c.get("run_check") and m["model_run"]:
                try:
                    m["run"] = run_completeness(api, c, parse_iso(m["model_run"]), now)
                except Exception as e:  # the age is rated without it
                    print(f"warning: {c['key']}: run check: {e}", file=sys.stderr)
    elif c["source"]["kind"] == "asset_name":
        m["ref"], m["available"], m["run"] = latency_from_assets(api, c, now)
    elif c["source"]["kind"] == "station_now_csv":
        m["ref"], m["available"], m["coverage"] = latency_from_station_csv(api, c, now)
    return m


def newest_access(api, c, ref):
    """Download test of the newest file of an item (network), or None if there is nothing to test."""
    url = newest_file(api, c)
    if url:
        return check_access(url)
    if c.get("source", {}).get("kind") == "station_now_csv" and ref:
        # the measurement has already downloaded the station file
        return {"ok": True, "host": urllib.parse.urlsplit(FILES).hostname, "http_status": 200}
    return None


# A failed measurement is repeated once after RETRY_S seconds: a single failed request is not an outage
# (false alarms on 18 and 20 Dec 2026). After MAX_FAILED_RETRIES datasets that failed twice the STAC API
# itself is down; no more repeats then, so that the check stays within the time limit of the workflow.
RETRY_S = 10
MAX_FAILED_RETRIES = 2


def error_name(e):
    """Short name of an error for `detail`, with the status code of HTTP errors («HTTP 503»)."""
    return f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__


def check_item(api, c, now, retry_s=None):
    """One check of one configured item: measure, rate, test the download and give the reason of a
    failure. Returns (row of status.json, name of the measurement error or None, its origin: "service",
    "monitor" or None). An error of the monitor itself makes the check "unknown" (reason monitor_error);
    an error of the STAC API makes it down (reason check_failed), with `retry_s` only if the
    measurement fails again after that many seconds."""
    m, error, origin = {}, None, None
    for attempt in range(1 if retry_s is None else 2):
        try:
            m, error, origin = measure_item(api, c, now), None, None
            break
        except Exception as e:  # network or format error for this item
            print(f"warning: {c['key']}: {e}", file=sys.stderr)
            error, origin = error_name(e), error_origin(e)
        if origin != "service":
            break
        if attempt == 0 and retry_s:
            time.sleep(retry_s)
    updated, ref, available = m.get("updated"), m.get("ref"), m.get("available")
    run, coverage, model_run = m.get("run"), m.get("coverage"), m.get("model_run")
    if origin == "monitor" and c.get("ok_max_min") is not None:
        # an error of the monitor says nothing about the data: the time counts as unknown, not as down
        row = {"key": c["key"], "collection": c["collection"], "group": c["group"], "metric": c["metric"],
               "updated": None, "ref_time": None, "available": None, "value_min": None, "status": "unknown",
               "checked": iso(now), "reason": "monitor_error", "detail": error}
        return row, error, origin
    status, value = classify(c, now, updated, ref, available, run)
    # forecast models: up to date, but the model run has gaps (parameters missing at its last horizon)
    if c["metric"] == "age" and run and not run["complete"] and status == "ok":
        status = "warn"

    # can users actually download the newest file? (catalog entries alone say nothing about storage)
    access = None
    if status in ("ok", "warn", "pause"):
        try:
            access = newest_access(api, c, ref)
        except Exception as e:
            print(f"warning: {c['key']}: access check: {e}", file=sys.stderr)
        if access and not access["ok"]:
            print(f"  {c['key']}: newest file not downloadable ({access.get('error')}, {access['host']})")
            if status != "pause":
                status = "bad"

    reason, detail = failure_reason(c, now, status, updated, ref, run, access, error)
    row = {"key": c["key"], "collection": c["collection"], "group": c["group"], "metric": c["metric"],
           "updated": iso(updated), "ref_time": iso(ref), "available": iso(available),
           "value_min": value, "status": status, "checked": iso(now),
           **({"run_files": run["files"], "run_files_expected": run["expected"], "run_complete": run["complete"]} if run else {}),
           **({"run_ref": run["ref"]} if run and run.get("ref") else {}),
           **({"stations_total": coverage["total"], "stations_ok": coverage["ok"], "stations_stale": coverage["stale"]} if coverage else {}),
           **({"model_run": model_run} if model_run else {}),
           **({"access": access} if access else {}),
           **({"reason": reason, "detail": detail} if reason else {})}
    return row, error, origin


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--corrections", help="JSON file with corrected history entries "
                    "(default: corrections.json next to the config, if present)")
    ap.add_argument("--rearchive", metavar="YYYY-MM", help="compute an archived month again and overwrite "
                    "it (e.g. after corrections); needs --archive and the month still in the history")
    ap.add_argument("--archive", help="directory for the monthly archive (availability and raw checks "
                    "of the previous calendar month, written once at the first check of a month)")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    api = cfg["stac_api"]
    os.makedirs(args.data, exist_ok=True)
    now = dt.datetime.now(UTC).replace(microsecond=0)
    checked = iso(now)

    rows, items, failures, failed_retries = [], [], 0, 0
    counts = {"realtime_total": 0, "realtime_ok": 0, "monitored_total": 0, "monitored_ok": 0}
    for c in cfg["items"]:
        repeat = failed_retries < MAX_FAILED_RETRIES
        row, error, origin = check_item(api, c, now, retry_s=RETRY_S if repeat else None)
        failed_retries += repeat and origin == "service"
        rows.append(row)
        failures += bool(error)
        status = row["status"]
        if status == "static":
            continue
        items.append({"checked": checked, "key": c["key"], "status": status, "value_min": row["value_min"],
                      # reference time of a failed latency check: tells when the data were due
                      **({"ref": row["ref_time"]} if status in ("warn", "bad") and row.get("ref_time") else {}),
                      **({"reason": row["reason"]} if row.get("reason") else {}),
                      **({"detail": row["detail"]} if row.get("detail") else {})})
        if status in ("pause", "unknown"):
            continue
        counts["monitored_total"] += 1
        counts["monitored_ok"] += status == "ok"
        if c.get("realtime"):
            counts["realtime_total"] += 1
            counts["realtime_ok"] += status == "ok"

    # service availability (catalog, S3 at CSCS), separate from the data availability above
    services = check_services(cfg, api, rows)
    for sv in services:
        print(f"  service {sv['key']}: {sv['status']}" + (f" ({sv['detail']})" if sv.get("detail") else ""))
    # Nothing worked: if even the reference outside MeteoSwiss and FSDI cannot be reached, the monitor
    # is offline (unknown, nothing written). Otherwise the STAC API is down, and that is written: the
    # services count as down, and so do all datasets, because users cannot get the data either.
    if failures == len(cfg["items"]) and any(sv["status"] == "unknown" for sv in services):
        sys.exit("monitor offline (STAC API and reference not reachable), nothing written")
    items += [{"checked": checked, "key": sv["key"], "status": sv["status"],
               **({"response_ms": sv["response_ms"]} if sv.get("response_ms") is not None else {}),
               **({"detail": sv["detail"]} if sv.get("detail") else {})} for sv in services]

    keep = lambda r: (now - parse_iso(r["checked"])).days < RETENTION_DAYS
    history = [r for r in load(os.path.join(args.data, "history.json")) if keep(r)]
    history.append({"checked": checked, **counts})
    history_items = [r for r in load(os.path.join(args.data, "history_items.json")) if keep(r) and "key" in r] + items

    corrections = args.corrections or os.path.join(os.path.dirname(os.path.abspath(args.config)), "corrections.json")
    apply_corrections(cfg, corrections, history, history_items)

    def dump(name, data, compact=False):
        with open(os.path.join(args.data, name), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, **({"separators": (",", ":")} if compact else {"indent": 1}))

    incidents = build_incidents(cfg, history_items, now, api=api)
    known, previous = {}, {}
    for name in ("incidents_history.json", "incidents.json"):
        doc = load(os.path.join(args.data, name))
        for x in doc.get("incidents", []) if isinstance(doc, dict) else []:
            previous.setdefault(x["id"], x)
            known.update({(d["key"], d["start"]): d["backfill"] for d in x["datasets"] if d.get("backfill")})
    keep_backfill(incidents["incidents"], known)
    notes = os.path.join(os.path.dirname(os.path.abspath(args.config)), "incident-notes.json")
    incidents["incidents"] = split_incidents(notes, incidents["incidents"])
    apply_incident_notes(notes, incidents["incidents"])
    set_periods(incidents["incidents"], now)
    avail = availability(cfg, history_items, incidents["incidents"], now)
    for row in rows:
        if row["key"] in avail:
            row["availability"] = avail[row["key"]]
    # the history covers more than 30 days (for the monthly archive); the public list stays at 30 days
    since = now - dt.timedelta(days=30)
    with_cs = lambda xs: [{**x, "component_status": incident_component_status(x)} for x in xs]
    dump("incidents.json", {**incidents, "incidents": with_cs([x for x in incidents["incidents"]
                                                               if x["ongoing"] or parse_iso(x["end"]) >= since])})
    if args.archive:
        written = archive_month(cfg, history, history_items, incidents["incidents"], now, args.archive)
        if written:
            print(f"archived {written}")
        if args.rearchive:
            # a refused recomputation must not stop the check: the archived month stays as it is
            try:
                written = archive_month(cfg, history, history_items, incidents["incidents"], now, args.archive,
                                        month=args.rearchive)
                print(f"archived again {written}")
            except ValueError as e:
                print(f"warning: {e}", file=sys.stderr)
    # after archiving, so that a month just archived (or archived again) is read from the archive
    year = availability_year(cfg, history_items, incidents["incidents"], now, archive_dir=args.archive)
    for row in rows:
        if row["key"] in year:
            row["availability_year"] = year[row["key"]]
    svc_avail = availability(cfg, history_items, incidents["incidents"], now, entries=cfg.get("services", []))
    svc_year = availability_year(cfg, history_items, incidents["incidents"], now, archive_dir=args.archive,
                                 entries=cfg.get("services", []), section="services")
    svc_doc = services_doc(cfg, services, checked, svc_avail, svc_year)
    dump("status.json", rows)
    dump("services.json", svc_doc)
    dump("api-status.json", {**api_status(cfg, rows, history, history_items, now, checked, avail),
                             "services": svc_doc["services"]})
    dump("history.json", history)
    dump("history_items.json", history_items, compact=True)
    # day view (30 and 90 days) and incident history: also from the archived months
    dump("daily.json", daily_summary(history_items, now, archive_dir=args.archive), compact=True)
    all_incidents = incident_history(args.archive, incidents["incidents"], history_items)
    known_ids = {x["id"] for x in all_incidents}
    all_incidents = sorted(all_incidents + [x for x in manual_incidents(notes) if x["id"] not in known_ids],
                           key=lambda x: x["start"], reverse=True)
    all_incidents = split_incidents(notes, all_incidents)  # archived before they were split
    # incidents that come from the archive get notes and times written after they were archived
    archived = [x for x in all_incidents if not any(x is y for y in incidents["incidents"])]
    keep_periods(archived, previous)
    apply_incident_notes(notes, archived)
    set_periods([x for x in archived if any("by_hand" in d for d in x["datasets"])
                 or any(s.get("manual") for s in x.get("services", []))], now)
    dump("incidents_history.json", {"generated": checked, "check_interval_min": incidents["check_interval_min"],
                                    "incidents": with_cs(all_incidents)})
    print(f"{checked}: real-time up to date {counts['realtime_ok']}/{counts['realtime_total']}, "
          f"monitored {counts['monitored_ok']}/{counts['monitored_total']}")
    for r in rows:
        if r["metric"] == "latency":
            print(f"  {r['key']}: latency {r['value_min']} min, ref {r['ref_time']}, {r['status']}")


if __name__ == "__main__":
    main()
