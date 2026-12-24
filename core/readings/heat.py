"""Temperatures inside the Mac and how fast the fans turn."""
import sensors
import smc
from observe import Unread

BATTERY_KEYS = ("TB0T", "TB1T", "TB2T")
TEMPERATURE_FIELDS = ("cpu_hottest_c", "cpu_average_c", "gpu_hottest_c", "gpu_average_c")
COVERS = "Temperatures are read from inside the chip, so a high one under load is not by itself a fault."


def from_chip(read):
   try:
      with smc.Chip() as chip:
         return read(chip)
   except smc.ChipError:
      raise Unread("unavailable") from None


def temperatures():
   keys = sensors.keys_for(sensors.chip_name())
   if not (keys["cpu"] or keys["gpu"]):
      raise Unread("unavailable")

   measured = from_chip(lambda chip: sensors.measure(chip, keys))

   return {name + "_c": value for name, value in measured.items()}


def battery():
   values = from_chip(lambda chip: sensors.plausible(chip, BATTERY_KEYS))

   return {"battery_c": round(max(values)) if values else None}


def fan_row(row):
   rpm, least, most = row["rpm"], row["least_rpm"], row["most_rpm"]
   has_range = None not in (rpm, least, most) and most > least
   percent = min(100, max(0, round(100 * (rpm - least) / (most - least)))) if has_range else None

   return {"fan": row["fan"], "rpm": None if rpm is None else round(rpm), "percent": percent, "manual": row["manual"]}


def rows_of(chip):
   if chip.read("FNum") is None:
      return None

   return [fan_row(row) for row in smc.fans(chip)] or "none"


def fans():
   return {"fans": from_chip(rows_of)}


READERS = (
   (TEMPERATURE_FIELDS, temperatures),
   (("battery_c",), battery),
   (("fans",), fans),
)
