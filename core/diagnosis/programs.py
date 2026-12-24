"""Processes: what each uses over a second sample, who answers for it, and what one is busy with."""
import ctypes
import os
import re

from observe import Unread, label, run
from readings.processes import COLUMNS, LONGEST_PATH, program

SYSTEM = ctypes.CDLL(None)
SYSTEM.mach_absolute_time.restype = ctypes.c_uint64
SAMPLE_SECONDS = 30
TOP_SECONDS = 3
UNITS = {"B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
USER_TIME, SYSTEM_TIME, FOOTPRINT, STARTED = 2, 3, 9, 10
READ_BYTES, WRITTEN_BYTES = 18, 19
FIRST_FRAMES = 4
IDLE = ("mach_msg2_trap", "mach_msg_trap", "__workq_kernreturn", "__psynch_cvwait", "kevent", "__semwait_signal", "semaphore_wait_trap", "__select", "poll", "sigsuspend", "__wait4", "__ulock_wait", "read")


def parse_top(output):
   """Rows of the last sample. The first one covers the time since each program started, so it is never used."""
   samples = re.split(r"^PID\b.*$", output, flags=re.MULTILINE)
   if len(samples) < 3:
      raise Unread("unavailable")

   rows = []
   for line in samples[-1].splitlines():
      row = re.match(r"\s*(\d+)\S*\s+([\d.]+)\s+(\d+)([BKMGT])\S*\s+([\d.]+)\s+(.*\S)", line)
      if row:
         identifier, processor, size, unit, energy, name = row.groups()
         rows.append({"pid": int(identifier), "cpu": float(processor), "bytes": int(size) * UNITS[unit], "energy": float(energy), "name": name})

   if not rows:
      raise Unread("unavailable")

   return rows


def usage(seconds=1, limit=14):
   return parse_top(run("/usr/bin/top", "-l", "2", "-s", str(seconds), "-stats", "pid,cpu,mem,power,command", seconds=seconds + limit))


def recent():
   """Rows from ps, whose processor share covers up to the last minute. It answers at once on a Mac too busy for top.
   It has no kernel_task, and counts memory differently for other accounts, so theirs is left at 0."""
   rows = []
   for line in run("/bin/ps", "-axo", COLUMNS).splitlines():
      row = re.match(r"\s*(\d+)\s+\d+\s+([\d.]+)\s+(.*\S)", line)
      if row:
         identifier, processor, name = row.groups()
         rows.append({"pid": int(identifier), "cpu": float(processor), "bytes": footprint(int(identifier)) or 0, "name": name})

   if not rows:
      raise Unread("unavailable")

   return rows


def current(limit=14):
   """Rows and the period they cover, from ps when top is too slow to answer."""
   try:
      return usage(limit=limit), "one second"
   except Unread as error:
      if error.status != "timed_out":
         raise

   return recent(), "up to the last minute, without kernel_task, and memory only for this account"


def highest(rows, field, shown=5):
   return sorted(rows, key=lambda row: row[field], reverse=True)[:shown]


def name_of(row):
   return program(row["pid"], row["name"])


def path_of(identifier):
   buffer = ctypes.create_string_buffer(LONGEST_PATH)
   found = SYSTEM.proc_pidpath(identifier, buffer, LONGEST_PATH)

   return os.fsdecode(buffer.value) if found > 0 else ""


def owner_of(identifier):
   """The app that answers for a helper, which is how Activity Monitor groups them."""
   lookup = getattr(SYSTEM, "responsibility_get_pid_responsible_for_pid", None)

   return lookup(identifier) if lookup else identifier


def counters_of(identifier):
   """What the kernel counted for a program, or None for a program of another account."""
   counters = (ctypes.c_uint64 * 80)()
   failed = SYSTEM.proc_pid_rusage(identifier, 4, ctypes.byref(counters))

   return None if failed else counters


def footprint(identifier):
   """The figure Activity Monitor calls Memory, or None for a program of another account."""
   counters = counters_of(identifier)

   return None if counters is None else counters[FOOTPRINT]


def lifetime(identifier):
   """The average since the program started, which tells a short spike from lasting work. Sleep is not counted."""
   counters = counters_of(identifier)
   age = SYSTEM.mach_absolute_time() - counters[STARTED] if counters is not None else 0
   if age <= 0:
      return {}

   scale = (ctypes.c_uint32 * 2)()
   SYSTEM.mach_timebase_info(ctypes.byref(scale))
   minutes = round(age * scale[0] / scale[1] / 60e9)
   if minutes < 1:
      return {}

   return {"average_percent": round(100 * (counters[USER_TIME] + counters[SYSTEM_TIME]) / age, 1), "awake_minutes": minutes}


def app_of(row):
   """The app a helper is a part of. A job that a terminal only started has none, so nobody quits the terminal for it."""
   bundle, mark, _ = path_of(owner_of(row["pid"])).rpartition(".app/Contents/MacOS/")
   is_part = mark != "" and path_of(row["pid"]).startswith(bundle + ".app/")
   name = label(os.path.basename(bundle)) if is_part else ""

   return {"app": name} if name and name != name_of(row) else {}


def identifiers():
   found = [int(word) for word in run("/bin/ps", "-axo", "pid=").split()]
   if not found:
      raise Unread("unavailable")

   return found


def parse_sample(output):
   graph = output.partition("Call graph:")[2]
   tops = output.partition("Sort by top of stack")[2].partition("Binary Images:")[0]
   if not graph or not tops:
      raise Unread("unavailable")

   threads = re.split(r"^ {4}(?=\d+ Thread_)", graph, flags=re.MULTILINE)[1:]
   main = next((thread for thread in threads if "com.apple.main-thread" in thread.split("\n")[0]), "")
   waiting = "none"
   if "-[NSApplication run]" in main:
      total = int(main.split()[0])
      idle = sum(int(count) for count in re.findall(r"(\d+) __CFRunLoopServiceMachPort ", main))
      waiting = min(100, round(100 * idle / total))

   busy = [(name, int(count)) for name, count in re.findall(r"^ +(\S.*?)  \(in [^)]*\) +(\d+)$", tops, re.MULTILINE)]

   return {"main_thread_free_percent": waiting, "busy_in": [label(name) for name, _ in busy if name not in IDLE][:FIRST_FRAMES]}


def sample(identifier):
   """The report goes to standard output, because the tool otherwise leaves a file behind."""
   return parse_sample(run("/usr/bin/sample", str(identifier), "1", "-file", "/dev/stdout", seconds=SAMPLE_SECONDS))


def sample_busiest(among=None):
   """Sample the busiest program of this account, of all or only among some, but never mac-geek itself."""
   rows, _ = current(TOP_SECONDS)
   wanted = [row for row in rows if among is None or row["pid"] in among]
   own = [row for row in wanted if row["pid"] != os.getpid() and footprint(row["pid"]) is not None]
   if not own:
      raise Unread("denied")

   chosen = highest(own, "cpu")[0]

   return {"name": label(name_of(chosen)), "cpu_percent": chosen["cpu"], **sample(chosen["pid"])}
