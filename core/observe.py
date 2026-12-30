"""Bounded readings with a status. Each reading lives in its own module and loads only when asked for."""
import ctypes
import importlib
import os
import re
import time

COMMAND_SECONDS = 6
OPERATION_SECONDS = 9
SEVERITY = ("timed_out", "denied", "unavailable")
DENIALS = ("not permitted", "permission denied", "not authorized", "full disk access")
KEPT_WORDS = ("air", "mac", "max", "mini", "pro")
deadline = None


class Unread(Exception):
   def __init__(self, status="unavailable", detail=""):
      super().__init__(status)
      self.status = status
      self.detail = detail


def failure(message):
   """Turn what a command wrote to standard error into the reason it failed."""
   lowered = message.lower()
   is_denied = any(phrase in lowered for phrase in DENIALS)

   return Unread("denied" if is_denied else "unavailable", lowered)


def run(*command, with_errors=False, seconds=None, accept=(0,), locale="C"):
   """Return standard output, or raise Unread with the reason. A failure never looks like empty output."""
   import subprocess

   seconds = COMMAND_SECONDS if seconds is None else seconds
   remaining = seconds if deadline is None else deadline - time.monotonic()
   if remaining <= 0:
      raise Unread("timed_out")

   try:
      done = subprocess.run(
         command,
         stdin=subprocess.DEVNULL,
         capture_output=True,
         text=True,
         errors="replace",
         env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": locale},
         timeout=min(seconds, remaining),
      )
   except subprocess.TimeoutExpired:
      raise Unread("timed_out") from None
   except PermissionError:
      raise Unread("denied") from None
   except OSError:
      raise Unread("unavailable") from None

   if done.returncode not in accept:
      raise failure(done.stderr)

   return (done.stdout, done.stderr) if with_errors else done.stdout


def sysctl(name, buffer):
   """Fill a ctypes buffer from one kernel value."""
   size = ctypes.c_size_t(ctypes.sizeof(buffer))
   failed = ctypes.CDLL(None).sysctlbyname(name.encode(), ctypes.byref(buffer), ctypes.byref(size), None, ctypes.c_size_t(0))
   if failed:
      raise Unread("unavailable")

   return buffer


def sysctl_text(name):
   return sysctl(name, ctypes.create_string_buffer(256)).value.decode("utf-8", "replace")


def sysctl_number(name, kind=ctypes.c_int64):
   return sysctl(name, kind()).value


def account_words():
   """The spellings of the account holder's name that tend to turn up inside other names."""
   import pwd

   account = pwd.getpwuid(os.getuid())
   parts = account.pw_gecos.split(",")[0].split()
   words = {account.pw_name, *parts, "".join(parts)}
   if len(parts) > 1:
      words.update((parts[0] + parts[-1][0], parts[0][0] + parts[-1]))

   return sorted((word for word in words if len(word) >= 3 and word.lower() not in KEPT_WORDS), key=len, reverse=True)


def label(text, limit=48):
   """Keep a name readable within a byte limit, without the account holder's name or anything like markup or commands."""
   for word in account_words():
      text = re.sub(r"(?<![a-z])" + re.escape(word) + r"(['\u2019]?s)?(?![a-z])", "me", text, flags=re.IGNORECASE)

   cleaned = re.sub(r"[^\w .,()+&'-]", "?", text).strip()

   return cleaned.encode("utf-8", "replace")[:limit].decode("utf-8", "ignore")


def gigabytes(count):
   return round(count / 1e9, 1)


def attempt(reader):
   """What a reader found, and the reason for whatever it leaves out."""
   try:
      return reader(), "unavailable"
   except Unread as error:
      return {}, error.status
   except PermissionError:
      return {}, "denied"
   except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
      return {}, "unavailable"


def attempts(readers, at_once):
   if at_once == 1:
      return [attempt(reader) for _, reader in readers]

   import concurrent.futures

   with concurrent.futures.ThreadPoolExecutor(at_once) as pool:
      return list(pool.map(attempt, [reader for _, reader in readers]))


def collect(readers, reasons=None, at_once=1):
   """Run (names, function) pairs. Each function returns a dict, and a None, absent or Unread name is missing."""
   facts = {}
   failures = []

   for (names, _), (values, blame) in zip(readers, attempts(readers, at_once)):
      for name in names:
         value = values.get(name)
         is_unread = isinstance(value, Unread)
         facts[name] = None if is_unread else value

         if facts[name] is None:
            reason = value.status if is_unread else blame
            failures.append(reason)
            if reasons is not None:
               reasons[name] = reason

   missing = sorted(name for name, value in facts.items() if value is None)
   if not missing:
      status = "ok"
   elif len(missing) < len(facts):
      status = "partial"
   else:
      status = next((name for name in SEVERITY if name in failures), "unavailable")

   return {"status": status, "facts": facts, "missing": missing}


def observe(kind):
   global deadline

   module = importlib.import_module("readings." + kind)
   deadline = time.monotonic() + OPERATION_SECONDS
   try:
      result = collect(module.READERS)
   finally:
      deadline = None

   result["facts"].update(getattr(module, "FIXED", {}))
   if hasattr(module, "COVERS"):
      result["covers"] = module.COVERS

   return result
