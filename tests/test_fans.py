"""The fan keeper against a chip that is a file, a clock that is a number, and never the real one."""
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from helper import ROOT, DataFolder

import actions
import fankeeper
import fans
import registry
import smc
from store import Refusal

NAME = "0a1b2c3d"
CURVE = [[50, 0], [70, 50], [90, 100]]
FAKE = '''
import json, os
from smc import ChipError

class FileChip:
   """Kept in a file, so that a detached process and the test see the same chip."""

   def __init__(self, path):
      self.path = path
      self.refuse = {}
      self.writes = []

   def __enter__(self):
      return self

   def __exit__(self, *_):
      pass

   def all(self):
      with open(self.path) as saved:
         return json.load(saved)

   def put(self, **changes):
      with open(self.path + ".new", "w") as saved:
         json.dump({**self.all(), **changes}, saved)

      os.replace(self.path + ".new", self.path)

   def info(self, name):
      return ("flt ", 4) if name in self.all() else None

   def read(self, name):
      value = self.all().get(name)
      if value == "broken":
         raise ChipError("broken")

      return value

   def write(self, name, value):
      left = self.refuse.get(name, 0)
      if left:
         self.refuse[name] = left - 1
         raise ChipError("refused " + name)

      if value and self.all().get("dies_at") == name:
         os.kill(os.getpid(), 9)

      self.writes.append((name, value))
      self.put(**{name: value})

   def write_patiently(self, name, value, tries=10, pause=0):
      self.write(name, value)
'''
made = {}
exec(FAKE, made)
FileChip = made["FileChip"]


def message(minutes=60, fan=None, **speed):
   return {"do": "set", "plan": {"fan": fan, **speed}, "minutes": minutes, "id": NAME}


class Bench(unittest.TestCase):
   def setUp(self):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.folder = os.path.join(holder.name, "k")
      os.mkdir(self.folder, 0o755)
      self.path = os.path.join(holder.name, "chip.json")
      keys = {"FNum": 2, "Tp01": 60, "Tg05": 55}
      for fan in (0, 1):
         keys.update({"F%dMd" % fan: 0, "F%dAc" % fan: 1500, "F%dTg" % fan: 0, "F%dMn" % fan: 1000, "F%dMx" % fan: 5000})

      with open(self.path, "w") as saved:
         json.dump(keys, saved)

      self.chip = FileChip(self.path)
      self.clock = 0
      self.events = []

   def keeper(self):
      keeper = fankeeper.Keeper(self.chip, ["Tp01", "Tg05"], os.getuid(), self.folder, lambda: self.clock, self.wait)
      self.addCleanup(keeper.alarm.close)
      self.addCleanup(keeper.bell.close)
      self.addCleanup(keeper.close_door)

      return keeper

   def wait(self, seconds, *others):
      """Time passes at once. Each wait plays the next event."""
      self.clock += seconds
      if self.events:
         self.events.pop(0)()

      if self.clock > 4000:
         raise AssertionError("the keeper never stopped")

      return []

   def modes(self):
      return [self.chip.read("F0Md"), self.chip.read("F1Md")]

   def targets(self):
      return [self.chip.read("F0Tg"), self.chip.read("F1Tg")]

   def hold(self, sent, *events):
      """Run one whole life and return the keeper and its first answer."""
      self.events = list(events)
      keeper, told = self.keeper(), []
      seen = []
      keeper.run(sent, lambda answer: (told.append(answer), seen.append((self.modes(), self.targets()))))
      self.at_start = seen[0]

      return keeper, told[0]

   def assert_given_back(self):
      self.assertEqual((self.modes(), self.targets()), ([0, 0], [0, 0]))
      self.assertFalse(os.path.exists(os.path.join(self.folder, "held.json")))


class PlanTest(Bench):
   def test_a_speed_is_always_inside_the_limits_of_the_fan(self):
      for asked, given in ((1, 1000), (3000, 3000), (20000, 5000)):
         with self.subTest(rpm=asked):
            _, told = self.hold(message(1, rpm=asked))
            self.assertEqual(self.at_start, ([1, 1], [given, given]))
            self.assertEqual([row["clamped"] for row in told["fans"]], [asked != given] * 2)

   def test_a_curve_is_linear_between_its_points(self):
      self.assertEqual([fankeeper.percent_at(CURVE, heat) for heat in (20, 50, 60, 70, 80, 90, 99)], [0, 0, 25, 50, 75, 100, 100])

   def test_only_exact_messages_are_taken(self):
      wrong = [
         [], {}, {"do": "run"}, {"do": "status", "path": "/tmp"}, {**message(percent=50), "command": "x"}, message(0, percent=50), message(721, percent=50),
         message(percent=101), message(percent=True), message(percent=50.5), message(rpm=0), message(fan=10, percent=5), message(fan="0", percent=5), message(percent=5, rpm=5), message(key="F0Tg"),
         message(curve=[[50, 100]]), message(curve=[[50, 0], [50, 100]]), message(curve=[[50, 60], [60, 50], [70, 100]]), message(curve=[[50, 0], [91, 100]]), message(curve=[[50, 0], [80, 99]]),
         {**message(percent=50), "id": "x; ls"},
      ]
      for sent in wrong:
         with self.subTest(sent=sent), self.assertRaises(fankeeper.Wrong):
            fankeeper.check_message(sent)

      fankeeper.check_message(message(curve=CURVE))
      for sensors, uid in ((["F0Tg"], 501), (["Tp0"], 501), ("Tp01", 501), (["Tp01"], "0")):
         with self.subTest(sensors=sensors, uid=uid), self.assertRaises(fankeeper.Wrong):
            fankeeper.check_start({**message(percent=50), "sensors": sensors, "uid": uid})

   def test_every_preset_is_a_plan_the_keeper_takes(self):
      for name, speed in fans.PRESETS.items():
         with self.subTest(preset=name):
            fankeeper.check_message(message(**speed))


class GiveBackTest(Bench):
   def test_the_fans_go_back_when_the_time_is_over(self):
      keeper, _ = self.hold(message(5, percent=50))
      self.assertEqual((keeper.why, self.at_start), ("time", ([1, 1], [3000, 3000])))
      self.assertLess(self.clock, 5 * 60 + 5)
      self.assert_given_back()

   def test_the_fans_go_back_on_every_stop_signal(self):
      for number in fankeeper.SIGNALS:
         with self.subTest(signal=number):
            before = signal.getsignal(number)
            self.addCleanup(signal.signal, number, before)
            keeper = self.keeper()
            self.addCleanup(signal.set_wakeup_fd, -1)
            keeper.listen_for_signals()
            self.events = [lambda: os.kill(os.getpid(), number)]
            keeper.run(message(percent=50), lambda answer: None)
            self.assertEqual(keeper.why, "signal")
            self.assert_given_back()

   def test_the_fans_go_back_on_an_error(self):
      def fail():
         raise RuntimeError("anything")

      keeper, _ = self.hold(message(percent=50), fail)
      self.assertEqual(keeper.why, "RuntimeError")
      self.assert_given_back()

   def test_the_fans_go_back_when_the_second_one_cannot_be_set(self):
      self.chip.refuse["F1Tg"] = 10
      _, told = self.hold(message(percent=50))
      self.assertEqual(told["status"], "failed")
      self.assert_given_back()

   def test_the_fans_go_back_when_it_gets_too_hot(self):
      keeper, _ = self.hold(message(percent=50), lambda: self.chip.put(Tg05=95))
      self.assertEqual(keeper.why, "heat")
      self.assertLess(self.clock, 10)
      self.assert_given_back()

   def test_heat_does_not_stop_full_speed(self):
      keeper, _ = self.hold(message(5, percent=100), lambda: self.chip.put(Tp01=99))
      self.assertEqual(keeper.why, "time")

   def test_three_silent_readings_end_it_and_two_do_not(self):
      broken, whole = lambda: self.chip.put(Tp01="broken"), lambda: self.chip.put(Tp01=60)
      keeper, _ = self.hold(message(5, percent=50), broken, lambda: None, whole)
      self.assertEqual(keeper.why, "time")
      keeper, _ = self.hold(message(5, percent=50), broken)
      self.assertEqual(keeper.why, "sensor")
      self.assert_given_back()

   def test_one_stubborn_fan_does_not_keep_the_other(self):
      seen = []

      def make_stubborn():
         self.chip.refuse["F0Md"] = 3
         self.events.append(lambda: seen.append(self.modes()))
         raise RuntimeError

      self.hold(message(percent=50), make_stubborn)
      self.assertEqual(seen, [[1, 0]])
      self.assert_given_back()

   def test_the_unlock_key_is_set_only_when_needed_and_cleared(self):
      self.chip.put(Ftst=0)
      self.chip.refuse["F0Md"] = 1
      self.hold(message(1, percent=50))
      self.assertIn(("Ftst", 1), self.chip.writes)
      self.assertEqual(self.chip.read("Ftst"), 0)
      self.assert_given_back()

   def test_a_chip_without_the_switch_gets_more_than_one_try(self):
      self.chip.refuse["F0Md"] = 5
      _, told = self.hold(message(1, percent=50))
      self.assertEqual((told["status"], self.at_start), ("ok", ([1, 1], [3000, 3000])))
      self.assert_given_back()

   def test_a_chip_that_never_lets_go_is_named(self):
      self.chip.refuse["F0Md"] = 1000
      _, told = self.hold(message(1, percent=50))
      self.assertEqual(told["status"], "failed")
      self.assertIn("F0Md", told["reason"])

   def slow_chip(self, late):
      """Shows automatic for the first looks after the speed was written."""
      read = self.chip.read
      looks = []

      def slow(name):
         is_early = name == "F1Md" and ("F1Tg", 3000) in self.chip.writes and len(looks) < late
         if is_early:
            looks.append(name)

         return 0 if is_early else read(name)

      self.chip.read = slow

   def test_a_chip_that_shows_the_change_late_is_waited_for(self):
      self.slow_chip(5)
      _, told = self.hold(message(1, percent=50))
      self.assertEqual(told["status"], "ok")
      self.assert_given_back()

   def test_a_chip_that_never_shows_the_change_says_what_it_shows(self):
      self.slow_chip(20)
      _, told = self.hold(message(1, percent=50))
      self.assertEqual(told, {"status": "failed", "reason": "fan 1 did not take the new speed: asked 3000 rpm, the chip shows 3000 rpm in automatic mode"})


class ReasonTest(unittest.TestCase):
   def test_a_named_failure_keeps_its_reason(self):
      with mock.patch.object(fans, "fans_automatic", side_effect=Refusal("failed", "the chip said no")):
         self.assertEqual(registry.perform("fans_automatic", {}), ({"status": "failed", "reason": "the chip said no"}, True))

   def test_an_unexpected_error_stays_hidden(self):
      with mock.patch.object(fans, "fans_automatic", side_effect=ValueError("private text")):
         self.assertNotIn("private text", registry.perform("fans_automatic", {})[0]["reason"])


class HoldTest(Bench):
   def test_a_curve_follows_the_heat_and_ignores_small_steps(self):
      seen = []
      look = lambda heat: lambda: (seen.append(self.targets()[0]), self.chip.put(Tp01=heat))
      self.hold(message(1, curve=CURVE), look(61), look(80), look(90), look(90))
      self.assertEqual(seen, [2000, 2000, 4000, 5000])

   def test_the_plan_is_set_again_after_sleep_reset_the_chip(self):
      seen = []
      self.hold(message(1, percent=50), lambda: self.chip.put(F0Md=0, F0Tg=0), lambda: seen.append((self.modes(), self.targets())))
      self.assertEqual(seen, [([1, 1], [3000, 3000])])

   def test_a_fan_that_another_app_changed_is_left_to_it(self):
      keeper, _ = self.hold(message(percent=50), lambda: self.chip.put(F1Tg=4200))
      self.assertEqual(keeper.why, "other app")
      self.assertEqual((self.modes(), self.targets()), ([0, 1], [0, 4200]))


class DoorTest(Bench):
   """The socket and the detached process, as an ordinary user."""

   def launch(self, sent, **changes):
      self.chip.put(**changes)
      code = "import sys; sys.path.insert(0, %r)\n" % os.path.join(ROOT, "core") + FAKE + "\nimport fankeeper\nfankeeper.CHECK_SECONDS = 0.2\nfankeeper.start(sys.argv[1], lambda: FileChip(%r), %r)\n" % (self.path, self.folder)
      done = subprocess.run(["/usr/bin/python3", "-B", "-c", code, json.dumps({**sent, "sensors": ["Tp01", "Tg05"], "uid": os.getuid()})], capture_output=True, text=True, timeout=20)
      self.addCleanup(self.stop_all)

      return json.loads(done.stdout)

   def processes(self):
      listed = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout.splitlines()
      found = [line.split(None, 2)[:2] for line in listed if self.path in line]

      return {int(pid): int(parent) for pid, parent in found}

   def stop_all(self):
      for pid in self.processes():
         try:
            os.kill(pid, signal.SIGKILL)
         except ProcessLookupError:
            pass

   def wait_until(self, is_true):
      until = time.monotonic() + 8
      while not is_true() and time.monotonic() < until:
         time.sleep(0.05)

      self.assertTrue(is_true())

   def with_client(self):
      for name, value in ((fankeeper, ("FOLDER", self.folder)), (fans, ("ROOT", os.getuid()))):
         patch = mock.patch.object(name, *value)
         patch.start()
         self.addCleanup(patch.stop)

   def test_it_detaches_takes_a_second_plan_and_gives_the_fans_back(self):
      self.with_client()
      self.assertEqual(self.launch(message(percent=50))["status"], "ok")
      self.assertEqual(os.stat(os.path.join(self.folder, "keeper.sock")).st_mode & 0o777, 0o600)
      self.assertEqual(fans.ask(message(fan=1, percent=100))["status"], "ok")
      self.assertEqual(self.targets(), [3000, 5000])
      self.assertEqual(fans.ask({"do": "status", "path": "/tmp"})["status"], "refused")
      self.assertEqual(fans.ask({"do": "automatic"}), {"status": "done"})
      self.assert_given_back()
      self.assertIsNone(fans.ask({"do": "status"}))
      self.wait_until(lambda: not self.processes())

   def test_a_killed_worker_is_cleaned_up_after(self):
      self.launch(message(percent=50))
      found = self.processes()
      worker = next(pid for pid, parent in found.items() if parent in found)
      os.kill(worker, signal.SIGKILL)
      self.wait_until(lambda: self.modes() == [0, 0] and not self.processes())
      self.assert_given_back()

   def test_a_worker_killed_between_mode_and_speed_is_cleaned_up_after(self):
      told = self.launch(message(percent=50), F0Tg=1700, dies_at="F0Tg")
      self.assertEqual(told["status"], "failed")
      self.wait_until(lambda: self.modes() == [0, 0] and not self.processes())
      self.assert_given_back()

   def test_a_killed_guard_ends_the_worker(self):
      self.launch(message(percent=50))
      found = self.processes()
      os.kill(next(pid for pid, parent in found.items() if parent not in found), signal.SIGKILL)
      self.wait_until(lambda: self.modes() == [0, 0] and not self.processes())
      self.assert_given_back()

   def test_fans_held_by_another_app_are_not_touched(self):
      told = self.launch(message(fan=1, percent=50), F0Md=1, F0Tg=2222)
      self.assertEqual(told["status"], "conflict")
      told = self.launch({"do": "automatic"})
      self.assertEqual(told["status"], "conflict")
      self.assertEqual((self.modes(), self.targets()), ([1, 0], [2222, 0]))

   def test_what_a_killed_keeper_left_can_be_given_back(self):
      fankeeper.Record(self.folder).save({"0": [2222, 2222]})
      self.assertEqual(self.launch({"do": "automatic"}, F0Md=1, F0Tg=2222), {"status": "done"})
      self.assert_given_back()

   def test_another_user_is_turned_away(self):
      keeper = self.keeper()
      keeper.accept(message(percent=50))
      near, far = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
      with near, far:
         self.assertEqual(fankeeper.peer_uid(far), os.getuid())
         near.sendall(b'{"do":"automatic"}\n')
         with mock.patch.object(fankeeper, "peer_uid", return_value=os.getuid() + 1):
            self.assertEqual(keeper.answer(far)["status"], "refused")

      self.assertIsNone(keeper.why)
      self.assertEqual(self.modes(), [1, 1])


class CallerTest(DataFolder):
   def rows(self, manual=False, target=0):
      return [{"fan": fan, "rpm": 1500, "target_rpm": target, "least_rpm": 1000, "most_rpm": 5000, "manual": manual} for fan in (0, 1)]

   def patch(self, **values):
      for name, value in values.items():
         patch = mock.patch.object(fans, name, value)
         patch.start()
         self.addCleanup(patch.stop)

   def quiet(self, rows):
      """No chip, no keeper and no password anywhere."""
      self.started = []
      self.patch(read_fans=lambda: rows, ask=lambda sent, seconds=60: None, sensor_keys=lambda: ["Tp01"], saved_record=dict, start_keeper=self.started.append)

   def test_the_whole_text_survives_the_shell_and_applescript(self):
      script = os.path.join(os.path.dirname(self.data), "words")
      with open(script, "w") as saved:
         saved.write("#!/usr/bin/python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n")

      os.chmod(script, 0o700)
      sent = {"note": "it's \"quoted\" $HOME `id` \\ ; & done"}
      self.patch(PYTHON=script)
      wanted = ["-I", "-S", "-c", fans.program(), json.dumps(sent)]
      plain = [line.replace(" with administrator privileges", "").replace(' with prompt "mac-geek wants to change the speed of the fans."', "") for line in fans.SCRIPT]
      self.assertNotIn("administrator", " ".join(plain))
      for words in (["/bin/sh", "-c"], ["/usr/bin/osascript", *(word for line in plain for word in ("-e", line))]):
         with self.subTest(through=words[0]):
            done = subprocess.run([*words, fans.command(sent)], capture_output=True, text=True, timeout=20)
            self.assertEqual(json.loads(done.stdout), wanted)

      self.assertLess(len(fans.command(sent)), 200000)

   def test_the_joined_text_needs_nothing_else(self):
      space = {"__name__": "joined"}
      exec(compile(fans.program(), "joined", "exec"), space)
      self.assertIsNot(space["Chip"], smc.Chip)
      self.assertEqual(set(re.findall(r"^   from (\w+) import", fans.program(), re.MULTILINE)), {"smc"})

   def test_text_that_another_user_could_change_is_not_run(self):
      own = os.stat(os.path.join(ROOT, "core"))
      for uid, mode in ((own.st_uid + 1, 0o755), (own.st_uid, 0o777), (own.st_uid, 0o775)):
         with self.subTest(uid=uid, mode=mode), self.assertRaises(Refusal):
            fans.refuse_if_shared(mock.Mock(st_uid=uid, st_mode=mode))

   def test_another_app_is_named_and_nothing_starts(self):
      self.quiet(self.rows(True, 2222))
      with mock.patch("observe.run", return_value="/Applications/Macs Fan Control.app/Contents/MacOS/Macs Fan Control\n"):
         for name, fields in (("set_fans", {"preset": "full"}), ("fans_automatic", {})):
            with self.subTest(operation=name):
               told = registry.respond(name, fields)[0]
               self.assertEqual((told["status"], told["held_now_by"]), ("conflict", "Macs Fan Control"))

      self.assertEqual(self.started, [])

   def test_the_preview_says_who_has_the_fans_and_what_was_clamped(self):
      self.quiet(self.rows())
      asked = registry.respond("set_fans", {"rpm": "9000", "minutes": "5"})[0]
      self.assertEqual((asked["status"], asked["held_now_by"]), ("needs_yes", "macOS"))
      self.assertIn("so it gets 5000", asked["change"])
      self.assertEqual(self.started, [])

   def test_a_mac_that_does_not_say_who_has_the_fans_is_left_alone(self):
      self.quiet(self.rows(None))
      self.assertEqual(registry.respond("set_fans", {"preset": "full"})[0]["status"], "unavailable")
      self.assertEqual(registry.respond("fans_automatic", {})[0]["status"], "unavailable")

   def test_a_declined_password_changes_nothing(self):
      self.quiet(self.rows())
      self.patch(start_keeper=mock.Mock(side_effect=Refusal("declined", "The password was not given, so nothing was changed.")))
      asked = registry.respond("set_fans", {"preset": "full"})[0]
      told = registry.respond("set_fans", {"preset": "full", "confirm": asked["confirm"]})[0]
      self.assertEqual((told["status"], actions.history()[0]["state"]), ("declined", "not_applied"))

   def test_a_change_is_undone_by_going_back_to_automatic(self):
      rows, held = self.rows(), {}

      def answer(sent, seconds=60):
         if held and sent["do"] == "automatic":
            held.clear()
            return {"status": "done"}

         return {"status": "ok", "fans": [{"fan": 0, "id": held["id"], "target_rpm": 5000, "clamped": False}], "minutes_left": 60} if held else None

      self.quiet(rows)
      self.patch(ask=answer, start_keeper=lambda sent: held.update(id=sent["id"]) or {"status": "ok"})
      asked = registry.respond("set_fans", {"preset": "full"})[0]
      done = registry.respond("set_fans", {"preset": "full", "confirm": asked["confirm"]})[0]
      self.assertEqual((done["status"], done["fans"][0]["target_rpm"]), ("done", 5000))
      self.assertEqual(registry.respond("undo", {"change": done["change"]})[0]["status"], "undone")
      self.assertEqual(held, {})


if __name__ == "__main__":
   unittest.main()
