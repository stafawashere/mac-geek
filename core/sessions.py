"""Which session made each change, so that an undo by time can tell them apart. Only a scrambled mark is kept."""
import usage
from store import Refusal, Store

KEPT = 400


def saved():
   return Store("sessions.json", dict)


def note(change_id):
   """The change matters more than its mark, so a mark that cannot be saved is left out."""
   store = saved()
   try:
      with store.locked():
         known = {**marks(), change_id: usage.session()}
         store.save(dict(list(known.items())[-KEPT:]))
   except (OSError, Refusal):
      pass


def marks():
   try:
      return saved().load() or {}
   except (OSError, Refusal):
      return {}


def clear():
   """Delete the marks. They belong to changes that are counted elsewhere, so they add nothing to the count."""
   store = saved()
   if store.load():
      with store.locked():
         store.remove()

   return 0
