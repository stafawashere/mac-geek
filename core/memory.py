"""What the person agreed to keep: preferences and past fixes, in one private file."""
import contextlib
import datetime
import importlib
import itertools
import os
import re

import observe
import registry
from store import Refusal, Store, data_root

SCHEMA = 2
EPISODE_LIMIT = 200
RECALL_BYTES = 1500
SHOWN_EPISODES = 10
SHOWN_CHANGES = 5
KEPT_ELSEWHERE = (("changes", "change"), ("settings_copies", "appsettings"), ("changes", "actions"), ("changes", "sessions"), ("snapshots", "snapshots"), ("previews", "consent"), ("recipes", "teach"), ("learned", "learn"), ("note_texts", "packs"), ("folder_sizes", "diagnosis.storage"))
SOURCES = ("asked", "imported")
EPISODE = {"id", "on", "problem", "tried", "result", "os", "model", "expires"}
SHOWN = ("id", "on", "problem", "tried", "result")
DAMAGED = "profile.json has an entry mac-geek did not write, or comes from another version. It was left unchanged. Move it aside to start again."


def today():
   return datetime.date.today().isoformat()


def year_after(day):
   start = datetime.date.fromisoformat(day)
   try:
      return start.replace(year=start.year + 1).isoformat()
   except ValueError:
      return start.replace(year=start.year + 1, day=28).isoformat()


def is_day(value):
   is_shaped = isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value) is not None
   if not is_shaped:
      return False

   try:
      return datetime.date.fromisoformat(value).year < 9999
   except ValueError:
      return False


def is_text(value):
   is_plain = isinstance(value, str) and value.strip() != "" and value.isprintable()

   return is_plain and len(value) <= 120


def is_text_or_none(value):
   return value is None or is_text(value)


def is_listed(field, value):
   return isinstance(value, str) and value in registry.PREFERENCES.get(field, ())


def is_device(value):
   has_fields = isinstance(value, dict) and set(value) == {"model", "os", "seen"}

   return has_fields and is_text_or_none(value["model"]) and is_text_or_none(value["os"]) and is_day(value["seen"])


def is_preference(field, kept):
   has_fields = isinstance(kept, dict) and set(kept) == {"value", "from", "on"}
   if not has_fields:
      return False

   is_dated = kept["on"] is None or is_day(kept["on"])

   return is_listed(field, kept["value"]) and kept["from"] in SOURCES and is_dated


def is_episode(row):
   has_fields = isinstance(row, dict) and set(row) == EPISODE
   if not has_fields:
      return False

   has_id = isinstance(row["id"], str) and re.fullmatch(r"e[1-9][0-9]{0,8}", row["id"]) is not None
   has_words = is_text(row["problem"]) and is_text(row["tried"]) and row["result"] in registry.RESULTS
   has_place = is_text_or_none(row["os"]) and is_text_or_none(row["model"])
   has_days = is_day(row["on"]) and is_day(row["expires"])

   return has_id and has_words and has_place and has_days


def is_sound(kept):
   is_current = type(kept.get("schema")) is int and kept["schema"] == SCHEMA
   has_fields = set(kept) - {"imported"} == {"schema", "device", "preferences", "episodes"}
   if not (is_current and has_fields):
      return False

   preferences, episodes, imported = kept["preferences"], kept["episodes"], kept.get("imported", [])
   has_kinds = isinstance(preferences, dict) and isinstance(episodes, list) and isinstance(imported, list)
   if not has_kinds:
      return False

   has_rows = all(is_episode(row) for row in episodes) and len({row["id"] for row in episodes}) == len(episodes)
   has_marks = all(isinstance(mark, str) and re.fullmatch("[0-9a-f]{16}", mark) for mark in imported)
   has_preferences = all(is_preference(field, value) for field, value in preferences.items())

   return is_device(kept["device"]) and has_rows and has_marks and has_preferences


def profile():
   return Store("profile.json", dict)


def load(saved):
   kept = saved.load()
   if kept is not None and not is_sound(kept):
      raise Refusal("damaged", DAMAGED)

   return kept


def reading(name):
   try:
      return observe.sysctl_text(name) or None
   except observe.Unread:
      return None


def this_mac():
   return {"model": reading("hw.model"), "os": reading("kern.osproductversion"), "seen": today()}


def blank():
   return {"schema": SCHEMA, "device": this_mac(), "preferences": {}, "episodes": []}


def live(episodes):
   return [row for row in episodes if row["expires"] > today()]


def by_age(row):
   return row["on"], int(row["id"][1:])


def has_old_profile():
   return os.path.lexists(os.path.join(data_root(), "optimal-v1", "profile.json"))


@contextlib.contextmanager
def editing():
   """Yield the profile under its lock and save it when the block ends without an error."""
   saved = profile()
   with saved.locked():
      kept = load(saved) or blank()
      yield kept

      kept["episodes"] = live(kept["episodes"])
      kept["device"] = this_mac()
      saved.save(kept)


def add_episode(kept, row):
   """Give the row the next id and drop the oldest rows over the limit."""
   number = max([int(other["id"][1:]) for other in kept["episodes"]], default=0) + 1
   added = {**row, "id": "e" + str(number), "expires": year_after(row["on"])}
   older = sorted(live(kept["episodes"]), key=by_age)
   kept["episodes"] = older[-(EPISODE_LIMIT - 1):] + [added]

   return added


def remember(field, value, tried=None, result=None):
   if field == "problem":
      return remember_problem(value, tried, result)

   if tried is not None or result is not None:
      raise Refusal("refused", "tried and result only go with field=problem.")

   if not is_listed(field, value):
      raise Refusal("refused", field + " must be one of: " + ", ".join(registry.PREFERENCES.get(field, ())))

   stored = {"value": value, "from": "asked", "on": today()}
   with editing() as kept:
      kept["preferences"][field] = stored

   return {"status": "ok", "stored": {"field": field, **stored}}


def remember_problem(problem, tried, result):
   if tried is None or result is None:
      raise Refusal("refused", "field=problem also needs tried and result.")

   mac = this_mac()
   row = {"on": today(), "problem": problem, "tried": tried, "result": result, "os": mac["os"], "model": mac["model"]}
   if not is_episode({**row, "id": "e1", "expires": row["on"]}):
      raise Refusal("refused", "problem and tried must be plain text of at most 120 characters, and result one of: " + ", ".join(registry.RESULTS))

   told = ("on", "problem", "tried", "result")
   with editing() as kept:
      same = [other for other in kept["episodes"] if all(other[name] == row[name] for name in told)]
      stored = same[0] if same else add_episode(kept, row)

   return {"status": "ok", "stored": stored}


def shown_episode(row, mac):
   shown = {name: row[name] for name in SHOWN}
   is_known = None not in (row["model"], row["os"], mac["model"], mac["os"])
   is_same_mac = is_known and row["model"] == mac["model"]
   is_same_system = is_known and row["os"].split(".")[0] == mac["os"].split(".")[0]

   if not (is_same_mac and is_same_system):
      shown["context_only"] = True

   return shown


def recall():
   import actions
   import change

   kept = load(profile()) or {"device": None, "preferences": {}, "episodes": []}
   mac = this_mac()
   episodes = [shown_episode(row, mac) for row in sorted(live(kept["episodes"]), key=by_age, reverse=True)]
   found = {"status": "ok", "device": kept["device"], "preferences": kept["preferences"], "episodes": [], "changes": []}

   try:
      changes = sorted(change.history() + actions.history(), key=lambda row: row["on"])[::-1]
   except Refusal:
      changes = []
      found.update(status="partial", missing=["changes"])

   found["older"] = len(episodes) + len(changes)
   newest = itertools.zip_longest(episodes[:SHOWN_EPISODES], changes[:SHOWN_CHANGES])
   for pair in newest:
      for kind, row in zip(("episodes", "changes"), pair):
         if row is None:
            continue

         found[kind].append(row)
         if len(registry.encode(found).encode("utf-8")) > RECALL_BYTES:
            found[kind].pop()
         else:
            found["older"] -= 1

   return found


def forget(scope, item=None):
   if scope == "all" and item is not None:
      raise Refusal("refused", "scope=all deletes everything, so it takes no item.")

   if scope == "one" and item is None:
      raise Refusal("refused", "scope=one needs an item, such as e3 or tone.")

   return forget_all() if scope == "all" else forget_one(item)


def forget_one(item):
   with editing() as kept:
      remaining = [row for row in kept["episodes"] if row["id"] != item]
      if item in kept["preferences"]:
         del kept["preferences"][item]
         return {"status": "ok", "removed": {"preferences": 1}}

      if len(remaining) == len(kept["episodes"]):
         raise Refusal("unknown_item", "Nothing is kept under that name. Use an id such as e3 or a preference such as tone.")

      kept["episodes"] = remaining

   return {"status": "ok", "removed": {"episodes": 1}}


def clear_others(removed):
   """Clear every other file mac-geek keeps, and return the names of those that stayed with the first reason."""
   missing, reason = [], None
   removed["changes"] = 0
   for name, module in KEPT_ELSEWHERE:
      try:
         count = importlib.import_module(module).clear()
      except Refusal as error:
         missing.append(name)
         reason = reason or str(error)
         continue

      if count:
         removed[name] = removed.get(name, 0) + count

   return missing, reason


def forget_all():
   saved = profile()
   with saved.locked():
      kept = load(saved) or {"preferences": {}, "episodes": []}
      removed = {"preferences": len(kept["preferences"]), "episodes": len(kept["episodes"])}
      saved.remove()

      missing, reason = clear_others(removed)

   result = {"status": "partial" if missing else "ok", "removed": removed}
   if missing:
      result.update(missing=missing, reason=reason)

   if has_old_profile():
      result["still_there"] = "The version 4 profile, optimal-v1/profile.json in the mac-geek data folder. Delete that file to remove it too."

   return result
