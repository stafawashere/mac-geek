"""Which temperature keys each chip has, and the hottest and average of what they read.

The key tables and the average and hottest logic follow Stats by Serhiy Mytrovtsiy, MIT licence, see docs/third-party.md.
"""
import re

from observe import sysctl_text

PLAUSIBLE = (10, 120)
PARTS = ("cpu", "gpu")
CORES = {
   1: {"efficiency": "Tp09 Tp0T", "performance": "Tp01 Tp05 Tp0D Tp0H Tp0L Tp0P Tp0X Tp0b"},
   2: {"efficiency": "Tp1h Tp1t Tp1p Tp1l", "performance": "Tp01 Tp05 Tp09 Tp0D Tp0X Tp0b Tp0f Tp0j"},
   3: {"efficiency": "Te05 Te0L Te0P Te0S", "performance": "Tf04 Tf09 Tf0A Tf0B Tf0D Tf0E Tf44 Tf49 Tf4A Tf4B Tf4D Tf4E"},
   4: {"efficiency": "Te05 Te0S Te09 Te0H", "performance": "Tp01 Tp05 Tp09 Tp0D Tp0V Tp0Y Tp0b Tp0e"},
   5: {"super": "Tp00 Tp04 Tp08 Tp0C Tp0G Tp0K", "performance": "Tp0O Tp0R Tp0U Tp0X Tp0a Tp0d Tp0g Tp0j Tp0m Tp0p Tp0u Tp0y"},
   6: {"super": "Tp0j Tp0g Tp09 Tp07", "performance": "Tp0m Tp0L Tp0I Tp0d Tp0E Tp0G Tp0b Tp05", "efficiency": "Te07 Te08 Te09 Te0c Te0h Te0i"},
}
GRAPHICS = {
   1: "Tg05 Tg0D Tg0L Tg0T",
   2: "Tg0f Tg0j",
   3: "Tf14 Tf18 Tf19 Tf1A Tf24 Tf28 Tf29 Tf2A",
   5: "Tg0U Tg0X Tg0d Tg0g Tg0j Tg1Y Tg1c Tg1g",
   6: "Tg1e Tg0d Tg0c Tg0b Tg1c Tg1d Tg07 Tg1f Tg09 Tg0a Tg1g Tg1h",
}
M4_GRAPHICS_SHARED = "Tg0K Tg0L Tg0d Tg0e Tg0j Tg0k"
M4_GRAPHICS_BASE = "Tg0G Tg0H"
M4_GRAPHICS_LARGE = "Tg1U Tg1k"


def chip_name():
   return sysctl_text("machdep.cpu.brand_string")


def numbered(keys, title):
   return {key: "%s %s" % (title, number) for number, key in enumerate(keys, 1)}


def intel_keys():
   cores = [("TC%d%s" % (core, case), "CPU core %d" % (core + 1)) for core in range(10) for case in "cC"]
   dies = [("TCAC", "CPU A core die"), ("TCBC", "CPU B core die")]
   graphics = {"TCGC": "GPU Intel Graphics", "TG0D": "GPU diode", "TGDD": "GPU AMD Radeon"}

   return {"cpu": dict(dies + cores), "gpu": graphics}


def keys_for(name):
   if re.search(r"\bIntel\b", name):
      return intel_keys()

   found = re.search(r"\bM([1-6])\b", name)
   if not found:
      return {"cpu": {}, "gpu": {}}

   generation = int(found.group(1))
   cpu = {}
   for kind, keys in CORES[generation].items():
      cpu.update(numbered(keys.split(), "CPU %s core" % kind))

   if generation == 4:
      is_large = bool(re.search(r"\b(Pro|Max|Ultra)\b", name))
      graphics = (M4_GRAPHICS_LARGE if is_large else M4_GRAPHICS_BASE) + " " + M4_GRAPHICS_SHARED
   else:
      graphics = GRAPHICS[generation]

   return {"cpu": cpu, "gpu": numbered(graphics.split(), "GPU")}


def plausible(chip, keys):
   """The readings of these keys that can be a temperature in Celsius."""
   least, most = PLAUSIBLE
   values = [chip.read(key) for key in keys]

   return [value for value in values if value is not None and least <= value <= most]


def measure(chip, keys):
   result = {}
   for part in PARTS:
      values = plausible(chip, keys[part])
      result[part + "_hottest"] = round(max(values)) if values else None
      result[part + "_average"] = round(sum(values) / len(values)) if values else None

   return result
