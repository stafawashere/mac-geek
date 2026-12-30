"""macOS, its updates, the installed apps and what starts by itself."""
import datetime
import os
import plistlib
import re
import struct
import time

import observe
from diagnosis import folders, security
from diagnosis.rules import Rule, say
from observe import Unread, gigabytes, label, run
from readings import baseline, startup
from store import Refusal

PLACES = ("/Applications", os.path.expanduser("~/Applications"))
AGENT_FOLDERS = ("~/Library/LaunchAgents", "/Library/LaunchAgents", "/Library/LaunchDaemons")
OPENED = "kMDItemLastUsedDate"
UNUSED_ROWS = 15
SIZE_SECONDS = 30
LIST_SECONDS = 8
INTEL, APPLE = 0x01000007, 0x0100000C
UNIVERSAL = {b"\xca\xfe\xba\xbe": 20, b"\xca\xfe\xba\xbf": 32}
SINGLE = b"\xcf\xfa\xed\xfe"


def bundles():
   """The apps in both folders and the folders inside them. A link leads to an app kept elsewhere, and an app inside another is a part of it."""
   limit = time.monotonic() + LIST_SECONDS
   give_up = min(limit, observe.deadline or limit)
   waiting = list(PLACES)
   found = []
   is_denied = False

   while waiting:
      try:
         with os.scandir(waiting.pop()) as items:
            inside = [item for item in items if item.is_dir(follow_symlinks=False)]
      except PermissionError:
         is_denied = True
         continue
      except OSError:
         continue

      if time.monotonic() > give_up:
         raise Unread("timed_out")

      found += [item.path for item in inside if item.name.endswith(".app")]
      waiting += [item.path for item in inside if not item.name.endswith(".app")]

   if not found:
      raise Unread("denied" if is_denied else "unavailable")

   return sorted(found)


def about(path):
   """What an app says about itself. An app made for iPhone keeps that in another place."""
   for inner in ("Contents", "WrappedBundle"):
      try:
         with open(os.path.join(path, inner, "Info.plist"), "rb") as source:
            return plistlib.load(source)
      except FileNotFoundError:
         continue
      except Exception:
         break

   return {}


def processors(program):
   """The processors a program is made for, from its first bytes. A script names none."""
   try:
      with open(program, "rb") as source:
         head = source.read(4096)
   except OSError:
      return set()

   if head[:4] == SINGLE:
      return set(struct.unpack("<I", head[4:8]))

   size = UNIVERSAL.get(head[:4])
   if not size:
      return set()

   count = struct.unpack(">I", head[4:8])[0]

   return {struct.unpack(">I", head[at : at + 4])[0] for at in range(8, 8 + count * size, size) if at + 4 <= len(head)}


def shown_names(paths):
   """The name Finder shows for each app, in the language of this Mac."""
   import native

   pool = native.runtime.objc_autoreleasePoolPush()
   try:
      files = native.send(native.owner("NSFileManager"), "defaultManager")
      names = []
      for path in paths:
         held = native.make_text(path)
         name = native.python_text(native.send(files, "displayNameAtPath:", held.reference))
         names.append(name[:-4] if name.endswith(".app") else name)
   finally:
      native.runtime.objc_autoreleasePoolPop(pool)

   return names


def installed():
   """Read from the folders, because system_profiler takes a second or more for the same list."""
   paths = bundles()
   apps = []
   for path, name in zip(paths, shown_names(paths)):
      info = about(path)
      made_for = processors(os.path.join(path, "Contents", "MacOS", str(info.get("CFBundleExecutable"))))
      apps.append({"path": path, "name": name, "version": info.get("CFBundleShortVersionString", info.get("CFBundleVersion")), "is_intel_only": INTEL in made_for and APPLE not in made_for})

   return apps


def apps():
   found = installed()
   intel = sorted(label(app["name"]) for app in found if app["is_intel_only"])

   try:
      opened = unopened([app["path"] for app in found])
   except Unread as error:
      opened = dict.fromkeys(("not_opened_in_a_year", "apps_without_a_date"), error)

   return {"apps_installed": len(found), "intel_only_apps": intel, **opened}


def last_opened(paths):
   """The date Spotlight keeps for each app, or None where it keeps none."""
   lines = run("/usr/bin/mdls", "-name", OPENED, *paths).splitlines()
   days = [re.search(r"= (\d{4}-\d\d-\d\d)", line) for line in lines if line.startswith(OPENED)]
   if len(days) != len(paths) or not any(days):
      raise Unread("unavailable")

   return {path: day.group(1) if day else None for path, day in zip(paths, days)}


def days_ago(days):
   return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


def app_name(path):
   return label(os.path.basename(path)[:-4])


def unopened(paths):
   """An app without a date is counted apart, because it may be in daily use."""
   dates = last_opened(paths)
   limit = days_ago(365)
   old = [app_name(path) for path, day in dates.items() if day and day < limit]

   return {"not_opened_in_a_year": sorted(old), "apps_without_a_date": sum(day is None for day in dates.values())}


def unused_apps(days):
   """Apps not opened for that many days, biggest first. Apps without a date are named apart and never counted."""
   try:
      dates = last_opened([app["path"] for app in installed()])
   except Unread:
      raise Refusal("unavailable", "macOS did not say when the apps were last opened, so none is called unused.") from None

   limit = days_ago(int(days))
   old = [path for path, day in dates.items() if day and day < limit]
   undated = [path for path, day in dates.items() if not day]
   measured = folders.measure_all(old + undated, SIZE_SECONDS)
   rows = sorted(({"name": app_name(path), "gb": gigabytes(measured[path][0]), "last_opened": dates[path]} for path in old), key=lambda row: -row["gb"])
   unknown = sorted(({"name": app_name(path), "gb": gigabytes(measured[path][0])} for path in undated), key=lambda row: -row["gb"])

   return {
      "status": "ok",
      "days": int(days),
      "apps": rows[:UNUSED_ROWS],
      "apps_left_out": max(len(rows) - UNUSED_ROWS, 0),
      "total_gb": round(sum(row["gb"] for row in rows), 1),
      "no_date": unknown[:UNUSED_ROWS],
      "no_date_count": len(unknown),
      "note": "An app with no date may be in daily use. The recipe remove-app moves one app to the Trash, so ask which ones first.",
   }


def updates():
   """What macOS found at its last check. softwareupdate --list starts a new check even with --no-scan, and that also moves the date of the last one."""
   waiting = security.stored(security.UPDATES)["RecommendedUpdates"]

   return {"updates_known": len(waiting), "updates_needing_restart": sum(update.get("MobileSoftwareUpdate") is True for update in waiting)}


def broken_agents():
   """Background items whose program is gone, usually left by a deleted app."""
   names = []
   for folder in map(os.path.expanduser, AGENT_FOLDERS):
      try:
         files = [name for name in os.listdir(folder) if name.endswith(".plist")]
      except FileNotFoundError:
         continue

      for name in files:
         with open(os.path.join(folder, name), "rb") as source:
            try:
               job = plistlib.load(source)
            except Exception:
               raise Unread("unavailable") from None

         program = job.get("Program") or (job.get("ProgramArguments") or [""])[0]
         if program.startswith("/") and not os.path.lexists(program):
            names.append(label(name[:-6]))

   return {"background_items_without_program": sorted(names)}


READERS = {
   "glance": ((("macos",), baseline.version), (("build",), baseline.build), (("uptime_days",), baseline.uptime)),
   "check": (
      (("last_update_check",), security.last_update_check),
      (("updates_known", "updates_needing_restart"), updates),
      (("apps_installed", "intel_only_apps", "not_opened_in_a_year", "apps_without_a_date"), apps),
      (("person_agents", "person_agent_count"), startup.person),
      (("shared_agents", "shared_agent_count"), startup.shared),
      (("login_items",), lambda: dict(startup.FIXED)),
   ),
   "trace": ((("background_items_without_program",), broken_agents),),
}
RULES = (
   Rule("restart-update", "act", ("updates_needing_restart",), lambda count: say(count, "%s known update(s) need a restart to install." % count), "guide topic=update"),
   Rule("updates", "watch", ("updates_known",), lambda count: say(count, "%s update(s) are waiting." % count), "guide topic=update"),
   security.STALE_RULE,
   Rule("long-uptime", "watch", ("uptime_days",), lambda days: say(days >= 30, "The Mac has run %s days without a restart." % round(days))),
   Rule("intel", "watch", ("intel_only_apps",), lambda names: say(names, "%s app(s) are made for Intel only and may stop opening on a later macOS." % len(names)), "guide topic=apps"),
   Rule("unused", "watch", ("not_opened_in_a_year",), lambda names: say(names, "%s app(s) were not opened in a year." % len(names)), "guide topic=apps"),
   Rule("left-behind", "watch", ("background_items_without_program",), lambda names: say(names, "%s background item(s) point to a program that is gone." % len(names)), "guide topic=login-items"),
)
