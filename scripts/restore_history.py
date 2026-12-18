#!/usr/bin/env python3
"""Fills gaps in the history from the monthly archive.

Usage:
    python3 scripts/restore_history.py --data <data-dir> --archive <archive-dir>

Reads history.json and history_items.json from <data-dir> (missing files count as empty) and adds
every check from <archive-dir>/history/YYYY-MM.json.gz that is missing there and still within the
retention period (RETENTION_DAYS of ogd_monitor.py). Existing rows win: a check that is already
in the history is not replaced. The result is sorted by time and written back to <data-dir>.

The workflow runs this before every check. Normally it adds nothing; if the branch monitor-data was
lost or reset, it brings back all archived months that are still within the retention period.
Checks of the current month are only in monitor-data and cannot be restored from the archive.
Only the Python standard library is used.
"""
import argparse
import datetime as dt
import glob
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ogd_monitor import RETENTION_DAYS, UTC, load, parse_iso  # noqa: E402


def merge(current, archived, key):
    """Rows of `current` plus the rows of `archived` whose key is not in `current`, sorted by time."""
    seen = {key(r) for r in current}
    added = [r for r in archived if key(r) not in seen]
    return sorted(current + added, key=lambda r: r["checked"]), len(added)


def restore(data_dir, archive_dir, now):
    """Adds the missing archived checks to the history in `data_dir`. Returns (history rows added,
    item rows added)."""
    since = now - dt.timedelta(days=RETENTION_DAYS)
    recent = lambda r: parse_iso(r["checked"]) >= since
    arch_history, arch_items = [], []
    for path in sorted(glob.glob(os.path.join(archive_dir, "history", "*.json.gz"))):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            raw = json.load(f)
        arch_history += [r for r in raw.get("history", []) if recent(r)]
        arch_items += [r for r in raw.get("history_items", []) if "key" in r and recent(r)]
    if not arch_history and not arch_items:
        return 0, 0

    history, n_history = merge(load(os.path.join(data_dir, "history.json")), arch_history,
                               key=lambda r: r["checked"])
    items, n_items = merge(load(os.path.join(data_dir, "history_items.json")), arch_items,
                           key=lambda r: (r["checked"], r.get("key")))
    if n_history or n_items:
        os.makedirs(data_dir, exist_ok=True)
        with open(os.path.join(data_dir, "history.json"), "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=1)
        with open(os.path.join(data_dir, "history_items.json"), "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, separators=(",", ":"))
    return n_history, n_items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--archive", required=True)
    args = ap.parse_args()
    now = dt.datetime.now(UTC).replace(microsecond=0)
    n_history, n_items = restore(args.data, args.archive, now)
    if n_history or n_items:
        # visible as a warning in the run summary of GitHub Actions
        print(f"::warning::history restored from the monthly archive: {n_history} checks, {n_items} item rows added")
    else:
        print("history complete with respect to the archive, nothing restored")


if __name__ == "__main__":
    main()
