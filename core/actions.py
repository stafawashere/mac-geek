"""One journal for everything that can be put back. A row is saved before each write, so a crash can be settled later."""
import importlib
import json
import time
import change
import consent
import sessions
import usage
from store import Refusal, Store

ROW_LIMIT = 200
ROOM = 400000
FIELDS = {"id", "run", "on", "kind", "label", "what", "state"}
COUNTS = {"lost", "at"}
HOUR, DAY = 3600, 86400
LISTED = 40
UNFINISHED = ("pending", "undoing")
STATES = UNFINISHED + ("applied", "not_applied", "not_verified", "undone")
KINDS = {
   "window": "windows",
   "typed": "typed",
   "toggle": "toggles",
   "file": "files",
   "folder": "files",
   "made": "files",
   "scripted": "packs",
   "awake": "tasks",
   "hidden": "tasks",
   "agent": "startup_items",
   "sound": "readings.audio",
   "fans": "fans",
   "settings": "appsettings",
   "timer": "clock",
}
NOT_RECORDED = "It was done, but the result could not be saved. The next action settles it."
COPY, STRAY = "settings-", "kept-"
ONE_OF = "Use change= with the id of one change, or when=this-session, today, yesterday or last-hour."
ELSEWHERE = "Not all of these were made in this session. Say which, because the person may still need them. when=this-session leaves them out."
NOT_KEPT = "The journal no longer keeps every change from then, so some may not be put back."


def journal():
   return Store("actions.json", list)


def module(kind):
   return importlib.import_module(KINDS[kind])


def is_sound(row):
   has_fields = isinstance(row, dict) and FIELDS <= set(row) <= FIELDS | COUNTS | {"past"}
   has_counts = has_fields and all(isinstance(row.get(name, 0), int) for name in COUNTS)
   if not has_counts or not isinstance(row.get("past", ""), str):
      return False

   words = (row["id"], row["run"], row["on"], row["kind"], row["label"], row["state"])
   is_text = all(isinstance(word, str) for word in words)

   return is_text and row["kind"] in KINDS and row["state"] in STATES and isinstance(row["what"], dict)


def load(saved):
   rows = saved.load() or []
   if not all(is_sound(row) for row in rows):
      raise Refusal("damaged", "actions.json has an entry mac-geek did not write. It was left unchanged. Move it aside to start again.")

   return rows


def bounded(rows):
   """Drop the oldest finished rows over the limit or over the room there is."""
   kept = list(rows)
   sizes = [len(json.dumps(row, ensure_ascii=False).encode("utf-8", "replace")) + 80 for row in kept]
   while len(kept) > ROW_LIMIT or sum(sizes) > ROOM:
      oldest = next((index for index, row in enumerate(kept[:-1]) if row["state"] not in UNFINISHED), None)
      if oldest is None:
         break

      dropped = kept.pop(oldest)
      del sizes[oldest]
      count_lost(kept, dropped)
      note_day(kept[0], dropped)

   return kept


def note_day(first, dropped):
   """The oldest row kept carries the last day a change was dropped from."""
   days = [first.get("past", ""), dropped.get("past", ""), dropped["on"] if is_done(dropped) else ""]
   if any(days):
      first["past"] = max(days)


def is_done(row):
   return row["state"] not in ("undone", "not_applied")


def count_lost(kept, dropped):
   """A run that loses rows has to say so later, because undo can only reach what is kept."""
   if not dropped["run"]:
      return

   same_run = [row for row in kept if row["run"] == dropped["run"]]
   lost = max(row.get("lost", 0) for row in [dropped, *same_run]) + is_done(dropped)
   if lost:
      for row in same_run:
         row["lost"] = lost


def new_run():
   return new_id()


def new_id():
   import secrets  # slow to load, and a search never needs it

   return secrets.token_hex(4)


def side(row):
   """Say whether the thing is as it was before, as it was after, or something else."""
   try:
      return module(row["kind"]).side(row["kind"], row["what"])
   except Refusal as error:
      return error.status


def tidy_copies(saved, rows):
   """Remove copies of settings that no row needs. Only safe under the lock, after the rows were saved."""
   needed, put_back = set(), {row["what"].get("of") for row in rows}
   for row in rows:
      is_undone_for_good = row["state"] == "undone" and row["id"] not in put_back
      is_over = row["state"] == "not_applied" or is_undone_for_good
      if row["kind"] == "settings" and not is_over:
         needed |= module("settings").copies(row["what"])

   saved.drop(name for name in saved.beside(COPY) if name not in needed)


def link(rows, row):
   """A change that put another one back takes that one's state along, both when it is done and when it is undone."""
   first = next((one for one in rows if one["id"] == row["what"].get("of")), None)
   state = {"applied": "undone", "undone": "applied"}.get(row["state"])
   if first and state:
      first["state"] = state
      link(rows, first)


def outcome(row, **named):
   return {"change": row["id"], "action": row["label"], **named}


def settle(saved, rows):
   """Name how each interrupted action ended, from what is there now."""
   settled = []
   for row in rows:
      if row["state"] not in UNFINISHED:
         continue

      adopt(row)
      back = "undone" if row["state"] == "undoing" else "not_applied"
      row["state"] = {"after": "applied", "before": back}.get(side(row), "not_verified")
      link(rows, row)
      settled.append(outcome(row, state=row["state"]))

   if settled:
      saved.save(rows)
      tidy_copies(saved, rows)

   return settled


def adopt(row):
   """An app can round what was asked, so some kinds record what they got."""
   change_what = getattr(module(row["kind"]), "adopt", None)
   if change_what:
      change_what(row["kind"], row["what"])


def finish(saved, rows, row, target, state):
   """Write one side, read it back and record how it went."""
   handler = module(row["kind"])
   reason = None
   try:
      handler.write(row["kind"], row["what"], target)
      if target == "after":
         adopt(row)
   except Refusal as error:
      reason = str(error)

   is_verified = side(row) == target
   row["state"] = state if is_verified else "not_applied" if reason and side(row) == "before" else "not_verified"
   link(rows, row)
   result = outcome(row, status="done" if is_verified and state == "applied" else row["state"])
   if reason:
      result["reason"] = reason

   try:
      saved.save(rows)
   except (OSError, Refusal):
      result.update(status="not_verified", next=NOT_RECORDED)

   return result


def perform(kind, what, label, run=""):
   """Do one thing that can be put back. The kind's module knows how to read and write both sides."""
   saved = journal()
   with saved.locked():
      rows = load(saved)
      settled = settle(saved, rows)
      result = carry(saved, rows, kind, what, label, run)

   if settled:
      result["recovered"] = settled

   return result


def stopped(error):
   """What a run says when the undo list could not be used part way, so its earlier changes keep their way back."""
   is_refusal = isinstance(error, Refusal)

   return {"status": error.status if is_refusal else "failed", "reason": str(error) if is_refusal else "macOS could not save the undo list, so the rest was not done."}


def carry(saved, rows, kind, what, label, run=""):
   """Save the row, do the thing and record how it went. Only under the lock."""
   if not rows:
      keep_strays(saved)

   row = {
      "id": new_id(),
      "run": run,
      **change.stamp(),
      "kind": kind,
      "label": label[:120],
      "what": what,
      "state": "pending",
   }
   rows = bounded(rows + [row])
   saved.save(rows)
   sessions.note(row["id"])
   result = prepared(saved, rows, row) or finish(saved, rows, row, "after", "applied")
   tidy_copies(saved, rows)
   if result["status"] in ("done", "not_verified"):
      result["undo"] = "undo change=" + row["id"]

   return result


def keep_strays(saved):
   """Copies without a journal belong to one the person moved aside. They stay until forget."""
   for name in saved.beside(COPY):
      saved.rename(name, STRAY + name)


def prepared(saved, rows, row):
   """Some kinds first save what they are about to remove. Without that nothing is changed, and the reason is returned."""
   prepare = getattr(module(row["kind"]), "prepare", None)
   if prepare is None:
      return None

   try:
      prepare(row["what"])
   except Refusal as error:
      row["state"] = "not_applied"
      saved.save(rows)

      return outcome(row, status=error.status, reason=str(error))

   saved.save(rows)


def swap(saved, rows, row, confirm):
   """The app changed its settings since. Ask, keep a copy of those, then put back the ones from before."""
   settings = module("settings")
   now, count = settings.since(row["what"])
   plan = {"change": row["id"], "now": now}
   if confirm is None:
      return consent.preview("undo", plan, **outcome(row, changed_since=count, will=settings.told(row["what"], count)))

   consent.spend("undo", plan, confirm)
   what = {**row["what"], "before": None, "after": row["what"]["before"], "of": row["id"]}
   result = carry(saved, rows, "settings", what, "Put back the settings of " + row["what"]["app"])
   if result["status"] != "done":
      return result

   return outcome(row, status="undone", newer="A copy of the settings from before this undo was kept. " + result["undo"] + " brings them back.")


def undo_row(saved, rows, row, confirm=None):
   if row["state"] == "undone":
      return outcome(row, status="undone")

   found = side(row)
   if row["kind"] == "settings" and row["state"] != "not_applied":
      stopped = module("settings").stopped(row["what"], found)
      if stopped:
         return outcome(row, status=stopped.status, reason=str(stopped))

      if found == "other":
         return swap(saved, rows, row, confirm)

      found = "after" if found == "partly" else found

   is_untouched = row["state"] in ("applied", "not_verified") and found == "after"
   if not is_untouched:
      is_back = found == "before"
      return outcome(row, status="already_back" if is_back else "conflict" if found == "other" else found)

   row["state"] = "undoing"
   saved.save(rows)

   return finish(saved, rows, row, "before", "undone")


def undo(change_id, confirm=None):
   """Undo one action, one whole recipe run, or one setting change. Only settings an app changed since need a yes."""
   saved = journal()
   takes_confirm = any(row["id"] == change_id and row["kind"] == "settings" for row in load(saved))
   if confirm and not takes_confirm:
      raise Refusal("refused", ONE_OF)

   if not load(saved):
      return change.undo(change_id)

   with saved.locked():
      rows = load(saved)
      settle(saved, rows)
      single = next((row for row in rows if row["id"] == change_id), None)
      if single is not None:
         return undo_row(saved, rows, single, confirm)

      together = [row for row in rows if row["run"] == change_id][::-1]
      if not together:
         return change.undo(change_id)

      results = [undo_row(saved, rows, row) for row in together if row["state"] != "not_applied"]

   ended = {result["status"] for result in results}
   lost = max(row.get("lost", 0) for row in together)
   is_undone = ended <= {"undone", "already_back"} and not lost
   outcome_of_run = {"status": "undone" if is_undone else "partial", "run": change_id, "actions": results}
   if lost:
      outcome_of_run.update(lost=lost, reason="The journal no longer keeps every change of this run, so some were not put back.")

   return outcome_of_run


def day_of(when):
   return time.strftime("%Y-%m-%d", time.localtime(when))


def from_then(row, when, mine):
   if when == "this-session":
      return row["id"] in mine

   if when == "last-hour":
      return 0 <= time.time() - row.get("at", 0) <= HOUR

   noon = time.mktime(time.strptime(day_of(time.time()), "%Y-%m-%d")) + DAY / 2

   return row["on"] == day_of(noon - DAY if when == "yesterday" else noon)


def is_put_back(row):
   """An undo that was kept as a change of its own. The change it belongs to stands for both."""
   return "kind" in row and "of" in row["what"]


def is_missing_some(rows, settings, when, mine):
   if when == "this-session":
      return bool(mine - {row["id"] for row in rows + settings})

   earliest = day_of(time.time() - {"today": 0, "last-hour": HOUR, "yesterday": DAY}[when])
   is_full = len(settings) >= change.ROW_LIMIT and settings[0]["on"] >= earliest

   return is_full or any(row.get("past", "") >= earliest for row in rows)


def undo_since(when, confirm=None):
   """Undo every change from one stretch of time, newest first, after showing the list."""
   saved = journal()
   with saved.locked():
      rows = load(saved)
      settle(saved, rows)
      settings = change.settled()
      marks, here = sessions.marks(), usage.session()
      mine = {change_id for change_id, mark in marks.items() if mark == here}
      wanted = [row for row in rows + settings if is_done(row) and not is_put_back(row) and from_then(row, when, mine)]
      wanted.sort(key=lambda row: (row["on"], row.get("at", 0)))
      wanted.reverse()

      notes = {"reason": NOT_KEPT} if is_missing_some(rows, settings, when, mine) else {}
      if not wanted:
         return {"status": "nothing_to_do", "when": when, **notes}

      plan = [row["id"] for row in wanted]
      if confirm is None:
         shown = [{"change": row["id"], "action": label_of(row), "on": row["on"], **made_in(row, marks, mine)} for row in wanted]
         more = {"more": len(shown) - LISTED} if len(shown) > LISTED else {}
         elsewhere = len(set(plan) - mine)
         if elsewhere:
            more.update(from_elsewhere=elsewhere, note=ELSEWHERE)

         return consent.preview("undo", plan, count=len(shown), will_undo=shown[:LISTED], **more, **notes)

      consent.spend("undo", plan, confirm)
      results = [undo_row(saved, rows, row) if "kind" in row else change.undo(row["id"]) for row in wanted]

   is_undone = {result["status"] for result in results} <= {"undone", "already_back"} and not notes

   return {"status": "undone" if is_undone else "partial", "when": when, "actions": results, **notes}


def made_in(row, marks, mine):
   if row["id"] in mine:
      return {}

   return {"session": "another" if row["id"] in marks else "not known"}


def label_of(row):
   return row["label"] if "kind" in row else "Turn " + row["setting"] + " " + row["after"]


def undo_operation(change=None, when=None, confirm=None):
   has_one = (change is None) != (when is None)
   if not has_one:
      raise Refusal("refused", ONE_OF)

   return undo(change, confirm) if change else undo_since(when, confirm)


def history():
   """Return the finished rows, oldest first, without what was typed or where files are."""
   return [{field: row[field] for field in ("id", "run", "on", "kind", "label", "state")} for row in load(journal()) if row["state"] not in UNFINISHED]


def clear():
   saved = journal()
   if not load(saved):
      return 0

   with saved.locked():
      rows = load(saved)
      saved.remove()

      return len(rows)
