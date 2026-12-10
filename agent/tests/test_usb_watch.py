"""The fast disconnect watcher: a device that drops off for a second every few seconds is caught (the 5-minute
snapshots miss it), counted correctly, reported with evidence, and a stable device is never flagged."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import diagnostics as dg
import usb_watch
from test_diagnostics import Base, ev, health, status

INST = r"USB\VID_04B8&PID_000D\ABC123"


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def flapping_watcher(cycles, period=5.0, gap=1.0):
    """A device present, then absent for `gap` seconds, every `period` seconds, polled every 0.5 s."""
    clock = FakeClock()
    state = {"present": True}
    w = usb_watch.Watcher(locate=lambda inst: state["present"], clock=clock)
    w.set_target("printer", INST)
    w.poll_once()                                   # first reading: connected (a baseline, never counted)
    clock.t += 0.5
    steps_per_cycle = int(period / 0.5)
    absent_steps = int(gap / 0.5)
    for _ in range(cycles):
        for i in range(steps_per_cycle):
            state["present"] = i >= absent_steps
            w.poll_once()
            clock.t += 0.5
    return w, clock


class WatcherCounts(unittest.TestCase):
    def test_a_device_dropping_every_5_seconds_is_counted(self):
        w, clock = flapping_watcher(cycles=60)                  # 5 minutes
        s = w.stats("printer")
        self.assertEqual(s["drops_1h"], 60)
        self.assertEqual(s["shortest_gap_s"], 5.0)
        self.assertGreater(s["drops_10m"], 0)

    def test_a_stable_device_has_no_drops(self):
        clock = FakeClock()
        w = usb_watch.Watcher(locate=lambda inst: True, clock=clock)
        w.set_target("printer", INST)
        for _ in range(200):
            w.poll_once()
            clock.t += 0.5
        self.assertEqual(w.stats("printer")["drops_1h"], 0)

    def test_an_unreadable_answer_is_never_counted_as_a_disconnect(self):
        clock = FakeClock()
        answers = iter([True, None, None, True, True])
        w = usb_watch.Watcher(locate=lambda inst: next(answers), clock=clock)
        w.set_target("printer", INST)
        for _ in range(5):
            w.poll_once()
        self.assertEqual(w.stats("printer")["drops_1h"], 0)

    def test_old_drops_age_out_of_the_hour(self):
        w, clock = flapping_watcher(cycles=10)
        clock.t += 2 * 3600
        s = w.stats("printer")
        self.assertEqual((s["drops_1h"], s["drops_24h"]), (0, 10))

    def test_targets_come_from_the_check_and_an_absent_device_keeps_its_target(self):
        w = usb_watch.Watcher(locate=lambda inst: True, clock=FakeClock())
        w.update_from_health({"printer": {"configured": True, "present": True, "_row": {"instance": INST}}})
        w.update_from_health({"printer": {"configured": True, "present": False}})
        self.assertIsNotNone(w.stats("printer"))
        w.update_from_health({"printer": {"configured": True, "present": True, "usb": {"instance": "x'; rm"}}})
        self.assertEqual(w._targets["printer"], INST)            # unsafe text is never used

    def test_selective_suspend_setting_is_read(self):
        text = "Current AC Power Setting Index: 0x00000001\nCurrent DC Power Setting Index: 0x00000000"
        self.assertEqual(usb_watch.selective_suspend(runner=lambda: text), {"ac": True, "dc": False})
        self.assertIsNone(usb_watch.selective_suspend(runner=lambda: "nothing"))


class RapidDisconnectFinding(Base):
    def run_with(self, usb, present=True):
        r = {"name": "EPSON PLQ-22", "instance": INST, "cm_code": 0, "problem": "", "status": "OK"}
        st = status("printer", r, present=present)
        return self.run_dx_usb(health(printer=st), usb)["printer"]

    def run_dx_usb(self, h, usb):
        return dg.analyze(h, {}, None, history=self.hist, evidence=ev(), now=dg._now(), usb=usb)

    def test_the_finding_is_raised_with_evidence(self):
        u = {"printer": {"drops_1h": 600, "drops_10m": 120, "shortest_gap_s": 5.0, "drops_24h": 600}}
        with unittest.mock.patch.object(usb_watch, "selective_suspend", return_value={"ac": True, "dc": True}):
            d = self.run_with(u)
        f = d["findings"][0]
        self.assertEqual((f["code"], f["category"], f["confidence"]), ("RAPID_DISCONNECTS", "connection", "confirmed"))
        self.assertIn("600 times", f["title"])
        self.assertTrue(any("selective suspend' is ON" in e for e in f["evidence"]))
        self.assertIn(d["severity"], ("medium", "high", "critical"))   # passbook printer: medium (a workaround exists)

    def test_it_replaces_the_snapshot_not_connected_guess(self):
        u = {"printer": {"drops_1h": 50, "drops_10m": 10, "shortest_gap_s": 5.0, "drops_24h": 50}}
        with unittest.mock.patch.object(usb_watch, "selective_suspend", return_value=None):
            codes = [f["code"] for f in self.run_with(u, present=False)["findings"]]
        self.assertIn("RAPID_DISCONNECTS", codes)
        self.assertNotIn("NOT_CONNECTED", codes)

    def test_five_drops_spread_over_an_hour_are_normal(self):
        times = [1000.0 + 900 * i for i in range(5)]                       # one every 15 minutes
        u = {"printer": {"drops_1h": 5, "drops_10m": 1, "shortest_gap_s": 900.0, "drops_24h": 5, "drop_times": times}}
        self.assertEqual(self.run_with(u)["findings"], [])

    def test_five_drops_within_one_minute_are_a_fault(self):
        times = [1000.0 + 10 * i for i in range(5)]
        u = {"printer": {"drops_1h": 5, "drops_10m": 5, "shortest_gap_s": 10.0, "drops_24h": 5, "drop_times": times}}
        with unittest.mock.patch.object(usb_watch, "selective_suspend", return_value=None):
            codes = [f["code"] for f in self.run_with(u)["findings"]]
        self.assertIn("RAPID_DISCONNECTS", codes)

    def test_a_few_drops_are_not_flagged(self):
        u = {"printer": {"drops_1h": 2, "drops_10m": 0, "shortest_gap_s": 900.0, "drops_24h": 2}}
        self.assertEqual(self.run_with(u)["findings"], [])


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()


from datetime import timedelta  # noqa: E402

from test_diagnostics import NOW  # noqa: E402


class CrashComparison(Base):
    """Disconnect times compared with Windows' records of the device's driver / software failing."""
    ROW = {"name": "EPSON PLQ-22", "instance": INST, "vid": "04B8", "pid": "000D", "cm_code": 0, "problem": "", "status": "OK"}

    def drops(self, minutes_ago):
        return [(NOW - timedelta(minutes=m)).timestamp() for m in minutes_ago]

    def run_it(self, drop_minutes, events=None, software=None, logs_readable=True):
        e = ev(events=events or [])
        if not logs_readable:
            e["events"] = None
        e["software"] = software if logs_readable else None
        u = {"printer": {"drops_1h": len(drop_minutes), "drops_10m": 0, "shortest_gap_s": 5.0,
                         "drops_24h": len(drop_minutes), "drop_times": self.drops(drop_minutes)}}
        # these tests are about comparing disconnects with Windows' error records, not about the burst threshold
        with unittest.mock.patch.object(usb_watch, "selective_suspend", return_value=None),                 unittest.mock.patch.object(dg, "RAPID_WINDOW_SECONDS", 3600):
            d = dg.analyze(health(printer=status("printer", dict(self.ROW))), {}, None, history=self.hist,
                           evidence=e, now=NOW, usb=u)["printer"]
        return next(f for f in d["findings"] if f["code"] == "RAPID_DISCONNECTS")

    def scm_crash(self, minutes_ago, seconds=3):
        return {"provider": "Service Control Manager", "id": 7031,
                "t": NOW - timedelta(minutes=minutes_ago) + timedelta(seconds=seconds),
                "msg": "The Epson Puras Service service terminated unexpectedly."}

    def test_disconnects_at_the_moment_of_driver_crashes_are_blamed_on_software(self):
        mins = [20, 25, 30, 35, 40, 45]
        f = self.run_it(mins, events=[self.scm_crash(m) for m in mins])
        self.assertEqual((f["state"], f["category"]), ("SOFTWARE_ISSUE", "software"))
        self.assertIn("driver / software keeps failing", f["title"])
        self.assertTrue(any("6 of 6 disconnects" in e for e in f["evidence"]))

    def test_usb_driver_errors_naming_the_device_count_too(self):
        mins = [20, 25, 30, 35, 40]
        pnp = [{"provider": "Microsoft-Windows-Kernel-PnP", "id": 411, "t": NOW - timedelta(minutes=m),
                "msg": r"Device USB\VID_04B8&PID_000D\ABC123 had a problem starting."} for m in mins]
        self.assertEqual(self.run_it(mins, events=pnp)["category"], "software")

    def test_program_crash_records_count_too(self):
        mins = [20, 25, 30, 35, 40]
        sw = [{"key": "epson_software", "name": "Epson printer software (Puras service)", "process": "", "installed": True,
               "version": "1.0", "source": "service program", "running": True, "service_state": "Running", "started": [],
               "crashes": [{"id": 1000, "t": NOW - timedelta(minutes=m)} for m in mins]}]
        self.assertEqual(self.run_it(mins, software=sw)["category"], "software")

    def test_no_error_at_those_moments_points_to_power_or_connection(self):
        f = self.run_it([20, 25, 30, 35, 40], events=[self.scm_crash(55)])        # a crash, but not at those times
        self.assertEqual((f["state"], f["category"]), ("SUSPECTED_HARDWARE", "connection"))
        self.assertIn("No driver or software error was recorded", f["root_cause"])
        self.assertIn("earthed", " ".join(f["actions"]))

    def test_only_some_matching_is_mixed_and_not_blamed_on_software(self):
        mins = [20, 25, 30, 35, 40, 45]
        f = self.run_it(mins, events=[self.scm_crash(20)])
        self.assertEqual(f["category"], "connection")
        self.assertTrue(any("1 of 6 disconnects" in e for e in f["evidence"]))

    def test_unreadable_logs_give_no_verdict(self):
        f = self.run_it([20, 25, 30, 35, 40], logs_readable=False)
        self.assertEqual(f["category"], "connection")
        self.assertFalse(any("disconnects happened within" in e for e in f["evidence"]))

    def test_very_recent_disconnects_are_not_compared_yet(self):
        f = self.run_it([1, 2, 3, 4, 5, 6])                     # all newer than the 10-minute log refresh
        self.assertFalse(any("disconnects happened within" in e for e in f["evidence"]))
