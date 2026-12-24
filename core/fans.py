"""Sets the fans and gives them back. The part that needs the password is core/fankeeper.py, started by macOS itself."""
import json
import os
import secrets
import shlex
import socket

import fankeeper
from fankeeper import Wrong
from store import Refusal

MINUTES = 60
PASSWORD_SECONDS = 180
ROOT = 0
PYTHON = "/usr/bin/python3"
PRESETS = {
   "quiet": {"curve": [[60, 0], [75, 30], [85, 70], [90, 100]]},
   "balanced": {"curve": [[50, 0], [65, 30], [75, 60], [85, 100]]},
   "cool": {"curve": [[40, 20], [55, 50], [70, 80], [80, 100]]},
   "full": {"percent": 100},
}
FAN_APPS = (
   ("Macs Fan Control", "/Macs Fan Control.app/"),
   ("TG Pro", "/TG Pro.app/"),
   ("Stats", "/Stats.app/"),
   ("iStat Menus", "/iStat Menus"),
)
SCRIPT = (
   "on run argv",
   'do shell script (item 1 of argv) with prompt "mac-geek wants to change the speed of the fans." with administrator privileges',
   "end run",
)
LEFT_OVER = "The fans were left at a fixed speed when mac-geek was stopped by force. Use fans_automatic first, which gives them back to macOS."
refused = {}


class Held(Refusal):
   """Another app holds the fans."""

   def __init__(self, reason, app=None):
      super().__init__("conflict", reason)
      self.app = app

   def result(self):
      return {"status": "conflict", "reason": str(self), "held_now_by": self.app or "unknown"}


# Reading


def read_fans():
   import smc

   try:
      with smc.Chip() as chip:
         rows = smc.fans(chip)
   except smc.ChipError as error:
      raise Refusal("unavailable", "The fans could not be read: " + str(error) + ".") from None

   if not rows:
      raise Refusal("unavailable", "This Mac has no fans, so there is nothing to set.")

   return rows


def sensor_keys():
   """The CPU and GPU sensors of this chip, or none when mac-geek does not know them."""
   try:
      import sensors

      found = sensors.keys_for(sensors.chip_name()) or {}
   except Exception:
      return []

   return sorted({*found.get("cpu", {}), *found.get("gpu", {})})


def fan_app():
   """The name of a running app that can hold the fans."""
   import observe

   try:
      running = observe.run("/bin/ps", "-axo", "comm=")
   except observe.Unread:
      return None

   return next((name for name, part in FAN_APPS if part in running), None)


def saved_record():
   try:
      with open(os.path.join(fankeeper.FOLDER, "held.json"), encoding="ascii") as saved:
         is_from_keeper = os.fstat(saved.fileno()).st_uid == ROOT
         rows = json.loads(saved.read(fankeeper.MOST_TEXT)) if is_from_keeper else None
   except (OSError, ValueError):
      return {}

   return rows if isinstance(rows, dict) else {}


def is_left_over(rows):
   record = saved_record()

   return bool(record) and all(fankeeper.was_ours(row, record) for row in rows if row["manual"])


def refuse_if_held(rows):
   if not any(row["manual"] for row in rows):
      return

   if is_left_over(rows):
      raise Held(LEFT_OVER, "mac-geek")

   app = fan_app()
   raise Held((app or "Another app") + " holds the fans right now. Set them back to automatic there first. Nothing was changed.", app)


# Reaching the keeper


def ask(message, seconds=60):
   """What the running keeper answers, or None when there is none."""
   with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
      line.settimeout(seconds)
      try:
         if os.lstat(fankeeper.FOLDER).st_uid != ROOT:
            return None

         line.connect(os.path.join(fankeeper.FOLDER, "keeper.sock"))
      except PermissionError:
         raise Refusal("refused", "The fans are held for another user of this Mac.") from None
      except OSError:
         return None

      try:
         line.sendall(json.dumps(message).encode("ascii") + b"\n")
         with line.makefile("r", encoding="ascii") as answer:
            return json.loads(answer.readline(fankeeper.MOST_TEXT))
      except (OSError, ValueError):
         raise Refusal("not_verified", "The fan keeper gave no clear answer. Look at the fans again in a moment.") from None


def refuse_if_shared(found):
   is_mine = found.st_uid in (os.getuid(), 0)
   if not is_mine or found.st_mode & 0o022:
      raise Refusal("refused", "Another user of this Mac can change the files of mac-geek, so they are not run with your password. Nothing was changed.")


def program():
   """The text that runs as root. It is passed along whole, so no file in the plugin folder is run as root."""
   folder = os.path.dirname(os.path.realpath(__file__))
   parts = []
   for name in ("smc.py", "fankeeper.py"):
      with open(os.path.join(folder, name), encoding="ascii") as source:
         refuse_if_shared(os.stat(folder))
         refuse_if_shared(os.fstat(source.fileno()))
         parts.append(source.read())

   return "\n".join(parts)


def command(message):
   """One line for the shell. The empty environment keeps the user's own settings away from root."""
   words = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin:/usr/sbin:/sbin", PYTHON,"-I", "-S", "-c", program(), json.dumps(message)]

   return " ".join(shlex.quote(word) for word in words)


def start_keeper(message):
   """macOS asks for the password. The line reaches AppleScript as an argument, so nothing in it is read as script."""
   import subprocess

   lines = [word for line in SCRIPT for word in ("-e", line)]
   try:
      done = subprocess.run(["/usr/bin/osascript", *lines, command(message)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=PASSWORD_SECONDS)
   except subprocess.TimeoutExpired:
      raise Refusal("timed_out", "The password was not given in time.") from None

   if done.returncode and "-128" in done.stderr:
      raise Refusal("declined", "The password was not given, so nothing was changed.")

   if done.returncode:
      raise Refusal("failed", "macOS did not start the fan change.")

   try:
      return json.loads(done.stdout)
   except ValueError:
      raise Refusal("not_verified", "The fan change gave no clear answer. Look at the fans before trying again.") from None


def deliver(message, sensors):
   answer = ask(message) or start_keeper({**message, "sensors": sensors, "uid": os.getuid()})
   if answer.get("status") not in ("ok", "done"):
      raise Refusal(answer.get("status", "failed"), answer.get("reason", "The fans could not be set."))

   return answer


# Planning


def number(name, value):
   try:
      return int(value)
   except (TypeError, ValueError):
      raise Refusal("refused", name + " must be a whole number.") from None


def points(curve):
   try:
      return json.loads(curve) if isinstance(curve, str) else curve
   except (ValueError, RecursionError):
      raise Refusal("refused", "curve must be JSON such as [[50,20],[70,60],[85,100]].") from None


def speed_of(preset, percent, rpm, curve):
   given = [value for value in (preset, percent, rpm, curve) if value is not None]
   if len(given) != 1:
      raise Refusal("refused", "Give exactly one of preset, percent, rpm or curve.")

   if percent is not None:
      return {"percent": number("percent", percent)}

   if rpm is not None:
      return {"rpm": number("rpm", rpm)}

   if curve is not None:
      return {"curve": points(curve)}

   if preset not in PRESETS:
      raise Refusal("refused", "preset must be one of: " + ", ".join(PRESETS))

   return PRESETS[preset]


def plan_of(preset=None, percent=None, rpm=None, curve=None, fan=None, minutes=None):
   """Everything the change needs, worked out without touching anything."""
   plan = {"fan": None if fan is None else number("fan", fan), **speed_of(preset, percent, rpm, curve)}
   length = MINUTES if minutes is None else number("minutes", minutes)
   try:
      fankeeper.check_message({"do": "set", "plan": plan, "minutes": length, "id": "0" * 8})
   except Wrong as error:
      raise Refusal("refused", str(error)) from None

   rows = read_fans()
   if plan["fan"] not in (None, *(row["fan"] for row in rows)):
      raise Refusal("refused", "This Mac has no fan %d. It has %d, counted from 0." % (plan["fan"], len(rows)))

   if any(row["manual"] is None for row in rows):
      raise Refusal("unavailable", "This Mac does not say who controls its fans, so mac-geek leaves them alone.")

   is_held_here = ask({"do": "status"}) is not None
   if not is_held_here:
      refuse_if_held(rows)

   if not fankeeper.is_full(plan) and not sensor_keys():
      raise Refusal("unavailable", "mac-geek does not know the temperature sensors of this Mac, so it can only set full speed.")

   return {"plan": plan, "minutes": length, "preset": preset, "limits": limits(plan, rows), "held_before_by": "mac-geek" if is_held_here else "macOS"}


def limits(plan, rows):
   """What a speed outside the fan's own limits turns into."""
   chosen = [row for row in rows if plan["fan"] in (None, row["fan"]) and fankeeper.has_limits(row)]

   return ["Fan %d takes %d to %d rpm, so it gets %d." % (row["fan"], row["least_rpm"], row["most_rpm"], fankeeper.clamp(row, plan["rpm"])) for row in chosen if fankeeper.is_clamped(plan, row)]


def line(what):
   plan = what["plan"]
   which = "all fans" if plan["fan"] is None else "fan %d" % plan["fan"]
   if what["preset"]:
      speed = "the " + what["preset"] + " preset"
   elif "percent" in plan:
      speed = "%d percent" % plan["percent"]
   elif "rpm" in plan:
      speed = "%d rpm" % plan["rpm"]
   else:
      speed = "a curve of " + ", ".join("%d C %d percent" % tuple(point) for point in plan["curve"])

   return " ".join(["Set %s to %s for %d minutes." % (which, speed, what["minutes"]), *what["limits"]])


def carry_out(what, run_id=""):
   import actions

   refused.clear()
   result = actions.perform("fans", {**what, "id": secrets.token_hex(4)}, line(what), run_id)
   if result["status"] == "not_applied":
      raise Refusal(refused.get("status", "failed"), result.get("reason", "The fans were not changed."))

   now = ask({"do": "status"}) or {}
   if now.get("status") == "ok":
      result.update(fans=[{name: row[name] for name in ("fan", "target_rpm", "clamped")} for row in now["fans"]], minutes_left=now["minutes_left"])

   return result


# The journal


def side(kind, what):
   """After while the keeper still holds this change, before once macOS has every fan again."""
   now = ask({"do": "status"})
   if now is not None:
      return "after" if what["id"] in [row["id"] for row in now.get("fans", [])] else "other"

   return "other" if any(row["manual"] for row in read_fans()) else "before"


def write(kind, what, target):
   if target == "before":
      give_back()
      return

   try:
      deliver({"do": "set", "plan": what["plan"], "minutes": what["minutes"], "id": what["id"]}, sensor_keys())
   except Refusal as error:
      refused["status"] = error.status
      raise


# Operations


def set_fans(preset=None, percent=None, rpm=None, curve=None, fan=None, minutes=None, confirm=None):
   import consent

   try:
      what = plan_of(preset, percent, rpm, curve, fan, minutes)
   except Held as error:
      return error.result()

   if confirm is None:
      return consent.preview(
         "set_fans",
         what,
         change=line(what),
         held_now_by=what["held_before_by"],
         password="macOS asks for the password, unless mac-geek already holds the fans.",
         ends="macOS gets the fans back when the time is over, when the Mac gets too hot, or with fans_automatic.",
      )

   consent.spend("set_fans", what, confirm)

   return carry_out(what)


def give_back():
   """Automatic for every fan, through the keeper, or with the password when it was killed."""
   if ask({"do": "status"}) is None:
      rows = read_fans()
      if not any(row["manual"] for row in rows):
         return False

      if not is_left_over(rows):
         refuse_if_held(rows)

   deliver({"do": "automatic"}, [])

   return True


def fans_automatic():
   try:
      was_held = give_back()
   except Held as error:
      return error.result()

   rows = read_fans()
   still_held = [row["fan"] for row in rows if row["manual"]]
   if any(row["manual"] is None for row in rows):
      return {"status": "unavailable", "reason": "This Mac does not say who controls its fans."}

   if still_held:
      return {"status": "not_verified", "held": still_held, "reason": "A fan still runs at a fixed speed. Look again in a moment."}

   return {"status": "done" if was_held else "already_set", "now": "macOS controls the fans."}
