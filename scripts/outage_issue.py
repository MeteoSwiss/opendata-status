#!/usr/bin/env python3
"""Open GitHub issues for outages, and close them with end and duration once they are over.
Runs in .github/workflows/status.yml after the check (every 15 minutes).

Rules (one issue per outage):
  - STAC API, longer than STAC_MIN minutes (label `stac-api-outage`):
      - total: the check itself failed (nothing was written: the monitor was offline or crashed; a STAC
        API that is down is recorded as an incident of layer "catalog" since the service availability
        is measured), and the last successful check (history.json) is older than STAC_MIN minutes
      - incident of layer "catalog" (nearly all datasets fail) that lasts longer than STAC_MIN minutes
  - Real-time datasets (config.json: "realtime": true), longer than REALTIME_MIN minutes
    (label `realtime-outage`): every other incident in which a real-time dataset is down
    (status «ausgefallen», severity bad) for longer than REALTIME_MIN minutes

Durations count from the first check that found the failure. Each issue carries hidden markers with the
outage id and start, so that an outage gets only one issue, also when it has already ended
(e.g. found in the history after the fact: the issue is then opened and closed at once, as a record).

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY, CHECK_OUTCOME (success/failure/...), optional RUN_URL.
Use --dry-run to print what would be done without calling GitHub.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

STAC_MIN = 15
REALTIME_MIN = 45
LABELS = {"stac": "stac-api-outage", "realtime": "realtime-outage"}
LABEL_TEXT = {"stac": f"Outage of the STAC API longer than {STAC_MIN} minutes (opened automatically)",
              "realtime": f"Outage of real-time data longer than {REALTIME_MIN} minutes (opened automatically)"}
PAGE = "https://meteoswiss.github.io/opendata-status/"
FSDI_STATUS = "https://docs.geo.admin.ch/page/status-page.html"
MARKER = re.compile(r"<!-- outage-(id|start|kind): ([^ ]+) -->")


def parse_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local(t):
    """Swiss time for the issue text (CET/CEST without tz database: last Sunday of March/October, 01:00 UTC)."""
    t = t.astimezone(dt.timezone.utc)
    def last_sunday(month):
        d = dt.datetime(t.year, month, 31, 1, tzinfo=dt.timezone.utc)
        return d - dt.timedelta(days=(d.weekday() + 1) % 7)
    offset = 2 if last_sunday(3) <= t < last_sunday(10) else 1
    return (t + dt.timedelta(hours=offset)).strftime(f"%d.%m.%Y %H:%M (UTC+{offset})")


def mins(a, b):
    return (a - b).total_seconds() / 60


def duration(minutes):
    h, m = divmod(round(minutes), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def markers(body):
    return dict(MARKER.findall(body or ""))


def outages(check_outcome, history, incidents, realtime, now):
    """Outages above their threshold: [{id, kind, start, end, ongoing, incident, datasets}].
    kind: total / catalog (STAC API) or realtime. `realtime`: {key: name} of the real-time datasets."""
    out = []
    if check_outcome != "success":
        checked = [parse_iso(r["checked"]) for r in history if r.get("checked")]
        last = max(checked) if checked else None
        if last and mins(now, last) > STAC_MIN:
            out.append({"id": "total-" + iso(last), "kind": "total", "start": last, "end": None, "ongoing": True,
                        "incident": None, "datasets": []})
        return out
    for x in incidents:
        start, end = parse_iso(x["start"]), parse_iso(x["end"]) if x.get("end") else None
        if x.get("layer") == "catalog":
            if mins(end or now, start) > STAC_MIN:
                out.append({"id": x["id"], "kind": "catalog", "start": start, "end": end, "ongoing": bool(x.get("ongoing")),
                            "incident": x, "datasets": x.get("datasets", [])})
            continue
        down = []
        for d in x.get("datasets", []):
            if d.get("key") not in realtime or d.get("severity") != "bad":
                continue
            d_end = parse_iso(d["end"]) if d.get("end") else None
            if mins(d_end or now, parse_iso(d["start"])) > REALTIME_MIN:
                down.append(d)
        if down:
            out.append({"id": x["id"], "kind": "realtime", "start": min(parse_iso(d["start"]) for d in down),
                        "end": end, "ongoing": bool(x.get("ongoing")), "incident": x, "datasets": down})
    return out


def group(kind):
    return "realtime" if kind == "realtime" else "stac"


def plan(found, issues, now, check_outcome):
    """Actions: ('create', outage), ('update', issue, outage), ('close', issue, text, outage or None)."""
    by_id = {}
    for i in issues:
        m = markers(i.get("body"))
        if m.get("id"):
            by_id.setdefault(m["id"], i)
    actions, seen = [], set()
    for o in found:
        seen.add(o["id"])
        i = by_id.get(o["id"])
        if i is None:
            actions.append(("create", o))
        elif i.get("state") == "open":
            if o["ongoing"]:
                actions.append(("update", i, o))
            else:
                actions.append(("close", i, resolved_text(o, now), o))
    # open issues whose outage is no longer listed: over, but only when the check works again
    # (while it fails, the incidents are unknown, and a total outage is still running)
    if check_outcome == "success":
        for i in issues:
            m = markers(i.get("body"))
            if i.get("state") == "open" and m.get("id") and m["id"] not in seen:
                start = parse_iso(m["start"]) if m.get("start") else None
                text = f"Resolved: the check at {local(now)} finds no outage any more."
                if start:
                    text += f" Total duration about {duration(mins(now, start))}."
                actions.append(("close", i, text, None))
    return actions


def resolved_text(o, now):
    end = o["end"] or now
    what = "The STAC API works" if group(o["kind"]) == "stac" else "The real-time data are"
    return f"Resolved: {what} normally again since {local(end)}. Duration {duration(mins(end, o['start']))}."


def name(key, realtime):
    n = realtime.get(key)
    return (n.get("en") or key) if isinstance(n, dict) else (n or key)


def title(o, realtime):
    when = local(o["start"])
    if o["kind"] == "total":
        return f"STAC API not reachable since {when}"
    if o["kind"] == "catalog":
        return f"STAC API outage from {when}"
    names = [name(d["key"], realtime) for d in o["datasets"]]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return f"Real-time data outage from {when}: {shown}"


def status_pages(o, services):
    """Status pages of the operators that fit an outage: [(provider, url)]. FSDI for the STAC API
    (total, catalog); for an incident of layer storage, the services of its hosts (e.g. CSCS for
    rgw.cscs.ch); else the services of the hosts in the failure details. FSDI if nothing fits."""
    services = [s for s in (services or []) if s.get("status_page")]
    by_host = {h: s for s in services for h in s.get("hosts", [])}
    x = o.get("incident") or {}
    if o["kind"] in ("total", "catalog") or x.get("layer") == "catalog":
        picked = [s for s in services if s.get("kind") == "catalog"]
    else:
        hosts = x.get("hosts") or sorted({det.split(", ")[-1] for ds in o.get("datasets", [])
                                          for det in ds.get("details", []) if ", " in det})
        picked = [by_host[h] for h in hosts if h in by_host]
    out = []
    for s in picked:
        item = ((s.get("provider") or {}).get("en", s["key"]), s["status_page"])
        if item not in out:
            out.append(item)
    return out or [("FSDI", FSDI_STATUS)]


def body(o, now, realtime, run_url=None, services=None):
    lines = []
    if o["kind"] == "total":
        lines += [
            "The scheduled check could not complete: the STAC API of the FSDI is not reachable "
            "(or the check failed for another reason, see the run log).",
            "",
            f"- **Last successful check:** {local(o['start'])}",
            f"- **Duration so far:** more than {duration(mins(now, o['start']))}",
            "- **Status:** ongoing",
        ]
    else:
        x = o["incident"]
        end = o["end"] or now
        intro = ("The STAC API of the FSDI (data.geo.admin.ch) fails the service check; no dataset is affected so far."
                 if o["kind"] == "catalog" and not x.get("datasets") else
                 "An incident affecting nearly all datasets points to the STAC API of the FSDI."
                 if o["kind"] == "catalog" else
                 f"Real-time datasets have been down (status «ausgefallen») for more than {REALTIME_MIN} minutes.")
        lines += [
            intro,
            "",
            f"- **Start:** {local(o['start'])} (first check that found the failure)",
            f"- **End:** {local(o['end']) if o['end'] else 'ongoing'}",
            f"- **Duration:** {duration(mins(end, o['start']))}" + (" so far" if o["ongoing"] else ""),
            f"- **Likely cause (layer):** {x.get('layer', '?')}" + (f", host {', '.join(x['hosts'])}" if x.get("hosts") else ""),
            f"- **Details:** {PAGE}#incident-{x['id']}",
        ]
        if o["kind"] == "realtime":
            lines += ["", "| Dataset | Start | End | Duration | Reasons |", "|---|---|---|---|---|"]
            for d in o["datasets"]:
                d_start, d_end = parse_iso(d["start"]), parse_iso(d["end"]) if d.get("end") else None
                lines.append(f"| {name(d['key'], realtime)} (`{d['key']}`) | {local(d_start)} | "
                             f"{local(d_end) if d_end else 'ongoing'} | {duration(mins(d_end or now, d_start))} | "
                             f"{', '.join(d.get('reasons', [])) or '–'} |")
            others = len(x.get("datasets", [])) - len(o["datasets"])
            if others > 0:
                lines += ["", f"The same incident affects {others} further dataset(s), see the details link."]
        else:
            lines.append(f"- **Datasets affected:** {len(x.get('datasets', []))}")
            reasons = sorted({r for d in x.get("datasets", []) for r in d.get("reasons", [])})
            if reasons:
                lines.append(f"- **Reasons:** {', '.join(reasons)}")
    pages = " · ".join(f"{p} operational status: {u}" for p, u in status_pages(o, services))
    lines += ["", f"Open Data Status: {PAGE} · {pages}"]
    if run_url:
        lines.append(f"Workflow run: {run_url}")
    lines += ["", "_Opened automatically by the workflow Open Data Status and closed automatically when the "
              "outage is over._", "",
              f"<!-- outage-id: {o['id']} -->", f"<!-- outage-kind: {o['kind']} -->", f"<!-- outage-start: {iso(o['start'])} -->"]
    return "\n".join(lines)


class GitHub:
    def __init__(self, repo, token):
        self.base, self.token = f"https://api.github.com/repos/{repo}", token

    def call(self, method, path, data=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    def issues(self):
        out = []
        for label in LABELS.values():
            q = urllib.parse.quote(label)
            out += [i for i in self.call("GET", f"/issues?labels={q}&state=all&per_page=100") if "pull_request" not in i]
        return out

    def ensure_label(self, g):
        try:
            self.call("GET", f"/labels/{urllib.parse.quote(LABELS[g])}")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            self.call("POST", "/labels", {"name": LABELS[g], "color": "d73a4a" if g == "stac" else "fbca04",
                                          "description": LABEL_TEXT[g]})


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    outcome = os.environ.get("CHECK_OUTCOME", "success")
    cfg = load(args.config, {})
    realtime = {c["key"]: c.get("name") for c in cfg.get("items", []) if c.get("realtime")}
    services = cfg.get("services", [])
    history = load(os.path.join(args.data, "history.json"), [])
    incidents = load(os.path.join(args.data, "incidents.json"), {}).get("incidents", []) if outcome == "success" else []
    found = outages(outcome, history, incidents, realtime, now)
    run_url = os.environ.get("RUN_URL")

    gh = None if args.dry_run else GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    issues = gh.issues() if gh else []
    for a in plan(found, issues, now, outcome):
        try:
            if a[0] == "create":
                o = a[1]
                g = group(o["kind"])
                print(f"create issue: {title(o, realtime)}" + ("" if o["ongoing"] else " (closed at once)"))
                if gh:
                    gh.ensure_label(g)
                    issue = gh.call("POST", "/issues", {"title": title(o, realtime), "body": body(o, now, realtime, run_url, services),
                                                        "labels": [LABELS[g]]})
                    if not o["ongoing"]:
                        gh.call("POST", f"/issues/{issue['number']}/comments", {"body": resolved_text(o, now)})
                        gh.call("PATCH", f"/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
            elif a[0] == "update":
                issue, o = a[1], a[2]
                new = body(o, now, realtime, run_url, services)
                print(f"update issue #{issue['number']}")
                if gh and new != issue.get("body"):
                    gh.call("PATCH", f"/issues/{issue['number']}", {"title": title(o, realtime), "body": new})
            elif a[0] == "close":
                issue, text, o = a[1], a[2], a[3]
                print(f"close issue #{issue['number']}: {text}")
                if gh:
                    if o is not None:  # final numbers (end, duration) in the issue text as well
                        gh.call("PATCH", f"/issues/{issue['number']}", {"body": body(o, now, realtime, run_url, services)})
                    gh.call("POST", f"/issues/{issue['number']}/comments", {"body": text})
                    gh.call("PATCH", f"/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        except Exception as err:  # one failing call must not stop the others
            print(f"warning: outage issue ({a[0]}): {err}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # never stop the workflow because of the issues
        print(f"warning: outage issue: {err}", file=sys.stderr)
