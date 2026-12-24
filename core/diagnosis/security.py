"""The protections built into macOS, and whether they are on."""
import concurrent.futures
import datetime
import functools
import glob
import json
import os
import plistlib
import re

from diagnosis.rules import Rule, say
from observe import Unread, label, run

UPDATES = "/Library/Preferences/com.apple.SoftwareUpdate.plist"
STORE_UPDATES = "/Library/Preferences/com.apple.commerce.plist"
UPDATE_KEYS = {
   "downloads_updates": "AutomaticDownload", "installs_macos_updates": "AutomaticallyInstallMacOSUpdates",
   "installs_security_files": "ConfigDataInstall", "installs_critical_updates": "CriticalUpdateInstall",
}
FIREWALL = "/usr/libexec/ApplicationFirewall/socketfilterfw"
# macOS looks about once a day and Apple ships fixes more often than monthly, while a holiday rarely passes two weeks.
STALE_DAYS = 14
LATE_LOCK_SECONDS = 900
NO_CHECK = "none recorded"
SERVICES = (
   ("Screen Sharing", "com.apple.screensharing"), ("Remote Login", "com.openssh.sshd"), ("File Sharing", "com.apple.smbd"),
   ("Remote Application Scripting", "com.apple.AEServer"), ("Web server", "org.apache.httpd"),
)
SCREEN_LOCK = {r"screenLock is off": "off", r"screenLock delay is immediate": 0, r"screenLock delay is (\d+) seconds": None}
GUEST_ACCOUNT = {r"Guest account enabled\.": "on", r"Guest account disabled\.": "off"}
GUEST_FILES = {r"SMB guest access enabled\.": "on", r"SMB guest access disabled\.": "off"}
AUTOMATIC_LOGIN = {
   r"Automatic login user: .+": "on", r"Automatic login is OFF\.": "off",
   r"Automatic login is disabled because FileVault is enabled\.": "off",
   r"Automatic login is disabled by your system administrator\.": "off",
}
SCREEN_TIME = "made by Screen Time or a parental control app"
ADDED = "installed by hand or by an organisation"
TITLES_SHOWN = 6
PAYLOADS = {
   "com.apple.familycontrols.contentfilter": "web content limits", "com.apple.familycontrols.timelimits.v2": "app time limits",
   "com.apple.applicationaccess": "limits on features", "com.apple.vpn.managed": "VPN",
   "com.apple.dnsSettings.managed": "DNS (which server looks up web addresses)",
   "com.apple.webcontent-filter": "web filter", "com.apple.wifi.managed": "Wi-Fi networks",
   "com.apple.security.root": "trusted root certificate", "com.apple.security.pem": "certificate",
   "com.apple.security.pkcs1": "certificate", "com.apple.security.pkcs12": "certificate with its private key",
   "com.apple.mobiledevice.passwordpolicy": "password rules", "com.apple.loginwindow": "login window",
   "com.apple.servicemanagement": "login and background items", "com.apple.system-extension-policy": "system extensions",
   "com.apple.TCC.configuration-profile-policy": "app privacy permissions", "com.apple.screensaver": "screen saver",
   "com.apple.security.firewall": "firewall", "com.apple.systempolicy.control": "which apps may open",
   "com.apple.SoftwareUpdate": "software updates", "com.apple.ManagedClient.preferences": "app settings",
   "com.apple.mail.managed": "mail account",
}


def state(words, *command):
   """Turn one known sentence into on or off. Any other wording is unread, not off."""
   output = run(*command)
   found = next((value for phrase, value in words.items() if phrase in output), None)
   if found is None:
      raise Unread("unavailable")

   return found


def filevault():
   return {"filevault": state({"FileVault is On": "on", "FileVault is Off": "off"}, "/usr/bin/fdesetup", "status")}


def integrity():
   return {"system_integrity": state({"status: enabled": "on", "status: disabled": "off", "Custom Configuration": "custom"}, "/usr/bin/csrutil", "status")}


def gatekeeper():
   return {"gatekeeper": state({"assessments enabled": "on", "assessments disabled": "off"}, "/usr/sbin/spctl", "--status")}


def firewall():
   return {"firewall": state({"State = 0": "off", "State = 1": "on", "State = 2": "on, blocks all"}, FIREWALL, "--getglobalstate")}


def malware_files():
   found = re.search(r"Version: (\S+) Installed: (\d{4}-\d\d-\d\d)", run("/usr/bin/xprotect", "version"))

   return {"xprotect_version": found.group(1), "xprotect_date": found.group(2)}


def stored(path):
   with open(path, "rb") as source:
      return plistlib.load(source)


def switch(settings, key):
   """A switch the person never touched has no stored value, and is called not set."""
   return "not set" if key not in settings else "on" if settings[key] else "off"


def updates():
   settings = stored(UPDATES)

   return {name: switch(settings, key) for name, key in UPDATE_KEYS.items()}


def app_updates():
   return {"installs_app_updates": switch(stored(STORE_UPDATES), "AutoUpdate")}


def update_checks():
   words = {"Automatic checking for updates is turned on": "on", "Automatic checking for updates is turned off": "off"}

   return {"checks_for_updates": state(words, "/usr/sbin/softwareupdate", "--schedule")}


def last_update_check():
   found = stored(UPDATES).get("LastFullSuccessfulDate")

   return {"last_update_check": NO_CHECK if found is None else found.date().isoformat()}


def loaded(service):
   output, errors = run("/bin/launchctl", "print", "system/" + service, with_errors=True, accept=(0, 113))
   if output.startswith("system/" + service):
      return True

   if "Could not find service" in errors:
      return False

   raise Unread("unavailable")


def remote_management():
   output, errors = run("/usr/bin/pgrep", "-x", "ARDAgent", with_errors=True, accept=(0, 1))
   if errors.strip():
      raise Unread("unavailable")

   return bool(output.strip())


def printer_sharing():
   found = re.search(r"^_share_printers=([01])$", run("/usr/sbin/cupsctl"), re.MULTILINE)
   if not found:
      raise Unread("unavailable")

   return found.group(1) == "1"


def sharing():
   """A service that cannot be read is named apart, so it is never counted as off."""
   checks = [(name, functools.partial(loaded, service)) for name, service in SERVICES]
   checks += [("Remote Management", remote_management), ("Printer Sharing", printer_sharing)]
   switched_on = []
   not_read = []
   failure = None

   for name, check in checks:
      try:
         if check():
            switched_on.append(name)
      except Unread as error:
         not_read.append(name)
         failure = error

   nothing_to_show = bool(not_read) and not switched_on

   return {"sharing_on": failure if nothing_to_show else switched_on, "sharing_not_read": not_read}


def answered(option, wordings):
   """sysadminctl writes to standard error, behind a time stamp. Only a whole known sentence counts."""
   _, errors = run("/usr/sbin/sysadminctl", option, "status", with_errors=True)

   for line in errors.splitlines():
      sentence = re.sub(r"^.*?sysadminctl\[[^\]]*\]", "", line).strip()
      for pattern, value in wordings.items():
         found = re.fullmatch(pattern, sentence)
         if found:
            return int(found.group(1)) if value is None else value

   raise Unread("unavailable")


def screen_lock():
   return {"screen_lock_delay_seconds": answered("-screenLock", SCREEN_LOCK)}


def automatic_login():
   return {"automatic_login": answered("-autologin", AUTOMATIC_LOGIN)}


def guest_account():
   return {"guest_account": answered("-guestAccount", GUEST_ACCOUNT)}


def guest_files():
   return {"guest_file_access": answered("-smbGuestAccess", GUEST_FILES)}


def display_sleep():
   """The timer for the power source in use now."""
   minutes = int(re.search(r"^\s*displaysleep\s+(\d+)", run("/usr/bin/pmset", "-g"), re.MULTILINE).group(1))

   return {"display_sleep_minutes": minutes or "never"}


def explained(profile):
   """Say what a profile covers. Its name and values can hold an organisation or a server, so they are left out."""
   kinds = [payload.get("_name") for payload in profile.get("_items", ())]
   titles = sorted({PAYLOADS.get(kind) or label(kind, 60) for kind in kinds if kind})
   extra = len(titles) - TITLES_SHOWN
   if extra > 0:
      titles = titles[:TITLES_SHOWN] + ["%d more" % extra]

   is_screen_time = profile.get("spconfigprofile_install_source") == "ManagedSettings"

   return {"from": SCREEN_TIME if is_screen_time else ADDED, "covers": titles}


def profiles():
   groups = json.loads(run("/usr/sbin/system_profiler", "SPConfigurationProfileDataType", "-json"))["SPConfigurationProfileDataType"]
   found = [profile for group in groups for profile in group.get("_items", ())]

   return {"configuration_profiles": len(found), "profile_contents": [explained(profile) for profile in found]}


def management():
   return {"managed": state({"MDM enrollment: No": "no", "MDM enrollment: Yes": "yes"}, "/usr/bin/profiles", "status", "-type", "enrollment")}


def verdict(path):
   try:
      _, errors = run("/usr/sbin/spctl", "-a", "-vv", path, with_errors=True, accept=(0, 3), seconds=20)
   except Unread as error:
      return error

   return "accepted" if ": accepted" in errors else "rejected" if ": rejected" in errors else Unread("unavailable")


def rejected():
   """Apps that Gatekeeper would not open today, often because their maker never sent them to Apple."""
   paths = glob.glob("/Applications/*.app")
   with concurrent.futures.ThreadPoolExecutor(8) as pool:
      verdicts = dict(zip(paths, pool.map(verdict, paths)))

   failed = [found for found in verdicts.values() if isinstance(found, Unread)]
   if failed or not paths:
      return {"rejected_apps": failed[0] if failed else Unread()}

   return {"rejected_apps": sorted(label(os.path.basename(path)[:-4]) for path, found in verdicts.items() if found == "rejected")}


def sharing_switches(names):
   switches = [name for name in names if name != "Web server"]

   return say(switches, "On in System Settings, General, Sharing: %s. Did you mean to have these on?" % ", ".join(switches))


def guest_sharing(access, names):
   allows_guests = access == "on"
   shares_files = "File Sharing" in names

   return say(allows_guests and shares_files, "File Sharing lets guests in without a password. Did you mean that? See System Settings, General, Sharing, File Sharing.")


def late_lock(delay):
   is_late = delay != "off" and delay > LATE_LOCK_SECONDS
   if not is_late:
      return None

   return "A password is asked only %d minutes after the screen goes dark. See System Settings, Lock Screen." % (delay // 60)


def stale_check(day):
   advice = "so having no update waiting is not proof. See System Settings, General, Software Update."
   if day == NO_CHECK:
      return "macOS has no record of a finished update check, " + advice

   age = (datetime.date.today() - datetime.date.fromisoformat(day)).days

   return say(age > STALE_DAYS, "macOS last finished checking for updates %d days ago, %s" % (age, advice))


def added_profiles(rows):
   added = [row for row in rows if row["from"] == ADDED]
   titles = sorted({title for row in added for title in row["covers"]})
   covered = ", ".join(titles[:4]) or "nothing listed"
   sentence = "%d profile(s) added by hand or by an organisation cover: %s. Expected? See System Settings, General, Device Management."

   return say(added, sentence % (len(added), covered))


READERS = {
   "glance": ((("filevault",), filevault), (("system_integrity",), integrity), (("gatekeeper",), gatekeeper), (("firewall",), firewall)),
   "check": (
      (("sharing_on", "sharing_not_read"), sharing),
      (("screen_lock_delay_seconds",), screen_lock),
      (("automatic_login",), automatic_login),
      (("guest_account",), guest_account),
      (("guest_file_access",), guest_files),
      (("display_sleep_minutes",), display_sleep),
      (("checks_for_updates",), update_checks),
      (tuple(UPDATE_KEYS), updates),
      (("installs_app_updates",), app_updates),
      (("last_update_check",), last_update_check),
      (("xprotect_version", "xprotect_date"), malware_files),
      (("configuration_profiles", "profile_contents"), profiles),
      (("managed",), management),
   ),
   "trace": ((("rejected_apps",), rejected),),
}
STALE_RULE = Rule("stale-check", "watch", ("last_update_check",), stale_check, "guide topic=update")
RULES = (
   Rule("no-filevault", "act", ("filevault",), lambda state: say(state == "off", "FileVault is off, so someone with the Mac could read the disk."), "guide topic=privacy"),
   Rule("no-integrity", "act", ("system_integrity",), lambda state: say(state != "on", "System Integrity Protection is not fully on.")),
   Rule("no-gatekeeper", "act", ("gatekeeper",), lambda state: say(state == "off", "Gatekeeper is off, so unchecked apps open without a warning."), "guide topic=privacy"),
   Rule("no-screen-lock", "act", ("screen_lock_delay_seconds",), lambda delay: say(delay == "off", "No password is asked after the screen goes dark. See System Settings, Lock Screen."), "guide topic=privacy"),
   Rule("automatic-login", "act", ("automatic_login",), lambda state: say(state == "on", "The Mac signs in by itself, so whoever turns it on gets your files. See System Settings, Users & Groups."), "guide topic=privacy"),
   Rule("no-firewall", "watch", ("firewall",), lambda state: say(state == "off", "The firewall is off, which matters most on public networks."), "guide topic=privacy"),
   Rule("no-update-checks", "act", ("checks_for_updates",), lambda state: say(state == "off", "macOS does not look for updates by itself. See System Settings, General, Software Update."), "guide topic=update"),
   Rule("no-security-files", "act", ("installs_security_files",), lambda state: say(state == "off", "Automatic security updates are off."), "guide topic=update"),
   Rule("no-critical-updates", "act", ("installs_critical_updates",), lambda state: say(state == "off", "Urgent security fixes do not install by themselves. See System Settings, General, Software Update."), "guide topic=update"),
   Rule("no-app-updates", "watch", ("installs_app_updates",), lambda state: say(state == "off", "App Store apps do not update by themselves. See App Store, Settings."), "guide topic=update"),
   STALE_RULE,
   Rule("sharing", "watch", ("sharing_on",), sharing_switches, "guide topic=privacy"),
   Rule("web-server", "watch", ("sharing_on",), lambda names: say("Web server" in names, "A web server is running. System Settings has no switch for it. Did you set it up?")),
   Rule("sharing-not-read", "watch", ("sharing_not_read",), lambda names: say(names, "Could not check, so not counted as off: %s. See System Settings, General, Sharing." % ", ".join(names))),
   Rule("guest-account", "watch", ("guest_account",), lambda state: say(state == "on", "The guest user is on, so others can use this Mac without a password. Did you mean that? See System Settings, Users & Groups."), "guide topic=privacy"),
   Rule("guest-files", "watch", ("guest_file_access", "sharing_on"), guest_sharing, "guide topic=privacy"),
   Rule("late-screen-lock", "watch", ("screen_lock_delay_seconds",), late_lock, "guide topic=privacy"),
   Rule("added-profile", "watch", ("profile_contents",), added_profiles),
   Rule("rejected", "watch", ("rejected_apps",), lambda names: say(names, "Gatekeeper would refuse %s app(s) if they were downloaded today." % len(names))),
)
