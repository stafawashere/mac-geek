"""Removing an app and resetting its settings, with made-up apps and one made-up settings domain."""
import contextlib
import datetime
import glob
import json
import os
import plistlib
import pwd
import secrets
import subprocess
import tempfile
import time
from unittest import mock

import helper
import actions
import apps
import appsettings
import preferences
import registry
import store
import tasks


class AppCase(helper.DataFolder):
   """One made-up app in a folder of its own, and a home folder with nothing in it."""

   bundle = "com.example.mac-geek-probe"

   def setUp(self):
      super().setUp()
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      root = os.path.realpath(holder.name)
      self.applications, self.trash, self.home = (os.path.join(root, name) for name in ("Applications", "trash", "home"))
      for folder in (self.applications, self.trash, os.path.join(self.home, "Library")):
         os.makedirs(folder)

      self.running = []
      places = {"MAC_GEEK_APPLICATIONS": self.applications, "MAC_GEEK_TRASH": self.trash, "HOME": self.home}
      for patched in (mock.patch.dict(os.environ, places), mock.patch.object(apps, "running", lambda: self.running)):
         patched.start()
         self.addCleanup(patched.stop)

      self.make_app(self.bundle)

   def make_app(self, bundle, *parts):
      contents = os.path.join(self.applications, "Thing.app", "Contents")
      os.makedirs(contents, exist_ok=True)
      for part in parts:
         os.makedirs(os.path.join(contents, part))

      with open(os.path.join(contents, "Info.plist"), "wb") as saved:
         plistlib.dump({"CFBundleIdentifier": bundle}, saved)

   def open_app(self, bundle, process=99999999):
      self.running = [apps.App(process, "Thing", bundle, False, False, True)]

   def library(self, *parts):
      path = os.path.join(self.home, "Library", *parts)
      os.makedirs(path)

      return path

   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def recipe(self, name, confirm=None):
      return self.ask("run_recipe", recipe=name, inputs=json.dumps({"app": "Thing"}), **({"confirm": confirm} if confirm else {}))


class RemovalTest(AppCase):
   def test_an_app_with_a_system_extension_is_left_to_its_own_uninstaller(self):
      self.make_app(self.bundle, "Library/SystemExtensions")
      asked = self.recipe("remove-app")

      self.assertEqual((asked["status"], os.listdir(self.applications)), ("off_limits", ["Thing.app"]))
      self.assertIn("own uninstaller", asked["reason"])

   def test_helpers_that_would_stay_are_named_in_the_preview(self):
      self.assertNotIn("helpers_stay", self.recipe("remove-app")["will"][0])
      for part in ("LaunchDaemons", "LaunchServices"):
         with self.subTest(part):
            self.make_app(self.bundle, "Library/" + part)
            self.assertIn("may stay behind", self.recipe("remove-app")["will"][0]["helpers_stay"])
            os.rmdir(os.path.join(self.applications, "Thing.app", "Contents", "Library", part))

   def test_a_running_helper_counts_as_the_app_being_open(self):
      self.open_app(self.bundle + ".helper")
      self.assertEqual(self.recipe("remove-app")["status"], "still_open")
      self.open_app(self.bundle + "-other")
      self.assertEqual(self.recipe("remove-app")["status"], "needs_yes")


KEY = "0A1B2C3D-0000-4000-8000-0123456789AB"


class LeftoverTest(AppCase):
   def listed(self):
      return self.recipe("remove-app")["will"][0]

   def windows(self, rows):
      folder = self.library("Daemon Containers", KEY, "Data", "Library", "Saved Application State")
      with open(os.path.join(folder, "ApplicationMapping.plist"), "wb") as saved:
         plistlib.dump(rows, saved)

      return folder

   def test_only_exact_names_are_listed(self):
      for place in ("Containers", "Logs", "HTTPStorages", "WebKit", "Application Scripts"):
         self.library(place, self.bundle)
         self.library(place, self.bundle + "-other")
         self.library(place, self.bundle + ".helper")

      left = self.listed()["stays_in_library"]
      self.assertEqual(left, ["~/Library/" + place + "/" + self.bundle for place in ("Containers", "Logs", "HTTPStorages", "WebKit", "Application Scripts")])

   def test_the_extensions_inside_the_app_are_covered(self):
      for name in (self.bundle + ".share", "com.example.someone-else"):
         folder = os.path.join(self.applications, "Thing.app", "Contents", "PlugIns", name + ".appex", "Contents")
         os.makedirs(folder)
         with open(os.path.join(folder, "Info.plist"), "wb") as saved:
            plistlib.dump({"CFBundleIdentifier": name}, saved)

         self.library("Containers", name)

      self.assertEqual(self.listed()["stays_in_library"], ["~/Library/Containers/" + self.bundle + ".share"])

   def test_settings_for_this_mac_are_listed_without_its_number(self):
      folder = self.library("Preferences", "ByHost")
      open(os.path.join(folder, self.bundle + "." + KEY + ".plist"), "w").close()
      left = self.listed()

      self.assertEqual(left["stays_in_library"], ["~/Library/Preferences/ByHost/" + self.bundle + ".<this Mac>.plist"])
      self.assertNotIn(KEY, json.dumps(left))

   def test_saved_windows_are_found_through_the_list_macos_keeps(self):
      other = KEY.replace("0A", "0B")
      folder = self.windows([{"protected": {"signingIdentifier": self.bundle}}, KEY, {"unprotected": {"bundleIdentifier": "com.example.other"}}, other])
      self.assertEqual(self.listed()["stays_in_library"], [])
      os.mkdir(os.path.join(folder, KEY + ".savedState"))
      left = self.listed()

      self.assertEqual(left["stays_in_library"], ["~/Library/Daemon Containers: saved windows of " + self.bundle])
      self.assertNotIn("not_checked", left)

   def test_saved_windows_of_an_unsigned_app_are_found(self):
      folder = self.windows([{"unprotected": {"bundleIdentifier": self.bundle}}, KEY])
      os.mkdir(os.path.join(folder, KEY + ".savedState"))

      self.assertEqual(len(self.listed()["stays_in_library"]), 1)

   def test_saved_windows_that_cannot_be_read_are_not_checked(self):
      self.assertEqual(self.listed()["not_checked"], ["saved windows"])
      folder = self.windows([{"changed": 1}, KEY])
      self.assertEqual(self.listed()["not_checked"], ["saved windows"])
      os.chmod(os.path.join(folder, "ApplicationMapping.plist"), 0)
      self.assertEqual(self.listed()["not_checked"], ["saved windows"])

   def test_a_place_that_cannot_be_read_is_not_checked(self):
      self.library("Saved Application State")
      self.assertNotIn("not_checked", self.listed())
      closed = self.library("Logs")
      os.chmod(closed, 0)
      self.addCleanup(os.chmod, closed, 0o700)

      self.assertEqual(self.listed()["not_checked"], ["~/Library/Logs"])


FOLDER = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, "Library", "Preferences")
ORIGINAL = {
   "plain": {"on": True, "one": 1, "size": 1.5, "name": "Caf\u00e9 \U0001F600", "day": datetime.datetime(2026, 1, 2, 3, 4, 5), "raw": b"\x00\xff", "inside": {"list": [1, False, "x"]}, "licenseKey": "abc"},
   "host": {"here": True},
}
NEWER = {"plain": {"one": True, "fresh": "after"}, "host": {}}


class Cut(BaseException):
   """The process ends here. Nothing after it runs."""


class SettingsCase(AppCase):
   """Every write goes to one made-up domain, which is removed however the test ends."""

   def setUp(self):
      self.bundle = "com.example.mac-geek-probe.t" + secrets.token_hex(6)
      super().setUp()
      self.addCleanup(self.remove_domain)
      self.put(ORIGINAL)

   def files(self):
      return glob.glob(os.path.join(FOLDER, self.bundle + "*")) + glob.glob(os.path.join(FOLDER, "ByHost", self.bundle + "*"))

   def remove_domain(self):
      for option in ((), ("-currentHost",)):
         subprocess.run(["/usr/bin/defaults", *option, "delete", self.bundle], capture_output=True, env={})

      give_up = time.monotonic() + 5
      while self.files() and time.monotonic() < give_up:
         for path in self.files():
            os.unlink(path)

         time.sleep(0.05)

      self.assertEqual(self.files(), [])

   def put(self, settings):
      path = os.path.join(self.trash, "given.plist")
      for part, value in settings.items():
         option = {"plain": (), "host": ("-currentHost",)}[part]
         subprocess.run(["/usr/bin/defaults", *option, "delete", self.bundle], capture_output=True, env={})
         if value:
            with open(path, "wb") as given:
               plistlib.dump(value, given, fmt=plistlib.FMT_BINARY)

            subprocess.run(["/usr/bin/defaults", *option, "import", self.bundle, path], check=True, env={})

   def now(self):
      return appsettings.read_now(self.bundle)

   def assert_settings(self, wanted):
      """Equal, with the types the same too."""
      found = self.now()
      self.assertEqual(found, wanted)
      self.assertEqual({part: appsettings.digest(value) for part, value in found.items()}, {part: appsettings.digest(value) for part, value in wanted.items()})

   def reset(self):
      asked = self.recipe("reset-app-settings")
      self.assertEqual(asked["status"], "needs_yes", asked)
      done = self.recipe("reset-app-settings", asked["confirm"])
      self.assertEqual(done["status"], "done", done)

      return done["change"]

   def undo(self, change):
      """Undo with a yes when one is asked for."""
      told = self.ask("undo", change=change)

      return self.ask("undo", change=change, confirm=told["confirm"]) if told["status"] == "needs_yes" else told

   def saved_copies(self):
      return glob.glob(os.path.join(self.data, "settings-*"))


EMPTY = {"plain": {}, "host": {}}


class ResetTest(SettingsCase):
   def test_a_reset_empties_the_settings_and_undo_brings_back_every_type(self):
      change = self.reset()
      self.assert_settings(EMPTY)
      self.assertEqual(self.ask("undo", change=change)["status"], "undone")
      self.assert_settings(ORIGINAL)

   def test_the_preview_says_what_to_expect_and_changes_nothing(self):
      asked = self.recipe("reset-app-settings")
      words = " ".join(asked["will"])

      for wanted in ("9 main settings", "sign in or for a licence", "1 of its settings", "Only the main settings"):
         self.assertIn(wanted, words)

      self.assertEqual(self.saved_copies(), [])
      self.assert_settings(ORIGINAL)

   def test_a_yes_does_not_cover_settings_that_changed_after_it(self):
      asked = self.recipe("reset-app-settings")
      self.put(NEWER)
      self.assertEqual(self.recipe("reset-app-settings", asked["confirm"])["status"], "refused")
      self.assert_settings(NEWER)

   def test_the_copies_are_private(self):
      self.reset()
      self.assertEqual([os.stat(path).st_mode & 0o777 for path in self.saved_copies()], [0o600, 0o600])

   def test_nothing_is_removed_when_the_copy_cannot_be_saved_or_read_back(self):
      full = mock.patch.object(store.Store, "put", side_effect=OSError(28, "No space left on device"))
      real = store.Store.put
      cut_short = mock.patch.object(store.Store, "put", lambda saved, name, raw: real(saved, name, plistlib.dumps({"one": 1}) if name.startswith("settings-") else raw))
      asked = self.recipe("reset-app-settings")
      with cut_short:
         self.assertEqual(self.recipe("reset-app-settings", asked["confirm"])["status"], "damaged")

      self.assert_settings(ORIGINAL)
      with full, mock.patch.object(store.Store, "save"):
         self.assertRaises(appsettings.Refusal, appsettings.capture, self.bundle, "plain")

      self.assertEqual(self.saved_copies(), [])

   def test_settings_that_change_while_they_are_copied_stop_the_reset(self):
      asked = self.recipe("reset-app-settings")
      real = store.Store.put

      def late(saved, name, raw):
         real(saved, name, raw)
         if name.startswith("settings-"):
            self.put(NEWER)

      with mock.patch.object(store.Store, "put", late):
         self.assertEqual(self.recipe("reset-app-settings", asked["confirm"])["status"], "conflict")

      self.assert_settings(NEWER)

   def test_an_open_app_is_left_alone_before_and_after(self):
      asked = self.recipe("reset-app-settings")
      self.open_app(self.bundle + ".helper")
      self.assertEqual(self.recipe("reset-app-settings", asked["confirm"])["status"], "still_open")
      self.assert_settings(ORIGINAL)
      self.running = []
      change = self.reset()
      self.open_app(self.bundle)
      self.assertEqual(self.ask("undo", change=change)["status"], "still_open")
      self.assert_settings(EMPTY)

   def test_an_app_that_opens_at_the_last_moment_keeps_its_settings(self):
      asked = self.recipe("reset-app-settings")
      real = appsettings.prepare

      def opened(what):
         real(what)
         self.open_app(self.bundle)

      with mock.patch.object(appsettings, "prepare", opened):
         self.assertEqual(self.recipe("reset-app-settings", asked["confirm"])["status"], "not_applied")

      self.assert_settings(ORIGINAL)

   def test_a_damaged_copy_is_never_put_back(self):
      change = self.reset()
      self.put(NEWER)
      for path in self.saved_copies():
         with open(path, "wb") as copy:
            plistlib.dump({"one": 2}, copy)

      self.assertEqual(self.ask("undo", change=change)["status"], "damaged")
      self.assert_settings(NEWER)


class RefusalTest(SettingsCase):
   def refused(self):
      self.assertEqual(self.saved_copies(), [])

      return self.recipe("reset-app-settings")["status"]

   def test_apple_claude_password_and_security_apps_are_refused(self):
      with mock.patch.object(appsettings, "defaults", side_effect=AssertionError("the settings were read")):
         for bundle in ("com.apple.thing", "com.Apple.thing", "com.anthropic.claudefordesktop", "com.1password.1password", "org.keepassxc.keepassxc", "in.sinew.Enpass-Desktop", "com.crowdstrike.falcon", "com.cisco.secureclient.gui", ".GlobalPreferences", "NSGlobalDomain", "-g", "com.example/../x"):
            with self.subTest(bundle):
               self.make_app(bundle)
               self.assertEqual(self.refused(), "off_limits")

      self.assertFalse(appsettings.is_guarded("com.example.presets"))

   def test_an_app_with_system_parts_is_refused(self):
      self.make_app(self.bundle, "Library/LaunchDaemons")
      self.assertEqual(self.refused(), "off_limits")

   def test_a_sandboxed_app_is_refused(self):
      self.library("Containers", self.bundle)
      self.assertEqual(self.refused(), "off_limits")

   def test_the_app_that_runs_claude_is_refused(self):
      self.open_app(self.bundle, os.getppid())
      self.assertEqual(self.refused(), "off_limits")

   def test_managed_settings_are_refused(self):
      with mock.patch.object(preferences.library, "CFPreferencesAppValueIsForced", return_value=1):
         self.assertEqual(self.refused(), "managed")

      with tempfile.TemporaryDirectory() as folder, mock.patch.object(appsettings, "MANAGED", folder):
         open(os.path.join(folder, self.bundle + ".plist"), "w").close()
         self.assertEqual(self.refused(), "managed")

   def test_an_app_without_settings_has_nothing_to_reset(self):
      self.put(EMPTY)
      self.assertEqual(self.refused(), "nothing_to_do")

   def test_settings_macos_does_not_hand_over_are_not_called_empty(self):
      with mock.patch.object(appsettings, "defaults", return_value=b""):
         self.assertEqual(self.refused(), "unavailable")
         with self.assertRaises(store.Refusal) as caught:
            appsettings.export(self.bundle, "plain")

      self.assertEqual(caught.exception.status, "unavailable")


class ChangedSinceTest(SettingsCase):
   def test_undo_counts_asks_and_keeps_the_newer_settings_within_reach(self):
      first = self.reset()
      self.put(NEWER)
      asked = self.ask("undo", change=first)
      self.assertEqual((asked["status"], asked["changed_since"]), ("needs_yes", 2))
      self.assert_settings(NEWER)

      done = self.ask("undo", change=first, confirm=asked["confirm"])
      self.assertEqual(done["status"], "undone", done)
      self.assert_settings(ORIGINAL)

      second = done["newer"].partition("change=")[2][:8]
      self.assertEqual(self.ask("undo", change=second)["status"], "undone")
      self.assert_settings(NEWER)
      self.assertEqual(self.undo(first)["status"], "undone")
      self.assert_settings(ORIGINAL)

   def test_a_yes_does_not_cover_what_the_app_wrote_after_it(self):
      change = self.reset()
      self.put(NEWER)
      asked = self.ask("undo", change=change)
      self.put({"plain": {"later": 1}})
      self.assertEqual(self.ask("undo", change=change, confirm=asked["confirm"])["status"], "refused")
      self.assert_settings({"plain": {"later": 1}, "host": {}})

   def test_undoing_the_day_ends_at_the_settings_from_before(self):
      change = self.reset()
      self.put(NEWER)
      self.undo(change)
      self.assertEqual(self.ask("undo", when="today")["status"], "nothing_to_do")
      self.assert_settings(ORIGINAL)

   def test_undoing_the_day_does_not_replace_newer_settings_without_a_yes_of_their_own(self):
      self.reset()
      self.put(NEWER)
      asked = self.ask("undo", when="today")
      done = self.ask("undo", when="today", confirm=asked["confirm"])
      self.assertEqual((done["status"], done["actions"][0]["status"]), ("partial", "needs_yes"))
      self.assert_settings(NEWER)

   def test_a_yes_is_still_refused_for_other_changes(self):
      self.assertEqual(self.ask("undo", change="0a0a0a0a", confirm="0a0a0a0a")["status"], "refused")


class CutOffTest(SettingsCase):
   """Ends the process before and after every save, delete and import in turn."""

   @contextlib.contextmanager
   def ending_at(self, moment):
      passed = []

      def ticking(real, counts=lambda *given: True):
         def step(*given):
            if not counts(*given):
               return real(*given)

            for is_after in (False, True):
               passed.append(1)
               if len(passed) >= moment:
                  raise Cut()

               if not is_after:
                  result = real(*given)

            return result

         return step

      changes = lambda *given: "delete" in given or "import" in given
      with mock.patch.object(appsettings, "defaults", ticking(appsettings.defaults, changes)), mock.patch.object(store.Store, "put", ticking(store.Store.put)):
         yield

   def everything_kept(self):
      """What could still be brought back: the settings now and every copy a row names."""
      found = [self.now()]
      for row in actions.load(actions.journal()):
         for name in ("before", "after"):
            if row["state"] != "not_applied" and row["what"][name]:
               found.append({part: appsettings.read_copy(kept) for part, kept in row["what"][name].items()})

      return found

   def sweep(self, start, act, precious):
      for moment in range(1, 60):
         self.put(ORIGINAL)
         actions.clear()
         appsettings.clear()
         change = start()
         with self.subTest(moment=moment):
            try:
               with self.ending_at(moment):
                  act(change)

               return moment
            except Cut:
               pass

            kept = self.everything_kept()
            for settings in precious:
               for part, value in settings.items():
                  self.assertIn(value, [one[part] for one in kept])

            rows = actions.load(actions.journal())
            if rows:
               told = self.undo(rows[0]["id"])
               self.assertIn(told["status"], ("undone", "already_back"), told)

            self.assert_settings(ORIGINAL)
            self.assertEqual([row for row in actions.load(actions.journal()) if row["state"] in actions.UNFINISHED], [])

      self.fail("it never came to an end")

   def test_a_reset_that_ends_anywhere_can_be_put_back(self):
      now = lambda change: actions.perform("settings", {"app": "Thing", "bundle": self.bundle, "before": None, "after": dict(appsettings.NOTHING)}, "Reset")
      self.assertGreater(self.sweep(lambda: None, now, [ORIGINAL]), 10)

   def test_an_undo_that_ends_anywhere_can_be_done_again(self):
      self.assertGreater(self.sweep(self.reset, lambda change: actions.undo(change), [ORIGINAL]), 6)

   def test_an_undo_over_newer_settings_loses_neither_side(self):
      def start():
         change = self.reset()
         self.put(NEWER)

         return change, self.ask("undo", change=change)["confirm"]

      self.assertGreater(self.sweep(start, lambda given: actions.undo(*given), [ORIGINAL, NEWER]), 14)

   def test_a_half_done_reset_is_not_called_done_and_goes_back_without_a_question(self):
      change = self.reset()
      self.put({"host": ORIGINAL["host"]})
      rows = actions.load(actions.journal())
      rows[0]["state"] = "pending"
      actions.journal().save(rows)
      with actions.journal().locked():
         settled = actions.settle(actions.journal(), rows)

      self.assertEqual(settled[0]["state"], "not_verified")
      self.assertEqual(self.ask("undo", change=change)["status"], "undone")
      self.assert_settings(ORIGINAL)


class CopiesTest(SettingsCase):
   def other_change(self):
      target = os.path.join(self.home, secrets.token_hex(4))
      actions.perform("folder", {"path": target, "mark": None}, "Make folder")

   def test_trimming_removes_only_copies_that_no_row_needs(self):
      change = self.reset()
      self.put(NEWER)
      self.undo(change)
      self.assertEqual(len(self.saved_copies()), 3)
      with mock.patch.object(actions, "ROW_LIMIT", 2):
         self.other_change()
         row = actions.load(actions.journal())[0]
         self.assertEqual(row["what"]["of"], change)
         self.assertEqual(len(self.saved_copies()), 3)
         self.assertEqual(self.ask("undo", change=row["id"])["status"], "undone")
         self.assert_settings(NEWER)
         self.other_change()
         self.other_change()

      self.assertEqual(self.saved_copies(), [])

   def test_a_copy_left_by_a_cut_goes_with_the_next_action(self):
      self.reset()
      for name in ("settings-0011223344556677.plist", "settings-0011223344556677.part"):
         actions.journal().put(name, b"left")

      self.assertEqual(len(self.saved_copies()), 4)
      self.other_change()
      self.assertEqual(len(self.saved_copies()), 2)

   def test_the_copies_of_a_reset_that_was_undone_go_with_the_next_action(self):
      change = self.reset()
      self.assertEqual(self.ask("undo", change=change)["status"], "undone")
      self.other_change()
      self.assertEqual(self.saved_copies(), [])
      self.assert_settings(ORIGINAL)

   def test_copies_stay_while_another_change_can_bring_the_undone_one_back(self):
      name = "settings-0011223344556677.plist"
      first = {"id": "a", "kind": "settings", "state": "undone", "what": {"before": {"plain": {"file": name}}, "after": None}}
      second = {"id": "b", "kind": "settings", "state": "applied", "what": {"before": None, "after": None, "of": "a"}}
      journal = actions.journal()
      journal.put(name, b"kept")
      actions.tidy_copies(journal, [first, second])
      self.assertEqual(journal.beside(actions.COPY), [name])

   def test_a_journal_that_was_moved_aside_does_not_cost_the_copies(self):
      self.reset()
      os.rename(os.path.join(self.data, "actions.json"), os.path.join(self.home, "aside.json"))
      self.other_change()
      self.other_change()
      self.assertEqual(len(glob.glob(os.path.join(self.data, "kept-settings-*"))), 2)

   def test_forget_removes_every_copy(self):
      self.reset()
      actions.journal().put("kept-settings-0011223344556677.plist", b"left")
      told = self.ask("forget", scope="all")
      self.assertEqual((told["status"], told["removed"]["settings_copies"]), ("ok", 3))
      self.assertEqual([name for name in os.listdir(self.data) if "settings" in name], [])

   def test_forget_removes_the_copies_when_the_journal_is_damaged(self):
      self.reset()
      actions.journal().put("actions.json", b"{")
      self.assertEqual(self.ask("forget", scope="all")["status"], "partial")
      self.assertEqual(self.saved_copies(), [])


class SearchTest(helper.DataFolder):
   def test_plain_words_find_the_reset_first(self):
      for words in ("reset app settings", "app is broken start fresh with its settings", "start fresh with the defaults", "put an app back to its original preferences"):
         with self.subTest(words):
            self.assertEqual(registry.respond("find_recipe", {"words": words})[0]["recipes"][0]["recipe"], "reset-app-settings")
