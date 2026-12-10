"""Call leads: logging a lead during an install call, moving it along, and who may see it."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import leads
from tests.test_users import UsersBase


class Leads(UsersBase):
    def add(self, **data):
        body = {"csrf_token": self.tok("/call-leads"), "csp_id": "1A850001", "device": ["microatm", "printer"], "status": "interested", "note": ""}
        body.update(data)
        return self.client.post("/call-leads/add", data=body)

    def rows(self):
        with db.get_connection() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM call_leads ORDER BY device").fetchall()]

    def test_one_call_can_create_a_lead_for_each_missing_device(self):
        self._login()
        with db.get_connection() as conn:
            conn.execute("INSERT INTO csps (csp_id, name, last_seen) VALUES ('1A850001', 'Test Store', '2026-11-17T10:00:00+00:00')")
            conn.commit()
        self.assertEqual(self.add(note="Said he will buy next week").status_code, 302)
        r = self.rows()
        self.assertEqual([(x["device"], x["status"], x["source"], x["created_by"]) for x in r], [("microatm", "interested", "install_call", "admin"),
                                                                                           ("printer", "interested", "install_call", "admin")])
        page = self.client.get("/call-leads").get_data(as_text=True)
        self.assertIn("1A850001", page)
        self.assertIn("Test Store", page)
        self.assertIn("Said he will buy next week", page)

    def test_the_same_csp_and_device_is_updated_not_duplicated(self):
        self._login()
        self.add(device=["microatm"])
        self.add(device=["microatm"], status="thinking", note="Wants a price first")
        r = self.rows()
        self.assertEqual((len(r), r[0]["status"], r[0]["note"]), (1, "thinking", "Wants a price first"))
        with db.get_connection() as conn:
            self.assertEqual(len(leads.history(conn, r[0]["id"])), 2)

    def test_the_status_can_be_moved_and_the_totals_follow(self):
        self._login()
        self.add()
        with db.get_connection() as conn:
            lid = conn.execute("SELECT id FROM call_leads WHERE device='printer'").fetchone()["id"]
        r = self.client.post("/call-leads/%d/status" % lid, data={"csrf_token": self.tok("/call-leads"), "status": "ordered", "note": "Paid"})
        self.assertEqual(r.status_code, 302)
        with db.get_connection() as conn:
            _, s = leads.listing(conn)
        self.assertEqual((s["total"], s["ordered"], s["interested"], s["conversion"]), (2, 1, 1, 50))

    def test_bad_input_is_refused(self):
        self._login()
        self.add(csp_id="nonsense")
        self.add(device=[])
        self.add(status="bought_a_car")
        self.add(device=["gps"])                                                    # only the two devices are leads
        self.assertEqual(self.rows(), [])

    def test_the_filters_and_csv_work_and_are_formula_safe(self):
        self._login()
        self.add(device=["microatm"], note="=HYPERLINK(1)")
        self.add(csp_id="1A850002", device=["printer"], status="not_interested")
        page = self.client.get("/call-leads?device=printer").get_data(as_text=True)
        self.assertIn("1A850002", page)
        self.assertNotIn(">1A850001<", page)
        text = self.client.get("/call-leads.csv").get_data(as_text=True)
        self.assertIn("'=HYPERLINK(1)", text)
        self.assertIn("1A850002", text)
        self.assertNotIn("1A850001", self.client.get("/call-leads.csv?status=not_interested").get_data(as_text=True))

    def test_a_view_only_user_can_read_but_not_change(self):
        self.assertEqual(self.client.get("/call-leads").status_code, 302)           # not signed in
        self.viewer_ready()                                                         # a viewer who has chosen their own password
        page = self.client.get("/call-leads")
        self.assertEqual(page.status_code, 200)                                     # a view-only user can read the list
        html = page.get_data(as_text=True)
        self.assertNotIn("Add a lead", html)                                        # but sees no form to add or change
        self.assertNotIn("Update</button>", html)
        self.assertEqual(self.client.get("/call-leads.csv").status_code, 200)
        self.assertIn(self.client.post("/call-leads/add", data={"csp_id": "1A850001", "device": ["microatm"]}).status_code, (400, 403))
        self.assertIn(self.client.post("/call-leads/1/status", data={"status": "ordered"}).status_code, (400, 403))
        self.assertEqual(self.rows(), [])
        self.assertIn("Call leads", self.client.get("/").get_data(as_text=True))    # and the menu shows it
        self.client.get("/logout")

    def test_it_needs_a_csrf_token(self):
        self._login()
        self._login()
        r = self.client.post("/call-leads/add", data={"csp_id": "1A850001", "device": ["microatm"], "status": "interested"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.rows(), [])

    def test_a_csp_code_can_prefill_the_form(self):
        self._login()
        with db.get_connection() as conn:
            conn.execute("INSERT INTO csps (csp_id, name, last_seen) VALUES ('1A850009', 'Prefilled Store', '2026-11-17T10:00:00+00:00')")
            conn.commit()
        page = self.client.get("/call-leads?csp=1a850009").get_data(as_text=True)
        self.assertIn('value="1A850009"', page)
        self.assertIn("Prefilled Store", page)


if __name__ == "__main__":
    unittest.main()
