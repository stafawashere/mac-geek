"""The programs holding the most memory and using the most processor time."""
import ctypes
import os

from observe import Unread, label, run

SHOWN = 6
COLUMNS = "pid=,rss=,pcpu=,ucomm="
LONGEST_PATH = 4096


def program(identifier, short_name):
   """Name the program file. A title the program gives itself can hold its arguments, so that is never used."""
   path = ctypes.create_string_buffer(LONGEST_PATH)
   length = ctypes.CDLL(None).proc_pidpath(identifier, path, LONGEST_PATH)
   name = os.path.basename(os.fsdecode(path.value)) if length > 0 else short_name

   return label(name)


def parse(output):
   rows = []
   for line in output.splitlines():
      parts = line.split(None, 3)
      is_row = len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit()
      if not is_row:
         continue

      identifier, resident, processor, short_name = parts
      try:
         percent = float(processor)
      except ValueError:
         percent = None

      rows.append((int(resident), percent, (int(identifier), short_name)))

   if not rows:
      raise Unread("unavailable")

   largest = sorted(rows, key=lambda row: row[0], reverse=True)[:SHOWN]
   measured = [row for row in rows if row[1] is not None]
   busiest = sorted(measured, key=lambda row: row[1], reverse=True)[:SHOWN]

   return {
      "top_memory": [{"name": program(*command), "memory_mib": round(resident / 1024)} for resident, _, command in largest],
      "top_cpu": [{"name": program(*command), "cpu_percent": percent} for _, percent, command in busiest] or None,
   }


def busy():
   return parse(run("/bin/ps", "-axo", COLUMNS))


READERS = ((("top_memory", "top_cpu"), busy),)
