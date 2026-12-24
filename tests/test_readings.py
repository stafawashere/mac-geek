"""Each reading against recorded output, then against the ways its sources can fail."""
import contextlib
import os
import plistlib
import pwd
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import helper
import observe
import registry
from readings import audio, backup, baseline, displays, memory, power, processes, space, startup
import test_heat

RECORDED = os.path.join(helper.ROOT, "tests", "recorded")
STATUSES = ("denied", "unavailable", "timed_out")
MOST_BYTES = 2000
SOURCES = {
   "baseline": ("readings.baseline.sysctl_text", "readings.baseline.sysctl_number", "readings.baseline.sysctl"),
   "memory": ("readings.memory.sysctl_number", "readings.memory.sysctl"),
   "processes": ("readings.processes.run",),
   "space": ("readings.space.important_usage_bytes", "readings.space.os.statvfs"),
   "power": ("readings.power.run", "readings.power.process_info"),
   "displays": ("readings.displays.graphics",),
   "audio": ("readings.audio.Sound",),
   "startup": ("readings.startup.os.listdir", "readings.startup.run"),
   "backup": ("readings.backup.run",),
   "heat": ("readings.heat.sensors.chip_name", "readings.heat.smc.Chip"),
}


def recorded(name):
   with open(os.path.join(RECORDED, name), encoding="utf-8") as source:
      return source.read()


def answers(**outputs):
   """Stand in for observe.run. Each keyword is a command word; its value is output, (output, errors) or an exception."""
   def fake_run(*command, with_errors=False):
      for word, answer in outputs.items():
         if word in command or os.path.basename(command[0]) == word:
            if isinstance(answer, Exception):
               raise answer

            output, errors = answer if isinstance(answer, tuple) else (answer, "")

            return (output, errors) if with_errors else output

      raise AssertionError("unexpected command " + " ".join(command))

   return fake_run


class Screens:
   def __init__(self, sizes=((3024, 1964, 1512, 982, 120.0, 1, 1),), error=0, has_mode=True):
      self.sizes = sizes
      self.error = error
      self.has_mode = has_mode

   def CGGetOnlineDisplayList(self, most, identifiers, count):
      shown = self.sizes[:most]
      for index in range(len(shown)):
         identifiers[index] = index + 1

      count._obj.value = len(shown)

      return self.error

   def CGDisplayCopyDisplayMode(self, display):
      return display if self.has_mode else None

   def CGDisplayModeRelease(self, mode):
      pass

   def CGDisplayModeGetPixelWidth(self, mode):
      return self.sizes[mode - 1][0]

   def CGDisplayModeGetPixelHeight(self, mode):
      return self.sizes[mode - 1][1]

   def CGDisplayModeGetWidth(self, mode):
      return self.sizes[mode - 1][2]

   def CGDisplayModeGetHeight(self, mode):
      return self.sizes[mode - 1][3]

   def CGDisplayModeGetRefreshRate(self, mode):
      return self.sizes[mode - 1][4]

   def CGDisplayIsBuiltin(self, display):
      return self.sizes[display - 1][5]

   def CGDisplayIsMain(self, display):
      return self.sizes[display - 1][6]


class Speakers:
   def __init__(self, defaults=None, names=None, controls=None, broken=()):
      self.defaults = defaults or {"dOut": 10, "dIn ": 11}
      self.names = names or {10: "MacBook Pro Speakers", 11: "MacBook Pro Microphone"}
      self.controls = {("vmvc", 0): 0.69, ("mute", 0): 0} if controls is None else controls
      self.broken = broken

   def device_count(self):
      return 3

   def has(self, device, selector, scope="glob", element=0):
      return (selector, element) in self.controls

   def read(self, device, selector, kind=None, scope="glob", element=0):
      if selector in self.broken:
         raise observe.Unread("unavailable")

      if device == audio.SYSTEM:
         return self.defaults[selector]

      if selector == "tran":
         return audio.code("bltn")

      return self.controls[(selector, element)]

   def name(self, device):
      return self.names[device]


class Readings(unittest.TestCase):
   def patch(self, target, *arguments, **options):
      patcher = mock.patch(target, *arguments, **options)
      self.addCleanup(patcher.stop)

      return patcher.start()

   def agent_folders(self, person, shared=()):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)

      for folder, labels, constant in (("person", person, "PERSON_FOLDER"), ("shared", shared, "SHARED_FOLDER")):
         path = os.path.join(holder.name, folder)
         os.mkdir(path)
         self.patch("readings.startup." + constant, path)

         for index, name in enumerate(labels):
            with open(os.path.join(path, "%03d.plist" % index), "wb") as target:
               plistlib.dump({"Label": name}, target)

   def healthy(self):
      texts = {"kern.osproductversion": "27.4", "kern.osversion": "26A100", "hw.model": "Mac14,9", "machdep.cpu.brand_string": "Apple M2 Pro"}
      self.patch("readings.baseline.sysctl_text", side_effect=texts.__getitem__)
      self.patch("readings.baseline.sysctl_number", return_value=16 * 1024**3)
      self.patch("readings.baseline.sysctl", return_value=(1700000000, 0))
      self.patch("readings.memory.sysctl_number", return_value=1)
      self.patch("readings.memory.sysctl", return_value=types.SimpleNamespace(used=2_000_000_000))
      self.patch("readings.processes.run", side_effect=answers(ps=recorded("ps.txt")))
      self.patch("readings.space.important_usage_bytes", return_value=87_800_000_000)
      self.patch("readings.space.os.statvfs", return_value=types.SimpleNamespace(f_blocks=120_000_000, f_bavail=18_000_000, f_frsize=4096))
      self.patch("readings.power.run", side_effect=answers(pmset=recorded("pmset-charged.txt"), system_profiler=recorded("power.json")))
      self.patch("readings.power.process_info", return_value=(1, False))
      self.patch("readings.displays.graphics", return_value=Screens())
      self.patch("readings.audio.Sound", return_value=Speakers())
      self.agent_folders(["com.example.keys", "dev.example.sync", "dev.example.idle"], ["org.example.helper"])
      self.patch("readings.startup.run", side_effect=answers(launchctl=recorded("launchctl.txt")))
      self.patch("readings.backup.run", side_effect=answers(destinationinfo=recorded("destinationinfo-local.plist"), latestbackup=recorded("latestbackup.txt"), status=recorded("status.plist")))
      self.patch("readings.heat.sensors.chip_name", return_value="Apple M2 Pro")
      self.patch("readings.heat.smc.Chip", test_heat.FakeChip)


class StatusTest(Readings):
   def test_every_kind_has_sources_listed(self):
      self.assertEqual(set(SOURCES) | {"layout"}, set(registry.KINDS))

   def test_every_kind_is_ok_when_its_sources_answer(self):
      self.healthy()
      for kind in SOURCES:
         with self.subTest(kind=kind):
            result = observe.observe(kind)
            self.assertEqual((result["status"], result["missing"]), ("ok", []))

   def test_every_kind_reports_why_nothing_was_read(self):
      for kind, sources in SOURCES.items():
         for status in STATUSES:
            with self.subTest(kind=kind, status=status), contextlib.ExitStack() as patches:
               for source in sources:
                  patches.enter_context(mock.patch(source, side_effect=observe.Unread(status)))

               result = observe.observe(kind)
               read = {name: value for name, value in result["facts"].items() if name != "login_items"}

               self.assertEqual(result["status"], status)
               self.assertEqual(set(read.values()), {None})
               self.assertEqual(result["missing"], sorted(read))

   def test_every_kind_is_partial_when_one_part_fails(self):
      broken = {
         "baseline": ("readings.baseline.sysctl_number", {"side_effect": observe.Unread("denied")}),
         "memory": ("readings.memory.sysctl", {"side_effect": observe.Unread("denied")}),
         "processes": ("readings.processes.run", {"side_effect": answers(ps="200000 10 - a\n200001 20 - b\n")}),
         "space": ("readings.space.important_usage_bytes", {"side_effect": observe.Unread("unavailable")}),
         "power": ("readings.power.process_info", {"side_effect": observe.Unread("unavailable")}),
         "displays": ("readings.displays.graphics", {"return_value": Screens(has_mode=False)}),
         "audio": ("readings.audio.Sound", {"return_value": Speakers(broken=("vmvc",))}),
         "startup": ("readings.startup.run", {"side_effect": observe.Unread("timed_out")}),
         "backup": ("readings.backup.run", {"side_effect": answers(destinationinfo=recorded("destinationinfo-local.plist"), latestbackup=observe.Unread("timed_out"), status=recorded("status.plist"))}),
      }
      self.healthy()
      for kind, (target, behaviour) in broken.items():
         with self.subTest(kind=kind), mock.patch(target, **behaviour):
            result = observe.observe(kind)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["missing"])

   def test_failing_command_is_never_an_empty_list(self):
      self.agent_folders([])
      outcomes = {"exit 1": 1, "exit 0 with nothing": 0}
      for outcome, code in outcomes.items():
         done = subprocess.CompletedProcess((), code, "", "")
         for kind in ("processes", "power", "startup", "backup"):
            with self.subTest(kind=kind, outcome=outcome), mock.patch("subprocess.run", return_value=done):
               result = observe.observe(kind)
               from_command = {
                  "processes": ("top_memory", "top_cpu"),
                  "power": ("source", "charge_percent", "battery_condition"),
                  "startup": ("person_third_party_loaded",),
                  "backup": ("destination", "latest_backup", "running"),
               }[kind]

               self.assertNotEqual(result["status"], "ok")
               self.assertEqual([result["facts"][name] for name in from_command], [None] * len(from_command))

   def test_no_display_list_is_a_failure_and_not_zero_screens(self):
      for library in (Screens(sizes=()), Screens(error=1001)):
         with mock.patch("readings.displays.graphics", return_value=library):
            result = observe.observe("displays")

         self.assertEqual((result["status"], result["facts"]), ("unavailable", {"display_count": None, "displays": None}))

   def test_unreadable_agent_folder_is_denied_and_a_missing_one_is_empty(self):
      with mock.patch("readings.startup.os.listdir", side_effect=PermissionError), mock.patch("readings.startup.run", side_effect=observe.Unread("denied")):
         result = observe.observe("startup")

      self.assertEqual((result["status"], result["facts"]["person_agents"]), ("denied", None))

      with mock.patch("readings.startup.os.listdir", side_effect=FileNotFoundError):
         self.assertEqual(startup.person(), {"person_agents": [], "person_agent_count": 0})


class ParsingTest(Readings):
   def test_processes_are_ordered_by_each_measure(self):
      result = processes.parse(recorded("ps.txt"))

      self.assertEqual(result["top_memory"][0], {"name": "Brave Browser He", "memory_mib": 735})
      self.assertEqual(result["top_cpu"][0], {"name": "mediaanalysisd", "cpu_percent": 47.7})
      self.assertEqual((len(result["top_memory"]), len(result["top_cpu"])), (6, 6))

   def test_process_is_named_by_its_file_and_never_by_its_own_title(self):
      started = subprocess.Popen(["deploy --token=abc123", "20"], executable="/bin/sleep")
      try:
         output = observe.run("/bin/ps", "-p", str(started.pid), "-o", processes.COLUMNS)
         result = processes.parse(output)
      finally:
         started.kill()
         started.wait()

      self.assertNotIn("token", output)
      self.assertEqual([row["name"] for row in result["top_memory"]], ["sleep"])
      self.assertEqual(processes.program(1, "short"), "launchd")
      self.assertEqual(processes.program(200000, "short"), "short")

   def test_battery_condition_uses_the_words_macos_shows(self):
      shown = {"Good": "Normal", "Fair": "Service Recommended", "Poor": "Service Recommended", "Check Battery": "Service Recommended", "New Word": None}
      for code, words in shown.items():
         with self.subTest(code=code):
            health = recorded("power.json").replace('"Good"', '"' + code + '"')
            self.assertEqual(power.parse_health(health)["battery_condition"], words)

   def test_pressure_and_swap(self):
      for level, words in ((1, "normal"), (2, "warning"), (4, "critical"), (3, None)):
         with self.subTest(level=level), mock.patch("readings.memory.sysctl_number", return_value=level):
            self.assertEqual(memory.pressure(), {"pressure": words})

      usage = memory.SwapUsage(total=5_000_000_000, available=3_000_000_000, used=2_000_000_000)
      with mock.patch("readings.memory.sysctl", return_value=usage):
         self.assertEqual(memory.swap(), {"swap_used_gb": 2.0})

   def test_heat_words(self):
      for state, words in enumerate(("nominal", "fair", "serious", "critical", None)):
         with self.subTest(state=state), mock.patch("readings.power.process_info", return_value=(state, True)):
            self.assertEqual(power.heat(), {"thermal_state": words, "low_power_mode": True})

   def test_free_and_total_space_are_not_mixed_up(self):
      room = types.SimpleNamespace(f_blocks=100_000_000, f_bfree=30_000_000, f_bavail=20_000_000, f_frsize=4096)
      with mock.patch("readings.space.os.statvfs", return_value=room):
         self.assertEqual(space.volume(), {"free_gb": 81.9, "total_gb": 409.6})

   def test_uptime_is_in_days(self):
      with mock.patch("readings.baseline.sysctl", return_value=(1_000_000, 0)), mock.patch("time.time", return_value=1_000_000 + 3 * 86400):
         self.assertEqual(baseline.uptime(), {"uptime_days": 3.0})

   def test_agent_file_that_is_not_a_plain_file_does_not_hang(self):
      self.agent_folders(["com.example.keys"])
      os.mkfifo(os.path.join(startup.PERSON_FOLDER, "pipe.plist"))
      code = "import sys; sys.path.insert(0, sys.argv[1]); from readings import startup; print(startup.agents(sys.argv[2]))"
      command = [sys.executable, "-B", "-c", code, os.path.join(helper.ROOT, "core"), startup.PERSON_FOLDER]
      done = subprocess.run(command, capture_output=True, text=True, timeout=10)
      self.assertEqual(done.stdout.strip(), "['com.example.keys', 'pipe']")

   def test_charge_states(self):
      self.assertEqual(power.parse_charge(recorded("pmset-charged.txt")), {"source": "adapter", "charge_percent": 100, "charging": False, "minutes_remaining": "none"})
      self.assertEqual(power.parse_charge(recorded("pmset-discharging.txt")), {"source": "battery", "charge_percent": 64, "charging": False, "minutes_remaining": 192})
      self.assertEqual(power.parse_charge(recorded("pmset-estimating.txt")), {"source": "adapter", "charge_percent": 81, "charging": True, "minutes_remaining": None})
      self.assertEqual(power.parse_charge(recorded("pmset-desktop.txt")), {"source": "adapter", "charge_percent": "none", "charging": "none", "minutes_remaining": "none"})

   def test_a_battery_line_that_cannot_be_read_is_not_no_battery(self):
      facts = power.parse_charge("Now drawing from 'AC Power'\n -InternalBattery-0 (id=0)\tunknown\n")

      self.assertEqual(facts, {"source": "adapter"})

   def test_battery_health_and_a_desktop(self):
      self.assertEqual(power.parse_health(recorded("power.json")), {"battery_condition": "Normal", "cycle_count": 467, "max_capacity_percent": 80})
      self.assertEqual(set(power.parse_health(recorded("power-desktop.json")).values()), {"none"})

      with self.assertRaises(observe.Unread):
         power.parse_health('{"SPPowerDataType": []}')

   def test_screen_sizes(self):
      with mock.patch("readings.displays.graphics", return_value=Screens(sizes=((3024, 1964, 1512, 982, 0.0, 1, 1),))):
         result = observe.observe("displays")

      expected = {"pixels": "3024 x 1964", "looks_like": "1512 x 982", "refresh_hz": "unknown", "built_in": True, "main": True}
      self.assertEqual(result["facts"], {"display_count": 1, "displays": [expected]})

   def test_missing_sound_device_and_control_are_none(self):
      with mock.patch("readings.audio.Sound", return_value=Speakers(defaults={"dOut": 10, "dIn ": 0}, controls={})):
         facts = observe.observe("audio")["facts"]

      self.assertEqual((facts["input_device"], facts["input_transport"]), ("none", "none"))
      self.assertEqual((facts["output_volume_percent"], facts["output_muted"]), ("none", "none"))

   def test_volume_falls_back_to_a_channel(self):
      with mock.patch("readings.audio.Sound", return_value=Speakers(controls={("volm", 1): 0.5})):
         self.assertEqual(audio.loudness(), {"output_volume_percent": 50, "output_muted": "none"})

   def test_loaded_agents_are_counted_by_declared_label(self):
      self.agent_folders(["com.example.keys", "dev.example.sync", "dev.example.idle", "com.apple.quicklook"])
      with mock.patch("readings.startup.run", side_effect=answers(launchctl=recorded("launchctl.txt"))):
         self.assertEqual(startup.loaded(), {"person_third_party_loaded": 2})

   def test_only_twelve_agents_are_named_but_all_are_counted(self):
      self.agent_folders(["dev.example.%02d" % index for index in range(20)])
      result = startup.person()

      self.assertEqual((len(result["person_agents"]), result["person_agent_count"]), (12, 20))


class BackupTest(unittest.TestCase):
   def read(self, **outputs):
      outputs.setdefault("status", recorded("status.plist"))
      with mock.patch("readings.backup.run", side_effect=answers(**outputs)):
         return observe.observe("backup")

   def test_no_destination_is_a_true_answer(self):
      asked = (
         recorded("destinationinfo-none.plist"),
         observe.failure("tmutil: No destinations configured."),
         ("", "tmutil: No destinations configured."),
      )
      for answer in asked:
         result = self.read(destinationinfo=answer)
         self.assertEqual((result["status"], result["facts"]), ("ok", {"destination": "none", "latest_backup": "none", "running": False}))

   def test_the_answer_says_it_covers_time_machine_only(self):
      self.assertEqual(self.read(destinationinfo=recorded("destinationinfo-none.plist"))["covers"], "Time Machine only")

   def test_latest_backup_date(self):
      result = self.read(destinationinfo=recorded("destinationinfo-local.plist"), latestbackup=recorded("latestbackup.txt"))

      self.assertEqual(result["facts"], {"destination": "local", "latest_backup": "2026-12-19", "running": False})

   def test_latestbackup_failing_with_exit_0_is_not_no_backup(self):
      result = self.read(destinationinfo=recorded("destinationinfo-local.plist"), latestbackup=("", recorded("latestbackup-failed.txt")))

      self.assertEqual((result["status"], result["facts"]["latest_backup"]), ("partial", None))

   def test_empty_answer_with_an_error_is_not_no_destination(self):
      result = self.read(destinationinfo=(recorded("destinationinfo-none.plist"), "tmutil requires Full Disk Access privileges."), status=observe.Unread("unavailable"))

      self.assertEqual((result["status"], result["facts"]["destination"]), ("denied", None))

   def test_running_flag_written_as_text(self):
      running = recorded("status.plist").replace("<false/>", "<string>1</string>")
      result = self.read(destinationinfo=recorded("destinationinfo-none.plist"), status=running)

      self.assertIs(result["facts"]["running"], True)


class PrivacyTest(Readings):
   def account(self, login, full_name):
      self.patch("pwd.getpwuid", return_value=pwd.struct_passwd((login, "", 501, 20, full_name, "/Users/" + login, "/bin/zsh")))

   def test_account_names_are_hidden_inside_other_names(self):
      self.account("janed", "Jane Doe")
      for text in ("com.jane.sync", "Janes-MacBook-Pro", "dev.janedoe.idle", "com.JANED.x", "runner.doe.mac"):
         with self.subTest(text=text):
            self.assertNotRegex(observe.label(text).lower(), "jane|doe")

      self.assertEqual(observe.label("com.janet.sync"), "com.janet.sync")

   def test_a_name_that_is_also_a_product_word_is_kept(self):
      self.account("max", "Max Mustermann")

      self.assertEqual(observe.label("AirPods Max"), "AirPods Max")

   def test_agents_carry_no_account_name_or_path(self):
      self.account("jane", "Jane Doe")
      self.agent_folders(["com.jane.sync"], ["com.doe.helper"])
      encoded = registry.encode([startup.person(), startup.shared()])

      self.assertIn("com.me.sync", encoded)
      self.assertNotRegex(encoded, "(?i)jane|doe|/|plist")

   def test_device_names_lose_their_owner(self):
      self.assertEqual(audio.short_name("Sam\u2019s iPhone Microphone"), "iPhone Microphone")
      self.assertEqual(audio.short_name("James' AirPods"), "AirPods")
      self.assertEqual(audio.short_name("Ana Maria's AirPods Pro"), "AirPods Pro")

   def test_markup_and_commands_are_removed_from_names(self):
      self.assertNotRegex(observe.label("x\n<b>$(rm)`;\"\\"), "[\n<>$`;\"\\\\]")


class SizeTest(Readings):
   def test_every_kind_stays_within_the_limit_with_long_names(self):
      self.healthy()
      long_name = "\u9577\u3044\u540d\u524d" * 200
      rows = "".join("%d %d %d.5 %s%d\n" % (200000 + index, 1_000_000 + index, 100 + index, long_name, index) for index in range(40))
      self.patch("readings.processes.run", side_effect=answers(ps=rows))
      texts = dict.fromkeys(("kern.osproductversion", "kern.osversion"), "27.4.1")
      texts.update(dict.fromkeys(("hw.model", "machdep.cpu.brand_string"), long_name))
      self.patch("readings.baseline.sysctl_text", side_effect=texts.__getitem__)
      health = recorded("power.json").replace('"Good"', '"' + long_name + '"')
      self.patch("readings.power.run", side_effect=answers(pmset=recorded("pmset-charged.txt"), system_profiler=health))
      self.patch("readings.displays.graphics", return_value=Screens(sizes=((15360, 8640, 7680, 4320, 240.0, 0, 0),) * 20))
      self.patch("readings.audio.Sound", return_value=Speakers(names={10: long_name, 11: long_name}))
      self.agent_folders([long_name + str(index) for index in range(60)], [long_name + str(index) for index in range(60)])
      destinations = plistlib.dumps({"Destinations": [{"Kind": long_name + str(index)} for index in range(3)]}).decode()
      self.patch("readings.backup.run", side_effect=answers(destinationinfo=destinations, latestbackup=recorded("latestbackup.txt"), status=recorded("status.plist")))

      for kind in registry.KINDS:
         with self.subTest(kind=kind):
            result = observe.observe(kind)

            self.assertNotEqual(result["status"], "unavailable")
            self.assertLessEqual(len(registry.encode(result).encode("utf-8")), MOST_BYTES)


if __name__ == "__main__":
   unittest.main()
