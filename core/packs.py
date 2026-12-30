"""Apps asked through their own scripting dictionary. The scripts are fixed files, and what the person typed is only ever an argument."""
import collections
import ctypes
import hashlib
import html
import json
import os
import re
import secrets
import time

import actions
import apps
from observe import Unread, run
from store import Refusal, Store

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "packs")
SECONDS = 25
SETTLE_SECONDS = 1.5
LOAD_SECONDS = 5
FIELD, ROW = "\x1f", "\x1e"
SHOWN = 25
BODY_LIMIT = 100000
TEXTS_LIMIT = 400000
EXACT_MARKUP = re.compile(r'</?(?:div|b|i|u|strike|ol|li)>|<br>|<a href="[^"<>]*">|</a>')
TEXT_LIMIT = 3000
SYSTEM_EVENTS = ("System Events", "com.apple.systemevents")
APPS = {
   "finder": ("Finder", "com.apple.finder"),
   "safari": ("Safari", "com.apple.Safari"),
   "notes": ("Notes", "com.apple.Notes"),
   "reminders": ("Reminders", "com.apple.reminders"),
   "calendar": ("Calendar", "com.apple.iCal"),
   "mail": ("Mail", "com.apple.mail"),
   "messages": ("Messages", "com.apple.MobileSMS"),
   "music": ("Music", "com.apple.Music"),
   "photos": ("Photos", "com.apple.Photos"),
   "terminal": ("Terminal", "com.apple.Terminal"),
   "contacts": ("Contacts", "com.apple.AddressBook"),
   "spotify": ("Spotify", "com.spotify.client"),
}
# Apps that do not come with macOS
OPTIONAL = ("spotify",)

Read = collections.namedtuple("Read", "pack verb fields counted")
READS = {
   "finder-selection": Read("finder", "selection", ("path",), False),
   "finder-windows": Read("finder", "windows", ("window", "folder"), False),
   "finder-disks": Read("finder", "disks", ("disk", "ejectable"), False),
   "safari-tabs": Read("safari", "tabs", ("window", "title", "address"), False),
   "safari-page": Read("safari", "page", ("title", "address", "text"), False),
   "notes-find": Read("notes", "find", ("note", "id", "changed"), True),
   "notes-read": Read("notes", "read", ("note", "text"), False),
   "reminders-open": Read("reminders", "open", ("reminder", "due"), True),
   "calendar-events": Read("calendar", "events", ("event", "starts", "ends", "calendar"), False),
   "mail-unread": Read("mail", "unread", ("subject", "from", "received"), True),
   "mail-find": Read("mail", "find", ("subject", "from", "received"), True),
   "messages-chats": Read("messages", "chats", ("chat", "people"), False),
   "music-now": Read("music", "now", ("state", "song", "artist", "album"), False),
   "music-playlists": Read("music", "playlists", ("playlist",), False),
   "photos-albums": Read("photos", "albums", ("album", "items"), False),
   "photos-find": Read("photos", "find", ("file", "taken"), True),
   "terminal-tabs": Read("terminal", "tabs", ("window", "busy", "programs"), False),
   "spotify-now": Read("spotify", "now", ("state", "song", "artist", "album"), False),
   "contacts-find": Read("contacts", "find", ("name", "phones", "emails"), True),
   "volume": Read("system", "volume-get", ("volume",), False),
}
VALUES = {"volume": ("system", "volume"), "mute": ("system", "mute"), "dark-mode": ("system", "dark"), "music-playing": ("music", "playing"), "music-shuffle": ("music", "shuffle"), "music-repeat": ("music", "repeat"), "spotify-playing": ("spotify", "playing")}
PLACES = {"list": ("reminders", "lists"), "folder": ("notes", "folders")}
GOES_IN = {"reminder": ("list", 1), "note": ("folder", 2)}
EDITS = {"complete": "reminders", "append": "notes"}
ITEMS = {"list": "reminders", "note": "notes", "reminder": "reminders", "event": "calendar", "draft": "mail", "tab": "safari"}
ACTS = {
   "finder-reveal": ("finder", "reveal"),
   "music-skip": ("music", "skip"),
   "music-play-list": ("music", "play-list"),
   "spotify-skip": ("spotify", "skip"),
   "photos-export": ("photos", "export"),
   "messages-send": ("messages", "send"),
}
FINAL_ACTS = ("messages-send",)
ANSWER_SECONDS = 3
NUMBERS = {
   "(-1743)": ("denied", "macOS does not allow this app to be controlled. The person can allow it under Privacy & Security, Automation."),
   "(-1744)": ("denied", "macOS still has to ask the person whether this app may be controlled."),
   "(-1712)": ("timed_out", "The app did not answer in time. It may be waiting for a permission prompt that only the person can answer."),
   "(-600)": ("not_running", "The app is not open."),
   "(-1728)": ("not_found", "The app has nothing like that."),
   "(9001)": ("not_found", "The app has nothing with that name."),
   "(9002)": ("ambiguous", "More than one thing has that name."),
   "(9003)": ("off_limits", "That note is locked. Only the person can open it."),
   "(9004)": ("conflict", "That list has reminders in it now, so it was kept."),
}


class Descriptor(ctypes.Structure):
   _pack_ = 2
   _fields_ = [("kind", ctypes.c_uint32), ("handle", ctypes.c_void_p)]


def number_of(word):
   return int.from_bytes(word.encode(), "big")


def permission(bundle):
   """Whether macOS lets us control an app, asked without showing its prompt. macOS waits without end for an app that hangs, so the asking is left behind then."""
   import threading

   answer = []
   asking = threading.Thread(target=lambda: answer.append(ask_macos(bundle)), daemon=True)
   asking.start()
   asking.join(ANSWER_SECONDS)

   return answer[0] if answer else "no_answer"


def ask_macos(bundle):
   services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
   services.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(Descriptor)]
   services.AEDeterminePermissionToAutomateTarget.argtypes = [ctypes.POINTER(Descriptor), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_ubyte]
   target, name = Descriptor(), bundle.encode()
   services.AECreateDesc(number_of("bund"), name, len(name), ctypes.byref(target))
   code = services.AEDeterminePermissionToAutomateTarget(ctypes.byref(target), number_of("****"), number_of("****"), 0)
   services.AEDisposeDesc(ctypes.byref(target))

   return {0: "allowed", -1744: "not_asked", -1743: "denied", -600: "not_running"}.get(code, "unknown")


def is_installed(bundle):
   services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
   foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
   foundation.CFStringCreateWithCString.restype = ctypes.c_void_p
   foundation.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
   foundation.CFRelease.argtypes = [ctypes.c_void_p]
   services.LSCopyApplicationURLsForBundleIdentifier.restype = ctypes.c_void_p
   services.LSCopyApplicationURLsForBundleIdentifier.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
   name = foundation.CFStringCreateWithCString(None, bundle.encode(), 0x08000100)
   found = services.LSCopyApplicationURLsForBundleIdentifier(name, None)
   foundation.CFRelease(name)
   if found:
      foundation.CFRelease(found)

   return bool(found)


def app_of(pack, verb=""):
   return SYSTEM_EVENTS if verb.startswith("dark") else APPS.get(pack)


def prepare(pack, verb="", can_open=True):
   """Say whether macOS will still have to ask the person. It only knows that for an open app, so a closed one is opened when that is allowed."""
   app = app_of(pack, verb)
   if app is None:
      return "allowed"

   is_absent = pack in OPTIONAL and not is_installed(app[1])
   if is_absent:
      raise Refusal("not_found", app[0] + " is not installed on this Mac.")

   found = permission(app[1])
   if found == "not_running" and can_open and app is not SYSTEM_EVENTS:
      apps.open_app(app[1])
      found = permission(app[1])

   if found == "no_answer":
      raise Refusal("timed_out", app[0] + " is not answering. Quit it, open it again and try once more.")

   if found == "denied":
      raise Refusal("denied", "macOS does not allow Claude to control " + app[0] + ". The person can allow it under Privacy & Security, Automation.")

   return found


def script(pack, verb, *arguments):
   """Run one fixed script and return its rows of fields."""
   try:
      answer = run("/usr/bin/osascript", os.path.join(folder(), pack + ".applescript"), verb, *map(str, arguments), seconds=SECONDS)
   except Unread as error:
      if error.status == "timed_out":
         raise Refusal(*NUMBERS["(-1712)"]) from None

      for mark, (status, reason) in NUMBERS.items():
         if mark in error.detail:
            raise Refusal(status, reason) from None

      raise Refusal("failed", "The app answered with an error, so nothing is known about the result.") from None

   rows = answer.rstrip("\n").split(ROW)

   return [row.split(FIELD) for row in rows[:-1]]


def folder():
   return os.environ.get("MAC_GEEK_PACKS") or FOLDER


def tidy(name, value):
   """One field as plain data."""
   limit = TEXT_LIMIT if name == "text" else 200
   kept = "".join(letter if letter.isprintable() or letter == "\n" else " " for letter in value)

   return kept if len(kept) <= limit else kept[: limit - 3] + "..."


def read(name, *arguments):
   wanted = READS[name]
   if name == "reminders-open" and arguments:
      arguments = (find_place("list", arguments[0]),)

   rows = script(wanted.pack, wanted.verb, *arguments)
   total = int(rows.pop(0)[0]) if wanted.counted else len(rows)
   listed = [{field: tidy(field, value) for field, value in zip(wanted.fields, row)} for row in rows[:SHOWN]]
   result = {"status": "ok", "count": total, "items": listed}
   if total > len(listed):
      result["left_out"] = total - len(listed)

   return result


def act(name, *arguments):
   pack, verb = ACTS[name]
   rows = script(pack, verb, *arguments)
   if not rows:
      return {"status": "not_verified", "reason": "The app took the request but gave nothing to check it by."}

   return {"status": "done", "answer": [tidy("", value) for value in rows[0]]}


# The journal's side of apps


def set_value(name, wanted, run_id=""):
   pack, verb = VALUES[name]
   before = script(pack, verb + "-get")[0][0]
   if before == str(wanted):
      return {"status": "already_there", name: before}

   what = {"value": name, "before": before, "after": str(wanted)}

   return {**actions.perform("scripted", what, "Set " + name + " to " + str(wanted), run_id), "was": before}


def make_item(name, *arguments, run_id=""):
   is_web = re.fullmatch(r"https?://[^\s/]+(/\S*)?", str(arguments[0])) is not None
   if name == "tab" and not is_web:
      raise Refusal("refused", "Give a web address that starts with https://.")

   listed = [str(argument) for argument in arguments]
   if name == "note":
      listed[1] = html.escape(listed[1], quote=False).replace("\n", "<br>")

   if name == "list" and any(row[0].casefold() == listed[0].casefold() for row in script(*PLACES["list"])):
      return {"status": "already_there", "list": listed[0]}

   place, position = GOES_IN.get(name, ("", 0))
   mark = place + "="
   is_placed = bool(place) and len(listed) > position and listed[position].startswith(mark)
   if is_placed:
      listed[position] = mark + find_place(place, listed[position][len(mark):])

   what = {"item": name, "arguments": listed, "key": None, "seen": None}

   return actions.perform("scripted", what, "Make a " + name + " in " + APPS[ITEMS[name]][0], run_id)


def find_place(kind, wanted):
   """The id of the one list or folder with this name."""
   rows = script(*PLACES[kind])
   found = [key for name, key in rows if name.casefold() == str(wanted).casefold()]
   if not found:
      names = ", ".join(tidy("", name) for name, _ in rows[:SHOWN])
      raise Refusal("not_found", "There is no " + kind + " with that name. The " + kind + "s are: " + names + ".")

   if len(found) > 1:
      raise Refusal("ambiguous", "More than one " + kind + " has that name, so none was picked.")

   return found[0]


def edit_item(edit, *arguments, run_id=""):
   change_it = complete_reminder if edit == "complete" else add_to_note

   return change_it(*arguments, run_id=run_id)


def is_due_then(due, parts):
   if not parts:
      return True

   year, month, day, hour, minute = map(int, parts)
   wanted = "%04d-%02d-%02d" % (year, month, day)
   if hour or minute:
      wanted += "T%02d:%02d" % (hour, minute)

   return due.startswith(wanted)


def complete_reminder(title, *narrowing, run_id=""):
   narrowing = [str(part) for part in narrowing]
   in_list = None
   if narrowing and narrowing[0].startswith("list="):
      in_list = narrowing.pop(0)[len("list="):]
      find_place("list", in_list)

   found = []
   for key, name, list_name, due in script("reminders", "reminder-named", title):
      is_titled = name.casefold() == str(title).casefold()
      is_listed = in_list is None or list_name.casefold() == in_list.casefold()
      if is_titled and is_listed and is_due_then(due, narrowing):
         found.append((key, list_name, due))

   if not found:
      raise Refusal("not_found", "No open reminder has that title, list and due time.")

   if len(found) > 1:
      choices = [{"list": tidy("", list_name), "due": due or "none"} for _, list_name, due in found[:SHOWN]]

      return {"status": "ambiguous", "reason": "More than one open reminder has that title. Nothing changed. Ask which one, then give list or due.", "choices": choices}

   return actions.perform("scripted", {"done": found[0][0]}, "Complete a reminder in Reminders", run_id)


def add_to_note(title, text, run_id=""):
   rows = [row for row in script("notes", "note-named", title) if row[1].casefold() == str(title).casefold()]
   if not rows:
      raise Refusal("not_found", "There is no note with that title.")

   if len(rows) > 1:
      raise Refusal("ambiguous", "More than one note has that title, so none was changed.")

   key, _, locked, shared, attached = rows[0]
   if locked == "true":
      raise Refusal("off_limits", "That note is locked. Only the person can open it.")

   if shared == "true":
      raise Refusal("off_limits", "That note is shared with other people, so it was left alone.")

   if attached != "0":
      raise Refusal("off_limits", "That note has attachments, which adding text could lose, so it was left alone.")

   found = script("notes", "note-body", key)[0]
   if found[0] != "yes":
      raise Refusal("not_found", "There is no note with that title.")

   body = found[1]
   if "<" in EXACT_MARKUP.sub("", body):
      raise Refusal("off_limits", "That note has formatting that may not come back exactly, such as headings, bullets, tables or fonts, so it was left alone.")

   if len(body.encode("utf-8", "replace")) > BODY_LIMIT:
      raise Refusal("refused", "That note is too long to keep a copy for undo, so it was left alone.")

   added = "".join("<div>" + (html.escape(line, quote=False) or "<br>") + "</div>" for line in str(text).split("\n"))
   token = secrets.token_hex(8)
   keep_text(token, body)
   what = {"append": key, "kept": token, "before": digest(body), "after": None, "stamp": None, "added": added}
   result = actions.perform("scripted", what, "Add text to a note in Notes", run_id)
   if result["status"] == "not_applied":
      drop_text(token)

   return result


# The old text of a note, kept so undo can write it back


def digest(text):
   return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def note_texts():
   return Store("note-texts.json", dict)


def keep_text(token, body):
   saved = note_texts()
   with saved.locked():
      kept = saved.load() or {}
      kept[token] = {"at": time.time(), "body": body}
      while len(json.dumps(kept, indent=1, ensure_ascii=False).encode("utf-8", "replace")) > TEXTS_LIMIT:
         del kept[min((key for key in kept if key != token), key=lambda key: kept[key]["at"])]

      saved.save(kept)


def drop_text(token):
   saved = note_texts()
   with saved.locked():
      kept = saved.load() or {}
      if kept.pop(token, None) is not None:
         saved.save(kept)


def clear():
   """Delete the kept note texts and return how many there were."""
   saved = note_texts()
   kept = saved.load()
   if kept is None:
      return 0

   with saved.locked():
      saved.remove()

   return len(kept)


def append_side(what):
   found = script("notes", "note-body", what["append"])[0]
   if found[0] != "yes":
      return "other"

   current = digest(found[1])
   is_as_left = current == what["after"] and found[2] == what["stamp"]

   return "after" if is_as_left else "before" if current == what["before"] else "other"


def write_append(what, target):
   old = (note_texts().load() or {}).get(what["kept"], {}).get("body")
   if old is None:
      raise Refusal("unavailable", "The old text of that note is no longer kept, so it cannot be put back.")

   key = what["append"]
   if target == "after":
      script("notes", "note-body-set", key, old + what["added"])
      found = script("notes", "note-body", key)[0]
      if not found[1].startswith(old):
         script("notes", "note-body-set", key, old)
         raise Refusal("failed", "Notes changed the older text while adding, so the old text was written back. Ask the person to check the note.")

      what["after"], what["stamp"] = digest(found[1]), found[2]
   else:
      script("notes", "note-body-set", key, old)
      if digest(script("notes", "note-body", key)[0][1]) == what["before"]:
         drop_text(what["kept"])


def side(kind, what):
   if "append" in what:
      return append_side(what)

   if "done" in what:
      found = script("reminders", "reminder-state", what["done"])[0]
      if found[0] != "yes":
         return "other"

      return "after" if found[1] == "true" else "before"

   if "value" in what:
      pack, verb = VALUES[what["value"]]
      current = script(pack, verb + "-get")[0][0]

      return "after" if current == what["after"] else "before" if current == what["before"] else "other"

   if what["key"] is None:
      return "unknown"

   found = script(ITEMS[what["item"]], what["item"] + "-exists", what["key"])[0]
   if found[0] != "yes":
      return "before"

   if what["item"] == "list" and found[2] != "0":
      return "other"

   return "after" if what["seen"] in (None, found[1]) else "other"


def write(kind, what, target):
   if "append" in what:
      write_append(what, target)
      return

   if "done" in what:
      script("reminders", "reminder-complete" if target == "after" else "reminder-reopen", what["done"])
      return

   if "value" in what:
      pack, verb = VALUES[what["value"]]
      script(pack, verb + "-set", what[target])
      wait_for_value(pack, verb, what[target])
      return

   pack = ITEMS[what["item"]]
   if target == "after":
      what["key"] = script(pack, what["item"] + "-make", *what["arguments"])[0][0]
      if what["item"] == "tab":
         wait_for_address(what["key"])
   else:
      script(pack, what["item"] + "-delete", what["key"])


def wait_for_value(pack, verb, wanted):
   """Bluetooth sound takes a moment to say its new volume."""
   give_up = time.monotonic() + SETTLE_SECONDS
   while script(pack, verb + "-get")[0][0] != wanted and time.monotonic() < give_up:
      time.sleep(0.1)


def wait_for_address(key):
   """A new tab has no address at first, and undo needs the one it ends up with."""
   give_up = time.monotonic() + LOAD_SECONDS
   last = None
   while time.monotonic() < give_up:
      found = script("safari", "tab-exists", key)[0]
      if found[0] != "yes" or ("://" in found[1] and found[1] == last):
         return

      last = found[1]
      time.sleep(0.4)


def adopt(kind, what):
   """Keep what the app made of it, a rounded volume or the name of the new thing, so undo never removes something else."""
   if what.get("value") == "volume":
      current = script("system", "volume-get")[0][0]
      what["after"] = current if current != what["before"] else what["after"]

   if what.get("key") is not None and what.get("seen") is None:
      found = script(ITEMS[what["item"]], what["item"] + "-exists", what["key"])[0]
      if found[0] == "yes":
         what["seen"] = found[1]
