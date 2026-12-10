"""Growth intelligence step 2: trend maths, opportunity rules and honesty limits. Synthetic data only."""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from growth_intel import analytics, ingest
from tests.test_diagnosis import DiagBase
from tests.test_users import UsersBase

TODAY = date(2026, 11, 11)
COLS = ["CSP ID", "Circle (LHO)", "Relationship Manager", "CSP Category", "Terminal Status", "mATM Status (Yes/No)",
        "Passbook Printer Status", "Last login date",
        "Total Transaction Count July'26", "Total Transaction Count August'26", "Total Transaction Count September'26",
        "mATM Transaction Count July'26", "mATM Transaction Count August'26",
        "MTD Passbook printing count Jul'26", "MTD Passbook printing count Aug'26",
        "Total Login Day (Jul'26)", "Total Login Day (Aug'26)", "Jul'26", "Aug'26"]
GROUP = [""] * 17 + ["CSP Commission", ""]
DEFAULT = {"CSP ID": "1A850001", "Circle (LHO)": "Patna", "Relationship Manager": "A", "CSP Category": "Basic CSP", "Terminal Status": "Active",
           "mATM Status (Yes/No)": "No", "Passbook Printer Status": "No", "Last login date": "2026-09-02",
           "Total Transaction Count July'26": 100, "Total Transaction Count August'26": 100, "Total Transaction Count September'26": 5,
           "mATM Transaction Count July'26": 0, "mATM Transaction Count August'26": 0,
           "MTD Passbook printing count Jul'26": 0, "MTD Passbook printing count Aug'26": 0,
           "Total Login Day (Jul'26)": None, "Total Login Day (Aug'26)": 25, "Jul'26": 6000, "Aug'26": 6000}


def sheet(*rows):
    return [GROUP, COLS] + [[dict(DEFAULT, **r).get(c) for c in COLS] for r in rows]


def row(code, **kw):
    return dict({"CSP ID": code}, **kw)


def add_fleet(conn, *codes, first_seen="2026-10-10"):
    """Put CSPs on the Fleet page (a csps row = an agent is registered)."""
    for c in codes:
        conn.execute("INSERT OR IGNORE INTO csps (csp_id, name, first_seen) VALUES (?,?,?)", (c, "Fleet " + c[-3:], first_seen))
    conn.commit()


IMPACT_COLS = ["CSP ID", "Last login date", "Total Transaction Count June'26", "Total Transaction Count July'26",
               "Total Transaction Count August'26", "Total Transaction Count September'26", "Jun'26", "Jul'26", "Aug'26"]
IMPACT_GROUP = ["", "", "", "", "", "", "CSP Commission", "", ""]


def impact_grid(n_fleet=6, n_control=22):
    """Fleet CSPs grow +50% from June to August, the others +10%. Returns (grid, fleet_codes)."""
    fleet = [f"1A8600{i:02d}" for i in range(n_fleet)]
    control = [f"1A8700{i:02d}" for i in range(n_control)]
    rows = [[c, "2026-09-02", 100, 120, 150, 5, 6000, 7000, 9000] for c in fleet] + [[c, "2026-09-02", 100, 105, 110, 5, 6000, 6300, 6600] for c in control]
    return [IMPACT_GROUP, IMPACT_COLS] + rows, fleet


class Maths(unittest.TestCase):
    def test_classify(self):
        c = analytics.classify
        self.assertEqual(c(None, 5, 30), "insufficient")
        self.assertEqual(c(0, 0, 30), "inactive")
        self.assertEqual(c(0, 10, 30), "started")
        self.assertEqual(c(50, 0, 30), "stopped")
        self.assertEqual(c(10, 3, 30), "low_base")                 # earlier volume too small for a percentage
        self.assertEqual(c(100, 120, 30), "growing")
        self.assertEqual(c(100, 80, 30), "declining")
        self.assertEqual(c(100, 95, 30), "stable")
        self.assertEqual(analytics.pct_change(0, 5), None)
        self.assertEqual(analytics.pct_change(200, 150), -25.0)

    def test_bands_match_the_growth_platform(self):
        self.assertEqual([analytics.band_id(x) for x in (None, 0, 999, 1000, 5000, 15000)],
                         ["UNKNOWN", "REVIVE", "REVIVE", "LOW", "MID", "STRONG"])


class Opportunities(unittest.TestCase):
    def setUp(self):
        from tests.helpers import make_test_app
        self.app, self.path = make_test_app()
        self.conn = db.get_connection()
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        self.addCleanup(self.conn.close)

    def run_sheet(self, *rows):
        res = ingest.import_grid(self.conn, sheet(*rows), "upload")
        self.conn.commit()
        self.assertEqual(res["status"], "ok", res)
        rep = analytics.build_report(self.conn, today=TODAY)
        return {r["code"]: r for r in rep["rows"]}, rep

    def test_the_partial_month_is_never_the_current_month(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 60}))
        t = rows["1A850001"]["txn"]
        self.assertEqual((t["prev_month"], t["cur_month"], t["label"]), ("2026-07", "2026-08", "declining"))   # Sep (partial) ignored

    def test_decline_without_an_agent_is_customer_engagement_and_states_its_limits(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 60}))
        r = rows["1A850001"]
        o = r["primary"]
        self.assertEqual((o["category"], o["priority"], r["diagnosis_level"]), ("Customer Engagement", "High", "none"))
        text = " ".join(o["evidence"])
        self.assertIn("no agent", text)
        self.assertIn("Login days are not available for two complete months", text)
        self.assertNotIn("confirmed", text.lower())

    def test_fewer_working_days_is_not_called_decline(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count July'26": 200, "Total Transaction Count August'26": 100,
                                                    "Total Login Day (Jul'26)": 24, "Total Login Day (Aug'26)": 12}))
        t = rows["1A850001"]["txn"]
        self.assertEqual((t["basis"], t["label"]), ("per_login_day", "stable"))
        self.assertFalse([o for o in rows["1A850001"]["opportunities"] if o["category"] == "Customer Engagement"])

    def test_small_volumes_are_not_judged(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count July'26": 10, "Total Transaction Count August'26": 2}))
        self.assertEqual(rows["1A850001"]["txn"]["label"], "low_base")
        self.assertFalse([o for o in rows["1A850001"]["opportunities"] if o["category"] in ("Customer Engagement", "Transaction Recovery")])

    def test_a_device_issue_in_the_data_period_is_a_possible_link_never_confirmed(self):
        self.conn.execute("INSERT INTO csps (csp_id, name) VALUES ('1A850001', 'Test CSP')")
        self.conn.execute("INSERT INTO device_issues (csp_id, device, code, first_seen, last_seen) VALUES ('1A850001','biometric','RD_NOT_RESPONDING','2026-08-10','2026-08-12')")
        self.conn.commit()
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 60}))
        r = rows["1A850001"]
        self.assertEqual((r["diagnosis_level"], r["primary"]["category"], r["primary"]["kind"]), ("possible_link", "Device Reliability", "technical"))
        self.assertIn("possible link", " ".join(r["primary"]["evidence"]))
        self.assertEqual(r["name"], "Test CSP")

    def test_an_issue_after_the_data_period_is_not_linked(self):
        self.conn.execute("INSERT INTO csps (csp_id, name) VALUES ('1A850001', 'T')")
        self.conn.execute("INSERT INTO device_issues (csp_id, device, code, first_seen, last_seen) VALUES ('1A850001','biometric','RD_NOT_RESPONDING','2026-10-20','2026-10-21')")
        self.conn.commit()
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 60}))
        r = rows["1A850001"]
        self.assertEqual(r["diagnosis_level"], "after_data")
        self.assertEqual(r["primary"]["category"], "Customer Engagement")

    def test_recurring_outcomes_count_only_with_enough_cases(self):
        self.conn.execute("INSERT INTO csps (csp_id, name) VALUES ('1A850001', 'T')")
        for i in range(3):
            self.conn.execute("INSERT INTO diagnosis_outcomes (csp_id, device, code, first_seen, resolved_at, resolution, received_at) VALUES ('1A850001','microatm','NOT_CONNECTED',?,?,'self_resolved','x')",
                              (f"2026-08-{10 + i}T10:00:00+00:00", f"2026-08-{10 + i}T11:00:00+00:00"))
        self.conn.commit()
        ctx = analytics.device_context(self.conn, "2026-09-02", today=date(2026, 9, 10))
        self.assertEqual(ctx["1A850001"]["recurring"][0]["cases"], 3)
        self.assertEqual(analytics.device_context(self.conn, "2026-09-02", today=date(2027, 3, 1))["1A850001"]["recurring"], [])   # outside 90 days

    def test_micro_atm_present_but_unused(self):
        rows, _ = self.run_sheet(row("1A850001", **{"mATM Status (Yes/No)": "Yes"}))
        cats = [o["category"] for o in rows["1A850001"]["opportunities"]]
        self.assertIn("Micro-ATM Transaction Growth", cats)
        rows, _ = self.run_sheet(row("1A850002", **{"mATM Status (Yes/No)": "No"}))                    # no device: never a Micro-ATM opportunity
        self.assertNotIn("Micro-ATM Transaction Growth", [o["category"] for o in rows["1A850002"]["opportunities"]])

    def test_improving_operator_is_low_priority_sustain_growth(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 150, "Aug'26": 9000}))
        o = rows["1A850001"]["primary"]
        self.assertEqual((o["category"], o["priority"]), ("Sustain Growth", "Low"))

    def test_commission_decline_and_inactive_terminal(self):
        rows, _ = self.run_sheet(row("1A850001", **{"Aug'26": 3000}), row("1A850002", **{"Terminal Status": "Inactive"}))
        self.assertIn("Commission Improvement", [o["category"] for o in rows["1A850001"]["opportunities"]])
        self.assertIn("Operational Support", [o["category"] for o in rows["1A850002"]["opportunities"]])

    def test_commission_falling_to_zero_is_flagged(self):
        rows, rep = self.run_sheet(row("1A850001", **{"Aug'26": 0}))
        o = [o for o in rows["1A850001"]["opportunities"] if o["category"] == "Commission Improvement"]
        self.assertEqual((len(o), o[0]["priority"]), (1, "High"))
        self.assertEqual(rep["overview"]["commission_declining"], 1)

    def test_no_hardware_pitch_is_ever_produced(self):
        rows, _ = self.run_sheet(row("1A850001"), row("1A850002", **{"mATM Status (Yes/No)": "Yes", "Aug'26": 100, "Jul'26": 100}))
        for r in rows.values():
            for o in r["opportunities"]:
                self.assertIn("no commercial offer", o["eligibility"])
                self.assertNotIn("38,350", o["action"])

    def test_overview_counts_come_from_the_rows(self):
        rows, rep = self.run_sheet(row("1A850001", **{"Total Transaction Count August'26": 60}), row("1A850002", **{"Total Transaction Count August'26": 150}),
                                   row("1A850003"))
        ov = rep["overview"]
        self.assertEqual((ov["total"], ov["txn_declining"], ov["txn_growing"], ov["txn_stable"]), (3, 1, 1, 1))
        self.assertEqual(ov["monitored"], 0)

    def test_stale_data_is_reported_by_the_report_inputs(self):
        self.run_sheet(row("1A850001"))
        self.assertTrue(ingest.freshness(self.conn, today=TODAY)["stale"])

    def test_no_data_means_no_report(self):
        self.assertIsNone(analytics.build_report(self.conn))

    def test_category_medians_need_enough_peers(self):
        many = [row(f"1A8500{i:02d}", **{"Aug'26": 20000, "Jul'26": 20000}) for i in range(10)] + [row("1A850099", **{"Aug'26": 2000, "Jul'26": 2000})]
        rows, rep = self.run_sheet(*many)
        self.assertEqual(rep["medians"]["Basic CSP"]["peers"], 11)
        self.assertIn("Income Growth", [o["category"] for o in rows["1A850099"]["opportunities"]])


class Pages(DiagBase):
    def load(self, *rows, fleet=True):
        with db.get_connection() as conn:
            res = ingest.import_grid(conn, sheet(*rows), "upload")
            conn.commit()
            if fleet:                                                    # the Business growth tab lists only CSPs that are on the Fleet page
                add_fleet(conn, *[dict(DEFAULT, **r)["CSP ID"] for r in rows])
        self.assertEqual(res["status"], "ok", res)

    def test_pages_need_an_administrator(self):
        for url in ("/diagnosis-outcomes?view=growth", "/diagnosis-outcomes/growth.csv", "/diagnosis-outcomes/growth/1A850001", "/growth-opportunities"):
            self.assertEqual(self.client.get(url).status_code, 302, url)

    def test_empty_state_and_navigation(self):
        self._login()
        page = self.client.get("/diagnosis-outcomes?view=growth").get_data(as_text=True)
        self.assertIn("No Calling Sheet data has been imported yet", page)
        self.assertIn("Business growth", page)                                          # the tab, inside Diagnosis outcomes
        self.assertNotIn("Growth Opportunities", page)                                  # no separate sidebar page any more
        problems = self.client.get("/diagnosis-outcomes").get_data(as_text=True)
        self.assertIn("Business growth", problems)                                      # the tab link is there for administrators
        self.assertIn("What happened to each problem", problems)                         # and the original page is intact

    def test_table_filters_and_detail_page(self):
        self._login()
        self.load(row("1A850001", **{"Total Transaction Count August'26": 60}), row("1A850002", **{"Circle (LHO)": "Lucknow"}),
                  row("1A850003", **{"Total Transaction Count August'26": 150, "Aug'26": 9000}))
        page = self.client.get("/diagnosis-outcomes?view=growth&only=1").get_data(as_text=True)
        self.assertIn("1A850001", page)
        self.assertIn("Customer Engagement", page)
        self.assertNotIn("1A850002", page)                                            # no suggestion for it, hidden when asked
        self.assertIn("1A850002", self.client.get("/diagnosis-outcomes?view=growth&only=0&lho=Lucknow").get_data(as_text=True))
        self.assertNotIn("1A850001", self.client.get("/diagnosis-outcomes?view=growth&only=0&lho=Lucknow").get_data(as_text=True))
        self.assertIn("1A850003", self.client.get("/diagnosis-outcomes?view=growth&priority=Low").get_data(as_text=True))
        detail = self.client.get("/diagnosis-outcomes/growth/1A850001")
        self.assertEqual(detail.status_code, 200)
        text = detail.get_data(as_text=True)
        self.assertIn("Month by month", text)
        self.assertIn("(partial)", text)
        self.assertIn("never used for comparisons", text)

    def test_unknown_and_malformed_codes_are_404_and_hostile_filters_are_harmless(self):
        self._login()
        self.load(row("1A850001"))
        for code in ("1A999999", "x", "1A85000%27%20OR%201=1"):
            self.assertEqual(self.client.get("/diagnosis-outcomes/growth/" + code).status_code, 404, code)
        for q in ("?q=%27%3Bdrop%20table", "?lho=%3Cscript%3E", "?trend=zzz", "?priority=%25"):
            self.assertEqual(self.client.get("/diagnosis-outcomes?view=growth&" + q.lstrip("?")).status_code, 200, q)

    def test_csv_downloads_and_neutralises_formulas(self):
        self._login()
        self.load(row("1A850001", **{"Total Transaction Count August'26": 60, "Circle (LHO)": "=cmd|calc"}))
        r = self.client.get("/diagnosis-outcomes/growth.csv?only=0")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content_type.startswith("text/csv"))
        text = r.get_data(as_text=True)
        self.assertIn("1A850001", text)
        self.assertIn("'=cmd|calc", text)
        self.assertNotRegex(text, r"(^|,)=cmd")

    def test_sheet_text_is_escaped_on_the_page(self):
        self._login()
        self.load(row("1A850001", **{"CSP Category": "<script>alert(1)</script>", "Total Transaction Count August'26": 60}))
        page = self.client.get("/diagnosis-outcomes/growth/1A850001").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_a_failed_import_is_shown_and_the_old_data_stays(self):
        self._login()
        self.load(row("1A850001"))
        with db.get_connection() as conn:
            ingest.import_grid(conn, [["bad"], ["file"]], "upload")
            conn.commit()
        page = self.client.get("/diagnosis-outcomes?view=growth&only=0").get_data(as_text=True)
        self.assertIn("latest sheet import failed", page)
        self.assertIn("1A850001", page)


    def test_the_first_url_redirects_into_the_tab(self):
        self._login()
        r = self.client.get("/growth-opportunities?lho=Patna")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/diagnosis-outcomes", r.headers["Location"])
        self.assertIn("view=growth", r.headers["Location"])

    def test_the_pc_page_links_to_business_growth_only_when_the_sheet_has_that_csp(self):
        self._login()
        self.load(row("1A850001"), fleet=False)
        self.conn_exec("INSERT INTO csps (csp_id, name) VALUES ('1A850001', 'In sheet')")
        self.conn_exec("INSERT INTO csps (csp_id, name) VALUES ('1A859999', 'Not in sheet')")
        self.assertIn("Business growth for this CSP", self.client.get("/csp/1A850001").get_data(as_text=True))
        self.assertNotIn("Business growth for this CSP", self.client.get("/csp/1A859999").get_data(as_text=True))

    def conn_exec(self, sql):
        with db.get_connection() as conn:
            conn.execute(sql)
            conn.commit()


class FleetOnly(Pages):
    def test_only_csps_on_the_fleet_page_are_listed(self):
        self._login()
        self.load(row("1A850001", **{"Total Transaction Count August'26": 60}), row("1A850002", **{"Total Transaction Count August'26": 60}), fleet=False)
        self.conn_exec("INSERT INTO csps (csp_id, name, first_seen) VALUES ('1A850001', 'On fleet', '2026-10-10')")
        self.conn_exec("INSERT INTO csps (csp_id, name, first_seen) VALUES ('1A859999', 'On fleet, not in the sheet', '2026-10-11')")
        page = self.client.get("/diagnosis-outcomes?view=growth&only=0").get_data(as_text=True)
        self.assertIn("1A850001", page)
        self.assertNotIn("1A850002", page)                                          # in the sheet, but no agent
        self.assertIn("2 on the Fleet page", page)
        self.assertIn("1 not in the sheet", page)
        self.assertIn("1A859999", page)                                             # on Fleet, so listed even though the sheet lacks it
        self.assertIn("Not in the imported Calling Sheet", self.client.get("/diagnosis-outcomes/growth/1A859999").get_data(as_text=True))
        csv = self.client.get("/diagnosis-outcomes/growth.csv?only=0").get_data(as_text=True)
        self.assertIn("1A850001", csv)
        self.assertNotIn("1A850002", csv)
        self.assertIn("1A859999", csv)
        self.assertEqual(self.client.get("/diagnosis-outcomes/growth/1A850002").status_code, 404)
        self.assertEqual(self.client.get("/diagnosis-outcomes/growth/1A850001").status_code, 200)

    def test_without_a_complete_month_after_the_agent_the_page_says_so(self):
        self._login()
        self.load(row("1A850001"))                                                  # agent since 2026-10-10; the sheet's complete months end in August
        page = self.client.get("/diagnosis-outcomes?view=growth").get_data(as_text=True)
        self.assertIn("Has the agent helped?", page)
        self.assertIn("Not measurable yet", page)
        detail = self.client.get("/diagnosis-outcomes/growth/1A850001").get_data(as_text=True)
        self.assertIn("Not measurable yet", detail)
        self.assertIn("2026-10-10", detail)

    def test_with_enough_months_the_page_shows_the_observed_difference_with_its_caution(self):
        self._login()
        grid, fleet = impact_grid()
        with db.get_connection() as conn:
            ingest.import_grid(conn, grid, "upload")
            add_fleet(conn, *fleet, first_seen="2026-07-10")
        page = self.client.get("/diagnosis-outcomes?view=growth&only=0").get_data(as_text=True)
        self.assertIn("observed difference", page)
        self.assertIn("not proof that the agent caused it", page)
        self.assertIn("+40.0 points", page)
        self.assertNotIn("1A870000", page)                                           # the comparison group is never listed
        detail = self.client.get("/diagnosis-outcomes/growth/1A860000").get_data(as_text=True)
        self.assertIn("+50.0%", detail)


class Impact(Opportunities):
    def grid(self, first_seen, n_fleet=6, n_control=22):
        grid, fleet = impact_grid(n_fleet, n_control)
        res = ingest.import_grid(self.conn, grid, "upload")
        self.conn.commit()
        self.assertEqual(res["status"], "ok", res)
        add_fleet(self.conn, *fleet, first_seen=first_seen)
        return fleet

    def test_the_observed_difference_between_fleet_and_other_csps(self):
        self.grid("2026-07-10")
        rep = analytics.build_report(self.conn, today=TODAY, fleet_only=True)
        self.assertEqual(rep["impact"]["status"], "ok")
        m = rep["impact"]["metrics"]
        for key in ("total_txn", "commission"):
            self.assertEqual((m[key]["fleet_median"], m[key]["control_median"], m[key]["difference"]), (50.0, 10.0, 40.0), key)
        self.assertFalse(m["matm_txn"]["enough"])                                    # no such column in this sheet
        self.assertEqual({r["code"][:6] for r in rep["rows"]}, {"1A8600"})            # only fleet CSPs are listed
        one = rep["rows"][0]["impact"]
        self.assertEqual((one["status"], one["metrics"]["total_txn"]["pct"]), ("ok", 50.0))
        self.assertEqual(one["metrics"]["total_txn"]["before_months"], ["2026-06"])
        self.assertEqual(one["metrics"]["total_txn"]["after_months"], ["2026-08"])    # the install month and the partial month are left out

    def test_a_summary_needs_enough_csps_on_both_sides(self):
        self.grid("2026-07-10", n_fleet=3)
        m = analytics.build_report(self.conn, today=TODAY)["impact"]["metrics"]["total_txn"]
        self.assertFalse(m["enough"])

    def test_not_measurable_when_there_is_no_month_after_or_before(self):
        self.grid("2026-10-10")
        self.assertEqual(analytics.build_report(self.conn, today=TODAY)["impact"]["status"], "waiting")
        self.conn.execute("UPDATE csps SET first_seen='2026-06-05'")
        self.conn.commit()
        self.assertEqual(analytics.build_report(self.conn, today=TODAY)["impact"]["status"], "no_before")

    def test_no_fleet_means_no_comparison(self):
        grid, _ = impact_grid()
        ingest.import_grid(self.conn, grid, "upload")
        self.conn.commit()
        rep = analytics.build_report(self.conn, today=TODAY, fleet_only=True)
        self.assertEqual((rep["rows"], rep["impact"]["status"]), ([], "no_fleet"))


class ViewerAccess(UsersBase):
    """Read-only RM / DC accounts must never see commission or transaction figures."""
    def test_viewers_get_the_normal_page_and_nothing_else(self):
        with db.get_connection() as conn:
            ingest.import_grid(conn, sheet(row("1A850001", **{"Total Transaction Count August'26": 60})), "upload")
            conn.commit()
        self.viewer_ready()
        r = self.client.get("/diagnosis-outcomes?view=growth")
        page = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("What happened to each problem", page)                             # the usual problems page
        self.assertNotIn("Business growth", page)
        self.assertNotIn("Data freshness", page)
        self.assertNotIn("1A850001", page)
        self.assertEqual(self.client.get("/diagnosis-outcomes/growth.csv").status_code, 403)
        self.assertEqual(self.client.get("/diagnosis-outcomes/growth/1A850001").status_code, 403)


if __name__ == "__main__":
    unittest.main()
