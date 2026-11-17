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

    def test_a_few_drops_are_not_flagged(self):
        u = {"printer": {"drops_1h": 2, "drops_10m": 0, "shortest_gap_s": 900.0, "drops_24h": 2}}
        self.assertEqual(self.run_with(u)["findings"], [])


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
