"""Rules for outage issues (scripts/outage_issue.py). Run: python3 -m unittest discover -s tests"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import outage_issue as oi  # noqa: E402

NOW = dt.datetime(2026, 12, 18, 15, 0, tzinfo=dt.timezone.utc)
REALTIME = {"smn": {"en": "Automatic weather stations"}, "radar-rzc": {"en": "Radar precipitation RZC"}}


def ago(minutes):
    return oi.iso(NOW - dt.timedelta(minutes=minutes))


def ds(key, start_min, dur_min=None, severity="bad"):
    """Dataset episode that started `start_min` ago; ongoing without `dur_min`."""
    return {"key": key, "start": ago(start_min), "end": ago(start_min - dur_min) if dur_min is not None else None,
            "severity": severity, "reasons": ["no_update"]}


def incident(start_min, datasets, layer="dataset", dur_min=None):
    ongoing = dur_min is None
    return {"id": f"inc{start_min}", "start": ago(start_min), "end": None if ongoing else ago(start_min - dur_min),
            "ongoing": ongoing, "duration_min": dur_min if dur_min is not None else start_min, "severity": "bad",
            "layer": layer, "datasets": datasets}


def found(incidents, outcome="success", history=()):
    return oi.outages(outcome, list(history), incidents, REALTIME, NOW)


def issue(number, o, state="open"):
    return {"number": number, "state": state, "body": oi.body(o, NOW, REALTIME)}


class StacApi(unittest.TestCase):
    def test_total_outage_after_15_minutes(self):
        self.assertEqual(found([], "failure", [{"checked": ago(14)}]), [])
        f = found([], "failure", [{"checked": ago(60)}, {"checked": ago(21)}])
        self.assertEqual([o["kind"] for o in f], ["total"])
        self.assertEqual(f[0]["start"], NOW - dt.timedelta(minutes=21))

    def test_catalog_incident_after_15_minutes(self):
        self.assertEqual(found([incident(10, [ds("smn", 10)], layer="catalog")]), [])
        f = found([incident(20, [ds("smn", 20)], layer="catalog")])
        self.assertEqual([o["kind"] for o in f], ["catalog"])


class Realtime(unittest.TestCase):
    def test_realtime_dataset_down_after_30_minutes(self):
        self.assertEqual(found([incident(30, [ds("smn", 30)])]), [])
        f = found([incident(31, [ds("smn", 31)])])
        self.assertEqual([o["kind"] for o in f], ["realtime"])

    def test_other_datasets_and_delays_do_not_count(self):
        self.assertEqual(found([incident(120, [ds("climate-normals", 120)])]), [])
        self.assertEqual(found([incident(120, [ds("smn", 120, severity="warn")])]), [])

    def test_only_long_realtime_datasets_are_listed(self):
        f = found([incident(90, [ds("smn", 90), ds("radar-rzc", 30), ds("climate-normals", 90)], layer="delivery")])
        self.assertEqual([d["key"] for d in f[0]["datasets"]], ["smn"])
        self.assertIn("2 further dataset(s)", oi.body(f[0], NOW, REALTIME))

    def test_ended_short_episode_does_not_count(self):
        self.assertEqual(found([incident(200, [ds("smn", 200, 30)], dur_min=30)]), [])


class Plan(unittest.TestCase):
    def test_create_then_update_then_close(self):
        f = found([incident(50, [ds("smn", 50)])])
        self.assertEqual([a[0] for a in oi.plan(f, [], NOW, "success")], ["create"])
        self.assertEqual([a[0] for a in oi.plan(f, [issue(1, f[0])], NOW, "success")], ["update"])
        ended = found([incident(50, [ds("smn", 50, 48)], dur_min=48)])
        a = oi.plan(ended, [issue(1, f[0])], NOW, "success")
        self.assertEqual(a[0][0], "close")
        self.assertIn("48 min", a[0][2])

    def test_one_issue_per_outage(self):
        f = found([incident(50, [ds("smn", 50)]), incident(300, [ds("radar-rzc", 300)], layer="catalog")])
        self.assertEqual(sorted(a[1]["kind"] for a in oi.plan(f, [], NOW, "success")), ["catalog", "realtime"])

    def test_total_outage_closed_when_the_check_works_again(self):
        o = found([], "failure", [{"checked": ago(180)}])[0]
        self.assertEqual(oi.plan([], [issue(7, o)], NOW, "failure"), [])
        a = oi.plan([], [issue(7, o)], NOW, "success")
        self.assertEqual(a[0][0], "close")
        self.assertIn("3 h 0 min", a[0][2])

    def test_realtime_issue_not_closed_while_the_check_fails(self):
        o = found([incident(50, [ds("smn", 50)])])[0]
        total = found([], "failure", [{"checked": ago(30)}])
        actions = oi.plan(total, [issue(1, o)], NOW, "failure")
        self.assertEqual([a[0] for a in actions], ["create"])  # only the total outage

    def test_ended_outage_gets_one_issue_only(self):
        f = found([incident(300, [ds("smn", 300, 90)], dur_min=90)])
        self.assertEqual([a[0] for a in oi.plan(f, [], NOW, "success")], ["create"])
        self.assertEqual(oi.plan(f, [issue(8, f[0], "closed")], NOW, "success"), [])


class Text(unittest.TestCase):
    def test_swiss_time(self):
        self.assertEqual(oi.local(dt.datetime(2026, 12, 18, 12, 5, tzinfo=dt.timezone.utc)), "18.12.2026 13:05 (UTC+1)")
        self.assertEqual(oi.local(dt.datetime(2026, 7, 1, 12, 5, tzinfo=dt.timezone.utc)), "01.07.2026 14:05 (UTC+2)")

    def test_title_and_markers(self):
        o = found([incident(50, [ds("smn", 50)])])[0]
        self.assertTrue(oi.title(o, REALTIME).startswith("Real-time data outage from"))
        self.assertIn("Automatic weather stations", oi.title(o, REALTIME))
        m = oi.markers(oi.body(o, NOW, REALTIME))
        self.assertEqual((m["id"], m["kind"]), ("inc50", "realtime"))


if __name__ == "__main__":
    unittest.main()


class StatusPages(unittest.TestCase):
    SERVICES = [{"key": "svc-catalog", "kind": "catalog", "hosts": ["data.geo.admin.ch"], "provider": {"en": "FSDI"},
                 "status_page": "https://docs.geo.admin.ch/page/status-page.html"},
                {"key": "svc-cscs-s3", "kind": "s3", "hosts": ["rgw.cscs.ch"], "provider": {"en": "CSCS"},
                 "status_page": "https://status.cscs.ch/"}]

    def test_storage_at_cscs_links_cscs(self):
        o = {"kind": "realtime", "incident": {"layer": "storage", "hosts": ["rgw.cscs.ch"]}, "datasets": []}
        self.assertEqual(oi.status_pages(o, self.SERVICES), [("CSCS", "https://status.cscs.ch/")])

    def test_catalog_and_total_link_fsdi(self):
        for o in ({"kind": "total", "incident": None}, {"kind": "catalog", "incident": {"layer": "catalog"}}):
            self.assertEqual(oi.status_pages(o, self.SERVICES)[0][0], "FSDI")

    def test_download_failure_of_a_dataset_links_its_host(self):
        o = {"kind": "realtime", "incident": {"layer": "dataset"},
             "datasets": [{"details": ["HTTP 503, rgw.cscs.ch"]}]}
        self.assertEqual(oi.status_pages(o, self.SERVICES), [("CSCS", "https://status.cscs.ch/")])

    def test_fallback_without_config(self):
        self.assertEqual(oi.status_pages({"kind": "realtime", "incident": {"layer": "delivery"}}, None),
                         [("FSDI", oi.FSDI_STATUS)])
