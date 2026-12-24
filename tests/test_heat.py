import unittest
from unittest import mock

import helper

import diagnose
import observe
import sensors
import smc
from readings import heat

VALUES = {
   "Tp01": 61.4, "Tp05": 70.6, "Tp09": 4.0, "Tp0D": 130.0, "Tg0f": 50.0, "Tg0j": 55.0, "TB0T": 31.0, "TB2T": 33.4,
   "FNum": 2, "F0Ac": 2000, "F0Tg": 2000, "F0Mn": 1500, "F0Mx": 6500, "F0md": 0,
   "F1Ac": 0, "F1Tg": 0, "F1Mn": 1500, "F1Mx": 6500, "F1md": 0,
}


class FakeChip:
   values = VALUES

   def __enter__(self):
      return self

   def __exit__(self, *_):
      pass

   def info(self, name):
      return ("flt ", 4) if name in self.values else None

   def read(self, name):
      return self.values.get(name)


class Heat(unittest.TestCase):
   def setUp(self):
      self.use(VALUES)
      self.patch("readings.heat.sensors.chip_name", return_value="Apple M2 Pro")

   def patch(self, target, *arguments, **options):
      patcher = mock.patch(target, *arguments, **options)
      self.addCleanup(patcher.stop)

      return patcher.start()

   def use(self, values):
      self.patch("readings.heat.smc.Chip", type("Made", (FakeChip,), {"values": values}))

   def test_generation_is_matched_as_a_whole_word(self):
      self.assertIn("Tp1h", sensors.keys_for("Apple M2 Pro")["cpu"])
      self.assertEqual(sensors.keys_for("Apple M20"), {"cpu": {}, "gpu": {}})
      self.assertIn("TC0c", sensors.keys_for("Intel(R) Core(TM) i7-9750H")["cpu"])

   def test_m4_graphics_keys_differ_by_size(self):
      base, large = sensors.keys_for("Apple M4")["gpu"], sensors.keys_for("Apple M4 Max")["gpu"]

      self.assertEqual(("Tg0G" in base, "Tg1U" in base), (True, False))
      self.assertEqual(("Tg0G" in large, "Tg1U" in large), (False, True))

   def test_implausible_readings_are_left_out(self):
      facts = observe.observe("heat")["facts"]

      self.assertEqual((facts["cpu_hottest_c"], facts["cpu_average_c"]), (71, 66))
      self.assertEqual((facts["gpu_hottest_c"], facts["gpu_average_c"], facts["battery_c"]), (55, 52, 33))

   def test_fans_are_compact_rows(self):
      rows = observe.observe("heat")["facts"]["fans"]

      self.assertEqual(rows, [{"fan": 0, "rpm": 2000, "percent": 10, "manual": False}, {"fan": 1, "rpm": 0, "percent": 0, "manual": False}])

   def test_a_mac_without_fans_says_none(self):
      self.use({**VALUES, "FNum": 0})

      self.assertEqual(observe.observe("heat")["facts"]["fans"], "none")

   def test_an_unknown_chip_is_missing_and_not_guessed(self):
      self.patch("readings.heat.sensors.chip_name", return_value="Apple A99")
      result = observe.observe("heat")

      self.assertEqual(result["missing"], sorted(heat.TEMPERATURE_FIELDS))
      self.assertEqual(result["status"], "partial")

   def test_a_chip_that_does_not_answer_is_unread(self):
      self.patch("readings.heat.smc.Chip", side_effect=smc.ChipError("no"))
      result = observe.observe("heat")

      self.assertEqual(result["status"], "unavailable")
      self.assertEqual(set(result["facts"].values()), {None})

   def test_the_speed_check_reads_heat_and_fans(self):
      found = diagnose.examine("speed", "check", only=("fans",))

      self.assertEqual(found["facts"]["cpu_hottest_c"], 71)
      self.assertEqual(found["facts"]["gpu_hottest_c"], 55)
      self.assertEqual(found["drawn"], [])

   def test_only_manual_fans_are_a_finding(self):
      self.use({**VALUES, "F1md": 1})
      found = diagnose.examine("speed", "check", only=("fans",))

      self.assertEqual([sentence for _, sentence in found["drawn"]], ["Another app controls the fans."])


if __name__ == "__main__":
   unittest.main()
