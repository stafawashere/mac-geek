"""Fans and temperatures from the AppleSMC chip. Reading needs no password, writing works only as root.

The call layout and the fan steps follow Stats by Serhiy Mytrovtsiy, MIT licence, see docs/third-party.md.
This file imports nothing from mac-geek, because the fan keeper runs a copy of its text as root.
"""
import ctypes
import struct
import time

PACKET = 80
READ, WRITE, KEY_INFO = 5, 6, 9
MISSING = 0x84
NOT_PRIVILEGED = 0xE00002C1
MOST_BYTES = 32
FIXED_POINT = {"sp1e": 14, "sp3c": 12, "sp4b": 11, "sp5a": 10, "sp69": 9, "sp78": 8, "sp87": 7, "sp96": 6, "spa5": 5, "spb4": 4, "spf0": 0}


class ChipError(Exception):
   """The chip did not answer, or it refused. The text says which."""


class NotAllowed(ChipError):
   """The write needs root."""


def decode(kind, raw):
   """The number in a key, or None for a type that holds no number."""
   if kind == "flt " and len(raw) == 4:
      return struct.unpack("<f", raw)[0]

   if kind in ("ui8 ", "ui16", "ui32"):
      return int.from_bytes(raw, "big")

   if kind == "fpe2":
      return int.from_bytes(raw, "big") / 4

   if kind in FIXED_POINT:
      return int.from_bytes(raw, "big", signed=True) / (1 << FIXED_POINT[kind])

   return None


def encode(kind, size, value):
   if kind == "flt ":
      return struct.pack("<f", value)

   if kind == "fpe2":
      return int(value * 4).to_bytes(size, "big")

   if kind in ("ui8 ", "ui16", "ui32"):
      return int(value).to_bytes(size, "big")

   raise ChipError("unsupported type " + kind)


class Chip:
   def __init__(self):
      self.kit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
      self.known = {}
      self.connection = ctypes.c_uint32()
      number, pointer = ctypes.c_uint32, ctypes.c_void_p
      kit = self.kit
      kit.IOServiceMatching.restype = pointer
      kit.IOServiceMatching.argtypes = [ctypes.c_char_p]
      kit.IOServiceGetMatchingService.restype = number
      kit.IOServiceGetMatchingService.argtypes = [number, pointer]
      kit.IOServiceOpen.argtypes = [number, number, number, ctypes.POINTER(number)]
      kit.IOServiceClose.argtypes = [number]
      kit.IOObjectRelease.argtypes = [number]
      kit.IOConnectCallStructMethod.argtypes = [number, number, pointer, ctypes.c_size_t, pointer, ctypes.POINTER(ctypes.c_size_t)]

      device = kit.IOServiceGetMatchingService(0, kit.IOServiceMatching(b"AppleSMC"))
      if not device:
         raise ChipError("no sensor chip was found")

      task = number.in_dll(ctypes.CDLL(None), "mach_task_self_").value
      status = kit.IOServiceOpen(device, task, 0, ctypes.byref(self.connection))
      kit.IOObjectRelease(device)
      if status:
         raise ChipError("the sensor chip could not be opened")

   def __enter__(self):
      return self

   def __exit__(self, *_):
      self.close()

   def close(self):
      if self.connection.value:
         self.kit.IOServiceClose(self.connection)
         self.connection = ctypes.c_uint32()

   def call(self, name, command, size=0, data=b""):
      packet = bytearray(PACKET)
      struct.pack_into("<I", packet, 0, int.from_bytes(name.encode("ascii"), "big"))
      struct.pack_into("<I", packet, 28, size)
      packet[42] = command
      packet[48:48 + len(data)] = data
      answer = ctypes.create_string_buffer(PACKET)
      length = ctypes.c_size_t(PACKET)
      status = self.kit.IOConnectCallStructMethod(self.connection, 2, bytes(packet), PACKET, answer, ctypes.byref(length))
      if status & 0xFFFFFFFF == NOT_PRIVILEGED:
         raise NotAllowed("changing fans needs an administrator")

      if status:
         raise ChipError("the sensor chip answered with error 0x%x" % (status & 0xFFFFFFFF))

      return answer.raw

   def info(self, name):
      """Type and size of a key, or None when this Mac does not have it."""
      if name not in self.known:
         answer = self.call(name, KEY_INFO)
         if answer[40] not in (0, MISSING):
            raise ChipError("the sensor chip refused to describe " + name)

         size, kind = struct.unpack_from("<I4s", answer, 28)
         is_usable = answer[40] == 0 and 0 < size <= MOST_BYTES
         self.known[name] = (kind[::-1].decode("latin-1"), size) if is_usable else None

      return self.known[name]

   def read(self, name):
      """The number in a key, or None when this Mac does not have it."""
      found = self.info(name)
      if found is None:
         return None

      kind, size = found
      answer = self.call(name, READ, size)
      if answer[40] == MISSING:
         return None

      if answer[40]:
         raise ChipError("the sensor chip refused to read " + name)

      return decode(kind, answer[48:48 + size])

   def write(self, name, value):
      """Write one key. Only the fan keeper calls this."""
      found = self.info(name)
      if found is None:
         raise ChipError("this Mac has no key " + name)

      kind, size = found
      answer = self.call(name, WRITE, size, encode(kind, size, value))
      if answer[40]:
         raise ChipError("the sensor chip refused to change %s with code 0x%02x" % (name, answer[40]))

   def write_patiently(self, name, value, tries=10, pause=0.05):
      """macOS holds the fan keys for a moment while it lets go, so a refusal is tried again."""
      for attempt in range(tries):
         try:
            return self.write(name, value)
         except NotAllowed:
            raise
         except ChipError:
            if attempt == tries - 1:
               raise

            time.sleep(pause)


def mode_key(chip, fan):
   """Newer chips spell the mode key in lower case."""
   lower = "F%dmd" % fan

   return lower if chip.info(lower) else "F%dMd" % fan


def fans(chip):
   """One row per fan. An empty list means a Mac without fans."""
   count = int(chip.read("FNum") or 0)
   rows = []
   for fan in range(count):
      mode = chip.read(mode_key(chip, fan))
      rows.append({
         "fan": fan,
         "rpm": chip.read("F%dAc" % fan),
         "target_rpm": chip.read("F%dTg" % fan),
         "least_rpm": chip.read("F%dMn" % fan),
         "most_rpm": chip.read("F%dMx" % fan),
         "manual": None if mode is None else int(mode) == 1,
      })

   return rows
