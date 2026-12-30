"""Pack folders and open archives with the tools macOS ships, and notice the damage they pass over."""
import ctypes
import errno
import gzip
import json
import os
import stat
import time
import zipfile
import zlib

from observe import Unread, run
from store import Refusal

MAKE_SECONDS = 60
VERIFY_SECONDS = 40
CHECK_SECONDS = 25
TAR_ENDINGS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".txz", ".tar", ".7z")
GZIP = b"\x1f\x8b"
# bzip2, xz and 7z, whose damage tar reports by itself
SELF_CHECKING = (b"BZh", b"\xfd7zXZ", b"7z\xbc\xaf")
DOWNLOADED = b"com.apple.quarantine"
FLAG_SIZE = 1024
NOT_THROUGH_LINKS = 1
NOT_CHECKED = "The archive was not checked for damage, or not all of it, so look at the files before you rely on them."
NO_CHECKSUMS = "A .tar keeps no checksums, so damage inside it would not show."

library = ctypes.CDLL(None, use_errno=True)
library.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
library.getxattr.restype = ctypes.c_ssize_t
library.setxattr.argtypes = library.getxattr.argtypes


def tar_ending(path):
   return next((ending for ending in TAR_ENDINGS if path.lower().endswith(ending)), None)


def name_inside(name):
   """The folder an archive opens into."""
   ending = tar_ending(name)

   return name[: -len(ending)] if ending else os.path.splitext(name)[0]


def damaged_in_gzip(path):
   """True when the packed data is damaged, None when it is whole, or False when there was no time to read it all."""
   give_up = time.monotonic() + CHECK_SECONDS
   try:
      with gzip.open(path) as opened:
         while opened.read(1 << 20):
            if time.monotonic() > give_up:
               return False
   except (OSError, EOFError, zlib.error):
      return True

   return None


def damaged_in_zip(path):
   """The first damaged file in a zip, None when all are whole, or False when that could not be found out."""
   give_up = time.monotonic() + CHECK_SECONDS
   try:
      with zipfile.ZipFile(path) as opened:
         for entry in opened.infolist():
            is_locked = entry.flag_bits & 1
            is_known = entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            if is_locked or not is_known:
               return False

            with opened.open(entry) as inside:
               try:
                  while inside.read(1 << 20):
                     if time.monotonic() > give_up:
                        return False
               except (zipfile.BadZipFile, zlib.error, EOFError):
                  return entry.filename

            if time.monotonic() > give_up:
               return False
   except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
      return False

   return None


def damaged_in_aar(source, folder):
   """The first unpacked file that differs from its hash in the archive, None when all match, or False when some could not be compared."""
   from files import digest

   give_up = time.monotonic() + CHECK_SECONDS
   try:
      entries = json.loads(run("/usr/bin/aa", "list", "-list-format", "json", "-i", source, seconds=CHECK_SECONDS))
   except (Unread, ValueError):
      return False

   for entry in entries:
      if entry.get("TYP") != "F":
         continue

      if "SH2" not in entry or time.monotonic() > give_up:
         return False

      try:
         is_same = digest(os.path.join(folder, entry["PAT"])) == entry["SH2"].lower()
      except OSError:
         is_same = False

      if not is_same:
         return entry["PAT"]

   return None


def doubt(path):
   """Refuse a damaged zip or gzip, because ditto and tar open them without a word. Otherwise say what could not be ruled out."""
   from files import denied, shown

   try:
      with open(path, "rb") as source:
         start = source.read(8)
   except PermissionError:
      raise denied(path) from None

   if not start:
      raise Refusal("failed", shown(os.path.basename(path)) + " is empty, so there is nothing to open. Get the archive again.")

   if path.lower().endswith(".aar"):
      return None

   if tar_ending(path) and not start.startswith(GZIP):
      return None if start.startswith(SELF_CHECKING) else NO_CHECKSUMS

   if tar_ending(path):
      damaged = damaged_in_gzip(path) and os.path.basename(path)
   else:
      damaged = damaged_in_zip(path)

   if damaged:
      raise broken(damaged)

   return NOT_CHECKED if damaged is False else None


def broken(name):
   from files import shown

   return Refusal("failed", shown(name) + " is damaged in this archive, so nothing was opened. Get the archive again.")


def pack_zip(source, target):
   parent = ["--keepParent"] if os.path.isdir(source) else []
   run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", *parent, source, target, seconds=MAKE_SECONDS)
   damaged = damaged_in_zip(target)
   if damaged:
      raise Refusal("failed", "The new archive came out damaged, so it was not kept.")

   return NOT_CHECKED if damaged is False else None


def pack_small(source, target):
   run("/usr/bin/aa", "archive", "-a", "lzma", "-include-field", "sh2", "-d", source, "-o", target, seconds=MAKE_SECONDS)
   try:
      run("/usr/bin/aa", "verify", "-i", target, "-d", source, seconds=VERIFY_SECONDS)
   except Unread as error:
      if error.status == "timed_out":
         raise

      raise Refusal("failed", "The archive does not match the folder, so it was not kept. Something may have changed in the folder meanwhile.") from None


def unpack(source, target):
   if tar_ending(source):
      os.mkdir(target)
      run("/usr/bin/tar", "-xf", source, "-C", target, seconds=MAKE_SECONDS)
      keep_flag(source, target)
   elif source.lower().endswith(".aar"):
      os.mkdir(target)
      run("/usr/bin/aa", "extract", "-i", source, "-d", target, seconds=MAKE_SECONDS)
      damaged = damaged_in_aar(source, target)
      if damaged:
         raise broken(damaged)

      return NOT_CHECKED if damaged is False else None
   else:
      run("/usr/bin/ditto", "-x", "-k", source, target, seconds=MAKE_SECONDS)

   return None


# Each returns what it could not rule out, or None
MAKERS = {"zip": pack_zip, "pack": pack_small, "unzip": unpack}


def everything_in(folder, on_error=None):
   for parent, folders, names in os.walk(folder, onerror=on_error):
      for name in folders + names:
         yield os.path.join(parent, name)


def size(folder):
   return sum(os.lstat(path).st_size for path in everything_in(folder) if os.path.isfile(path) and not os.path.islink(path))


def keep_flag(source, folder):
   """tar drops the mark that makes macOS warn before a downloaded program runs."""
   value = ctypes.create_string_buffer(FLAG_SIZE)
   length = library.getxattr(os.fsencode(source), DOWNLOADED, value, FLAG_SIZE, 0, 0)
   if length < 0 and ctypes.get_errno() == errno.ENOATTR:
      return

   def stop(error):
      raise error

   try:
      is_kept = length >= 0 and all(set_flag(path, value, length) for path in everything_in(folder, stop) if not os.path.islink(path))
   except OSError:
      is_kept = False

   if not is_kept:
      raise Refusal("failed", "The download mark could not be carried over, so the archive was not opened.")


def set_flag(path, value, length):
   is_set = lambda: library.setxattr(os.fsencode(path), DOWNLOADED, value, length, 0, NOT_THROUGH_LINKS) == 0
   if is_set():
      return True

   mode = stat.S_IMODE(os.lstat(path).st_mode)
   os.chmod(path, mode | stat.S_IWUSR)
   try:
      return is_set()
   finally:
      os.chmod(path, mode)
