"""Preview, apply and undo one setting. A journal row is saved before every write, so an interruption can be settled."""

import time
import preferences
import sessions
from store import Refusal, Store

ROW_LIMIT = 200
FIELDS = {"id", "on", "setting", "before", "after", "state"}
UNFINISHED = ("pending", "undoing")
STATES = UNFINISHED + ("applied", "not_applied", "not_verified", "undone")
ALLOWED = {"setting": preferences.SETTINGS, "before": preferences.STORED, "after": preferences.STORED, "state": STATES}
ALREADY_SAVED = "Already saved, so there is nothing to apply. mac-geek cannot see whether the screen shows it yet, so look first. If it does not: "
SIZE_SLIDERS = "mac-geek does not change sizes. The Size and Magnification sliders are in System Settings, Desktop & Dock."
NOT_DONE = "The change asked for now was not made. Say how the earlier one ended, then preview again."
NOT_RECORDED = "The setting now has the value in current, but the result could not be saved. The next apply_setting or undo settles it."
STOPPED = {"managed": "managed", "unknown": "unavailable"}


def journal():
   return Store("changes.json", list)


def stamp():
   now = time.time()

   return {"on": time.strftime("%Y-%m-%d", time.localtime(now)), "at": int(now)}


def is_sound(row):
   has_names = isinstance(row, dict) and FIELDS <= set(row) <= FIELDS | {"at"} and isinstance(row.get("at", 0), int)
   has_fields = has_names and all(isinstance(row[field], str) for field in FIELDS)

   return has_fields and all(row[field] in values for field, values in ALLOWED.items())


def load(saved):
   rows = saved.load() or []
   if not all(is_sound(row) for row in rows):
      raise Refusal("damaged", "changes.json has an entry mac-geek did not write. It was left unchanged. Move it aside to start again.")

   return rows


def bounded(rows):
   """Drop the oldest finished rows over the limit."""
   excess = len(rows) - ROW_LIMIT
   kept = []
   for row in rows:
      is_dropped = excess > 0 and row["state"] not in UNFINISHED
      if is_dropped:
         excess -= 1
      else:
         kept.append(row)

   return kept


def outcome(row, current, **named):
   return {"change": row["id"], **{field: row[field] for field in ("setting", "before", "after")}, "current": current, **named}


def settle(saved, rows):
   """Name how each interrupted write ended, from what the setting is now."""
   changes = []
   for row in rows:
      if row["state"] not in UNFINISHED:
         continue

      current = preferences.read(row["setting"])
      back_at_before = "undone" if row["state"] == "undoing" else "not_applied"
      row["state"] = {row["after"]: "applied", row["before"]: back_at_before}.get(current, "not_verified")
      changes.append(outcome(row, current, state=row["state"]))

   if not changes:
      return None

   saved.save(rows)

   return {"status": "recovered", "changes": changes, "next": NOT_DONE}


def carry_out(saved, rows, row, value, success):
   """Write one value that the journal already announces, read it back and record how it went."""
   is_accepted = preferences.write(row["setting"], value)
   current = preferences.read(row["setting"])
   is_verified = is_accepted and current == value
   row["state"] = success if is_verified else "not_verified"
   try:
      saved.save(rows)
   except (OSError, Refusal):
      return outcome(row, current, status="not_verified", next=NOT_RECORDED)

   return outcome(row, current, status=row["state"])


def preview(setting, value):
   details = preferences.SETTINGS[setting]
   current = preferences.read(setting)
   is_already_set = current == value
   is_changeable = current not in STOPPED and not is_already_set

   result = {
      "status": STOPPED.get(current, "ok"),
      "setting": setting,
      "current": current,
      "effective": preferences.effective(setting),
      "requested": value,
      "already_set": is_already_set,
      "change": "apply_setting setting=" + setting + " value=" + value + " expect=" + current if is_changeable else None,
      "undo": "undo change=<id from apply_setting> puts back " + current if is_changeable else None,
      "tradeoff": details.tradeoff,
      "takes_effect": ALREADY_SAVED + details.takes_effect if is_already_set else details.takes_effect,
   }

   if setting == "magnify":
      result["dock_sizes"] = {**preferences.dock_sizes(), "sliders": SIZE_SLIDERS}

   waiting = [row["setting"] for row in load(journal()) if row["state"] in UNFINISHED]
   if waiting:
      result["unfinished"] = (
         "An earlier change to " + waiting[0] + " was cut short or is still running. "
         "The next apply_setting or undo only reports how it ended, so this change needs a second go after that."
      )

   return result


def apply(setting, value, expect):
   saved = journal()
   with saved.locked():
      rows = load(saved)
      recovered = settle(saved, rows)
      if recovered:
         return recovered

      current = preferences.read(setting)
      status = STOPPED.get(current)
      if current != expect:
         status = status or "conflict"
      elif current == value:
         status = "already_set"

      if status:
         return {"status": status, "setting": setting, "current": current}

      import secrets

      row = {
         "id": secrets.token_hex(4),
         **stamp(),
         "setting": setting,
         "before": current,
         "after": value,
         "state": "pending",
      }
      rows = bounded(rows + [row])
      saved.save(rows)
      result = carry_out(saved, rows, row, value, "applied")
      sessions.note(row["id"])

      return result


def undo(change):
   saved = journal()
   with saved.locked():
      rows = load(saved)
      recovered = settle(saved, rows)
      if recovered:
         return recovered

      row = next((row for row in rows if row["id"] == change), None)
      if row is None:
         return {"status": "unknown_change", "change": change}

      current = preferences.read(row["setting"])
      if row["state"] == "undone":
         return outcome(row, current, status="undone")

      if current in STOPPED:
         return outcome(row, current, status=STOPPED[current])

      did_happen = row["state"] != "not_applied"
      is_untouched = did_happen and current == row["after"]
      if not is_untouched:
         return outcome(row, current, status="conflict")

      row["state"] = "undoing"
      saved.save(rows)

      return carry_out(saved, rows, row, row["before"], "undone")


def settled():
   """Return every row, oldest first, once each interrupted write has an ending."""
   saved = journal()
   if not load(saved):
      return []

   with saved.locked():
      rows = load(saved)
      settle(saved, rows)

      return rows


def history():
   """Return the finished rows, oldest first."""
   return [{field: value for field, value in row.items() if field != "at"} for row in load(journal()) if row["state"] not in UNFINISHED]


def clear():
   """Delete the journal and return how many rows it had."""
   saved = journal()
   if not load(saved):
      return 0

   with saved.locked():
      rows = load(saved)
      saved.remove()

      return len(rows)
