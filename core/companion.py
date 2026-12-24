"""The small Swift helper: built from source on first use, kept in the user's cache folder, and optional for everything else."""
import contextlib
import hashlib
import json
import os
import secrets
import stat
import subprocess
import time

import apps
import native
import observe
import risk
import screen
import windows
from store import Refusal, open_folder

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "companion", "helper.swift")
BUILD_SECONDS = 120
CALL_SECONDS = 20
PREPARE_SECONDS = 400
FRONT_SECONDS = 2
WITHOUT = " Everything except reading pictures, keys, clicks and teaching works without it."
COMPILERS = (
   ("Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc", "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"),
   ("usr/bin/swiftc", "SDKs/MacOSX.sdk"),
)


def folder_path():
   return os.path.realpath(os.environ.get("MAC_GEEK_CACHE") or os.path.expanduser("~/Library/Caches/mac-geek"))


def wanted_name():
   with open(SOURCE, "rb") as source:
      text = source.read()

   system = os.uname().release.split(".")[0]

   return "helper-" + hashlib.sha256(text + system.encode()).hexdigest()[:16]


def is_usable(folder, name):
   try:
      found = os.stat(name, dir_fd=folder, follow_symlinks=False)
   except FileNotFoundError:
      return False

   is_mine = stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid()
   is_private = not found.st_mode & 0o022

   return is_mine and is_private and bool(found.st_mode & stat.S_IXUSR)


def compiler():
   """The Swift compiler and SDK inside the chosen developer folder, without the shim that opens an installer."""
   try:
      developer = observe.run(os.environ.get("MAC_GEEK_XCODE_SELECT", "/usr/bin/xcode-select"), "-p").strip()
   except observe.Unread:
      developer = ""

   for program, kit in COMPILERS:
      pair = (os.path.join(developer, program), os.path.join(developer, kit))
      if developer and all(map(os.path.exists, pair)):
         return pair

   raise Refusal("unavailable", "The helper needs Apple's command line tools to be built, and they are not installed." + WITHOUT)


def built_path():
   """Where a finished build is, or None."""
   folder = open_folder(folder_path(), create=False)
   if folder is None:
      return None

   try:
      return os.path.join(folder_path(), wanted_name()) if is_usable(folder, wanted_name()) else None
   finally:
      os.close(folder)


def build():
   """Compile next to the final name and move it into place, so a half-built helper is never run."""
   ready = built_path()
   if ready:
      return ready

   program, kit = compiler()
   folder = open_folder(folder_path(), create=True)
   temporary = os.path.join(folder_path(), "." + wanted_name() + "-" + secrets.token_hex(4))
   environment = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"), "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
   try:
      command = [program, "-O", "-swift-version", "5", "-sdk", kit, "-o", temporary, SOURCE]
      done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=BUILD_SECONDS, env=environment)
      if done.returncode != 0 or not os.path.exists(temporary):
         raise Refusal("unavailable", "The helper could not be built with the Swift compiler on this Mac." + WITHOUT)

      os.chmod(temporary, 0o700)
      os.replace(temporary, os.path.join(folder_path(), wanted_name()))
      for name in os.listdir(folder):
         is_old = name.startswith(("helper-", "ready-", "started-")) and not name.endswith(wanted_name().partition("-")[2])
         if is_old:
            os.unlink(name, dir_fd=folder)
   except subprocess.TimeoutExpired:
      raise Refusal("unavailable", "Building the helper took longer than two minutes, so it was stopped." + WITHOUT) from None
   finally:
      with contextlib.suppress(FileNotFoundError):
         os.unlink(temporary)

      os.close(folder)

   ready = built_path()
   if not ready:
      raise Refusal("unavailable", "The helper was built but its file is not safe to run." + WITHOUT)

   return ready


def call(*arguments, seconds=CALL_SECONDS):
   """Run one helper command and return its last line."""
   program = build()
   try:
      done = subprocess.run([program, *map(str, arguments)], stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds)
      lines = [json.loads(line) for line in done.stdout.decode("utf-8", "replace").splitlines()]
   except subprocess.TimeoutExpired:
      raise Refusal("timed_out", "The helper did not finish in time.") from None
   except (OSError, ValueError):
      raise Refusal("unavailable", "The helper did not start or gave an answer that makes no sense.") from None

   if not lines:
      raise Refusal("unavailable", "The helper started but gave no answer.")

   if done.returncode != 0:
      raise Refusal(lines[-1].get("status", "failed"), lines[-1].get("reason", "The helper stopped."))

   return lines[-1]


def reading_level():
   """The quick model answers until the accurate one is ready, which one background run makes sure of."""
   program = build()
   ready, started = program.replace("helper-", "ready-"), program.replace("helper-", "started-")
   if os.path.exists(ready):
      return "accurate"

   with contextlib.suppress(OSError):
      if os.path.exists(started) and time.time() - os.stat(started).st_mtime > PREPARE_SECONDS:
         os.unlink(started)

      os.close(os.open(started, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
      script = '"$1" prepare >/dev/null 2>&1 && : > "$2"'
      command = ["/bin/sh", "-c", script, "sh", program, ready]
      subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

   return "quick"


def picked_window(app, within):
   """The window named first in within, or the one the app has in front."""
   chosen = within[0] if within else None
   if isinstance(chosen, str) and chosen.startswith("window:"):
      chosen = chosen.partition(":")[2]

   if chosen is None:
      focused = native.attribute(native.application(app.process), "AXFocusedWindow")
      chosen = focused if isinstance(focused, native.Held) else None

   return windows.find_window(app, chosen)


def read_words(app, within):
   node = picked_window(app, within)

   level = reading_level()

   return node, {**call("words", app.process, *windows.frame(node.element), level), "reading": level}


def see_words(app, within):
   """Words recognised in a picture of the window. The picture is never saved."""
   node, answer = read_words(app, within)
   found = answer["words"]
   rows = [{"text": screen.tidy(row["text"], 120), "x": round(row["x"]), "y": round(row["y"])} for row in found if row["sure"] >= 0.3]
   result = {"status": "ok", "app": app.name, "window": node.name, "reading": answer["reading"], "words": rows[:150]}
   if len(rows) > 150:
      result["left_out"] = len(rows) - 150

   return result


def keys(app, value):
   call("keys", app.process, risk.ordered_keys(value))


def bring_forward(app, window, x, y):
   """A click lands on whatever is on top, so prove that the app is."""
   native.perform(window.element, "AXRaise")
   native.set_attribute(native.application(app.process), "AXFrontmost", True)
   give_up = time.monotonic() + FRONT_SECONDS
   while time.monotonic() < give_up:
      top = native.element_at(x, y)
      is_on_top = top is not None and native.process_of(top) == app.process
      is_active = native.attribute(native.application(app.process), "AXFrontmost") is True
      if is_on_top and is_active:
         return

      time.sleep(0.03)

   raise Refusal("covered", app.name + " did not come to the front, or another window covers that place. Nothing was clicked.")


def click_words(app, words, within):
   node, answer = read_words(app, within)
   matches = [row for row in answer["words"] if screen.normal(row["text"]) == screen.normal(words)]
   if len(matches) != 1:
      raise Refusal("ambiguous" if matches else "not_found", "%d places in the window say exactly that." % len(matches))

   bring_forward(app, node, matches[0]["x"], matches[0]["y"])
   call("click", matches[0]["x"], matches[0]["y"])


def click(app, node):
   x, y, width, height = windows.frame(node.element)
   window = next((above for above in node.ancestors() if above.role == "window"), node)
   middle = (x + width / 2, y + height / 2)
   bring_forward(app, window, *middle)
   call("click", *middle)


def permissions():
   return call("check")
