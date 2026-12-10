"""The list of CSPs whose agent cannot update itself (older agent, no updater)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from tests.test_diagnosis import DiagBase
from tests.test_users import UsersBase


def add(conn, code, name, capable, version="2.1.0"):
    conn.execute("INSERT INTO csps (csp_id, name, agent_version, update_capable, last_seen) VALUES (?,?,?,?, '2026-11-12T10:00:00+00:00')",
                 (code, name, version, capable))
    conn.commit()


class LegacyList(DiagBase):
    def seed(self):
        with db.get_connection() as conn:
            add(conn, "1A850001", "Old Agent Store", None, "1.9.0")
            add(conn, "1A850002", "Updatable Store", 1, "2.4.1")
            add(conn, "1A850003", "=Formula Store", 0, "2.0.0")

    def test_the_updates_page_lists_only_the_csps_that_cannot_update_themselves(self):
        self._login()
        self.seed()
        page = self.client.get("/updates").get_data(as_text=True)
        section = page.split("CSPs that cannot update themselves", 1)[1].split("5. Every CSP", 1)[0]
        self.assertIn("(2)", page)
        self.assertIn("<strong>1</strong> of them run a <strong>version 1</strong> agent", page)
        self.assertLess(section.index("Old Agent Store"), section.index("Formula Store"))     # version 1 first, then 2.0.0
        self.assertIn("version 1</span>", section)
        self.assertIn("Old Agent Store", section)
        self.assertIn("1.9.0", section)
        self.assertIn("Formula Store", section)
        self.assertNotIn("Updatable Store", section)                                  # a capable CSP is not in this list
        self.assertIn("Updatable Store", page)                                        # but it is still in the full table

    def test_the_csv_has_only_those_cspsand_is_formula_safe(self):
        self._login()
        self.seed()
        r = self.client.get("/updates/legacy.csv")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content_type.startswith("text/csv"))
        text = r.get_data(as_text=True)
        self.assertIn("1A850001,Old Agent Store,1.9.0", text)
        self.assertLess(text.index("1A850001"), text.index("1A850003"))
        self.assertIn("1A850003", text)
        self.assertNotIn("1A850002", text)
        self.assertIn("'=Formula Store", text)

    def test_an_empty_list_says_so(self):
        self._login()
        with db.get_connection() as conn:
            add(conn, "1A850002", "Updatable Store", 1)
        page = self.client.get("/updates").get_data(as_text=True)
        self.assertIn("(0)", page)
        self.assertIn("Every CSP that has reported can update itself", page)

    def test_it_needs_an_administrator(self):
        self.assertEqual(self.client.get("/updates/legacy.csv").status_code, 302)


class ViewerAccess(UsersBase):
    def test_read_only_accounts_cannot_download_it(self):
        self.viewer_ready()
        self.assertEqual(self.client.get("/updates/legacy.csv").status_code, 403)


if __name__ == "__main__":
    unittest.main()
