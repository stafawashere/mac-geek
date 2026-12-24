"""Disk, graphics and network traffic readings, from made-up registry entries and command output."""
import unittest
from unittest import mock

import helper
import diagnose
import follow
import observe
from diagnosis import activity, network, speed

TRAFFIC = (
   ",bytes_in,bytes_out,\n"
   "Total Since.11,9000000,9000000,\n"
   ",bytes_in,bytes_out,\n"
   "Some App, Inc.11,6970,4317,\n"
   "com.thing.agent.12,0,122893,\n"
   "idle.13,0,0,\n"
)


def driver(identifier, read, written, children=()):
   return {
      "IORegistryEntryID": identifier,
      "IOObjectClass": "IOBlockStorageDriver",
      "Statistics": {"Bytes (Read)": read, "Bytes (Write)": written},
      "IORegistryEntryChildren": list(children),
   }


def device(location, child):
   return {"IOObjectClass": "IOBlockStorageDevice", "Protocol Characteristics": {"Physical Interconnect Location": location}, "IORegistryEntryChildren": [child]}


def client(identifier, pid, *times, key="accumulatedGPUTime"):
   return {"IORegistryEntryID": identifier, "IOUserClientCreator": "pid %s, Program %s" % (pid, pid), "AppUsage": [{key: spent} for spent in times]}


def accelerator(use, *clients, key="Device Utilization %"):
   return [{"PerformanceStatistics": {key: use}, "IORegistryEntryChildren": list(clients)}]


class Case(unittest.TestCase):
   def setUp(self):
      self.patch("diagnosis.programs.program", side_effect=lambda identifier, short_name: "program %s" % identifier)
      self.patch("diagnosis.programs.app_of", side_effect=lambda row: {"app": "Editor"} if row["pid"] == 11 else {})

   def patch(self, target, *arguments, **options):
      patcher = mock.patch(target, *arguments, **options)
      self.addCleanup(patcher.stop)

      return patcher.start()


class Disks(Case):
   def test_a_disk_image_is_not_counted(self):
      entries = [device("Internal", driver(1, 100, 200)), device("File", driver(2, 5000, 6000))]
      self.assertEqual(activity.parse_disks(entries), {1: (100, 200)})

   def test_statistics_deeper_than_the_driver_are_not_taken(self):
      nested = {"IOObjectClass": "IOMedia", "IORegistryEntryID": 1, "Statistics": {"Bytes (Read)": 0, "Bytes (Write)": 0}}
      self.assertEqual(activity.parse_disks([device("Internal", driver(1, 100, 200, [nested]))]), {1: (100, 200)})

   def test_renamed_disk_counters_are_not_zero(self):
      renamed = {"IOObjectClass": "IOBlockStorageDriver", "IORegistryEntryID": 1, "Statistics": {"Octets (Read)": 5}}
      self.assertRaises(observe.Unread, activity.parse_disks, [device("Internal", renamed)])

   def test_a_disk_that_appeared_during_the_window_is_not_counted_from_its_start(self):
      found = activity.disk_rates({1: (0, 0)}, {1: (2_000_000, 4_000_000), 2: (10**12, 0)}, 2)
      self.assertEqual(found, {"disk_read_mb_s": 1.0, "disk_written_mb_s": 2.0})

   def test_programs_are_ranked_with_their_app_and_the_cover_is_said(self):
      first = {11: (0, 0), 12: (0, 0), 13: (7, 7)}
      second = {11: (1_000_000, 0), 12: (0, 30_000_000), 13: (7, 7), 14: (9**9, 0)}
      found = activity.disk_programs(first, second, 1)
      self.assertEqual(found["top_disk"], [
         {"name": "program 12", "read_mb_s": 0.0, "written_mb_s": 30.0},
         {"name": "program 11", "app": "Editor", "read_mb_s": 1.0, "written_mb_s": 0.0},
      ])
      self.assertIn("this account only", found["top_disk_covers"])


class Graphics(Case):
   def use(self, before, after):
      return activity.graphics_use(activity.parse_graphics(before), activity.parse_graphics(after), 1)

   def test_the_clients_of_one_program_are_added_up(self):
      found = self.use(accelerator(70, client(1, 11, 0), client(2, 11, 0)), accelerator(90, client(1, 11, 200_000_000), client(2, 11, 300_000_000)))
      self.assertEqual(found, {"gpu_percent": 80, "top_gpu": [{"name": "program 11", "app": "Editor", "percent_of_window": 50.0}]})

   def test_a_client_that_closed_or_lost_history_takes_nothing_away(self):
      before = accelerator(50, client(1, 11, 900_000_000), client(2, 11, 0), client(3, 11, 800_000_000))
      after = accelerator(50, client(2, 11, 100_000_000), client(3, 11, 1_000_000))
      self.assertEqual(self.use(before, after)["top_gpu"], [{"name": "program 11", "app": "Editor", "percent_of_window": 10.0}])

   def test_a_renamed_use_figure_is_missing_and_not_zero(self):
      entries = accelerator(50, client(1, 11, 5), key="Device Use %")
      self.assertIsNone(self.use(entries, entries)["gpu_percent"])

   def test_a_renamed_time_figure_is_missing_and_not_an_empty_list(self):
      entries = accelerator(50, client(1, 11, 5, key="gpuTime"))
      self.assertNotIn("top_gpu", self.use(entries, entries))

   def test_a_disk_that_cannot_be_read_leaves_graphics_readable(self):
      self.patch("diagnosis.activity.WINDOW_SECONDS", 0)
      self.patch("diagnosis.activity.program_bytes", return_value={11: (0, 0)})

      def registry(kind):
         if kind == "IOBlockStorageDevice":
            raise observe.Unread("denied")

         return accelerator(40, client(1, 11, 5))

      self.patch("diagnosis.activity.registry", side_effect=registry)
      result = observe.collect(((activity.FIELDS, activity.measured),))
      self.assertEqual(result["missing"], ["disk_read_mb_s", "disk_written_mb_s"])
      self.assertEqual(result["facts"]["gpu_percent"], 40)


class Network(Case):
   def test_only_the_window_is_read_and_each_name_is_split_at_its_last_dot(self):
      self.patch("diagnosis.network.run", return_value=TRAFFIC)
      found = network.traffic()
      self.assertEqual(found["top_network"], [
         {"name": "program 12", "received_kb": 0.0, "sent_kb": 122.9},
         {"name": "program 11", "app": "Editor", "received_kb": 7.0, "sent_kb": 4.3},
      ])
      self.assertIn("last second", found["network_measured_over"])

   def test_one_block_is_not_a_window(self):
      only_totals = TRAFFIC.rsplit(",bytes_in,bytes_out,", 1)[0]
      self.assertRaises(observe.Unread, network.parse_traffic, only_totals)


class Findings(Case):
   def test_heavy_graphics_names_the_program_only_when_one_leads(self):
      rows = [{"name": "Blender", "percent_of_window": 71.0}]
      self.assertIn("Blender used the graphics processor for 71 percent", speed.graphics_heavy(85, rows))
      self.assertIsNone(speed.graphics_heavy(79, rows))
      self.assertIsNone(speed.graphics_heavy(95, [{"name": "Blender", "percent_of_window": 40.0}]))
      self.assertIn("another app can be behind it", speed.graphics_heavy(90, [{"name": "WindowServer", "percent_of_window": 60.0}]))

   def test_heavy_disk_use_says_when_the_program_is_not_known(self):
      rows = [{"name": "Copier", "read_mb_s": 60.0, "written_mb_s": 55.0}]
      self.assertIn("mostly for Copier", speed.disk_heavy(100, 90, rows))
      self.assertIn("not known", speed.disk_heavy(300, 90, rows))
      self.assertIn("not known", speed.disk_heavy(100, 90, []))
      self.assertIsNone(speed.disk_heavy(50, 49, rows))

   def test_heavy_graphics_with_a_quiet_processor_is_named_by_the_heat_walk(self):
      facts = {
         "thermal_state": "fair", "busiest_cpu_percent": 10.0, "processor_percent_in_use": 5, "cpu_measured_over": "one second",
         "top_cpu": [{"name": "Clock", "cpu_percent": 10.0}], "gpu_percent": 95, "top_gpu": [{"name": "Game", "percent_of_window": 90.0}],
      }
      drawn = diagnose.judge(speed.RULES, facts, [])
      self.patch("diagnose.examine", return_value={"facts": facts, "missing": [], "reasons": {}, "drawn": drawn})
      found = follow.follow("fans-hot")
      self.assertIn("graphics processor", found["advice"])
      self.assertEqual(found["path"][-1]["seen"]["top_gpu"], facts["top_gpu"])


if __name__ == "__main__":
   unittest.main()
