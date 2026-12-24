"""Battery, heat, what keeps the Mac awake, what woke it and which programs use the most energy."""
import re

from diagnosis import programs
from diagnosis.rules import Rule, say
from observe import Unread, label, run, sysctl_text
from readings import power

HOLDS = ("PreventUserIdleSystemSleep", "NoIdleSleepAssertion", "PreventSystemSleep", "PreventUserIdleDisplaySleep", "NoDisplaySleepAssertion")
AWAKE_FIELDS = ("keeping_awake", "keeping_awake_count", "awake_holders")
WAKES = (
   ("a scheduled task", "rtc|alarm|calendar"),
   ("the lid", "lid"),
   ("a USB device", "usb"),
   ("the network", "wlan|wifi|en0|lan"),
   ("a Bluetooth device", "bluetooth|bt\\b"),
   ("a key, the trackpad or the power button", "hid|keyboard|trackpad|button|useractivity"),
)


def parse_holds(output):
   """Programs that stop idle sleep. powerd is left out, because it only says that the screen is on."""
   if "Listed by owning process" not in output:
      raise Unread("unavailable")

   names = []
   for identifier, short_name, hold in re.findall(r"^ +pid (\d+)\((.*?)\): \[\w+\] [\d:]+ (\w+) named", output, re.MULTILINE):
      if hold in HOLDS and short_name != "powerd":
         names.append(programs.program(int(identifier), short_name))

   return sorted(set(names), key=str.lower)


def parse_holders(output):
   """Each program that stops idle sleep with its longest hold, and the program it holds for when macOS names one."""
   longest = {}
   blocks = re.split(r"^(?= +pid \d+\()", output, flags=re.MULTILINE)
   for block in blocks:
      found = re.match(r" +pid (\d+)\((.*?)\): \[\w+\] (\d+):(\d\d):\d\d (\w+) named", block)
      is_hold = found and found.group(5) in HOLDS and found.group(2) != "powerd"
      if not is_hold:
         continue

      behind = re.search(r"^\s+Created for PID: (\d+)", block, re.MULTILINE)
      behind_name = programs.program(int(behind.group(1)), "") if behind else ""
      key = (programs.program(int(found.group(1)), found.group(2)), behind_name)
      longest[key] = max(longest.get(key, 0), int(found.group(3)) * 60 + int(found.group(4)))

   rows = sorted(longest.items(), key=lambda pair: (-pair[1], pair[0]))

   return [{"name": name, "minutes": minutes, **({"for": behind} if behind else {})} for (name, behind), minutes in rows]


def awake():
   output = run("/usr/bin/pmset", "-g", "assertions")
   names = parse_holds(output)

   return {"keeping_awake": names, "keeping_awake_count": len(names), "awake_holders": parse_holders(output)}


def explain_wake(text):
   if not text.strip():
      return "none"

   return next((meaning for meaning, pattern in WAKES if re.search(pattern, text, re.IGNORECASE)), "other")


def wake():
   return {"last_wake_by": explain_wake(sysctl_text("kern.wakereason"))}


def energy():
   """Energy is the score that top gives. It compares programs and is not a number of watts."""
   rows = programs.highest(programs.usage(5), "energy")

   return {
      "top_energy": [{"name": label(programs.name_of(row)), "score": row["energy"]} for row in rows],
      "highest_energy_score": rows[0]["energy"],
   }


READERS = {
   "glance": ((power.CHARGE_FIELDS, power.charge), (("thermal_state", "low_power_mode"), power.heat)),
   "check": ((power.HEALTH_FIELDS, power.health), (AWAKE_FIELDS, awake), (("last_wake_by",), wake)),
   "trace": ((("top_energy", "highest_energy_score"), energy),),
}
RULES = (
   Rule("battery-service", "act", ("battery_condition",), lambda condition: say(condition == power.SERVICE, "macOS recommends service for the battery."), "guide topic=battery"),
   Rule("hot", "act", ("thermal_state",), lambda state: say(state in ("serious", "critical"), "The Mac is hot enough to slow down."), "guide topic=heat"),
   Rule("low-charge", "act", ("source", "charge_percent"), lambda source, percent: say(source == "battery" and isinstance(percent, int) and percent <= 10, "The battery is at %s percent and not plugged in." % percent)),
   Rule("worn", "watch", ("max_capacity_percent",), lambda percent: say(isinstance(percent, int) and percent < 80, "The battery holds %s percent of its first capacity." % percent), "guide topic=battery"),
   Rule("held-awake", "watch", ("keeping_awake", "keeping_awake_count"), lambda names, count: say(count, "%s program(s) keep the Mac from sleeping on its own, first %s." % (count, names[0]) if names else None), "follow problem=wont-sleep"),
   Rule("energy", "watch", ("top_energy", "highest_energy_score"), lambda rows, score: say(score >= 50, "%s uses the most energy now." % rows[0]["name"])),
)
