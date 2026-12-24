"""Power source, charge, battery health, heat and low power mode."""
import ctypes
import re

from observe import Unread, run

SOURCES = {"AC Power": "adapter", "Battery Power": "battery", "UPS Power": "ups"}
THERMAL = ("nominal", "fair", "serious", "critical")
FILLING = ("charging", "finishing charge")
SERVICE = "Service Recommended"
CONDITIONS = {"Good": "Normal", "Fair": SERVICE, "Poor": SERVICE, "Check Battery": SERVICE}
AT_REST = ("charged", "AC attached")
CHARGE_FIELDS = ("source", "charge_percent", "charging", "minutes_remaining")
HEALTH_FIELDS = ("battery_condition", "cycle_count", "max_capacity_percent")


def parse_charge(output):
   source = re.search(r"drawing from '([^']+)'", output)
   if not source:
      raise Unread("unavailable")

   facts = {"source": SOURCES.get(source.group(1))}
   battery = re.search(r"InternalBattery[^\t\n]*\t(\d+)%; ([^;\n]+);([^\n]*)", output)

   if not battery:
      has_unread_battery = "InternalBattery" in output
      if not has_unread_battery:
         facts.update(dict.fromkeys(CHARGE_FIELDS[1:], "none"))

      return facts

   percent, state, rest = battery.groups()
   estimate = re.search(r"(\d+):(\d\d) remaining", rest)
   minutes = int(estimate.group(1)) * 60 + int(estimate.group(2)) if estimate else 0

   facts["charge_percent"] = int(percent)
   facts["charging"] = state in FILLING
   facts["minutes_remaining"] = "none" if state in AT_REST else minutes or None

   return facts


def parse_health(output):
   import json

   sections = {section.get("_name"): section for section in json.loads(output)["SPPowerDataType"]}
   if "sppower_information" not in sections:
      raise Unread("unavailable")

   battery = sections.get("spbattery_information")
   if battery is None:
      return dict.fromkeys(HEALTH_FIELDS, "none")

   health = battery.get("sppower_battery_health_info", {})
   condition = health.get("sppower_battery_health")
   capacity = health.get("sppower_battery_health_maximum_capacity")

   return {
      "battery_condition": CONDITIONS.get(condition),
      "cycle_count": health.get("sppower_battery_cycle_count"),
      "max_capacity_percent": int(capacity.rstrip("%")) if capacity else None,
   }


def process_info():
   """Thermal state number and low power flag from the shared NSProcessInfo."""
   ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
   objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
   reference = ctypes.c_void_p

   find_class = objc.objc_getClass
   find_class.restype = reference
   find_class.argtypes = [ctypes.c_char_p]
   selector = objc.sel_registerName
   selector.restype = reference
   selector.argtypes = [ctypes.c_char_p]
   responds = objc.class_respondsToSelector
   responds.restype = ctypes.c_bool
   responds.argtypes = [reference, reference]
   address = ctypes.cast(objc.objc_msgSend, reference).value

   def send(kind, target, name):
      return ctypes.CFUNCTYPE(kind, reference, reference)(address)(target, selector(name))

   owner = find_class(b"NSProcessInfo")
   shared = send(reference, owner, b"processInfo")
   if not shared:
      raise Unread("unavailable")

   knows_low_power = responds(owner, selector(b"isLowPowerModeEnabled"))
   low_power = send(ctypes.c_bool, shared, b"isLowPowerModeEnabled") if knows_low_power else None

   return send(ctypes.c_long, shared, b"thermalState"), low_power


def charge():
   return parse_charge(run("/usr/bin/pmset", "-g", "batt"))


def health():
   return parse_health(run("/usr/sbin/system_profiler", "SPPowerDataType", "-json"))


def heat():
   thermal, low_power = process_info()
   is_known = 0 <= thermal < len(THERMAL)

   return {"thermal_state": THERMAL[thermal] if is_known else None, "low_power_mode": low_power}


READERS = (
   (CHARGE_FIELDS, charge),
   (HEALTH_FIELDS, health),
   (("thermal_state", "low_power_mode"), heat),
)
