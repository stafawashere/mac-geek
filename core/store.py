"""One private JSON file in the plugin data folder, replaced whole under a lock."""
import contextlib
import json
import os
import secrets
import stat
import time
import unicodedata

DATA_NAME = "mac-geek-mac-geek-local"
SIZE_LIMIT = 500000
LOCK_SECONDS = 5
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Refusal(Exception):
   """A named reason to stop. The registry returns the status and the reason to the caller."""

   def __init__(self, status, reason):
      super().__init__(reason)
      self.status = status


def is_readable(text):
   """One line that can be seen. macOS puts a narrow space in screenshot names, and str.isprintable refuses it."""
   return all(letter.isprintable() or unicodedata.category(letter) == "Zs" for letter in text)


def data_root():
   chosen = os.environ.get("MAC_GEEK_DATA")
   if chosen and not os.path.isabs(chosen):
      raise Refusal("unsafe_data", "MAC_GEEK_DATA must be a full path.")

   configuration = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
   folder = chosen or os.path.join(configuration, "plugins", "data", DATA_NAME)

   return os.path.realpath(folder)


def open_folder(path, create):
   """Walk from the root without following links, so a folder swapped in later is refused."""
   current = os.open("/", DIRECTORY)
   try:
      for part in path.split("/")[1:]:
         try:
            child = os.open(part, DIRECTORY, dir_fd=current)
         except FileNotFoundError:
            if not create:
               return None

            with contextlib.suppress(FileExistsError):
               os.mkdir(part, 0o700, dir_fd=current)

            child = os.open(part, DIRECTORY, dir_fd=current)

         os.close(current)
         current = child

      found = os.fstat(current)
      is_mine = found.st_uid == os.getuid()
      is_shared = bool(found.st_mode & 0o022)
      if not is_mine or is_shared:
         raise Refusal("unsafe_data", "The mac-geek data folder belongs to someone else or others can change it. Nothing was read or written.")

      kept, current = current, None
      return kept
   except OSError:
      raise Refusal("unsafe_data", "The mac-geek data folder could not be opened safely. Nothing was read or written.") from None
   finally:
      if current is not None:
         os.close(current)


def open_lock(name, folder):
   """macOS can answer "no such file" when two processes create one file at once, so that answer is retried."""
   for attempt in range(20):
      try:
         return os.open(name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=folder)
      except FileNotFoundError:
         time.sleep(0.005)
      except OSError:
         break

   raise Refusal("unsafe_data", "The mac-geek lock could not be opened safely.")


def check_file(descriptor, name, limit=SIZE_LIMIT):
   found = os.fstat(descriptor)
   is_plain = stat.S_ISREG(found.st_mode) and found.st_nlink == 1
   is_private = found.st_uid == os.getuid() and not found.st_mode & 0o077
   if not (is_plain and is_private):
      raise Refusal("unsafe_data", name + " is linked or readable by others. It was left unchanged.")

   if found.st_size > limit:
      raise Refusal("damaged", name + " is too large to be a mac-geek file. It was left unchanged.")


def without_repeats(pairs):
   fields = dict(pairs)
   if len(fields) != len(pairs):
      raise ValueError("repeated field")

   return fields


class Store:
   def __init__(self, name, kind, root=None):
      self.name = name
      self.kind = kind
      self.root = root or data_root()

   @contextlib.contextmanager
   def folder(self, create):
      descriptor = open_folder(self.root, create)
      try:
         yield descriptor
      finally:
         if descriptor is not None:
            os.close(descriptor)

   @contextlib.contextmanager
   def locked(self):
      """Hold the only writer's place. Every read-then-save must happen inside this."""
      import fcntl

      with self.folder(create=True) as folder:
         descriptor = open_lock("." + self.name + ".lock", folder)
         try:
            give_up = time.monotonic() + LOCK_SECONDS
            while True:
               try:
                  fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                  break
               except BlockingIOError:
                  if time.monotonic() > give_up:
                     raise Refusal("busy", "Another mac-geek command is still writing. Try again in a moment.") from None

                  time.sleep(0.02)

            self.sweep(folder)
            yield self
         finally:
            os.close(descriptor)

   def sweep(self, folder):
      """Remove copies left by a write that was killed. Only safe while the lock is held."""
      for name in os.listdir(folder):
         if name.startswith("." + self.name + "-"):
            os.unlink(name, dir_fd=folder)

   def load(self):
      """Return the saved value, or None when nothing was ever saved."""
      with self.folder(create=False) as folder:
         if folder is None:
            return None

         try:
            descriptor = os.open(self.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
         except FileNotFoundError:
            return None
         except OSError:
            raise Refusal("unsafe_data", self.name + " could not be opened safely. It was left unchanged.") from None

         with os.fdopen(descriptor, "rb") as saved:
            check_file(saved.fileno(), self.name)
            raw = saved.read(SIZE_LIMIT + 1)

      try:
         value = json.loads(raw.decode("utf-8"), object_pairs_hook=without_repeats)
      except (ValueError, RecursionError):
         value = None

      if not isinstance(value, self.kind):
         raise Refusal("damaged", self.name + " is damaged. It was left unchanged. Move it aside to start again.")

      return value

   def save(self, value):
      raw = json.dumps(value, sort_keys=True, indent=1, ensure_ascii=False).encode("utf-8")
      if len(raw) > SIZE_LIMIT:
         raise Refusal("full", "mac-geek has no room to keep more. Forget something first.")

      self.put(self.name, raw)

   def put(self, name, raw):
      """Write one private file whole. Only the lock holder may, because the sweep removes half written ones."""
      temporary = "." + self.name + "-" + secrets.token_hex(8)
      with self.folder(create=True) as folder:
         flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
         descriptor = os.open(temporary, flags, 0o600, dir_fd=folder)
         try:
            with os.fdopen(descriptor, "wb") as target:
               target.write(raw)
               target.flush()
               os.fsync(target.fileno())

            os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)
         except BaseException:
            with contextlib.suppress(FileNotFoundError):
               os.unlink(temporary, dir_fd=folder)

            raise

   def remove(self):
      with self.folder(create=False) as folder:
         if folder is None:
            return

         with contextlib.suppress(FileNotFoundError):
            os.unlink(self.name, dir_fd=folder)
            os.fsync(folder)

   def beside(self, prefix):
      """The other files in the folder whose names start this way."""
      with self.folder(create=False) as folder:
         return [] if folder is None else sorted(name for name in os.listdir(folder) if name.startswith(prefix))

   def take(self, name, limit):
      """The bytes of one other private file."""
      with self.folder(create=False) as folder:
         try:
            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
         except OSError:
            raise Refusal("damaged", "A saved copy is missing or could not be opened. Nothing was changed.") from None

         with os.fdopen(descriptor, "rb") as saved:
            check_file(saved.fileno(), name, limit)

            return saved.read(limit + 1)

   def drop(self, names):
      with self.folder(create=False) as folder:
         for name in names if folder is not None else ():
            with contextlib.suppress(FileNotFoundError):
               os.unlink(name, dir_fd=folder)

   def rename(self, name, target):
      with self.folder(create=False) as folder:
         os.rename(name, target, src_dir_fd=folder, dst_dir_fd=folder)
