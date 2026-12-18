"""Tests of scripts/restore_history.py (no network).

Run: python3 -m unittest discover -s tests
"""
import datetime as dt
import gzip
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import restore_history as r  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 14, 13, 0, tzinfo=UTC)


def h(checked):
    return {"checked": checked, "realtime_total": 1, "realtime_ok": 1, "monitored_total": 1, "monitored_ok": 1}


def it(checked, key="smn", status="ok"):
    return {"checked": checked, "key": key, "status": status, "value_min": 5}


class Restore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.archive = os.path.join(self.tmp.name, "archive")
        os.makedirs(self.data)
        os.makedirs(os.path.join(self.archive, "history"))

    def tearDown(self):
        self.tmp.cleanup()

    def write_data(self, history, items):
        with open(os.path.join(self.data, "history.json"), "w") as f:
            json.dump(history, f)
        with open(os.path.join(self.data, "history_items.json"), "w") as f:
            json.dump(items, f)

    def write_month(self, month, history, items):
        with gzip.open(os.path.join(self.archive, "history", month + ".json.gz"), "wt") as f:
            json.dump({"month": month, "history": history, "history_items": items}, f)

    def read(self, name):
        with open(os.path.join(self.data, name)) as f:
            return json.load(f)

    def test_fills_gap_and_sorts(self):
        self.write_data([h("2026-11-10T10:00:00Z"), h("2026-12-13T10:00:00Z")],
                        [it("2026-11-10T10:00:00Z"), it("2026-12-13T10:00:00Z")])
        self.write_month("2026-11", [h("2026-11-10T10:00:00Z"), h("2026-11-20T10:00:00Z")],
                         [it("2026-11-10T10:00:00Z"), it("2026-11-20T10:00:00Z"), it("2026-11-20T10:00:00Z", "radar")])
        self.assertEqual(r.restore(self.data, self.archive, NOW), (1, 2))
        self.assertEqual([x["checked"] for x in self.read("history.json")],
                         ["2026-11-10T10:00:00Z", "2026-11-20T10:00:00Z", "2026-12-13T10:00:00Z"])
        self.assertEqual(len(self.read("history_items.json")), 4)

    def test_existing_rows_win(self):
        self.write_data([h("2026-11-20T10:00:00Z")], [it("2026-11-20T10:00:00Z", status="ok")])
        self.write_month("2026-11", [h("2026-11-20T10:00:00Z")], [it("2026-11-20T10:00:00Z", status="down")])
        self.assertEqual(r.restore(self.data, self.archive, NOW), (0, 0))
        self.assertEqual(self.read("history_items.json")[0]["status"], "ok")

    def test_skips_checks_beyond_retention(self):
        self.write_data([], [])
        self.write_month("2026-10", [h("2026-10-20T10:00:00Z")], [it("2026-10-20T10:00:00Z")])
        self.assertEqual(r.restore(self.data, self.archive, NOW), (0, 0))

    def test_missing_data_files(self):
        self.write_month("2026-11", [h("2026-11-20T10:00:00Z")], [it("2026-11-20T10:00:00Z")])
        self.assertEqual(r.restore(self.data, self.archive, NOW), (1, 1))

    def test_empty_archive(self):
        self.write_data([h("2026-12-13T10:00:00Z")], [])
        self.assertEqual(r.restore(self.data, self.archive, NOW), (0, 0))


if __name__ == "__main__":
    unittest.main()
