"""Room on the disk that holds the home folder, in the decimal units Finder shows."""
import ctypes
import os

from observe import Unread, gigabytes

CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
SIGNED_64 = 4


def important_usage_bytes(path):
   """What Finder calls available, which counts files macOS can clear on demand."""
   core = ctypes.CDLL(CORE_FOUNDATION)
   reference = ctypes.c_void_p

   make_url = core.CFURLCreateFromFileSystemRepresentation
   make_url.restype = reference
   make_url.argtypes = [reference, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
   copy_property = core.CFURLCopyResourcePropertyForKey
   copy_property.restype = ctypes.c_bool
   copy_property.argtypes = [reference, reference, ctypes.POINTER(reference), ctypes.POINTER(reference)]
   number_value = core.CFNumberGetValue
   number_value.restype = ctypes.c_bool
   number_value.argtypes = [reference, ctypes.c_long, ctypes.POINTER(ctypes.c_int64)]
   release = core.CFRelease
   release.restype = None
   release.argtypes = [reference]

   encoded = os.fsencode(path)
   url = make_url(None, encoded, len(encoded), True)
   if not url:
      raise Unread("unavailable")

   value = reference()
   count = ctypes.c_int64()
   try:
      key = reference.in_dll(core, "kCFURLVolumeAvailableCapacityForImportantUsageKey")
      was_copied = copy_property(url, key, ctypes.byref(value), None)
      was_read = was_copied and value and number_value(value, SIGNED_64, ctypes.byref(count))
   finally:
      release(url)
      if value:
         release(value)

   if not was_read or count.value <= 0:
      raise Unread("unavailable")

   return count.value


def usable():
   return {"usable_gb": gigabytes(important_usage_bytes(os.path.expanduser("~")))}


def volume():
   room = os.statvfs(os.path.expanduser("~"))
   if not room.f_blocks:
      return {}

   return {"free_gb": gigabytes(room.f_bavail * room.f_frsize), "total_gb": gigabytes(room.f_blocks * room.f_frsize)}


READERS = (
   (("usable_gb",), usable),
   (("free_gb", "total_gb"), volume),
)
