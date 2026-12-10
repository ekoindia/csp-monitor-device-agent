"""Problem pop-up feed: who may read it, what it lists, and that every page loads the script."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from tests.test_fixes import add_issue
from tests.test_users import UsersBase


class Alerts(UsersBase):
    def feed(self):
        r = self.client.get("/alerts/open.json")
        self.assertEqual(r.status_code, 200)
        return r.get_json(), r

    def test_it_needs_a_login(self):
        self.assertEqual(self.client.get("/alerts/open.json").status_code, 302)

    def test_the_administrator_and_a_view_only_user_both_get_the_open_problems(self):
        with db.get_connection() as conn:
            add_issue(conn)
        self._login()
        data, r = self.feed()
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(len(data["items"]), 1)
        it = data["items"][0]
        self.assertEqual((it["csp"], it["name"], it["device"], it["severity"], it["title"]),
                         ("1A850001", "Test Store", "Fingerprint scanner", "high", "Windows reports error code 28"))
        self.assertEqual(data["issues_url"], "/issues")
        self.assertEqual(data["labels"]["view"], "View problems")
        self.client.get("/logout")
        self.viewer_ready()
        data, _ = self.feed()
        self.assertEqual(len(data["items"]), 1)

    def test_resolved_and_low_severity_problems_are_not_listed(self):
        with db.get_connection() as conn:
            add_issue(conn, status="RESOLVED", resolved_at="2026-11-17T10:00:00+00:00", code="A")
            add_issue(conn, code="B")
            conn.execute("UPDATE device_issues SET severity='low' WHERE code='B'")
            conn.commit()
        self._login()
        self.assertEqual(self.feed()[0]["items"], [])

    def test_the_worst_problem_comes_first(self):
        with db.get_connection() as conn:
            add_issue(conn, code="A")
            add_issue(conn, code="B")
            conn.execute("UPDATE device_issues SET severity='medium', confidence='confirmed' WHERE code='A'")
            conn.execute("UPDATE device_issues SET severity='critical' WHERE code='B'")
            conn.commit()
        self._login()
        self.assertEqual([i["severity"] for i in self.feed()[0]["items"]], ["critical", "medium"])

    def test_the_text_follows_the_chosen_language(self):
        self._login()
        self.client.get("/lang/hi")
        self.assertEqual(self.feed()[0]["labels"]["view"], "समस्याएँ देखें")

    def test_every_page_loads_the_script_for_both_kinds_of_user(self):
        self._login()
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("alerts.js", page)
        self.assertIn('data-feed="/alerts/open.json"', page)
        self.client.get("/logout")
        self.viewer_ready()
        self.assertIn("alerts.js", self.client.get("/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
