"""Sharing, sign-in, updates and profiles, each from made-up output."""
import datetime
import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from unittest import mock

import helper
import diagnose
import observe
import registry
from diagnosis import security

PREFIX = "2026-01-02 03:04:05.678 sysadminctl[12:34] "
NOT_LOADED = "Bad request.\nCould not find service \"x\" in domain for system\n"


class Case(unittest.TestCase):
   def patch(self, target, *arguments, **options):
      patcher = mock.patch(target, *arguments, **options)
      self.addCleanup(patcher.stop)

      return patcher.start()

   def commands(self, answer):
      def fake(command, **options):
         output, errors, code = answer(command)

         return subprocess.CompletedProcess(command, code, output, errors)

      self.patch("subprocess.run", side_effect=fake)

   def plist(self, target, content):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      path = os.path.join(holder.name, "settings.plist")
      with open(path, "wb") as saved:
         plistlib.dump(content, saved)

      self.patch(target, path)

   def findings(self, rules, facts):
      missing = [name for name, value in facts.items() if value is None]

      return {rule.name: sentence for rule, sentence in diagnose.judge(rules, facts, missing)}


class Sharing(Case):
   def mac(self, services=(), codes=None, agent=False, printers="0"):
      codes = codes or {}

      def answer(command):
         tool = os.path.basename(command[0])
         if tool == "launchctl":
            label = command[2]
            name = label.split("/")[1]
            if name in codes:
               return "", "it broke\n", codes[name]

            return (label + " = {\n}\n", "", 0) if name in services else ("", NOT_LOADED, 113)

         if tool == "pgrep":
            return ("123\n", "", 0) if agent else ("", "", 1)

         return "_remote_admin=0\n_share_printers=%s\n" % printers, "", 0

      self.commands(answer)

   def test_the_services_that_are_loaded_are_named(self):
      self.mac(services=("com.apple.screensharing", "com.apple.smbd"), agent=True, printers="1")
      found = security.sharing()
      self.assertEqual(found, {"sharing_on": ["Screen Sharing", "File Sharing", "Remote Management", "Printer Sharing"], "sharing_not_read": []})

      drawn = self.findings(security.RULES, found)
      self.assertEqual(set(drawn), {"sharing"})
      self.assertIn("General, Sharing: Screen Sharing, File Sharing, Remote Management, Printer Sharing. Did you mean", drawn["sharing"])

   def test_nothing_on_is_an_empty_list(self):
      self.mac()
      self.assertEqual(security.sharing(), {"sharing_on": [], "sharing_not_read": []})

   def test_a_failed_reading_is_not_off(self):
      self.mac(codes={"com.openssh.sshd": 1})
      result = observe.collect(((("sharing_on", "sharing_not_read"), security.sharing),))
      self.assertEqual(result["missing"], ["sharing_on"])
      self.assertEqual(result["facts"]["sharing_not_read"], ["Remote Login"])
      self.assertIn("not counted as off: Remote Login.", self.findings(security.RULES, result["facts"])["sharing-not-read"])

   def test_one_unread_service_does_not_hide_the_ones_that_are_on(self):
      self.mac(services=("com.apple.screensharing",), codes={"com.apple.smbd": 1})
      self.assertEqual(security.sharing(), {"sharing_on": ["Screen Sharing"], "sharing_not_read": ["File Sharing"]})

   def test_a_web_server_is_not_sent_to_a_switch_that_does_not_exist(self):
      drawn = self.findings(security.RULES, {"sharing_on": ["Web server"]})
      self.assertEqual(set(drawn), {"web-server"})
      self.assertIn("no switch", drawn["web-server"])

   def test_guests_matter_only_with_file_sharing_on(self):
      self.assertIn("guest-files", self.findings(security.RULES, {"guest_file_access": "on", "sharing_on": ["File Sharing"]}))
      self.assertNotIn("guest-files", self.findings(security.RULES, {"guest_file_access": "on", "sharing_on": []}))


class SignIn(Case):
   def says(self, sentence):
      self.commands(lambda command: ("", PREFIX + sentence + "\n", 0))

   def test_known_sentences_are_read(self):
      expected = (
         (security.screen_lock, "screenLock delay is immediate", 0),
         (security.screen_lock, "screenLock delay is 300 seconds", 300),
         (security.screen_lock, "screenLock is off", "off"),
         (security.guest_account, "Guest account enabled.", "on"),
         (security.guest_account, "Guest account disabled.", "off"),
         (security.guest_files, "SMB guest access enabled.", "on"),
         (security.guest_files, "SMB guest access disabled.", "off"),
         (security.automatic_login, "Automatic login is OFF.", "off"),
         (security.automatic_login, "Automatic login is disabled by your system administrator.", "off"),
      )
      for reader, sentence, value in expected:
         with self.subTest(sentence):
            self.says(sentence)
            self.assertEqual(list(reader().values()), [value])

   def test_disabled_because_of_filevault_is_off(self):
      self.says("Automatic login is disabled because FileVault is enabled.")
      self.assertEqual(security.automatic_login(), {"automatic_login": "off"})

   def test_the_account_that_signs_in_is_never_returned(self):
      self.says("Automatic login user: somebody")
      found = security.automatic_login()
      self.assertEqual(found, {"automatic_login": "on"})
      self.assertIn("signs in by itself", self.findings(security.RULES, found)["automatic-login"])

   def test_other_wording_is_unread(self):
      readers = (security.screen_lock, security.guest_account, security.guest_files, security.automatic_login)
      for sentence in ("Unknown state for screenLock (7)", "Guest account is not disabled.", "Automatic login is enabled maybe.", ""):
         self.says(sentence)
         for reader in readers:
            with self.subTest(sentence=sentence, reader=reader.__name__):
               self.assertRaises(observe.Unread, reader)

   def test_only_a_long_delay_or_none_is_named(self):
      for delay, names in ((0, set()), (900, set()), (3600, {"late-screen-lock"}), ("off", {"no-screen-lock"})):
         with self.subTest(delay=delay):
            self.assertEqual(set(self.findings(security.RULES, {"screen_lock_delay_seconds": delay})), names)

   def test_display_sleep_is_read_in_minutes(self):
      self.commands(lambda command: (" disksleep  10\n displaysleep         15 (display sleep prevented by x)\n", "", 0))
      self.assertEqual(security.display_sleep(), {"display_sleep_minutes": 15})
      self.commands(lambda command: (" displaysleep         0\n", "", 0))
      self.assertEqual(security.display_sleep(), {"display_sleep_minutes": "never"})


class Updates(Case):
   def checked(self, days_ago):
      moment = datetime.datetime.now() - datetime.timedelta(days=days_ago)
      self.plist("diagnosis.security.UPDATES", {"LastFullSuccessfulDate": moment, "CriticalUpdateInstall": False})

      return security.last_update_check()

   def test_an_old_check_makes_nothing_waiting_unsure(self):
      for days, is_drawn in ((0, False), (14, False), (40, True)):
         with self.subTest(days=days):
            self.assertEqual("stale-check" in self.findings(security.RULES, self.checked(days)), is_drawn)

      self.assertIn("40 days ago", self.findings(security.RULES, self.checked(40))["stale-check"])

   def test_no_recorded_check_is_not_fresh(self):
      self.plist("diagnosis.security.UPDATES", {})
      found = security.last_update_check()
      self.assertEqual(found, {"last_update_check": "none recorded"})
      self.assertIn("no record", self.findings(security.RULES, found)["stale-check"])

   def test_the_update_switches_are_read(self):
      self.checked(0)
      self.plist("diagnosis.security.STORE_UPDATES", {"AutoUpdate": False})
      self.commands(lambda command: ("Automatic checking for updates is turned off\n", "", 0))
      found = {**security.updates(), **security.app_updates(), **security.update_checks()}
      self.assertEqual((found["installs_critical_updates"], found["installs_security_files"]), ("off", "not set"))
      self.assertEqual((found["installs_app_updates"], found["checks_for_updates"]), ("off", "off"))
      self.assertEqual(set(self.findings(security.RULES, found)), {"no-critical-updates", "no-app-updates", "no-update-checks"})

   def test_the_software_answer_carries_the_same_caveat(self):
      self.checked(40)
      self.commands(lambda command: ("No new software available.\n", "", 0))
      result = diagnose.examine("software", "check", only=("updates_known", "last_update_check"))
      self.assertEqual([rule.name for rule, _ in result["drawn"]], ["stale-check"])


class Profiles(Case):
   def installed(self, *profiles):
      listing = {"SPConfigurationProfileDataType": [{"_name": "User", "_items": list(profiles)}]}
      self.commands(lambda command: (json.dumps(listing), "", 0))

      return security.profiles()

   def profile(self, source, *kinds):
      payloads = [{"_name": kind, "spconfigprofile_payload_data": "secret.example.com"} for kind in kinds]

      return {"_name": "Secret Company Profile", "spconfigprofile_install_source": source, "_items": payloads}

   def test_screen_time_is_told_apart_from_an_added_profile(self):
      found = self.installed(
         self.profile("ManagedSettings", "com.apple.familycontrols.contentfilter"),
         self.profile("Manual", "com.apple.vpn.managed", "com.example.unknown"),
      )
      self.assertEqual(found["configuration_profiles"], 2)
      self.assertEqual(found["profile_contents"], [
         {"from": "made by Screen Time or a parental control app", "covers": ["web content limits"]},
         {"from": "installed by hand or by an organisation", "covers": ["VPN", "com.example.unknown"]},
      ])

      sentence = self.findings(security.RULES, found)["added-profile"]
      self.assertIn("1 profile(s)", sentence)
      self.assertIn("VPN, com.example.unknown", sentence)
      self.assertFalse([word for word in ("Secret", "secret.example.com") if word in json.dumps(found) + sentence])

   def test_screen_time_alone_is_not_a_finding(self):
      found = self.installed(self.profile("ManagedSettings", "com.apple.familycontrols.contentfilter"))
      self.assertEqual(self.findings(security.RULES, found), {})


class Size(Case):
   def test_every_finding_at_once_still_fits(self):
      names = [name for name, _ in security.SERVICES] + ["Remote Management", "Printer Sharing"]
      facts = {
         "filevault": "off", "system_integrity": "off", "gatekeeper": "off", "firewall": "off", "screen_lock_delay_seconds": "off",
         "automatic_login": "on", "checks_for_updates": "off", "installs_security_files": "off", "installs_critical_updates": "off",
         "installs_app_updates": "off", "last_update_check": "none recorded", "sharing_on": names, "sharing_not_read": names,
         "guest_account": "on", "guest_file_access": "on", "rejected_apps": ["a" * 40] * 20,
         "profile_contents": [{"from": security.ADDED, "covers": ["c" * 60] * 6}] * 10,
      }
      self.patch("diagnose.readers", return_value=[((name,), lambda name=name: {name: facts[name]}) for name in facts])
      result = diagnose.diagnose("security", "trace")
      self.assertLessEqual(len(registry.encode(result).encode()), diagnose.MOST_BYTES)


if __name__ == "__main__":
   unittest.main()
