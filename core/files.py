"""Look through folders, and move, rename, copy or trash files with a way back. Nothing is ever deleted here."""
import collections
import contextlib
import ctypes
import datetime
import errno
import hashlib
import os
import re
import secrets
import stat
import struct
import tempfile
import time
import unicodedata

import actions
import archives
from diagnosis.shared import SHARED_BELOW, private_size
from observe import Unread, run
from store import Refusal, is_readable

SHOWN = 25
ROW_LIMIT = 60
WALK_SECONDS = 8
HASH_SECONDS = 25
START_BYTES = 65536
EXCLUSIVE = 0x00000004
PACKAGES = (".app", ".photoslibrary", ".musiclibrary", ".tvlibrary", ".bundle", ".framework", ".xcodeproj", ".logicx", ".fcpbundle", ".imovielibrary", ".rtfd", ".pages", ".numbers", ".key", ".band", ".sparsebundle", ".xcworkspace", ".scptd", ".workflow")
GROUPS = {
   "Pictures": "jpg jpeg png gif heic heif tif tiff webp svg raw bmp",
   "Movies": "mov mp4 m4v avi mkv webm",
   "Sound": "mp3 m4a wav aif aiff flac",
   "Documents": "pdf doc docx pages txt rtf md odt xls xlsx numbers csv ppt pptx key epub",
   "Archives": "zip tar gz tgz bz2 xz 7z rar",
   "Installers": "dmg pkg mpkg iso",
}
GROUP_OF = {ending: group for group, endings in GROUPS.items() for ending in endings.split()}
MONTH = "%Y-%m"
ONLY_IN_ICLOUD = 0x40000000
ADDED_TIME = 0x10000000
LOCKED = stat.UF_IMMUTABLE | stat.SF_IMMUTABLE | stat.UF_APPEND | stat.SF_APPEND
NOT_THROUGH_LINKS = 1
DIGITS = re.compile(r"[0-9]+")
# The 5 in "3.5", "3,5" or " .5" is a part of a number, and a zero in front of it would change its value
WHOLE_NUMBER = re.compile(r"(?<![0-9])(?<!^[.,])(?<![\W\d_][.,])[0-9]+")
# From sys/unistd.h, since os has no name for it. It also covers the access rules that chmod +a sets
MAY_DELETE = 1 << 12

library = ctypes.CDLL(None, use_errno=True)
library.renamex_np.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
library.getattrlist.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]


def home():
   return os.path.realpath(os.path.expanduser("~"))


def trash_folder():
   return os.environ.get("MAC_GEEK_TRASH") or os.path.join(home(), ".Trash")


def is_inside(path, folder):
   return path == folder or path.startswith(folder.rstrip("/") + "/")


def shown(text, limit=120):
   """A name as it is, on one line and cut to a limit. The home folder is written as ~."""
   if is_inside(text, home()):
      text = "~" + text[len(home()) :]

   plain = "".join(letter if is_readable(letter) else "?" for letter in text)

   return plain if len(plain) <= limit else plain[: limit - 3] + "..."


def folded(path):
   """The disk usually ignores case and the way accents are written, so names are compared in this form."""
   return unicodedata.normalize("NFD", path).casefold()


def is_same_name(first, second):
   return folded(first) == folded(second)


def place(path):
   """One full path without links in its folders. System, hidden, Library and packed files are not handled."""
   path = os.path.expanduser(path)
   if not os.path.isabs(path) or "\0" in path:
      raise Refusal("refused", "Give a full path that starts with / or ~.")

   path = os.path.normpath(path)
   found = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
   temporary = os.path.realpath(tempfile.gettempdir())
   root = next((folder for folder in (temporary, home(), "/Volumes") if is_inside(found, folder)), None)
   if root is None:
      raise Refusal("off_limits", "mac-geek only handles files in your home folder and on other disks.")

   rest = found[len(root) :].strip("/").split("/")
   is_hidden = any(part.startswith(".") for part in rest)
   is_library = root == home() and is_same_name(rest[0], "Library")
   is_packed = any(part.lower().endswith(PACKAGES) for part in rest[:-1])
   if is_hidden or is_library or is_packed:
      raise Refusal("off_limits", "That place holds app or system data, so mac-geek leaves it alone.")

   return found


def movable(path):
   """Something the person can lose track of is never moved: the home folder, its standard folders, or a disk."""
   found = place(path)
   standard = [os.path.join(home(), name) for name in ("Desktop", "Documents", "Downloads", "Movies", "Music", "Pictures", "Public")]
   is_standard = any(is_same_name(found, path) for path in (home(), "/Volumes", *standard))
   is_fixed = is_standard or os.path.dirname(found) == "/Volumes"
   if is_fixed:
      raise Refusal("off_limits", "macOS needs that folder where it is.")

   return found


def details(path):
   try:
      return os.lstat(path)
   except (FileNotFoundError, NotADirectoryError):
      return None
   except PermissionError:
      raise denied(path) from None
   except OSError as error:
      if error.errno != errno.ENAMETOOLONG:
         raise

      raise Refusal("refused", "A name in " + shown(path) + " is too long.") from None


def denied(path):
   return Refusal("denied", "macOS does not let mac-geek read " + shown(os.path.basename(path)) + ". Allow it under Privacy & Security, Files & Folders.")


def existing(path):
   found = details(path)
   if found is None:
      raise Refusal("not_found", "There is nothing at " + shown(path, 200) + ".")

   return found


def folder(path):
   found = place(path)
   if not stat.S_ISDIR(existing(found).st_mode):
      raise Refusal("refused", shown(found, 200) + " is not a folder.")

   return found


def nearest(path):
   """The path, or the closest folder above it that is there."""
   while details(path) is None:
      path = os.path.dirname(path)

   return path


def held_back(source, target):
   """Why macOS would refuse this move, or None. Permissions, access rules and Finder's Locked box, not privacy settings."""
   parent, into = os.path.dirname(source), nearest(os.path.dirname(target))

   for path in (source, parent, into):
      if existing(path).st_flags & LOCKED:
         return shown(os.path.basename(path)) + " is locked. Finder shows that as Locked under Get Info."

   is_folder = stat.S_ISDIR(existing(source).st_mode)
   changes_folder = is_folder and parent != os.path.dirname(target)
   for path in (parent, into, *([source] if changes_folder else [])):
      if not os.access(path, os.W_OK | os.X_OK):
         return "The permissions of the folder " + shown(os.path.basename(path)) + " do not allow changes. Finder shows them under Get Info, Sharing & Permissions."

   if not os.access(source, MAY_DELETE, follow_symlinks=False):
      return "The permissions of " + shown(os.path.basename(source)) + " do not allow moving it. Finder shows them under Get Info, Sharing & Permissions."

   return None


def mark(found):
   """What tells one file from another one that later has the same name."""
   return [found.st_dev, found.st_ino, found.st_size if stat.S_ISREG(found.st_mode) else 0]


def added(path):
   """When the file came into its folder. An unzipped file keeps its old dates, so those alone would call it old."""
   wanted = struct.pack("=HHIIIII", 5, 0, ADDED_TIME, 0, 0, 0, 0)
   answer = ctypes.create_string_buffer(64)
   if library.getattrlist(os.fsencode(path), wanted, answer, len(answer), NOT_THROUGH_LINKS) != 0:
      return time.time()

   length, seconds, _ = struct.unpack_from("=Iqq", answer)

   return seconds if length == 20 else 0


# The journal's side of files


def side(kind, what):
   if kind == "file":
      return moved_side(what)

   found = details(what["path"])
   if found is None:
      return "before"

   return "after" if what["mark"] == mark(found) else "other"


def moved_side(what):
   """A file keeps its number when it moves, also when someone edits it afterwards."""
   source, target = details(what["from"]), details(what["to"])
   is_there = target is not None and mark(target)[:2] == what["mark"][:2]
   is_here = source is not None and mark(source)[:2] == what["mark"][:2]
   if is_here and is_there:
      names = os.listdir(os.path.dirname(what["to"]))
      return "after" if os.path.basename(what["to"]) in names else "before"

   if is_here:
      return "before"

   return "after" if is_there and source is None else "other"


def move(source, target):
   """Rename without ever replacing what is at the target."""
   first, second = details(source), details(target)
   is_same = first is not None and second is not None and (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)
   if library.renamex_np(os.fsencode(source), os.fsencode(target), 0 if is_same else EXCLUSIVE) == 0:
      return

   code = ctypes.get_errno()
   if code == 17:
      raise Refusal("conflict", "Something is already at " + shown(target, 200) + ". Nothing was replaced.")

   if code in (1, 13):
      reason = held_back(source, target)
      raise Refusal("refused", reason) if reason else denied(source)

   if code == 18:
      raise Refusal("refused", "The two places are on different disks, so nothing was moved.")

   raise Refusal("failed", os.strerror(code) + ": " + shown(source, 200))


def write(kind, what, target):
   if kind == "file":
      return move(*((what["from"], what["to"]) if target == "after" else (what["to"], what["from"])))

   if target == "before":
      return take_back(kind, what)

   if kind == "folder":
      make_folder(what)
   else:
      make_file(what)


def take_back(kind, what):
   if side(kind, what) != "after":
      raise Refusal("conflict", "It changed since then, so it was left alone.")

   if kind == "folder":
      note = os.path.join(what["path"], ".DS_Store")
      try:
         if os.listdir(what["path"]) == [".DS_Store"]:
            os.unlink(note)

         return os.rmdir(what["path"])
      except OSError:
         raise Refusal("conflict", shown(what["path"], 200) + " is not empty any more, so it was left.") from None

   move(what["path"], free_name(trash_folder(), os.path.basename(what["path"])))


def make_folder(what):
   try:
      os.mkdir(what["path"])
   except FileExistsError:
      raise Refusal("conflict", "Something is already at " + shown(what["path"], 200) + ".") from None
   except PermissionError:
      raise denied(what["path"]) from None

   what["mark"] = mark(os.lstat(what["path"]))


MAKERS = {
   "copy": lambda source, target, extra: ("/bin/cp", "-Rpc", source, target),
   "picture": lambda source, target, extra: ("/usr/bin/sips", "-s", "format", extra, source, "--out", target),
   "resize": lambda source, target, extra: ("/usr/bin/sips", "-Z", extra, source, "--out", target),
   "text": lambda source, target, extra: ("/usr/bin/textutil", "-convert", extra, source, "-output", target),
   "speech": lambda source, target, extra: ("/usr/bin/say", "-f", source, "-o", target),
   "screen": lambda source, target, extra: ("/usr/sbin/screencapture", "-x", target),
   "sound": lambda source, target, extra: ("/usr/bin/avconvert", "-p", "PresetAppleM4A", "-s", source, "-o", target),
}


def make_file(what):
   """Make the new file next to its place under a temporary name, then move it in without replacing anything."""
   parent, name = os.path.split(what["path"])
   can_be_hidden = what["maker"] != "screen"
   temporary = os.path.join(parent, ("." if can_be_hidden else "") + "mac-geek-" + secrets.token_hex(4) + os.path.splitext(name)[1])
   try:
      if what["maker"] in archives.MAKERS:
         what["doubt"] = archives.MAKERS[what["maker"]](what["source"], temporary)
      else:
         run(*MAKERS[what["maker"]](what["source"], temporary, what.get("extra")), seconds=archives.MAKE_SECONDS)

      if details(temporary) is None:
         raise Refusal("failed", "The new file was not made.")

      made = mark(os.lstat(temporary))
      move(temporary, what["path"])
      what["mark"] = made
   except Unread as error:
      raise Refusal("failed" if error.status == "unavailable" else error.status, "macOS could not make " + shown(name) + " from that file.") from None
   finally:
      with contextlib.suppress(Exception):
         left = details(temporary)
         if left is not None:
            discard(temporary)


def discard(path):
   """Remove a half-made file of our own."""
   import shutil

   if os.path.islink(path) or not os.path.isdir(path):
      os.unlink(path)
      return

   os.chmod(path, stat.S_IRWXU)
   for parent, folders, _ in os.walk(path):
      for name in folders:
         inside = os.path.join(parent, name)
         if not os.path.islink(inside):
            os.chmod(inside, stat.S_IRWXU)

   shutil.rmtree(path)


# Plans: lists of moves that are shown before anything happens


def free_name(parent, name, taken=()):
   """The name itself, or the name with a number when it is on the disk or among the folded paths in taken."""
   base, ending = os.path.splitext(name)
   for number in range(1, 1000):
      tried = os.path.join(parent, name if number == 1 else "%s %d%s" % (base, number, ending))
      if folded(tried) not in taken and details(tried) is None:
         return tried

   raise Refusal("conflict", "There are too many files called " + shown(name) + ".")


def row(source, target):
   return {"from": source, "to": target, "mark": mark(existing(source))}


def children(path):
   """Visible things in one folder. Finder leaves hidden ones out too."""
   try:
      return sorted((entry for entry in os.scandir(path) if not entry.name.startswith(".")), key=lambda entry: entry.name.casefold())
   except PermissionError:
      raise denied(path) from None


def limited(rows):
   if not rows:
      raise Refusal("nothing_to_do", "Nothing there fits, so there is nothing to change.")

   if len(rows) > ROW_LIMIT:
      raise Refusal("too_many", "%d files fit. mac-geek changes at most %d at a time, so choose a smaller folder or a tighter rule." % (len(rows), ROW_LIMIT))

   return rows


def group_of(entry):
   if entry.is_dir(follow_symlinks=False):
      return None

   return GROUP_OF.get(os.path.splitext(entry.name)[1][1:].lower(), "Other")


def plan_move(source, target):
   found, into = movable(source), place(target)
   if details(into) is None:
      raise Refusal("not_found", "There is no folder at " + shown(into, 200) + ". move-file puts something into a folder that exists. file-into-folders makes folders, and rename-file changes a name.")

   into = folder(into)
   if is_inside(into, found):
      raise Refusal("refused", "A folder cannot go inside itself.")

   return [row(found, os.path.join(into, os.path.basename(found)))]


def as_written(parent, path):
   """Every name below parent spelled the way the disk has it, so one file is not counted twice."""
   found = parent
   for part in os.path.relpath(path, parent).split("/"):
      if details(os.path.join(found, part)) is not None:
         try:
            names = os.listdir(found)
         except PermissionError:
            raise denied(found) from None

         if part not in names:
            part = next((name for name in names if is_same_name(name, part)), part)

      found = os.path.join(found, part)

   return found


def chosen(parent, listed):
   """The listed things as the disk spells them, or a refusal when one is outside parent or listed twice."""
   sources = []
   for item in listed:
      found = movable(os.path.join(parent, item))
      if not is_inside(found, parent) or found == parent:
         raise Refusal("refused", shown(item) + " is not inside that folder.")

      sources.append(as_written(parent, found))

   for found in sources:
      is_twice = sources.count(found) > 1 or any(other != found and is_inside(other, found) for other in sources)
      if is_twice:
         raise Refusal("refused", shown(os.path.basename(found)) + " is listed twice, on its own or inside a listed folder.")

   return sources


def plan_into(source, layout):
   """Put listed things of one folder into folders inside it. Missing folders are made when it runs."""
   parent = folder(source)
   names = [folded(name) for name in layout]
   if len(set(names)) != len(names):
      raise Refusal("refused", "Two folder names differ only by case or accents, so they are one folder.")

   targets = []
   for name, listed in layout.items():
      check_name(name)
      if name.lower().endswith(PACKAGES):
         raise Refusal("refused", shown(name) + " is the name of an app or a library, not of a folder for files.")

      target = as_written(parent, os.path.join(parent, name))
      if details(target) is not None:
         folder(target)

      targets += [target] * len(listed)

   sources = chosen(parent, [item for listed in layout.values() for item in listed])
   if any(is_inside(target, other) for target in targets for other in sources):
      raise Refusal("refused", "A listed folder cannot take files too, or go inside itself.")

   rows = [row(found, os.path.join(target, os.path.basename(found))) for found, target in zip(sources, targets)]

   return without_clashes(limited([change for change in rows if change["from"] != change["to"]]))


def plan_rename(source, name):
   found = movable(source)
   check_name(name)

   return [row(found, os.path.join(os.path.dirname(found), name))]


def check_name(name):
   is_plain = "/" not in name and ":" not in name and not name.startswith(".") and len(name.encode()) < 250
   if not is_plain:
      raise Refusal("refused", "A file name cannot hold / or :, and cannot start with a dot.")


def plan_tidy(source, by):
   """Sort the loose files of one folder into folders by kind or by month."""
   parent = folder(source)
   rows = []
   taken = set()
   for entry in children(parent):
      group = group_of(entry)
      if group is None or entry.is_symlink():
         continue

      name = group if by == "kind" else time.strftime(MONTH, time.localtime(entry.stat(follow_symlinks=False).st_mtime))
      target = free_name(os.path.join(parent, name), entry.name, taken)
      taken.add(folded(target))
      rows.append(row(entry.path, target))

   return limited(rows)


def plan_rename_all(source, find, replace=""):
   """Swap one piece of text in every file name of a folder."""
   parent = folder(source)
   rows = []
   for entry in children(parent):
      name = entry.name.replace(find, replace)
      if name != entry.name:
         check_name(name)
         rows.append(row(entry.path, os.path.join(parent, name)))

   return without_clashes(limited(rows))


def without_clashes(rows):
   """Refuse the whole plan when one name is taken or one thing cannot move, so it never stops half way for that."""
   targets = {folded(change["to"]) for change in rows}
   if len(targets) != len(rows):
      raise Refusal("conflict", "Two files would get the same name. Nothing was changed.")

   for change in rows:
      found = details(change["to"])
      is_itself = found is not None and mark(found)[:2] == change["mark"][:2] and is_same_name(change["from"], change["to"])
      is_taken = found is not None and not is_itself
      if is_taken:
         raise Refusal("conflict", shown(os.path.basename(change["to"])) + " is already there. Nothing was changed.")

      reason = held_back(change["from"], change["to"])
      if reason:
         raise Refusal("refused", reason + " Nothing was changed.")

   return rows


def plan_number(source, name):
   """Rename the loose files of a folder to Name 01, Name 02, oldest first."""
   parent = folder(source)
   check_name(name)
   entries = [entry for entry in children(parent) if entry.is_file(follow_symlinks=False)]
   entries.sort(key=lambda entry: (entry.stat(follow_symlinks=False).st_mtime, entry.name))
   width = max(2, len(str(len(entries))))
   rows = []
   for number, entry in enumerate(entries, 1):
      wanted = "%s %0*d%s" % (name, width, number, os.path.splitext(entry.name)[1])
      if wanted != entry.name:
         rows.append(row(entry.path, os.path.join(parent, wanted)))

   return without_clashes(limited(rows))


def plan_pad(source, digits=1):
   """Put zeros before the numbers in names that differ only by numbers, so 2 sorts before 10. No number changes its value."""
   parent = folder(source)
   by_shape = collections.defaultdict(list)
   for entry in children(parent):
      if entry.is_file(follow_symlinks=False):
         base, ending = os.path.splitext(entry.name)
         by_shape[folded(DIGITS.sub("\0", base))].append((entry, base, ending))

   rows = []
   for members in by_shape.values():
      columns = zip(*(WHOLE_NUMBER.findall(base) for _, base, _ in members))
      widths = [max(int(digits), *map(len, column)) if len(set(column)) > 1 else 0 for column in columns]
      for entry, base, ending in members:
         remaining = iter(widths)
         name = WHOLE_NUMBER.sub(lambda number: number.group().zfill(next(remaining)), base) + ending
         if name != entry.name:
            check_name(name)
            rows.append(row(entry.path, os.path.join(parent, name)))

   return without_clashes(limited(rows))


def to_trash(paths):
   taken = set()
   rows = []
   for path in paths:
      target = free_name(trash_folder(), os.path.basename(path), taken)
      taken.add(folded(target))
      rows.append(row(movable(path), target))

   return limited(rows)


def to_trash_unchecked(path):
   """For a caller with rules of its own about what may go."""
   return [row(path, free_name(trash_folder(), os.path.basename(path)))]


def plan_trash(source):
   return to_trash([source])


def plan_trash_listed(source, names):
   """Chosen things of one folder and the folders in it. All of them can go, or none does."""
   parent = folder(source)
   rows = to_trash(chosen(parent, names))
   disk = existing(nearest(trash_folder())).st_dev
   far = next((change for change in rows if existing(change["from"]).st_dev != disk), None)
   if far:
      raise Refusal("refused", shown(os.path.basename(far["from"])) + " is on another disk than the Trash. Nothing was changed.")

   return without_clashes(rows)


def plan_trash_old(source, days, group="any"):
   """Loose files nobody added or changed for a while."""
   limit = time.time() - int(days) * 86400
   chosen = []
   came_lately = 0
   for entry in children(folder(source)):
      kind = group_of(entry)
      found = entry.stat(follow_symlinks=False)
      is_wanted = kind is not None and group in ("any", kind)
      is_old = max(found.st_mtime, found.st_birthtime, added(entry.path)) < limit
      if is_wanted and is_old:
         chosen.append(entry.path)
      elif is_wanted and found.st_mtime < limit:
         came_lately += 1

   if came_lately and not chosen:
      raise Refusal("nothing_to_do", "Files here with an older date: %d. They were added to this folder or made on this disk less than %s days ago, so they do not count as old. Nothing was changed." % (came_lately, days))

   return to_trash(chosen)


def plan_trash_copies(source):
   """Every extra copy of the same file. The oldest one stays."""
   groups, is_cut, _ = same_files(folder(source))
   if is_cut:
      raise Refusal("too_many", "Not everything in that folder could be compared. Choose a smaller one.")

   kept = {path: group[0] for group in groups for path in group[1:]}

   return [{**change, "keeps": kept[change["from"]]} for change in to_trash(list(kept))]


def plan_trash_empty(source):
   folders = [entry for entry in children(folder(source)) if entry.is_dir(follow_symlinks=False) and not entry.name.lower().endswith(PACKAGES)]

   return to_trash([entry.path for entry in folders if is_empty(entry.path)])


def is_empty(path):
   try:
      return set(os.listdir(path)) <= {".DS_Store"}
   except PermissionError:
      return False


PLANS = {
   "move": plan_move,
   "into": plan_into,
   "rename": plan_rename,
   "tidy": plan_tidy,
   "rename_all": plan_rename_all,
   "number": plan_number,
   "pad": plan_pad,
   "trash": plan_trash,
   "trash_listed": plan_trash_listed,
   "trash_old": plan_trash_old,
   "trash_copies": plan_trash_copies,
   "trash_empty": plan_trash_empty,
}
VERBS = {"trash": "Move to the Trash", "rename": "Rename", "number": "Rename", "pad": "Rename"}


def shortened(name, limit=44):
   """A long name loses its middle, so its start and its end can still be read."""
   plain = shown(name, 4096)
   head = limit // 3

   return plain if len(plain) <= limit else plain[:head] + "..." + plain[head + 3 - limit:]


def short_paths(paths):
   """Each path with its long names shortened. Two names that would then look the same are written in full."""
   names = {name for path in paths for name in path.split("/")}
   uses = collections.Counter(map(shortened, names))
   written = {name: shortened(name) if uses[shortened(name)] == 1 else shown(name, 4096) for name in names}

   return {path: "/".join(written[name] for name in path.split("/")) for path in paths}


def listing(rows):
   """The plan in the words the person sees."""
   ends = [change[field] for change in rows for field in ("from", "keeps") if field in change]
   ends += [change["to"] for change in rows if not is_inside(change["to"], trash_folder())]
   parent = os.path.commonpath([os.path.dirname(path) for path in ends])
   short = short_paths({os.path.relpath(path, parent) for path in ends})
   told = lambda path: short[os.path.relpath(path, parent)]
   listed = []
   for change in rows:
      target = "the Trash" if is_inside(change["to"], trash_folder()) else told(change["to"])
      stays = ", " + told(change["keeps"]) + " stays" if "keeps" in change else ""
      listed.append(told(change["from"]) + " -> " + target + stays)

   return {"in": shown(parent, 200), "files": len(rows), "changes": listed}


def carry_out(action, rows, run_id):
   """Do the planned moves. The first one that fails stops the rest, and the whole run can be undone."""
   verb = VERBS.get(action.partition("_")[0], "Move")
   finished = 0
   way_back = {}
   for parent in sorted({os.path.dirname(change["to"]) for change in rows}):
      if details(parent) is None:
         try:
            made = actions.perform("folder", {"path": parent, "mark": None}, "Make folder " + shown(os.path.basename(parent)), run_id)
         except (Refusal, OSError) as error:
            if not way_back:
               raise

            made = actions.stopped(error)

         if made["status"] != "done":
            return {**made, "finished": 0, "of": len(rows), **way_back}

         way_back = {"undo": "undo change=" + run_id}

   for change in rows:
      moved = {field: change[field] for field in ("from", "to", "mark")}
      try:
         result = actions.perform("file", moved, verb + " " + shown(os.path.basename(change["from"])), run_id)
      except (Refusal, OSError) as error:
         if not way_back:
            raise

         result = actions.stopped(error)

      if finished or "undo" in result:
         way_back = {"undo": "undo change=" + run_id}

      if result["status"] != "done":
         return {**result, "finished": finished, "of": len(rows), **way_back}

      finished += 1

   return {"status": "done", "finished": finished, "undo": "undo change=" + run_id}


# Making new files


def new_folder(path, run_id=""):
   target = place(path)
   folder(os.path.dirname(target))
   check_name(os.path.basename(target))

   return actions.perform("folder", {"path": target, "mark": None}, "Make folder " + shown(os.path.basename(target)), run_id)


ENDINGS = {"jpeg": "jpg"}


def make(maker, source, extra=None, target=None, run_id=""):
   """Make a new file from an old one, next to it unless a folder is named. The old one stays as it is."""
   found = place(source)
   kind = existing(found).st_mode
   is_folder_allowed = maker in ("copy", "zip", "pack")
   if maker == "pack" and not stat.S_ISDIR(kind):
      raise Refusal("refused", shown(found, 200) + " is not a folder. zip-file packs a single file.")

   if stat.S_ISLNK(kind) or (stat.S_ISDIR(kind) and not is_folder_allowed):
      raise Refusal("refused", shown(found, 200) + " is not a file that can be used for this.")

   base, ending = os.path.splitext(os.path.basename(found))
   names = {
      "copy": base + (" copy" if target is None else "") + ending,
      "zip": base + ".zip",
      "unzip": archives.name_inside(os.path.basename(found)),
      "pack": os.path.basename(found) + ".aar",
      "resize": "%s %s%s" % (base, extra, ending),
      "picture": base + "." + ENDINGS.get(extra, extra or ""),
      "text": base + "." + (extra or ""),
      "speech": base + ".aiff",
      "sound": base + ".m4a",
   }
   into = folder(target) if target else os.path.dirname(found)
   path = free_name(into, names[maker])
   what = {"path": path, "source": found, "maker": maker, "extra": extra, "mark": None}
   doubt = archives.doubt(found) if maker == "unzip" else None
   was = archives.size(found) if maker == "pack" else None
   result = actions.perform("made", what, "Make " + shown(os.path.basename(path)), run_id)
   doubt = doubt or what.get("doubt")
   if doubt and result["status"] == "done":
      result["doubt"] = doubt

   if maker == "pack" and result["status"] == "done":
      result.update(was_mb=round(was / 1e6, 2), mb=round(what["mark"][2] / 1e6, 2))

   return {**result, "made": shown(path, 300)}


# Reading


def entry_line(path, found, base):
   return {"name": shown(os.path.relpath(path, base), 120), "mb": round(found.st_size / 1e6, 1), "changed": time.strftime("%Y-%m-%d", time.localtime(found.st_mtime))}


def list_folder(path, sort="name"):
   parent = folder(path)
   listed = [(entry.path, entry.stat(follow_symlinks=False), entry.is_dir(follow_symlinks=False)) for entry in children(parent)]
   order = {"name": lambda item: item[0].casefold(), "size": lambda item: -item[1].st_size, "newest": lambda item: -item[1].st_mtime, "oldest": lambda item: item[1].st_mtime}
   listed.sort(key=order[sort])
   rows = []
   for item, found, is_folder in listed[:SHOWN]:
      line = entry_line(item, found, parent)
      if is_folder:
         line.pop("mb")
         line["folder"] = True

      rows.append(line)

   return bounded({"status": "ok", "folder": shown(parent, 200), "count": len(listed), "items": rows}, len(listed) - len(rows))


def bounded(result, left_out):
   if left_out > 0:
      result["left_out"] = left_out

   return result


def every_file(parent):
   """Every visible file below a folder, without the insides of apps and libraries. Ends with None when it ran out of time."""
   give_up = time.monotonic() + WALK_SECONDS
   waiting = [parent]
   while waiting:
      current = waiting.pop()
      if time.monotonic() > give_up:
         yield None
         return

      try:
         entries = children(current)
      except Refusal:
         yield None
         continue

      for entry in entries:
         is_folder = entry.is_dir(follow_symlinks=False)
         is_library = current == home() and entry.name == "Library"
         if is_folder and not is_library and not entry.name.lower().endswith(PACKAGES):
            waiting.append(entry.path)
         elif entry.is_file(follow_symlinks=False) and is_still_there(entry):
            yield entry


def is_still_there(entry):
   """The entry keeps these facts, so a file that goes away later in the walk does no harm."""
   try:
      entry.stat(follow_symlinks=False)
   except FileNotFoundError:
      return False

   return True


def search(path, name=None, larger_mb=None, days=None, group="any"):
   """Files below a folder by name, size, age or kind, biggest first."""
   parent = folder(path)
   newest = time.time() - int(days) * 86400 if days else 0
   smallest = float(larger_mb or 0) * 1e6
   found, is_cut = [], False
   for entry in every_file(parent):
      if entry is None:
         is_cut = True
         continue

      kind = group_of(entry)
      has_name = name is None or name.casefold() in entry.name.casefold()
      if not has_name or group not in ("any", kind):
         continue

      facts = entry.stat(follow_symlinks=False)
      if facts.st_size >= smallest and facts.st_mtime >= newest:
         found.append((entry.path, facts))

   found.sort(key=lambda item: -item[1].st_size)
   result = {"status": "partial" if is_cut else "ok", "folder": shown(parent, 200), "count": len(found), "items": [entry_line(item, facts, parent) for item, facts in found[:SHOWN]]}
   if is_cut:
      result["missing"] = ["folders that could not be read or did not fit in the time"]

   return bounded(result, len(found) - SHOWN)


def digest(path, limit=None):
   total = hashlib.sha256()
   with open(path, "rb") as source:
      while True:
         part = source.read(min(1 << 20, limit) if limit else 1 << 20)
         total.update(part)
         if not part or limit:
            return total.hexdigest()


def same_files(parent):
   """Groups of files with the same contents, oldest first, compared through a hash. Also whether it was cut short, and the files that would not open."""
   give_up = time.monotonic() + HASH_SECONDS
   sizes = collections.defaultdict(list)
   is_cut, unread = False, set()
   for entry in every_file(parent):
      if entry is None:
         is_cut = True
         continue

      facts = entry.stat(follow_symlinks=False)
      if facts.st_flags & ONLY_IN_ICLOUD:
         is_cut = True
      elif facts.st_size:
         sizes[facts.st_size].append((facts.st_mtime, entry.path, (facts.st_dev, facts.st_ino)))

   groups = []
   for size in sorted(sizes, reverse=True):
      found = [sizes[size]] if len(sizes[size]) > 1 else []
      for limit in (START_BYTES, None) if size > START_BYTES else (None,):
         found = [group for items in found for group in alike(items, limit, unread)]

      if time.monotonic() > give_up:
         return groups, True, unread

      groups += [[path for _, path, _ in sorted(group)] for group in found]

   return groups, is_cut, unread


def alike(items, limit, unread):
   found = collections.defaultdict(dict)
   for changed, path, identity in items:
      try:
         found[digest(path, limit)].setdefault(identity, (changed, path, identity))
      except OSError:
         unread.add(path)

   return [list(group.values()) for group in found.values() if len(group) > 1]


def duplicates(path):
   parent = folder(path)
   groups, is_cut, unread = same_files(parent)
   is_cut = is_cut or bool(unread)
   rows = [{"mb": round(os.lstat(group[0]).st_size / 1e6, 1), "same": [shown(os.path.relpath(item, parent), 100) for item in group[:4]]} for group in groups[:12]]
   extra = sum(os.lstat(group[0]).st_size * (len(group) - 1) for group in groups)
   result = {"status": "partial" if is_cut else "ok", "folder": shown(parent, 200), "groups": len(groups), "extra_mb": round(extra / 1e6, 1), "items": rows}
   freed = freed_by_extras(groups)
   if freed is not None and freed < extra * SHARED_BELOW:
      result.update(frees_at_least_mb=round(freed / 1e6, 1), note="frees_at_least_mb is what removing the extras gives back at least. Copies on one disk can share their room.")

   if is_cut:
      result["missing"] = ["files that could not be read or did not fit in the time"]

   return bounded(result, len(groups) - len(rows))


def freed_by_extras(groups):
   """The least that removing every copy but the oldest gives back, or None when macOS did not say."""
   sizes = [private_size(library, path) for group in groups for path in group[1:]]

   return None if None in sizes else sum(sizes)


def about(path):
   found = place(path)
   facts = existing(found)
   result = {"status": "ok", "path": shown(found, 300), "made": day(facts.st_birthtime), "changed": day(facts.st_mtime)}
   if stat.S_ISREG(facts.st_mode):
      is_here = not facts.st_flags & ONLY_IN_ICLOUD
      result.update(kind="file", bytes=facts.st_size, sha256=digest(found) if is_here else "not read, because the file is only in iCloud")
   else:
      result.update(kind="folder" if stat.S_ISDIR(facts.st_mode) else "link", items=len(children(found)) if stat.S_ISDIR(facts.st_mode) else None)

   return result


def day(seconds):
   return datetime.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")


def same_bytes(first, second, give_up):
   """Whether two open files hold the same, or None when there was no time to tell."""
   while time.monotonic() < give_up:
      part = first.read(1 << 20)
      if part != second.read(1 << 20):
         return False

      if not part:
         return True

   return None


def difference(one, two, give_up):
   """How two files with one name differ, or None when every byte is the same."""
   facts = [entry.stat(follow_symlinks=False) for entry in (one, two)]
   if facts[0].st_size != facts[1].st_size:
      return "different_size"

   if any(fact.st_flags & ONLY_IN_ICLOUD for fact in facts):
      return "not_compared"

   try:
      with open(one.path, "rb") as first, open(two.path, "rb") as second:
         is_same = same_bytes(first, second, give_up)
   except OSError:
      is_same = None

   return {True: None, False: "different_contents", None: "not_compared"}[is_same]


def compare(first, second):
   """What two folders hold differently, by name, size and contents."""
   sides = []
   is_cut = False
   for path in map(folder, (first, second)):
      listed = {}
      for entry in every_file(path):
         if entry is None:
            is_cut = True
         else:
            listed[os.path.relpath(entry.path, path)] = entry

      sides.append(listed)

   one, two = sides
   lists = {"only_in_first": sorted(set(one) - set(two)), "only_in_second": sorted(set(two) - set(one)), "different_size": [], "different_contents": [], "not_compared": []}
   give_up = time.monotonic() + HASH_SECONDS
   same = 0
   for name in sorted(set(one) & set(two)):
      verdict = difference(one[name], two[name], give_up)
      if verdict is None:
         same += 1
      else:
         lists[verdict].append(name)

   is_whole = not is_cut and not lists["not_compared"]
   result = {"status": "ok" if is_whole else "partial", "same": same, "covers": "Visible files. Hidden files, links and the insides of apps and libraries are not compared."}
   if not is_whole:
      result["missing"] = ["files that could not be read or did not fit in the time"]

   for name, rows in lists.items():
      result[name] = [shown(item, 100) for item in rows[:12]]
      if len(rows) > 12:
         result[name + "_left_out"] = len(rows) - 12

   return result


def packed_files(opened):
   """The files a person put into a zip, without what macOS adds. A folder that holds data is odd and counts as a file."""
   listed = [item for item in opened.infolist() if not item.is_dir() or item.file_size]

   return [item for item in listed if not item.filename.startswith("__MACOSX/") and os.path.basename(item.filename) != ".DS_Store"]



def compare_archive(archive, path):
   """Which files in a zip are also in a folder, by their contents and wherever they lie, so a copy can be told from the only one."""
   import lzma
   import zipfile
   import zlib

   packed = place(archive)
   facts = existing(packed)
   if not stat.S_ISREG(facts.st_mode) or facts.st_flags & ONLY_IN_ICLOUD:
      raise Refusal("refused", "That is not a file on this Mac. A zip that is only in iCloud has to be downloaded in Finder first.")

   parent = folder(path)
   try:
      opened = zipfile.ZipFile(packed)
   except (OSError, ValueError, NotImplementedError, zipfile.BadZipFile):
      raise Refusal("refused", "Only a zip that opens can be compared. Open any other archive with unzip-file and use compare-folders.") from None

   sizes, is_cut = collections.defaultdict(list), False
   for entry in every_file(parent):
      if entry is None:
         is_cut = True
      elif entry.path != packed:
         sizes[entry.stat(follow_symlinks=False).st_size].append(entry)

   give_up = time.monotonic() + HASH_SECONDS
   same, lists = 0, {"only_in_zip": [], "not_compared": []}
   with opened:
      for item in packed_files(opened):
         verdicts = []
         is_link = stat.S_ISLNK(item.external_attr >> 16)
         for entry in [] if is_link else sizes[item.file_size]:
            is_late = time.monotonic() > give_up
            if is_late or entry.stat(follow_symlinks=False).st_flags & ONLY_IN_ICLOUD:
               verdicts.append(None)
            else:
               try:
                  with opened.open(item) as first, open(entry.path, "rb") as second:
                     verdicts.append(same_bytes(first, second, give_up))
               except (OSError, RuntimeError, NotImplementedError, EOFError, zlib.error, lzma.LZMAError, zipfile.BadZipFile):
                  verdicts.append(None)

            if is_late or verdicts[-1]:
               break

         if verdicts and verdicts[-1]:
            same += 1
         else:
            lists["not_compared" if is_link or is_cut or None in verdicts else "only_in_zip"].append(item.filename)

   is_whole = not is_cut and not lists["not_compared"]
   result = {"status": "ok" if is_whole else "partial", "in_the_folder_too": same, "covers": "Files with the same contents under any name. Hidden files in the folder and the insides of apps and libraries were not looked at, so such a file counts as only in the zip."}
   if not is_whole:
      result["missing"] = ["files that could not be read or did not fit in the time"]

   for name, rows in lists.items():
      result[name + "_count"] = len(rows)
      result[name] = [shown(item, 100) for item in sorted(rows)[:12]]

   return result


def simulators():
   from diagnosis import places
   from observe import Unread

   try:
      return places.inside_simulators()
   except Unread as error:
      raise Refusal(error.status, "Xcode did not list the simulators.") from None


def unused_apps(days):
   from diagnosis import software

   return software.unused_apps(days)


def photo_audit():
   import photolibrary

   return photolibrary.audit()


def folder_sizes(path):
   import sizes

   return sizes.folder_sizes(path)


READS = {"sizes": folder_sizes, "list": list_folder, "search": search, "duplicates": duplicates, "about": about, "compare": compare, "compare_archive": compare_archive, "simulators": simulators, "unused_apps": unused_apps, "photo_audit": photo_audit}
