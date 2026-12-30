"""Measure folders side by side inside a time limit. A folder that was cut short or partly refused says so."""
import concurrent.futures
import ctypes
import os
import subprocess
import time

import observe

CWD_FLAVOR = 9
CWD_INFO_SIZE = 2352
CWD_PATH_OFFSET = 152
PATH_SIZE = 1024
LARGEST = 3


def total(output):
   """du prints each folder after what is inside it, so a cut-off run still has the finished parts. Returns the last size and the sum of the parts, each counted once."""
   rows = [line.split("\t", 1) for line in output.splitlines() if "\t" in line]
   parts, counted = 0, None
   for size, path in reversed(rows):
      is_inside = counted is not None and path.startswith(counted.rstrip("/") + "/")
      if not is_inside:
         parts, counted = parts + int(size), path

   return int(rows[-1][0]) if rows else 0, parts


def measure(path, until):
   remaining = until - time.monotonic()
   if remaining <= 0:
      return 0, "timed_out"

   command = ["/usr/bin/du", "-xk", "-d", "3", path]
   try:
      done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=remaining)
   except subprocess.TimeoutExpired as stopped:
      return total((stopped.stdout or b"").decode("utf-8", "replace"))[1] * 1024, "timed_out"

   errors = done.stderr.decode("utf-8", "replace")
   size = total(done.stdout.decode("utf-8", "replace"))[0] * 1024
   if done.returncode == 0:
      return size, "whole"

   return size, observe.failure(errors).status


def mostly(path, until):
   """The deepest folder that still holds at least half of what is above it, and the largest ones in it, each with its size. None when it could not be measured to the end."""
   try:
      done = subprocess.run(["/usr/bin/du", "-xk", "-d", "4", path], stdin=subprocess.DEVNULL, capture_output=True, timeout=max(until - time.monotonic(), 0))
   except subprocess.TimeoutExpired:
      return None

   rows = [line.split("\t", 1) for line in done.stdout.decode("utf-8", "replace").splitlines() if "\t" in line]
   sizes = {place: int(size) * 1024 for size, place in rows}
   if path not in sizes:
      return None

   here = path
   while True:
      below = sorted((place for place in sizes if os.path.dirname(place) == here), key=sizes.get, reverse=True)
      if not below or sizes[below[0]] * 2 < sizes[here]:
         return (here, sizes[here]), [(place, sizes[place]) for place in below[:LARGEST]]

      here = below[0]


def measure_all(paths, seconds):
   until = time.monotonic() + seconds
   if observe.deadline is not None:
      until = min(until, observe.deadline)

   with concurrent.futures.ThreadPoolExecutor(6) as pool:
      return dict(zip(paths, pool.map(lambda path: measure(path, until), paths)))


def places_of(pid):
   """The folder a program works in and the file it runs. Empty for one this account may not look at."""
   system = ctypes.CDLL(None)
   info = ctypes.create_string_buffer(CWD_INFO_SIZE)
   read = system.proc_pidinfo(pid, CWD_FLAVOR, ctypes.c_uint64(0), info, CWD_INFO_SIZE)
   working = info.raw[CWD_PATH_OFFSET : CWD_PATH_OFFSET + PATH_SIZE] if read == CWD_INFO_SIZE else b""
   program = ctypes.create_string_buffer(4 * PATH_SIZE)
   length = system.proc_pidpath(pid, program, 4 * PATH_SIZE)

   return os.fsdecode(working.split(b"\0")[0]), os.fsdecode(program.raw[: max(length, 0)])


def used_by(line):
   """Full paths one program uses, including the ones its command line gives from its own folder."""
   number, _, command = line.strip().partition(" ")
   if not number.isdigit():
      return []

   working, program = places_of(int(number))
   if not working:
      return [program]

   pieces = [word.rpartition("=")[2] for word in command.split()]
   relative = [piece for piece in pieces if "/" in piece and not piece.startswith(("/", "-"))]

   return [program, working] + [os.path.normpath(os.path.join(working, piece)) for piece in relative]


def running_from(paths):
   """The folders a running program uses. None when the programs could not be read."""
   try:
      listed = observe.run("/bin/ps", "-axwwo", "pid=,args=", locale="en_US.UTF-8")
   except observe.Unread:
      return None

   used = listed + "".join("\n" + path + "/" for line in listed.splitlines() for path in used_by(line))

   return {path for path in paths if path.rstrip("/") + "/" in used}


def children(folder):
   with os.scandir(folder) as entries:
      return sorted(entry.path for entry in entries if entry.is_dir(follow_symlinks=False))
