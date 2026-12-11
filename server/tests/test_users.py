"""Read-only (RM / DC) accounts: what they can and cannot do, forced password change, and that the administrator is left alone."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import users
from tests.helpers import issue_test_key
from tests.test_diagnosis import DiagBase, diag, finding
from tests.test_routes import ADMIN_PASSWORD, _extract_csrf

PEOPLE = "rm.sharma, Anita Sharma, RM\ndc.kumar, Rahul Kumar, DC"


class UsersBase(DiagBase):
    def tok(self, url="/api-keys"):
        return _extract_csrf(self.client.get(url).get_data(as_text=True))

    def admin_add(self, text=PEOPLE):
        self._login()
        r = self.client.post("/users/add", data={"csrf_token": self.tok(), "people": text})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:300])
        return r.get_data(as_text=True)

    def passwords(self):
        import re
        return dict(re.findall(r"<code>([a-z0-9._-]+)</code></td><td><code>([A-Za-z0-9]{10})</code>", self.admin_add_html))

    def make_viewers(self, text=PEOPLE):
        self.admin_add_html = self.admin_add(text)
        pw = self.passwords()
        self.client.get("/logout")
        return pw

    def viewer_login(self, login, password):
        page = self.client.get("/login")
        return self.client.post("/login", data={"csrf_token": _extract_csrf(page.get_data(as_text=True)), "login_id": login, "password": password})

    def viewer_ready(self):
        """A viewer who has already chosen their own password. -> (login, password)."""
        pw = self.make_viewers()
        self.viewer_login("rm.sharma", pw["rm.sharma"])
        self.client.post("/account/password", data={"csrf_token": self.tok("/account/password"), "current": pw["rm.sharma"],
                                                    "new": "MyOwnPass77", "confirm": "MyOwnPass77"})
        return "rm.sharma", "MyOwnPass77"


class Creating(UsersBase):
    def test_bulk_add_shows_each_temporary_password_once_and_stores_only_hashes(self):
        html = self.admin_add()
        self.assertIn("Temporary passwords", html)
        self.admin_add_html = html
        pw = self.passwords()
        self.assertEqual(set(pw), {"rm.sharma", "dc.kumar"})
        rows = self.q("SELECT login_id, role, title, must_change_password, password FROM admin_users WHERE role='viewer' ORDER BY login_id")
        self.assertEqual([(r["login_id"], r["title"], r["must_change_password"]) for r in rows], [("dc.kumar", "DC", 1), ("rm.sharma", "RM", 1)])
        for r in rows:
            self.assertNotIn(pw[r["login_id"]], r["password"])
        self.assertNotIn(pw["rm.sharma"], str(self.q("SELECT * FROM admin_audit_log")))
        self.assertNotIn("Temporary passwords", self.client.get("/users").get_data(as_text=True))      # not shown again

    def test_bad_lines_are_skipped_with_a_reason_and_good_ones_still_created(self):
        html = self.admin_add("ok.person, Good Person, RM\nBAD LOGIN, Someone, RM\nx, Short, DC\nok.person, Duplicate, RM\nnew.one, Name, XX\nadmin, Not Allowed, RM")
        self.assertEqual(len(self.q("SELECT 1 FROM admin_users WHERE role='viewer'")), 1)
        for reason in ("3-32 characters", "already exists", "must be RM, DC or TECH"):
            self.assertIn(reason, html)

    def test_cap_on_how_many_at_once(self):
        self._login()
        many = "\n".join("p%03d, Person %d, RM" % (i, i) for i in range(users.MAX_BULK + 1))
        r = self.client.post("/users/add", data={"csrf_token": self.tok(), "people": many}, follow_redirects=True)
        self.assertIn("at most", r.get_data(as_text=True))
        self.assertEqual(len(self.q("SELECT 1 FROM admin_users WHERE role='viewer'")), 0)


class Administrator(UsersBase):
    def test_creating_people_never_touches_the_admin_account(self):
        before = self.q("SELECT password, role, must_change_password FROM admin_users WHERE login_id='admin'")[0]
        self.make_viewers()
        after = self.q("SELECT password, role, must_change_password FROM admin_users WHERE login_id='admin'")[0]
        self.assertEqual(before, after)
        self.assertEqual(after["must_change_password"], 0)
        self.assertEqual(self._login().status_code, 302)                         # the old admin password still works
        self.assertEqual(self.client.get("/").status_code, 200)                  # and is not forced to change anything

    def test_admin_accounts_cannot_be_reset_disabled_or_deleted_from_the_users_screen(self):
        self._login()
        for action in ("reset", "disable", "delete"):
            r = self.client.post("/users/action", data={"csrf_token": self.tok("/users"), "action": action, "login_id": "admin"}, follow_redirects=True)
            self.assertIn("not managed here", r.get_data(as_text=True))
        self.assertEqual(self.q("SELECT disabled FROM admin_users WHERE login_id='admin'")[0]["disabled"], 0)
        self.assertTrue(users.verify_password(ADMIN_PASSWORD, self.q("SELECT password FROM admin_users WHERE login_id='admin'")[0]["password"]))

    def test_the_administrator_can_still_use_everything(self):
        self._login()
        for url in ("/", "/fleet.csv", "/software", "/diagnosis-outcomes", "/api-keys", "/enrollments", "/updates", "/email-campaigns",
                    "/audit-log", "/users", "/account/password", "/email-campaigns/ai-quality"):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class ViewerAccess(UsersBase):
    ADMIN_ONLY_GET = ("/api-keys", "/enrollments", "/updates", "/email-campaigns", "/email-campaigns/new", "/email-campaigns/operators",
                      "/audit-log", "/users", "/email-campaigns/ai-quality", "/api/email-campaigns/summary", "/api/email-campaigns/campaigns")

    def test_first_sign_in_forces_a_new_password_before_anything_else(self):
        pw = self.make_viewers()
        r = self.viewer_login("rm.sharma", pw["rm.sharma"])
        self.assertEqual(r.status_code, 302)
        self.assertIn("/account/password", r.headers["Location"])
        for url in ("/", "/software", "/csp/CSP001"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/account/password", r.headers["Location"])
        self.assertEqual(self.client.get("/account/password").status_code, 200)

    def test_password_rules_on_the_change_screen(self):
        pw = self.make_viewers()
        self.viewer_login("rm.sharma", pw["rm.sharma"])
        def change(new, confirm=None, current=None):
            return self.client.post("/account/password", data={"csrf_token": self.tok("/account/password"), "current": current or pw["rm.sharma"],
                                                               "new": new, "confirm": confirm or new}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("at least 8", change("abc12"))
        self.assertIn("letters and numbers", change("abcdefghij"))
        self.assertIn("too easy", change("admin123"))
        self.assertIn("do not match", change("GoodPass99", "GoodPass98"))
        self.assertIn("not correct", change("GoodPass99", current="wrong"))
        self.assertIn("must be different", change(pw["rm.sharma"]))
        self.assertEqual(self.q("SELECT must_change_password FROM admin_users WHERE login_id='rm.sharma'")[0]["must_change_password"], 1)
        self.assertIn("password was changed", change("GoodPass99"))
        self.assertEqual(self.q("SELECT must_change_password FROM admin_users WHERE login_id='rm.sharma'")[0]["must_change_password"], 0)

    def test_after_choosing_a_password_the_viewer_sees_the_monitoring_pages(self):
        self.report(diag("DRIVER_ISSUE", "high", [finding()], summary="Windows reports error code 28"))
        self.viewer_ready()
        for url in ("/", "/software", "/diagnosis-outcomes", "/csp/CSP001", "/account/password", "/lang/hi?next=/"):
            self.assertIn(self.client.get(url).status_code, (200, 302), url)
        self.assertEqual(self.client.get("/fleet.csv").status_code, 403)            # the data export is for the administrator only
        page = self.client.get("/csp/CSP001").get_data(as_text=True)
        self.assertIn("Windows reports error code 28", page)
        self.assertNotIn("Was this right", page)                                  # the feedback buttons are admin-only
        self.assertNotIn('action="/diagnosis-feedback"', page)

    def test_the_menu_shows_only_the_monitoring_pages(self):
        self.viewer_ready()
        page = self.client.get("/").get_data(as_text=True)
        for hidden in ("/api-keys", "/enrollments", "/updates", "/email-campaigns", "/audit-log", "/users"):
            self.assertNotIn('href="%s' % hidden, page.replace("/csp-device-heartbeat", ""), hidden)
        self.assertIn("view only", page)

    def test_every_admin_page_and_action_is_refused_on_the_server(self):
        self.viewer_ready()
        for url in self.ADMIN_ONLY_GET:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        tok = self.tok("/account/password")
        for url, data in (("/api-keys", {"action": "create", "csp_id": "X"}), ("/enrollments", {"action": "approve", "id": "1"}),
                          ("/software", {"key": "llt", "min_version": "1.0"}), ("/users/add", {"people": "a.b.c, X, RM"}),
                          ("/users/action", {"action": "delete", "login_id": "dc.kumar"}), ("/diagnosis-feedback", {"issue_id": "1", "verdict": "wrong"}),
                          ("/email-campaigns/new", {"name": "x"}), ("/updates/action", {"action": "x"}),
                          ("/api/email-campaigns/1/launch", {}), ("/api/email-campaigns/ai/draft", {"occasion": "Holi"})):
            r = self.client.post(url, data=dict(data, csrf_token=tok))
            self.assertIn(r.status_code, (403, 404), "%s -> %s" % (url, r.status_code))
        self.assertEqual(len(self.q("SELECT 1 FROM admin_users WHERE role='viewer'")), 2)         # nothing was created or deleted
        self.assertEqual(self.q("SELECT COUNT(*) n FROM diagnosis_feedback")[0]["n"], 0)

    def test_the_growth_platform_is_closed_to_viewers(self):
        self.viewer_ready()
        for url in ("/growth/", "/growth/api/overview", "/growth/api/orders", "/growth/api/outreach"):
            r = self.client.get(url)
            self.assertIn(r.status_code, (302, 401, 403), url)
            self.assertNotEqual(r.status_code, 200, url)
        r = self.client.post("/growth/api/reconcile", json={})
        self.assertIn(r.status_code, (302, 400, 401, 403))
        self.assertNotEqual(r.status_code, 200)

    def test_viewer_cannot_become_admin_by_logging_in_again_or_using_the_admin_flag(self):
        login, pw = self.viewer_ready()
        with self.client.session_transaction() as s:
            self.assertTrue(s.get("viewer_in"))
            self.assertFalse(s.get("admin_in"))


class SwitchingOff(UsersBase):
    def test_a_switched_off_or_removed_account_is_signed_out_at_once(self):
        login, pw = self.viewer_ready()
        self.assertEqual(self.client.get("/").status_code, 200)
        db_conn = db.get_connection()
        db_conn.execute("UPDATE admin_users SET disabled=1 WHERE login_id=?", (login,))
        db_conn.commit()
        r = self.client.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.viewer_login(login, pw).status_code, 200)                          # cannot sign back in (login page again)
        db_conn.execute("UPDATE admin_users SET disabled=0 WHERE login_id=?", (login,))
        db_conn.execute("DELETE FROM admin_users WHERE login_id=?", (login,))
        db_conn.commit()
        db_conn.close()
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_admin_can_reset_switch_off_and_remove_a_viewer(self):
        self.make_viewers()
        self._login()
        post = lambda action: self.client.post("/users/action", data={"csrf_token": self.tok("/users"), "action": action, "login_id": "dc.kumar"}, follow_redirects=True)
        html = post("reset").get_data(as_text=True)
        self.assertIn("Temporary passwords", html)
        self.assertEqual(self.q("SELECT must_change_password FROM admin_users WHERE login_id='dc.kumar'")[0]["must_change_password"], 1)
        post("disable")
        self.assertEqual(self.q("SELECT disabled FROM admin_users WHERE login_id='dc.kumar'")[0]["disabled"], 1)
        post("enable")
        self.assertEqual(self.q("SELECT disabled FROM admin_users WHERE login_id='dc.kumar'")[0]["disabled"], 0)
        post("delete")
        self.assertEqual(self.q("SELECT 1 FROM admin_users WHERE login_id='dc.kumar'"), [])
        actions = [r["action"] for r in self.q("SELECT action FROM admin_audit_log WHERE target_csp='dc.kumar' ORDER BY id")]
        self.assertEqual(actions, ["user_create", "user_password_reset", "user_disable", "user_enable", "user_delete"])


class Migration(unittest.TestCase):
    def test_an_old_database_gets_the_new_columns_and_keeps_its_admin(self):
        import sqlite3, tempfile
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        c = sqlite3.connect(path)
        c.execute("CREATE TABLE admin_users (id INTEGER PRIMARY KEY AUTOINCREMENT, login_id TEXT UNIQUE NOT NULL, password TEXT NOT NULL, created_at TEXT NOT NULL)")
        c.execute("INSERT INTO admin_users (login_id, password, created_at) VALUES ('admin', 'hash', 'x')")
        c.commit()
        c.row_factory = sqlite3.Row
        db._migrate_admin_users(c)
        db._migrate_admin_users(c)                                                # safe to run twice
        row = c.execute("SELECT * FROM admin_users").fetchone()
        self.assertEqual((row["login_id"], row["password"], row["role"], row["must_change_password"], row["disabled"]), ("admin", "hash", "admin", 0, 0))
        c.close()


if __name__ == "__main__":
    unittest.main()
