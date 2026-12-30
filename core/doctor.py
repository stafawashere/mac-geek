"""Check that mac-geek itself can work: permissions, the helper, its saved files and its recipes. Shows no prompt and changes nothing."""
import platform

import actions
import catalogue
import native
import packs
import tasks
from store import Refusal

WHERE = "The person can allow it for the app that runs Claude Code under Privacy & Security, "


def row(name, state, fix=None):
   found = {"check": name, "state": state}
   if fix:
      found["fix"] = fix

   return found


def tried(name, check):
   try:
      return check()
   except Refusal as error:
      return row(name, error.status, str(error))
   except (OSError, ValueError) as error:
      return row(name, "failed", type(error).__name__)


def accessibility():
   is_allowed = native.is_trusted()

   return row("accessibility", "ok" if is_allowed else "denied", None if is_allowed else WHERE + native.control_permission() + ". Seeing, pressing and typing need it.")


def screen_pictures():
   is_allowed = tasks.may_capture()

   return row("screen recording", "ok" if is_allowed else "denied", None if is_allowed else WHERE + "Screen & System Audio Recording. Reading words in a picture needs it.")


def helper():
   import companion

   if companion.built_path():
      return row("helper", "ok" if companion.permissions()["status"] == "ok" else "failed")

   companion.compiler()

   return row("helper", "not_built_yet", "It is built the first time it is needed, which takes about half a minute.")


def automation():
   """What macOS says about each app. Only the apps that are open can be asked about."""
   states = {}
   for name, bundle in packs.APPS.values():
      states.setdefault(packs.permission(bundle), []).append(name)

   found = {"check": "controlling apps", "state": next((state for state in ("denied", "no_answer") if state in states), "ok"), **states}
   if "denied" in states:
      found["fix"] = WHERE + "Automation."
   elif "no_answer" in states:
      found["fix"] = "Quit and open again: " + ", ".join(states["no_answer"]) + "."

   return found


def journal():
   rows = actions.load(actions.journal())
   unfinished = sum(one["state"] in actions.UNFINISHED for one in rows)

   return row("undo journal", "unfinished" if unfinished else "ok", "An action was cut short. The next action or undo settles it." if unfinished else None)


def recipes():
   listed = catalogue.shipped()
   kept = catalogue.taught().load() or {}
   broken = [name for name, recipe in listed.items() if catalogue.faults(name, recipe)]
   broken += [name for name, recipe in kept.items() if catalogue.faults(name, recipe, is_own=True)]
   version = platform.mac_ver()[0].split(".")[0]
   other = sum(1 for recipe in listed.values() if recipe.get("tested") and recipe["tested"].split(".")[0] != version)
   found = row("recipes", "damaged" if broken else "ok", "Teach these again: " + ", ".join(broken) if broken else None)
   found.update(shipped=len(listed), taught=len(kept), not_verified=sum(recipe.get("tested") is None for recipe in listed.values()))
   if other:
      found["tested_on_another_macos"] = other

   return found


def learning():
   import learn
   import usage

   kept = learn.state()
   usage.load()

   return row("learning", "off" if learn.is_switched_off(kept) else "ok")


CHECKS = {"accessibility": accessibility, "screen recording": screen_pictures, "helper": helper, "controlling apps": automation, "undo journal": journal, "recipes": recipes, "learning": learning}
FINE = ("ok", "not_built_yet", "off")


def doctor():
   rows = [tried(name, check) for name, check in CHECKS.items()]

   return {"status": "ok" if all(one["state"] in FINE for one in rows) else "partial", "macos": platform.mac_ver()[0], "python": platform.python_version(), "checks": rows}
