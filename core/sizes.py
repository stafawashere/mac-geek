"""How much room each thing in one folder takes, and which build folders inside it could be made again. Nothing is changed."""
import json
import os
import time

import files
import observe
from diagnosis import folders
from diagnosis.shared import MEASURE_FROM, shared

ROWS = 15
FREE_SECONDS = 12
FREE_NOTE = "frees_at_least_gb is less than gb because the rest is shared with copies on this disk, inside this folder or outside it."
FREE_CUT_SHORT = "cut short, so a row without frees_at_least_gb may still share its room with other copies"
BUILD_ROWS = 8
LIST_SECONDS = 30
SCAN_SECONDS = 20
SCANNER = "~/.local/bin/mac-geek-disk"
BUILD_SECONDS = 15
FIND_SECONDS = 8
BUILD_FOLDERS = {"node_modules": "package.json", "DerivedData": None, "target": "Cargo.toml", ".build": "Package.swift"}
ENVIRONMENT_MARK = "pyvenv.cfg"
NAME_LENGTH = 100


def gigabytes(size):
   """Two decimals, because most folders in one place are far below a gigabyte."""
   return round(size / 1e9, 2)


def shortened(path, limit=NAME_LENGTH):
   """Cut in the middle, because the end of a path is what tells two folders apart."""
   name = files.shown(path, 4096)
   if len(name) <= limit:
      return name

   kept = limit - 3

   return name[: kept // 2] + "..." + name[-(kept - kept // 2) :]


def is_build_folder(entry, parent):
   if entry.name in BUILD_FOLDERS:
      needed = BUILD_FOLDERS[entry.name]

      return needed is None or os.path.isfile(os.path.join(parent, needed))

   return entry.name in (".venv", "venv") and os.path.isfile(os.path.join(entry.path, ENVIRONMENT_MARK))


def build_folders(parent):
   """Folders a tool made and can make again. Also whether every folder was looked at."""
   give_up = time.monotonic() + FIND_SECONDS
   waiting, found, is_whole = [parent], [], True
   while waiting:
      current = waiting.pop()
      if time.monotonic() > give_up:
         return found, False

      try:
         with os.scandir(current) as entries:
            inside = [entry for entry in entries if entry.is_dir(follow_symlinks=False)]
      except OSError:
         is_whole = False
         continue

      for entry in inside:
         is_library = current == files.home() and entry.name == "Library"
         is_skipped = is_library or entry.name.startswith(".") or entry.name.lower().endswith(files.PACKAGES)
         if is_build_folder(entry, current):
            found.append(entry.path)
         elif not is_skipped:
            waiting.append(entry.path)

   return found, is_whole


def row(path, parent, size, state):
   entry = {"name": shortened(os.path.relpath(path, parent)), "gb": gigabytes(size)}
   if state != "whole":
      entry["at_least"] = True

   return entry


def scanned(parent):
   """Sizes by folder name from the scanner of Mac Geek Disk, where it is installed. It leaves out a folder it could not read whole."""
   program = os.path.expanduser(SCANNER)
   if not os.access(program, os.X_OK):
      return {}

   try:
      found = json.loads(observe.run(program, "sizes", parent, seconds=SCAN_SECONDS, locale="en_US.UTF-8"))
   except (observe.Unread, ValueError):
      return {}

   is_table = isinstance(found, dict) and all(type(size) is int for size in found.values())

   return found if is_table else {}


def measured_here(parent):
   inside, loose, unread = [], {}, []
   try:
      with os.scandir(parent) as entries:
         for entry in entries:
            if entry.is_dir(follow_symlinks=False):
               inside.append(entry.path)
               continue

            try:
               loose[entry.path] = (entry.stat(follow_symlinks=False).st_blocks * 512, "whole")
            except OSError:
               unread.append(entry.path)
   except PermissionError:
      raise files.denied(parent) from None

   until = time.monotonic() + LIST_SECONDS
   known = scanned(parent) if inside else {}
   whole = {path: (known[os.path.basename(path)], "whole") for path in inside if os.path.basename(path) in known}
   left = [path for path in inside if path not in whole]

   return {**loose, **whole, **folders.measure_all(left, until - time.monotonic())}, unread


def freed_field(path, alone):
   return {"frees_at_least_gb": gigabytes(alone[path])} if path in alone else {}


def rebuildable(parent, done):
   found, is_whole = build_folders(parent)
   measured = folders.measure_all(found, BUILD_SECONDS)
   busy = folders.running_from(found)
   until = time.monotonic() + FREE_SECONDS
   alone, is_checked = shared({item: size for item, (size, state) in measured.items() if state == "whole"}, until, done)
   rows, free_total = [], 0
   for item, (size, state) in sorted(measured.items(), key=lambda pair: -pair[1][0]):
      is_busy = busy is not None and item in busy
      if not is_busy:
         free_total += alone.get(item, size)

      if len(rows) < BUILD_ROWS:
         rows.append({**row(item, parent, size, state), **freed_field(item, alone), **({"in_use": True} if is_busy else {})})

   result = {"build_folders": rows, "build_folders_gb": gigabytes(free_total)}
   if len(measured) > len(rows):
      result["build_folders_left_out"] = len(measured) - len(rows)

   if not is_whole:
      result["build_folders_search"] = "cut short, so there may be more"

   if not is_checked:
      result["shared_check"] = FREE_CUT_SHORT

   if rows:
      seen = "Quit whatever uses one marked in_use first. Some programs do not show which folder they use, so quit dev servers too."
      advice = seen if busy is not None else "Whether a running program uses one was not checked."
      result["build_folders_note"] = "A build folder is made again by the next build, which is slow. " + advice

   return result


def folder_sizes(path):
   parent = files.folder(path)
   measured, unread = measured_here(parent)
   ranked = sorted(measured.items(), key=lambda item: -item[1][0])
   not_whole = unread + [item for item, (_, state) in ranked if state != "whole"]
   total = sum(size for size, _ in measured.values())
   done = {}
   build = rebuildable(parent, done)
   large = {item: size for item, (size, state) in ranked[:ROWS] if state == "whole" and size >= MEASURE_FROM}
   alone, is_checked = shared(large, time.monotonic() + FREE_SECONDS, done)
   items = [{**row(item, parent, size, state), **freed_field(item, alone)} for item, (size, state) in ranked[:ROWS]]
   result = {"status": "partial" if not_whole else "ok", "folder": shortened(parent, 200), "total_gb": gigabytes(total), "items": items}
   if len(ranked) > ROWS:
      result["left_out"] = len(ranked) - ROWS
      result["left_out_gb"] = gigabytes(sum(size for _, (size, _) in ranked[ROWS:]))

   if not_whole:
      result["missing"] = [shortened(os.path.basename(item), 60) for item in not_whole[:6]]
      result["missing_count"] = len(not_whole)
      result["total_at_least"] = True

   result.update(build)
   if not is_checked:
      result["shared_check"] = FREE_CUT_SHORT
   has_shared = any("frees_at_least_gb" in entry for entry in result["items"] + result["build_folders"])
   if has_shared:
      result["shared_note"] = FREE_NOTE

   return result
