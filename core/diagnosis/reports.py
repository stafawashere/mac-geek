"""Crash, memory and panic reports that macOS keeps. File names hold the computer name and are never returned."""
import collections
import json
import os
import re
import time

from observe import Unread, label

PERSON = "~/Library/Logs/DiagnosticReports"
SYSTEM = "/Library/Logs/DiagnosticReports"
KINDS = {"309": "crash", "109": "crash", "298": "memory", "210": "panic"}
DAY = 86400
WEEKS = ("this_week", "last_week", "2_weeks_ago", "3_weeks_ago", "4_weeks_ago")
Report = collections.namedtuple("Report", "app kind age path")


def files(folder):
   """Report files, also the ones already sent to Apple. A folder that does not exist holds none."""
   folder = os.path.expanduser(folder)
   for place in (folder, os.path.join(folder, "Retired")):
      try:
         names = os.listdir(place)
      except FileNotFoundError:
         continue

      yield from (os.path.join(place, name) for name in names if name.endswith((".ips", ".panic")))


def recent(folder, days):
   """Return the reports of the last days and how many files could not be read."""
   found, unread = [], 0
   for path in files(folder):
      try:
         age = (time.time() - os.stat(path).st_mtime) / DAY
         if age > days:
            continue

         with open(path, encoding="utf-8", errors="replace") as source:
            header = json.loads(source.readline())

         name = header.get("app_name") or header.get("name") or "unknown"
         found.append(Report(label(name), KINDS.get(str(header["bug_type"]), "other"), age, path))
      except (OSError, ValueError, KeyError, AttributeError):
         unread += 1

   return found, unread


def count(reports, unread, kind):
   """A zero is only a zero when every file was read."""
   total = sum(report.kind == kind for report in reports)

   return Unread("denied") if unread and not total else total


def by_app(reports):
   groups = collections.defaultdict(list)
   for report in reports:
      if report.kind == "crash":
         groups[report.app].append(report.age)

   rows = []
   for name, ages in groups.items():
      weeks = collections.Counter(WEEKS[min(int(age // 7), 4)] for age in ages)
      rows.append({"name": name, "count": len(ages), "newest_days_ago": round(max(0, min(ages)), 1), "weeks": dict(weeks)})

   return sorted(rows, key=lambda row: (-row["count"], row["newest_days_ago"]))


def explain(path):
   """Why the crashed thread stopped and the first functions on it."""
   with open(path, encoding="utf-8", errors="replace") as source:
      body = json.loads(source.read().partition("\n")[2])

   exception = body.get("exception") or {}
   ending = body.get("termination") or {}
   thread = body["threads"][body["faultingThread"]]
   images = body["usedImages"]
   frames = []
   for frame in thread["frames"][:5]:
      place = images[frame["imageIndex"]].get("name") or "unknown"
      frames.append(label(place, 32) + " " + label(frame.get("symbol") or "unnamed", 60))

   signal = re.sub(r"\(.*", "", exception.get("signal", ""))

   return {"type": label(exception["type"]), "signal": label(signal) or "none", "reason": label(ending.get("indicator") or "none", 60), "frames": frames}
