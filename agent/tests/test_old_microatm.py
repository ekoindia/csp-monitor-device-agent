"""Old Ingenico Telium 2 micro-ATMs (e.g. iCT220) connect fine in Windows but cannot transact
('Alert irruption' / 'Unauthorized' on their own screen) - the agent must not call them OK."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import device_health as dh
from test_diagnostics import Base, health, row, status

TELIUM2 = r"USB\VID_079B&PID_0028\5&AAAA&0&2"
TETRA = r"USB\VID_0B00&PID_0071\5&BBBB&0&1"


def atm(name, instance):
    return row(name, instance, maker="Ingenico")


class OldModel(unittest.TestCase):
    def test_telium2_is_flagged_and_not_ok(self):
        s = dh.microatm_status("Ingenico Telium (COM21)", [atm("Ingenico Telium (COM21)", TELIUM2)])
        self.assertTrue(s["present"])
        self.assertFalse(s["ok"])
        self.assertIn("Telium 2", s["old_model"])
        self.assertIn("not supported", s["status"])

    def test_current_tetra_model_stays_ok(self):
        s = dh.microatm_status("Ingenico Move 2500", [atm("Ingenico Move 2500", TETRA)])
        self.assertTrue(s["ok"])
        self.assertNotIn("old_model", s)

    def test_morpho_scanner_on_same_vendor_id_is_not_an_old_microatm(self):
        self.assertEqual(dh.old_microatm_model(atm("MorphoSmart MSO1300-E3", r"USB\VID_079B&PID_0047\5&C&0&3")), "")


class OldModelDiagnosis(Base):
    def test_finding_explains_replacement(self):
        s = dh.microatm_status("Ingenico Telium (COM21)", [atm("Ingenico Telium (COM21)", TELIUM2)])
        d = self.run_dx(health(microatm=status("microatm", s["_row"], ok=False, old_model=s["old_model"])))["microatm"]
        self.assertIn("MICROATM_OLD_MODEL", self.codes({"microatm": d}, "microatm"))
        f = [x for x in d["findings"] if x["code"] == "MICROATM_OLD_MODEL"][0]
        self.assertTrue(f["blocks"])
        self.assertIn("Replace", " ".join(f["actions"]))


if __name__ == "__main__":
    unittest.main()
