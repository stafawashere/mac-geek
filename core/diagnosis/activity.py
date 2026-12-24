"""What moves to and from the disks and who uses the graphics processor, both over one short window."""
import os
import plistlib
import re
import time
from xml.parsers.expat import ExpatError

from diagnosis import programs
from observe import Unread, run

WINDOW_SECONDS = 1
SHOWN = 5
DISK_COVERS = "programs of this account only, so a macOS service can be absent"
FIELDS = ("disk_read_mb_s", "disk_written_mb_s", "top_disk", "top_disk_covers", "gpu_percent", "top_gpu")


def registry(kind):
   output = run("/usr/sbin/ioreg", "-a", "-r", "-c", kind, "-l")
   try:
      found = plistlib.loads(output.encode())
   except (ValueError, ExpatError):
      raise Unread("unavailable") from None

   return found


def parse_disks(entries):
   """Bytes read and written by each real disk. A disk image is skipped, as its traffic is counted on the disk that holds it."""
   totals = {}

   def walk(node, is_image):
      location = node.get("Protocol Characteristics", {}).get("Physical Interconnect Location")
      is_image = is_image or location == "File"
      is_driver = node.get("IOObjectClass") == "IOBlockStorageDriver"
      statistics = node.get("Statistics", {}) if is_driver else {}
      is_counted = "Bytes (Read)" in statistics and "Bytes (Write)" in statistics
      if is_counted and not is_image:
         totals[node.get("IORegistryEntryID")] = (statistics["Bytes (Read)"], statistics["Bytes (Write)"])

      for child in node.get("IORegistryEntryChildren", ()):
         walk(child, is_image)

   for entry in entries:
      walk(entry, False)

   if not totals:
      raise Unread("unavailable")

   return totals


def parse_graphics(entries):
   """How busy the graphics processor is, and the nanoseconds it has spent for each client of each program."""
   uses, clients = [], {}
   for accelerator in entries:
      use = accelerator.get("PerformanceStatistics", {}).get("Device Utilization %")
      if use is not None:
         uses.append(use)

      for client in accelerator.get("IORegistryEntryChildren", ()):
         owner = re.match(r"pid (\d+), (.*)", client.get("IOUserClientCreator", ""))
         spent = [row["accumulatedGPUTime"] for row in client.get("AppUsage", ()) if "accumulatedGPUTime" in row]
         if owner and spent:
            clients[client.get("IORegistryEntryID")] = (int(owner.group(1)), owner.group(2), sum(spent))

   return max(uses, default=None), clients


def program_bytes():
   counted = {}
   for identifier in programs.identifiers():
      counters = None if identifier == os.getpid() else programs.counters_of(identifier)
      if counters is not None:
         counted[identifier] = (counters[programs.READ_BYTES], counters[programs.WRITTEN_BYTES])

   if not counted:
      raise Unread("denied")

   return counted


def attempt(reader):
   try:
      return reader()
   except Unread as error:
      return error


def look():
   readings = {
      "disks": attempt(lambda: parse_disks(registry("IOBlockStorageDevice"))),
      "programs": attempt(program_bytes),
      "graphics": attempt(lambda: parse_graphics(registry("IOAccelerator"))),
   }

   return readings, time.monotonic()


def unread(*readings):
   return next((reading for reading in readings if isinstance(reading, Unread)), None)


def named(identifier, fallback):
   row = {"pid": identifier, "name": fallback}

   return {"name": programs.name_of(row), **programs.app_of(row)}


def disk_rates(first, second, seconds):
   failed = unread(first, second)
   if failed:
      return {"disk_read_mb_s": failed, "disk_written_mb_s": failed}

   moved = [(second[disk][0] - first[disk][0], second[disk][1] - first[disk][1]) for disk in second if disk in first]
   if not moved:
      return {}

   read, written = (sum(max(0, amount) for amount in column) for column in zip(*moved))

   return {"disk_read_mb_s": round(read / 1e6 / seconds, 1), "disk_written_mb_s": round(written / 1e6 / seconds, 1)}


def disk_programs(first, second, seconds):
   failed = unread(first, second)
   if failed:
      return {"top_disk": failed, "top_disk_covers": failed}

   rates = []
   for identifier in second.keys() & first.keys():
      read, written = (max(0, now - before) / 1e6 / seconds for before, now in zip(first[identifier], second[identifier]))
      if round(read + written, 1) > 0:
         rates.append((read + written, identifier, read, written))

   busiest = sorted(rates, reverse=True)[:SHOWN]
   rows = [{**named(identifier, "unknown"), "read_mb_s": round(read, 1), "written_mb_s": round(written, 1)} for _, identifier, read, written in busiest]

   return {"top_disk": rows, "top_disk_covers": DISK_COVERS}


def graphics_use(first, second, seconds):
   failed = unread(first, second)
   if failed:
      return {"gpu_percent": failed, "top_gpu": failed}

   uses = [use for use, _ in (first, second) if use is not None]
   percent = round(sum(uses) / len(uses)) if len(uses) == 2 else None
   before, after = first[1], second[1]
   if not before or not after:
      return {"gpu_percent": percent}

   spent, names = {}, {}
   for client, (identifier, short_name, total) in after.items():
      earlier = before[client][2] if client in before else 0
      spent[identifier] = spent.get(identifier, 0) + max(0, total - earlier)
      names[identifier] = short_name

   shares = sorted(((min(100, round(total / 1e7 / seconds, 1)), identifier) for identifier, total in spent.items()), reverse=True)
   rows = [{**named(identifier, names[identifier]), "percent_of_window": share} for share, identifier in shares[:SHOWN] if share > 0]

   return {"gpu_percent": percent, "top_gpu": rows}


def measured():
   first, started = look()
   time.sleep(WINDOW_SECONDS)
   second, ended = look()
   seconds = max(ended - started, 0.001)

   return {
      **disk_rates(first["disks"], second["disks"], seconds),
      **disk_programs(first["programs"], second["programs"], seconds),
      **graphics_use(first["graphics"], second["graphics"], seconds),
   }
