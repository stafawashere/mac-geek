"""Room on each disk, snapshots, disk health and the biggest folders in the home folder."""
import concurrent.futures
import json
import os
import plistlib

from diagnosis import folders, places
from diagnosis.rules import Rule, say
from observe import Unread, gigabytes, label, run
from readings import space
from readings.audio import short_name

DATA = "/System/Volumes/Data"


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


def biggest(seconds):
   home = os.path.expanduser("~")
   paths = [path for path in folders.children(home) if os.path.basename(path) != "Library"]
   paths += folders.children(os.path.join(home, "Library"))
   measured = folders.measure_all(paths, seconds)

   rows, states = [], {"timed_out": [], "denied": [], "unavailable": []}
   for path, (size, state) in measured.items():
      name = label(os.path.relpath(path, home).replace("/", " in ") if "/Library/" not in path else "Library, " + os.path.basename(path), 40)
      if state != "whole":
         states[state].append(name)

      if size >= 1e8:
         rows.append({"name": name, "gb": gigabytes(size), "whole": state == "whole"})

   worst = next((state for state in ("timed_out", "denied", "unavailable") if states[state]), None)

   return {
      "biggest_folders": sorted(rows, key=lambda row: -row["gb"]) or (Unread(worst) if worst else []),
      "folders_denied": sorted(states["denied"]),
      "folders_not_finished": sorted(states["timed_out"] + states["unavailable"]),
      "every_folder_measured": Unread(worst) if worst else True,
   }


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
FOLDER_FIELDS = ("biggest_folders", "folders_denied", "folders_not_finished", "every_folder_measured")
READERS = {
   "glance": ((("usable_gb",), space.usable), (("free_gb", "total_gb"), space.volume)),
   "check": (
      (("volumes",), volumes),
      (("snapshots",), snapshots),
      (("disk_health",), disk_health),
      (FOLDER_FIELDS, lambda: biggest(5)),
   ),
   "trace": ((FOLDER_FIELDS + PLACE_FIELDS, lambda: whole_home(38)),),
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


RULES = (
   Rule("comes-back", "watch", ("comes_back",), again),
   Rule("simulators", "watch", ("simulators",), devices),
   Rule("disk-failing", "act", ("disk_health",), lambda state: say("Fail" in state, "The internal disk reports that it is failing, so back up now."), "guide topic=backup"),
   Rule("nearly-full", "act", ("usable_gb",), lambda usable: say(usable < 10, "Only %s GB can be used, and macOS needs room to work and update." % usable), "guide topic=storage"),
   Rule("filling", "watch", ("usable_gb", "total_gb"), lambda usable, total: say(10 <= usable < total * 0.1, "Less than a tenth of the disk can be used."), "guide topic=storage"),
   Rule("biggest", "watch", ("usable_gb", "total_gb", "biggest_folders"), lambda usable, total, rows: say(rows and usable < total * 0.1, "The biggest folder measured is %s with at least %s GB." % (rows[0]["name"], rows[0]["gb"]) if rows else None)),
)
