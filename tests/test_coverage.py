"""The saved warranty label is the one of this Mac, and no serial number leaves the module."""
import json
import os
import tempfile
import unittest
from unittest import mock

import helper
import coverage
from store import Refusal

OURS = "TESTSERIAL1"
OTHER = "TESTSERIAL2"
REGISTRY = '    "IOPlatformSerialNumber" = "' + OURS + '"\n'


class SavedCoverage(unittest.TestCase):
   def setUp(self):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.folder = holder.name
      for target, value in (("coverage.RECORDS", self.folder), ("observe.run", mock.Mock(return_value=REGISTRY))):
         patcher = mock.patch(target, value)
         patcher.start()
         self.addCleanup(patcher.stop)

   def save(self, serial, label, inside=None):
      path = os.path.join(self.folder, serial + ".json")
      with open(path, "w", encoding="utf-8") as saved:
         json.dump({"serialNumber": inside or serial, "coverageLabel": label}, saved)

      os.utime(path, (1783512000, 1783512000))

   def refused(self):
      with self.assertRaises(Refusal) as caught:
         coverage.read()

      return caught.exception

   def test_only_the_record_of_this_mac_is_told_with_its_day(self):
      self.save(OTHER, "Another device")
      self.save(OURS, "Coverage Expired " + OURS)
      found = coverage.read()

      self.assertEqual((found["coverage"], found["saved_on"]), ("Coverage Expired", "2026-07-08"))
      self.assertIn("AppleCare & Warranty", found["freshness"])
      self.assertNotIn(OURS, json.dumps(found))

   def test_records_of_other_devices_are_no_answer(self):
      self.save(OTHER, "Another device")
      refusal = self.refused()
      self.assertEqual(refusal.status, "not_found")
      self.assertIn("System Settings", str(refusal))

   def test_a_record_that_names_another_device_is_not_trusted(self):
      self.save(OURS, "Another device", inside=OTHER)
      self.assertEqual(self.refused().status, "unavailable")


if __name__ == "__main__":
   unittest.main()
