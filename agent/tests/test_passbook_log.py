"""Agent 2.4.8: the passbook printing program's own log (TCSPassbookPrint.log), the offline-status check, and version tidying.
The sample lines are the exact shapes the Epson PLQ library writes (taken from a real log), so the parser is proven on real text."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import diagnostics as dg
import passbook_log as pl
from test_advanced_detection import PLQ, PRN, evidence, plq_status
from test_diagnostics import NOW, Base, health

FAIL_LINES = {
    "port": "EPSN_PLQStatus ->Port Open           :[1234567][Failed]",
    "jam": "EPSN_PLQPrint  ->PRT_ERR_PAPERJAM    :[33][PrtStatus]",
    "status": "EPSN_PLQStatus ->Status Check        :[32][Failed]",
    "print_failed": "EPSN_PLQPrint  ->Print Failed        :[0][Opening Printer]",
    "paper": "EPSN_PLQBarRead->Paper is not present:[0][Opening Printer]",
    "barcode": "EPSN_PLQBarRead->Error:-OCX_ERR_BARCODE_NOT_DETECTED:[52][EPSN_PLQBarRead]",
    "ok": "EPSN_PLQStatus ->Exiting - Success   :[1][1]",
}


def line(text, when, version=True):
    stamp = when.astimezone().strftime("%d-%m-%Y %H:%M:%S")
    return f"[{stamp}]{'[v1.0.0]' if version else ''}{text}"


def ev_(kind, minutes_ago, code=None):
    return {"t": NOW - timedelta(minutes=minutes_ago), "kind": kind, "code": code}


class Parser(unittest.TestCase):
    def test_each_failure_shape_is_recognised(self):
        for kind, text in FAIL_LINES.items():
            self.assertEqual(pl.classify(text.split("->", 1)[1])[0], kind, kind)

    def test_a_status_check_failure_with_the_jam_code_is_a_jam(self):
        self.assertEqual(pl.classify("Status Check        :[33][Failed]")[0], "jam")
        self.assertEqual(pl.classify("Status Check        :[32][Failed]"), ("status", 32))

    def test_lines_that_say_nothing_are_ignored_and_no_customer_text_is_kept(self):
        self.assertEqual(pl.classify("PrtBarRead(00RXR88676742, 14, 0, ) :[0][x]")[0], None)
        now = NOW
        text = "\n".join([line("EPSN_PLQBarRead->PrtBarRead(00RXR88676742, 14, 0, ) :[0][x]", now),
                          line(FAIL_LINES["jam"], now), "garbage"])
        events = pl.parse(text, now)
        self.assertEqual([e["kind"] for e in events], ["jam"])
        self.assertEqual(set(events[0]), {"t", "kind", "code"})

    def test_old_lines_are_dropped_and_both_line_styles_parse(self):
        text = "\n".join([line(FAIL_LINES["port"], NOW - timedelta(hours=30)), line(FAIL_LINES["port"], NOW - timedelta(hours=1), False),
                          line(FAIL_LINES["ok"], NOW - timedelta(minutes=5))])
        self.assertEqual([e["kind"] for e in pl.parse(text, NOW)], ["port", "ok"])

    def test_the_real_log_is_read_from_its_tail_and_a_missing_log_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "TCSPASSBOOKDATA")
            os.makedirs(path)
            with open(os.path.join(path, pl.LOG_NAME), "w", encoding="latin-1") as fh:
                fh.write("x" * 50 + "\n" + line(FAIL_LINES["jam"], datetime.now().astimezone()) + "\n")
            with mock.patch.object(pl, "candidate_paths", return_value=[os.path.join(path, pl.LOG_NAME)]):
                got = pl.collect()
            self.assertTrue(got["found"])
            self.assertEqual([e["kind"] for e in got["events"]], ["jam"])
            with mock.patch.object(pl, "candidate_paths", return_value=[os.path.join(d, "nope", pl.LOG_NAME)]):
                self.assertEqual(pl.collect(), {"found": False, "path": "", "events": [], "modified": None})


class Findings(Base):
    def run_printer(self, events, found=True, **kw):
        kw.setdefault("printers", [PRN])
        e = evidence(**kw)
        e["passbook_log"] = {"found": found, "path": "C:\\TCSPASSBOOKDATA\\TCSPassbookPrint.log", "events": events, "modified": NOW}
        return self.run_dx(health(printer=plq_status()), e)["printer"]

    def codes(self, d):
        return [f["code"] for f in d["findings"]]

    def test_a_jam_the_application_logged_is_reported_even_though_windows_sees_no_problem(self):
        d = self.run_printer([ev_("jam", 20, 33)])
        f = d["findings"][0]
        self.assertEqual((f["code"], f["confidence"]), ("PASSBOOK_LOG_JAM", "confirmed"))
        self.assertEqual(f["severity"], "high")
        self.assertIn("No successful printer check was logged after it", f["evidence"])

    def test_a_port_failure_is_reported_with_at_least_medium_severity(self):
        f = self.run_printer([ev_("port", 10)])["findings"][0]
        self.assertEqual(f["code"], "PASSBOOK_LOG_PORT")
        self.assertIn(f["severity"], ("medium", "high", "critical"))

    def test_a_status_error_and_a_print_failure_are_reported(self):
        d = self.run_printer([ev_("status", 15, 32), ev_("print_failed", 14)])
        self.assertEqual(set(self.codes(d)), {"PASSBOOK_LOG_STATUS", "PASSBOOK_LOG_PRINT_FAILED"})
        status = next(f for f in d["findings"] if f["code"] == "PASSBOOK_LOG_STATUS")
        self.assertTrue(any("32" in x for x in status["evidence"]))

    def test_a_single_failure_that_was_followed_by_a_successful_print_is_only_a_note(self):
        d = self.run_printer([ev_("port", 20), ev_("ok", 19)])
        self.assertEqual(d["findings"], [])
        self.assertTrue(any("then printed successfully" in n for n in d["notes"]))

    def test_the_same_failure_three_times_is_flagged_even_if_it_recovered(self):
        d = self.run_printer([ev_("port", 60), ev_("port", 50), ev_("port", 40), ev_("ok", 5)])
        f = d["findings"][0]
        self.assertEqual(f["code"], "PASSBOOK_LOG_PORT")
        self.assertIn("Printing worked again after the latest failure", f["evidence"])

    def test_failures_older_than_the_window_do_not_raise_an_alert(self):
        self.assertEqual(self.run_printer([ev_("jam", 5 * 60)])["findings"], [])

    def test_a_forgotten_passbook_once_or_twice_is_normal_but_many_in_an_hour_is_reported(self):
        self.assertEqual(self.run_printer([ev_("paper", 5), ev_("paper", 6)])["findings"], [])
        d = self.run_printer([ev_("paper", 5), ev_("paper", 8), ev_("paper", 11)])
        self.assertEqual(self.codes(d), ["PASSBOOK_LOG_PAPER"])

    def test_repeated_barcode_errors_are_reported_as_a_possible_passbook_problem(self):
        d = self.run_printer([ev_("barcode", 30), ev_("barcode", 20), ev_("barcode", 10)])
        f = d["findings"][0]
        self.assertEqual((f["code"], f["confidence"]), ("PASSBOOK_LOG_BARCODE", "possible"))

    def test_a_single_barcode_error_is_reported_at_once(self):
        d = self.run_printer([ev_("barcode", 10)])
        self.assertEqual(self.codes(d), ["PASSBOOK_LOG_BARCODE"])
        self.assertIn("1 times", " ".join(d["findings"][0]["evidence"]))

    def test_a_healthy_log_adds_a_note_and_no_finding(self):
        d = self.run_printer([ev_("ok", 5), ev_("ok", 4)])
        self.assertEqual(d["findings"], [])
        self.assertTrue(any("No current problem" in n for n in d["notes"]))

    def test_no_log_or_no_events_changes_nothing(self):
        self.assertEqual(self.run_printer([], found=False)["findings"], [])
        self.assertEqual(self.run_printer([])["findings"], [])

    def test_what_was_checked_names_the_log(self):
        d = self.run_printer([ev_("ok", 5)])
        self.assertTrue(any("passbook printing program's own log" in c for c in d["checked"]))


class OfflineAndMissing(Base):
    def run_printer(self, **kw):
        kw.setdefault("printers", [PRN])
        return self.run_dx(health(printer=plq_status()), evidence(**kw))["printer"]

    def test_windows_offline_status_is_reported(self):
        f = self.run_printer(printers=[dict(PRN, PrinterStatus=7)])["findings"][0]
        self.assertEqual(f["code"], "PRINTER_STATUS_OFFLINE")
        self.assertIn("offline", f["title"])

    def test_the_stopped_status_is_reported_and_idle_is_not(self):
        self.assertEqual(self.run_printer(printers=[dict(PRN, PrinterStatus=6)])["findings"][0]["code"], "PRINTER_STATUS_OFFLINE")
        self.assertEqual(self.run_printer(printers=[dict(PRN, PrinterStatus=3)])["findings"], [])

    def test_a_printer_windows_cannot_see_is_at_least_medium_severity(self):
        d = self.run_dx(health(printer={"configured": True, "present": False, "name": PLQ, "ok": False}), evidence())["printer"]
        f = next(x for x in d["findings"] if x["code"] == "NOT_CONNECTED")
        self.assertIn(f["severity"], ("medium", "high", "critical"))


def _server_hindi():
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "server", "hindi.py")
    spec = importlib.util.spec_from_file_location("server_hindi_for_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HindiCoverage(Base):
    """Relationship managers cannot read English: every sentence these checks can show must have its Hindi on the server."""

    def test_every_text_these_findings_and_notes_can_show_is_translated(self):
        try:
            hindi = _server_hindi()
        except ImportError:
            self.skipTest("the server's Flask is not installed here")
        scenarios = [
            [ev_("jam", 20, 33)], [ev_("port", 10)], [ev_("status", 15, 32), ev_("print_failed", 14)],
            [ev_("paper", 5), ev_("paper", 8), ev_("paper", 11)], [ev_("barcode", 30), ev_("barcode", 20), ev_("barcode", 10)],
            [ev_("port", 60), ev_("port", 50), ev_("port", 40), ev_("ok", 5)], [ev_("port", 20), ev_("ok", 19)], [ev_("ok", 5)]]
        ds = []
        for events in scenarios:
            f = Findings(); f.setUp()
            ds.append(f.run_printer(events))
        o = OfflineAndMissing(); o.setUp()
        ds += [o.run_printer(printers=[dict(PRN, PrinterStatus=7)]), o.run_printer(printers=[dict(PRN, PrinterStatus=6)])]
        english_left = []
        for d in ds:
            texts = list(d["notes"]) + [c for c in d["checked"] if "passbook printing program" in c]
            for f in d["findings"]:
                texts += [f["title"], f["symptom"], f["root_cause"]] + f["evidence"] + f["actions"]
            for t in texts:
                if "passbook" in t.lower() or "printer" in t.lower() or "windows" in t.lower():
                    if hindi.translate(t) == t:
                        english_left.append(t)
        self.assertEqual(sorted(set(english_left)), [])


class Versions(unittest.TestCase):
    def test_a_comma_file_version_is_reported_with_dots(self):
        self.assertEqual(dg._clean_version("2, 0, 24, 5"), "2.0.24.5")
        self.assertEqual(dg._clean_version("5.0.0.10"), "5.0.0.10")
        self.assertEqual(dg._clean_version(None), "")

    def test_the_puras_program_is_found_by_its_service_its_file_and_its_installed_name(self):
        sw = dg.SOFTWARE_BY_KEY["epson_software"]
        script = dg._software_script(sw)
        self.assertIsNotNone(script)
        self.assertIn("EPuras.exe", script)
        self.assertIn("Peripheral", script)


if __name__ == "__main__":
    unittest.main()
