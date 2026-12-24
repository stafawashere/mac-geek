"""Holds the fans for a limited time and always gives them back to macOS.

Runs as root from text that core/fans.py passes on the command line, right behind the text of core/smc.py.
It imports nothing from mac-geek, installs nothing and ends by itself.
"""
import contextlib
import fcntl
import json
import os
import re
import select
import signal
import socket
import stat
import struct
import sys
import time

if "Chip" not in globals():
   from smc import Chip, ChipError, NotAllowed, fans, mode_key

FOLDER = "/var/run/mac-geek-fans"
MOST_MINUTES = 720
CHECK_SECONDS = 3
TOO_HOT = 95
LAST_POINT = 90
MISSES = 3
PLAUSIBLE = (1, 130)
DEAD_BAND = 0.03
SAME_RPM = 2
TURNED_BACK = 5
RESTORE_ROUNDS = 40
READ_BACK_TRIES = 20
MOST_TEXT = 4096
TALK_SECONDS = 2
PEER_CREDENTIALS = 1
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
STILL_HELD = "A fan could not be given back to macOS. Restart the Mac to reset it."
FOREIGN = "Another app holds the fans, so nothing was changed."
NOT_UNDERSTOOD = "That is not a message for the fan keeper."


class Wrong(Exception):
   """A message that is not exactly what the keeper takes, or a change it cannot make."""

   def __init__(self, reason, status="refused"):
      super().__init__(reason)
      self.status = status


def is_whole(value, least, most):
   return type(value) is int and least <= value <= most


def check_curve(points):
   is_list = isinstance(points, list) and 2 <= len(points) <= 6
   if not is_list or not all(isinstance(point, list) and len(point) == 2 for point in points):
      raise Wrong("A curve has 2 to 6 points of temperature and percent.")

   if not all(is_whole(heat, 0, LAST_POINT) and is_whole(percent, 0, 100) for heat, percent in points):
      raise Wrong("Each point needs a temperature of 0 to 90 C and a percent of 0 to 100.")

   pairs = list(zip(points, points[1:]))
   is_rising = all(low[0] < high[0] and low[1] <= high[1] for low, high in pairs)
   if not is_rising:
      raise Wrong("The temperatures must rise from point to point, and the percent must not fall.")

   if points[-1][1] != 100:
      raise Wrong("The last point must be 100 percent at 90 C or below.")


def check_plan(plan):
   """A plan is one speed or one curve, for one fan or for all of them."""
   is_table = isinstance(plan, dict) and "fan" in plan and len(plan) == 2
   kind = next(iter(set(plan) - {"fan"})) if is_table else None
   if kind not in ("percent", "rpm", "curve"):
      raise Wrong("A plan needs a fan and one of percent, rpm or curve.")

   if plan["fan"] is not None and not is_whole(plan["fan"], 0, 9):
      raise Wrong("That is not a fan number.")

   if kind == "percent" and not is_whole(plan["percent"], 0, 100):
      raise Wrong("percent must be 0 to 100.")

   if kind == "rpm" and not is_whole(plan["rpm"], 1, 20000):
      raise Wrong("rpm must be 1 to 20000.")

   if kind == "curve":
      check_curve(plan["curve"])


def check_message(message, extra=()):
   """Everything from outside passes here, at the start and over the socket."""
   wanted = {"set": {"do", "plan", "minutes", "id"}, "automatic": {"do"}, "status": {"do"}}
   do = message.get("do") if isinstance(message, dict) else None
   is_known = isinstance(do, str) and do in wanted
   if not is_known or set(message) != wanted[do] | set(extra):
      raise Wrong(NOT_UNDERSTOOD)

   if do != "set":
      return

   check_plan(message["plan"])
   if not is_whole(message["minutes"], 1, MOST_MINUTES):
      raise Wrong("The time must be 1 to 720 minutes.")

   is_named = isinstance(message["id"], str) and re.fullmatch("[0-9a-f]{8}", message["id"]) is not None
   if not is_named:
      raise Wrong(NOT_UNDERSTOOD)


def check_start(message):
   check_message(message, ("sensors", "uid"))
   sensors = message["sensors"]
   is_list = isinstance(sensors, list) and len(sensors) <= 200
   are_keys = is_list and all(isinstance(key, str) and re.fullmatch("T[A-Za-z0-9]{3}", key) for key in sensors)
   is_start = message["do"] != "status"
   if not (are_keys and is_start and is_whole(message["uid"], 0, 2 ** 32 - 2)):
      raise Wrong(NOT_UNDERSTOOD)


def percent_at(curve, heat):
   if heat <= curve[0][0]:
      return curve[0][1]

   for (low, slow), (high, fast) in zip(curve, curve[1:]):
      if heat <= high:
         return slow + (fast - slow) * (heat - low) / (high - low)

   return 100


def clamp(row, rpm):
   return min(max(rpm, row["least_rpm"]), row["most_rpm"])


def target_for(plan, row, heat):
   """The speed a plan asks for, always inside the fan's own limits."""
   if "rpm" in plan:
      return clamp(row, plan["rpm"])

   percent = plan["percent"] if "percent" in plan else percent_at(plan["curve"], heat)

   return clamp(row, row["least_rpm"] + (row["most_rpm"] - row["least_rpm"]) * percent / 100)


def is_full(plan):
   return plan.get("percent") == 100


def is_clamped(plan, row):
   return "rpm" in plan and clamp(row, plan["rpm"]) != plan["rpm"]


def has_limits(row):
   least, most = row["least_rpm"], row["most_rpm"]
   has_numbers = least is not None and most is not None

   return has_numbers and 0 < least < most and row["manual"] is not None


def monotonic():
   """This clock goes on while the Mac sleeps."""
   return time.clock_gettime(time.CLOCK_MONOTONIC)


def was_ours(row, record):
   """Whether a held fan still has a speed that a keeper wrote down before it was killed."""
   speeds = record.get(str(row["fan"]))
   is_list = isinstance(speeds, list) and all(isinstance(speed, (int, float)) for speed in speeds)

   return is_list and row["target_rpm"] is not None and any(abs(row["target_rpm"] - speed) <= SAME_RPM for speed in speeds)


class Record:
   """Says which speeds were ours, for the case that the keeper is killed before it can give the fans back."""

   def __init__(self, folder):
      self.path = os.path.join(folder, "held.json")

   def load(self):
      try:
         with open(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW), encoding="ascii") as saved:
            is_from_keeper = os.fstat(saved.fileno()).st_uid == os.geteuid()
            rows = json.loads(saved.read(MOST_TEXT)) if is_from_keeper else None
      except (OSError, ValueError):
         return {}

      return rows if isinstance(rows, dict) else {}

   def save(self, rows):
      temporary = self.path + ".new"
      with contextlib.suppress(FileNotFoundError):
         os.unlink(temporary)

      with open(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644), "w", encoding="ascii") as saved:
         json.dump(rows, saved)

      os.replace(temporary, self.path)

   def remove(self):
      with contextlib.suppress(FileNotFoundError):
         os.unlink(self.path)


class Keeper:
   def __init__(self, chip, sensors, uid, folder=FOLDER, now=monotonic, wait=None):
      self.chip = chip
      self.sensors = [key for key in sensors if chip.info(key) is not None]
      self.uid = uid
      self.parent = os.getppid()
      self.folder = folder
      self.now = now
      self.wait = wait or self.wait_for_real
      self.record = Record(folder)
      self.plans = {}
      self.targets = {}
      self.ends = 0
      self.why = None
      self.misses = 0
      self.turned_back = 0
      self.heat = None
      self.left_alone = set()
      self.door = None
      self.alarm, self.bell = socket.socketpair()
      for end in (self.alarm, self.bell):
         end.setblocking(False)

   # Stopping

   def listen_for_signals(self):
      signal.set_wakeup_fd(self.bell.fileno(), warn_on_full_buffer=False)
      for number in SIGNALS:
         signal.signal(number, self.on_signal)

      signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)

   def on_signal(self, number, frame):
      self.why = "signal"

   def wait_for_real(self, seconds, *others):
      ready, _, _ = select.select([self.alarm, *others], [], [], max(0, seconds))
      if self.alarm in ready:
         with contextlib.suppress(BlockingIOError):
            self.alarm.recv(100)

      return [one for one in ready if one is not self.alarm]

   def pause(self, seconds):
      self.wait(seconds)
      if self.why:
         raise Wrong("The change was stopped, and macOS controls the fans again.", "stopped")

   # Writing

   def insist(self, name, value, tries, pause):
      for attempt in range(tries):
         try:
            return self.chip.write(name, value)
         except NotAllowed:
            raise
         except ChipError:
            if attempt == tries - 1:
               raise

            self.pause(pause)

   def take(self, fan):
      """Chips before the M5 only let go of a fan after Ftst is set and macOS had a moment."""
      key = mode_key(self.chip, fan)
      try:
         return self.chip.write(key, 1)
      except NotAllowed:
         raise
      except ChipError:
         has_switch = self.chip.info("Ftst") is not None

      if not has_switch:
         self.insist(key, 1, 50, 0.1)
         return

      if self.chip.read("Ftst") != 1:
         self.insist("Ftst", 1, 100, 0.05)
         self.pause(3)

      self.note(fan, self.targets[fan])
      self.insist(key, 1, 200, 0.1)

   def note(self, fan, before):
      """Save every speed this fan can have if the keeper is killed now, the one macOS left in it included."""
      current = self.chip.read("F%dTg" % fan)
      speeds = [before, self.targets[fan]] + ([] if current is None else [current])
      self.record.save({str(one): speeds if one == fan else [speed] for one, speed in self.targets.items()})

   def put(self, row, target):
      fan = row["fan"]
      before = self.targets.get(fan, target)
      self.targets[fan] = target
      self.note(fan, before)
      if not row["manual"]:
         self.take(fan)

      self.insist("F%dTg" % fan, target, 10, 0.05)

   def restore(self):
      """Give back every fan we took, however many of them refuse at first. Returns the ones still held."""
      held = [fan for fan in self.targets if fan not in self.left_alone]
      if not held:
         self.record.remove()
         return []

      for _ in range(RESTORE_ROUNDS):
         held = [fan for fan in held if not self.give_back(fan)]
         if not self.left_alone:
            self.lock_again()

         if not held:
            break

         self.wait(0.5)

      self.targets = {fan: self.targets[fan] for fan in held}
      if not held:
         self.record.remove()

      return held

   def give_back(self, fan):
      try:
         key = mode_key(self.chip, fan)
         if self.chip.read(key) != 0:
            self.chip.write_patiently(key, 0)

         self.chip.write_patiently("F%dTg" % fan, 0)

         return self.chip.read(key) != 1
      except Exception:
         return False

   def lock_again(self):
      with contextlib.suppress(Exception):
         if self.chip.info("Ftst") is not None:
            self.chip.write_patiently("Ftst", 0)

   # Deciding

   def hottest(self):
      """The hottest sensor, or None when one of them did not answer. A sleeping core can answer 0, which is left out."""
      try:
         found = [self.chip.read(key) for key in self.sensors]
      except ChipError:
         return None

      if None in found:
         return None

      return max((value for value in found if PLAUSIBLE[0] <= value <= PLAUSIBLE[1]), default=None)

   def accept(self, message):
      """Take on a plan. Nothing is written before the whole plan is known to fit."""
      rows = {row["fan"]: row for row in fans(self.chip)}
      plan = message["plan"]
      chosen = list(rows) if plan["fan"] is None else [plan["fan"]]
      if not rows:
         raise Wrong("This Mac has no fans.", "unavailable")

      if not set(chosen) <= set(rows):
         raise Wrong("This Mac has no fan with that number.")

      if not all(has_limits(rows[fan]) for fan in chosen):
         raise Wrong("This Mac does not say how fast its fans may turn, so nothing was changed.", "unavailable")

      is_foreign = any(rows[fan]["manual"] and fan not in self.targets for fan in chosen)
      if is_foreign:
         raise Wrong(FOREIGN, "conflict")

      heat = self.hottest()
      if heat is None and not is_full(plan):
         raise Wrong("The temperature could not be read, so nothing was changed.", "unavailable")

      targets = {fan: target_for(plan, rows[fan], heat) for fan in chosen}
      is_slow = any(targets[fan] < rows[fan]["most_rpm"] for fan in chosen)
      if is_slow and heat >= TOO_HOT:
         raise Wrong("The Mac is too hot for that speed right now, so nothing was changed.", "too_hot")

      self.plans.update({fan: {**plan, "id": message["id"]} for fan in chosen})
      self.heat = heat
      self.ends = self.now() + message["minutes"] * 60
      for fan in chosen:
         self.put(rows[fan], targets[fan])

      self.read_back(chosen)

   def read_back(self, chosen):
      """The chip can need a moment before it shows the new mode and speed."""
      for attempt in range(READ_BACK_TRIES):
         behind = [row for row in fans(self.chip) if row["fan"] in chosen and not self.has_taken(row)]
         if not behind:
            return

         if attempt < READ_BACK_TRIES - 1:
            self.pause(0.1)

      row = behind[0]
      mode = "manual" if row["manual"] else "automatic"
      raise ChipError("fan %d did not take the new speed: asked %d rpm, the chip shows %d rpm in %s mode" % (row["fan"], self.targets[row["fan"]], row["target_rpm"] or 0, mode))

   def has_taken(self, row):
      has_target = bool(row["manual"]) and row["target_rpm"] is not None

      return has_target and abs(row["target_rpm"] - self.targets[row["fan"]]) <= SAME_RPM

   def check(self):
      """One look at the time, the heat and the fans. Sets why when it is time to stop."""
      if self.now() >= self.ends:
         self.why = "time"
         return

      if os.getppid() != self.parent:
         self.why = "no guard"
         return

      needs_heat = not all(is_full(plan) for plan in self.plans.values())
      heat = self.hottest()
      self.misses = self.misses + 1 if heat is None and needs_heat else 0
      if self.misses >= MISSES:
         self.why = "sensor"
         return

      self.heat = self.heat if heat is None else heat
      rows = {row["fan"]: row for row in fans(self.chip) if row["fan"] in self.plans}
      self.left_alone = {fan for fan, row in rows.items() if self.is_foreign(row)}
      if self.left_alone:
         self.why = "other app"
         return

      wanted = {fan: target_for(self.plans[fan], row, self.heat) for fan, row in rows.items()}
      is_slow = any(wanted[fan] < rows[fan]["most_rpm"] for fan in rows)
      if is_slow and self.heat >= TOO_HOT:
         self.why = "heat"
         return

      was_reset = {fan for fan, row in rows.items() if not self.is_held(row)}
      self.turned_back = self.turned_back + 1 if was_reset else 0
      if self.turned_back >= TURNED_BACK:
         self.why = "turned back"
         return

      for fan, row in rows.items():
         band = (row["most_rpm"] - row["least_rpm"]) * DEAD_BAND
         is_moved = abs(wanted[fan] - self.targets[fan]) >= band
         is_top = wanted[fan] == row["most_rpm"] and self.targets[fan] != wanted[fan]
         if is_moved or is_top or fan in was_reset:
            self.put(row, wanted[fan])

   def is_held(self, row):
      """Sleep can reset the mode, or leave the mode and clear the speed."""
      return bool(row["manual"]) and (row["target_rpm"] or 0) >= row["least_rpm"] - SAME_RPM

   def is_foreign(self, row):
      """A held fan with a usable speed that is not ours was set by another app, which keeps it."""
      return self.is_held(row) and abs(row["target_rpm"] - self.targets[row["fan"]]) > SAME_RPM

   def status(self):
      rows = {row["fan"]: row for row in fans(self.chip)}
      shown = [{
         "fan": fan,
         "id": plan["id"],
         "target_rpm": round(self.targets[fan]),
         "clamped": is_clamped(plan, rows[fan]),
      } for fan, plan in sorted(self.plans.items())]

      return {"status": "ok", "fans": shown, "minutes_left": max(0, int((self.ends - self.now() + 59) // 60))}

   # Talking

   def open_door(self):
      path = os.path.join(self.folder, "keeper.sock")
      with contextlib.suppress(FileNotFoundError):
         os.unlink(path)

      door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
      before = os.umask(0o177)
      try:
         door.bind(path)
      finally:
         os.umask(before)

      os.chown(path, self.uid, -1, follow_symlinks=False)
      door.listen(4)
      door.setblocking(False)
      self.door = door

   def close_door(self):
      if self.door is None:
         return

      self.door.close()
      self.door = None
      with contextlib.suppress(OSError):
         os.unlink(os.path.join(self.folder, "keeper.sock"))

   def serve(self):
      try:
         guest, _ = self.door.accept()
      except OSError:
         return

      with guest, contextlib.suppress(OSError):
         answer = self.answer(guest)
         if self.why:
            held = self.restore()
            self.close_door()
            answer = {"status": "failed", "reason": STILL_HELD} if held else answer

         guest.settimeout(TALK_SECONDS)
         guest.sendall(json.dumps(answer).encode("ascii") + b"\n")

   def answer(self, guest):
      if peer_uid(guest) != self.uid:
         return {"status": "refused", "reason": "The fans are held for another user."}

      try:
         message = json.loads(hear(guest))
         check_message(message)
         if message["do"] == "automatic":
            self.why = "automatic"
            return {"status": "done"}

         if message["do"] == "set":
            self.accept(message)

         return self.status()
      except Wrong as error:
         return {"status": error.status, "reason": str(error)}
      except ChipError as error:
         self.why = "chip"
         return {"status": "failed", "reason": str(error) + ", so macOS controls the fans again"}
      except (ValueError, RecursionError):
         return {"status": "refused", "reason": NOT_UNDERSTOOD}

   # Living

   def hold(self):
      """Stay until there is a reason to stop. The check comes first, so no visitor can put it off for long."""
      due = self.now() + CHECK_SECONDS
      while not self.why:
         if self.now() >= due:
            self.check()
            due = self.now() + CHECK_SECONDS
         elif self.wait(due - self.now(), self.door):
            self.serve()

   def run(self, message, tell):
      """Set the plan, say how it went, keep it, and give the fans back whatever happens."""
      is_told = False
      failure = None
      try:
         self.accept(message)
         self.open_door()
         tell(self.status())
         is_told = True
         self.hold()
      except Exception as error:
         failure = error
         self.why = self.why or type(error).__name__
      finally:
         held = self.restore()
         self.close_door()

      if not is_told:
         is_plain = isinstance(failure, (Wrong, ChipError))
         reason = str(failure) if is_plain else "The fans could not be set."
         tell({"status": getattr(failure, "status", "failed"), "reason": STILL_HELD if held else reason})


def hear(guest):
   """One line, in one short stretch of time however slowly it arrives."""
   until = time.monotonic() + TALK_SECONDS
   raw = b""
   while b"\n" not in raw:
      left = until - time.monotonic()
      if left <= 0 or len(raw) > MOST_TEXT:
         raise ValueError("too slow or too long")

      guest.settimeout(left)
      part = guest.recv(MOST_TEXT)
      if not part:
         break

      raw += part

   return raw.decode("ascii")


def peer_uid(guest):
   """The user on the other end, as the kernel knows it."""
   raw = guest.getsockopt(0, PEER_CREDENTIALS, 76)

   return struct.unpack_from("<II", raw)[1]


def own_folder(folder):
   with contextlib.suppress(FileExistsError):
      os.mkdir(folder, 0o755)

   found = os.lstat(folder)
   is_mine = stat.S_ISDIR(found.st_mode) and found.st_uid == os.geteuid()
   if not is_mine or found.st_mode & 0o022:
      raise Wrong("The folder for the fan keeper belongs to someone else. Nothing was changed.")


def only_one(folder):
   """Held for as long as the keeper lives. Returns None while another keeper has it."""
   lock = os.open(os.path.join(folder, "lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
   for _ in range(20):
      try:
         fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
         return lock
      except BlockingIOError:
         time.sleep(0.1)

   os.close(lock)

   return None


def rescue(keeper, held):
   """Give back what a killed keeper left behind, and nothing that another app holds."""
   record = keeper.record.load()
   if not all(was_ours(row, record) for row in held):
      return {"status": "conflict", "reason": FOREIGN}

   keeper.targets = {row["fan"]: row["target_rpm"] for row in held}

   return {"status": "failed", "reason": STILL_HELD} if keeper.restore() else {"status": "done"}


def live(message, tell, make_chip, folder):
   """The whole life of the detached process. The handlers are in place before the chip can be written."""
   try:
      own_folder(folder)
      if only_one(folder) is None:
         return tell({"status": "busy", "reason": "Another change to the fans is still running. Try again in a moment."})

      with make_chip() as chip:
         keeper = Keeper(chip, message["sensors"], message["uid"], folder)
         keeper.listen_for_signals()
         held = [row for row in fans(chip) if row["manual"]]
         if message["do"] == "automatic":
            return tell(rescue(keeper, held))

         if held:
            return tell({"status": "conflict", "reason": FOREIGN})

         keeper.run({name: message[name] for name in ("do", "plan", "minutes", "id")}, tell)
   except Exception as error:
      is_plain = isinstance(error, (Wrong, ChipError))
      with contextlib.suppress(OSError):
         tell({"status": getattr(error, "status", "failed"), "reason": str(error) if is_plain else "The fan keeper stopped."})


def start(text, make_chip=None, folder=FOLDER):
   """Check the arguments, let a detached child do the work, and print the one line it sends back."""
   try:
      message = json.loads(text)
      check_start(message)
   except (Wrong, ValueError, RecursionError) as error:
      print(json.dumps({"status": "refused", "reason": str(error)}), flush=True)
      return

   near, far = os.pipe()
   if os.fork():
      os.close(far)
      with open(near, encoding="ascii") as answer:
         line = answer.readline().strip()

      print(line or json.dumps({"status": "failed", "reason": "The fan keeper stopped before it answered."}), flush=True)
      return

   try:
      os.close(near)
      os.setsid()
      os.chdir("/")
      os.umask(0o022)
      signal.signal(signal.SIGPIPE, signal.SIG_IGN)
      nothing = os.open(os.devnull, os.O_RDWR)
      for number in (0, 1, 2):
         os.dup2(nothing, number)

      signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
      worker = os.fork()
      if worker:
         os.close(far)
         guard(worker, make_chip or Chip, folder)
         return

      def tell(answer):
         os.write(far, json.dumps(answer).encode("ascii") + b"\n")
         os.close(far)

      live(message, tell, make_chip or Chip, folder)
   finally:
      os._exit(0)


def guard(worker, make_chip, folder):
   """A second process that only waits. If the worker is killed before it could clean up, this one gives the fans back."""

   def pass_on(number, frame):
      with contextlib.suppress(ProcessLookupError):
         os.kill(worker, number)

   for number in SIGNALS:
      signal.signal(number, pass_on)

   signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
   os.waitpid(worker, 0)
   if not Record(folder).load() or only_one(folder) is None:
      return

   with make_chip() as chip:
      rescue(Keeper(chip, [], 0, folder), [row for row in fans(chip) if row["manual"]])


if __name__ == "__main__":
   start(sys.argv[1])
