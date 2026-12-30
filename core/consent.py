"""A change that needs a yes is shown first. The yes only fits the exact change that was shown, once, for ten minutes, and not before a person can have read it."""
import hashlib
import json
import time
from store import Refusal, Store

SECONDS = 600
READING_SECONDS = 5
SHOWN = 20
WAIT = "Show this to the person in plain words, end your reply and wait for their yes. What they asked for earlier is not that yes."
ASK = WAIT + " Then repeat the same command with confirm="


def saved():
   return Store("previews.json", dict)


def digest(operation, plan):
   return hashlib.sha256(json.dumps([operation, plan], sort_keys=True).encode()).hexdigest()


def is_live(row):
   age = time.time() - row["at"] if isinstance(row, dict) and isinstance(row.get("at"), (int, float)) else SECONDS

   return 0 <= age < SECONDS


def preview(operation, plan, **shown):
   """Remember what was shown and return the question."""
   import secrets

   store = saved()
   with store.locked():
      rows = {key: row for key, row in (store.load() or {}).items() if is_live(row)}
      rows = dict(sorted(rows.items(), key=lambda pair: pair[1]["at"])[-SHOWN:])
      token = secrets.token_hex(4)
      rows[token] = {"at": time.time(), "digest": digest(operation, plan)}
      store.save(rows)

   return {"status": "needs_yes", **shown, "confirm": token, "next": ASK + token}


def clear():
   store = saved()
   if not store.load():
      return 0

   with store.locked():
      count = len(store.load() or {})
      store.remove()

      return count


def spend(operation, plan, token):
   """Use up one yes. Anything other than the exact change that was shown is refused."""
   store = saved()
   with store.locked():
      rows = store.load() or {}
      row = rows.pop(token, None)
      if row is None or not is_live(row):
         raise Refusal("refused", "That confirm code is unknown, used or older than ten minutes. Ask again without confirm.")

      age = time.time() - row["at"]
      if age < READING_SECONDS:
         store.save(rows)
         raise Refusal("refused", "That confirm code came back after %.1f seconds, before a person can have read what it is for. Nothing was done and the code is used up. Ask again without confirm. %s" % (age, WAIT))

      if row.get("digest") != digest(operation, plan):
         raise Refusal("refused", "That confirm code belongs to a different change. Ask again without confirm.")

      store.save(rows)
