"""Small snapshots of this Mac, and what changed since the newest one."""
import time

import diagnose
import observe
from diagnosis import security, software
from observe import label
from readings import baseline as machine
from readings import power, space, startup
from store import Refusal, Store

KEPT = 12
LISTED = 12
SMALLEST_GB = 1
KINDS = {
   "macos": str, "build": str, "free_gb": (int, float), "max_capacity_percent": (int, str), "battery_condition": str,
   "filevault": str, "system_integrity": str, "gatekeeper": str, "firewall": str, "installs_security_files": str,
   "person_agents": list, "shared_agents": list, "apps": dict,
}


def apps():
   versions = {}
   for app in software.installed():
      versions.setdefault(label(app["_name"]), []).append(label(app.get("version") or "unknown", 24))

   return {"apps": {name: " and ".join(sorted(found)) for name, found in versions.items()}}


def agents(folder, field):
   return lambda: {field: sorted({label(name) for name in startup.agents(folder)})}


READERS = (
   (("macos",), machine.version),
   (("build",), machine.build),
   (("free_gb",), space.volume),
   (("max_capacity_percent", "battery_condition"), power.health),
   (("filevault",), security.filevault),
   (("system_integrity",), security.integrity),
   (("gatekeeper",), security.gatekeeper),
   (("firewall",), security.firewall),
   (("installs_security_files",), security.updates),
   (("person_agents",), agents(startup.PERSON_FOLDER, "person_agents")),
   (("shared_agents",), agents(startup.SHARED_FOLDER, "shared_agents")),
   (("apps",), apps),
)


def saved_file():
   return Store("baselines.json", list)


def is_sound(row):
   has_shape = isinstance(row, dict) and set(row) == {"on", "facts"} and isinstance(row["on"], str) and isinstance(row["facts"], dict)

   return has_shape and all(name in KINDS and isinstance(value, KINDS[name]) for name, value in row["facts"].items())


def load(saved):
   rows = saved.load() or []
   if not all(is_sound(row) for row in rows):
      raise Refusal("damaged", "baselines.json has an entry mac-geek did not write. It was left unchanged. Move it aside to start again.")

   return rows


def take():
   observe.deadline = time.monotonic() + observe.OPERATION_SECONDS
   reasons = {}
   try:
      return observe.collect(READERS, reasons), reasons
   finally:
      observe.deadline = None


def difference(field, before, after):
   """List what changed in one field that both snapshots hold."""
   if isinstance(before, dict):
      rows = [{"field": field, "name": name, "change": "removed", "before": before[name]} for name in sorted(set(before) - set(after))]
      rows += [{"field": field, "name": name, "change": "added", "after": after[name]} for name in sorted(set(after) - set(before))]
      both = sorted(name for name in set(before) & set(after) if before[name] != after[name])

      return rows + [{"field": field, "name": name, "change": "changed", "before": before[name], "after": after[name]} for name in both]

   if isinstance(before, list):
      rows = [{"field": field, "name": name, "change": "removed"} for name in sorted(set(before) - set(after))]

      return rows + [{"field": field, "name": name, "change": "added"} for name in sorted(set(after) - set(before))]

   is_noise = field == "free_gb" and abs(after - before) < SMALLEST_GB
   if before == after or is_noise:
      return []

   return [{"field": field, "change": "changed", "before": before, "after": after}]


def compare():
   rows = load(saved_file())
   if not rows:
      return {"status": "nothing_saved", "next": "baseline do=save"}

   now, reasons = take()
   before, after = rows[-1]["facts"], now["facts"]
   not_compared = sorted(name for name in KINDS if before.get(name) is None or after.get(name) is None)
   changes = [row for name in KINDS if name not in not_compared for row in difference(name, before[name], after[name])]
   is_blind = len(not_compared) == len(KINDS)
   status = now["status"] if is_blind and now["status"] != "ok" else "partial" if not_compared else "ok"
   result = {"status": status, "since": rows[-1]["on"], "changes": changes, "not_compared": not_compared, "reasons": reasons}

   return diagnose.trim(result, result, LISTED)


def save():
   now, reasons = take()
   facts = {name: value for name, value in now["facts"].items() if value is not None}
   if not facts:
      return {"status": now["status"], "saved": False, "missing": now["missing"], "reasons": reasons}

   saved = saved_file()
   with saved.locked():
      rows = (load(saved) + [{"on": time.strftime("%Y-%m-%d %H:%M"), "facts": facts}])[-KEPT:]
      saved.save(rows)

   return {"status": now["status"], "saved": True, "kept": len(rows), "missing": now["missing"], "reasons": reasons}


def baseline(do):
   return {"save": save, "compare": compare}[do]()


def count():
   return len(load(saved_file()))


def clear():
   """Delete every snapshot and return how many there were."""
   saved = saved_file()
   if not load(saved):
      return 0

   with saved.locked():
      rows = load(saved)
      saved.remove()

      return len(rows)
