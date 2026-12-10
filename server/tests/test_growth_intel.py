"""Growth intelligence step 1: reading the Calling Sheet grid into validated snapshots. Synthetic data only."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from growth_intel import ingest, sources

GROUP = ["", "", "", "CSP Commission", "", "", "CSP Income bracket", ""]
HEAD = ["CSP ID ", "CSP Name", "Circle (LHO)", "Apr'26", "May'26", "Sep'26 Target", "Apr'26", "May'26"]


def grid(extra_headers=(), extra_group=(), rows=None):
    head = HEAD + ["Total Transaction Count July'26", "mATM Transaction Count July'26", "MTD Passbook printing count Jul'26",
                   "Total Login Day (Aug'26)", "Last login date", "Total Accounts", "mATM Status (Yes/No)"] + list(extra_headers)
    group = GROUP + [""] * (len(head) - len(GROUP))
    data = rows if rows is not None else [
        ["1A850001", "Secret Name", "Patna", 1000.5, "1,00,390.77", 1000.5, "Rs5K-10K", "10K-25K", 120, 5, 0, 20, "2026-09-02", 150, "Yes"],
        ["1A850002", "Other Name", "Lucknow", 0, None, 0, "<5K", "<5K", 0, 0, 0, 0, "2026-08-30", None, "No"],
    ]
    return [group, head] + data


class Parse(unittest.TestCase):
    def test_columns_are_found_by_header_text_and_group(self):
        p = ingest.parse_grid(grid())
        got = {(c, m, mo): v for c, mo, m, v in p.metrics}
        self.assertEqual(got[("1A850001", "commission", "2026-04")], 1000.5)
        self.assertEqual(got[("1A850001", "commission", "2026-05")], 100390.77)      # Indian digit grouping
        self.assertEqual(got[("1A850001", "total_txn", "2026-07")], 120)
        self.assertEqual(got[("1A850001", "matm_txn", "2026-07")], 5)
        self.assertEqual(got[("1A850001", "passbook_prints", "2026-07")], 0)
        self.assertEqual(got[("1A850001", "login_days", "2026-08")], 20)
        # the income-bracket text under the same bare month headers and the "Sep'26 Target" column are never read as commission
        self.assertEqual({k[2] for k in got if k[1] == "commission"}, {"2026-04", "2026-05"})
        self.assertEqual(p.profiles[0]["lho"], "Patna")
        self.assertEqual(p.profiles[0]["matm_status"], "Yes")

    def test_blank_is_missing_and_zero_is_zero(self):
        got = {(c, m, mo): v for c, mo, m, v in ingest.parse_grid(grid()).metrics}
        self.assertEqual(got[("1A850002", "commission", "2026-04")], 0)
        self.assertNotIn(("1A850002", "commission", "2026-05"), got)

    def test_unreadable_numbers_are_left_empty_and_reported(self):
        rows = [["1A850001", "x", "Patna", "abc", 1, 1, "a", "b", 1, 1, 1, 1, "2026-09-02", 5, "Yes"]]
        p = ingest.parse_grid(grid(rows=rows))
        self.assertFalse([m for m in p.metrics if m[2] == "commission" and m[1] == "2026-04"])
        self.assertTrue(any("could not be read" in w for w in p.warnings))

    def test_bad_blank_and_duplicate_rows_are_skipped(self):
        r = ["", "n", "Patna", 1, 1, 1, "a", "b", 1, 1, 1, 1, "2026-09-02", 5, "Yes"]
        rows = [["1A850001"] + r[1:], ["1A850001"] + r[1:], ["TOTAL NETWORK"] + r[1:], [""] + r[1:], ["1A850003"] + r[1:]]
        p = ingest.parse_grid(grid(rows=rows))
        self.assertEqual([x["csp_code"] for x in p.profiles], ["1A850003"])             # the duplicated code is dropped entirely
        self.assertEqual((p.rows_total, p.rows_ok, p.rows_skipped), (5, 1, 4))
        self.assertTrue(any("Duplicate" in w for w in p.warnings))

    def test_data_age_and_partial_month(self):
        p = ingest.parse_grid(grid())
        self.assertEqual(p.data_as_of, "2026-09-02")
        self.assertEqual(p.partial_months, ["2026-09"])
        end = grid(rows=[["1A850001", "n", "P", 1, 1, 1, "a", "b", 1, 1, 1, 1, "2026-08-31", 5, "Yes"]])
        self.assertEqual(ingest.parse_grid(end).partial_months, [])

    def test_month_keys(self):
        self.assertEqual(ingest.month_key("July'26"), "2026-07")
        self.assertEqual(ingest.month_key("Jul'26"), "2026-07")
        self.assertIsNone(ingest.month_key("Target"))

    def test_numbers(self):
        self.assertEqual(ingest.parse_number("₹ 5,00,000"), 500000)
        self.assertEqual(ingest.parse_number("-3"), -3)
        self.assertIsNone(ingest.parse_number(""))
        self.assertIsNone(ingest.parse_number("No mATM"))
        self.assertIsNone(ingest.parse_number(True))

    def test_unreadable_layouts_fail_loudly(self):
        with self.assertRaises(ingest.LayoutError):
            ingest.parse_grid([["Name", "Phone"], ["a", "b"]])                                  # no CSP id column
        with self.assertRaises(ingest.LayoutError):
            ingest.parse_grid([["CSP ID", "Circle (LHO)"], ["1A850001", "Patna"]])              # no metric columns
        with self.assertRaises(ingest.LayoutError):
            ingest.parse_grid(grid(extra_headers=["Total Transaction Count July'26"]))          # two columns for one metric and month

    def test_the_old_header_wording_also_works(self):
        g = grid()
        g[1][0] = "CSP Code"
        self.assertEqual(len(ingest.parse_grid(g).profiles), 2)


class Storage(unittest.TestCase):
    def setUp(self):
        from tests.helpers import make_test_app
        self.app, self.path = make_test_app()
        self.conn = db.get_connection()
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        self.addCleanup(self.conn.close)

    def q(self, sql, *a):
        return [dict(r) for r in self.conn.execute(sql, a)]

    def test_import_stores_and_the_same_content_is_not_stored_twice(self):
        first = ingest.import_grid(self.conn, grid(), "reference_file", "t.ods", "tester")
        self.conn.commit()
        self.assertEqual((first["status"], first["rows_ok"]), ("ok", 2))
        again = ingest.import_grid(self.conn, grid(), "reference_file", "t.ods", "tester")
        self.conn.commit()
        self.assertEqual(again["status"], "unchanged")
        self.assertEqual(self.q("SELECT COUNT(*) n FROM gi_csp_profile")[0]["n"], 2)
        self.assertEqual([r["status"] for r in self.q("SELECT status FROM gi_snapshots ORDER BY id")], ["ok", "unchanged"])
        changed = grid()
        changed[2][8] = 999
        self.assertEqual(ingest.import_grid(self.conn, changed, "upload")["status"], "ok")

    def test_failed_import_is_recorded_and_the_last_good_snapshot_stays(self):
        good = ingest.import_grid(self.conn, grid(), "upload")
        bad = ingest.import_grid(self.conn, [["x"], ["y"]], "upload")
        self.conn.commit()
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(ingest.latest_snapshot(self.conn)["id"], good["snapshot_id"])
        self.assertTrue(self.q("SELECT error FROM gi_snapshots WHERE status='failed'")[0]["error"])

    def test_no_names_phones_or_emails_are_stored(self):
        ingest.import_grid(self.conn, grid(), "upload")
        self.conn.commit()
        for table in ("gi_csp_profile", "gi_csp_monthly", "gi_snapshots"):
            cols = {r["name"].lower() for r in self.q(f"PRAGMA table_info({table})")}
            self.assertFalse({c for c in cols if any(w in c for w in ("name", "mobile", "phone", "email"))}, table)
        dump = json.dumps([self.q(f"SELECT * FROM {t}") for t in ("gi_csp_profile", "gi_csp_monthly", "gi_snapshots")], default=str)
        self.assertNotIn("Secret Name", dump)
        self.assertNotIn("Other Name", dump)

    def test_freshness_does_not_assume_the_sheet_is_current(self):
        self.assertFalse(ingest.freshness(self.conn)["has_data"])
        ingest.import_grid(self.conn, grid(), "upload")
        self.conn.commit()
        old = ingest.freshness(self.conn, today=date(2026, 11, 11))
        self.assertTrue(old["stale"])
        self.assertEqual(old["age_days"], 70)
        self.assertFalse(ingest.freshness(self.conn, today=date(2026, 9, 10))["stale"])


class Readers(unittest.TestCase):
    def test_xlsx_round_trip(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Calling Sheet New"
        for r in grid():
            ws.append(r)
        d = tempfile.mkdtemp()
        path = os.path.join(d, "s.xlsx")
        wb.save(path)
        rows = sources.grid_from_xlsx(path)
        self.assertEqual(ingest.parse_grid(rows).rows_ok, 2)

    def test_ods_with_repeated_cells_and_dates(self):
        xml = ('<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
               '<office:body><office:spreadsheet><table:table table:name="Calling Sheet New">'
               '<table:table-row><table:table-cell office:value-type="string"><text:p>CSP ID</text:p></table:table-cell>'
               '<table:table-cell office:value-type="string" table:number-columns-repeated="2"><text:p>x</text:p></table:table-cell></table:table-row>'
               '<table:table-row><table:table-cell office:value-type="float" office:value="7"/>'
               '<table:table-cell office:value-type="date" office:date-value="2026-09-02"/></table:table-row>'
               '</table:table></office:spreadsheet></office:body></office:document-content>')
        d = tempfile.mkdtemp()
        path = os.path.join(d, "s.ods")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("content.xml", xml)
        rows = sources.grid_from_ods(path)
        self.assertEqual(rows[0], ["CSP ID", "x", "x"])
        self.assertEqual(rows[1], [7.0, "2026-09-02"])
        with self.assertRaises(ValueError):
            sources.grid_from_ods(path, sheet="Missing")


if __name__ == "__main__":
    unittest.main()
