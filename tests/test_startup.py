"""Background items of this account, switched off and on. launchctl and the agents folder are stood in for."""
import json
import os
import plistlib
import tempfile
from unittest import mock

import helper
import registry

NAMES = ("com.thing.updater", "com.thing.helper", "org.other.sync")


class StartupItemTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      for name in (*NAMES, "com.apple.kept"):
         with open(os.path.join(holder.name, name + ".plist"), "wb") as saved:
            plistlib.dump({"Label": name, "Disabled": name == "org.other.sync"}, saved)

      self.off, self.ignores, self.calls = {}, False, []
      for target, value in (("readings.startup.PERSON_FOLDER", holder.name), ("observe.run", self.launchctl)):
         patcher = mock.patch(target, value)
         patcher.start()
         self.addCleanup(patcher.stop)

   def launchctl(self, tool, verb, target, **options):
      self.assertEqual(tool, "/bin/launchctl")
      if verb == "print-disabled":
         rows = ['\t\t"%s" => %s' % (name, "disabled" if is_off else "enabled") for name, is_off in self.off.items()]

         return "\n".join(["\tdisabled services = {", *rows, "\t}"])

      self.calls.append((verb, target))
      if not self.ignores:
         self.off[target.rpartition("/")[2]] = verb == "disable"

      return ""

   def switch(self, name, value, confirm=None):
      return registry.respond("run_recipe", {"recipe": "startup-item", "inputs": json.dumps({"name": name, "value": value}), **({"confirm": confirm} if confirm else {})})[0]

   def test_one_item_is_shown_then_switched_off_and_undo_brings_it_back(self):
      shown = self.switch("updater", "off")
      self.assertEqual((shown["status"], self.calls), ("needs_yes", []))
      self.assertIn("com.thing.updater", registry.encode(shown))

      done = self.switch("updater", "off", shown["confirm"])
      self.assertEqual((done["status"], self.off), ("done", {"com.thing.updater": True}))
      self.assertEqual(self.calls, [("disable", "gui/%d/com.thing.updater" % os.getuid())])

      back = registry.respond("undo", {"change": done["undo"].partition("=")[2]})[0]
      self.assertEqual((back["status"], self.off), ("undone", {"com.thing.updater": False}))

   def test_a_switch_macos_ignores_is_not_called_done(self):
      self.ignores = True
      result = self.switch("updater", "off", self.switch("updater", "off")["confirm"])

      self.assertNotIn(result["status"], ("done", "ok"))

   def test_items_that_are_unclear_missing_or_from_apple_are_refused(self):
      for name, status in (("thing", "ambiguous"), ("nothing", "not_found"), ("com.apple.kept", "off_limits")):
         with self.subTest(name):
            self.assertEqual(self.switch(name, "off")["status"], status)

      self.assertEqual(self.calls, [])

   def test_an_item_its_own_file_switches_off_counts_as_off(self):
      self.assertEqual(self.switch("sync", "off")["status"], "already_there")
      self.assertEqual(self.switch("sync", "on")["status"], "needs_yes")
