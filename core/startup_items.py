"""Whether one background item of this account starts at login. The one that runs now is left alone."""
import os
import plistlib
import re

import actions
import observe
from readings import startup
from store import Refusal

LAUNCHCTL = "/bin/launchctl"


def account():
   return "gui/%d" % os.getuid()


def declared():
   """Each item in the person's own folder, and whether its own file switches it off."""
   folder = os.path.expanduser(startup.PERSON_FOLDER)
   found = {}
   for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
      if not name.endswith(".plist"):
         continue

      try:
         with open(os.path.join(folder, name), "rb") as saved:
            job = plistlib.load(saved)
      except Exception:
         continue

      title = job.get("Label") if isinstance(job, dict) else None
      if isinstance(title, str) and re.fullmatch(r"[\w.+-]{1,200}", title):
         found[title] = job.get("Disabled") is True

   return found


def state(title):
   """macOS keeps its own switch for each item, which wins over the file of the item."""
   try:
      output = observe.run(LAUNCHCTL, "print-disabled", account())
   except observe.Unread as error:
      raise Refusal(error.status, "macOS did not say which background items are off.") from None

   if "disabled services" not in output:
      raise Refusal("unavailable", "macOS did not say which background items are off.")

   switch = re.search(r'"' + re.escape(title) + r'" => (disabled|enabled|true|false)', output)
   is_off = switch.group(1) in ("disabled", "true") if switch else declared().get(title, False)

   return "off" if is_off else "on"


def named(name):
   titles = list(declared())
   wanted = name.casefold()
   exact = [title for title in titles if title.casefold() == wanted]
   matches = exact or [title for title in titles if wanted in title.casefold()]
   if not matches:
      raise Refusal("not_found", "No background item of this account is called " + name + ". observe kind=startup lists them. Login items and items for every account are changed in System Settings, General, Login Items.")

   if len(matches) > 1:
      raise Refusal("ambiguous", "Several background items fit: " + ", ".join(map(observe.label, matches[:6])) + ". Use one whole name.")

   if matches[0].startswith("com.apple."):
      raise Refusal("off_limits", "That item belongs to macOS.")

   return matches[0]


def plan(name, value):
   title = named(name)

   return {"title": title, "before": state(title), "after": value}


def line(what):
   ending = "It keeps running until the next login." if what["after"] == "off" else "It starts at the next login."

   return "Let " + what["title"] + " start at login: " + what["after"] + ". " + ending


def side(kind, what):
   now = state(what["title"])

   return "after" if now == what["after"] else "before"


def write(kind, what, target):
   verb = "disable" if what[target] == "off" else "enable"
   try:
      observe.run(LAUNCHCTL, verb, account() + "/" + what["title"])
   except observe.Unread as error:
      raise Refusal(error.status, "macOS did not switch that item.") from None


def switch(what, run_id=""):
   if what["before"] == what["after"]:
      return {"status": "already_set", "item": what["title"], "starts_at_login": what["after"]}

   return actions.perform("agent", what, "Start " + what["title"] + " at login: " + what["after"], run_id)
