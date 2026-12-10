"""When a finding becomes an issue an RM sees, when it closes, and how it is labelled: confirmation over several checks,
hysteresis, "possible is never red", technical warnings that do not prove the device is unusable, actionability."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import detection_rules as dr
import diagnosis
from tests.test_diagnosis import DiagBase, diag, finding

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


def at(minutes):
    return (T0 + timedelta(minutes=minutes)).isoformat(timespec="seconds")


class Pure(unittest.TestCase):
    def test_which_rules_open_at_once_and_which_need_repeated_checks(self):
        self.assertEqual(dr.needs_readings("RAPID_DISCONNECTS", 3), 1)
        self.assertEqual(dr.needs_readings("MICROATM_OLD_MODEL", 3), 1)
        self.assertEqual(dr.needs_readings("PASSBOOK_LOG_JAM", 3), 1)
        self.assertEqual(dr.needs_readings("SERVICE_STOPPED:EpsonPuras", 3), 3)
        self.assertEqual(dr.needs_readings("CM_28", 3), 3)

    def test_a_possible_finding_is_never_red(self):
        for sev in ("critical", "high", "medium"):
            self.assertEqual(dr.clamp_possible({"confidence": "possible", "severity": sev})["severity"], "low")
        self.assertEqual(dr.clamp_possible({"confidence": "likely", "severity": "high"})["severity"], "high")

    def test_technical_warnings_are_capped_until_they_last(self):
        stopped = {"code": "SERVICE_STOPPED:EPuras", "severity": "high"}
        self.assertEqual(dr.cap_severity(stopped, 10, 120), "medium")
        self.assertEqual(dr.cap_severity(stopped, 119, 120), "medium")
        self.assertEqual(dr.cap_severity(stopped, 121, 120), "high")

    def test_operator_states_and_version_warnings_do_not_escalate(self):
        self.assertEqual(dr.cap_severity({"code": "PASSBOOK_PAPER_NOT_PRESENT", "severity": "high"}, 9999, 120), "low")
        self.assertEqual(dr.cap_severity({"code": "APP_NOT_RUNNING", "severity": "high"}, 9999, 120), "low")
        self.assertEqual(dr.cap_severity({"code": "SOFTWARE_OUTDATED_MORPHO_RD", "severity": "high"}, 9999, 120), "medium")
        # PeriService is a field-proven compatibility failure: it keeps its rating
        self.assertEqual(dr.cap_severity({"code": "SOFTWARE_OUTDATED_PERISERVICE", "severity": "high"}, 5, 120), "high")

    def test_an_older_epson_program_that_still_prints_is_only_a_note(self):
        for code in ("SOFTWARE_OUTDATED_EPSON_SOFTWARE", "SOFTWARE_OUTDATED_EPSON_DRIVER"):
            self.assertEqual(dr.cap_severity({"code": code, "severity": "medium"}, 9999, 120), "low")
        self.assertEqual(dr.cap_severity({"code": "SOFTWARE_OUTDATED_LLT", "severity": "medium"}, 9999, 120), "medium")

    def test_what_an_rm_should_do(self):
        def a(**kw):
            return dr.actionability(dict({"status": "OPEN", "confidence": "confirmed", "severity": "high", "code": "CM_28"}, **kw))
        self.assertEqual(a(), "action_required")
        self.assertEqual(a(status="RESOLVED"), "recovered")
        self.assertEqual(a(code="MORPHO_OUTAGE_SUSPECTED"), "possible_outage")
        self.assertEqual(a(severity="low"), "technical_warning")
        self.assertEqual(a(code="SERVICE_STOPPED:X", severity="medium"), "monitor")
        self.assertEqual(a(code="SOFTWARE_OUTDATED_X", severity="medium"), "monitor")
        self.assertEqual(a(severity="medium", confidence="likely"), "monitor")
        self.assertEqual(a(severity="medium", confidence="confirmed"), "action_required")

    def test_an_unreadable_windows_query_is_an_evidence_gap(self):
        self.assertTrue(dr.evidence_gap(["Service state (the Windows service query did not answer)"]))
        self.assertTrue(dr.evidence_gap(["Windows event log (could not be read)"]))
        self.assertFalse(dr.evidence_gap(["A live fingerprint capture (never done)"]))
        self.assertFalse(dr.evidence_gap(None))


class Lifecycle(DiagBase):
    """Production defaults: 3 checks to open, 2 clean checks to close."""

    def setUp(self):
        super().setUp()
        self.detection_one_reading(confirm=3, clear=2)

    def store(self, minute, findings=(), **extra):
        d = diag("DRIVER_ISSUE" if findings else "HEALTHY", "high" if findings else "none", list(findings), **extra)
        with db.get_connection() as conn:
            diagnosis.store(conn, "CSP001", {"diagnosis": {"biometric": d}}, now=at(minute))
            conn.commit()

    def issues(self):
        return self.q("SELECT code, status, severity FROM device_issues ORDER BY id")

    def headline(self):
        r = self.q("SELECT health_state, severity, detail_json FROM device_diagnosis WHERE device='biometric'")[0]
        return r["health_state"], r["severity"], r["detail_json"]

    def test_a_single_abnormal_reading_is_only_an_observation(self):
        self.store(0, [finding()])
        self.assertEqual(self.issues(), [])
        state, sev, detail = self.headline()
        self.assertEqual((state, sev), ("HEALTHY", "none"))                      # the RM sees no red
        self.assertIn("Being observed, not yet a problem", detail)
        self.assertIn("seen on 1 of 3 checks", detail)

    def test_three_checks_in_a_row_open_the_issue(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        self.assertEqual(self.issues(), [{"code": "CM_28", "status": "OPEN", "severity": "high"}])
        self.assertEqual(self.headline()[:2], ("DRIVER_ISSUE", "high"))
        self.assertEqual(len(self.q("SELECT id FROM events WHERE event_type='biometric_issue_opened'")), 1)

    def test_a_temporary_disconnect_that_clears_never_opens_an_issue(self):
        self.store(0, [finding()])
        self.store(5, [finding()])
        self.store(10, [])                                                       # gone: the count starts again
        self.store(15, [finding()])
        self.store(20, [finding()])
        self.assertEqual(self.issues(), [])

    def test_a_flapping_condition_does_not_open_and_close_issues(self):
        for m, on in enumerate([1, 0, 1, 0, 1, 0, 1, 0]):
            self.store(m * 5, [finding()] if on else [])
        self.assertEqual(self.issues(), [])

    def test_an_open_issue_closes_only_after_two_clean_checks(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        self.store(15, [])
        self.assertEqual(self.issues()[0]["status"], "OPEN")                     # one clean check is not enough
        self.store(20, [])
        self.assertEqual(self.issues()[0]["status"], "RESOLVED")
        self.assertEqual(len(self.q("SELECT id FROM events WHERE event_type='biometric_recovery_verified'")), 1)

    def test_one_clean_check_between_two_bad_ones_does_not_close_it(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        self.store(15, [])
        self.store(20, [finding()])
        self.store(25, [])
        self.assertEqual(self.issues()[0]["status"], "OPEN")

    def test_a_check_where_windows_could_not_be_read_proves_nothing(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        gap = ["Service state (the Windows service query did not answer)"]
        for m in (15, 20, 25):
            self.store(m, [], not_checked=gap)
        self.assertEqual(self.issues()[0]["status"], "OPEN")                     # not a "recovery"
        self.store(30, [])
        self.store(35, [])
        self.assertEqual(self.issues()[0]["status"], "RESOLVED")

    def test_findings_based_on_repeated_evidence_open_at_once(self):
        self.store(0, [finding(code="RAPID_DISCONNECTS", state="SUSPECTED_HARDWARE")])
        self.assertEqual([i["code"] for i in self.issues()], ["RAPID_DISCONNECTS"])

    def test_a_possible_finding_stays_low_even_if_it_claims_high(self):
        for m in (0, 5, 10):
            self.store(m, [finding(code="X_LEAD", confidence="possible", severity="high")])
        self.assertEqual(self.issues(), [{"code": "X_LEAD", "status": "OPEN", "severity": "low"}])

    def test_a_stopped_service_is_a_warning_until_it_lasts(self):
        svc = finding(code="SERVICE_STOPPED:EPuras", state="SERVICE_UNAVAILABLE", severity="high", title="'EPuras' is stopped")
        for m in (0, 5, 10):
            self.store(m, [svc])
        self.assertEqual(self.issues()[0]["severity"], "medium")                 # capped: stopped does not prove unusable
        self.store(60, [svc])
        self.assertEqual(self.issues()[0]["severity"], "medium")
        self.store(135, [svc])                                                   # lasted longer than 120 minutes
        self.assertEqual(self.issues()[0]["severity"], "high")

    def test_paper_not_present_is_never_an_alert(self):
        f = finding(code="PASSBOOK_PAPER_NOT_PRESENT", state="DEGRADED", severity="high", title="Paper not present")
        for m in (0, 5, 10):
            self.store(m, [f])
        self.assertEqual(self.issues()[0]["severity"], "low")

    def test_a_missing_heartbeat_changes_nothing(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        with db.get_connection() as conn:
            self.assertEqual(diagnosis.store(conn, "CSP001", {"csp_id": "CSP001"}, now=at(500)), set())
        self.assertEqual(self.issues()[0]["status"], "OPEN")

    def test_incomplete_information_is_ignored_safely(self):
        self.store(0, [{"title": "no code at all"}, finding()])
        self.assertEqual(self.issues(), [])                                      # only observed, and nothing crashed

    def test_the_popup_lists_only_what_an_rm_should_act_on(self):
        import routes_alerts
        warn = finding(code="SERVICE_STOPPED:EPuras", state="SERVICE_UNAVAILABLE", severity="high", title="'EPuras' is stopped")
        for m in (0, 5, 10):
            self.store(m, [finding(), warn])
        with db.get_connection() as conn:
            titles = [i["title"] for i in routes_alerts.feed(conn)]
            all_open = [r["title"] for r in conn.execute("SELECT title FROM device_issues WHERE status='OPEN'")]
        self.assertEqual(len(all_open), 2)
        self.assertEqual(titles, ["Windows reports error code 28"])              # the warning stays on the Issues page only

    def test_issues_for_labels_each_issue(self):
        for m in (0, 5, 10):
            self.store(m, [finding()])
        with db.get_connection() as conn:
            rows = diagnosis.issues_for(conn, "CSP001")
        self.assertEqual(rows[0]["actionability"], "action_required")


class Settings(DiagBase):
    def test_the_new_thresholds_have_safe_defaults_and_limits(self):
        import detection_config
        with db.get_connection() as conn:
            v = detection_config.get_all(conn)
            self.assertEqual((v["confirm_readings"], v["clear_readings"], v["escalate_minutes"]), (1, 1, 120))   # test base sets 1/1
            detection_config.set_values(conn, {"confirm_readings": "4"}, "admin")
            self.assertEqual(detection_config.get_all(conn)["confirm_readings"], 4)
            with self.assertRaises(detection_config.SettingsError):
                detection_config.set_values(conn, {"confirm_readings": "0"}, "admin")
        self.assertEqual(detection_config.SETTINGS["confirm_readings"][0], 3)
        self.assertEqual(detection_config.SETTINGS["clear_readings"][0], 2)


if __name__ == "__main__":
    unittest.main()
