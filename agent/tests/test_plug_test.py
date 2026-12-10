"""Plug-in test: works whether Step 1 is clicked with the device unplugged or still connected."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import local_ui  # noqa: E402

GPS = {"name": "u-blox 7 - GPS Receiver", "instance": "USB\VID_1546\5&1", "class": "Ports"}
KEY = {"name": "USB Input Device", "instance": "USB\VID_046D\1", "class": "HIDClass"}


class PlugTest(unittest.TestCase):
    def setUp(self):
        local_ui._snapshot.update({"instances": None, "printers": None, "appeared": {}, "gone": set(), "names": {}})
        self.client = local_ui.app.test_client()
        self.scan = mock.patch.object(local_ui, "_scan_for_find")
        self.m = self.scan.start()
        self.watch = mock.patch.object(local_ui, "_watch_unplugs")   # no background thread in tests
        self.watch.start()

    def tearDown(self):
        self.scan.stop(); self.watch.stop()

    def test_plugged_in_after_step1_is_new(self):
        self.m.return_value = ([KEY], [])
        self.client.post("/snapshot")
        self.m.return_value = ([KEY, GPS], [])
        names = [a["name"] for a in self.client.post("/detect").get_json()["appeared"]]
        self.assertEqual(names, [GPS["name"]])

    def test_unplugged_and_replugged_after_step1_is_found(self):
        self.m.return_value = ([KEY, GPS], [])
        self.client.post("/snapshot")
        local_ui._snapshot["gone"].add(GPS["instance"])            # the watcher saw it disappear
        names = [a["name"] for a in self.client.post("/detect").get_json()["appeared"]]
        self.assertEqual(names, [GPS["name"]])

    def test_untouched_device_is_not_reported(self):
        self.m.return_value = ([KEY, GPS], [])
        self.client.post("/snapshot")
        self.assertEqual(self.client.post("/detect").get_json()["appeared"], [])


if __name__ == "__main__":
    unittest.main()
