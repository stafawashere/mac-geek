"""Whether Time Machine has somewhere to back up to, when it last did and whether it is busy."""
import re

from observe import Unread, failure, label, run

TMUTIL = "/usr/bin/tmutil"
NOTHING_SET = "no destinations configured"
COVERS = "Time Machine only"


def property_list(output):
   import plistlib

   try:
      return dict(plistlib.loads(output.encode()))
   except Exception:
      raise Unread("unavailable") from None


def destination_kind():
   try:
      output, errors = run(TMUTIL, "destinationinfo", "-X", with_errors=True)
   except Unread as error:
      if NOTHING_SET in error.detail:
         return "none"

      raise

   if NOTHING_SET in errors.lower():
      return "none"

   found = property_list(output)
   destinations = found["Destinations"] if found else []
   if destinations:
      kinds = sorted({label(destination["Kind"], 16).lower() for destination in destinations})
      return " and ".join(kinds)

   if errors.strip():
      raise failure(errors)

   return "none"


def latest_date():
   """latestbackup can exit 0 after failing, so only a dated backup counts as an answer."""
   output, errors = run(TMUTIL, "latestbackup", with_errors=True)
   dates = re.findall(r"(\d{4}-\d\d-\d\d)-\d{6}", output)
   if not dates:
      raise failure(errors)

   return dates[-1]


def history():
   kind = destination_kind()
   if kind == "none":
      return {"destination": "none", "latest_backup": "none"}

   try:
      latest = latest_date()
   except Unread:
      latest = None

   return {"destination": kind, "latest_backup": latest}


def activity():
   status = property_list(run(TMUTIL, "status", "-X"))

   return {"running": bool(int(status["Running"]))}


READERS = (
   (("destination", "latest_backup"), history),
   (("running",), activity),
)
