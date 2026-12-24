"""Tests of the pure functions in scripts/ogd_monitor.py (no network).

Run: python3 -m unittest discover -s tests
"""
import datetime as dt
import json
import math
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import ogd_monitor as m  # noqa: E402

UTC = dt.timezone.utc


def t(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


AGE = {"key": "a", "metric": "age", "ok_max_min": 20, "warn_max_min": 60}
LAT = {"key": "l", "metric": "latency", "interval_min": 10, "ok_max_min": 15, "warn_max_min": 45}
PHENO = {"key": "p", "metric": "age", "ok_max_min": 15840, "warn_max_min": 30240,
         "season": {"pause_months": [12, 1, 2]}}


class Iso(unittest.TestCase):
    def test_formats_and_passes_through(self):
        self.assertEqual(m.iso(t("2026-11-24T01:02:03")), "2026-11-24T01:02:03Z")
        self.assertEqual(m.iso("2026-11-24T01:02:03Z"), "2026-11-24T01:02:03Z")
        self.assertIsNone(m.iso(None))


class RefTimeFromName(unittest.TestCase):
    def test_yyjjjhhmm(self):
        src = {"prefix": "rzc", "time": "yyjjjhhmm"}
        # day 314 of 2026 = 10 November
        self.assertEqual(m.ref_time_from_name("rzc263141550vl.001.h5", src), t("2026-11-10T15:50"))

    def test_yyyymmddhhmm(self):
        src = {"prefix": "vnut12", "time": "yyyymmddhhmm"}
        self.assertEqual(m.ref_time_from_name("vnut12.lssw.202611101500.tre200h0.csv", src), t("2026-11-10T15:00"))

    def test_other_prefix_or_no_time(self):
        src = {"prefix": "rzc", "time": "yyjjjhhmm"}
        self.assertIsNone(m.ref_time_from_name("cpc263141550.h5", src))
        self.assertIsNone(m.ref_time_from_name("rzc_readme.txt", src))

    def test_unknown_format_raises(self):
        with self.assertRaises(ValueError):
            m.ref_time_from_name("rzc1", {"prefix": "rzc", "time": "unix"})


class ParseRef(unittest.TestCase):
    def test_formats(self):
        for s in ("24.11.2026 01:30", "2026-11-24 01:30", "202611240130", " 24.11.2026 01:30:00 "):
            self.assertEqual(m.parse_ref(s), t("2026-11-24T01:30"), s)

    def test_invalid(self):
        self.assertIsNone(m.parse_ref("n/a"))


class PauseEnd(unittest.TestCase):
    def test_after_break(self):
        self.assertEqual(m.pause_end(PHENO, t("2026-03-15T00:00")), t("2026-03-01T00:00"))
        self.assertEqual(m.pause_end(PHENO, t("2026-11-15T00:00")), t("2026-03-01T00:00"))

    def test_without_break(self):
        self.assertIsNone(m.pause_end(AGE, t("2026-03-15T00:00")))


class Classify(unittest.TestCase):
    now = t("2026-11-24T12:00")

    def test_static(self):
        self.assertEqual(m.classify({"ok_max_min": None, "warn_max_min": None}, self.now), ("static", None))

    def test_age_thresholds(self):
        self.assertEqual(m.classify(AGE, self.now, updated=t("2026-11-24T11:45")), ("ok", 15.0))
        self.assertEqual(m.classify(AGE, self.now, updated=t("2026-11-24T11:30")), ("warn", 30.0))
        self.assertEqual(m.classify(AGE, self.now, updated=t("2026-11-24T10:00")), ("bad", 120.0))
        self.assertEqual(m.classify(AGE, self.now), ("bad", None))

    def test_age_never_negative(self):
        self.assertEqual(m.classify(AGE, self.now, updated=t("2026-11-24T12:05")), ("ok", 0.0))

    def test_latency_thresholds(self):
        ref = t("2026-11-24T11:50")
        self.assertEqual(m.classify(LAT, self.now, ref=ref, available=t("2026-11-24T12:00")), ("ok", 10.0))
        self.assertEqual(m.classify(LAT, self.now, ref=ref, available=t("2026-11-24T12:20")), ("warn", 30.0))
        self.assertEqual(m.classify(LAT, self.now, ref=ref, available=t("2026-11-24T13:00")), ("bad", 70.0))
        self.assertEqual(m.classify(LAT, self.now, ref=ref), ("bad", None))

    def test_latency_no_new_data(self):
        # reference time older than interval_min + warn_max_min = 55 min: down, even with a short latency
        ref = t("2026-11-24T10:00")
        self.assertEqual(m.classify(LAT, self.now, ref=ref, available=t("2026-11-24T10:05")), ("bad", 5.0))

    def test_pause(self):
        self.assertEqual(m.classify(PHENO, t("2026-12-15T00:00"), updated=t("2026-11-01T00:00"))[0], "pause")

    def test_after_pause_interval_runs_from_end_of_break(self):
        # last update in November, now 2 March: age about 4 months, but rated from 1 March only
        status, age = m.classify(PHENO, t("2026-03-02T00:00"), updated=t("2025-11-01T00:00"))
        self.assertEqual(status, "ok")
        self.assertGreater(age, 100000)


class FailureReason(unittest.TestCase):
    now = t("2026-11-24T12:00")

    def test_ok_has_no_reason(self):
        self.assertEqual(m.failure_reason(AGE, self.now, "ok", None, None, None, None, None), (None, None))

    def test_order_of_reasons(self):
        access = {"ok": False, "host": "data.geo.admin.ch", "http_status": 503, "error": "HTTP 503"}
        self.assertEqual(m.failure_reason(AGE, self.now, "bad", None, None, None, access, "URLError"),
                         ("download_failed", "HTTP 503, data.geo.admin.ch"))
        self.assertEqual(m.failure_reason(AGE, self.now, "bad", None, None, None, None, "URLError"),
                         ("check_failed", "URLError"))

    def test_age(self):
        self.assertEqual(m.failure_reason(AGE, self.now, "bad", t("2026-11-24T10:00"), None, None, None, None),
                         ("no_new_data", None))
        self.assertEqual(m.failure_reason(AGE, self.now, "bad", None, None, None, None, None), ("no_data", None))

    def test_latency(self):
        self.assertEqual(m.failure_reason(LAT, self.now, "bad", None, None, None, None, None), ("no_data", None))
        self.assertEqual(m.failure_reason(LAT, self.now, "bad", None, t("2026-11-24T10:00"), None, None, None),
                         ("no_new_data", None))
        run = {"files": 3, "expected": 10, "complete": False}
        self.assertEqual(m.failure_reason(LAT, self.now, "bad", None, t("2026-11-24T11:30"), run, None, None),
                         ("run_incomplete", "3/10"))
        self.assertEqual(m.failure_reason(LAT, self.now, "warn", None, t("2026-11-24T11:30"), None, None, None),
                         ("late", None))


def asset(created):
    return {"created": created, "href": "https://example.org/x"}


class LatencyFromAssets(unittest.TestCase):
    """Model runs with source.complete_run: latency until the last file of a run is there."""
    cfg = {"key": "local-forecasting", "collection": "c", "ok_max_min": 15,
           "source": {"prefix": "vnut12", "time": "yyyymmddhhmm", "complete_run": True}}

    def run_with(self, assets, now):
        with mock.patch.object(m, "dated_items", return_value=[{"id": "20261124-ch", "assets": assets}]):
            return m.latency_from_assets("api", self.cfg, now)

    def files(self, run, n, created):
        return {f"vnut12.lssw.{run}.p{i}.csv": asset(created) for i in range(n)}

    def test_complete_newest_run(self):
        assets = {**self.files("202611241000", 3, "2026-11-24T10:05:00Z"),
                  **self.files("202611241100", 3, "2026-11-24T11:08:00Z")}
        ref, available, run = self.run_with(assets, t("2026-11-24T11:20"))
        self.assertEqual((ref, available), (t("2026-11-24T11:00"), t("2026-11-24T11:08")))
        self.assertTrue(run["complete"])

    def test_incomplete_within_target_uses_previous_run(self):
        assets = {**self.files("202611241000", 3, "2026-11-24T10:05:00Z"),
                  **self.files("202611241100", 1, "2026-11-24T11:08:00Z")}
        ref, available, run = self.run_with(assets, t("2026-11-24T11:10"))
        self.assertEqual(ref, t("2026-11-24T10:00"))
        self.assertTrue(run["complete"])

    def test_incomplete_beyond_target_reports_latency_so_far(self):
        assets = {**self.files("202611241000", 3, "2026-11-24T10:05:00Z"),
                  **self.files("202611241100", 1, "2026-11-24T11:08:00Z")}
        now = t("2026-11-24T11:40")
        ref, available, run = self.run_with(assets, now)
        self.assertEqual((ref, available), (t("2026-11-24T11:00"), now))
        self.assertEqual(run, {"files": 1, "expected": 3, "complete": False})


class CheckItem(unittest.TestCase):
    """One check of one item, with the network functions replaced."""
    cfg = {"key": "smn", "collection": "c", "group": "A", "metric": "age", "ok_max_min": 20, "warn_max_min": 60}
    now = t("2026-11-24T12:00")

    def check(self, measured=None, access=None, error=None):
        measure = mock.Mock(side_effect=error) if error else mock.Mock(return_value=measured or {})
        with mock.patch.object(m, "measure_item", measure), \
                mock.patch.object(m, "newest_access", return_value=access), mock.patch("builtins.print"):
            return m.check_item("api", self.cfg, self.now)

    def test_ok(self):
        row, error, *_ = self.check({"updated": t("2026-11-24T11:50")}, {"ok": True, "host": "h", "http_status": 206})
        self.assertEqual((row["status"], row["value_min"], row["updated"], error), ("ok", 10.0, "2026-11-24T11:50:00Z", None))
        self.assertNotIn("reason", row)
        self.assertEqual(row["checked"], "2026-11-24T12:00:00Z")

    def test_failed_download_makes_it_down(self):
        access = {"ok": False, "host": "rgw.cscs.ch", "http_status": 503, "error": "HTTP 503"}
        row, _, *_ = self.check({"updated": t("2026-11-24T11:50")}, access)
        self.assertEqual((row["status"], row["reason"], row["detail"]), ("bad", "download_failed", "HTTP 503, rgw.cscs.ch"))
        self.assertEqual(row["access"], access)

    def test_no_download_test_when_already_down(self):
        with mock.patch.object(m, "measure_item", return_value={"updated": t("2026-11-24T10:00")}), \
                mock.patch.object(m, "newest_access") as access:
            row, _, *_ = m.check_item("api", self.cfg, self.now)
        access.assert_not_called()
        self.assertEqual((row["status"], row["reason"]), ("bad", "no_new_data"))

    def test_measurement_error(self):
        with mock.patch("sys.stderr"):
            row, error, *_ = self.check(error=OSError("timeout"))
        self.assertEqual((row["status"], row["reason"], row["detail"], error), ("bad", "check_failed", "OSError", "OSError"))

    def retry(self, *results, retry_s=10):
        with mock.patch.object(m, "measure_item", side_effect=results) as measure, \
                mock.patch.object(m, "newest_access", return_value=None), \
                mock.patch.object(m.time, "sleep") as sleep, mock.patch("sys.stderr"):
            row, error, origin = m.check_item("api", self.cfg, self.now, retry_s=retry_s)
        return row, error, origin, measure.call_count, sleep.call_count

    def test_single_failed_request_is_no_outage(self):  # false alarms on 18 and 20 Dec 2026
        err = urllib.error.HTTPError("u", 503, "Service Unavailable", {}, None)
        row, *rest = self.retry(err, {"updated": t("2026-11-24T11:50")})
        self.assertEqual((row["status"], *rest), ("ok", None, None, 2, 1))
        self.assertNotIn("reason", row)

    def test_failed_twice_is_down_with_http_status(self):
        err = urllib.error.HTTPError("u", 503, "Service Unavailable", {}, None)
        row, *rest = self.retry(err, err)
        self.assertEqual((row["status"], row["reason"], row["detail"], *rest),
                         ("bad", "check_failed", "HTTP 503", "HTTP 503", "service", 2, 1))

    def test_no_repeat_for_monitor_errors_or_without_retry(self):
        self.assertEqual(self.retry(KeyError("x"))[2:], ("monitor", 1, 0))
        self.assertEqual(self.retry(OSError(), retry_s=None)[2:], ("service", 1, 0))

    def test_measurement_error_of_static_item_is_reported(self):
        static = {**self.cfg, "ok_max_min": None, "warn_max_min": None}
        with mock.patch.object(m, "measure_item", side_effect=OSError), mock.patch("sys.stderr"):
            row, error, *_ = m.check_item("api", static, self.now)
        self.assertEqual((row["status"], error), ("static", "OSError"))


def row(key, checked, status, reason=None, detail=None):
    r = {"key": key, "checked": checked, "status": status, "value_min": 1}
    if reason:
        r["reason"] = reason
    if detail:
        r["detail"] = detail
    return r


class IncidentNotes(unittest.TestCase):
    def test_note_attached_to_its_dataset_only(self):
        incs = [{"id": "20261217T133919Z-x", "datasets": [{"key": "x"}, {"key": "y"}]},
                {"id": "20261210T000000Z-y", "datasets": [{"key": "y"}]}]
        notes = {"items": [{"incident": "20261217T133919Z-x", "key": "y", "text": {"en": "Cause"}},
                           {"incident": "20261101T000000Z-z", "key": "z", "text": {"en": "Gone"}}]}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "incident-notes.json")
            with open(path, "w") as f:
                json.dump(notes, f)
            m.apply_incident_notes(path, incs)
        self.assertEqual(incs[0]["datasets"], [{"key": "x"}, {"key": "y", "note": {"en": "Cause"}}])
        self.assertEqual(incs[1]["datasets"], [{"key": "y"}])

    def with_notes(self, doc):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "incident-notes.json")
        with open(path, "w") as f:
            json.dump(doc, f)
        return path

    def test_texts_and_details_of_the_incident(self):
        incs = [{"id": "i", "datasets": [{"key": "x", "details": ["50/100", "50/300"]}]}, {"id": "j", "datasets": []}]
        m.apply_incident_notes(self.with_notes({
            "incidents": [{"incident": "i", "title": {"en": "T"}, "cause": {"en": "C"}, "split": []}],
            "items": [{"incident": "i", "key": "x", "details": ["50/200"]}]}), incs)
        self.assertEqual(incs, [{"id": "i", "title": {"en": "T"}, "cause": {"en": "C"},
                                 "datasets": [{"key": "x", "details": ["50/200"]}]}, {"id": "j", "datasets": []}])

    def test_split(self):
        ds = lambda k, a, b, sev="warn": {"key": k, "start": f"2026-12-17T{a}:00Z", "end": b and f"2026-12-17T{b}:00Z", "severity": sev}
        path = self.with_notes({"incidents": [{"incident": "i", "split": [{"id": "n", "keys": ["b", "c"]}]}]})
        inc = {"id": "i", "start": "2026-12-17T10:00:00Z", "end": "2026-12-17T20:00:00Z", "ongoing": False, "duration_min": 600.0,
               "severity": "bad", "layer": "delivery", "datasets": [ds("a", "10:00", "11:00", "bad"), ds("b", "10:30", "12:00"), ds("c", "10:45", "20:00")]}
        out = m.split_incidents(path, [inc])
        self.assertEqual([(x["id"], x["start"][11:16], x["end"][11:16], x["duration_min"], x["severity"], x["layer"],
                           [d["key"] for d in x["datasets"]]) for x in out],
                         [("n", "10:30", "20:00", 570.0, "warn", "delivery", ["b", "c"]), ("i", "10:00", "11:00", 60.0, "bad", "dataset", ["a"])])
        self.assertEqual(m.split_incidents(path, out), out)  # again: no change
        # one part still running
        inc = {**inc, "end": None, "ongoing": True, "datasets": inc["datasets"][:2] + [ds("c", "10:45", None)]}
        new, old = m.split_incidents(path, [inc])
        self.assertEqual((new["ongoing"], new["end"], new["duration_min"], old["ongoing"], old["duration_min"]),
                         (True, None, 570.0, False, 60.0))

    def test_split_without_notes(self):
        incs = [{"id": "a", "start": "2026-12-17T10:00:00Z", "datasets": [{"key": "x"}]}]
        self.assertEqual(m.split_incidents(None, incs), incs)

    def test_missing_file_is_fine(self):
        incs = [{"id": "a", "datasets": [{"key": "x"}]}]
        m.apply_incident_notes("/nonexistent/incident-notes.json", incs)
        self.assertEqual(incs[0]["datasets"], [{"key": "x"}])


class BuildIncidents(unittest.TestCase):
    cfg = {"items": [{"key": k, "ok_max_min": 10} for k in "abcde"] + [{"key": "s", "ok_max_min": None}]}
    now = t("2026-11-24T12:00")

    def incidents(self, rows):
        return m.build_incidents(self.cfg, rows, self.now)["incidents"]

    def test_single_delayed_check_is_noise(self):
        rows = [row("a", "2026-11-24T10:07:00Z", "ok"), row("a", "2026-11-24T10:37:00Z", "warn", "late"),
                row("a", "2026-11-24T11:07:00Z", "ok")]
        self.assertEqual(self.incidents(rows), [])

    def test_single_bad_check_counts(self):
        rows = [row("a", "2026-11-24T10:37:00Z", "bad", "no_new_data"), row("a", "2026-11-24T11:07:00Z", "ok")]
        [inc] = self.incidents(rows)
        self.assertEqual((inc["start"], inc["end"], inc["duration_min"]),
                         ("2026-11-24T10:37:00Z", "2026-11-24T11:07:00Z", 30.0))
        self.assertEqual((inc["layer"], inc["severity"], inc["ongoing"]), ("dataset", "bad", False))
        self.assertEqual(inc["datasets"][0]["reasons"], ["no_new_data"])

    def test_ongoing(self):
        [inc] = self.incidents([row("a", "2026-11-24T11:37:00Z", "bad")])
        self.assertTrue(inc["ongoing"])
        self.assertIsNone(inc["end"])
        self.assertEqual(inc["duration_min"], 23.0)

    def test_failures_within_an_hour_form_one_incident(self):
        rows = [row("a", "2026-11-24T09:07:00Z", "bad"), row("a", "2026-11-24T09:37:00Z", "ok"),
                row("b", "2026-11-24T09:37:00Z", "bad"), row("b", "2026-11-24T10:07:00Z", "ok")]
        [inc] = self.incidents(rows)
        self.assertEqual([d["key"] for d in inc["datasets"]], ["a", "b"])
        self.assertEqual(inc["layer"], "delivery")

    def test_failure_while_another_runs_joins_it(self):
        rows = [row("a", f"2026-11-24T0{h}:07:00Z", "bad") for h in range(5, 10)] + [row("a", "2026-11-24T10:07:00Z", "ok")]
        rows += [row("b", "2026-11-24T08:07:00Z", "bad"), row("b", "2026-11-24T08:37:00Z", "ok")]
        [inc] = self.incidents(rows)
        self.assertEqual(len(inc["datasets"]), 2)

    def test_separate_incidents_newest_first(self):
        rows = [row("a", "2026-11-24T06:07:00Z", "bad"), row("a", "2026-11-24T06:37:00Z", "ok"),
                row("b", "2026-11-24T09:07:00Z", "bad"), row("b", "2026-11-24T09:37:00Z", "ok")]
        incs = self.incidents(rows)
        self.assertEqual([i["datasets"][0]["key"] for i in incs], ["b", "a"])

    def test_layer_storage(self):
        rows = []
        for k in "ab":
            rows += [row(k, "2026-11-24T09:07:00Z", "bad", "download_failed", "HTTP 503, rgw.cscs.ch"),
                     row(k, "2026-11-24T09:37:00Z", "ok")]
        [inc] = self.incidents(rows)
        self.assertEqual((inc["layer"], inc["hosts"]), ("storage", ["rgw.cscs.ch"]))

    def test_layer_catalog(self):
        rows = []
        for k in "abcd":  # 4 of 5 rated datasets = 80 %
            rows += [row(k, "2026-11-24T09:07:00Z", "bad", "check_failed"), row(k, "2026-11-24T09:37:00Z", "ok")]
        [inc] = self.incidents(rows)
        self.assertEqual(inc["layer"], "catalog")

    def test_unrated_items_are_ignored(self):
        self.assertEqual(self.incidents([row("s", "2026-11-24T09:07:00Z", "bad")]), [])


class AssessBackfill(unittest.TestCase):
    """After an incident: which data of the gap came late, are incomplete or still missing."""

    def assess(self, c, assets, start, end):
        items = {"20261124-ch": {"assets": assets}}
        with mock.patch.object(m, "get_item", side_effect=lambda api, coll, item_id: items.get(item_id)):
            return m.assess_backfill("api", c, {"start": start, "end": end}, {})

    def test_images(self):
        c = {"key": "radar-hail", "collection": "c", "ok_max_min": 15, "interval_min": 5,
             "backfill": {"prefix": "bzc", "time": "yyjjjhhmm", "interval_min": 5, "unit": "image"}}
        assets = {}

        def image(hhmm, created):
            assets[f"bzc26328{hhmm}vl.h5"] = {"created": f"2026-11-24T{created}:00Z"}

        for minute in range(0, 55, 5):  # 09:00-09:50 on time, before the incident
            image(f"09{minute:02d}", f"09:{minute + 2:02d}")
        image("0955", "10:40")  # late by 45 min
        # 10:00 missing
        for minute in range(5, 35, 5):  # 10:05-10:30 late
            image(f"10{minute:02d}", "10:48")
        for minute in (35, 40, 45):  # on time again
            image(f"10{minute:02d}", f"10:{minute + 2:02d}")
        b = self.assess(c, assets, "2026-11-24T10:00:00Z", "2026-11-24T11:00:00Z")
        self.assertEqual(b["unit"], "image")
        self.assertEqual(b["missing"], ["2026-11-24T10:00:00Z"])
        self.assertEqual(b["late"], ["2026-11-24T09:55:00Z"] + [f"2026-11-24T10:{mi:02d}:00Z" for mi in range(5, 35, 5)])
        self.assertEqual((b["on_time"], b["max_delay_min"], b["incomplete"], b["interval_min"]), (3, 45.0, [], 5))

    def test_model_runs(self):
        c = {"key": "local-forecasting", "collection": "c", "ok_max_min": 15, "interval_min": 60,
             "source": {"kind": "asset_name", "prefix": "vnut12", "time": "yyyymmddhhmm", "complete_run": True}}
        assets = {}

        def run(hh, files, created):
            for i in range(files):
                assets[f"vnut12.lssw.20261124{hh}00.p{i}.csv"] = {"created": f"2026-11-24T{created}:00Z"}

        for hh in ("08", "09", "10"):
            run(hh, 3, f"{hh}:10")
        run("11", 3, "11:10")  # in the gap, but on time
        run("12", 2, "12:10")  # incomplete
        run("13", 3, "13:50")  # late by 50 min
        b = self.assess(c, assets, "2026-11-24T10:30:00Z", "2026-11-24T14:00:00Z")
        self.assertEqual((b["unit"], b["files_expected"]), ("run", 3))
        self.assertEqual(b["late"], ["2026-11-24T13:00:00Z"])
        self.assertEqual(b["incomplete"], [{"ref": "2026-11-24T12:00:00Z", "files": 2}])
        self.assertEqual((b["missing"], b["on_time"], b["max_delay_min"]), ([], 1, 50.0))

    def test_not_assessed(self):
        c = {"key": "smn", "collection": "c", "ok_max_min": 20, "interval_min": 10, "source": {"kind": "newest_filled_item"}}
        self.assertIsNone(m.assess_backfill("api", c, {"start": "2026-11-24T10:00:00Z", "end": "2026-11-24T11:00:00Z"}, {}))
        radar = {"key": "r", "collection": "c", "ok_max_min": 15, "interval_min": 5,
                 "backfill": {"prefix": "bzc", "time": "yyjjjhhmm", "interval_min": 5}}
        # still ongoing, or the items of that time are no longer on the STAC API
        self.assertIsNone(m.assess_backfill("api", radar, {"start": "2026-11-24T10:00:00Z", "end": None}, {}))
        self.assertIsNone(self.assess(radar, {}, "2026-11-24T10:00:00Z", "2026-11-24T11:00:00Z"))

    def test_attached_to_incidents_and_failure_tolerated(self):
        cfg = {"items": [{"key": "r", "collection": "c", "ok_max_min": 15, "interval_min": 5,
                          "backfill": {"prefix": "bzc", "time": "yyjjjhhmm", "interval_min": 5}}]}
        rows = [row("r", "2026-11-24T10:07:00Z", "bad", "no_new_data"), row("r", "2026-11-24T10:37:00Z", "ok")]
        now = t("2026-11-24T12:00")
        with mock.patch.object(m, "assess_backfill", return_value={"late": []}):
            [inc] = m.build_incidents(cfg, rows, now, api="api")["incidents"]
        self.assertEqual(inc["datasets"][0]["backfill"], {"late": []})
        with mock.patch.object(m, "assess_backfill", side_effect=OSError("down")), mock.patch("sys.stderr"):
            [inc] = m.build_incidents(cfg, rows, now, api="api")["incidents"]
        self.assertNotIn("backfill", inc["datasets"][0])


class DataPeriod(unittest.TestCase):
    """Period of an incident from when the data were due and there again (data_from, data_until)."""
    LF = {"key": "lf", "collection": "c", "metric": "latency", "ok_max_min": 15, "warn_max_min": 45, "interval_min": 60,
          "source": {"kind": "asset_name", "prefix": "vnut12", "time": "yyyymmddhhmm", "complete_run": True}}

    def assess(self, runs, start, end, days=("20261217",)):
        assets = {f"vnut12.lssw.20261217{hh}00.p{i}.csv": {"created": f"2026-12-17T{c}:00Z"}
                  for hh, n, c in runs for i in range(n)}
        with mock.patch.object(m, "get_item", side_effect=lambda a, c, i: {"assets": assets} if i[:8] in days else None):
            return m.assess_backfill("api", self.LF, {"start": f"2026-12-17T{start}:00Z", "end": f"2026-12-17T{end}:00Z"}, {})

    def test_late_run_already_there_at_the_first_check(self):  # 17 Dec 2026, 17 UTC
        b = self.assess([("16", 3, "16:04"), ("17", 3, "17:27"), ("18", 3, "18:04")], "17:38", "18:13")
        self.assertEqual((b["from"], b["until"], b["late"]),
                         ("2026-12-17T17:15:00Z", "2026-12-17T17:27:00Z", ["2026-12-17T17:00:00Z"]))

    def test_incomplete_run_lasts_until_the_next_complete_one(self):
        b = self.assess([("16", 3, "16:04"), ("17", 2, "17:04"), ("18", 3, "18:04")], "17:25", "18:16")
        self.assertEqual((b["from"], b["until"]), ("2026-12-17T17:15:00Z", "2026-12-17T18:04:00Z"))

    def test_not_assessed_once_items_are_deleted(self):
        self.assertIsNone(self.assess([("16", 3, "16:04")], "17:25", "18:16", days=()))

    def test_backfill_is_kept_after_deletion(self):
        incs = [{"datasets": [{"key": "lf", "start": "s"}, {"key": "lf", "start": "x"}, {"key": "r", "start": "s", "backfill": {"new": 1}}]}]
        m.keep_backfill(incs, {("lf", "s"): {"late": [1]}, ("r", "s"): {"old": 1}})
        self.assertEqual([d.get("backfill") for d in incs[0]["datasets"]], [{"late": [1]}, None, {"new": 1}])

    def test_period_is_kept_for_archived_incidents(self):
        inc = {"id": "i", "datasets": [{"key": "a", "start": "s"}]}
        old = {"id": "i", "data_from": "f", "data_until": "u", "data_duration_min": 1, "datasets": [{"key": "a", "start": "s", "data_from": "f"}]}
        m.keep_periods([inc, {"id": "new", "datasets": []}], {"i": old})
        self.assertEqual(inc, old)

    def built(self, cfg, rows):
        incs = m.build_incidents({"items": [cfg]}, rows, t("2026-12-17T20:00"))["incidents"]
        m.set_periods(incs, t("2026-12-17T20:00"))
        return incs[0]

    def test_from_the_checks_latency(self):
        late = {**row("lf", "2026-12-17T17:53:00Z", "bad", "late"), "ref": "2026-12-17T17:00:00Z", "value_min": 50}
        inc = self.built(self.LF, [late, row("lf", "2026-12-17T18:13:00Z", "ok")])
        self.assertEqual((inc["data_from"], inc["data_until"], inc["data_duration_min"]),
                         ("2026-12-17T17:15:00Z", "2026-12-17T17:50:00Z", 35.0))
        self.assertEqual((inc["start"], inc["end"]), ("2026-12-17T17:53:00Z", "2026-12-17T18:13:00Z"))

    def test_from_the_checks_age(self):
        cfg = {"key": "smn", "metric": "age", "ok_max_min": 20, "warn_max_min": 60}
        inc = self.built(cfg, [{**row("smn", "2026-12-17T13:14:00Z", "bad", "no_new_data"), "value_min": 76.0},
                               {**row("smn", "2026-12-17T13:39:00Z", "ok"), "value_min": 2.0}])
        self.assertEqual((inc["data_from"], inc["data_until"]), ("2026-12-17T12:18:00Z", "2026-12-17T13:37:00Z"))

    def test_from_the_checks_latency_without_ref(self):  # KLO on 15 Dec 2026, before `ref` was recorded
        klo = {"key": "klo", "metric": "latency", "ok_max_min": 15, "warn_max_min": 45, "interval_min": 10}
        late = lambda c: {**row("klo", c, "warn", "late"), "value_min": 16.5}
        inc = self.built(klo, [late("2026-12-15T08:36:43Z"), late("2026-12-15T08:55:27Z"),
                               {**row("klo", "2026-12-15T09:19:38Z", "ok"), "value_min": 9.2}])
        self.assertEqual((inc["data_from"], inc["data_until"]), ("2026-12-15T08:35:00Z", "2026-12-15T09:19:12Z"))

    def test_stalled_without_reason(self):  # 18 Nov 2026: reasons not recorded yet
        klo = {"key": "klo", "metric": "latency", "ok_max_min": 15, "warn_max_min": 45, "interval_min": 10}
        stalled = {**row("klo", "2026-11-18T09:15:53Z", "bad"), "value_min": 12.7, "reason": None}
        seen = {**row("klo", "2026-11-18T08:15:13Z", "ok"), "value_min": 12.7}  # the same data, still on time
        inc = self.built(klo, [seen, stalled, {**row("klo", "2026-11-18T12:19:50Z", "ok"), "value_min": 14.3}])
        self.assertEqual((inc["data_from"], inc["data_until"]), ("2026-11-18T08:25:00Z", "2026-11-18T12:14:18Z"))

    def test_unknown_period_leaves_the_checks(self):
        inc = self.built({"key": "a", "metric": "age", "ok_max_min": 20},
                         [{**row("a", "2026-12-17T13:14:00Z", "bad", "check_failed"), "value_min": None},
                          {**row("a", "2026-12-17T13:29:00Z", "ok"), "value_min": None}])
        self.assertNotIn("data_from", inc)

    def test_times_by_hand_come_first(self):
        inc = {"start": "2026-12-17T17:38:00Z", "end": "2026-12-17T18:13:00Z", "ongoing": False, "datasets": [
            {"key": "lf", "start": "2026-12-17T17:38:00Z", "end": "2026-12-17T18:13:00Z", "period": {"from": "2026-12-17T17:20:00Z"},
             "by_hand": {"from": "2026-12-17T17:15:00Z", "until": "2026-12-17T17:27:00Z"}}]}
        m.set_periods([inc], t("2026-12-17T20:00"))
        self.assertEqual((inc["data_from"], inc["data_until"], inc["data_duration_min"]),
                         ("2026-12-17T17:15:00Z", "2026-12-17T17:27:00Z", 12.0))
        self.assertEqual(set(inc["datasets"][0]), {"key", "start", "end", "data_from", "data_until"})


class ManualIncidents(unittest.TestCase):
    def test_built_from_the_notes(self):
        doc = {"manual": [{"id": "20261211T164500Z-radar-rzc", "severity": "bad", "layer": "delivery", "datasets": [
            {"key": "radar-rzc", "from": "2026-12-11T16:45:00Z", "until": "2026-12-11T21:56:25Z", "reasons": ["late"]},
            {"key": "radar-cpc", "from": "2026-12-11T16:45:00Z", "until": "2026-12-11T21:55:15Z"}]}]}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(doc, f)
        x = m.manual_incidents(f.name)[0]
        os.unlink(f.name)
        self.assertEqual((x["start"], x["end"], x["manual"], x["ongoing"], round(x["duration_min"], 1)),
                         ("2026-12-11T16:45:00Z", "2026-12-11T21:56:25Z", True, False, 311.4))
        self.assertEqual([(d["key"], d["severity"], d["reasons"]) for d in x["datasets"]],
                         [("radar-rzc", "bad", ["late"]), ("radar-cpc", "bad", [])])

    def test_none_without_file(self):
        self.assertEqual(m.manual_incidents(None), [])


class ServiceIncidents(unittest.TestCase):
    CFG = {"items": [{"key": k, "metric": "age", "ok_max_min": 20} for k in ("a", "b", "c")],
           "services": [{"key": "svc-catalog", "kind": "catalog", "hosts": ["data.geo.admin.ch"]},
                        {"key": "svc-cscs-s3", "kind": "s3", "hosts": ["rgw.cscs.ch"]}]}

    def built(self, *rows):
        return m.build_incidents(self.CFG, list(rows), t("2026-12-24T12:00"))["incidents"]

    def svc(self, key, *checks):
        return [{"checked": f"2026-12-24T{c}:00Z", "key": key, "status": s,
                 **({"detail": "endpoint: HTTP 503"} if s == "bad" else {})} for c, s in checks]

    def test_service_only(self):
        [x] = self.built(*self.svc("svc-cscs-s3", ("09:07", "ok"), ("09:22", "bad"), ("09:37", "ok")))
        self.assertEqual((x["id"], x["layer"], x["hosts"], x["severity"], x["datasets"]),
                         ("20261224T092200Z-svc-cscs-s3", "storage", ["rgw.cscs.ch"], "bad", []))
        self.assertEqual([(s["key"], s["end"]) for s in x["services"]], [("svc-cscs-s3", "2026-12-24T09:37:00Z")])
        m.set_periods([x], t("2026-12-24T12:00"))
        self.assertNotIn("data_from", x)
        [x] = self.built(*self.svc("svc-catalog", ("09:22", "bad")))
        self.assertEqual((x["layer"], x["ongoing"]), ("catalog", True))

    def test_unknown_is_no_outage(self):
        self.assertEqual(self.built(*self.svc("svc-catalog", ("09:22", "unknown"))), [])

    def test_with_datasets_layer_from_datasets(self):
        [x] = self.built(*self.svc("svc-cscs-s3", ("09:22", "bad"), ("09:37", "ok")),
                         row("a", "2026-12-24T09:22:00Z", "bad", "download_failed", "HTTP 503, rgw.cscs.ch"),
                         row("a", "2026-12-24T09:37:00Z", "ok"))
        self.assertEqual((x["id"][-2:], x["layer"], len(x["services"]), len(x["datasets"])), ("-a", "storage", 1, 1))

    def test_outage_added_by_hand_once(self):
        [x] = self.built(*[row("a", f"2026-12-24T{c}:00Z", s) for c, s in (("09:22", "warn"), ("09:37", "warn"), ("09:52", "ok"))])
        doc = {"items": [{"incident": x["id"], "key": "svc-catalog", "from": "2026-12-24T07:00:00Z",
                          "until": "2026-12-24T09:15:00Z", "text": {"en": "n"}}]}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(doc, f)
        for _ in range(2):  # also applied to archived incidents, which have it already
            m.apply_incident_notes(f.name, [x])
            m.set_periods([x], t("2026-12-24T12:00"))
        os.unlink(f.name)
        self.assertEqual([(s["key"], s["manual"], s["note"]) for s in x["services"]], [("svc-catalog", True, {"en": "n"})])
        self.assertEqual((x["severity"], x["datasets"][0]["severity"], x["data_from"], x["data_until"]),
                         ("bad", "warn", "2026-12-24T07:00:00Z", "2026-12-24T09:51:00Z"))


class ApplyCorrections(unittest.TestCase):
    def test_fix_and_recount(self):
        cfg = {"items": [{"key": "a", "realtime": True}, {"key": "b"}]}
        checked = "2026-11-24T09:07:00Z"
        history = [{"checked": checked, "monitored_total": 2, "monitored_ok": 0, "realtime_total": 1, "realtime_ok": 0}]
        items = [row("a", checked, "bad"), row("b", checked, "bad")]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"items": [{"key": "a", "checked": checked, "status": "ok", "value_min": 3}]}, f)
        try:
            with mock.patch("builtins.print"):
                m.apply_corrections(cfg, f.name, history, items)
                self.assertEqual(items[0]["status"], "ok")
                self.assertEqual(history[0], {"checked": checked, "monitored_total": 2, "monitored_ok": 1,
                                              "realtime_total": 1, "realtime_ok": 1})
                # idempotent
                m.apply_corrections(cfg, f.name, history, items)
                self.assertEqual(history[0]["monitored_ok"], 1)
        finally:
            os.unlink(f.name)

    def test_missing_file(self):
        m.apply_corrections({"items": []}, "/nonexistent.json", [], [])


if __name__ == "__main__":
    unittest.main()


class Availability(unittest.TestCase):
    CFG = {"items": [dict(LAT, realtime=True), dict(AGE)]}

    def test_time_weighted_with_gap_and_target(self):
        now = t("2026-11-30T12:00")
        items = [
            {"key": "l", "checked": "2026-11-30T08:00:00Z", "status": "ok"},
            {"key": "l", "checked": "2026-11-30T08:30:00Z", "status": "bad"},
            {"key": "l", "checked": "2026-11-30T09:00:00Z", "status": "warn"},
            {"key": "l", "checked": "2026-11-30T09:30:00Z", "status": "ok"},
            # 2 h gap: 60 min count, 60 min unknown
            {"key": "l", "checked": "2026-11-30T11:30:00Z", "status": "ok"},
        ]
        incidents = [{"start": "2026-11-30T08:30:00Z", "datasets": [{"key": "l"}]}]
        a = m.availability(self.CFG, items, incidents, now)["l"]
        # ok 30 + 60 + 30 = 120, warn 30, bad 30 of 180 observed minutes
        # rounded down: 66.666… % -> 66.66 %
        self.assertEqual(a["available_pct"], 66.66)
        self.assertEqual(a["available_incl_delayed_pct"], 83.33)
        self.assertEqual(a["downtime_min"], 30)
        self.assertEqual(a["unknown_h"], 1.0)
        self.assertEqual(a["incidents"], 1)
        self.assertNotIn("target_pct", a)  # no targets set yet

    def test_pause_and_old_checks_left_out(self):
        now = t("2026-11-30T12:00")
        items = [
            {"key": "a", "checked": "2026-10-01T00:00:00Z", "status": "bad"},
            {"key": "a", "checked": "2026-11-30T11:00:00Z", "status": "pause"},
            {"key": "a", "checked": "2026-11-30T11:30:00Z", "status": "ok"},
        ]
        a = m.availability(self.CFG, items, [], now)["a"]
        self.assertEqual(a["available_pct"], 100.0)

    def test_target_only_where_configured(self):
        cfg = {"items": [dict(AGE, availability_target_pct=99.5)]}
        items = [{"key": "a", "checked": "2026-11-30T11:00:00Z", "status": "ok"}]
        a = m.availability(cfg, items, [], t("2026-11-30T12:00"))["a"]
        self.assertEqual(a["target_pct"], 99.5)
        self.assertTrue(a["meets_target"])


class MonthlyArchive(unittest.TestCase):
    CFG = {"items": [dict(AGE, show_availability=True)]}

    def items(self):
        return [
            {"key": "a", "checked": "2026-10-31T23:00:00Z", "status": "bad"},  # previous month: left out
            {"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "ok"},
            {"key": "a", "checked": "2026-11-10T10:30:00Z", "status": "bad"},
            {"key": "a", "checked": "2026-11-10T11:00:00Z", "status": "ok"},
            {"key": "a", "checked": "2026-11-30T23:30:00Z", "status": "ok"},   # counts until month end only
            {"key": "a", "checked": "2026-12-01T00:07:00Z", "status": "bad"},  # next month: left out
        ]

    def test_previous_month_written_once(self):
        import gzip, tempfile
        incidents = [{"start": "2026-11-10T10:30:00Z", "datasets": [{"key": "a"}]},
                     {"start": "2026-12-01T00:07:00Z", "datasets": [{"key": "a"}]}]
        history = [{"checked": "2026-11-10T10:00:00Z"}, {"checked": "2026-12-01T00:07:00Z"}]
        with tempfile.TemporaryDirectory() as d:
            now = t("2026-12-01T00:07")
            path = m.archive_month(self.CFG, history, self.items(), incidents, now, d)
            self.assertTrue(path.endswith("availability/2026-11.json"))
            doc = json.load(open(path))
            self.assertEqual((doc["month"], doc["start"], doc["end"]), ("2026-11", "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z"))
            self.assertFalse(doc["complete"])  # monitoring started on 10 November
            a = doc["datasets"]["a"]
            # ok 30 + 60 + 30 (last check until month end), bad 30
            self.assertEqual(a["downtime_min"], 30)
            self.assertEqual(a["available_pct"], 80.0)
            self.assertEqual(a["days"], 30)
            self.assertEqual(a["incidents"], 1)
            self.assertEqual([x["start"] for x in doc["incidents"]], ["2026-11-10T10:30:00Z"])
            raw = json.loads(gzip.open(os.path.join(d, "history", "2026-11.json.gz")).read())
            self.assertEqual(len(raw["history_items"]), 4)
            self.assertEqual(len(raw["history"]), 1)
            # second run of the month: nothing overwritten
            self.assertIsNone(m.archive_month(self.CFG, history, [], [], t("2026-12-01T00:37"), d))

    def test_complete_month(self):
        import tempfile
        items = [{"key": "a", "checked": "2026-11-01T00:07:00Z", "status": "ok"}]
        with tempfile.TemporaryDirectory() as d:
            doc = json.load(open(m.archive_month(self.CFG, [], items, [], t("2026-12-01T00:07"), d)))
            self.assertTrue(doc["complete"])

    def test_nothing_without_checks_of_the_month(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(m.archive_month(self.CFG, [], [], [], t("2026-12-01T00:07"), d))


class RunCompleteness(unittest.TestCase):
    CFG = {"key": "icon", "collection": "c", "run_check": {
        "interval_min": 180, "last_horizon": "P1DT09H00M00S", "last_horizon_by_hour": {"3": "P1DT21H00M00S"},
        "complete_max_min": 180, "complete_max_min_by_hour": {"3": 210}}}

    def run_(self, counts, ref, now):
        count = lambda r, h: counts.get((m.iso(r), h), 0)
        return m.run_completeness(None, self.CFG, t(ref), t(now), count=count)

    def test_complete(self):
        counts = {("2026-11-30T06:00:00Z", "P0DT00H00M00S"): 200, ("2026-11-30T06:00:00Z", "P1DT09H00M00S"): 200,
                  ("2026-11-30T03:00:00Z", "P1DT21H00M00S"): 200}  # 03 UTC run: longer horizon
        r = self.run_(counts, "2026-11-30T06:00", "2026-11-30T09:00")
        self.assertEqual((r["ref"], r["files"], r["expected"], r["complete"]), ("2026-11-30T06:00:00Z", 200, 200, True))

    def test_in_progress_rates_previous_run(self):
        counts = {("2026-11-30T09:00:00Z", "P0DT00H00M00S"): 120, ("2026-11-30T09:00:00Z", "P1DT09H00M00S"): 0,
                  ("2026-11-30T06:00:00Z", "P1DT09H00M00S"): 200}
        r = self.run_(counts, "2026-11-30T09:00", "2026-11-30T10:30")
        self.assertEqual((r["ref"], r["complete"]), ("2026-11-30T06:00:00Z", True))

    def test_gaps_after_publication_time(self):
        counts = {("2026-11-30T06:00:00Z", "P0DT00H00M00S"): 200, ("2026-11-30T06:00:00Z", "P1DT09H00M00S"): 150,
                  ("2026-11-30T03:00:00Z", "P1DT21H00M00S"): 200}
        r = self.run_(counts, "2026-11-30T06:00", "2026-11-30T09:30")
        self.assertEqual((r["ref"], r["files"], r["expected"], r["complete"]), ("2026-11-30T06:00:00Z", 150, 200, False))

    def test_nothing_found(self):
        self.assertIsNone(self.run_({}, "2026-11-30T06:00", "2026-11-30T09:30"))

    def test_gaps_make_up_to_date_model_delayed(self):
        c = {"key": "icon", "collection": "c", "group": "E", "metric": "age", "ok_max_min": 240, "warn_max_min": 480,
             "run_check": self.CFG["run_check"]}
        now = t("2026-11-30T09:30")
        run = {"ref": "2026-11-30T06:00:00Z", "files": 150, "expected": 200, "complete": False}
        with mock.patch.object(m, "measure_item", return_value={"updated": t("2026-11-30T08:00"), "run": run,
                                                              "model_run": "2026-11-30T06:00:00Z"}), \
             mock.patch.object(m, "newest_access", return_value={"ok": True, "host": "h", "http_status": 206}):
            row, _, *_ = m.check_item("api", c, now)
        self.assertEqual(row["status"], "warn")
        self.assertEqual((row["reason"], row["detail"]), ("run_incomplete", "150/200"))
        self.assertEqual(row["run_ref"], "2026-11-30T06:00:00Z")


class CountFiles(unittest.TestCase):
    """Files of a model run at one horizon are counted once, even if published twice."""

    @staticmethod
    def item(variable, perturbed, suffix):
        return {"id": f"{variable}-{perturbed}-{suffix}",
                "properties": {"forecast:variable": variable, "forecast:perturbed": perturbed}}

    def count(self, *pages):
        import io
        import json
        answers = [io.BytesIO(json.dumps(
            {"features": p, "links": [{"rel": "next", "body": {"cursor": str(i)}}] if i + 1 < len(pages) else []}
        ).encode()) for i, p in enumerate(pages)]
        with mock.patch.object(m.urllib.request, "urlopen", side_effect=answers):
            return m.count_files("https://api", "c", t("2026-12-20T15:00"), "P0DT00H00M00S")

    def test_control_and_perturbed_are_separate_files(self):
        self.assertEqual(self.count([self.item("T_2M", False, "a"), self.item("T_2M", True, "b")]), 2)

    def test_published_twice_counts_once(self):
        first = [self.item(v, p, "a") for v in ("T_2M", "TOT_PREC") for p in (False, True)]
        second = [self.item(v, p, "b") for v in ("T_2M", "TOT_PREC") for p in (False, True)]
        self.assertEqual(self.count(first, second), 4)  # duplicates on another page

    def test_items_without_parameter_count_individually(self):
        self.assertEqual(self.count([{"id": "x", "properties": {}}, {"id": "y", "properties": {}}]), 2)


class CorrectionUnknown(unittest.TestCase):
    def test_excluded_from_availability_and_counts(self):
        import tempfile
        cfg = {"items": [dict(AGE, realtime=True)]}
        items = [{"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "bad", "value_min": 66},
                 {"key": "a", "checked": "2026-11-10T11:00:00Z", "status": "ok", "value_min": 5},
                 {"key": "a", "checked": "2026-11-10T11:30:00Z", "status": "ok", "value_min": 5}]
        history = [{"checked": "2026-11-10T10:00:00Z", "monitored_total": 1, "monitored_ok": 0, "realtime_total": 1, "realtime_ok": 0}]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"items": [{"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "unknown", "value_min": None}]}, f)
        m.apply_corrections(cfg, f.name, history, items)
        os.unlink(f.name)
        self.assertEqual(items[0]["status"], "unknown")
        self.assertEqual((history[0]["monitored_total"], history[0]["realtime_total"]), (0, 0))
        a = m.availability(cfg, items, [], t("2026-11-10T12:00"))["a"]
        self.assertEqual((a["available_pct"], a["downtime_min"], a["since"]), (100.0, 0, "2026-11-10T11:00:00Z"))
        self.assertEqual(m.build_incidents(cfg, items, t("2026-11-10T12:00"))["incidents"], [])


class CorrectionPeriod(unittest.TestCase):
    def test_period_sets_status_and_keeps_value(self):
        cfg = {"items": [dict(AGE)]}
        items = [{"key": "a", "checked": "2026-10-31T23:50:00Z", "status": "ok", "value_min": 5},
                 {"key": "a", "checked": "2026-11-30T10:00:00Z", "status": "warn", "value_min": 50500},
                 {"key": "b", "checked": "2026-11-30T10:00:00Z", "status": "warn", "value_min": 7},
                 {"key": "a", "checked": "2026-12-02T00:00:00Z", "status": "warn", "value_min": 50600}]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"items": [{"key": "a", "from": "2026-11-01T00:00:00Z", "until": "2026-12-02T00:00:00Z", "status": "pause"}]}, f)
        m.apply_corrections(cfg, f.name, [], items)
        os.unlink(f.name)
        self.assertEqual([(r["status"], r["value_min"]) for r in items],
                         [("ok", 5), ("pause", 50500), ("warn", 7), ("warn", 50600)])


class Rearchive(unittest.TestCase):
    CFG = {"items": [dict(AGE)]}

    def test_overwrites_with_corrected_history(self):
        with tempfile.TemporaryDirectory() as d:
            items = [{"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "warn"},
                     {"key": "a", "checked": "2026-11-10T11:00:00Z", "status": "ok"}]
            m.archive_month(self.CFG, [], items, [], t("2026-12-01T00:07"), d)
            items[0]["status"] = "ok"  # corrected later
            later = t("2026-12-01T09:00")
            self.assertIsNone(m.archive_month(self.CFG, [], items, [], later, d))  # normal run: kept
            path = m.archive_month(self.CFG, [], items, [], later, d, month="2026-11")
            doc = json.load(open(path))
            self.assertTrue(doc["recomputed"])
            self.assertEqual(doc["datasets"]["a"]["delayed_min"], 0)

    def test_refused_when_history_shorter_or_month_open(self):
        with tempfile.TemporaryDirectory() as d:
            items = [{"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "ok"},
                     {"key": "a", "checked": "2026-11-20T10:00:00Z", "status": "ok"}]
            m.archive_month(self.CFG, [], items, [], t("2026-12-01T00:07"), d)
            with self.assertRaises(ValueError):
                m.archive_month(self.CFG, [], items[1:], [], t("2026-12-16T00:00"), d, month="2026-11")
            with self.assertRaises(ValueError):
                m.archive_month(self.CFG, [], items, [], t("2026-12-16T00:00"), d, month="2026-12")
            with self.assertRaises(ValueError):
                m.archive_month(self.CFG, [], items, [], t("2026-12-16T00:00"), d, month="2026-13")


class NewestFilled(unittest.TestCase):
    def test_looks_further_back_then_asks_again(self):
        empty = [{"id": f"e{i}", "assets": {}, "properties": {"updated": "2026-12-01T07:48:00Z"}} for i in range(50)]
        filled = {"id": "f", "assets": {"x": {}}, "properties": {"updated": "2026-12-01T07:16:54Z"}}
        calls = []
        def newest(api, coll, n):
            calls.append(n)
            if len(calls) <= 2:
                return empty[:n]  # first round: catalogue being written
            return ([] if n == 6 else []) + [filled]
        with mock.patch.object(m, "newest_items", side_effect=newest), mock.patch.object(m.time, "sleep") as sl:
            f = m.newest_filled_item("api", "c")
        self.assertEqual(f["id"], "f")
        self.assertEqual(calls, [6, 50, 6])
        sl.assert_called_once_with(60)

    def test_found_among_50_without_waiting(self):
        items = [{"id": f"e{i}", "assets": {}} for i in range(10)] + [{"id": "f", "assets": {"x": {}}}]
        with mock.patch.object(m, "newest_items", side_effect=lambda a, c, n: items[:n]), \
             mock.patch.object(m.time, "sleep") as sl:
            self.assertEqual(m.newest_filled_item("api", "c")["id"], "f")
        sl.assert_not_called()


class AvailabilityYear(unittest.TestCase):
    CFG = {"items": [dict(AGE, show_availability=True)]}

    def write_month(self, d, name, dataset):
        os.makedirs(os.path.join(d, "availability"), exist_ok=True)
        with open(os.path.join(d, "availability", name + ".json"), "w") as f:
            json.dump({"month": name, "datasets": {"a": dataset}}, f)

    def test_archive_and_current_month_added_up(self):
        with tempfile.TemporaryDirectory() as d:
            # January from the archive (exact minutes): 31 days, of which 60 min down
            jan = 31 * 1440
            self.write_month(d, "2027-01", {"since": "2027-01-01T00:07:00Z", "incidents": 1, "minutes":
                                            {"ok": jan - 60 - 7, "warn": 0, "bad": 60, "pause": 0, "unknown": 0}})
            # February from the history: up to date since the first check
            items = [{"key": "a", "checked": "2027-02-01T00:07:00Z", "status": "ok"},
                     {"key": "a", "checked": "2027-02-01T00:52:00Z", "status": "ok"}]
            now = t("2027-02-01T01:07")
            y = m.availability_year(self.CFG, items, [], now, archive_dir=d)["a"]
            self.assertEqual(y["year"], 2027)
            self.assertEqual(y["since"], "2027-01-01T00:07:00Z")
            self.assertEqual(y["downtime_min"], 60)
            self.assertEqual(y["incidents"], 1)
            # 7 min at the start of February without a check
            self.assertEqual(y["minutes"]["unknown"], 7)
            self.assertNotIn("months_missing", y)
            self.assertNotIn("approximate", y)
            ok = jan - 67 + 60
            self.assertEqual(y["available_pct"], math.floor(10000 * ok / (ok + 60)) / 100)

    def test_missing_month_counts_as_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            self.write_month(d, "2027-01", {"since": "2027-01-01T00:00:00Z", "minutes":
                                            {"ok": 31 * 1440, "warn": 0, "bad": 0, "pause": 0, "unknown": 0}})
            items = [{"key": "a", "checked": "2027-03-01T00:00:00Z", "status": "ok"}]
            y = m.availability_year(self.CFG, items, [], t("2027-03-01T01:00"), archive_dir=d)["a"]
            self.assertEqual(y["months_missing"], ["2027-02"])
            self.assertEqual(y["unknown_h"], 28 * 24)
            self.assertEqual(y["available_pct"], 100.0)

    def test_old_archive_without_minutes_is_approximate(self):
        with tempfile.TemporaryDirectory() as d:
            self.write_month(d, "2026-11", {"since": "2026-11-10T00:00:00Z", "observed_h": 10.0,
                                            "downtime_min": 30, "delayed_min": 0, "unknown_h": 0.0})
            items = [{"key": "a", "checked": "2026-12-01T00:07:00Z", "status": "ok"}]
            y = m.availability_year(self.CFG, items, [], t("2026-12-01T00:17"), archive_dir=d)["a"]
            self.assertTrue(y["approximate"])
            # 570 of 600 minutes in November, 10 in December
            self.assertEqual(y["available_pct"], math.floor(10000 * 580 / 610) / 100)
            self.assertNotIn("months_missing", y)  # January to October: before monitoring started

    def test_monthly_availability_has_minutes(self):
        items = [{"key": "a", "checked": "2026-11-30T11:00:00Z", "status": "ok"},
                 {"key": "a", "checked": "2026-11-30T11:30:00Z", "status": "pause"}]
        a = m.availability(self.CFG, items, [], t("2026-11-30T12:00"))["a"]
        self.assertEqual(a["minutes"], {"ok": 30, "warn": 0, "bad": 0, "pause": 30, "unknown": 0})


class ErrorOrigin(unittest.TestCase):
    """Data availability: only errors of a service count as down, errors of the monitor as unknown."""
    cfg = CheckItem.cfg
    now = CheckItem.now

    def check(self, error):
        with mock.patch.object(m, "measure_item", side_effect=error), mock.patch.object(m, "newest_access"), \
                mock.patch("sys.stderr"), mock.patch("builtins.print"):
            return m.check_item("api", self.cfg, self.now)

    def test_service_errors_make_it_down(self):
        import urllib.error
        for e in (urllib.error.URLError("refused"), TimeoutError(), json.JSONDecodeError("x", "", 0),
                  urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None)):
            row, _, origin = self.check(e)
            self.assertEqual((row["status"], row["reason"], origin), ("bad", "check_failed", "service"), e)

    def test_monitor_errors_are_unknown(self):
        for e in (KeyError("properties"), TypeError(), IndexError()):
            row, error, origin = self.check(e)
            self.assertEqual((row["status"], row["reason"], row["detail"], origin),
                             ("unknown", "monitor_error", type(e).__name__, "monitor"))

    def test_unknown_time_does_not_count(self):
        cfg = {"items": [AGE]}
        items = [{"key": "a", "checked": "2026-11-10T10:00:00Z", "status": "ok"},
                 {"key": "a", "checked": "2026-11-10T10:30:00Z", "status": "unknown"},
                 {"key": "a", "checked": "2026-11-10T11:00:00Z", "status": "bad"}]
        a = m.availability(cfg, items, [], t("2026-11-10T11:30"))["a"]
        self.assertEqual(a["minutes"], {"ok": 30.0, "warn": 0.0, "bad": 30.0, "pause": 0.0, "unknown": 30.0})
        self.assertEqual(a["available_pct"], 50.0)


CAT = {"key": "svc-catalog", "kind": "catalog", "hosts": ["data.geo.admin.ch"]}
S3 = {"key": "svc-cscs-s3", "kind": "s3", "url": "https://rgw.cscs.ch/", "hosts": ["rgw.cscs.ch"]}
UP = {"ok": True, "http_status": 200, "response_ms": 120}


def dl(host, ok, status):
    return {"access": {"ok": ok, "host": host, "http_status": status, **({} if ok else {"error": f"HTTP {status}"})}}


class Services(unittest.TestCase):
    cfg = {"services": [CAT, S3], "reference_url": "https://ref/"}

    def run_(self, rows, **probes):
        return {r["key"]: r for r in m.check_services(self.cfg, "https://api", rows,
                                                      probes={"collections": UP, "search": UP,
                                                              "endpoint:svc-cscs-s3": UP, "reference": UP, **probes})}

    def test_all_operational(self):
        r = self.run_([dl("data.geo.admin.ch", True, 206), dl("rgw.cscs.ch", True, 206)])
        self.assertEqual((r["svc-catalog"]["status"], r["svc-cscs-s3"]["status"]), ("ok", "ok"))
        self.assertEqual(r["svc-cscs-s3"]["downloads"], "1/1 downloads ok")

    def test_catalog_down(self):
        r = self.run_([], collections={"ok": False, "http_status": 503, "error": "HTTP 503"})
        self.assertEqual(r["svc-catalog"]["status"], "bad")
        self.assertIn("collections: HTTP 503", r["svc-catalog"]["detail"])

    def test_s3_down_by_downloads_although_gateway_answers(self):
        r = self.run_([dl("rgw.cscs.ch", False, 503), dl("rgw.cscs.ch", False, None)])
        self.assertEqual(r["svc-cscs-s3"]["status"], "bad")
        self.assertEqual(r["svc-catalog"]["status"], "ok")

    def test_single_missing_file_is_not_a_service_outage(self):
        r = self.run_([dl("rgw.cscs.ch", False, 404)])
        self.assertEqual(r["svc-cscs-s3"]["status"], "ok")

    def test_one_successful_download_is_enough(self):
        r = self.run_([dl("rgw.cscs.ch", False, 503), dl("rgw.cscs.ch", True, 206)])
        self.assertEqual(r["svc-cscs-s3"]["status"], "ok")

    def test_monitor_offline_is_unknown(self):
        down = {"ok": False, "http_status": None, "error": "URLError"}
        r = self.run_([], collections=down, search=down, reference=down)
        self.assertEqual({x["status"] for x in r.values()}, {"unknown"})

    def test_probe_s3_gateway_403_counts_as_operational(self):
        import urllib.error
        err = urllib.error.HTTPError("https://rgw.cscs.ch/", 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            res = m.probe("https://rgw.cscs.ch/", tries=1, accept=lambda st, b: st < 500)
        self.assertEqual((res["ok"], res["http_status"]), (True, 403))
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError()):
            res = m.probe("https://rgw.cscs.ch/", tries=1, accept=lambda st, b: st < 500)
        self.assertEqual((res["ok"], res["error"]), (False, "TimeoutError"))


class ServiceAvailability(unittest.TestCase):
    cfg = {"items": [AGE], "services": [CAT]}

    def test_time_weighted_with_outages(self):
        items = [{"key": "svc-catalog", "checked": f"2026-11-10T10:{mm}:00Z", "status": st}
                 for mm, st in (("00", "ok"), ("15", "bad"), ("30", "ok"), ("45", "bad"))]
        a = m.availability(self.cfg, items, [], t("2026-11-10T11:00"), entries=self.cfg["services"])["svc-catalog"]
        self.assertEqual((a["available_pct"], a["downtime_min"], a["incidents"]), (50.0, 30, 2))
        # datasets are not mixed with services
        self.assertNotIn("svc-catalog", m.availability(self.cfg, items, [], t("2026-11-10T11:00")))

    def test_year_reads_services_from_archive(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "availability"))
            with open(os.path.join(d, "availability", "2027-01.json"), "w") as f:
                json.dump({"datasets": {"a": {"minutes": {"ok": 60, "warn": 0, "bad": 0, "pause": 0}}},
                           "services": {"svc-catalog": {"minutes": {"ok": 90, "warn": 0, "bad": 10, "pause": 0},
                                                        "since": "2027-01-01T00:00:00Z", "incidents": 1}}}, f)
            y = m.availability_year(self.cfg, [{"key": "a", "checked": "2027-02-01T00:00:00Z", "status": "ok"}], [],
                                    t("2027-02-01T00:10"), archive_dir=d, entries=self.cfg["services"],
                                    section="services")["svc-catalog"]
        self.assertEqual((y["available_pct"], y["downtime_min"], y["incidents"]), (90.0, 10, 1))


class ComponentStatus(unittest.TestCase):
    def test_vocabulary(self):
        self.assertEqual([m.component_status(s) for s in ("ok", "warn", "bad", "pause", "static", "unknown")],
                         ["operational", "degradedPerformance", "majorOutage", "underMaintenance", None, None])
        # groups and overall: down only partly unless every rated dataset is down
        self.assertEqual(m.component_status("bad", ["ok", "bad"]), "partialOutage")
        self.assertEqual(m.component_status("bad", ["bad", "bad"]), "majorOutage")
        self.assertEqual(m.component_status("warn", ["ok", "warn"]), "degradedPerformance")

    def test_incident(self):
        self.assertEqual(m.incident_component_status({"severity": "warn", "layer": "catalog"}), "degradedPerformance")
        self.assertEqual(m.incident_component_status({"severity": "bad", "layer": "delivery"}), "partialOutage")
        self.assertEqual(m.incident_component_status({"severity": "bad", "layer": "catalog"}), "majorOutage")


def _write_archive(d, month, items, incidents=()):
    import gzip
    os.makedirs(os.path.join(d, "history"), exist_ok=True)
    os.makedirs(os.path.join(d, "availability"), exist_ok=True)
    with gzip.open(os.path.join(d, "history", f"{month}.json.gz"), "wt", encoding="utf-8") as f:
        json.dump({"month": month, "history": [], "history_items": items}, f)
    with open(os.path.join(d, "availability", f"{month}.json"), "w", encoding="utf-8") as f:
        json.dump({"month": month, "incidents": list(incidents)}, f)


def _inc(start, end, key="a", sev="bad"):
    return {"id": start.replace(":", "").replace("-", "") + "-" + key, "start": start, "end": end, "ongoing": end is None,
            "severity": sev, "layer": "dataset", "datasets": [{"key": key, "start": start, "end": end}]}


class DailySummary(unittest.TestCase):
    def test_days_from_archive_and_history(self):
        archived = [{"key": "a", "checked": "2026-11-30T23:52:00Z", "status": "ok"},
                    {"key": "a", "checked": "2026-11-30T23:37:00Z", "status": "bad"},
                    {"key": "a", "checked": "2026-08-01T00:00:00Z", "status": "ok"}]  # older than 90 days
        history = [{"key": "a", "checked": "2026-11-30T23:52:00Z", "status": "ok"},  # also archived: once
                   {"key": "a", "checked": "2026-12-14T00:07:00Z", "status": "warn"},
                   {"key": "a", "checked": "2026-12-14T00:22:00Z", "status": "pause"},
                   {"key": "svc-catalog", "checked": "2026-12-14T00:07:00Z", "status": "ok"}]
        with tempfile.TemporaryDirectory() as d:
            _write_archive(d, "2026-11", archived)
            doc = m.daily_summary(history, t("2026-12-20T10:00"), archive_dir=d)
        self.assertEqual(doc["first_check"], "2026-08-01T00:00:00Z")
        days = {x["day"]: x for x in doc["daily"]}
        self.assertEqual(sorted(days), ["2026-11-30", "2026-12-14"])
        self.assertEqual(days["2026-11-30"], {"day": "2026-11-30", "checks": 2, "items": {"a": [1, 0, 1, 0]}})
        self.assertEqual(days["2026-12-14"]["items"], {"a": [0, 1, 0, 1], "svc-catalog": [1, 0, 0, 0]})
        self.assertEqual(days["2026-12-14"]["checks"], 2)

    def test_without_archive(self):
        doc = m.daily_summary([{"key": "a", "checked": "2026-12-20T09:52:00Z", "status": "ok"}], t("2026-12-20T10:00"))
        self.assertEqual([x["day"] for x in doc["daily"]], ["2026-12-20"])


class IncidentHistory(unittest.TestCase):
    def test_archive_before_history_then_current(self):
        old = _inc("2026-11-13T13:39:03Z", "2026-11-13T14:14:39Z")
        # archived, but within the history: the current version counts
        both = _inc("2026-11-20T10:00:00Z", "2026-11-20T11:00:00Z")
        # archived and cut off by the retention: the archived version counts, the cut one is left out
        cut_old = _inc("2026-11-14T22:00:00Z", "2026-11-15T03:00:00Z")
        cut_new = _inc("2026-11-15T00:07:00Z", "2026-11-15T03:00:00Z")
        new = _inc("2026-12-18T17:25:00Z", "2026-12-18T18:16:00Z", key="b", sev="warn")
        history = [{"key": "a", "checked": "2026-11-15T00:07:00Z", "status": "bad"}]
        with tempfile.TemporaryDirectory() as d:
            _write_archive(d, "2026-11", [], [old, both, cut_old])
            got = m.incident_history(d, [new, both, cut_new], history)
        self.assertEqual([x["id"] for x in got], [new["id"], both["id"], cut_old["id"], old["id"]])

    def test_without_archive(self):
        x = _inc("2026-12-18T17:25:00Z", None)
        self.assertEqual(m.incident_history(None, [x], []), [x])
