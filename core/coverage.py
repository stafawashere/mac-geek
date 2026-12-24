"""The warranty or AppleCare label that macOS saved for this Mac. The serial number picks the record and is never returned."""
import json
import os
import re
import time

import observe
from store import Refusal

RECORDS = "~/Library/Application Support/com.apple.NewDeviceOutreach/caches/coverageDetails"
LOOK = "System Settings, General, AppleCare & Warranty"


def serial_number():
   found = re.search(r'"IOPlatformSerialNumber" = "([^"/]+)"', observe.run("/usr/sbin/ioreg", "-c", "IOPlatformExpertDevice", "-d", "2"))
   if not found:
      raise observe.Unread("unavailable")

   return found.group(1)


def read():
   """The folder also holds the person's other devices, so only the record of this Mac is opened."""
   try:
      serial = serial_number()
      path = os.path.join(os.path.expanduser(RECORDS), serial + ".json")
      with open(path, encoding="utf-8") as saved:
         record = json.load(saved)
         saved_at = os.fstat(saved.fileno()).st_mtime
   except observe.Unread as error:
      raise Refusal(error.status, "This Mac could not be identified. Look in " + LOOK + ".") from None
   except FileNotFoundError:
      raise Refusal("not_found", "macOS has saved no coverage for this Mac. Look in " + LOOK + ".") from None
   except PermissionError:
      raise Refusal("denied", "The saved coverage may not be read. Look in " + LOOK + ".") from None
   except (OSError, ValueError):
      raise Refusal("unavailable", "The saved coverage could not be read. Look in " + LOOK + ".") from None

   text = record.get("coverageLabel") if isinstance(record, dict) else None
   is_for_this_mac = isinstance(text, str) and text.strip() and record.get("serialNumber") == serial
   if not is_for_this_mac:
      raise Refusal("unavailable", "The saved coverage has a form that mac-geek does not know. Look in " + LOOK + ".")

   return {
      "status": "ok",
      "coverage": observe.label(text.replace(serial, ""), 80),
      "saved_on": time.strftime("%Y-%m-%d", time.localtime(saved_at)),
      "freshness": "This is the copy macOS saved on that day. For today's answer look in " + LOOK + ".",
   }
