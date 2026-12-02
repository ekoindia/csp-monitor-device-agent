"""Agent 2.4.0 detection: passbook printer (PRT paper not present, PR2, print failures, serial number, Epson software),
micro-ATM PeriService watching, and the Morpho RD state reported for the server's outage detection.
Evidence structures are exactly what the Windows queries return; no hardware needed."""
import os
import sys
import unittest
from datetime import timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import deep_checks as dc
import device_health as dh
import diagnostics as dg
from test_diagnostics import NOW, Base, ev, health, status, svc

PLQ = "EPSON PLQ-20"
PRN = {"Name": PLQ, "PrinterStatus": 3, "DetectedErrorState": 2, "WorkOffline": False,
       "DriverName": "EPSON PLQ-20 ESC/P2", "PortName": "USB001"}
USB_SUPPORT = dh._enrich_device("USB Printing Support", {"Status": "OK", "Class": "USB",
                                                        "InstanceId": r"USB\VID_04B8&PID_0005\L5HF012345"})


def plq_status(**extra):
    r = {"name": PLQ, "instance": "", "cm_code": 0, "problem": "", "status": "idle (ready)"}
    return status("printer", r, recognised=True, **extra)


def evidence(**kw):
    e = ev(**{k: v for k, v in kw.items() if k in ("services", "drivers", "events", "printers", "jobs")})
    e["print_errors"] = kw.get("print_errors", [])
    e["software"] = kw.get("software")
    return e


def job(status_text="Paper Out", mask=0x40, minutes_ago=2):
    return {"Name": f"{PLQ}, 7", "JobStatus": status_text, "StatusMask": mask,
            "TimeSubmitted": (NOW - timedelta(minutes=minutes_ago)).isoformat()}


def print_error(msg, minutes_ago=30):
    return {"id": 372, "t": NOW - timedelta(minutes=minutes_ago), "msg": msg}


class Printer(Base):
    def run_printer(self, st=None, **kw):
        kw.setdefault("printers", [PRN])
        return self.run_dx(health(printer=st or plq_status()), evidence(**kw))["printer"]

    # --- PRT paper not present ------------------------------------------------------------------------------------
    def test_paper_not_present_is_reported_only_when_a_passbook_print_is_waiting(self):
        d = self.run_printer(jobs=[job()])
        f = d["findings"][0]
        self.assertEqual((f["code"], f["category"], f["confidence"]), ("PASSBOOK_PAPER_NOT_PRESENT", "consumable", "confirmed"))
        self.assertIn("PRT paper not present", f["title"])

    def test_an_idle_passbook_printer_without_a_passbook_is_not_a_problem(self):
        d = self.run_printer(printers=[dict(PRN, DetectedErrorState=4)])
        self.assertEqual(d["findings"], [])
        self.assertTrue(any("No passbook is inserted" in n for n in d["notes"]))

    def test_paper_not_present_is_told_apart_from_offline(self):
        d = self.run_printer(printers=[dict(PRN, DetectedErrorState=9)])
        self.assertNotIn("PASSBOOK_PAPER_NOT_PRESENT", [f["code"] for f in d["findings"]])
        self.assertIn("PRINTER_9", [f["code"] for f in d["findings"]])

    def test_an_office_printer_out_of_paper_keeps_the_ordinary_finding(self):
        office = dict(PRN, Name="HP LaserJet M1005", DriverName="HP LaserJet M1005", DetectedErrorState=4)
        st = status("printer", {"name": "HP LaserJet M1005", "instance": "", "cm_code": 0, "problem": "", "status": "x"})
        self.assertEqual(self.run_printer(st, printers=[office])["findings"][0]["code"], "PRINTER_4")

    # --- PR2 / print failures -------------------------------------------------------------------------------------
    def test_a_pr2_error_in_the_windows_print_log_is_a_configuration_issue(self):
        d = self.run_printer(print_errors=[print_error(f"The document Passbook failed to print on printer {PLQ}. "
                                                       "PR2 emulation not set. Win32 error code returned: 0x8007000d")])
        f = d["findings"][0]
        self.assertEqual((f["code"], f["category"]), ("PASSBOOK_PR2_ERROR", "configuration"))
        self.assertIn("0x8007000d", f["evidence"][0])

    def test_repeated_unexplained_failures_are_flagged_as_unknown_not_blamed_on_anything(self):
        errs = [print_error(f"The document X failed to print on printer {PLQ}. Win32 error code returned: 1804", m)
                for m in (10, 50)]
        f = self.run_printer(print_errors=errs)["findings"][0]
        self.assertEqual((f["code"], f["category"], f["confidence"]), ("PRINT_FAILURES_UNEXPLAINED", "unknown", "possible"))

    def test_failures_already_explained_by_another_finding_only_add_a_note(self):
        errs = [print_error(f"The document X failed to print on printer {PLQ}.", m) for m in (10, 50)]
        d = self.run_printer(printers=[dict(PRN, WorkOffline=True)], print_errors=errs)
        self.assertEqual([f["code"] for f in d["findings"]], ["PRINTER_WORK_OFFLINE"])
        self.assertTrue(any("consistent with" in n for n in d["notes"]))

    def test_a_single_failure_is_not_flagged(self):
        d = self.run_printer(print_errors=[print_error(f"The document X failed to print on printer {PLQ}.")])
        self.assertEqual(d["findings"], [])

    def test_failures_on_another_printer_are_ignored(self):
        d = self.run_printer(print_errors=[print_error("failed to print on printer HP LaserJet", m) for m in (5, 9)])
        self.assertEqual(d["findings"], [])

    # --- Epson software -------------------------------------------------------------------------------------------
    def epson_sw(self, state):
        return [{"key": "epson_software", "name": "Epson printer software (status monitor / barcode)", "installed": True,
                 "version": "1.2", "running": state == "Running", "service_state": state, "process": "", "crashes": []}]

    def test_a_stopped_epson_component_is_a_software_issue_with_barcode_warning(self):
        d = self.run_printer(software=self.epson_sw("Stopped"))
        f = d["findings"][0]
        self.assertEqual((f["code"], f["category"]), ("EPSON_SOFTWARE_NOT_RUNNING", "software"))
        self.assertIn("Barcode printing may be affected", f["title"])
        self.assertEqual(f["severity"], "medium")

    def test_a_running_epson_component_is_fine(self):
        self.assertEqual(self.run_printer(software=self.epson_sw("Running"))["findings"], [])

    def test_an_epson_service_reported_by_the_service_rules_is_not_reported_twice(self):
        d = self.run_printer(software=self.epson_sw("Stopped"),
                             services=[svc("EPSON_PLQ_Monitor", "EPSON PLQ Status Monitor", state="Stopped", start="Auto",
                                           path=r"C:\Program Files\EPSON\mon.exe")])
        codes = [f["code"] for f in d["findings"]]
        self.assertIn("SERVICE_STOPPED:EPSON_PLQ_Monitor", codes)
        self.assertNotIn("EPSON_SOFTWARE_NOT_RUNNING", codes)

    def test_epson_services_are_not_blamed_on_a_non_epson_passbook_printer(self):
        st = status("printer", {"name": "TVS MSP 250", "instance": "", "cm_code": 0, "problem": "", "status": "x"})
        d = self.run_printer(st, printers=[dict(PRN, Name="TVS MSP 250", DriverName="TVS MSP 250")],
                             services=[svc("EpsonScanSvc", "Epson Scan Service", state="Stopped", start="Auto",
                                           path=r"C:\Windows\escsvc.exe")])
        self.assertEqual(d["findings"], [])

    # --- facts for the server (serial / driver) -------------------------------------------------------------------
    def test_facts_carry_the_usb_serial_and_the_windows_driver(self):
        usb = dh.printer_usb_identity(PLQ, [USB_SUPPORT])
        facts = self.run_printer(plq_status(usb=usb))["facts"]
        self.assertEqual((facts["serial"], facts["serial_state"], facts["driver"], facts["passbook"]),
                         ("L5HF012345", "read", "EPSON PLQ-20 ESC/P2", True))

    def test_a_com_port_printer_has_no_readable_serial(self):
        facts = self.run_printer(printers=[dict(PRN, PortName="COM3")])["facts"]
        self.assertEqual((facts["serial"], facts["serial_state"]), ("", "not_usb"))


class SerialNumber(unittest.TestCase):
    def test_a_real_serial_is_read_from_the_instance_id(self):
        self.assertEqual(dh.serial_from_instance(r"USB\VID_04B8&PID_0005\L5HF012345"), "L5HF012345")

    def test_a_windows_generated_id_is_not_a_serial(self):
        self.assertEqual(dh.serial_from_instance(r"USB\VID_04B8&PID_0005\6&2C1A3B&0&1"), "")
        ident = dh.printer_usb_identity(PLQ, [dh._enrich_device("USB Printing Support", {
            "Class": "USB", "InstanceId": r"USB\VID_04B8&PID_0005\6&2C1A3B&0&1"})])
        self.assertEqual(ident["serial_state"], "not_exposed")

    def test_two_unrelated_usb_printers_are_never_guessed_between(self):
        other = dh._enrich_device("USB Printing Support", {"Class": "USB", "InstanceId": r"USB\VID_03F0&PID_3B17\CN1234"})
        self.assertEqual(dh.printer_usb_identity(PLQ, [USB_SUPPORT, other])["serial"], "L5HF012345")   # brand decides
        same = dh._enrich_device("USB Printing Support", {"Class": "USB", "InstanceId": r"USB\VID_04B8&PID_0005\X999"})
        self.assertEqual(dh.printer_usb_identity(PLQ, [USB_SUPPORT, same])["serial_state"], "unknown")


class PeriService(Base):
    def test_periservice_is_expected_on_any_pc_with_a_micro_atm(self):
        sw = dg.SOFTWARE_BY_KEY["periservice"]
        self.assertTrue(dg._is_expected(sw, {"present": True}, {"cfg": {}}))
        self.assertFalse(dg._is_expected(sw, {"present": False}, {"cfg": {}}))

    def test_a_stopped_periservice_service_is_found_by_the_service_rules(self):
        r = dh._enrich_device("Ingenico Move 2500", {"Status": "OK", "Class": "Ports", "InstanceId": r"USB\VID_0B00&PID_0071\1"})
        d = self.run_dx(health(microatm=status("microatm", r)),
                        ev(services=[svc("PeriService", "PeriService", state="Stopped", start="Auto",
                                         path=r"C:\Program Files\Peri\PeriService.exe")]))["microatm"]
        self.assertIn("SERVICE_STOPPED:PeriService", [f["code"] for f in d["findings"]])

    def test_its_version_is_reported_for_the_server_to_judge(self):
        r = dh._enrich_device("Ingenico Move 2500", {"Status": "OK", "Class": "Ports", "InstanceId": r"USB\VID_0B00&PID_0071\1"})
        e = ev()
        e["software"] = [{"key": "periservice", "name": "Micro-ATM PeriService", "process": "PeriService", "installed": True,
                          "version": "1.0.3", "source": "service program", "running": True, "crashes": []}]
        inv = self.run_dx(health(microatm=status("microatm", r)), e)["microatm"]["software"]
        p = next(x for x in inv if x["key"] == "periservice")
        self.assertEqual((p["installed"], p["version"], p["expected"], p["running"]), (True, "1.0.3", True, True))

    def test_periservice_is_reported_under_both_the_passbook_printer_and_the_micro_atm(self):
        self.assertEqual(dg.sw_devices(dg.SOFTWARE_BY_KEY["periservice"]), ("printer", "microatm"))
        self.assertEqual(dg.sw_devices(dg.SOFTWARE_BY_KEY["llt"]), ("microatm",))
        self.assertIn(dg.SOFTWARE_BY_KEY["periservice"], dg.MICROATM_SOFTWARE)
        r = dh._enrich_device("Ingenico Move 2500", {"Status": "OK", "Class": "Ports", "InstanceId": r"USB\VID_0B00&PID_0071"})
        e = ev()
        e["software"] = [{"key": "periservice", "name": "PeriService", "process": "PeriService", "installed": True,
                          "version": "1.1.66", "source": "installed programs", "running": True, "crashes": []}]
        d = self.run_dx(health(microatm=status("microatm", r)), e)["microatm"]
        self.assertEqual([x["key"] for x in d["software"] if x["key"] == "periservice"], ["periservice"])


class EpsonNamesFromARealPc(unittest.TestCase):
    """The names a real CSP PC showed (Nov 2026), so the matching is not guesswork."""
    import re as _re

    def hit(self, pattern, name):
        return bool(self._re.search(pattern, name, self._re.I))

    def test_the_scanner_driver_is_matched_but_its_dotnet_wrapper_and_other_epson_printers_are_not(self):
        u = dg.SOFTWARE_BY_KEY["epson_driver"]["uninstall"]
        self.assertTrue(self.hit(u, "EPSON PLQ-22CS/CSM Scanner Driver Ver.1.12d"))
        self.assertFalse(self.hit(u, "EPSON PLQ-22 Scanner Driver DotNetWrapper"))
        self.assertFalse(self.hit(u, "EPSON LX-310 ESC/P Printer Utility Uninstall"))

    def test_the_puras_service_is_matched_but_not_its_log_service(self):
        sv = dg.SOFTWARE_BY_KEY["epson_software"]["service"]
        self.assertTrue(self.hit(sv, "EpsonPuras") and self.hit(sv, "Epson Puras Service"))
        self.assertFalse(self.hit(sv, "EpsonPurasLog") or self.hit(sv, "Epson Puras Log Service"))

    def test_the_version_is_read_from_the_name_when_the_displayversion_is_blank(self):
        self.assertIn("Ver\.?\s*([0-9][0-9.]*[0-9])", dg._software_script(dg.SOFTWARE_BY_KEY["epson_driver"]))

    def test_only_a_plq_marks_a_passbook_printer_not_any_epson(self):
        sw = dg.SOFTWARE_BY_KEY["epson_driver"]
        ctx = {"cfg": {}}
        plq = {"present": True, "_row": {"name": "EPSON PLQ-22CS", "instance": r"USB\VID_04B8&PID_0001"}}
        lx = {"present": True, "_row": {"name": "EPSON LX-310 ESC/P", "instance": r"USB\VID_04B8&PID_0005"}}
        self.assertTrue(dg._is_expected(sw, plq, ctx))
        self.assertFalse(dg._is_expected(sw, lx, ctx))

    def test_periservice_is_also_watched_under_its_real_service_host_process(self):
        self.assertIn("WindowsServiceHost", dg._software_script(dg.SOFTWARE_BY_KEY["periservice"]))


class RdState(unittest.TestCase):
    BIO = {"configured": True, "present": True, "ok": True, "status": "OK", "resolved_name": "MorphoSmart"}

    def setUp(self):
        dc.clear_cache()

    def test_ready_and_not_ready_are_reported_as_facts(self):
        for answers, expected in (([{"status": "READY", "info": "Morpho_RD_Service", "port": 11100}], "READY"),
                                  ([{"status": "NOTREADY", "info": "Morpho_RD_Service", "port": 11100}], "NOT_READY")):
            dc.clear_cache()
            with mock.patch.object(dc, "probe_rd_services", return_value=answers):
                out = dc.apply_biometric_rd_check(dict(self.BIO))
            self.assertEqual(out["rd_state"], expected)
            self.assertTrue(out["ok"])                       # NOT READY still never turns the device red


if __name__ == "__main__":
    unittest.main()


class PrinterDriverMissing(Base):
    USB_PLQ = dh._enrich_device("Olivetti PR2 Plus", {"Status": "OK", "Class": "USB",
                                                      "InstanceId": r"USB\VID_0B1C&PID_000D\ABC123"})
    EPSON_DIRECT = dh._enrich_device("USB Printing Support", {"Status": "OK", "Class": "USB",
                                                              "InstanceId": r"USB\VID_04B8&PID_000D\ABC123"})

    def test_epson_passbook_printer_over_usb_is_not_a_driver_problem(self):
        out = dh.apply_printer_driver_check(self.picked(self.EPSON_DIRECT), ["Microsoft Print to PDF"])
        self.assertTrue(out["ok"])
        self.assertFalse(out.get("driver_missing"))
        self.assertTrue(out["direct_usb"])

    def picked(self, row):
        return {"configured": True, "present": True, "ok": True, "status": "OK", "resolved_name": row["name"], "_row": row}

    def test_usb_passbook_printer_with_no_windows_printer_is_a_problem(self):
        out = dh.apply_printer_driver_check(self.picked(self.USB_PLQ), ["Microsoft Print to PDF", "HP LaserJet M1005"])
        self.assertFalse(out["ok"])
        self.assertTrue(out["driver_missing"])
        self.assertIn("not installed as a Windows printer", out["status"])

    def test_the_dashboard_finding_explains_it(self):
        st = dh.apply_printer_driver_check(self.picked(self.USB_PLQ), [])
        d = self.run_dx(health(printer=st), evidence())["printer"]
        f = d["findings"][0]
        self.assertEqual((f["code"], f["state"], f["confidence"]), ("PRINTER_DRIVER_NOT_INSTALLED", "DRIVER_ISSUE", "confirmed"))
        self.assertIn(d["severity"], ("high", "critical", "medium"))

    def test_not_flagged_when_a_windows_printer_of_that_model_exists(self):
        out = dh.apply_printer_driver_check(self.picked(self.USB_PLQ), ["Olivetti PR2 Plus ESC/P2"])
        self.assertTrue(out["ok"])
        self.assertEqual(out["installed_as"], "Olivetti PR2 Plus ESC/P2")

    def test_a_real_windows_printer_or_a_com_port_printer_is_not_flagged(self):
        win = {"configured": True, "present": True, "ok": True, "status": "idle", "resolved_name": "EPSON PLQ-22",
               "_row": {"name": "EPSON PLQ-22", "ok": True, "status": "idle"}}
        self.assertTrue(dh.apply_printer_driver_check(win, ["EPSON PLQ-22"])["ok"])
        com = dh._enrich_device("TVS MSP 250 (COM4)", {"Status": "OK", "Class": "Ports",
                                                       "InstanceId": r"USB\VID_1A86&PID_7523\5&1"})
        self.assertTrue(dh.apply_printer_driver_check(self.picked(com), [])["ok"])

    def test_an_already_failing_printer_is_left_as_it_is(self):
        bad = dict(self.picked(self.USB_PLQ), ok=False, status="Error")
        self.assertEqual(dh.apply_printer_driver_check(bad, []), bad)


class RealServiceNames(Base):
    """Names read from real CSP PCs: PeriService runs as Windows service 'PinpadService'; Epson's is 'EpsonPuras'."""
    PINPAD = dict(name="PinpadService", display="PinpadService", state="Stopped", start="Auto",
                  path=r"C:\TCSKioskPinpad\bin\WindowsServiceHost.exe")

    def test_stopped_pinpadservice_is_found_on_a_printer_only_pc_of_any_make(self):
        st = status("printer", {"name": "TVS MSP 250", "instance": "", "cm_code": 0, "problem": "", "status": "x"})
        d = self.run_dx(health(printer=st), evidence(printers=[dict(PRN, Name="TVS MSP 250", DriverName="TVS")],
                                                    services=[svc(**self.PINPAD)]))["printer"]
        self.assertIn("SERVICE_STOPPED:PinpadService", [f["code"] for f in d["findings"]])

    def test_stopped_pinpadservice_is_found_for_the_micro_atm(self):
        r = dh._enrich_device("Ingenico Move 2500", {"Status": "OK", "Class": "Ports", "InstanceId": r"USB\VID_0B00&PID_0071\1"})
        d = self.run_dx(health(microatm=status("microatm", r)), ev(services=[svc(**self.PINPAD)]))["microatm"]
        self.assertIn("SERVICE_STOPPED:PinpadService", [f["code"] for f in d["findings"]])

    def test_epson_puras_service_stopped_is_found_but_its_log_service_is_ignored(self):
        puras = svc("EpsonPuras", "Epson Puras Service", state="Stopped", start="Auto", path=r"C:\Program Files\EPSON\EPuras\EPuras.exe")
        log = svc("EpsonPurasLog", "Epson Puras Log Service", state="Stopped", start="Auto", path=r"C:\Program Files\EPSON\EPuras\log.exe")
        codes = [f["code"] for f in self.run_printer(services=[puras, log])["findings"]]
        self.assertIn("SERVICE_STOPPED:EpsonPuras", codes)
        self.assertNotIn("SERVICE_STOPPED:EpsonPurasLog", codes)

    def run_printer(self, **kw):
        kw.setdefault("printers", [PRN])
        return self.run_dx(health(printer=plq_status()), evidence(**kw))["printer"]

    def test_the_software_query_looks_for_both_service_names(self):
        script = dg._software_script(dg.SOFTWARE_BY_KEY["periservice"])
        self.assertIn("Pinpad", script)
        self.assertIn("Peri", script)


class PrinterSoftwareCrashes(Base):
    """A crash of the passbook printer's own software (Epson Puras, PeriService) is a PRINTER problem, found from Windows'
    crash records - no 'CSP software' box needed."""

    def sw(self, key, name, minutes_ago, process="", running=True):
        return {"key": key, "name": name, "process": process, "installed": True, "version": "1.0", "source": "service program",
                "running": running, "service_state": "Running" if running else "Stopped", "started": [],
                "crashes": [{"id": 1000, "t": NOW - timedelta(minutes=m)} for m in minutes_ago]}

    def printer(self, software):
        return self.run_dx(health(printer=plq_status()), evidence(printers=[PRN], software=software))["printer"]

    def test_an_epson_puras_crash_today_is_a_passbook_printer_problem(self):
        d = self.printer([self.sw("epson_software", "Epson printer software (Puras service)", [30], running=False)])
        f = next(f for f in d["findings"] if f["code"] == "SOFTWARE_CRASHED")
        self.assertEqual(f["title"], "The passbook printer software (Epson printer software (Puras service)) crashed recently")
        self.assertIn("passbook", " ".join(f["actions"]))

    def test_repeated_crashes_are_unstable(self):
        d = self.printer([self.sw("epson_software", "Epson printer software (Puras service)", [30, 600, 3000], running=False)])
        self.assertIn("SOFTWARE_UNSTABLE", [f["code"] for f in d["findings"]])

    def test_periservice_running_now_with_crashes_earlier_in_the_week_is_not_a_problem(self):
        # field case: 6 crashes in 7 days, last 22 h ago, but PeriService running fine now
        d = self.printer([self.sw("periservice", "PeriService", [22 * 60, 30 * 60, 50 * 60, 70 * 60, 90 * 60, 120 * 60],
                                  process="PeriService")])
        self.assertFalse([f for f in d["findings"] if f["code"].startswith("SOFTWARE_")])
        self.assertTrue([n for n in d["notes"] if "PeriService is running right now" in n])

    def test_a_periservice_crash_shows_on_the_printer_and_the_micro_atm(self):
        peri = self.sw("periservice", "PeriService", [20], process="PeriService", running=False)
        r = dh._enrich_device("Ingenico Move 2500", {"Status": "OK", "Class": "Ports", "InstanceId": r"USB\VID_0B00&PID_0071\1"})
        e = evidence(printers=[PRN], software=[peri])
        d = self.run_dx(health(printer=plq_status(), microatm=status("microatm", r)), e)
        self.assertIn("SOFTWARE_CRASHED", [f["code"] for f in d["printer"]["findings"]])
        self.assertIn("SOFTWARE_CRASHED", [f["code"] for f in d["microatm"]["findings"]])

    def test_llt_crashes_never_appear_on_the_printer(self):
        llt = self.sw("llt", "Ingenico LLT", [20], process="jLLT")
        self.assertNotIn("SOFTWARE_CRASHED", [f["code"] for f in self.printer([llt])["findings"]])

    def test_a_background_service_is_never_reported_as_not_open(self):
        d = self.printer([self.sw("epson_software", "Epson printer software (Puras service)", [], running=False)])
        self.assertFalse(any("is not open right now" in n for n in d["notes"]))
