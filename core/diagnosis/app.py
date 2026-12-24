"""One app: whether it runs, whether its signature holds, what it uses and how often it crashed."""
import collections
import functools
import os
import plistlib
import re

from diagnosis import folders, programs, reports
from diagnosis.rules import Rule, say
from observe import Unread, failure, gigabytes, label, run
from store import Refusal

PLACES = ("/Applications", "~/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities", "/System/Library/CoreServices")
Target = collections.namedtuple("Target", "name path")
MAKERS = {"Apple System": "Apple", "Mac App Store": "Mac App Store", "Notarized Developer ID": "notarized", "Unnotarized Developer ID": "signed, not notarized"}


def target(name):
   """Match the name against what is in the app folders. The name is never made into a path."""
   members.cache_clear()
   wanted = re.sub(r"\.app$", "", name.strip(), flags=re.IGNORECASE).casefold()
   was_refused = False
   for place in map(os.path.expanduser, PLACES):
      try:
         entries = sorted(os.listdir(place))
      except FileNotFoundError:
         continue
      except OSError:
         was_refused = True
         continue

      for entry in entries:
         if entry.endswith(".app") and entry[:-4].casefold() == wanted:
            return Target(entry[:-4], os.path.realpath(os.path.join(place, entry)))

   if was_refused:
      raise Refusal("denied", "An app folder could not be read, so mac-geek cannot tell whether the app is there.")

   raise Refusal("unknown_app", "No app with that name is in the usual app folders. Use the exact name shown in Finder.")


def information(found):
   with open(os.path.join(found.path, "Contents", "Info.plist"), "rb") as source:
      return plistlib.load(source)


def version(found):
   return {"name": label(found.name), "version": label(str(information(found)["CFBundleShortVersionString"]), 24)}


@functools.lru_cache(maxsize=1)
def members(found):
   """The app's own programs and the helpers macOS counts as its."""
   inside = found.path + "/"
   everyone = programs.identifiers()
   own = {pid for pid in everyone if programs.path_of(pid).startswith(inside)}

   return [pid for pid in everyone if pid in own or programs.owner_of(pid) in own]


def running(found):
   mine = members(found)
   sizes = [programs.footprint(pid) for pid in mine]
   has_unread = any(size is None for size in sizes)

   return {
      "running": bool(mine),
      "process_count": len(mine),
      "memory_mib": "none" if not mine else Unread("denied") if has_unread else round(sum(sizes) / 1024**2),
   }


def processor(found):
   mine = set(members(found))
   if not mine:
      return {"cpu_percent": "none"}

   return {"cpu_percent": round(sum(row["cpu"] for row in programs.usage() if row["pid"] in mine), 1)}


def architecture(found):
   output = run("/usr/bin/file", "-b", os.path.join(found.path, "Contents", "MacOS", information(found)["CFBundleExecutable"]))
   kinds = [name for name, word in (("Apple silicon", "arm64"), ("Intel", "x86_64")) if word in output]

   return {"made_for": " and ".join(kinds) or None}


def signature(found):
   _, errors = run("/usr/bin/codesign", "--verify", "--verbose=1", found.path, with_errors=True, accept=(0, 1), seconds=8)
   if "valid on disk" in errors:
      return {"signature": "valid"}

   if "not signed at all" in errors:
      return {"signature": "none"}

   is_broken = any(word in errors for word in ("invalid", "modified", "missing", "altered"))

   return {"signature": "broken" if is_broken else failure(errors)}


def maker(found):
   _, errors = run("/usr/sbin/spctl", "-a", "-vv", found.path, with_errors=True, accept=(0, 3))
   source = re.search(r"^source=(.*)$", errors, re.MULTILINE)
   if ": accepted" in errors:
      return {"gatekeeper": MAKERS.get(source.group(1), "accepted") if source else "accepted"}

   return {"gatekeeper": "refused" if ": rejected" in errors else failure(errors)}


def open_files(found):
   mine = [pid for pid in members(found) if programs.footprint(pid) is not None]
   if not mine:
      return {"open_files": "none"}

   listed = run("/usr/sbin/lsof", "-p", ",".join(map(str, mine)), "-F", "f", accept=(0, 1))

   return {"open_files": sum(line.startswith("f") for line in listed.splitlines()) or None}


def crashes(found):
   program = information(found)["CFBundleExecutable"]
   names = {label(found.name), label(program)}
   own, unread = reports.recent(reports.PERSON, 30)
   mine = [report for report in own if report.kind == "crash" and (report.app in names or report.app.startswith(label(found.name) + " Helper"))]

   return {"crashes_30_days": reports.count(mine, unread, "crash")}


def space(found):
   container = os.path.expanduser("~/Library/Containers/" + os.path.basename(str(information(found)["CFBundleIdentifier"])))
   paths = [found.path] + ([container] if os.path.isdir(container) else [])
   sizes = folders.measure_all(paths, 3)
   values = [gigabytes(size) if state == "whole" else Unread(state) for size, state in sizes.values()]

   return {"app_gb": values[0], "container_gb": values[1] if len(values) > 1 else "none"}


def answering(found):
   """The app's main process, which is the one that answers clicks."""
   own = [pid for pid in members(found) if programs.path_of(pid).startswith(found.path + "/Contents/MacOS/")]
   if not own:
      return {"main_thread_free_percent": "none", "busy_in": "none"}

   return programs.sample(own[0])


def is_part(pid, found):
   """A helper in the app or a service of macOS that works for it, such as a web page. Not a job the app only started."""
   path = programs.path_of(pid)

   return path.startswith(found.path + "/") or ".xpc/" in path


def busiest(found):
   parts = {pid for pid in members(found) if is_part(pid, found)}

   return {"sampled": programs.sample_busiest(parts) if parts else "none"}


READERS = {
   "glance": ((("name", "version"), version), (("running", "process_count", "memory_mib"), running)),
   "check": (
      (("made_for",), architecture),
      (("crashes_30_days",), crashes),
      (("open_files",), open_files),
      (("cpu_percent",), processor),
      (("gatekeeper",), maker),
      (("app_gb", "container_gb"), space),
      (("signature",), signature),
   ),
   "trace": ((("main_thread_free_percent", "busy_in"), answering), (("sampled",), busiest)),
}
RULES = (
   Rule("broken", "act", ("signature",), lambda state: say(state == "broken", "The app was changed after it was signed, so delete it and install it again from its maker."), "guide topic=apps"),
   Rule("stuck", "act", ("main_thread_free_percent",), lambda percent: say(isinstance(percent, int) and percent < 10, "The app was too busy to answer clicks during the sample."), "guide topic=apps"),
   Rule("crashes", "watch", ("crashes_30_days",), lambda count: say(count >= 3, "The app crashed %s times in 30 days." % count), "guide topic=apps"),
   Rule("busy", "watch", ("cpu_percent",), lambda percent: say(isinstance(percent, float) and percent >= 80, "The app is using %s percent of one processor core." % percent)),
   Rule("large", "watch", ("memory_mib",), lambda size: say(isinstance(size, int) and size >= 4096, "The app is holding %s MiB of memory." % size)),
   Rule("intel", "watch", ("made_for",), lambda kinds: say(kinds == "Intel", "The app is made for Intel only and may stop opening on a later macOS.")),
   Rule("refused", "watch", ("gatekeeper",), lambda state: say(state == "refused", "Gatekeeper would refuse this app if it were downloaded today.")),
)
