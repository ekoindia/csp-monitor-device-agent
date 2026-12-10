"""AI guidance for the four devices: how to resolve each problem (hardware faults go to the vendor) and extra ways to detect problems.
The model is always a fake here."""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)).rsplit(os.sep, 1)[0])

import db
import guidance
import learning
from tests.test_learning import row as outcome_row
from tests.test_diagnosis import DiagBase
from tests.test_routes import _extract_csrf
from tests.test_users import UsersBase

SOFT = {"fix_type": "software_fix",
        "summary": "The Windows Print Spooler service is stopped, which is a likely reason printing fails.",
        "steps": ["Open the Services list on the PC and find Print Spooler.", "Start the Print Spooler service and wait a few seconds.",
                  "Try printing one passbook line again."],
        "vendor_message": "", "when_to_escalate": "If the service stops again straight away, ask a support technician to check the printer driver."}
HW = {"fix_type": "vendor_hardware",
      "summary": "The scanner is not detected at all, which may point to a fault in the device itself.",
      "steps": ["Check the scanner's USB cable is firmly connected at both ends.", "Try a different USB port on the PC."],
      "vendor_message": "The biometric scanner is not detected by the PC even after checking the cable and port; please arrange inspection or replacement.",
      "when_to_escalate": "If it is still not detected after the checks, contact the vendor."}
IDEAS = {"ideas": [
    {"title": "Driver version check", "what_to_check": "Verify whether the installed printer driver version matches the version the vendor recommends.",
     "how_agent_could_detect": "Read the driver version from the list of installed drivers and compare it with a configured value.",
     "why_it_helps": "A wrong driver version is a common reason for print failures.", "effort": "easy", "needs_vendor_data": False},
    {"title": "Spooler restart count", "what_to_check": "Count how often the print spooler service restarted in the last day.",
     "how_agent_could_detect": "Read the service-control entries in the Windows event log.",
     "why_it_helps": "Frequent restarts show an unstable print system before printing fails.", "effort": "medium", "needs_vendor_data": False},
    {"title": "USB reconnect count", "what_to_check": "Count how often the device disconnected and reconnected in a day.",
     "how_agent_could_detect": "Read plug-and-play connect and disconnect events from the Windows event log.",
     "why_it_helps": "Frequent reconnects point to a loose cable or a failing port.", "effort": "easy", "needs_vendor_data": False}]}


def seed(conn):
    conn.execute("INSERT INTO device_issues (csp_id, device, code, severity, title, symptom, root_cause, confidence, category, evidence_json, actions_json, status, first_seen, last_seen) "
                 "VALUES ('1A850001','printer','SPOOLER_STOPPED','high','Print Spooler stopped','Printing fails','The Windows Print Spooler service is stopped. Call 9876543210.', "
                 "'confirmed','software',?,?, 'OPEN','2026-10-01','2026-10-02')", (json.dumps(["evidence for 1A850001"]), json.dumps(["Start the Print Spooler service"])))
    conn.execute("INSERT INTO device_issues (csp_id, device, code, severity, title, symptom, root_cause, confidence, category, evidence_json, actions_json, status, first_seen, last_seen) "
                 "VALUES ('1A850002','biometric','SCANNER_NOT_DETECTED','high','Scanner not detected','Fingerprint capture fails','The scanner does not appear to the PC at all', "
                 "'likely','hardware','[]','[]','OPEN','2026-10-01','2026-10-02')")
    learning.store(conn, "1A850001", {"agent_version": "2.3.0", "outcomes": [outcome_row(code="SPOOLER_STOPPED", device="printer", first=f"2026-10-0{i}T10:00:00+00:00",
                                                                                         last=f"2026-10-0{i}T10:30:00+00:00") for i in range(1, 4)]})
    conn.commit()


def facts_by_code(conn):
    return {i["code"]: i for i in guidance.problem_facts(conn)}


class Base(unittest.TestCase):
    def setUp(self):
        from tests.helpers import make_test_app
        self.app, self.path = make_test_app()
        self.conn = db.get_connection()
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        self.addCleanup(self.conn.close)
        seed(self.conn)


class Facts(Base):
    def test_problem_facts_have_no_csp_identity_or_per_pc_evidence_and_are_scrubbed(self):
        doc = guidance.export_facts(self.conn)
        self.assertEqual({i["code"] for i in doc["resolve"]}, {"SPOOLER_STOPPED", "SCANNER_NOT_DETECTED"})
        dump = json.dumps(doc)
        for secret in ("1A850001", "1A850002", "evidence for", "9876543210"):
            self.assertNotIn(secret, dump)
        spool = next(i for i in doc["resolve"] if i["code"] == "SPOOLER_STOPPED")
        self.assertEqual((spool["device"], spool["category"], spool["existing_steps"]), ("Passbook printer", "software", ["Start the Print Spooler service"]))
        self.assertEqual(spool["history_last_90_days"]["finished_cases"], 3)
        self.assertIsNone(next(i for i in doc["resolve"] if i["code"] == "SCANNER_NOT_DETECTED")["history_last_90_days"])

    def test_every_device_gets_a_detection_item(self):
        items = guidance.detect_facts(self.conn)
        self.assertEqual([i["device"] for i in items], ["Passbook printer", "Micro-ATM", "Biometric scanner", "GPS dongle"])
        self.assertEqual(items[0]["problems_already_diagnosed"][0]["code"], "SPOOLER_STOPPED")
        self.assertIn("never read or store customer data", items[0]["what_the_agent_can_read"])

    def test_the_agents_own_checks_are_read_from_its_source(self):
        text = 'x = _finding(\n    "RD_NOT_RESPONDING", dev, "SERVICE_UNAVAILABLE", "The scanner\'s RD service is running but not answering", 1)'
        self.assertEqual(guidance.extract_agent_checks(text), ["RD_NOT_RESPONDING: The scanner's RD service is running but not answering"])
        real = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "agent", "diagnostics.py")
        if os.path.exists(real):
            with open(real, encoding="utf-8") as fh:
                found = guidance.extract_agent_checks(fh.read())
            self.assertTrue(any(c.startswith("SPOOLER_STOPPED") for c in found))
            self.assertGreater(len(found), 14)


class Checks(Base):
    def test_good_guidance_is_accepted(self):
        f = facts_by_code(self.conn)
        self.assertEqual(guidance.validate_resolve(SOFT, f["SPOOLER_STOPPED"])["fix_type"], "software_fix")
        out = guidance.validate_resolve(HW, f["SCANNER_NOT_DETECTED"])
        self.assertEqual(out["fix_type"], "vendor_hardware")
        self.assertIn("please arrange inspection", out["vendor_message"])

    def test_hardware_must_go_to_the_vendor_and_the_reverse(self):
        f = facts_by_code(self.conn)
        with self.assertRaises(ValueError):                                       # a hardware problem cannot get DIY steps
            guidance.validate_resolve(dict(SOFT), f["SCANNER_NOT_DETECTED"])
        with self.assertRaises(ValueError):                                       # a software problem is not a vendor matter
            guidance.validate_resolve(dict(HW), f["SPOOLER_STOPPED"])
        with self.assertRaises(ValueError):                                       # vendor_hardware needs a message for the vendor
            guidance.validate_resolve(dict(HW, vendor_message=""), f["SCANNER_NOT_DETECTED"])
        with self.assertRaises(ValueError):                                       # and only quick checks
            guidance.validate_resolve(dict(HW, steps=["Check the USB cable firmly.", "Try another USB port.", "Restart the PC once.", "Unplug and replug the scanner."]),
                                      f["SCANNER_NOT_DETECTED"])

    def test_unsafe_or_technical_steps_are_refused(self):
        f = facts_by_code(self.conn)["SPOOLER_STOPPED"]
        for bad in ("Open the registry editor and change the spooler value.", "Run powershell to restart the service now.",
                    "Download the driver from http://example.com/driver.exe", "Turn off the antivirus before printing again.",
                    "Enter the OTP shown on the screen to continue.", "Restart it with net stop spooler then net start spooler.",
                    "Fixes about 90% of cases so just try it again.", "Reinstall Windows if the printer still fails."):
            with self.assertRaises(ValueError, msg=bad):
                guidance.validate_resolve(dict(SOFT, steps=[SOFT["steps"][0], bad]), f)

    def test_other_bad_guidance_is_refused(self):
        f = facts_by_code(self.conn)["SPOOLER_STOPPED"]
        for label, change in {"a bad fix type": {"fix_type": "magic"}, "an invented statistic": {"summary": "This problem affected 77 PCs last month and is a likely reason printing fails."},
                              "a promise": {"summary": "Restarting the service will guarantee that printing works from now on, for sure."},
                              "personal data": {"summary": "Call the operator on 9876543210 because the service is likely stopped on the PC."},
                              "too few steps": {"steps": ["Start the Print Spooler service."]}, "too many steps": {"steps": ["Step number %d is to try again." % i for i in range(8)]},
                              "markup": {"summary": "The service is stopped <script>alert(1)</script> which is a likely reason for failures."}}.items():
            with self.assertRaises(ValueError, msg=label):
                guidance.validate_resolve(dict(SOFT, **change), f)
        with self.assertRaises(ValueError):
            guidance.validate_resolve("not a dict", f)

    def test_good_detection_ideas_are_accepted(self):
        out = guidance.validate_detect(IDEAS, guidance.detect_facts(self.conn)[0])
        self.assertEqual([i["effort"] for i in out], ["easy", "medium", "easy"])

    def test_invasive_or_changing_ideas_are_refused(self):
        f = guidance.detect_facts(self.conn)[0]
        for field, bad in {"what_to_check": "Read the customer data shown on the screen at the time of each print.",
                           "how_agent_could_detect": "Save a screenshot of the screen whenever a print fails and keep it.",
                           "why_it_helps": "It would delete old print jobs automatically so the queue never fills.",
                           "title": "Store fingerprint template data for comparison"}.items():
            ideas = copy.deepcopy(IDEAS)
            ideas["ideas"][0][field] = bad
            with self.assertRaises(ValueError, msg=field):
                guidance.validate_detect(ideas, f)
        for change in ({"effort": "huge"}, {"needs_vendor_data": "yes"}):
            ideas = copy.deepcopy(IDEAS)
            ideas["ideas"][0].update(change)
            with self.assertRaises(ValueError, msg=str(change)):
                guidance.validate_detect(ideas, f)
        with self.assertRaises(ValueError):                                       # too few ideas
            guidance.validate_detect({"ideas": IDEAS["ideas"][:2]}, f)
        dup = copy.deepcopy(IDEAS)
        dup["ideas"][1]["title"] = dup["ideas"][0]["title"]
        with self.assertRaises(ValueError):
            guidance.validate_detect(dup, f)


def fake_model(prompt):
    """Answers like a well-behaved model, choosing by what the prompt asks for."""
    if "Suggest 3 to 5 ADDITIONAL checks" in prompt:
        return json.dumps(IDEAS)
    facts = json.loads(prompt.split("FACTS:\n", 1)[1].split("\n\nYour previous", 1)[0])
    return json.dumps(HW if facts["category"] == "hardware" else SOFT)


class PcSide(Base):
    def test_guidance_and_ideas_are_written_and_the_agents_checks_are_passed_on(self):
        doc = guidance.export_facts(self.conn)
        seen = []

        def complete(prompt):
            seen.append(prompt)
            return fake_model(prompt)
        out = guidance.write_guidance(doc, complete, agent_checks=["SPOOLER_STOPPED: The Windows Print Spooler service is stopped"], generator="claude-cli claude-fable-5-2")
        self.assertEqual((len(out["resolve"]), len(out["detect"]), len(out["rejected"])), (2, 4, 0))
        self.assertEqual(out["generator"], "claude-cli claude-fable-5-2")
        self.assertTrue(any("checks_already_in_the_agent" in p and "SPOOLER_STOPPED: The Windows" in p for p in seen))
        self.assertTrue(all("1A850001" not in p for p in seen))

    def test_a_bad_answer_is_retried_with_the_reason_then_listed(self):
        doc = guidance.export_facts(self.conn)
        prompts = []

        def complete(prompt):
            prompts.append(prompt)
            if "Suggest 3 to 5 ADDITIONAL checks" in prompt:
                return json.dumps(IDEAS)
            return json.dumps(dict(SOFT, steps=[SOFT["steps"][0], "Open the registry and change the value."]))     # never acceptable
        out = guidance.write_guidance(doc, complete)
        self.assertEqual((len(out["resolve"]), len(out["rejected"])), (0, 2))
        self.assertTrue(any("refused because the step contained an unsafe or technical instruction" in p for p in prompts))

    def test_the_limit_applies_to_problems_and_a_failing_model_stops_the_run(self):
        doc = guidance.export_facts(self.conn)
        out = guidance.write_guidance(doc, fake_model, limit=1)
        self.assertEqual(len(out["resolve"]), 1)

        def boom(prompt):
            raise ConnectionError("down")
        with self.assertRaises(RuntimeError):
            guidance.write_guidance(doc, boom, sleep=lambda s: None)

    def test_a_foreign_file_is_refused(self):
        with self.assertRaises(ValueError):
            guidance.write_guidance({"format": 1}, fake_model)

    def test_a_failed_call_is_retried_with_waits_and_then_succeeds(self):
        doc = guidance.export_facts(self.conn)
        calls, waits = {"n": 0}, []

        def flaky(prompt):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise ConnectionError("temporary network error")
            return fake_model(prompt)
        out = guidance.write_guidance(doc, flaky, sleep=waits.append)
        self.assertEqual((len(out["resolve"]), len(out["detect"]), len(out["rejected"])), (2, 4, 0))
        self.assertEqual(waits, [6, 12])

    def test_when_it_still_fails_the_real_error_is_reported(self):
        doc = guidance.export_facts(self.conn)

        def boom(prompt):
            raise ConnectionError("usage limit reached")
        with self.assertRaises(RuntimeError) as ctx:
            guidance.write_guidance(doc, boom, sleep=lambda s: None)
        self.assertIn("usage limit reached", str(ctx.exception))


class ServerSide(Base):
    def result(self):
        return guidance.write_guidance(guidance.export_facts(self.conn), fake_model, generator="claude-cli claude-fable-5-2")

    def test_import_stores_checks_again_and_replaces_resolutions(self):
        res = guidance.import_guidance(self.conn, self.result())
        self.conn.commit()
        self.assertEqual((res["stored"], res["rejected"]), (2 + 4 * 3, []))
        resolved = guidance.resolve_map(self.conn)
        self.assertEqual(resolved[("biometric", "SCANNER_NOT_DETECTED")]["fix_type"], "vendor_hardware")
        self.assertFalse(resolved[("printer", "SPOOLER_STOPPED")]["stale"])
        guidance.import_guidance(self.conn, self.result())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM ai_guidance WHERE kind='resolve'").fetchone()["n"], 2)

    def test_a_tampered_file_cannot_get_past_the_server(self):
        doc = self.result()
        for r in doc["resolve"]:
            if r["steps"] and r["fix_type"] == "vendor_hardware":
                r.update(fix_type="software_fix", vendor_message="")                # hardware turned into DIY steps
            else:
                r["steps"][1] = "Open powershell and run the repair script."
        doc["resolve"].append(dict(SOFT, ref="pr-0000000000"))
        doc["detect"][0]["ideas"][0]["what_to_check"] = "Read the customer data shown on the screen."
        res = guidance.import_guidance(self.conn, doc)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM ai_guidance WHERE kind='resolve'").fetchone()["n"], 0)
        self.assertEqual(len(res["rejected"]), 4)

    def test_decided_ideas_are_kept_and_not_offered_again(self):
        guidance.import_guidance(self.conn, self.result())
        ideas = guidance.ideas_by_device(self.conn)["printer"]
        self.assertEqual(len(ideas), 3)
        guidance.review_idea(self.conn, ideas[0]["id"], "rejected", "boss", "not useful")
        guidance.review_idea(self.conn, ideas[1]["id"], "accepted", "boss")
        res = guidance.import_guidance(self.conn, self.result())                    # the same ideas come back
        self.conn.commit()
        self.assertEqual(res["stored"] - 2 - 3 * 3, 1)                             # only the one still undecided is re-added (others were decided or are other devices)
        printer = guidance.ideas_by_device(self.conn)["printer"]
        self.assertEqual(sorted(i["status"] for i in printer), ["accepted", "new", "rejected"])
        self.assertEqual(next(i for i in printer if i["status"] == "rejected")["review_note"], "not useful")

    def test_reviewing_validates_its_input(self):
        guidance.import_guidance(self.conn, self.result())
        idea = guidance.ideas_by_device(self.conn)["gps"][0]
        for args in ((idea["id"], "approved"), (99999, "accepted")):
            with self.assertRaises(ValueError):
                guidance.review_idea(self.conn, *args, "boss")
        resolve_id = self.conn.execute("SELECT id FROM ai_guidance WHERE kind='resolve'").fetchone()["id"]
        with self.assertRaises(ValueError):                                          # only detection ideas can be reviewed
            guidance.review_idea(self.conn, resolve_id, "accepted", "boss")

    def test_guidance_is_marked_when_the_problem_description_changes(self):
        guidance.import_guidance(self.conn, self.result())
        self.conn.execute("UPDATE device_issues SET root_cause='A different explanation of the stopped spooler' WHERE code='SPOOLER_STOPPED'")
        self.conn.commit()
        self.assertTrue(guidance.resolve_map(self.conn)[("printer", "SPOOLER_STOPPED")]["stale"])

    def test_the_server_commands_round_trip(self):
        d = tempfile.mkdtemp()
        facts_path, result_path = os.path.join(d, "facts.json"), os.path.join(d, "result.json")
        self.assertEqual(guidance.main(["export", "--out", facts_path]), 0)
        with open(facts_path, encoding="utf-8") as fh:
            doc = json.load(fh)
        with open(result_path, "w", encoding="utf-8") as fh:
            json.dump(guidance.write_guidance(doc, fake_model), fh)
        self.assertEqual(guidance.main(["import", result_path]), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM ai_guidance").fetchone()["n"], 14)
        self.assertEqual(guidance.main(["import", os.path.join(d, "missing.json")]), 2)


class Pages(DiagBase):
    def prepare(self):
        with db.get_connection() as conn:
            seed(conn)
            guidance.import_guidance(conn, guidance.write_guidance(guidance.export_facts(conn), fake_model, generator="claude-cli claude-fable-5-2"))
            conn.commit()

    def token(self):
        return _extract_csrf(self.client.get("/api-keys").get_data(as_text=True))

    def test_the_problems_tab_shows_how_to_resolve_with_the_vendor_message_for_hardware(self):
        self._login()
        self.prepare()
        page = self.client.get("/diagnosis-outcomes").get_data(as_text=True)
        self.assertIn("How to resolve (AI)", page)
        self.assertIn("Hardware fault: contact the company&#39;s vendor", page)
        self.assertIn("Tell the vendor:", page)
        self.assertIn("please arrange inspection or replacement", page)
        self.assertIn("Start the Print Spooler service and wait a few seconds.", page)
        self.assertIn("A person should confirm before acting", page)
        self.assertIn("Detection ideas", page)                                         # the tab button

    def test_the_detection_ideas_tab_and_deciding_on_an_idea(self):
        self._login()
        self.prepare()
        page = self.client.get("/diagnosis-outcomes?view=detect").get_data(as_text=True)
        for title in ("Driver version check", "Spooler restart count", "USB reconnect count"):
            self.assertIn(title, page)
        self.assertIn("nothing changes in any agent", page)
        for label in ("Passbook printer", "Micro-ATM", "Biometric scanner", "GPS dongle"):
            self.assertIn(label, page)
        idea_id = guidance.ideas_by_device(db.get_connection())["printer"][0]["id"]
        url = f"/diagnosis-outcomes/ideas/{idea_id}/review"
        self.assertEqual(self.client.post(url, data={"status": "accepted"}).status_code, 400)       # needs the CSRF token
        r = self.client.post(url, data={"csrf_token": self.token(), "status": "accepted", "note": "build this"}, follow_redirects=True)
        self.assertIn("Your decision was recorded", r.get_data(as_text=True))
        saved = next(i for i in guidance.ideas_by_device(db.get_connection())["printer"] if i["id"] == idea_id)
        self.assertEqual((saved["status"], saved["reviewed_by"], saved["review_note"]), ("accepted", "admin", "build this"))
        r = self.client.post(url, data={"csrf_token": self.token(), "status": "approved"}, follow_redirects=True)
        self.assertIn("Choose accepted, rejected or new", r.get_data(as_text=True))
        r = self.client.post("/diagnosis-outcomes/ideas/99999/review", data={"csrf_token": self.token(), "status": "accepted"}, follow_redirects=True)
        self.assertIn("no longer exists", r.get_data(as_text=True))

    def test_without_login_nothing_is_shown(self):
        self.assertEqual(self.client.get("/diagnosis-outcomes?view=detect").status_code, 302)
        self.assertIn(self.client.post("/diagnosis-outcomes/ideas/1/review", data={"status": "accepted"}).status_code, (302, 400))


class ViewerAccess(UsersBase):
    def test_read_only_accounts_see_none_of_it_and_cannot_decide(self):
        with db.get_connection() as conn:
            seed(conn)
            guidance.import_guidance(conn, guidance.write_guidance(guidance.export_facts(conn), fake_model))
            conn.commit()
        self.viewer_ready()
        page = self.client.get("/diagnosis-outcomes").get_data(as_text=True)
        self.assertIn("What happened to each problem", page)
        self.assertNotIn("How to resolve (AI)", page)
        self.assertNotIn("Detection ideas", page)
        again = self.client.get("/diagnosis-outcomes?view=detect").get_data(as_text=True)
        self.assertIn("What happened to each problem", again)                          # the normal page, not the ideas
        self.assertNotIn("Driver version check", again)
        r = self.client.post("/diagnosis-outcomes/ideas/1/review", data={"csrf_token": self.tok("/account/password"), "status": "accepted"})
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
