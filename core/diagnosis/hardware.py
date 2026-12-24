"""What this Mac is made of and what is plugged in, without any serial number."""
import json

from diagnosis import storage
from diagnosis.rules import Rule, say
from observe import run
from readings import baseline, displays, power
from readings.audio import short_name


def tree(kind):
   return json.loads(run("/usr/sbin/system_profiler", kind, "-json"))[kind]


def below(items):
   """Every device under a bus, also the ones behind a hub."""
   for item in items:
      yield item
      yield from below(item.get("_items", ()))


def usb():
   buses = tree("SPUSBHostDataType")
   names = sorted(short_name(device["_name"]) for bus in buses for device in below(bus.get("_items", ())))

   return {"usb_devices": names, "usb_device_count": len(names)}


def thunderbolt():
   names = sorted(short_name(device["_name"]) for bus in tree("SPThunderboltDataType") for device in below(bus.get("_items", ())))

   return {"thunderbolt_devices": names}


READERS = {
   "glance": ((("model",), baseline.model), (("chip", "architecture"), baseline.chip), (("memory_gib",), baseline.memory), (("display_count",), displays.count)),
   "check": ((("displays",), displays.screens), (("usb_devices", "usb_device_count"), usb), (("thunderbolt_devices",), thunderbolt), (("disk_health",), storage.disk_health)),
   "trace": ((power.HEALTH_FIELDS, power.health),),
}
RULES = (
   Rule("disk-failing", "act", ("disk_health",), lambda state: say("Fail" in state, "The internal disk reports that it is failing, so back up now."), "guide topic=backup"),
   Rule("battery-service", "act", ("battery_condition",), lambda condition: say(condition == power.SERVICE, "macOS recommends service for the battery."), "guide topic=battery"),
)
