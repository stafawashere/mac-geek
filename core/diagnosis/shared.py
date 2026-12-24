"""The least that removing a folder gives back, because APFS lets copies share their blocks."""
import ctypes
import os
import stat
import struct
import time

import observe

NO_FOLLOW = 0x1
FORK_ATTRIBUTES = 0x20
PRIVATE_SIZE = 0x8
ANSWER_SIZE = 12
SHARED_BELOW = 0.8
MEASURE_FROM = 1e9


class AttributeList(ctypes.Structure):
   _fields_ = [("count", ctypes.c_ushort), ("reserved", ctypes.c_ushort), ("common", ctypes.c_uint32), ("volume", ctypes.c_uint32), ("folder", ctypes.c_uint32), ("file", ctypes.c_uint32), ("fork", ctypes.c_uint32)]


WANTED = AttributeList(5, 0, 0, 0, 0, 0, PRIVATE_SIZE)


def private_size(system, path):
   answer = ctypes.create_string_buffer(ANSWER_SIZE)
   failed = system.getattrlist(os.fsencode(path), ctypes.byref(WANTED), answer, ANSWER_SIZE, NO_FOLLOW | FORK_ATTRIBUTES)

   return None if failed else struct.unpack_from("=q", answer, 4)[0]


def walk(path, until, done):
   """Bytes only this folder holds, and the bytes of all its files. None unless every file was read in time. Folders already in done are not walked again."""
   system = ctypes.CDLL(None)
   total, walked, links, waiting = 0, 0, {}, [path]
   while waiting:
      current = waiting.pop()
      if time.monotonic() > until:
         return None

      if current in done:
         total += done[current][0]
         walked += done[current][1]
         continue

      try:
         info = os.lstat(current)
         if stat.S_ISDIR(info.st_mode):
            with os.scandir(current) as entries:
               waiting.extend(entry.path for entry in entries)

            continue
      except OSError:
         return None

      if not stat.S_ISREG(info.st_mode):
         continue

      seen = links[info.st_ino] = links.get(info.st_ino, 0) + 1
      if seen == 1:
         walked += info.st_blocks * 512

      if seen < info.st_nlink:
         continue

      size = private_size(system, current)
      if size is None:
         return None

      total += min(size, info.st_blocks * 512)

   return total, walked


def freed(path, until, done):
   counted = walk(path, until, done)

   return None if counted is None else counted[0]


def shared(sizes, until, done=None):
   """For each path, how much less than its size removing it may free. Only a clear gap is reported. Also whether every path was checked."""
   if observe.deadline is not None:
      until = min(until, observe.deadline)

   done = {} if done is None else done
   found, is_whole = {}, True
   for path, size in sorted(sizes.items(), key=lambda pair: -pair[1]):
      counted = walk(path, until, done)
      if counted is None:
         is_whole = False
         continue

      done[path] = counted
      alone, walked = counted
      was_all_seen = walked >= size * SHARED_BELOW
      if not was_all_seen:
         is_whole = False
      elif alone < size * SHARED_BELOW:
         found[path] = alone

   return found, is_whole
