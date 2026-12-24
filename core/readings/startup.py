"""Names of the agents that start with this account or with any account, never their paths."""
import os

from observe import Unread, label, run

PERSON_FOLDER = "~/Library/LaunchAgents"
SHARED_FOLDER = "/Library/LaunchAgents"
SHOWN = 12


def declared_name(path, fallback):
   import plistlib

   if not os.path.isfile(path):
      return fallback

   try:
      with open(path, "rb") as source:
         name = plistlib.load(source).get("Label")
   except Exception:
      return fallback

   return name if isinstance(name, str) and name else fallback


def agents(folder):
   """Every agent declared in a folder. A folder that does not exist declares none."""
   folder = os.path.expanduser(folder)
   try:
      files = sorted(name for name in os.listdir(folder) if name.endswith(".plist"))
   except FileNotFoundError:
      return []

   return [declared_name(os.path.join(folder, name), name[:-6]) for name in files]


def listed(folder, prefix):
   names = agents(folder)

   return {prefix + "_agents": [label(name) for name in names[:SHOWN]], prefix + "_agent_count": len(names)}


def person():
   return listed(PERSON_FOLDER, "person")


def shared():
   return listed(SHARED_FOLDER, "shared")


def loaded():
   lines = run("/bin/launchctl", "list").splitlines()
   has_header = bool(lines) and lines[0].startswith("PID")
   if not has_header:
      raise Unread("unavailable")

   running = {line.split("\t")[-1] for line in lines[1:]}
   third_party = [name for name in agents(PERSON_FOLDER) if not name.startswith("com.apple.")]

   return {"person_third_party_loaded": sum(name in running for name in third_party)}


FIXED = {"login_items": "guided"}
READERS = (
   (("person_agents", "person_agent_count"), person),
   (("shared_agents", "shared_agent_count"), shared),
   (("person_third_party_loaded",), loaded),
)
