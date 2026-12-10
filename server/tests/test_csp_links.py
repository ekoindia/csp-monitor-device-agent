"""A sub code (second PC, for example the one with the L0 scanner) linked to its main CSP, and the L0 / L1 scanner type."""
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import csp_links
import db
from tests.test_users import UsersBase

L1 = "IDEMIA_L1_RDSERVICE is running but reports NOT READY"
L0 = "Morpho_RD_Service is running (confirmed by the RD service)"


def add_csp(conn, code, name, bio_status="", configured=1, ok=1):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute("INSERT INTO csps (csp_id, name, biometric_configured, biometric_present, biometric_ok, biometric_status, last_seen, first_seen) "
                 "VALUES (?,?,?,?,?,?,?,?)", (code, name, configured, 1, ok, bio_status, now, now))


class Scanner(unittest.TestCase):
    def test_the_type_is_read_from_the_rd_service_name(self):
        self.assertEqual(csp_links.scanner_kind(L1), "L1")
        self.assertEqual(csp_links.scanner_kind(L0), "L0")
        self.assertEqual(csp_links.scanner_kind("MORPHO_RD_SERVICE answered READY"), "L0")
        self.assertIsNone(csp_links.scanner_kind("Mantra MFS110 connected"))
        self.assertIsNone(csp_links.scanner_kind(None))


class Links(UsersBase):
    def setUp(self):
        super().setUp()
        with db.get_connection() as conn:
            add_csp(conn, "1A850244", "Main Store", L1)
            add_csp(conn, "1A850244-B", "Main Store L0 PC", L0)
            add_csp(conn, "1A850999", "Other Store")
            conn.commit()

    def link(self, child="1A850244-B", parent="1A850244"):
        page = self.client.get(f"/csp/{child}").get_data(as_text=True)
        import re
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return self.client.post(f"/csp/{child}/link", data={"csrf_token": token, "parent": parent}, follow_redirects=True)

    def test_an_administrator_can_link_a_sub_code_and_both_pages_show_it(self):
        self._login()
        r = self.link()
        self.assertIn("Linked.", r.get_data(as_text=True))
        sub = self.client.get("/csp/1A850244-B").get_data(as_text=True)
        self.assertIn("sub code (another PC) of the main CSP", sub)
        self.assertIn("1A850244", sub)
        self.assertIn("L0 scanner", sub)
        main = self.client.get("/csp/1A850244").get_data(as_text=True)
        self.assertIn("Sub codes (other PCs of this CSP)", main)
        self.assertIn("1A850244-B", main)
        self.assertIn("L1 scanner (fingerprint)", main)

    def test_the_link_is_audited_and_can_be_removed(self):
        self._login()
        self.link()
        with db.get_connection() as conn:
            self.assertEqual(csp_links.parent_of(conn, "1A850244-B"), "1A850244")
            self.assertEqual(csp_links.children_of(conn, "1A850244"), ["1A850244-B"])
            self.assertTrue(conn.execute("SELECT 1 FROM admin_audit_log WHERE action='csp_link_set' AND target_csp='1A850244-B'").fetchone())
        page = self.client.get("/csp/1A850244-B").get_data(as_text=True)
        import re
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        self.client.post("/csp/1A850244-B/unlink", data={"csrf_token": token})
        with db.get_connection() as conn:
            self.assertIsNone(csp_links.parent_of(conn, "1A850244-B"))

    def test_bad_links_are_refused_with_a_reason(self):
        self._login()
        with db.get_connection() as conn:
            for child, parent, text in [("1A850244", "1A850244", "itself"), ("1A850244-B", "NOSUCH1", "has not reported"),
                                        ("1A850244-B", "bad code!", "letters and numbers")]:
                with self.assertRaises(csp_links.LinkError) as cm:
                    csp_links.set_link(conn, child, parent, "admin")
                self.assertIn(text, str(cm.exception))
            csp_links.set_link(conn, "1A850244-B", "1A850244", "admin")
            with self.assertRaises(csp_links.LinkError):
                csp_links.set_link(conn, "1A850999", "1A850244-B", "admin")      # a sub code cannot be a main CSP
            with self.assertRaises(csp_links.LinkError):
                csp_links.set_link(conn, "1A850244", "1A850999", "admin")        # a main CSP cannot become a sub code

    def test_a_view_only_user_sees_the_link_but_cannot_change_it(self):
        self._login()
        self.link()
        self.client.get("/logout")
        self.viewer_ready()
        page = self.client.get("/csp/1A850244").get_data(as_text=True)
        self.assertIn("1A850244-B", page)
        self.assertNotIn("Link as a sub code", page)
        self.assertIn(self.client.post("/csp/1A850244-B/link", data={"parent": "1A850244"}).status_code, (400, 403))
        with db.get_connection() as conn:
            self.assertEqual(csp_links.parent_of(conn, "1A850244-B"), "1A850244")

    def test_the_new_text_is_in_hindi(self):
        self._login()
        self.link()
        self.client.get("/lang/hi")
        page = self.client.get("/csp/1A850244").get_data(as_text=True)
        self.assertIn("सब कोड (इस CSP के दूसरे PC)", page)
        self.assertIn("L1 स्कैनर (फिंगरप्रिंट)", page)


if __name__ == "__main__":
    unittest.main()
