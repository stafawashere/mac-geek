"""Every write here goes to a throwaway preference domain that is removed again."""
import ctypes
import glob
import os
import secrets
import subprocess
import time
import unittest
from unittest import mock

import helper
import preferences
import registry

FOLDER = os.path.expanduser("~/Library/Preferences")


def defaults(*arguments):
   done = subprocess.run(["/usr/bin/defaults", *arguments], capture_output=True, text=True, timeout=20)

   return done.stdout.strip() if done.returncode == 0 else None


class TrialDomain(helper.DataFolder):
   """Points all six settings at one new preference domain."""

   def setUp(self):
      super().setUp()
      self.domain = "local.mac-geek.test." + secrets.token_hex(8)
      self.addCleanup(self.remove_domain)

      table = {name: details._replace(domain=self.domain) for name, details in preferences.SETTINGS.items()}
      replaced = mock.patch.object(preferences, "SETTINGS", table)
      replaced.start()
      self.addCleanup(replaced.stop)

   def files(self):
      return glob.glob(os.path.join(FOLDER, self.domain + "*")) + glob.glob(os.path.join(FOLDER, "ByHost", self.domain + "*"))

   def remove_domain(self):
      defaults("delete", self.domain)
      defaults("-currentHost", "delete", self.domain)
      give_up = time.monotonic() + 5
      while self.files() and time.monotonic() < give_up:
         for path in self.files():
            os.unlink(path)

         time.sleep(0.05)

      self.assertEqual(self.files(), [])

   def start_at(self, value, setting="path-bar"):
      if value != "unset":
         flag = {"on": "true", "off": "false"}[value]
         defaults("write", self.domain, preferences.SETTINGS[setting].key, "-bool", flag)

      self.assertEqual(preferences.read(setting), value)

   def stored(self, setting="path-bar"):
      """The value and type according to the defaults command."""
      key = preferences.SETTINGS[setting].key

      return defaults("read", self.domain, key), defaults("read-type", self.domain, key)


class PreferencesTest(TrialDomain):
   def test_each_value_is_stored_with_the_right_type(self):
      expected = {"on": ("1", "Type is boolean"), "off": ("0", "Type is boolean"), "unset": (None, None)}
      for setting in preferences.SETTINGS:
         for value in ("on", "off", "unset"):
            with self.subTest(setting=setting, value=value):
               self.assertTrue(preferences.write(setting, value))
               self.assertEqual(preferences.read(setting), value)
               self.assertEqual(self.stored(setting), expected[value])

   def test_only_true_and_false_are_understood(self):
      for kind, value in (("-int", "1"), ("-string", "true"), ("-float", "1.0"), ("-array", "true")):
         with self.subTest(kind=kind):
            defaults("write", self.domain, "ShowPathbar", kind, value)
            self.assertEqual(preferences.read("path-bar"), "unknown")
            self.assertIsNone(preferences.effective("path-bar"))

   def test_value_for_this_host_only_is_unknown(self):
      self.start_at("off")
      defaults("-currentHost", "write", self.domain, "ShowPathbar", "-bool", "true")
      self.assertEqual(preferences.read("path-bar"), "unknown")

   def test_managed_value_is_named(self):
      self.start_at("on")
      with mock.patch.object(preferences.library, "CFPreferencesAppValueIsForced", return_value=1):
         self.assertEqual(preferences.read("path-bar"), "managed")

   def test_unset_falls_back_to_the_macos_default(self):
      self.assertEqual(preferences.effective("path-bar"), "off")
      self.assertEqual(preferences.effective("recent-apps"), "on")
      self.start_at("off", "recent-apps")
      self.assertEqual(preferences.effective("recent-apps"), "off")

   def test_missing_name_from_macos_is_unknown_and_never_written(self):
      with mock.patch.object(preferences.library, "CFStringCreateWithCString", return_value=None):
         self.assertEqual(preferences.read("path-bar"), "unknown")
         self.assertIsNone(preferences.effective("path-bar"))
         self.assertFalse(preferences.write("path-bar", "on"))

      self.assertEqual(preferences.read("path-bar"), "unset")

   def test_failed_refresh_is_unknown(self):
      self.start_at("on")
      with mock.patch.object(preferences.library, "CFPreferencesAppSynchronize", return_value=0):
         self.assertEqual(preferences.read("path-bar"), "unknown")

   def test_everything_created_or_copied_is_released_once(self):
      self.start_at("on")
      owned = []
      released = []
      release = preferences.library.CFRelease

      def recording(name):
         function = getattr(preferences.library, name)

         def call(*arguments):
            reference = function(*arguments)
            if reference:
               owned.append(reference)

            return reference

         return mock.patch.object(preferences.library, name, call)

      def releasing(reference):
         released.append(reference)
         release(reference)

      makers = ("CFStringCreateWithCString", "CFPreferencesCopyValue", "CFPreferencesCopyAppValue")
      with recording(makers[0]), recording(makers[1]), recording(makers[2]):
         with mock.patch.object(preferences.library, "CFRelease", releasing):
            preferences.read("path-bar")
            preferences.effective("path-bar")
            preferences.write("path-bar", "off")

      self.assertEqual(len(owned), 8)
      self.assertEqual(sorted(released), sorted(owned))


class TableTest(unittest.TestCase):
   def test_table_is_the_fixed_list(self):
      pairs = {name: (details.domain, details.key) for name, details in preferences.SETTINGS.items()}
      self.assertEqual(tuple(pairs), registry.SETTINGS)
      self.assertEqual(pairs, {
         "path-bar": ("com.apple.finder", "ShowPathbar"),
         "status-bar": ("com.apple.finder", "ShowStatusBar"),
         "recent-apps": ("com.apple.dock", "show-recents"),
         "hide-dock": ("com.apple.dock", "autohide"),
         "magnify": ("com.apple.dock", "magnification"),
         "minimize-app": ("com.apple.dock", "minimize-to-application"),
      })

   def test_every_function_has_a_declared_signature(self):
      for name, (result, arguments) in preferences.SIGNATURES.items():
         function = getattr(preferences.library, name)
         self.assertEqual((function.restype, function.argtypes), (result, arguments))
         self.assertNotIn(ctypes.c_int, [result, *arguments])


class LayoutTest(TrialDomain):
   def test_unknown_is_missing_while_unset_and_managed_are_answers(self):
      import observe

      self.start_at("on", "magnify")
      defaults("write", self.domain, "autohide", "-string", "yes")
      reading = observe.observe("layout")
      self.assertEqual((reading["status"], reading["missing"]), ("partial", ["hide-dock"]))
      self.assertEqual((reading["facts"]["magnify"], reading["facts"]["path-bar"]), ("on", "unset"))

      with mock.patch.object(preferences.library, "CFPreferencesAppValueIsForced", return_value=1):
         reading = observe.observe("layout")

      self.assertEqual((reading["status"], set(reading["facts"].values())), ("ok", {"managed"}))


if __name__ == "__main__":
   unittest.main()
