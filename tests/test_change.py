"""Real preference writes in a throwaway domain, with real processes killed part way through."""
import json
import os
import signal
import subprocess
import sys
import unittest
from unittest import mock

import helper
import change
import preferences
import store
import test_preferences

CHILD = """
import os, signal, sys, time
sys.path.insert(0, sys.argv[1])
import change, preferences, store
preferences.SETTINGS = {name: details._replace(domain=sys.argv[2]) for name, details in preferences.SETTINGS.items()}
"""

KILLED = CHILD + """
moment, function, arguments = sys.argv[3], sys.argv[4], sys.argv[5:]
write = preferences.write

def cut_short(*values):
   if moment == "after":
      write(*values)

   os.kill(os.getpid(), signal.SIGKILL)

preferences.write = cut_short
getattr(change, function)(*arguments)
"""

OVERLAPPING = CHILD + """
load = store.Store.load

def slow_load(self):
   rows = load(self)
   time.sleep(0.01)
   return rows

store.Store.load = slow_load
value, expect = "on", "unset"
for turn in range(4):
   result = change.apply(sys.argv[3], value, expect)
   if result["status"] != "applied":
      sys.exit(result["status"])

   value, expect = "off" if value == "on" else "on", value
"""


class ChangeTest(test_preferences.TrialDomain):
   def child(self, script, *arguments):
      core = os.path.join(helper.ROOT, "core")

      return subprocess.Popen([sys.executable, "-I", "-B", "-c", script, core, self.domain, *arguments])

   def kill_during(self, moment, function, *arguments):
      self.assertEqual(self.child(KILLED, moment, function, *arguments).wait(timeout=30), -signal.SIGKILL)

   def rows(self):
      return store.Store("changes.json", list).load()

   def states(self):
      return [row["state"] for row in self.rows() or []]

   def turn_on(self):
      done = change.apply("path-bar", "on", preferences.read("path-bar"))
      self.assertEqual(done["status"], "applied")

      return done["change"]

   def test_apply_then_undo_returns_to_the_exact_original(self):
      types = {"on": ("1", "Type is boolean"), "off": ("0", "Type is boolean"), "unset": (None, None)}
      cases = (("path-bar", "on", "off"), ("status-bar", "off", "on"), ("magnify", "unset", "on"), ("hide-dock", "unset", "off"))
      for setting, before, after in cases:
         with self.subTest(before=before, after=after):
            self.start_at(before, setting)
            done = change.apply(setting, after, before)
            self.assertEqual((done["status"], done["before"], done["after"]), ("applied", before, after))
            self.assertEqual(self.stored(setting), types[after])

            undone = change.undo(done["change"])
            self.assertEqual((undone["status"], undone["current"]), ("undone", before))
            self.assertEqual(self.stored(setting), types[before])

      self.assertEqual(self.states(), ["undone"] * 4)

   def test_row_is_saved_before_each_write(self):
      seen = []
      write = preferences.write

      def watched(setting, value):
         seen.append((self.states(), preferences.read(setting), value))

         return write(setting, value)

      with mock.patch.object(preferences, "write", watched):
         change.undo(self.turn_on())

      self.assertEqual(seen, [(["pending"], "unset", "on"), (["undoing"], "on", "unset")])

   def test_apply_killed_before_the_write(self):
      self.start_at("off")
      self.kill_during("before", "apply", "path-bar", "on", "off")
      self.assertEqual((self.states(), self.stored()[0]), (["pending"], "0"))

      told = change.apply("path-bar", "on", "off")
      self.assertEqual(told["status"], "recovered")
      row = self.rows()[0]
      self.assertEqual(told["changes"], [
         {"change": row["id"], "setting": "path-bar", "before": "off", "after": "on", "state": "not_applied", "current": "off"},
      ])
      self.assertEqual((self.states(), self.stored()[0]), (["not_applied"], "0"))

      self.turn_on()
      refused = change.undo(row["id"])
      self.assertEqual((refused["status"], self.stored()[0]), ("conflict", "1"))

   def test_apply_killed_after_the_write(self):
      self.kill_during("after", "apply", "path-bar", "on", "unset")
      self.assertEqual((self.states(), self.stored()[0]), (["pending"], "1"))

      interrupted = self.rows()[0]["id"]
      told = change.undo(interrupted)
      self.assertEqual((told["status"], told["changes"][0]["state"], told["changes"][0]["before"]), ("recovered", "applied", "unset"))
      self.assertEqual((self.states(), self.stored()[0]), (["applied"], "1"))

      self.assertEqual(change.undo(interrupted)["status"], "undone")
      self.assertEqual(self.stored(), (None, None))

   def test_undo_killed_before_the_write(self):
      applied = self.turn_on()
      self.kill_during("before", "undo", applied)
      self.assertEqual((self.states(), self.stored()[0]), (["undoing"], "1"))

      told = change.undo(applied)
      self.assertEqual((told["status"], told["changes"][0]["state"], told["changes"][0]["current"]), ("recovered", "applied", "on"))
      self.assertEqual(self.stored()[0], "1")
      self.assertEqual(change.undo(applied)["status"], "undone")
      self.assertEqual(self.stored(), (None, None))

   def test_undo_killed_after_the_write(self):
      applied = self.turn_on()
      self.kill_during("after", "undo", applied)
      self.assertEqual((self.states(), self.stored()), (["undoing"], (None, None)))

      told = change.apply("path-bar", "off", "unset")
      self.assertEqual((told["status"], told["changes"][0]["state"], told["changes"][0]["current"]), ("recovered", "undone", "unset"))
      self.assertEqual(self.stored(), (None, None))
      self.assertEqual(change.undo(applied)["status"], "undone")

   def test_value_moved_during_an_interruption_is_not_claimed(self):
      self.kill_during("after", "apply", "path-bar", "on", "unset")
      preferences.write("path-bar", "off")
      told = change.apply("path-bar", "on", "off")
      self.assertEqual((told["changes"][0]["state"], told["changes"][0]["current"]), ("not_verified", "off"))
      self.assertEqual(self.stored()[0], "0")

   def test_overlapping_applies_keep_every_row(self):
      children = [self.child(OVERLAPPING, setting) for setting in preferences.SETTINGS]
      self.assertEqual([child.wait(timeout=60) for child in children], [0] * 6)
      self.assertEqual(self.states(), ["applied"] * 24)

   def test_conflict_writes_nothing(self):
      self.start_at("off")
      self.assertEqual(change.apply("path-bar", "on", "unset"), {"status": "conflict", "setting": "path-bar", "current": "off"})
      self.assertEqual((self.stored()[0], self.rows()), ("0", None))

   def test_undo_leaves_a_later_choice_alone(self):
      applied = self.turn_on()
      preferences.write("path-bar", "off")
      result = change.undo(applied)
      self.assertEqual((result["status"], result["current"]), ("conflict", "off"))
      self.assertEqual((self.stored()[0], self.states()), ("0", ["applied"]))

   def test_second_undo_changes_nothing(self):
      applied = self.turn_on()
      change.undo(applied)
      preferences.write("path-bar", "on")
      self.assertEqual(change.undo(applied)["status"], "undone")
      self.assertEqual(self.stored()[0], "1")

   def test_managed_setting_is_never_written(self):
      applied = self.turn_on()
      forced = mock.patch.object(preferences.library, "CFPreferencesAppValueIsForced", return_value=1)
      with forced, mock.patch.object(preferences, "write") as write:
         self.assertEqual(change.apply("path-bar", "off", "on")["status"], "managed")
         self.assertEqual(change.undo(applied)["status"], "managed")
         shown = change.preview("path-bar", "off")

      write.assert_not_called()
      self.assertEqual((shown["status"], shown["change"], shown["undo"]), ("managed", None, None))
      self.assertEqual(self.states(), ["applied"])

   def test_unreadable_value_is_left_alone(self):
      applied = self.turn_on()
      test_preferences.defaults("write", self.domain, "ShowPathbar", "-string", "custom")
      self.assertEqual(change.apply("path-bar", "off", "on")["status"], "unavailable")
      self.assertEqual(change.undo(applied)["status"], "unavailable")
      self.assertEqual(self.stored(), ("custom", "Type is string"))

   def test_write_that_did_not_hold_is_not_verified(self):
      with mock.patch.object(preferences.library, "CFPreferencesSetValue"):
         result = change.apply("path-bar", "on", "unset")

      self.assertEqual((result["status"], result["current"]), ("not_verified", "unset"))
      self.assertEqual(self.states(), ["not_verified"])

   def test_write_macos_did_not_accept_is_not_verified_and_can_be_undone(self):
      with mock.patch.object(preferences.library, "CFPreferencesSynchronize", return_value=0):
         result = change.apply("path-bar", "on", "unset")

      self.assertEqual((result["status"], result["current"]), ("not_verified", "on"))
      self.assertEqual(change.undo(result["change"])["status"], "undone")
      self.assertEqual(self.stored(), (None, None))

   def test_result_that_could_not_be_saved_is_told_and_settled_later(self):
      for failure in (OSError("disk full"), store.Refusal("full", "no room")):
         with self.subTest(failure=failure):
            self.start_at("unset")
            save = store.Store.save
            calls = []

            def second_fails(saved, value):
               calls.append(value)
               if len(calls) == 2:
                  raise failure

               save(saved, value)

            with mock.patch.object(store.Store, "save", second_fails):
               told = change.apply("path-bar", "on", "unset")

            self.assertEqual((told["status"], told["current"], self.stored()[0]), ("not_verified", "on", "1"))
            self.assertIn("could not be saved", told["next"])

            settled = change.undo(told["change"])
            self.assertEqual((settled["status"], settled["changes"][0]["state"]), ("recovered", "applied"))
            self.assertIn("was not made", settled["next"])
            self.assertEqual(change.undo(told["change"])["status"], "undone")

   def test_already_set_adds_no_row(self):
      self.start_at("on")
      self.assertEqual(change.apply("path-bar", "on", "on")["status"], "already_set")
      self.assertIsNone(self.rows())

   def test_unknown_change(self):
      self.assertEqual(change.undo("00000000"), {"status": "unknown_change", "change": "00000000"})

   def test_preview_writes_nothing(self):
      with mock.patch.object(preferences.library, "CFPreferencesSetValue") as stored:
         shown = change.preview("path-bar", "on")

      stored.assert_not_called()
      self.assertFalse(os.path.exists(self.data))
      self.assertEqual(self.files(), [])
      self.assertEqual((shown["status"], shown["current"], shown["effective"], shown["already_set"]), ("ok", "unset", "off", False))
      self.assertEqual(shown["change"], "apply_setting setting=path-bar value=on expect=unset")
      self.assertEqual(shown["undo"], "undo change=<id from apply_setting> puts back unset")
      self.assertNotIn("unfinished", shown)

   def test_preview_of_a_saved_value_promises_no_later_change(self):
      for setting, route in (("magnify", "Activity Monitor"), ("path-bar", "Relaunch")):
         with self.subTest(setting=setting):
            self.start_at("on", setting)
            saved = change.preview(setting, "on")["takes_effect"]
            pending = change.preview(setting, "off")["takes_effect"]

            self.assertTrue(saved.startswith("Already saved, so there is nothing to apply."), saved)
            self.assertIn("cannot see", saved)
            self.assertIn(route, saved)
            self.assertNotIn("Already saved", pending)

   def test_preview_of_magnify_reads_the_stored_dock_sizes(self):
      test_preferences.defaults("write", self.domain, "tilesize", "-float", "36")
      test_preferences.defaults("write", self.domain, "largesize", "-int", "72")
      sizes = change.preview("magnify", "on")["dock_sizes"]

      self.assertEqual((sizes["icon_points"], sizes["magnified_points"]), (36, 72))
      self.assertNotIn("dock_sizes", change.preview("path-bar", "on"))

   def test_dock_size_that_is_not_stored_as_a_number_is_not_guessed(self):
      test_preferences.defaults("write", self.domain, "tilesize", "-string", "36")
      sizes = change.preview("magnify", "on")["dock_sizes"]

      self.assertEqual((sizes["icon_points"], sizes["magnified_points"]), ("unknown", "not set"))

   def test_preview_of_an_unreadable_value_offers_no_undo(self):
      test_preferences.defaults("write", self.domain, "ShowPathbar", "-int", "1")
      shown = change.preview("path-bar", "on")
      self.assertEqual((shown["status"], shown["current"], shown["change"], shown["undo"]), ("unavailable", "unknown", None, None))

   def test_preview_names_an_unfinished_change_and_leaves_it(self):
      self.kill_during("before", "apply", "path-bar", "on", "unset")
      shown = change.preview("status-bar", "on")
      self.assertIn("path-bar was cut short", shown["unfinished"])
      self.assertEqual(self.states(), ["pending"])

   def row(self, number, state="applied"):
      return {"id": "%08x" % number, "on": "2026-12-01", "setting": "path-bar", "before": "off", "after": "on", "state": state}

   def test_journal_keeps_200_rows_and_never_drops_an_unfinished_one(self):
      rows = [self.row(0, "pending")] + [self.row(number) for number in range(1, 203)]
      self.assertEqual([row["id"] for row in change.bounded(rows)], [rows[0]["id"]] + [row["id"] for row in rows[4:]])

      store.Store("changes.json", list).save(rows[1:201])
      newest = self.turn_on()
      self.assertEqual([row["id"] for row in self.rows()], [row["id"] for row in rows[2:201]] + [newest])

   def test_history_hides_unfinished_rows_and_clear_deletes_everything(self):
      self.assertEqual((change.history(), change.clear()), ([], 0))
      self.assertFalse(os.path.exists(self.data))

      rows = [self.row(1), self.row(2, "undoing"), self.row(3, "undone")]
      store.Store("changes.json", list).save(rows)
      self.assertEqual(change.history(), [rows[0], rows[2]])
      self.assertEqual(change.clear(), 3)
      self.assertIsNone(self.rows())

   def test_edited_journal_is_refused_and_left_alone(self):
      for damage in ({"before": "maybe"}, {"setting": "other"}, {"state": "odd"}, {"id": 1}, {"extra": "x"}):
         with self.subTest(damage=damage):
            rows = [{**self.row(1), **damage}]
            store.Store("changes.json", list).save(rows)
            for call in (lambda: change.undo("00000001"), lambda: change.apply("path-bar", "on", "unset"), change.clear):
               with self.assertRaises(store.Refusal) as caught:
                  call()

               self.assertEqual(caught.exception.status, "damaged")

            self.assertEqual(self.rows(), rows)

      self.assertEqual(self.stored(), (None, None))

   def test_results_stay_small(self):
      self.kill_during("before", "apply", "minimize-app", "on", "unset")
      results = [change.preview("minimize-app", "on"), change.apply("minimize-app", "on", "unset")]
      results += [change.apply("minimize-app", "on", "unset"), change.preview("minimize-app", "off")]
      for result in results:
         self.assertLess(len(json.dumps(result)), 2000)


if __name__ == "__main__":
   unittest.main()
