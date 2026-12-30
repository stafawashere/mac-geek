"""Small jobs macOS does through its own tools: quitting and hiding apps, staying awake, pictures of the screen, settings pages and repairs."""
import ctypes
import json
import os
import plistlib
import re
import signal
import subprocess
import time

import actions
import apps
import files
import native
import observe
import screen
from store import Refusal

QUIT_SECONDS = 6
PAGE_SECONDS = 8
SLEEP_SECONDS = 4
KEY_RELEASE_SECONDS = 1
SETTINGS = "com.apple.systempreferences"
DISK_MAP = "local.mac-geek-disk"
CAFFEINATE = "/usr/bin/caffeinate"
PAGES = {
   "accessibility": "com.apple.preference.universalaccess",
   "battery": "com.apple.preference.battery",
   "bluetooth": "com.apple.BluetoothSettings",
   "displays": "com.apple.preference.displays",
   "dock": "com.apple.preference.dock",
   "focus": "com.apple.Focus-Settings.extension",
   "general": "com.apple.systempreferences.GeneralSettings",
   "keyboard": "com.apple.preference.keyboard",
   "login-items": "com.apple.LoginItems-Settings.extension",
   "network": "com.apple.preference.network",
   "notifications": "com.apple.preference.notifications",
   "printers": "com.apple.preference.printfax",
   "privacy": "com.apple.preference.security",
   "sound": "com.apple.preference.sound",
   "storage": "com.apple.settings.Storage",
   "time-machine": "com.apple.prefs.backup",
   "update": "com.apple.preferences.softwareupdate",
   "wifi": "com.apple.wifi-settings-extension",
}


PERMISSION = "com.apple.preference.security?Privacy_"
LISTS = {
   "screen": PERMISSION + "ScreenCapture",
   "camera": PERMISSION + "Camera",
   "microphone": PERMISSION + "Microphone",
   "accessibility": PERMISSION + "Accessibility",
   "login-items": PAGES["login-items"],
}
SIDEBAR = "Sidebar"
STAY_SECONDS = 1.5
LIST_SECONDS = 15


def open_apps():
   listed = sorted({app.name for app in apps.running() if app.has_windows}, key=str.casefold)

   return {"status": "ok", "count": len(listed), "apps": [screen.tidy(name) for name in listed]}


# Quitting


def quit_plan(app):
   found = apps.drivable(apps.find(app))
   if found.bundle == "com.apple.finder":
      raise Refusal("off_limits", "Finder has to stay open.")

   return {"app": found.name, "bundle": found.bundle, "process": found.process}


def ask_to_quit(plan, message="terminate"):
   pool = native.runtime.objc_autoreleasePoolPush()
   try:
      ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
      item = native.send(native.owner("NSRunningApplication"), "runningApplicationWithProcessIdentifier:", plan["process"], kinds=(ctypes.c_int,))
      if item:
         native.send(item, message, result=ctypes.c_bool)
   finally:
      native.runtime.objc_autoreleasePoolPop(pool)


def is_there(plan):
   return any(app.process == plan["process"] and app.bundle == plan["bundle"] for app in apps.running())


def quit_app(plan, by_force=False):
   """Ask the app to quit. An app with unsaved work asks the person, and that question is left to them."""
   ask_to_quit(plan, "forceTerminate" if by_force else "terminate")
   give_up = time.monotonic() + QUIT_SECONDS
   while time.monotonic() < give_up:
      if not is_there(plan):
         return {"status": "done", "quit": plan["app"]}

      time.sleep(0.05)

   return {"status": "not_verified", "reason": plan["app"] + " is still open. It may be asking about unsaved work, which the person answers."}


# Hiding


def hidden_plan(name, wanted):
   found = apps.drivable(apps.find(name))

   return {"app": found.name, "bundle": found.bundle, "before": found.is_hidden, "after": wanted}


def set_hidden(plan, run_id=""):
   if plan["before"] == plan["after"]:
      return {"status": "already_there", "app": plan["app"]}

   screen.require_access()

   return actions.perform("hidden", dict(plan), ("Hide " if plan["after"] else "Show ") + plan["app"], run_id)


def others(keep):
   """Every open app the person can see, except the ones to keep and the one that runs Claude."""
   kept = {apps.find(name).process for name in keep}
   plans = []
   for app in apps.running():
      is_candidate = app.has_windows and not app.is_hidden and app.process not in kept
      if is_candidate:
         try:
            apps.drivable(app)
         except Refusal:
            continue

         plans.append({"app": app.name, "bundle": app.bundle, "before": False, "after": True})

   return plans


def hide_all(plans, run_id=""):
   """An app that refuses to hide is named, and the rest still go."""
   left = []
   way_back = {}
   if plans and all(plan["before"] == plan["after"] for plan in plans):
      return {"status": "already_there", "apps": [plan["app"] for plan in plans]}

   for plan in plans:
      try:
         result = set_hidden(plan, run_id)
      except (Refusal, OSError) as error:
         if not way_back:
            raise

         result = actions.stopped(error)

      if "undo" in result:
         way_back = {"undo": "undo change=" + run_id}

      if result["status"] not in ("done", "already_there"):
         left.append(plan["app"])

   result = {"status": "not_verified" if left else "done", "hidden": len(plans) - len(left)}
   if left:
      result["reason"] = "These did not hide: " + ", ".join(left)

   return {**result, **way_back}


# Staying awake


def stay_awake(minutes, run_id=""):
   what = {"minutes": int(minutes), "process": None, "started": None}
   result = actions.perform("awake", what, "Keep the Mac awake for %d minutes" % int(minutes), run_id)

   return {**result, "until": time.strftime("%H:%M", time.localtime(time.time() + int(minutes) * 60))}


def started_at(process):
   """When a caffeinate we may have started began, or None when that number belongs to something else now."""
   try:
      line = observe.run("/bin/ps", "-o", "lstart=,comm=", "-p", str(process), accept=(0, 1)).strip()
   except observe.Unread as error:
      raise Refusal(error.status, "The running programs could not be read.") from None

   return line if line.endswith("caffeinate") else None


# The journal's side of hiding and staying awake


def side(kind, what):
   if kind == "hidden":
      found = apps.find(what["bundle"] or what["app"])
      return "after" if found.is_hidden == what["after"] else "before"

   if what["process"] is None:
      return "before"

   found = started_at(what["process"])

   return "before" if found is None else "after" if found == what["started"] else "other"


def write(kind, what, target):
   if kind == "hidden":
      write_hidden(what, target)
   elif target == "after":
      start_awake(what)
   elif side(kind, what) == "after":
      stop_awake(what)


def start_awake(what):
   command = [CAFFEINATE, "-d", "-i", "-t", str(what["minutes"] * 60)]
   started = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
   what["process"] = started.pid
   give_up = time.monotonic() + 2
   while time.monotonic() < give_up:
      what["started"] = started_at(started.pid)
      if what["started"]:
         return

      time.sleep(0.03)

   raise Refusal("failed", "macOS did not start the tool that keeps the Mac awake.")


def stop_awake(what):
   os.kill(what["process"], signal.SIGTERM)
   give_up = time.monotonic() + 2
   while started_at(what["process"]) and time.monotonic() < give_up:
      time.sleep(0.03)


def write_hidden(what, target):
   name = what["bundle"] or what["app"]
   found = apps.drivable(apps.find(name))
   native.set_attribute(native.application(found.process), "AXHidden", what[target])
   give_up = time.monotonic() + 2
   while apps.find(name).is_hidden != what[target] and time.monotonic() < give_up:
      time.sleep(0.05)


# Pictures


def may_capture():
   library = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
   library.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool

   return library.CGPreflightScreenCaptureAccess()


def screenshot(folder, run_id=""):
   if not may_capture():
      raise Refusal("denied", "macOS does not allow pictures of the screen. The person can allow it under Privacy & Security, Screen & System Audio Recording.")

   path = files.free_name(files.folder(folder), time.strftime("Screen %Y-%m-%d %H.%M.%S.png"))
   what = {"path": path, "source": "", "maker": "screen", "extra": None, "mark": None}

   return {**actions.perform("made", what, "Take a picture of the screen", run_id), "made": files.shown(path, 300)}


def picture_words(path):
   """The text in a picture file, read on this Mac."""
   import companion

   found = files.place(path)
   files.existing(found)
   level = companion.reading_level()
   answer = companion.call("image-words", found, level)
   rows = [screen.tidy(row["text"], 200) for row in answer["words"] if row["sure"] >= 0.3]

   return files.bounded({"status": "ok", "reading": level, "lines": rows[:100]}, len(rows) - 100)


# Settings pages


def open_page(page):
   """Open one page of System Settings. The person changes what is on it."""
   screen.require_access()
   try:
      observe.run("/usr/bin/open", "x-apple.systempreferences:" + PAGES[page])
   except observe.Unread as error:
      raise Refusal(error.status, "macOS could not open that page.") from None

   give_up = time.monotonic() + PAGE_SECONDS
   last = None
   while time.monotonic() < give_up:
      title = settings_title()
      if title and title == last:
         return {"status": "done", "page": page, "window": title}

      last = title
      time.sleep(0.4)

   return {"status": "not_verified", "reason": "System Settings did not show a page in time."}


def show_disk_map(folder):
   """Open a new Mac Geek Disk window with the map of one folder. The app only reads until the person changes something in it."""
   shown = files.folder(folder)
   return open_map("mac-geek-disk://map?folder=" + percent_encoded(shown), shown)


def show_disk_plan(folder, layout):
   """Show the folder as file-into-folders would leave it. The app draws the plan, and nothing moves."""
   rows = files.plan_into(folder, layout)
   shown = files.folder(folder)
   made = [path for path in sorted({os.path.dirname(row["to"]) for row in rows}) if files.details(path) is None]
   steps = [{"makeFolder": {"_0": path}} for path in made] + [{"move": {"from": row["from"], "to": row["to"]}} for row in rows]
   plan = json.dumps({"root": shown, "steps": steps}, ensure_ascii=False)
   drawn = "Planning, 1 change." if len(steps) == 1 else "Planning, %d changes." % len(steps)
   result = open_map("mac-geek-disk://plan?steps=" + percent_encoded(plan), shown, drawn)
   if result["status"] == "done":
      result.update(moves=len(rows), new_folders=len(made), next="Nothing has moved. When the person agrees, run file-into-folders with the same folder and layout. Then they close this window.")

   return result


def open_map(address, shown, text=""):
   """Open one more window of the app on this folder, and wait until it is there and says the text."""
   screen.require_access()
   before = map_windows(shown, text)
   try:
      observe.run("/usr/bin/open", "-b", DISK_MAP, address)
   except observe.Unread as error:
      if error.status == "timed_out":
         raise Refusal("timed_out", "Mac Geek Disk did not open in time.") from None

      raise Refusal("not_found", "Mac Geek Disk could not be opened, it may not be installed. The recipe folder-sizes gives the same sizes as a list.") from None

   give_up = time.monotonic() + PAGE_SECONDS
   while time.monotonic() < give_up:
      if map_windows(shown, text) > before:
         return {"status": "done", "app": "Mac Geek Disk", "folder": files.shown(shown, 200)}

      time.sleep(0.2)

   return {"status": "not_verified", "reason": "Mac Geek Disk did not show a window for that folder in time."}


def map_windows(folder, text=""):
   """How many Mac Geek Disk windows show this folder and, when a text is given, that text too."""
   try:
      tops = screen.roots(apps.find(DISK_MAP))
      opened = [native.attribute(top, "AXDocument") for top in tops if not text or says(top, text)]
   except (Refusal, native.Failure):
      return 0

   paths = [percent_decoded(address.partition("file://")[2]) for address in opened if address]

   return sum(os.path.exists(path) and os.path.samefile(path, folder) for path in paths)


def says(top, text):
   return any(text in str(value) for node in screen.walk([top]).nodes for value in (node.name, node.value) if value)


def percent_encoded(path):
   return re.sub(rb"[^A-Za-z0-9/._~-]", lambda found: b"%%%02X" % found[0][0], os.fsencode(path)).decode("ascii")


def percent_decoded(text):
   return os.fsdecode(re.sub(rb"%([0-9A-Fa-f]{2})", lambda found: bytes([int(found[1], 16)]), os.fsencode(text)))


def settings_list(page):
   """Read every row on one page of System Settings while it stays behind the other apps. Nothing on it is changed."""
   screen.require_access()
   was_open = any(app.bundle == SETTINGS for app in apps.running())
   before = page_before() if was_open else (None, [])
   try:
      observe.run("/usr/bin/open", "-g", "x-apple.systempreferences:" + LISTS[page])
   except observe.Unread as error:
      raise Refusal(error.status, "macOS could not open that page.") from None

   try:
      return {**settled_list(page, before), "page": page}
   finally:
      if not was_open:
         ask_to_quit({"process": apps.find(SETTINGS).process})


def page_before():
   title = settings_title()
   try:
      return title, rows_only(page_rows(title)[0])
   except Refusal:
      return title, []


def rows_only(lists):
   return [row for listed in lists for row in listed["rows"]]


def settled_list(page, before):
   """The page fills in while it opens, so its rows count once two readings agree. A title or rows that were there before may still belong to the old page, so they have to stay longer."""
   give_up = time.monotonic() + LIST_SECONDS
   last, since = None, 0
   while time.monotonic() < give_up:
      time.sleep(0.4)
      try:
         title = settings_title()
         lists, is_whole = page_rows(title)
      except Refusal as error:
         if error.status not in ("timed_out", "not_running", "gone"):
            raise

         continue

      if not lists or (title, lists) != last:
         last, since = (title, lists), time.monotonic()
         continue

      looks_old = title == before[0] or rows_only(lists) == before[1]
      is_maybe_old = looks_old and time.monotonic() - since < STAY_SECONDS
      if not is_maybe_old:
         return page_answer(page, title, lists, is_whole)

   raise Refusal("not_verified", "System Settings showed no list there in time. The page may be empty.")


def page_rows(title):
   """The lists of the page that is open and the switches outside them. Also whether all of it was read."""
   app = apps.find(SETTINGS)
   lists, following, _, is_cut, _ = screen.read_lists(app, (), 1)
   kept = [{**row, "list": title if row["list"] in screen.LIST_ROLES else row["list"]} for row in lists if row["list"] != SIDEBAR]
   around = screen.read(app, closed=screen.LIST_ROLES)
   kept += screen.switch_lists(around.nodes, title)

   return kept, not (following or is_cut or around.is_cut)


def page_answer(page, title, lists, is_whole):
   missing = [] if is_whole else ["part of the page that did not answer in time"]
   has_switches = page != "login-items"
   if has_switches and any(not row.endswith("]") for listed in lists for row in listed["rows"]):
      missing.append("which rows are on, because this page does not show it in its list")

   return {"status": "partial" if missing else "ok", "window": title, "lists": lists, **({"missing": missing} if missing else {})}


def settings_title():
   try:
      return next((screen.read_node(top, None, 0)[0].name for top in screen.roots(apps.find(SETTINGS))), None)
   except (Refusal, native.Failure):
      return None


# Repairs


def forget_names():
   """Make macOS look up web addresses again."""
   return tool("/usr/bin/dscacheutil", "-flushcache")


def fresh_previews():
   return tool("/usr/bin/qlmanage", "-r")


def tool(*command):
   try:
      observe.run(*command)
   except observe.Unread as error:
      raise Refusal("failed" if error.status == "unavailable" else error.status, "macOS could not do that.") from None

   return {"status": "done", "proof": "The tool ended without an error. macOS gives no other way to check this."}


def print_queue():
   try:
      rows = observe.run("/usr/bin/lpstat", "-o").splitlines()
   except observe.Unread as error:
      raise Refusal(error.status, "The print queue could not be read.") from None

   return {"status": "ok", "count": len(rows), "waiting": [row.split()[0] for row in rows if row.split()]}


# System extensions and the internet

EXTENSION_PAGE = re.compile(r"> ([^>']+)' to modify")
EXTENSION_STATES = {"activated enabled": "on", "activated disabled": "off", "activated waiting for user": "waits to be allowed", "terminated waiting to uninstall on reboot": "goes away with the next restart"}
TO_REMOVE = "These steps need the person's password. Open the recipe open-settings-page with page=login-items, go to the page named here, and choose Delete Extension in the menu of its row."
SPEED_SECONDS = 6


def system_extensions():
   """Network filters, drivers and cameras that apps put into macOS, which can stay after the app is gone."""
   try:
      lines = observe.run("/usr/bin/systemextensionsctl", "list").splitlines()
   except observe.Unread as error:
      raise Refusal(error.status, "macOS did not list the system extensions.") from None

   told = next((re.fullmatch(r"(\d+) extension\(s\)", line.strip()) for line in lines if "extension(s)" in line), None)
   if not told:
      raise Refusal("unavailable", "macOS listed the system extensions in a form mac-geek does not know.")

   page, rows = "unknown", []
   for line in lines:
      header = EXTENSION_PAGE.search(line)
      if line.startswith("--- "):
         page = observe.label(header.group(1)) if header else "unknown"

      fields = line.split("\t")
      state = re.fullmatch(r"\[(.+)\]", fields[-1].strip())
      if len(fields) == 6 and state and fields[0] != "enabled":
         bundle = fields[3].partition(" (")[0]
         rows.append({"name": observe.label(fields[4]) or observe.label(bundle), "id": observe.label(bundle, 80), "page": page, "state": EXTENSION_STATES.get(state.group(1), observe.label(state.group(1)))})

   is_whole = len(rows) == int(told.group(1))
   result = {"status": "ok" if is_whole else "partial", "count": int(told.group(1)), "extensions": rows}
   if not is_whole:
      result["missing"] = ["extensions macOS listed in a form mac-geek could not read"]

   return {**result, "to_remove": TO_REMOVE} if rows else result


def internet_speed():
   """Apple's own test. It says how much it moved, because that can cost money on a phone's connection."""
   try:
      found = json.loads(observe.run("/usr/bin/networkQuality", "-c", "-s", "-M", str(SPEED_SECONDS), seconds=SPEED_SECONDS + 14))
      down, up = found["dl_throughput"], found["ul_throughput"]
      moved = found["dl_bytes_transferred"] + found["ul_bytes_transferred"]
      answer = found["base_rtt"]
      is_measured = all(isinstance(value, (int, float)) for value in (down, up, moved, answer)) and down > 0 and up > 0
   except observe.Unread as error:
      raise Refusal(error.status, "The speed test did not finish. Without an internet connection it cannot start.") from None
   except (ValueError, KeyError, TypeError):
      is_measured = False

   if not is_measured:
      raise Refusal("unavailable", "The speed test gave no numbers.")

   return {"status": "ok", "down_mbps": round(down / 1e6, 1), "up_mbps": round(up / 1e6, 1), "answer_ms": round(answer), "moved_mb": round(moved / 1e6), "covers": "This Mac to Apple's servers just now. One slow site or app can have its own cause."}


def clear_queue(waiting):
   """Cancel exactly the jobs the person saw."""
   for job in waiting:
      try:
         observe.run("/usr/bin/cancel", job)
      except observe.Unread:
         continue

   left = set(print_queue()["waiting"]) & set(waiting)

   return {"status": "not_verified" if left else "done", "cancelled": len(waiting) - len(left)}


# Removing an app


HELPERS_STAY = "This app has helpers that macOS runs in the background, and they may stay behind. The app's own uninstaller, if it has one, removes them."
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)+")
HOST_FILE = re.compile(r"(.+)\.[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\.plist")
WINDOW_KEY = re.compile(r"[0-9A-Fa-f-]{36}")
LEFT_SHOWN = 30
PLACES = (
   ("Containers", ""), ("Application Support", ""), ("Caches", ""), ("Logs", ""), ("Preferences", ".plist"),
   ("HTTPStorages", ""), ("WebKit", ""), ("Application Scripts", ""),
)


def applications():
   return os.path.realpath(os.environ.get("MAC_GEEK_APPLICATIONS") or "/Applications")


def installed(app):
   """Where one app is and what it calls itself. Apps from Apple are refused."""
   name = app if app.endswith(".app") else app + ".app"
   if "/" in name or name.startswith("."):
      raise Refusal("refused", "Give the app's name, not a path.")

   path = os.path.join(applications(), name)
   files.existing(path)
   if os.path.islink(path) or not os.path.isdir(path):
      raise Refusal("off_limits", "That app belongs to macOS or lives somewhere else, so it was left alone.")

   bundle = identifier(path)
   if not bundle or bundle.casefold().startswith("com.apple."):
      raise Refusal("off_limits", "That app came with macOS or does not say what it is, so it was left alone.")

   return path, bundle


def system_parts(path):
   """The kinds of system parts an app carries. One that a separate installer added does not show here."""
   try:
      return set(os.listdir(os.path.join(path, "Contents", "Library")))
   except FileNotFoundError:
      return set()
   except PermissionError:
      raise files.denied(path) from None


def is_open(bundle):
   """An app counts as open while any of its helpers runs."""
   wanted = bundle.casefold()

   return any(one.bundle.casefold() == wanted or one.bundle.casefold().startswith(wanted + ".") for one in apps.running())


def refuse_open(name, bundle):
   if is_open(bundle):
      raise Refusal("still_open", screen.tidy(name) + " or one of its helpers is open. Quit it first.")


def removal(app):
   """The move to the Trash for one app, and what the person should know about what stays."""
   path, bundle = installed(app)
   parts = system_parts(path)
   if "SystemExtensions" in parts:
      raise Refusal("off_limits", "This app adds a part to macOS itself. Use the app's own uninstaller, so that part goes too.")

   refuse_open(app, bundle)
   notes = leftovers(path, bundle)
   if parts & {"LaunchDaemons", "LaunchServices"}:
      notes["helpers_stay"] = HELPERS_STAY

   return files.to_trash_unchecked(path), notes


def identifier(path):
   try:
      with open(os.path.join(path, "Contents", "Info.plist"), "rb") as saved:
         return str(plistlib.load(saved).get("CFBundleIdentifier") or "")
   except PermissionError:
      raise files.denied(path) from None
   except (OSError, ValueError, plistlib.InvalidFileException):
      return ""


def names_of(path, bundle):
   """The app's own identifier and those of the extensions inside it."""
   folder = os.path.join(path, "Contents", "PlugIns")
   try:
      inside = [identifier(os.path.join(folder, name)) for name in sorted(os.listdir(folder)) if name.endswith(".appex")]
   except FileNotFoundError:
      inside = []
   except PermissionError:
      raise files.denied(path) from None

   return [name for name in dict.fromkeys([bundle, *inside]) if (name == bundle or name.startswith(bundle + ".")) and IDENTIFIER.fullmatch(name)]


def leftovers(path, bundle):
   """What Library keeps under exactly the app's names. It is listed and never touched."""
   library = os.path.join(files.home(), "Library")
   names = names_of(path, bundle)
   found, unread = [], []
   for name in names:
      for place, ending in PLACES:
         try:
            os.lstat(os.path.join(library, place, name + ending))
            found.append("~/Library/" + place + "/" + name + ending)
         except FileNotFoundError:
            continue
         except OSError:
            unread.append("~/Library/" + place)

   for place, reader in (("settings for this Mac only", settings_of_this_mac), ("saved windows", saved_windows)):
      try:
         found += reader(library, names)
      except observe.Unread:
         unread.append(place)

   notes = {"stays_in_library": found[:LEFT_SHOWN]}
   if len(found) > LEFT_SHOWN:
      notes["more_in_library"] = len(found) - LEFT_SHOWN

   if unread or not names:
      notes["not_checked"] = list(dict.fromkeys(unread)) or ["Library"]

   return notes


def settings_of_this_mac(library, names):
   """These file names end in the hardware's own number, which is not shown."""
   try:
      listed = os.listdir(os.path.join(library, "Preferences", "ByHost"))
   except FileNotFoundError:
      return []
   except OSError:
      raise observe.Unread("denied") from None

   held = {match.group(1) for match in map(HOST_FILE.fullmatch, listed) if match}

   return ["~/Library/Preferences/ByHost/" + name + ".<this Mac>.plist" for name in names if name in held]


def saved_windows(library, names):
   """macOS 27 keeps these under random names, and a list next to them says which app each one is for."""
   old = os.path.join(library, "Saved Application State")
   found = ["~/Library/Saved Application State/" + name + ".savedState" for name in names if os.path.lexists(os.path.join(old, name + ".savedState"))]
   folder, listed = window_list(os.path.join(library, "Daemon Containers"))
   if folder is None:
      if not os.path.isdir(old):
         raise observe.Unread("unavailable")

      return found

   for name, key in listed:
      if name in names and os.path.lexists(os.path.join(folder, key + ".savedState")):
         found.append("~/Library/Daemon Containers: saved windows of " + name)

   return found


def window_list(containers):
   """The folder with the saved windows and its (app, random name) pairs, or None when this macOS has no such list."""
   try:
      holders = os.listdir(containers)
   except FileNotFoundError:
      return None, []
   except OSError:
      raise observe.Unread("denied") from None

   for holder in holders:
      folder = os.path.join(containers, holder, "Data", "Library", "Saved Application State")
      try:
         with open(os.path.join(folder, "ApplicationMapping.plist"), "rb") as saved:
            rows = plistlib.load(saved)
      except (FileNotFoundError, NotADirectoryError):
         continue
      except OSError:
         raise observe.Unread("denied") from None
      except (ValueError, plistlib.InvalidFileException):
         raise observe.Unread("unavailable") from None

      return folder, window_pairs(rows)

   return None, []


def window_pairs(rows):
   is_paired = isinstance(rows, list) and len(rows) % 2 == 0
   if not is_paired:
      raise observe.Unread("unavailable")

   pairs = []
   for told, key in zip(rows[::2], rows[1::2]):
      name = None
      for kind, field in (("protected", "signingIdentifier"), ("unprotected", "bundleIdentifier")):
         details = told.get(kind) if isinstance(told, dict) else None
         name = name or (details.get(field) if isinstance(details, dict) else None)

      if not (isinstance(name, str) and isinstance(key, str) and WINDOW_KEY.fullmatch(key)):
         raise observe.Unread("unavailable")

      pairs.append((name, key))

   return pairs


# Locking the screen


def display_asleep():
   library = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
   library.CGMainDisplayID.restype = ctypes.c_uint32
   library.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]

   return bool(library.CGDisplayIsAsleep(library.CGMainDisplayID()))


def session_locked():
   graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
   foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
   graphics.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
   foundation.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
   foundation.CFStringCreateWithCString.restype = ctypes.c_void_p
   foundation.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
   foundation.CFDictionaryGetValue.restype = ctypes.c_void_p
   foundation.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
   foundation.CFBooleanGetValue.restype = ctypes.c_ubyte
   foundation.CFRelease.argtypes = [ctypes.c_void_p]

   session = graphics.CGSessionCopyCurrentDictionary()
   if not session:
      return False

   name = foundation.CFStringCreateWithCString(None, b"CGSSessionScreenIsLocked", 0x08000100)
   value = foundation.CFDictionaryGetValue(session, name)
   is_locked = bool(value) and bool(foundation.CFBooleanGetValue(value))
   foundation.CFRelease(name)
   foundation.CFRelease(session)

   return is_locked


def lock_delay():
   """Seconds between the screen going dark and a password being needed, "off", or None when it could not be read."""
   from diagnosis import security

   try:
      return security.screen_lock()["screen_lock_delay_seconds"]
   except observe.Unread:
      return None


def lock_screen():
   delay = lock_delay()
   # Letting go of Return wakes a screen that has just gone dark.
   time.sleep(KEY_RELEASE_SECONDS)
   tool("/usr/bin/pmset", "displaysleepnow")
   give_up = time.monotonic() + SLEEP_SECONDS
   while not (display_asleep() or session_locked()) and time.monotonic() < give_up:
      time.sleep(0.1)

   if session_locked():
      return {"status": "done", "screen": "off" if display_asleep() else "on again", "lock": "The Mac is locked. A password is needed to come back."}

   if not display_asleep():
      return {"status": "not_verified", "reason": "The screen is on and the Mac is not locked. A key or the trackpad may have woken it. Control-Command-Q locks it at once."}

   if delay == 0:
      return {"status": "done", "screen": "off", "lock": "A password is needed to come back."}

   if delay == "off":
      lock = "The Mac does not lock. It asks for no password when the screen comes back."
   elif delay is None:
      lock = "It could not be read when the Mac asks for a password."
   else:
      lock = "The Mac locks only after %d seconds. Until then no password is asked." % delay

   return {"status": "partial", "screen": "off", "lock": lock}


# Sound devices


def list_sound_devices():
   from readings import audio

   return audio.listing()


def set_sound_device(direction, device, run_id=""):
   from readings import audio

   found = audio.picked(direction, device)
   if found["in_use"]:
      return {"status": "already_there", direction: found["name"]}

   if found["before"] is None:
      raise Refusal("nothing_to_do", "No device is in use now, so there would be nothing to go back to.")

   what = {"direction": direction, "before": found["before"], "after": found["uid"]}
   result = actions.perform("sound", what, "Use " + found["name"] + " for sound " + direction, run_id)

   return {**result, direction: found["name"]}
