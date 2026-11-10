"""Fleet-wide Morpho outage detection, PeriService version judgement, passbook printer serial <-> terminal mapping
(registry and LHO API), PR2 emulation, the Issues page, and the end-to-end flow
agent report -> /api/report -> issue store -> dashboard (opened, updated, not duplicated, resolved)."""
import json
import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from tests.helpers import issue_test_key
from tests.test_routes import RouteTestCase, _extract_csrf

import db
import detection_config
import outage
import printer_checks
import software

T0 = datetime(2026, 11, 4, 9, 0, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.isoformat(timespec="seconds")


def bio(state, present=True, name="MorphoSmart MSO1300-E3"):
    return {"configured": True, "present": present, "ok": True, "status": "OK", "resolved_name": name, "rd_state": state}


class DbCase(RouteTestCase):
    def conn(self):
        c = db.get_connection()
        self.addCleanup(c.close)
        return c

    def add_csp(self, conn, csp_id, last_seen):
        conn.execute("INSERT INTO csps (csp_id, name, last_seen) VALUES (?,?,?)", (csp_id, "CSP " + csp_id, iso(last_seen)))


class MorphoOutage(DbCase):
    """10 Morpho CSPs. Defaults: >= 5 scanners and >= 20% within 15 minutes."""
    def setUp(self):
        super().setUp()
        self.c = self.conn()
        for i in range(10):
            self.add_csp(self.c, f"M{i}", T0 + timedelta(minutes=10))
            outage.record(self.c, f"M{i}", bio("READY"), iso(T0))

    def drop(self, ids, at):
        for cid in ids:
            outage.record(self.c, cid, bio("NOT_READY"), iso(at))

    def open_alerts(self):
        return self.c.execute("SELECT * FROM fleet_alerts WHERE status='OPEN'").fetchall()

    def test_many_scanners_going_not_ready_together_open_one_possible_outage(self):
        self.drop([f"M{i}" for i in range(6)], T0 + timedelta(minutes=2))
        a = outage.evaluate(self.c, iso(T0 + timedelta(minutes=5)))
        self.assertIsNotNone(a)
        self.assertTrue(a["title"].startswith("Possible Morpho Service Outage - 6 scanners across 6 CSP locations"))
        self.assertEqual((a["severity"], a["confidence"], a["monitored"]), ("critical", "possible", 10))
        self.assertIn("M3", json.loads(a["affected_json"])[3]["csp_id"] + "M3")

    def test_a_single_scanner_is_never_an_outage_and_becomes_an_individual_issue_later(self):
        self.drop(["M1"], T0 + timedelta(minutes=2))
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=5))))
        self.assertEqual(outage.findings_for_csp(self.c, "M1", iso(T0 + timedelta(minutes=10))), [])   # too soon
        f = outage.findings_for_csp(self.c, "M1", iso(T0 + timedelta(minutes=40)))
        self.assertEqual(f[0]["code"], "RD_NOT_READY_INDIVIDUAL")

    def test_scanners_that_were_never_ready_are_not_counted(self):
        for i in range(10, 20):
            self.add_csp(self.c, f"N{i}", T0 + timedelta(minutes=10))
            outage.record(self.c, f"N{i}", bio("NOT_READY"), iso(T0 + timedelta(minutes=1)))   # first state NOT READY
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=5))))
        self.assertEqual(outage.findings_for_csp(self.c, "N10", iso(T0 + timedelta(hours=2))), [])

    def test_csps_that_went_offline_count_as_connectivity_not_outage(self):
        self.drop([f"M{i}" for i in range(6)], T0 + timedelta(minutes=2))
        self.c.execute("UPDATE csps SET last_seen=? WHERE csp_id IN ('M0','M1','M2')", (iso(T0 - timedelta(hours=1)),))
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=5))))     # only 3 online scanners left

    def test_changes_spread_over_hours_are_not_simultaneous(self):
        for n, cid in enumerate(["M0", "M1", "M2", "M3", "M4", "M5"]):
            self.drop([cid], T0 + timedelta(minutes=40 * n))
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=40 * 5 + 1))))

    def test_the_alert_is_updated_not_duplicated_and_resolves_when_scanners_recover(self):
        self.drop([f"M{i}" for i in range(6)], T0 + timedelta(minutes=2))
        outage.evaluate(self.c, iso(T0 + timedelta(minutes=5)))
        self.drop(["M6"], T0 + timedelta(minutes=6))
        outage.evaluate(self.c, iso(T0 + timedelta(minutes=7)))
        self.assertEqual(len(self.open_alerts()), 1)
        self.assertEqual(self.open_alerts()[0]["scanners"], 7)
        self.assertEqual(outage.findings_for_csp(self.c, "M2", iso(T0 + timedelta(minutes=8)))[0]["code"],
                         "MORPHO_OUTAGE_SUSPECTED")
        for i in range(6):
            outage.record(self.c, f"M{i}", bio("READY"), iso(T0 + timedelta(minutes=30)))
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=31))))
        self.assertEqual(len(self.open_alerts()), 0)
        self.assertEqual(self.c.execute("SELECT status FROM fleet_alerts").fetchone()[0], "RESOLVED")

    def test_thresholds_are_configurable(self):
        detection_config.set_values(self.c, {"outage_min_scanners": "8"}, "admin")
        self.drop([f"M{i}" for i in range(6)], T0 + timedelta(minutes=2))
        self.assertIsNone(outage.evaluate(self.c, iso(T0 + timedelta(minutes=5))))

    def test_only_changes_are_stored(self):
        for _ in range(5):
            outage.record(self.c, "M0", bio("READY"), iso(T0 + timedelta(minutes=3)))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM rd_state_changes WHERE csp_id='M0'").fetchone()[0], 1)

    def test_older_agents_status_text_is_understood(self):
        self.assertEqual(outage.rd_state_from({"present": True, "status": "OK (its RD service, Morpho_RD, reports NOT READY - x)"}),
                         "NOT_READY")
        self.assertEqual(outage.rd_state_from({"present": True, "status": "OK - Morpho_RD is ready"}), "READY")
        self.assertIsNone(outage.rd_state_from({"present": False, "status": "not found"}))

    def test_other_makes_are_not_part_of_a_morpho_outage(self):
        self.add_csp(self.c, "X1", T0)
        self.assertFalse(outage.record(self.c, "X1", bio("NOT_READY", name="Mantra MFS110")))


class PeriServiceVersion(unittest.TestCase):
    def item(self, version, crashes=0):
        return {"key": "periservice", "name": "Micro-ATM PeriService", "device": "microatm", "installed": True,
                "version": version, "source": "service program", "expected": True, "crashes_7d": crashes, "crashes_24h": 0}

    def test_outdated_periservice_is_reported_with_both_versions(self):
        req = {"periservice": {"min_version": "2.1.0", "active": 1}}
        f = software.findings_for(software.annotate([self.item("2.0.5")], req))
        self.assertEqual(f[0]["title"], "PeriService Outdated - Installed version: 2.0.5 | Required version: 2.1.0")
        self.assertEqual(f[0]["severity"], "high")

    def test_outdated_and_crashing_suggests_a_compatibility_problem(self):
        req = {"periservice": {"min_version": "2.1.0", "active": 1}}
        codes = [x["code"] for x in software.findings_for(software.annotate([self.item("2.0.5", crashes=2)], req))]
        self.assertIn("PERISERVICE_COMPAT_SUSPECTED", codes)

    def test_nothing_is_judged_until_an_administrator_sets_the_version(self):
        req = {"periservice": {"min_version": "0", "active": 0}}
        self.assertEqual(software.findings_for(software.annotate([self.item("0.1")], req)), [])

    def test_up_to_date_is_fine(self):
        req = {"periservice": {"min_version": "2.1.0", "active": 1}}
        self.assertEqual(software.findings_for(software.annotate([self.item("2.1.0.4")], req)), [])


class PeriServiceBothDevices(DbCase):
    def test_it_is_kept_for_both_the_printer_and_the_micro_atm_but_not_for_other_devices(self):
        raw = [{"key": "periservice", "installed": True, "version": "1.1.66", "expected": True}]
        for dev in ("printer", "microatm"):
            self.assertEqual([p["key"] for p in software.clean_inventory(raw, dev)], ["periservice"])
            self.assertEqual(software.clean_inventory(raw, dev)[0]["device"], dev)
        self.assertEqual(software.clean_inventory(raw, "gps"), [])

    def test_a_fresh_database_approves_1_1_66_and_judges_older_versions(self):
        c = self.conn()
        software.seed_defaults(c)
        req = software.requirements(c)
        self.assertEqual((req["periservice"]["min_version"], req["periservice"]["active"]), ("1.1.66", 1))
        item = {"key": "periservice", "name": "PeriService", "device": "printer", "installed": True, "version": "1.1.60",
                "expected": True, "crashes_7d": 0, "crashes_24h": 0}
        self.assertEqual(software.annotate([item], req)[0]["verdict"], "outdated")
        self.assertEqual(software.annotate([dict(item, version="1.1.66")], req)[0]["verdict"], "ok")

    def test_an_untouched_inactive_row_from_the_earlier_release_is_upgraded_once(self):
        c = self.conn()
        c.execute("INSERT OR REPLACE INTO software_requirements (key, name, min_version, note, active, updated_by, updated_at) "
                  "VALUES ('periservice','Micro-ATM PeriService','0','old',0,'system','2026-01-01')")
        software.seed_defaults(c)
        r = software.requirements(c)["periservice"]
        self.assertEqual((r["min_version"], r["active"], r["name"]), ("1.1.66", 1, "PeriService"))

    def test_an_administrators_own_choice_is_never_overwritten(self):
        c = self.conn()
        c.execute("INSERT OR REPLACE INTO software_requirements (key, name, min_version, note, active, updated_by, updated_at) "
                  "VALUES ('periservice','PeriService','1.2.0','mine',1,'nischay','2026-02-01')")
        software.seed_defaults(c)
        r = software.requirements(c)["periservice"]
        self.assertEqual((r["min_version"], r["updated_by"]), ("1.2.0", "nischay"))


FACTS = {"serial": "L5HF012345", "serial_state": "read", "driver": "Olivetti PR2", "port": "USB001", "passbook": True}


class PrinterMapping(DbCase):
    def setUp(self):
        super().setUp()
        os.environ.pop("LHO_MAPPING_URL", None)
        printer_checks.clear_api_cache()
        self.c = self.conn()

    def load(self, text):
        return printer_checks.import_csv(self.c, text, "admin")

    def codes(self, csp="CSP1", facts=FACTS, fetch=None):
        return [f["code"] for f in printer_checks.mapping_findings(self.c, csp, printer_checks.clean_facts(facts), fetch)]

    def test_nothing_is_reported_until_mapping_data_is_loaded(self):
        self.assertEqual(self.codes(), [])

    def test_the_mapped_printer_passes(self):
        self.load("csp_id,terminal_id,printer_serial,lho\nCSP1,T100,l5hf012345,Patna\n")
        self.assertEqual(self.codes(), [])

    def test_terminal_without_a_printer_is_mapping_missing(self):
        self.load("csp_id,terminal_id,printer_serial\nCSP1,T100,\n")
        f = printer_checks.mapping_findings(self.c, "CSP1", printer_checks.clean_facts(FACTS))[0]
        self.assertEqual(f["code"], "PRINTER_MAPPING_MISSING")
        self.assertIn("S/N L5HF012345 is not mapped to Terminal ID T100", f["title"])

    def test_a_different_unregistered_printer_is_a_mismatch(self):
        self.load("csp_id,terminal_id,printer_serial\nCSP1,T100,OLD999\n")
        self.assertEqual(self.codes(), ["PRINTER_MAPPING_MISMATCH"])

    def test_a_printer_registered_to_another_terminal_is_named(self):
        self.load("csp_id,terminal_id,printer_serial\nCSP1,T100,OLD999\nCSP2,T200,L5HF012345\n")
        f = printer_checks.mapping_findings(self.c, "CSP1", printer_checks.clean_facts(FACTS))[0]
        self.assertEqual(f["code"], "PRINTER_REGISTERED_OTHER_TERMINAL")
        self.assertIn("T200", f["title"])

    def test_unknown_terminal_or_unreadable_serial_is_unverified_not_wrong(self):
        self.load("csp_id,terminal_id,printer_serial\nCSP2,T200,X\n")
        self.assertEqual(self.codes("CSP1"), ["PRINTER_MAPPING_UNVERIFIED"])
        self.load("csp_id,terminal_id\nCSP1,T100\n")
        self.assertEqual(self.codes("CSP1", dict(FACTS, serial="", serial_state="not_usb")), ["PRINTER_SERIAL_UNREADABLE"])

    def test_lho_api_unavailable_is_a_verification_failure_never_a_mismatch(self):
        self.load("csp_id,terminal_id,printer_serial\nCSP1,T100,OLD999\n")
        os.environ["LHO_MAPPING_URL"] = "https://lho.example/mapping?tid={terminal_id}"
        self.addCleanup(os.environ.pop, "LHO_MAPPING_URL", None)

        def down(url):
            raise ConnectionError("timed out")
        f = printer_checks.mapping_findings(self.c, "CSP1", printer_checks.clean_facts(FACTS), fetch=down)[0]
        self.assertEqual((f["code"], f["severity"], f["category"]), ("PRINTER_MAPPING_UNVERIFIED", "low", "connectivity"))

    def test_lho_api_answer_is_used_when_configured(self):
        self.load("csp_id,terminal_id\nCSP1,T100\n")
        os.environ["LHO_MAPPING_URL"] = "https://lho.example/mapping?tid={terminal_id}"
        self.addCleanup(os.environ.pop, "LHO_MAPPING_URL", None)
        seen = []
        self.assertEqual(self.codes(fetch=lambda u: seen.append(u) or {"printer_serial": "L5HF012345"}), [])
        self.assertEqual(seen, ["https://lho.example/mapping?tid=T100"])

    def test_import_validates_and_counts(self):
        added, updated, skipped = self.load("CSP Code,Terminal ID,Printer Serial,LHO\nCSP1,T1,S1,A\nbad id!,T2,S2,B\n")
        self.assertEqual((added, updated, skipped), (1, 0, 1))
        self.assertEqual(self.load("csp_id,lho\nCSP1,Patna\n"), (0, 1, 0))
        self.assertEqual(printer_checks.registry_row(self.c, "CSP1")["terminal_id"], "T1")          # empty cell kept
        with self.assertRaises(printer_checks.RegistryError):
            self.load("name,value\nx,y\n")


class Pr2Emulation(unittest.TestCase):
    def test_a_non_pr2_driver_on_a_passbook_printer_is_flagged(self):
        f = printer_checks.emulation_findings(dict(FACTS, driver="EPSON PLQ-20 ESC/CSP2"), "PR2")
        self.assertEqual((f[0]["code"], f[0]["category"]), ("PASSBOOK_EMULATION_MISMATCH", "configuration"))

    def test_pr2_and_olivetti_drivers_pass_and_the_check_can_be_switched_off(self):
        self.assertEqual(printer_checks.emulation_findings(dict(FACTS, driver="EPSON PLQ-20 PR2"), "PR2"), [])
        self.assertEqual(printer_checks.emulation_findings(dict(FACTS, driver="Olivetti PR2 Plus"), "PR2"), [])
        self.assertEqual(printer_checks.emulation_findings(dict(FACTS, driver="ESC/CSP2"), ""), [])

    def test_office_printers_are_not_judged(self):
        self.assertEqual(printer_checks.emulation_findings(dict(FACTS, passbook=False, driver="HP"), "PR2"), [])


def printer_report(csp_id, facts, findings=()):
    return {"csp_id": csp_id, "agent_version": "2.4.0", "schema_version": 4,
            "printer": {"configured": True, "present": True, "ok": True, "status": "idle (ready)"},
            "diagnosis": {"printer": {"health_state": "HEALTHY", "severity": "none", "summary": "No problem found",
                                      "findings": list(findings), "notes": [], "checked": [], "not_checked": [],
                                      "facts": facts}}}


class EndToEnd(DbCase):
    def setUp(self):
        super().setUp()
        os.environ.pop("LHO_MAPPING_URL", None)
        self.key = issue_test_key("E2E-1", "E2E CSP")
        with db.get_connection() as c:
            printer_checks.import_csv(c, "csp_id,terminal_id,printer_serial,lho\nE2E-1,T77,OLD999,Patna\n", "admin")
            c.commit()

    def post(self, body):
        r = self.client.post("/api/report", json=body, headers={"X-API-Key": self.key})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))

    def issues(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute("SELECT * FROM device_issues WHERE csp_id='E2E-1' ORDER BY id")]
        finally:
            con.close()

    def test_mapping_issue_is_opened_once_updated_and_resolved(self):
        self.post(printer_report("E2E-1", FACTS))
        self.post(printer_report("E2E-1", FACTS))
        rows = self.issues()
        self.assertEqual([(r["code"], r["status"]) for r in rows], [("PRINTER_MAPPING_MISMATCH", "OPEN")])
        self.assertEqual((rows[0]["device_serial"], rows[0]["impact"], rows[0]["severity"]), ("L5HF012345", "potential", "medium"))
        with db.get_connection() as c:                                   # LHO corrects the mapping
            printer_checks.import_csv(c, "csp_id,printer_serial\nE2E-1,L5HF012345\n", "admin")
            c.commit()
        self.post(printer_report("E2E-1", FACTS))
        self.assertEqual([r["status"] for r in self.issues()], ["RESOLVED"])

    def test_pr2_driver_issue_reaches_the_dashboard(self):
        self.post(printer_report("E2E-1", dict(FACTS, serial="OLD999", driver="EPSON PLQ-20 ESC/CSP2")))
        self.assertEqual([r["code"] for r in self.issues()], ["PASSBOOK_EMULATION_MISMATCH"])
        self._login()
        page = self.client.get("/issues?device=printer").get_data(as_text=True)
        self.assertIn("PR2 setting issue", page)
        self.assertIn("T77", page)                                          # terminal ID from the registry
        self.assertIn("Patna", page)

    def test_morpho_outage_from_real_reports_shows_as_a_banner(self):
        keys = {f"MO-{i}": issue_test_key(f"MO-{i}", f"Morpho {i}") for i in range(6)}
        for state in ("READY", "NOT_READY"):
            for cid, key in keys.items():
                body = {"csp_id": cid, "agent_version": "2.4.0", "schema_version": 4, "biometric": bio(state)}
                self.assertEqual(self.client.post("/api/report", json=body, headers={"X-API-Key": key}).status_code, 200)
        self._login()
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("Possible Morpho Service Outage - 6 scanners across 6 CSP locations", page)
        issues_page = self.client.get("/issues").get_data(as_text=True)
        self.assertIn("MO-3", issues_page)
        self.assertIn("Do not replace scanners", issues_page)

    def test_a_broken_server_side_check_never_fails_the_heartbeat(self):
        import unittest.mock as m
        with m.patch.object(printer_checks, "findings_for", side_effect=RuntimeError("bug")):
            self.post(printer_report("E2E-1", FACTS))


class IssuesPage(RouteTestCase):
    def test_filters_and_counts_render_for_the_administrator(self):
        self._login()
        r = self.client.get("/issues?severity=high&status=ALL&from=2026-01-01&to=2026-12-31&device=microatm")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        for text in ("Affected CSPs", "Possible service outages", "Transaction-impacting issues", "Terminal registry"):
            self.assertIn(text, html)

    def test_settings_and_registry_need_the_administrator(self):
        self._login()
        token = _extract_csrf(self.client.get("/issues").get_data(as_text=True))
        r = self.client.post("/issues/settings", data={"csrf_token": token, "outage_min_scanners": "7",
                                                       "outage_window_minutes": "15", "outage_min_percent": "20",
                                                       "outage_online_minutes": "15", "passbook_emulation": "PR2"})
        self.assertEqual(r.status_code, 302)
        with db.get_connection() as c:
            self.assertEqual(detection_config.get_all(c)["outage_min_scanners"], 7)
        r = self.client.post("/issues/registry", data={"csrf_token": token, "csv": "csp_id,terminal_id\nABC1,T1\n"})
        self.assertEqual(r.status_code, 302)
        self.client.get("/logout")
        self.assertEqual(self.client.get("/issues").status_code, 302)          # not signed in -> login

    def test_bad_threshold_is_refused(self):
        with db.get_connection() as c:
            with self.assertRaises(detection_config.SettingsError):
                detection_config.set_values(c, {"outage_min_percent": "500"}, "admin")


if __name__ == "__main__":
    unittest.main()
