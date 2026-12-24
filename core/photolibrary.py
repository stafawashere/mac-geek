"""What in a Photos library could go, read from a copy of its database. The library is never written to."""
import os
import shutil
import sqlite3
import tempfile
import time

import files
from observe import label
from store import Refusal

LIBRARY = "~/Pictures/Photos Library.photoslibrary"
DATABASE = "database/Photos.sqlite"
APPLE_EPOCH = 978307200
BIG_VIDEO = 5e8
SHORT_VIDEO_SECONDS = 2
VIDEO = 1
SCREEN_RECORDING = 103
SCREENSHOT = 10
ROWS = 8
QUERY = """
select asset.ZUUID, asset.ZKIND, asset.ZKINDSUBTYPE, asset.ZISDETECTEDSCREENSHOT, asset.ZFAVORITE, asset.ZHIDDEN, asset.ZTRASHEDSTATE,
   asset.ZDURATION, asset.ZDATECREATED, extra.ZORIGINALFILESIZE, extra.ZORIGINALSTABLEHASH, extra.ZORIGINALFILENAME, extra.ZIMPORTEDBYDISPLAYNAME, asset.ZBUNDLESCOPE
from ZASSET asset join ZADDITIONALASSETATTRIBUTES extra on extra.ZASSET = asset.Z_PK
"""
NAMES = ("uuid", "kind", "subtype", "screenshot", "favorite", "hidden", "trashed", "duration", "taken", "bytes", "fingerprint", "name", "source", "scope")
NOTE = (
   "Groups can overlap, so their sizes do not add up. "
   "Sizes are of the originals. Only gb_on_this_mac would free room here. Removing from Photos also removes it from iCloud on every device, "
   "and Recently Deleted keeps it for 30 days. mac-geek does not delete photos, so the person does that in Photos."
)


def rows_of(library):
   database = os.path.join(library, DATABASE)
   with tempfile.TemporaryDirectory() as copy:
      try:
         for ending in ("", "-wal"):
            if not ending or os.path.exists(database + ending):
               shutil.copyfile(database + ending, os.path.join(copy, "photos.sqlite" + ending))
      except PermissionError:
         raise files.denied(library) from None
      except FileNotFoundError:
         raise Refusal("not_found", "There is no Photos library database at " + files.shown(library, 200) + ".") from None

      connection = sqlite3.connect(os.path.join(copy, "photos.sqlite"))
      try:
         return [dict(zip(NAMES, values)) for values in connection.execute(QUERY)]
      except sqlite3.Error:
         raise Refusal("unavailable", "The copy of the Photos database could not be read, so nothing was counted. Quit Photos and try once more.") from None
      finally:
         connection.close()


def on_this_mac(library):
   found = {}
   for folder, _, names in os.walk(os.path.join(library, "originals")):
      for name in names:
         try:
            size = os.lstat(os.path.join(folder, name)).st_blocks * 512
         except OSError:
            continue

         found[name[:36]] = found.get(name[:36], 0) + size

   return found


def extra_copies(rows):
   """Every copy but one of each picture. The one kept is a favorite first, then one stored on this Mac, then the oldest."""
   same = {}
   for row in rows:
      if row["fingerprint"]:
         same.setdefault((row["fingerprint"], row["bytes"]), []).append(row)

   extras = []
   for copies in same.values():
      copies.sort(key=lambda row: (not row["favorite"], -row["local"], row["taken"] or 0))
      extras += [row for row in copies[1:] if not row["favorite"]]

   return extras


def groups_of(rows):
   kept = [row for row in rows if not row["trashed"]]
   visible = [row for row in kept if not row["hidden"]]
   plain = [row for row in visible if not row["favorite"]]
   videos = [row for row in plain if row["kind"] == VIDEO]
   recordings = [row for row in videos if row["subtype"] == SCREEN_RECORDING]
   screenshots = [row for row in plain if row["kind"] != VIDEO and (row["screenshot"] or row["subtype"] == SCREENSHOT)]
   sources = {}
   already_grouped = {row["uuid"] for row in screenshots + recordings}
   for row in plain:
      is_from_elsewhere = row["source"] and row["source"] != "Camera"
      if is_from_elsewhere and row["uuid"] not in already_grouped:
         sources.setdefault(label(row["source"], 30), []).append(row)

   groups = {
      "videos over 500 MB": [row for row in videos if row["bytes"] > BIG_VIDEO],
      "videos under 2 seconds": [row for row in videos if (row["duration"] or 0) < SHORT_VIDEO_SECONDS and row not in recordings],
      "screen recordings": recordings,
      "screenshots": screenshots,
      "extra copies of the same picture": extra_copies(visible),
      "hidden, not looked at": [row for row in kept if row["hidden"]],
      "in Recently Deleted": [row for row in rows if row["trashed"]],
   }
   for source, found in sorted(sources.items(), key=lambda pair: -sum(row["bytes"] for row in pair[1]))[:4]:
      groups["saved from " + source] = found

   return groups


def totals(rows):
   return {"items": len(rows), "gb": round(sum(row["bytes"] for row in rows) / 1e9, 2), "gb_on_this_mac": round(sum(row["local"] for row in rows) / 1e9, 2)}


def dated(row):
   return time.strftime("%Y-%m-%d", time.localtime(row["taken"] + APPLE_EPOCH)) if row["taken"] is not None else None


def audit(library=LIBRARY):
   library = os.path.expanduser(library)
   rows = [row for row in rows_of(library) if not row["scope"]]
   stored = on_this_mac(library)
   for row in rows:
      row["local"] = stored.get(row["uuid"], 0)
      row["bytes"] = row["bytes"] or 0

   groups = [{"group": name, **totals(found)} for name, found in groups_of(rows).items() if found]
   visible = [row for row in rows if not row["trashed"] and not row["hidden"]]
   largest = sorted(visible, key=lambda row: -row["bytes"])[:ROWS]

   return {
      "status": "ok",
      "library": totals([row for row in rows if not row["trashed"]]),
      "groups": sorted(groups, key=lambda group: -group["gb"]),
      "largest": [{"name": label(row["name"] or "no name", 60), "taken": dated(row), **totals([row])} for row in largest],
      "note": NOTE,
   }
