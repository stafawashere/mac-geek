"""Room on each disk, snapshots, disk health, the biggest folders in the home folder and the places outside it."""
import concurrent.futures
import contextlib
import json
import os
import plistlib
import time

import observe
from diagnosis import folders, places
from diagnosis.rules import Rule, say
from observe import Unread, gigabytes, label, run
from readings import space
from readings.audio import short_name
from store import Refusal, Store

DATA = "/System/Volumes/Data"
QUICK_SECONDS = 5
FULL_SECONDS = 38
FULL_CHECK_SECONDS = 45
FULL_EVERY = 7 * 86400
OWN_TEMPORARY = 65537  # _CS_DARWIN_USER_TEMP_DIR in unistd.h
NOTHING_KEPT = {"full_at": 0, "folders": {}}
TEMPORARY = "/private/tmp"
OUTSIDE = {
   TEMPORARY: "Temporary files in /private/tmp",
   "/Applications": "Applications",
   "/Library": "Library of all accounts",
   "/opt": "Tools in /opt",
   "/usr/local": "Tools in /usr/local",
   "/Users/Shared": "Folder shared by all accounts",
}
SMALLEST = 1e8
MUCH_TEMPORARY = 10
MUCH_UNKNOWN = 60


def profile(kind):
   return json.loads(run("/usr/sbin/system_profiler", kind, "-json"))[kind]


def volumes():
   """Disks a person would see. Disk images and the simulator's own volumes are left out."""
   rows = []
   for volume in profile("SPStorageDataType"):
      drive = volume.get("physical_drive", {})
      if drive.get("protocol") == "Disk Image" or "size_in_bytes" not in volume:
         continue

      is_internal = drive.get("is_internal_disk") == "yes"
      free, size = gigabytes(volume["free_space_in_bytes"]), gigabytes(volume["size_in_bytes"])
      rows.append({"name": short_name(volume["_name"]), "free_gb": free, "total_gb": size, "internal": is_internal})

   return {"volumes": rows or None}


def snapshots():
   found = plistlib.loads(run("/usr/sbin/diskutil", "apfs", "listSnapshots", "-plist", DATA).encode())

   return {"snapshots": len(found["Snapshots"])}


def disk_health():
   """SMART state of the internal drive, in the words macOS uses."""
   drives = [drive for controller in profile("SPNVMeDataType") for drive in controller.get("_items", ())]
   states = sorted({drive["smart_status"] for drive in drives})

   return {"disk_health": label(" and ".join(states)) or None}


def now():
   return time.time()


def kept_file():
   return Store("folder-sizes.json", dict)


def is_kept_size(row):
   return isinstance(row, dict) and set(row) == {"bytes", "on", "whole"} and isinstance(row["bytes"], (int, float)) and isinstance(row["on"], str) and isinstance(row["whole"], bool)


def remembered():
   """Sizes from earlier measurements. A file that cannot be used counts as none, because it can be measured again."""
   try:
      kept = kept_file().load()
   except (Refusal, OSError):
      return NOTHING_KEPT

   is_sound = isinstance(kept, dict) and set(kept) == set(NOTHING_KEPT) and isinstance(kept["full_at"], (int, float)) and isinstance(kept["folders"], dict)

   return kept if is_sound and all(map(is_kept_size, kept["folders"].values())) else NOTHING_KEPT


def keep(sizes, full_at=None):
   """Replace the sizes of the home folder, or of the places outside it when no day is given."""
   is_outside = full_at is None
   home = os.path.expanduser("~") + "/"
   with contextlib.suppress(Refusal, OSError):
      saved = kept_file()
      with saved.locked():
         kept = remembered()
         others = {path: size for path, size in kept["folders"].items() if path.startswith(home) == is_outside}
         saved.save({"full_at": kept["full_at"] if is_outside else full_at, "folders": {**others, **sizes}})


def clear():
   """Delete the kept sizes and return whether there were any."""
   saved = kept_file()
   with saved.locked():
      count = int(saved.load() is not None)
      saved.remove()

   return count


def folder_seconds():
   """A home folder takes longer than a quick check has, so it is measured in full once a week and remembered."""
   kept = remembered()
   is_recent = 0 <= now() - kept["full_at"] < FULL_EVERY
   home = os.path.expanduser("~") + "/"
   knows_outside = any(not path.startswith(home) for path in kept["folders"])

   return QUICK_SECONDS if is_recent and knows_outside else FULL_SECONDS


def seconds(depth, usual):
   needs_longer = depth == "check" and folder_seconds() == FULL_SECONDS

   return FULL_CHECK_SECONDS if needs_longer else usual


def with_earlier(size, state, earlier):
   """What is known about one folder now. A folder that was not finished keeps its earlier size and the day of it."""
   today = time.strftime("%Y-%m-%d", time.localtime(now()))
   is_better = state == "timed_out" and earlier is not None and (earlier["whole"] or earlier["bytes"] > size)

   return earlier if is_better else {"bytes": size, "on": today, "whole": state == "whole"}


def size_row(name, best, state):
   is_earlier = best["whole"] and state != "whole"

   return {"name": name, "gb": gigabytes(best["bytes"]), "whole": best["whole"], **({"measured": best["on"]} if is_earlier else {})}


def biggest(seconds):
   home = os.path.expanduser("~")
   paths = [path for path in folders.children(home) if os.path.basename(path) != "Library"]
   paths += folders.children(os.path.join(home, "Library"))
   kept = remembered()
   earlier = kept["folders"]
   has_time = observe.deadline is None or observe.deadline - time.monotonic() >= FULL_SECONDS
   is_full = seconds >= FULL_SECONDS and has_time
   measured = folders.measure_all(sorted(paths, key=lambda path: path in earlier), seconds)

   rows, states, sizes = [], {"timed_out": [], "denied": [], "unavailable": []}, {}
   for path, (size, state) in measured.items():
      name = label(os.path.relpath(path, home).replace("/", " in ") if "/Library/" not in path else "Library, " + os.path.basename(path), 40)
      best = with_earlier(size, state, earlier.get(path))
      if state in ("whole", "timed_out"):
         sizes[path] = best

      if not best["whole"]:
         states[state].append(name)

      if best["bytes"] >= SMALLEST:
         rows.append(size_row(name, best, state))

   keep(sizes, now() if is_full else kept["full_at"])

   worst = next((state for state in ("timed_out", "denied", "unavailable") if states[state]), None)

   return {
      "biggest_folders": sorted(rows, key=lambda row: -row["gb"]) or (Unread(worst) if worst else []),
      "folders_denied": sorted(states["denied"]),
      "folders_not_finished": sorted(states["timed_out"] + states["unavailable"]),
      "every_folder_measured": Unread(worst) if worst else True,
   }


def outside_places():
   """Where programs and other accounts keep files, without what belongs to macOS itself."""
   own = os.path.dirname(os.path.realpath(os.confstr(OWN_TEMPORARY) or "/"))
   places = {**OUTSIDE, own: "Temporary files of apps in /private/var/folders"} if own.startswith("/private/var/folders/") else OUTSIDE

   return {path: name for path, name in places.items() if os.path.isdir(path)}


def outside(seconds):
   """Sizes outside the home folder, which the biggest folders never show."""
   names = outside_places()
   earlier = remembered()["folders"]
   rows, sizes = [], {}
   for path, (size, state) in folders.measure_all(list(names), seconds).items():
      # A part of these is always closed to a normal account, so what could be read counts here
      best = with_earlier(size, state, earlier.get(path))
      if state != "unavailable":
         sizes[path] = best

      if best["bytes"] >= SMALLEST or not best["whole"]:
         rows.append(size_row(names[path], best, state))

   keep(sizes)

   return sorted(rows, key=lambda row: -row["gb"])


def with_outside(home, seconds):
   """The home folder and the places outside it side by side, and how much of the disk neither explains."""
   with concurrent.futures.ThreadPoolExecutor(1) as beside:
      elsewhere = beside.submit(outside, seconds)
      found = home(seconds)
      found["outside_home"] = elsewhere.result()

   room = space.volume()
   is_known = isinstance(found["biggest_folders"], list) and "total_gb" in room
   if is_known:
      explained = sum(row["gb"] for row in found["biggest_folders"] + found["outside_home"])
      found["not_explained_gb"] = round(max(room["total_gb"] - room["free_gb"] - explained, 0), 1)

   return found


def whole_home(seconds):
   """Both lists get the whole time, because one after the other leaves the biggest folders unfinished."""
   with concurrent.futures.ThreadPoolExecutor(1) as beside:
      known = beside.submit(places.known, seconds)
      found = biggest(seconds)
      try:
         return {**found, **known.result()}
      except Unread as error:
         return {**found, **dict.fromkeys(PLACE_FIELDS, error)}


PLACE_FIELDS = ("comes_back", "only_copy", "places_not_read", "simulators")
FOLDER_FIELDS = ("biggest_folders", "folders_denied", "folders_not_finished", "every_folder_measured", "outside_home", "not_explained_gb")
READERS = {
   "glance": ((("usable_gb",), space.usable), (("free_gb", "total_gb"), space.volume)),
   "check": (
      (("volumes",), volumes),
      (("snapshots",), snapshots),
      (("disk_health",), disk_health),
      (FOLDER_FIELDS, lambda: with_outside(biggest, folder_seconds())),
   ),
   "trace": ((FOLDER_FIELDS + PLACE_FIELDS, lambda: with_outside(whole_home, 38)),),
}


def again(rows):
   total = round(sum(row.get("frees_at_least_gb", row["gb"]) for row in rows if not row.get("in_use")), 1)
   busy = [row["name"] for row in rows if row.get("in_use")]
   parts = []
   if total >= 1:
      parts.append("%s GB can be made or downloaded again. Clear it in the app or tool it belongs to." % total)

   if busy:
      parts.append("In use now and not counted: %s." % ", ".join(busy))

   if parts and any(row.get("use") for row in rows):
      parts.append("Whether running programs use them was not checked.")

   return say(parts, " ".join(parts))


def devices(rows):
   total = round(sum(row["gb"] for row in rows), 1)

   return say(total >= 1, "Simulators hold %s GB. Erase the ones you do not need in Xcode, which removes their apps and data." % total)


def left_behind(rows):
   row = next((row for row in rows if row["name"] == OUTSIDE[TEMPORARY]), {"gb": 0})
   held = "held %s GB on %s" % (row["gb"], row["measured"]) if "measured" in row else "hold at least %s GB" % row["gb"]

   return say(row["gb"] >= MUCH_TEMPORARY, "Temporary files in /private/tmp %s. Find out which program put them there before any is deleted, because work in progress can be among them." % held)


def not_explained(size):
   return say(size >= MUCH_UNKNOWN, "%s GB in use is in none of the folders measured here. macOS, snapshots, other accounts and folders that were not finished or not allowed can hold it." % size)


RULES = (
   Rule("left-behind", "watch", ("outside_home",), left_behind),
   Rule("not-explained", "watch", ("not_explained_gb",), not_explained),
   Rule("comes-back", "watch", ("comes_back",), again),
   Rule("simulators", "watch", ("simulators",), devices, "run_recipe recipe=check-simulators"),
   Rule("disk-failing", "act", ("disk_health",), lambda state: say("Fail" in state, "The internal disk reports that it is failing, so back up now."), "guide topic=backup"),
   Rule("nearly-full", "act", ("usable_gb",), lambda usable: say(usable < 10, "Only %s GB can be used, and macOS needs room to work and update." % usable), "guide topic=storage"),
   Rule("filling", "watch", ("usable_gb", "total_gb"), lambda usable, total: say(10 <= usable < total * 0.1, "Less than a tenth of the disk can be used."), "guide topic=storage"),
   Rule("biggest", "watch", ("usable_gb", "total_gb", "biggest_folders"), lambda usable, total, rows: say(rows and usable < total * 0.1, "The biggest folder measured is %s with at least %s GB." % (rows[0]["name"], rows[0]["gb"]) if rows else None)),
)
