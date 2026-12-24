"""macOS, its updates, the installed apps and what starts by itself."""
import datetime
import json
import os
import plistlib
import re

from diagnosis import folders, security
from diagnosis.rules import Rule, say
from observe import Unread, gigabytes, label, run
from readings import baseline, startup
from store import Refusal

PLACES = ("/Applications/", os.path.expanduser("~/Applications/"))
AGENT_FOLDERS = ("~/Library/LaunchAgents", "/Library/LaunchAgents", "/Library/LaunchDaemons")
OPENED = "kMDItemLastUsedDate"
UNUSED_ROWS = 15
SIZE_SECONDS = 30


def installed():
   listed = json.loads(run("/usr/sbin/system_profiler", "SPApplicationsDataType", "-json", seconds=8))["SPApplicationsDataType"]
   apps = [app for app in listed if app["path"].startswith(PLACES) and ".app/" not in app["path"]]
   if not apps:
      raise Unread("unavailable")

   return apps


def apps():
   """The app list takes the longest to get, so both readings share one."""
   found = installed()
   intel = sorted(label(app["_name"]) for app in found if app.get("arch_kind") == "arch_i64")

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
   """The updates macOS already knows of. Nothing is asked of Apple."""
   output, errors = run("/usr/sbin/softwareupdate", "--list", "--no-scan", with_errors=True)
   waiting = output.count("* Label:")
   if not waiting and "No new software available" not in output + errors:
      raise Unread("unavailable")

   return {"updates_known": waiting, "updates_needing_restart": len(re.findall(r"Action: restart", output))}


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
