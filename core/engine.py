"""Keeps mac-geek loaded between commands, so a reading is answered without a new start. It never changes anything on the Mac."""
import contextlib
import ctypes
import fcntl
import hashlib
import importlib
import os
import select
import signal
import socket
import struct
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(HERE)
# Only operations that read. What presses or types looks at the programs that started it, and here those are not the caller's
SERVED = ("find_element", "find_recipe", "guide", "observe", "recall", "see", "windows")
# These follow macOS notifications that a program without a window may miss
OBSERVED_FRESH = ("kind=audio", "kind=displays")
DOCK_KEYS = ("autohide", "orientation", "tilesize")
ANSWERED = 100
LOCAL_PEERCRED, LOCAL_PEERPID = 1, 2
LOADED_FIRST = ("catalogue", "guide", "learn", "memory", "screen", "usage", "windows")
WATCHED = ("bin", "cards", "companion", "core", "packs", "recipes", "trees")
PASSED = ("HOME", "TMPDIR", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SESSION_ID", "MAC_GEEK_DATA", "MAC_GEEK_TRASH", "MAC_GEEK_APPLICATIONS", "MAC_GEEK_CACHE", "MAC_GEEK_XCODE_SELECT", "MAC_GEEK_LEARN", "MAC_GEEK_PACKS")
IDLE_SECONDS = 300
REQUEST_SECONDS = 25
LARGEST = 4 << 20


def cache():
   return os.environ.get("MAC_GEEK_CACHE") or os.path.expanduser("~/Library/Caches/mac-geek")


def socket_path(folder):
   mixed = 1469598103934665603
   for letter in os.fsencode(ROOT):
      mixed = (mixed ^ letter) * 1099511628211 % 2**64

   return os.path.join(folder, "engine-%016x" % mixed)


def front_source():
   return os.path.join(ROOT, "companion", "front.c")


def front_name():
   with open(front_source(), "rb") as source:
      return "front-" + hashlib.sha256(source.read()).hexdigest()[:16]


def sources():
   """What the loaded code and data were made from. Any difference ends the engine."""
   found = []
   for top in WATCHED:
      for parent, folders, names in os.walk(os.path.join(ROOT, top)):
         folders[:] = [name for name in folders if name != "__pycache__"]
         for name in names:
            facts = os.stat(os.path.join(parent, name))
            found.append((parent, name, facts.st_mtime_ns, facts.st_size, facts.st_ino))

   return sorted(found)


def dock():
   """What decides how much of the screen a window may use. macOS tells an awake program without a window nothing about it."""
   import native
   import preferences

   found = {}
   for key in DOCK_KEYS:
      with preferences.strings(key, "com.apple.dock") as made:
         is_fresh = made and preferences.library.CFPreferencesAppSynchronize(made[1])
         value = preferences.library.CFPreferencesCopyAppValue(*made) if is_fresh else None
         if value:
            found[key] = str(native.python_value(value))
            preferences.library.CFRelease(value)

   return found


def is_served(words):
   operation, *fields = words or [""]
   if any(field.lstrip().startswith("{") for field in fields):
      return False

   # The first words= builds the helper, which takes longer than a caller waits
   is_slow = operation == "see" and "part=words" in fields
   is_fresh_only = operation == "observe" and any(field in OBSERVED_FRESH for field in fields)

   return operation in SERVED and not is_slow and not is_fresh_only


def is_current(words, known):
   files, screen_room = known

   return sources() == files and (words[:1] != ["windows"] or dock() == screen_room)


def rights_of(process):
   """The program whose permissions macOS uses for this one, and whether a sandbox holds it."""
   system = ctypes.CDLL(None)
   system.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]

   return system.responsibility_get_pid_responsible_for_pid(process), system.sandbox_check(process, None, 0) != 0


def is_safe(folder):
   facts = os.lstat(folder)

   return facts.st_uid == os.getuid() and not facts.st_mode & 0o022 and os.path.isdir(folder) and not os.path.islink(folder)


def begin(operation):
   """Start the engine behind a command that was answered without it. One that already runs keeps its place, and the new one ends."""
   is_wanted = operation in SERVED and os.environ.get("MAC_GEEK_ENGINE") != "off"
   if not is_wanted or os.fork():
      return

   try:
      os.setsid()
      nothing = os.open("/dev/null", os.O_RDWR)
      for number in range(3):
         os.dup2(nothing, number)

      os.closerange(3, 256)
      os.chdir("/")
      options = [word for name, value in sys._xoptions.items() for word in ("-X", name if value is True else name + "=" + value)]
      os.execv(sys.executable, [sys.executable, *options, "-I", "-S", os.path.join(HERE, "engine.py")])
   finally:
      os._exit(1)


def build_front(folder):
   """The small program that asks the engine. Without a compiler every command keeps its usual way."""
   import companion
   import observe

   target = os.path.join(folder, front_name())
   if os.path.exists(target):
      with contextlib.suppress(observe.Unread):
         observe.run(target, accept=(99,))
         return

   companion.compiler()
   temporary = target + "-" + os.urandom(4).hex()
   try:
      observe.run("/usr/bin/clang", "-O2", "-Wall", "-o", temporary, front_source(), seconds=60)
      os.chmod(temporary, 0o700)
      os.replace(temporary, target)
      for name in os.listdir(folder):
         if name.startswith("front-") and name != os.path.basename(target):
            os.unlink(os.path.join(folder, name))
   finally:
      with contextlib.suppress(FileNotFoundError):
         os.unlink(temporary)


def received(line, size):
   parts = b""
   while len(parts) < size:
      part = line.recv(size - len(parts))
      if not part:
         raise ValueError("cut short")

      parts += part

   return parts


def understood(line):
   """The caller's process, the settings it passed and its words."""
   size = struct.unpack("=I", received(line, 4))[0]
   if size > LARGEST:
      raise ValueError("too long")

   parts = received(line, size)[:-1].split(b"\0")
   gap = parts.index(b"", 1)
   settings = dict(os.fsdecode(part).split("=", 1) for part in parts[1:gap])

   return parts[0].decode("ascii"), settings, [os.fsdecode(part) for part in parts[gap + 1 :]]


def take_on(caller, settings):
   for name in PASSED:
      if name in settings:
         os.environ[name] = settings[name]
      else:
         os.environ.pop(name, None)

   # usage.session() falls back to the parent process, which here is not the caller's
   if not os.environ.get("CLAUDE_CODE_SESSION_ID"):
      os.environ["CLAUDE_CODE_SESSION_ID"] = caller


def answer(line, known):
   """Serve one caller. False when the files have changed and the engine has to end."""
   import cli
   import registry

   line.settimeout(1)
   user = struct.unpack("=II", line.getsockopt(0, LOCAL_PEERCRED, 8))[1]
   if user != os.getuid():
      return True

   asking, is_held = rights_of(struct.unpack("=i", line.getsockopt(0, LOCAL_PEERPID, 4))[0])
   if is_held:
      return True

   if asking != rights_of(os.getpid())[0]:
      return False

   caller, settings, words = understood(line)
   if not is_current(words, known):
      return False

   if not is_served(words):
      return True

   line.sendall(b"A")
   take_on(caller, settings)
   result, is_error = registry.respond(words[0], cli.parse(words[1:]))
   raw = (registry.encode(result) + "\n").encode("utf-8")
   line.sendall(struct.pack("=II", ANSWERED + (2 if is_error else 0), len(raw)) + raw)

   return True


def warm_up():
   import registry

   for name in LOADED_FIRST + tuple("readings." + kind for kind in registry.KINDS):
      importlib.import_module(name)

   import catalogue
   import windows

   catalogue.shipped()
   with contextlib.suppress(Exception):
      windows.windows()


def serve(folder):
   path = socket_path(folder)
   with open(path + ".lock", "a+") as lock:
      try:
         fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
      except BlockingIOError:
         return

      lock.truncate(0)
      lock.write(str(os.getpid()))
      lock.flush()
      known = sources(), dock()
      build_front(folder)
      warm_up()
      with contextlib.suppress(FileNotFoundError):
         os.unlink(path)

      signal.signal(signal.SIGALRM, signal.SIG_DFL)
      with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
         os.umask(0o077)
         server.bind(path)
         mine = os.stat(path).st_ino
         server.listen(16)
         patience = float(os.environ.get("MAC_GEEK_ENGINE_IDLE") or IDLE_SECONDS)
         is_current = True
         try:
            while is_current and select.select([server], [], [], patience)[0]:
               line, _ = server.accept()
               signal.alarm(REQUEST_SECONDS)
               with line, contextlib.suppress(OSError, ValueError):
                  is_current = answer(line, known)

               signal.alarm(0)
         finally:
            with contextlib.suppress(FileNotFoundError):
               if os.stat(path).st_ino == mine:
                  os.unlink(path)


if __name__ == "__main__":
   sys.path.insert(0, HERE)
   is_held = rights_of(os.getpid())[1]
   if is_safe(cache()) and not is_held:
      serve(os.path.realpath(cache()))
