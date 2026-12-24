"""Each area against recorded output, then against the ways its sources can fail."""
import json
import os
import plistlib
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import helper
import diagnose
import observe
import registry
from diagnosis import folders, network, power, reports
from diagnosis.rules import Rule, say
from store import Refusal

RECORDED = os.path.join(helper.ROOT, "tests", "recorded", "diagnose")
SECRETS = ("SERIAL123", "SecretNet", "10.20.30.1", "9.9.9.9", "Secret Song", "Sam")


def recorded(name):
   with open(os.path.join(RECORDED, name), encoding="utf-8") as source:
      return source.read()


def normal(command):
   """What a healthy Mac prints, as (output, errors, code)."""
   tool = os.path.basename(command[0])
   if tool == "system_profiler":
      return json.dumps({command[1]: json.loads(recorded("profiler.json"))[command[1]]}), "", 0

   spoken = {
      "top": recorded("top.txt"), "sample": recorded("sample.txt"), "netstat": recorded("netstat.txt"), "scutil": recorded("scutil.txt"),
      "pmset": recorded("assertions.txt") if "assertions" in command else "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t40%; discharging; 3:00 remaining present: true\n",
      "ps": "4000011\n4000012\n", "ping": "4 packets transmitted, 4 packets received, 0.0% packet loss", "dig": ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1",
      "diskutil": plistlib.dumps({"Snapshots": [{}, {}]}).decode(), "fdesetup": "FileVault is Off.\n", "socketfilterfw": "Firewall is enabled. (State = 1)",
      "csrutil": "System Integrity Protection status: enabled.", "xprotect": "Version: 5380 Installed: 2026-12-19 06:29:05 +0000", "profiles": "MDM enrollment: No",
      "mdls": "kMDItemLastUsedDate = 2020-01-01 00:00:00 +0000\nkMDItemLastUsedDate = (null)\n", "softwareupdate": "* Label: macOS 27.5\n\tAction: restart,\n",
      "du": "100\t/x/a\n400000\t/x\n", "file": "Mach-O universal binary [x86_64] [arm64]", "lsof": "p1\nfcwd\nf1\n", "launchctl": "PID\tStatus\tLabel\n",
   }
   if tool == "spctl":
      return ("assessments enabled", "", 0) if "--status" in command else ("", command[-1] + ": rejected\n", 3)

   return (spoken[tool], "", 0) if tool in spoken else ("", command[-1] + ": valid on disk", 0)


class Case(unittest.TestCase):
   def patch(self, target, *arguments, **options):
      patcher = mock.patch(target, *arguments, **options)
      self.addCleanup(patcher.stop)

      return patcher.start()

   def commands(self, answer):
      def fake(command, **options):
         output, errors, code = answer(command)
         is_text = options.get("text")

         return subprocess.CompletedProcess(command, code, output if is_text else output.encode(), errors if is_text else errors.encode())

      self.patch("subprocess.run", side_effect=fake)

   def setUp(self):
      self.patch("diagnosis.speed.GROWTH_SECONDS", 0)
      self.patch("diagnosis.activity.WINDOW_SECONDS", 0)
      self.patch("diagnosis.programs.footprint", return_value=300 * 1024**2)

   def run_area(self, area, depth="trace"):
      return diagnose.diagnose(area, depth, "Finder" if area == "app" else None)


class Areas(Case):
   def test_normal_output_is_read_and_nothing_private_is_returned(self):
      self.commands(normal)
      expected = {
         "speed": {"busiest_cpu_percent": 95.5, "top_memory": "Browser Helper"},
         "power": {"keeping_awake": ["Player"], "highest_energy_score": 95.5, "max_capacity_percent": 71},
         "storage": {"snapshots": 2, "disk_health": "Verified", "every_folder_measured": True},
         "network": {"router": "private", "dns_servers": ["private", "public"], "connection": "wi-fi", "vpn": "not connected", "router_answers_of_4": 4, "name_lookup": "answered", "wifi_signal_dbm": -80},
         "security": {"filevault": "off", "gatekeeper": "on", "configuration_profiles": 1, "managed": "no"},
         "hardware": {"usb_devices": ["Hub", "Keyboard"], "thunderbolt_devices": [], "battery_condition": "Service Recommended"},
         "software": {"apps_installed": 2, "intel_only_apps": ["Old Tool"], "not_opened_in_a_year": ["Old Tool"], "apps_without_a_date": 1, "updates_needing_restart": 1},
         "app": {"made_for": "Apple silicon and Intel", "signature": "valid", "gatekeeper": "refused"},
      }
      for area, facts in expected.items():
         with self.subTest(area=area):
            result = self.run_area(area)
            for name, value in facts.items():
               if name == "top_memory":
                  self.assertIn(value, result["facts"][name][0]["name"])
               else:
                  self.assertEqual(result["facts"][name], value, name)

            text = registry.encode(result)
            self.assertLessEqual(len(text.encode()), 4000)
            self.assertFalse([secret for secret in SECRETS if secret in text])

   def test_heavy_swap_and_a_long_uptime_are_named(self):
      from diagnosis import speed

      facts = {"swap_used_gb": 9.0, "installed_gib": 16, "uptime_days": 31, "pressure": "normal"}
      named = lambda **changed: {rule.name for rule, _ in diagnose.judge(speed.RULES, {**facts, **changed}, [])}
      self.assertLessEqual({"much-swap", "long-uptime"}, named())
      self.assertFalse({"much-swap", "long-uptime"} & named(swap_used_gb=7.9, uptime_days=29))

   def test_the_average_since_start_is_told_apart_from_a_spike(self):
      from diagnosis import programs, speed

      now = programs.SYSTEM.mach_absolute_time()
      age = round(now / time.clock_gettime_ns(time.CLOCK_UPTIME_RAW) * 10 * 60e9)
      self.patch("diagnosis.programs.counters_of", side_effect={11: {2: age, 3: age // 2, 10: now - age}, 12: None}.get)
      paths = {10: "/Applications/Editor.app/Contents/MacOS/ed-main", 11: "/Applications/Editor.app/Contents/Frameworks/Editor Helper.app/Contents/MacOS/Editor Helper"}
      self.patch("diagnosis.programs.owner_of", side_effect={11: 10, 12: -1}.get)
      self.patch("diagnosis.programs.path_of", side_effect=lambda pid: paths.get(pid, ""))
      self.patch("diagnosis.programs.program", side_effect=lambda pid, short_name: short_name)

      row = speed.working({"pid": 11, "name": "Editor Helper", "cpu": 95.5})
      self.assertEqual((row["app"], row["awake_minutes"]), ("Editor", 10))
      self.assertAlmostEqual(row["average_percent"], 150, delta=1)
      self.assertRegex(speed.describe(row), "^Editor Helper from Editor is using 96 percent .*averaged 1(49|50) over the 10 minutes the Mac was awake")

      other = speed.working({"pid": 12, "name": "windows", "cpu": 91.0})
      self.assertEqual(other, {"name": "windows", "cpu_percent": 91.0})
      self.assertEqual(speed.describe(other), "windows is using 91 percent of one processor core.")

   def test_a_job_an_app_only_started_is_not_called_part_of_it(self):
      from diagnosis import programs

      paths = {1: "/usr/bin/yes", 2: "/Applications/Tools.app/Contents/bin/compile", 3: "/Applications/Terminal.app/Contents/MacOS/Terminal"}
      self.patch("diagnosis.programs.path_of", side_effect=paths.get)
      self.patch("diagnosis.programs.owner_of", return_value=3)
      self.assertEqual([programs.app_of({"pid": pid, "name": "job"}) for pid in (1, 2)], [{}, {}])

   def test_an_app_kept_inside_another_is_not_named_after_it(self):
      from diagnosis import programs

      inner = "/Applications/Tools.app/Contents/Applications/Meter.app/Contents/"
      paths = {1: inner + "MacOS/Meter", 2: inner + "Helpers/probe"}
      self.patch("diagnosis.programs.path_of", side_effect=paths.get)
      self.patch("diagnosis.programs.owner_of", return_value=1)
      self.patch("diagnosis.programs.program", side_effect=lambda pid, short_name: short_name)
      self.assertEqual([programs.app_of({"pid": pid, "name": name}) for pid, name in ((1, "Meter"), (2, "probe"))], [{}, {"app": "Meter"}])

   def editor(self, used):
      """An app with a quiet main process, two helpers, a web page and a job it only started."""
      from diagnosis import app, programs

      inside = "/Applications/Editor.app/Contents/"
      paths = {
         10: inside + "MacOS/Editor", 11: inside + "Frameworks/Reader.app/Contents/MacOS/Reader", 12: inside + "Frameworks/Drawer.app/Contents/MacOS/Drawer",
         13: "/System/Library/Frameworks/WebKit.framework/XPCServices/Page.xpc/Contents/MacOS/Page", 14: "/usr/bin/yes", 15: "/usr/bin/other",
      }
      self.patch("diagnosis.programs.identifiers", return_value=sorted(paths))
      self.patch("diagnosis.programs.path_of", side_effect=lambda pid: paths.get(pid, ""))
      self.patch("diagnosis.programs.owner_of", side_effect=lambda pid: pid if pid == 15 else 10)
      self.patch("diagnosis.programs.program", side_effect=lambda pid, short_name: os.path.basename(paths[pid]))
      self.patch("diagnosis.programs.sample", side_effect=lambda pid: {"main_thread_free_percent": "none", "busy_in": [str(pid)]})
      rows = [{"pid": pid, "cpu": cpu, "bytes": 1, "energy": 0.0, "name": "short"} for pid, cpu in used.items()]
      self.patch("diagnosis.programs.usage", return_value=rows)
      self.patch("diagnosis.programs.recent", return_value=rows)
      app.members.cache_clear()
      self.addCleanup(app.members.cache_clear)

      return app, app.Target("Editor", "/Applications/Editor.app"), programs

   def test_an_app_is_sampled_in_its_busiest_part(self):
      app, found, _ = self.editor({10: 1.0, 11: 3.0, 12: 223.0, 13: 40.0, 14: 300.0, 15: 400.0})
      self.assertEqual(app.busiest(found)["sampled"], {"name": "Drawer", "cpu_percent": 223.0, "main_thread_free_percent": "none", "busy_in": ["12"]})
      self.assertEqual(app.answering(found)["busy_in"], ["10"])

   def test_a_web_page_of_an_app_can_be_its_busiest_part(self):
      app, found, _ = self.editor({10: 1.0, 11: 3.0, 13: 90.0, 14: 300.0})
      self.assertEqual(app.busiest(found)["sampled"]["name"], "Page")

   def test_the_busiest_part_is_found_when_top_is_too_slow(self):
      app, found, programs = self.editor({10: 1.0, 12: 80.0})
      programs.usage.side_effect = observe.Unread("timed_out")
      self.assertEqual(app.busiest(found)["sampled"]["name"], "Drawer")

   def test_an_app_that_does_not_run_has_no_busiest_part(self):
      app, _, _ = self.editor({15: 400.0})
      self.assertEqual(app.busiest(app.Target("Other", "/Applications/Other.app")), {"sampled": "none"})

   def test_the_first_seconds_give_no_average(self):
      from diagnosis import programs

      started = programs.SYSTEM.mach_absolute_time() - 1000
      self.patch("diagnosis.programs.counters_of", return_value={2: 5, 3: 5, 10: started})
      self.assertEqual(programs.lifetime(1), {})

   def test_a_mac_too_busy_for_top_still_names_its_programs(self):
      def answer(command, **options):
         tool = os.path.basename(command[0])
         if tool == "top":
            raise subprocess.TimeoutExpired(command, options["timeout"])

         listed = "4000011 1024 97.5 Editor\n4000012 2048 3.0 Browser Helper (R\n" if tool == "ps" else normal(command)[0]

         return subprocess.CompletedProcess(command, 0, listed, "")

      self.patch("subprocess.run", side_effect=answer)
      self.patch("diagnosis.programs.footprint", side_effect={4000012: 300 * 1024**2}.get)
      facts = self.run_area("speed", "check")["facts"]
      self.assertEqual(facts["top_cpu"][0], {"name": "Editor", "cpu_percent": 97.5})
      self.assertEqual(facts["top_memory"], [{"name": "Browser Helper (R", "memory_mib": 300}])
      self.assertEqual(facts["busiest_cpu_percent"], 97.5)
      self.assertIn("last minute, without kernel_task", facts["cpu_measured_over"])

   def test_the_counters_hold_the_processor_time_of_this_very_process(self):
      from diagnosis import programs

      sum(range(3_000_000))
      counters = programs.counters_of(os.getpid())
      ticks = programs.SYSTEM.mach_absolute_time() / time.clock_gettime_ns(time.CLOCK_UPTIME_RAW)
      seconds = (counters[programs.USER_TIME] + counters[programs.SYSTEM_TIME]) / ticks / 1e9
      self.assertAlmostEqual(seconds, time.process_time(), delta=0.05)
      self.assertLess(0, counters[programs.STARTED])

   def test_background_jobs_are_listed_with_what_they_use(self):
      from diagnosis import programs, speed

      listed = "PID\tStatus\tLabel\n11\t0\torg.thing.sync\n12\t0\tcom.apple.dock\n13\t0\tapplication.com.app.1\n-\t0\torg.idle\n"
      self.patch("diagnosis.speed.run", return_value=listed)
      self.patch("diagnosis.programs.footprint", side_effect={11: 80 * 1024**2, 12: 1, 13: 1}.get)
      self.assertEqual(speed.background(), {"background_jobs": [{"name": "org.thing.sync", "memory_mib": 80}], "background_job_count": 1})

   def test_open_ports_say_who_can_reach_them(self):
      listed = "p1\ncnode\nf3\nn127.0.0.1:7265\nf4\nn[::1]:7265\np2\ncAirPlay\\x20Receiver\nf5\nn*:7000\nf6\nn*:7000\nn192.168.1.4:80\n"
      self.patch("diagnosis.network.run", return_value=listed)
      self.assertEqual(network.listening()["listening"], [
         {"name": "AirPlay Receiver", "port": 80, "reached_from": "the network"},
         {"name": "AirPlay Receiver", "port": 7000, "reached_from": "the network"},
         {"name": "node", "port": 7265, "reached_from": "this Mac only"},
      ])
      self.patch("diagnosis.network.run", return_value="")
      self.assertRaises(observe.Unread, network.listening)

   def test_places_say_what_comes_back_and_what_is_the_only_copy(self):
      from diagnosis import places

      with tempfile.TemporaryDirectory() as home:
         for path in (".npm", "Library/Developer/Xcode/Archives", "Library/Caches/pip"):
            os.makedirs(os.path.join(home, path))

         sizes = {".npm": (3e9, "whole"), "Archives": (2e9, "whole"), "pip": (0, "denied")}
         self.patch("diagnosis.folders.measure", side_effect=lambda path, until: sizes[os.path.basename(path)])
         with mock.patch.dict(os.environ, HOME=home):
            found = places.known(5)

      self.assertEqual([(row["name"], row["gb"]) for row in found["comes_back"]], [("npm downloads", 3.0)])
      self.assertEqual([(row["name"], row["gb"]) for row in found["only_copy"]], [("Xcode archives", 2.0)])
      self.assertEqual(found["places_not_read"], ["pip downloads"])
      self.assertTrue(all(row["cost"] for row in found["comes_back"] + found["only_copy"]))

   def test_a_cache_a_program_runs_from_is_not_offered_as_free(self):
      from diagnosis import places, storage

      with tempfile.TemporaryDirectory() as home:
         for path in (".cache/uv", ".npm"):
            os.makedirs(os.path.join(home, path))

         listed = os.path.join(home, ".cache/uv") + "/bin/python server\n"
         self.patch("diagnosis.folders.measure", return_value=(3e9, "whole"))
         self.patch("diagnosis.folders.observe.run", return_value=listed)
         with mock.patch.dict(os.environ, HOME=home):
            found = places.known(5)

      self.assertEqual({row["name"]: row.get("in_use") for row in found["comes_back"]}, {"uv downloads": True, "npm downloads": None})
      self.assertIn("3.0 GB can be made", storage.again(found["comes_back"]))
      self.assertIn("not counted: uv downloads", storage.again(found["comes_back"]))
      self.assertNotIn("can be made", storage.again([{"name": "uv downloads", "gb": 3.0, "in_use": True}]))


   def test_each_simulator_is_listed_with_its_own_size(self):
      from diagnosis import places, storage

      devices = {"devices": {"iOS": [
         {"name": "Phone", "state": "Shutdown", "dataPathSize": 2000000000},
         {"name": "Tablet", "state": "Booted", "dataPathSize": 16000000000},
         {"name": "Empty", "state": "Shutdown", "dataPathSize": 18000000},
      ]}}
      with tempfile.TemporaryDirectory() as home:
         os.makedirs(os.path.join(home, places.SIMULATORS))
         self.patch("diagnosis.folders.measure", return_value=(3e9, "whole"))
         self.patch("diagnosis.folders.running_from", return_value=set())
         self.patch("diagnosis.places.shared", return_value=({}, True))
         listed = self.patch("diagnosis.places.run", return_value=json.dumps(devices))
         with mock.patch.dict(os.environ, HOME=home):
            found = places.known(5)
            listed.return_value = "xcrun: error"
            unread = places.known(5)

      self.assertEqual([(row["name"], row["gb"], row["booted"]) for row in found["simulators"]], [("Tablet", 16.0, True), ("Phone", 2.0, False)])
      self.assertEqual(unread["simulators"].status, "unavailable")
      self.assertIn("Simulators hold 18.0 GB", storage.devices(found["simulators"]))

   def test_claude_and_toolchain_places_are_named_with_their_cost(self):
      from diagnosis import places

      with tempfile.TemporaryDirectory() as home:
         for path in (".claude/projects", ".rustup/toolchains", ".Trash"):
            os.makedirs(os.path.join(home, path))

         self.patch("diagnosis.folders.measure", return_value=(3e9, "whole"))
         self.patch("diagnosis.folders.running_from", return_value=set())
         self.patch("diagnosis.places.shared", return_value=({os.path.join(home, ".rustup/toolchains"): 2e8}, True))
         with mock.patch.dict(os.environ, HOME=home):
            found = places.known(5)

      self.assertEqual([(row["name"], row.get("frees_at_least_gb")) for row in found["comes_back"]], [("Rust toolchains", 0.2)])
      self.assertEqual(sorted(row["name"] for row in found["only_copy"]), ["Claude session history", "Trash"])

   def test_room_that_can_be_made_again_counts_only_what_is_not_shared(self):
      from diagnosis import storage

      self.assertIsNone(storage.again([{"name": "uv downloads", "gb": 3.0, "frees_at_least_gb": 0.2}]))
      self.assertIn("2.2 GB can be made", storage.again([{"name": "uv downloads", "gb": 3.0, "frees_at_least_gb": 0.2}, {"name": "npm downloads", "gb": 2.0}]))

   def test_apps_without_a_date_are_never_called_unused(self):
      from diagnosis import software

      self.patch("diagnosis.software.installed", return_value=[{"path": "/Applications/%s.app" % name} for name in ("Old Small", "Old Large", "Recent", "Never")])
      self.patch("diagnosis.software.run", return_value="".join("kMDItemLastUsedDate = %s\n" % day for day in ("2020-01-01 00:00:00 +0000", "2020-02-01 00:00:00 +0000", "2099-01-01 00:00:00 +0000", "(null)")))
      self.patch("diagnosis.folders.measure", side_effect=lambda path, until: (9e9 if "Large" in path else 1e9, "whole"))

      found = software.unused_apps(90)

      self.assertEqual([(row["name"], row["gb"]) for row in found["apps"]], [("Old Large", 9.0), ("Old Small", 1.0)])
      self.assertEqual((found["total_gb"], found["no_date"]), (10.0, [{"name": "Never", "gb": 1.0}]))

   def test_the_places_take_no_time_from_the_biggest_folders(self):
      from diagnosis import storage

      given = []
      self.patch("diagnosis.storage.biggest", side_effect=lambda seconds: given.append(seconds) or {})
      self.patch("diagnosis.places.known", side_effect=observe.Unread("denied"))
      found = storage.whole_home(38)
      self.assertEqual((given, {name: value.status for name, value in found.items()}), ([38], dict.fromkeys(storage.PLACE_FIELDS, "denied")))
      self.assertEqual([names for names, _ in storage.READERS["trace"]], [storage.FOLDER_FIELDS + storage.PLACE_FIELDS])

   def test_a_reading_leaves_no_time_limit_behind(self):
      self.commands(normal)
      self.run_area("speed", "glance")
      observe.observe("memory")
      self.assertIsNone(observe.deadline)

   def test_a_refused_app_name_leaves_no_time_limit_behind(self):
      with self.assertRaises(Refusal):
         diagnose.examine("app", "glance", app="No Such App Zebra")

      self.assertIsNone(observe.deadline)

   def assert_unread(self, answer, status):
      """No fact that comes from a command may survive its command failing."""
      self.commands(answer)
      fed = {
         "speed": ("top_cpu", "top_memory", "background_jobs", "memory_growth", "sampled", "disk_read_mb_s", "disk_written_mb_s", "top_disk", "gpu_percent", "top_gpu"),
         "power": ("source", "battery_condition", "keeping_awake", "keeping_awake_count", "awake_holders", "top_energy"),
         "storage": ("volumes", "snapshots", "disk_health", "biggest_folders", "every_folder_measured"),
         "network": ("default_route", "dns_servers", "dns_server_count", "proxy", "vpn", "connection", "listening", "router_answers_of_4", "name_lookup", "wifi_signal_dbm", "top_network"),
         "security": ("filevault", "system_integrity", "gatekeeper", "firewall", "configuration_profiles", "managed", "rejected_apps"),
         "hardware": ("usb_devices", "usb_device_count", "thunderbolt_devices", "disk_health"),
         "software": ("apps_installed", "intel_only_apps", "not_opened_in_a_year", "updates_known"),
         "app": ("running", "memory_mib", "cpu_percent", "signature", "gatekeeper", "open_files", "app_gb", "sampled"),
      }
      for area, names in fed.items():
         result = self.run_area(area)
         self.assertEqual(result["status"], "partial")
         for name in names:
            with self.subTest(area=area, name=name):
               self.assertIsNone(result["facts"][name])
               self.assertIn(name, result["missing"])
               if status:
                  self.assertEqual(result["reasons"][name], status)

   def test_denied_commands_are_named_denied(self):
      self.assert_unread(lambda command: ("", "Operation not permitted", 1 if "ping" not in command[0] else 77), "denied")

   def test_failed_commands_are_unavailable(self):
      """The output looks right, so only the exit code tells that it cannot be trusted."""
      self.assert_unread(lambda command: ("" if "du" in command[0] else normal(command)[0], "it broke", 70), "unavailable")

   def test_silent_commands_are_not_read_as_nothing_found(self):
      self.patch("diagnosis.folders.measure", return_value=(0, "timed_out"))
      self.assert_unread(lambda command: ("", "", 0), None)

   def test_no_way_out_is_an_answer(self):
      only_scoped = "\n".join(line for line in recorded("netstat.txt").splitlines() if "10.20.30.1" not in line)
      self.patch("diagnosis.network.run", return_value=only_scoped)
      self.assertEqual(network.route(), {"default_route": "none", "router": "none"})


class Reports(Case):
   def folder(self, *names):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      for name in names:
         with open(os.path.join(holder.name, name), "w") as target:
            target.write(recorded("crash.ips"))

      self.patch("diagnosis.reports.PERSON", holder.name)
      self.patch("diagnosis.reports.SYSTEM", os.path.join(holder.name, "none"))

      return holder.name

   def test_crashes_are_counted_and_explained(self):
      self.folder("a.ips", "b.ips", "c.ips", "notes.txt")
      result = self.run_area("crashes")
      self.assertEqual(result["status"], "ok")
      self.assertEqual((result["facts"]["app_crashes_7_days"], result["facts"]["panics_30_days"]), (3, 0))
      self.assertEqual(result["facts"]["newest_crash"]["frames"], ["Editor saveFile"])
      self.assertEqual(result["next"], "follow problem=app-crashes")

   def test_a_denied_folder_or_file_is_never_zero_crashes(self):
      path = os.path.join(self.folder("a.ips"), "a.ips")
      os.chmod(path, 0)
      facts = self.run_area("crashes")
      self.assertIsNone(facts["facts"]["app_crashes_7_days"])
      self.assertIsNone(facts["facts"]["crashing_apps"])
      self.assertEqual(facts["reasons"]["newest_crash"], "denied")
      with mock.patch("diagnosis.reports.os.listdir", side_effect=PermissionError):
         denied = self.run_area("crashes")

      self.assertEqual((denied["status"], denied["findings"]), ("denied", []))

   def test_a_damaged_report_is_counted_as_not_read(self):
      with open(os.path.join(self.folder("a.ips"), "b.ips"), "w") as target:
         target.write("not json")

      self.assertEqual(self.run_area("crashes")["facts"]["reports_not_read"], 1)


class Engine(Case):
   def test_a_finding_is_not_drawn_from_a_missing_fact(self):
      rules = (Rule("quiet", "act", ("first", "second"), lambda first, second: say(not second, "Nothing found.")),)
      self.assertEqual(diagnose.judge(rules, {"first": 1, "second": None}, ["second"]), [])
      self.assertEqual(diagnose.judge(rules, {"first": 1}, []), [])
      self.assertEqual(len(diagnose.judge(rules, {"first": 1, "second": 0}, [])), 1)

   def test_names_left_out_before_the_cut_are_counted_too(self):
      result = {"facts": {"person_agents": ["agent"] * 12, "person_agent_count": 15}}
      diagnose.trim(result, result["facts"])
      self.assertEqual(len(result["facts"]["person_agents"]) + result["left_out"]["person_agents"], 15)

   def test_an_unread_count_does_not_stop_the_cut(self):
      result = {"facts": {"displays": [{"width": 1}], "display_count": None}}
      self.assertNotIn("left_out", diagnose.trim(result, result["facts"]))

   def test_a_slow_app_list_does_not_hide_the_waiting_updates(self):
      clock = [0.0]
      needed = {"system_profiler": 20, "softwareupdate": 1.5}

      def slow(command, **options):
         cost = needed.get(os.path.basename(command[0]), 0)
         clock[0] += min(cost, options["timeout"])
         if cost > options["timeout"]:
            raise subprocess.TimeoutExpired(command, options["timeout"])

         output, errors, code = normal(command)

         return subprocess.CompletedProcess(command, code, output, errors)

      self.patch("time.monotonic", side_effect=lambda: clock[0])
      self.patch("subprocess.run", side_effect=slow)
      result = self.run_area("software", "check")

      self.assertIn("apps_installed", result["missing"])
      self.assertEqual(result["facts"]["updates_known"], 1)

   def test_long_lists_are_cut_and_counted(self):
      result = {"facts": {"names": ["n" * 48] * 500, "wide": [{"name": "w" * 900}] * 5}}
      diagnose.trim(result, result["facts"])
      self.assertLessEqual(len(registry.encode(result).encode()), 4000)
      for name, total in (("names", 500), ("wide", 5)):
         self.assertEqual(len(result["facts"][name]) + result["left_out"][name], total)

   def test_app_is_required_for_app_and_refused_elsewhere(self):
      for fields in ({"area": "app", "depth": "glance"}, {"area": "speed", "depth": "glance", "app": "Finder"}):
         result, is_error = registry.respond("diagnose", fields)
         self.assertEqual((result["status"], is_error), ("refused", True))

      self.assertEqual(registry.respond("diagnose", {"area": "app", "depth": "glance", "app": "../Finder"})[0]["status"], "unknown_app")

   def test_every_rule_can_be_drawn_and_leads_to_a_command_that_exists(self):
      for area in registry.AREAS:
         facts = {name for names, _ in diagnose.readers(area, "trace") for name in names}
         for rule in diagnose.area_module(area).RULES:
            with self.subTest(area=area, rule=rule.name):
               self.assertLessEqual(set(rule.needs), facts)
               self.assertIn(rule.level, ("act", "watch"))
               if rule.next:
                  name, *pairs = rule.next.split()
                  self.assertIsNone(registry.problem(name, dict(pair.split("=") for pair in pairs)))

   def test_a_cut_off_folder_keeps_its_partial_size(self):
      self.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("du", 1, output=b"100\t/x/a\n50\t/x/b\n"))
      self.assertEqual(folders.measure_all(["/x"], 5), {"/x": (150 * 1024, "timed_out")})

   def test_each_program_that_prevents_sleep_is_told_once_with_its_longest_hold(self):
      output = (
         "Listed by owning process:\n"
         '   pid 10(coreaudiod): [0x1] 03:25:41 PreventUserIdleSystemSleep named: "tap"  \n\tCreated for PID: 20. \n'
         '   pid 30(Player): [0x2] 00:05:00 NoIdleSleepAssertion named: "a"  \n'
         '   pid 30(Player): [0x3] 30:44:40 PreventUserIdleSystemSleep named: "b"  \n'
         '   pid 40(powerd): [0x4] 40:00:00 PreventUserIdleSystemSleep named: "screen"  \n'
         '   pid 50(WindowServer): [0x5] 50:00:00 UserIsActive named: "tickle"  \n'
      )
      self.patch("diagnosis.programs.program", side_effect=lambda identifier, name: {20: "Recorder"}.get(identifier, name))
      self.assertEqual(power.parse_holders(output), [{"name": "Player", "minutes": 1844}, {"name": "coreaudiod", "minutes": 205, "for": "Recorder"}])


if __name__ == "__main__":
   unittest.main()
