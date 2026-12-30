"""Look into one area of this Mac at one of three depths, and conclude only what the facts support."""
import functools
import importlib
import shlex
import time

import observe
import registry
from store import Refusal

SECONDS = {"glance": observe.OPERATION_SECONDS, "check": observe.OPERATION_SECONDS, "trace": 45}
AT_ONCE = 6
MOST_BYTES = 3900
SHOWN = 6


def area_module(area):
   return importlib.import_module("diagnosis." + area)


def readers(area, depth):
   """The readers up to a depth. A deeper reader replaces a shallower one that fills the same fields."""
   chosen = []
   for level in registry.DEPTHS[:registry.DEPTHS.index(depth) + 1]:
      for names, reader in area_module(area).READERS.get(level, ()):
         chosen = [pair for pair in chosen if not set(pair[0]) <= set(names)]
         chosen.append((names, reader))

   return chosen


def judge(rules, facts, missing):
   """Draw only the findings whose every needed fact was read."""
   drawn = []
   for rule in rules:
      is_supported = all(name in facts and name not in missing for name in rule.needs)
      sentence = rule.judge(*(facts[name] for name in rule.needs)) if is_supported else None
      if sentence:
         drawn.append((rule, sentence))

   return sorted(drawn, key=lambda pair: pair[0].level != "act")


def examine(area, depth, app=None, only=None, seconds=None):
   """Read an area. With only, just the readers that fill those fields run."""
   module = area_module(area)
   started = time.monotonic()
   usual = module.seconds(depth, SECONDS[depth]) if hasattr(module, "seconds") else SECONDS[depth]
   observe.deadline = started + (usual if seconds is None else min(usual, seconds))

   reasons = {}
   try:
      chosen = [(names, reader) for names, reader in readers(area, depth) if only is None or set(names) & set(only)]
      if hasattr(module, "target"):
         found = module.target(app)
         chosen = [(names, functools.partial(reader, found)) for names, reader in chosen]

      result = observe.collect(chosen, reasons, at_once=AT_ONCE)
   finally:
      observe.deadline = None

   result["reasons"] = reasons
   result["drawn"] = judge(module.RULES, result["facts"], result["missing"])

   return result


def trim(result, facts, shown=SHOWN):
   """Shorten the lists in facts, a part of result, to fit the size limit. Say how many entries each one lost."""
   left_out = {}
   limits = {name: shown for name, value in facts.items() if isinstance(value, list)}
   full = {name: facts[name] for name in limits}

   while True:
      for name, limit in limits.items():
         facts[name] = full[name][:limit]
         total = facts.get(name.rstrip("s") + "_count") or len(full[name])
         shown_names = min(limit, len(full[name]))
         if total > shown_names:
            left_out[name] = total - shown_names

      if left_out:
         result["left_out"] = left_out

      is_small = len(registry.encode(result).encode("utf-8")) <= MOST_BYTES
      widest = max(limits, key=lambda name: len(registry.encode(facts[name])), default=None)
      if is_small or widest is None or limits[widest] == 0:
         return result

      limits[widest] = min(limits[widest], len(full[widest])) - 1


def next_command(area, depth, app, drawn):
   named = next((rule.next for rule, _ in drawn if rule.next), None)
   if named:
      return named

   deeper = registry.DEPTHS.index(depth) + 1
   if deeper == len(registry.DEPTHS):
      return None

   command = "diagnose area=" + area + " depth=" + registry.DEPTHS[deeper]

   return command + " app=" + shlex.quote(app) if app else command


def check_app(area, app):
   needs_app = area == "app"
   if needs_app and not app:
      raise Refusal("refused", "area=app also needs app=NAME, the name shown in the Applications folder.")

   if app and not needs_app:
      raise Refusal("refused", "app= only goes with area=app.")


def diagnose(area, depth="check", app=None):
   check_app(area, app)
   found = examine(area, depth, app)
   drawn = found.pop("drawn")

   result = {
      **found,
      "area": area,
      "depth": depth,
      "findings": [{"level": rule.level, "what": sentence} for rule, sentence in drawn],
      "next": next_command(area, depth, app, drawn),
   }

   return trim(result, result["facts"])
