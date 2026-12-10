"""'I fixed this': a technician records a fix; the agent's own check decides whether it really cleared."""
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import fixes
from tests.test_routes import _extract_csrf
from tests.test_users import UsersBase

NOW = datetime.now(timezone.utc)


def add_issue(conn, status="OPEN", first_seen=None, resolved_at=None, code="CM_28"):
    first_seen = first_seen or (NOW - timedelta(hours=3)).isoformat(timespec="seconds")
    conn.execute("INSERT OR IGNORE INTO csps (csp_id, name, last_seen) VALUES ('1A850001', 'Test Store', ?)", (NOW.isoformat(),))
    cur = conn.execute("INSERT INTO device_issues (csp_id, device, code, severity, title, status, first_seen, last_seen, resolved_at) "
                       "VALUES ('1A850001','biometric',?, 'high', 'Windows reports error code 28', ?, ?, ?, ?)",
                       (code, status, first_seen, first_seen, resolved_at))
    conn.commit()
    return cur.lastrowid


class Fixes(UsersBase):
    def tech(self):
        """A technician: a view-only account with the TECH title who has chosen their own password."""
        pw = self.make_viewers("tech.ravi, Ravi Technician, TECH")
        self.viewer_login("tech.ravi", pw["tech.ravi"])
        self.client.post("/account/password", data={"csrf_token": self.tok("/account/password"), "current": pw["tech.ravi"],
                                                    "new": "MyOwnPass77", "confirm": "MyOwnPass77"})

    def mark(self, issue_id, fix_type="reconnected", note="", url="/issues"):
        return self.client.post("/issues/%d/fixed" % issue_id, data={"csrf_token": self.tok(url), "fix_type": fix_type, "note": note, "next": url})

    def test_a_technician_can_record_a_fix_and_it_is_attributed_to_them(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
        self.tech()
        r = self.mark(iid, note="Changed the USB cable")
        self.assertEqual(r.status_code, 302)
        with db.get_connection() as conn:
            row = conn.execute("SELECT * FROM issue_fixes").fetchone()
        self.assertEqual((row["fixed_by"], row["fixed_by_name"], row["fix_type"], row["note"]), ("tech.ravi", "Ravi Technician", "reconnected", "Changed the USB cable"))
        self.assertEqual((row["csp_id"], row["device"], row["code"]), ("1A850001", "biometric", "CM_28"))
        page = self.client.get("/issues").get_data(as_text=True)
        self.assertIn("Waiting for the agent to re-check", page)
        self.assertIn("Ravi Technician", page)

    def test_the_button_is_on_the_issues_page_and_the_csp_page(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
        self._login()
        self.assertIn("Fix it", self.client.get("/issues").get_data(as_text=True))
        self.assertIn('action="/issues/%d/fixed"' % iid, self.client.get("/issues").get_data(as_text=True))

    def test_the_agent_clearing_the_problem_after_the_report_confirms_it(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
        self._login()
        self.mark(iid)
        with db.get_connection() as conn:
            conn.execute("UPDATE device_issues SET status='RESOLVED', resolved_at=? WHERE id=?", ((NOW + timedelta(minutes=10)).isoformat(timespec="seconds"), iid))
            conn.commit()
        rows, s, _ = fixes.report(db.get_connection())
        self.assertEqual((rows[0]["state"], s["confirmed"]), ("confirmed", 1))
        self.assertIn("Confirmed by system", self.client.get("/fixes").get_data(as_text=True))
        self.assertIsNotNone(s["avg_minutes"])

    def test_a_problem_still_showing_after_the_wait_is_flagged(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
            fid = fixes.record(conn, iid, "tech.ravi", "Ravi", "settings")
            conn.execute("UPDATE issue_fixes SET reported_at=? WHERE id=?", ((NOW - timedelta(minutes=45)).isoformat(timespec="seconds"), fid))
            conn.commit()
            rows, s, _ = fixes.report(conn)
        self.assertEqual((rows[0]["state"], s["still_showing"]), ("still_showing", 1))

    def test_a_disconnect_count_that_still_includes_old_events_is_explained(self):
        f = {"reported_at": (NOW - timedelta(minutes=45)).isoformat()}
        state, label = fixes.verification(f, "OPEN", None, NOW, "REPEATED_DISCONNECTS")
        self.assertEqual(state, "still_showing")
        self.assertIn("before the fix", label)
        self.assertEqual(fixes.verification(f, "OPEN", None, NOW, "CM_28")[1], "Reported fixed, but the problem is still showing")

    def test_a_problem_that_cleared_before_the_report_is_not_counted_as_confirmed(self):
        f = {"reported_at": NOW.isoformat()}
        state, _ = fixes.verification(f, "RESOLVED", (NOW - timedelta(minutes=5)).isoformat())
        self.assertEqual(state, "cleared_before")

    def test_bad_input_is_refused_and_nothing_is_saved(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
            done = add_issue(conn, status="RESOLVED", resolved_at=NOW.isoformat(), code="OTHER")
        self._login()
        self.mark(iid, fix_type="made_up")                                             # not one of the listed actions
        self.mark(done)                                                                # already cleared
        self.mark(99999)                                                               # no such problem
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) n FROM issue_fixes").fetchone()["n"], 0)

    def test_the_same_person_cannot_mark_the_same_problem_twice(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
        self._login()
        self.mark(iid)
        self.mark(iid, fix_type="settings")
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) n FROM issue_fixes").fetchone()["n"], 1)

    def test_it_needs_a_login_and_a_csrf_token(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
        r = self.client.post("/issues/%d/fixed" % iid, data={"fix_type": "settings"})
        self.assertIn(r.status_code, (302, 400, 403))
        self._login()
        self.assertEqual(self.client.post("/issues/%d/fixed" % iid, data={"fix_type": "settings"}).status_code, 400)   # no token
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) n FROM issue_fixes").fetchone()["n"], 0)

    def test_a_technician_still_cannot_do_anything_else(self):
        self.tech()
        self.assertEqual(self.client.get("/api-keys").status_code, 403)
        self.assertEqual(self.client.get("/users").status_code, 403)
        self.assertEqual(self.client.get("/fixes").status_code, 200)                    # but can read the fixes report

    def test_the_note_is_cleaned_and_capped(self):
        self.assertEqual(fixes.clean_note("a\x00b\n  c"), "ab c")
        self.assertEqual(len(fixes.clean_note("x" * 1000)), fixes.NOTE_MAX)

    def test_the_csv_is_formula_safe_and_filters_by_person(self):
        with db.get_connection() as conn:
            iid = add_issue(conn)
            fixes.record(conn, iid, "tech.ravi", "=Ravi", "settings", "=cmd")
            conn.commit()
        self._login()
        text = self.client.get("/fixes.csv").get_data(as_text=True)
        self.assertIn("'=Ravi", text)
        self.assertIn("'=cmd", text)
        self.assertNotIn("1A850001", self.client.get("/fixes.csv?person=nobody").get_data(as_text=True))

    def test_the_new_text_is_in_hindi(self):
        with db.get_connection() as conn:
            add_issue(conn)
        self._login()
        self.client.get("/lang/hi")
        page = self.client.get("/issues").get_data(as_text=True)
        self.assertIn("ठीक करें", page)
        self.assertNotIn(">Fix it<", page)


if __name__ == "__main__":
    unittest.main()
