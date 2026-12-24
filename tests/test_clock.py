"""Timers in Clock, with a made-up Clock window standing in for the app."""
import json
import unittest
from unittest import mock

import helper
import actions
import clock
import registry
import screen

OLD = "11111111-2222-3333-4444-555555555555"
COUNTING = clock.is_counting


def node(role, name="", value=None, identifier="", parent=None, element=None):
   made = screen.Node()
   made.role, made.name, made.value, made.identifier, made.parent, made.element = role, name, value, identifier, parent, element
   made.is_enabled, made.is_secure, made.has_label, made.depth = True, False, bool(name), 0

   return made


def spoken(seconds):
   shown = [(seconds // 60, "minutes"), (seconds % 60, "seconds")]

   return ", ".join("%d %s" % (count, unit) for count, unit in shown if count)


class FakeClock:
   """Counts down one second at each reading. One Cancel button serves the chosen timer, as in Clock."""

   def __init__(self):
      self.timers, self.lengths, self.chosen = {}, {}, None
      self.has_menu = self.has_sheet = False
      self.wheels = [0, 0, 0]
      self.deaf_steps, self.late_steps, self.is_stuck, self.can_choose = 0, 0, False, True
      self.waiting = []
      self.lost_cancels = 0
      self.is_hiding_new = self.has_no_wheels = False
      self.pressed = []

   def add(self, identifier, seconds):
      self.timers[identifier], self.lengths[identifier], self.chosen = seconds, seconds, identifier

   def controls(self):
      self.timers = {identifier: left - 1 for identifier, left in self.timers.items()}
      group = node("radiogroup", parent=node("toolbar"))
      nodes = [node("radio", name, name == "Timers", parent=group, element=("tab", name)) for name in ("World Clock", "Alarms", "Stopwatch", "Timers")]
      for identifier, left in self.timers.items():
         if self.is_hiding_new and identifier != OLD:
            continue

         nodes.append(node("text", value=spoken(left) + ", " + spoken(self.lengths[identifier]), identifier=identifier, element=("row", identifier)))

      if self.timers:
         left = self.timers[self.chosen]
         nodes.append(node("text", "%02d:%02d" % (left // 60, left % 60)))
         nodes += [node("button", "Cancel", identifier=clock.STOP, element=("cancel",)), node("menubutton", "Add", element=("add",))]

      if self.has_menu:
         nodes.append(node("menuitem", "Custom Timer...", parent=node("menu"), element=("custom",)))

      if self.has_sheet:
         sheet = node("sheet", element=("sheet",))
         top = node("group", parent=sheet)
         nodes += [sheet, node("heading", "New Timer", parent=top), node("button", "Cancel", parent=top, element=("close",)), node("button", "Start", parent=top, element=("start",))]

      if (self.has_sheet or not self.timers) and not self.has_no_wheels:
         picker = node("group", identifier=clock.PICKER)
         nodes += [picker] + [node("slider", parent=picker, element=("wheel", index)) for index in range(3)]
         nodes.append(node("button", "Start", identifier=clock.START, element=("start",)))

      return nodes

   def perform(self, element, action):
      kind = element[0]
      if action == "AXPress":
         self.pressed.append(kind)

      if kind == "wheel" and action != "AXPress":
         self.step(element[1], 1 if action == "AXIncrement" else -1)
      elif kind == "row" and self.can_choose:
         self.chosen = element[1]
      elif kind == "cancel" and self.lost_cancels:
         self.lost_cancels -= 1
      elif kind == "cancel":
         self.timers.pop(self.chosen)
         self.chosen = next(iter(self.timers), None)
      elif kind == "add":
         self.has_menu = True
      elif kind == "custom":
         self.has_menu, self.has_sheet, self.wheels = False, True, [0, 0, 0]
      elif kind == "close":
         self.has_sheet = False
      elif kind == "start":
         self.land()
         self.has_sheet = False
         self.add("AAAAAAAA-0000-0000-0000-%012d" % len(self.pressed), sum(count * span for count, span in zip(self.wheels, clock.SPANS)))

      return clock.native.OK

   def step(self, wheel, by):
      if self.deaf_steps or self.is_stuck:
         self.deaf_steps = max(0, self.deaf_steps - 1)
         return

      self.wheels[wheel] += by
      if self.late_steps:
         self.late_steps -= 1
         self.waiting = [2, wheel, by]

   def read(self, element, name):
      if self.waiting:
         self.waiting[0] -= 1
         if self.waiting[0] == 0:
            self.land()

      return str(self.wheels[element[1]]) + " min"

   def land(self):
      if self.waiting:
         self.wheels[self.waiting[1]] += self.waiting[2]
         self.waiting = []


class ClockTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.clock = FakeClock()
      quick = {"OPEN_SECONDS": 0.2, "SHOW_SECONDS": 0.2, "APPEAR_SECONDS": 0.2, "STEP_SECONDS": 0.03, "CHOOSE_SECONDS": 0, "REST_SECONDS": 0.01, "COUNT_SECONDS": 0.5, "GONE_SECONDS": 0.05, "PAUSE": 0.01}
      patches = [mock.patch.object(clock, name, value) for name, value in quick.items()]
      patches += [
         mock.patch.object(clock, "controls", self.clock.controls),
         mock.patch.object(clock.native, "perform", self.clock.perform),
         mock.patch.object(clock.native, "attribute", self.clock.read),
         mock.patch.object(clock.observe, "run"),
         mock.patch.object(screen, "require_access"),
      ]
      for patched in patches:
         patched.start()
         self.addCleanup(patched.stop)

   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def set(self, **inputs):
      return self.ask("run_recipe", recipe="set-timer", inputs=json.dumps({name: str(value) for name, value in inputs.items()}))

   def test_a_timer_is_set_counted_and_undone(self):
      done = self.set(minutes=9, seconds=5)
      self.assertEqual((done["status"], list(self.clock.lengths.values())), ("done", [545]), done)
      self.assertRegex(done["clock_shows"], r"^[89] minutes, ")
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(self.clock.timers, {})

   def test_undo_leaves_every_other_timer_running(self):
      self.clock.add(OLD, 420)
      done = self.set(minutes=9)
      self.assertEqual(done["status"], "done", done)
      self.clock.chosen = OLD
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(list(self.clock.timers), [OLD])

   def test_nothing_is_cancelled_while_clock_shows_another_timer(self):
      self.clock.add(OLD, 420)
      done = self.set(minutes=9)
      self.clock.chosen, self.clock.can_choose = OLD, False
      self.assertNotEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual((len(self.clock.timers), "cancel" in self.clock.pressed), (2, False))

   def test_a_cancel_that_clock_ignores_is_pressed_again(self):
      done = self.set(minutes=9)
      self.clock.lost_cancels = 1
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual((self.clock.timers, self.clock.pressed.count("cancel")), ({}, 2))

   def test_two_timers_that_look_the_same_are_both_left(self):
      done = self.set(minutes=9)
      self.clock.add(OLD, 540)
      self.clock.timers = dict.fromkeys(self.clock.timers, 500)
      self.assertNotEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual((len(self.clock.timers), "cancel" in self.clock.pressed), (2, False))

   def test_a_step_that_is_ignored_or_arrives_late_still_gives_the_right_length(self):
      for slip in ("deaf_steps", "late_steps"):
         with self.subTest(slip=slip):
            self.clock.timers, self.clock.lengths, self.clock.wheels = {}, {}, [0, 0, 0]
            setattr(self.clock, slip, 1)
            self.assertEqual(self.set(seconds=1)["status"], "done")
            self.assertEqual(list(self.clock.lengths.values()), [1])

   def test_a_timer_that_shows_up_late_is_never_called_not_started(self):
      self.clock.add(OLD, 420)
      self.clock.is_hiding_new = True
      with mock.patch.object(actions, "side", side_effect=self.side_after_showing):
         done = self.set(minutes=9)

      self.assertEqual(done["status"], "not_verified", done)
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "conflict")
      self.assertEqual((len(self.clock.timers), "cancel" in self.clock.pressed), (2, False))

   def side_after_showing(self, row):
      self.clock.is_hiding_new = False

      return clock.side(row["kind"], row["what"])

   def test_a_start_that_was_cut_off_is_not_settled_as_nothing(self):
      self.clock.add(OLD, 420)
      with mock.patch.object(clock, "fresh_timers", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
         clock.start_timer("9")

      self.assertEqual(len(self.clock.timers), 2)
      change = actions.load(actions.journal())[-1]["id"]
      self.assertEqual(self.ask("undo", change=change)["status"], "conflict")
      self.assertEqual(len(self.clock.timers), 2)

   def test_a_sheet_without_wheels_is_closed_again(self):
      self.clock.add(OLD, 420)
      self.clock.has_no_wheels = True
      self.assertNotEqual(self.set(minutes=9)["status"], "done")
      self.assertFalse(self.clock.has_sheet)

   def test_a_reading_that_fails_while_counting_keeps_the_undo(self):
      with mock.patch.object(clock, "is_counting", side_effect=lambda timer: self.count_with_a_failure(timer)):
         done = self.set(minutes=9)

      self.assertEqual((done["status"], "undo" in done), ("done", True), done)

   def count_with_a_failure(self, timer):
      readings = [clock.Refusal("timed_out", "slow"), None]

      def controls():
         problem = readings.pop(0) if readings else None
         if problem:
            raise problem

         return self.clock.controls()

      with mock.patch.object(clock, "controls", controls):
         return COUNTING(timer)

   def test_wheels_that_do_not_move_start_nothing_and_leave_no_sheet(self):
      self.clock.add(OLD, 420)
      self.clock.is_stuck = True
      self.assertNotEqual(self.set(minutes=9)["status"], "done")
      self.assertEqual((list(self.clock.timers), self.clock.has_sheet), ([OLD], False))

   def test_a_new_timer_the_person_has_open_is_not_touched(self):
      self.clock.add(OLD, 420)
      self.clock.has_sheet = True
      self.assertNotEqual(self.set(minutes=9)["status"], "done")
      self.assertEqual((self.clock.pressed, self.clock.has_sheet), ([], True))

   def test_a_timer_without_a_length_is_refused(self):
      self.assertEqual(self.set()["status"], "refused")
      self.assertEqual(self.clock.pressed, [])


if __name__ == "__main__":
   unittest.main()
