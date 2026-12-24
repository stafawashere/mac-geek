"""Reminder lists, completing, note folders and adding to a note. Both apps are stood in for."""
import json
import os
import stat
import unittest
from unittest import mock

import helper
import packs
import registry


class Apps:
   """Reminders and Notes that keep their things in tables."""

   def __init__(self):
      self.lists = {"L1": "Reminders", "L2": "Shopping"}
      self.folders = {"F1": "Notes", "F2": "Work"}
      self.reminders = {}
      self.notes = {}
      self.made = []
      self.clock = 0
      self.rewrites = lambda old, new: new

   def reminder(self, key, title, list_key="L1", due="", done=False):
      self.reminders[key] = {"title": title, "list": list_key, "due": due, "done": done}

   def note(self, key, title, body, locked="false", shared="false", attached="0"):
      self.notes[key] = {"title": title, "body": body, "locked": locked, "shared": shared, "attached": attached, "stamp": "t0"}

   def __call__(self, pack, verb, *arguments):
      if verb == "lists":
         return [[name, key] for key, name in self.lists.items()]

      if verb == "folders":
         return [[name, key] for key, name in self.folders.items()]

      if verb in ("reminder-make", "note-make"):
         self.made.append((verb, list(arguments)))
         return [["k1"]]

      if verb == "open":
         return [["0"]]

      if verb.endswith("-exists") and pack == "reminders" and verb.startswith("reminder"):
         return [["yes", "made"]]

      if verb == "note-exists":
         return [["yes", "made"]]

      if verb == "list-make":
         self.lists["L9"] = arguments[0]
         return [["L9"]]

      if verb == "list-exists":
         key = arguments[0]
         count = sum(row["list"] == key for row in self.reminders.values())

         return [["yes", self.lists[key], str(count)]] if key in self.lists else [["no"]]

      if verb == "list-delete":
         del self.lists[arguments[0]]

      if verb == "reminder-named":
         found = self.reminders.items()

         return [[key, row["title"], self.lists[row["list"]], row["due"]] for key, row in found if not row["done"] and row["title"].casefold() == arguments[0].casefold()]

      if verb == "reminder-state":
         return [["yes", "true" if self.reminders[arguments[0]]["done"] else "false"]]

      if verb in ("reminder-complete", "reminder-reopen"):
         self.reminders[arguments[0]]["done"] = verb == "reminder-complete"

      if verb == "note-named":
         return [[key, row["title"], row["locked"], row["shared"], row["attached"]] for key, row in self.notes.items() if row["title"] == arguments[0]]

      if verb == "note-body":
         row = self.notes.get(arguments[0])

         return [["yes", row["body"], row["stamp"]]] if row else [["no"]]

      if verb == "note-body-set":
         row = self.notes[arguments[0]]
         self.clock += 1
         row["body"], row["stamp"] = self.rewrites(row["body"], arguments[1]), "t" + str(self.clock)

      return [["ok"]]


BODY = "<div>Shopping</div>\n<div><b>milk</b> &amp eggs</div>\n"


class Case(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.app = Apps()
      for name, value in (("prepare", mock.Mock(return_value="allowed")), ("script", self.app)):
         patched = mock.patch.object(packs, name, value)
         patched.start()
         self.addCleanup(patched.stop)

   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def recipe(self, recipe_name, **inputs):
      return self.ask("run_recipe", recipe=recipe_name, inputs=json.dumps(inputs))

   def undo(self, done):
      return self.ask("undo", change=done["undo"].partition("=")[2])

   def kept(self):
      return packs.note_texts().load() or {}


class CompleteTest(Case):
   def test_completing_marks_it_and_undo_opens_it_again(self):
      self.app.reminder("r1", "Call Sam")
      done = self.recipe("complete-reminder", title="call sam")
      self.assertEqual((done["status"], self.app.reminders["r1"]["done"]), ("done", True))
      self.assertEqual(self.undo(done)["status"], "undone")
      self.assertFalse(self.app.reminders["r1"]["done"])

   def test_two_with_one_title_are_listed_and_left_open(self):
      self.app.reminder("r1", "Call", "L1", "2026-12-24T09:00:00")
      self.app.reminder("r2", "Call", "L2")
      asked = self.recipe("complete-reminder", title="Call")
      self.assertEqual(asked["status"], "ambiguous")
      self.assertEqual(asked["choices"], [{"list": "Reminders", "due": "2026-12-24T09:00:00"}, {"list": "Shopping", "due": "none"}])
      self.assertEqual([row["done"] for row in self.app.reminders.values()], [False, False])

   def test_a_list_or_due_time_picks_one_of_them(self):
      self.app.reminder("r1", "Call", "L1", "2026-12-24T09:00:00")
      self.app.reminder("r2", "Call", "L2")
      self.app.reminder("r3", "Call", "L1", "2026-12-25T09:00:00")
      self.recipe("complete-reminder", title="Call", list="shopping")
      self.recipe("complete-reminder", title="Call", due="2026-12-25 09:00")
      self.assertEqual({key: row["done"] for key, row in self.app.reminders.items()}, {"r1": False, "r2": True, "r3": True})


class ListTest(Case):
   def test_an_unknown_list_or_folder_is_refused_with_the_names(self):
      cases = (("add-reminder", {"title": "x", "list": "Nope"}, "Shopping"), ("open-reminders", {"list": "Nope"}, "Shopping"), ("add-note", {"title": "x", "text": "y", "folder": "Nope"}, "Work"))
      for name, inputs, listed in cases:
         with self.subTest(recipe=name):
            result = self.recipe(name, **inputs)
            self.assertEqual(result["status"], "not_found")
            self.assertIn(listed, result["reason"])

      self.assertEqual(self.app.made, [])

   def test_a_named_list_and_folder_reach_the_script_by_id(self):
      self.recipe("add-reminder", title="Eggs", list="shopping", due="2026-12-24 09:00")
      self.recipe("add-note", title="Plan", text="a<b", folder="Work")
      self.assertEqual(self.app.made, [("reminder-make", ["Eggs", "list=L2", "2026", "12", "24", "9", "0"]), ("note-make", ["Plan", "a&lt;b", "folder=F2"])])

   def test_a_made_list_is_undone_only_while_empty(self):
      done = self.recipe("make-reminder-list", name="Trip")
      self.assertEqual((done["status"], self.app.lists.get("L9")), ("done", "Trip"))
      self.app.reminder("r1", "Passport", "L9")
      self.assertEqual(self.undo(done)["status"], "conflict")
      self.assertIn("L9", self.app.lists)
      del self.app.reminders["r1"]
      self.assertEqual(self.undo(done)["status"], "undone")
      self.assertNotIn("L9", self.app.lists)

   def test_a_list_name_that_exists_is_not_made_twice(self):
      self.assertEqual(self.recipe("make-reminder-list", name="SHOPPING")["status"], "already_there")
      self.assertNotIn("L9", self.app.lists)


class AppendTest(Case):
   def add(self, text="<i>bread</i> & jam\n\nsoap"):
      return self.recipe("add-to-note", note="Shopping", text=text)

   def test_text_is_added_escaped_and_undo_restores_the_old_body(self):
      self.app.note("n1", "Shopping", BODY)
      done = self.add()
      self.assertEqual(done["status"], "done")
      self.assertEqual(self.app.notes["n1"]["body"], BODY + "<div>&lt;i&gt;bread&lt;/i&gt; &amp; jam</div><div><br></div><div>soap</div>")
      path = os.path.join(self.data, "note-texts.json")
      self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
      self.assertEqual(self.undo(done)["status"], "undone")
      self.assertEqual((self.app.notes["n1"]["body"], self.kept()), (BODY, {}))

   def test_undo_leaves_a_note_that_changed_afterwards(self):
      self.app.note("n1", "Shopping", BODY)
      done = self.add()
      self.app.notes["n1"]["body"] += "<div>by hand</div>"
      changed = self.app.notes["n1"]["body"]
      self.assertEqual(self.undo(done)["status"], "conflict")
      self.assertEqual(self.app.notes["n1"]["body"], changed)

   def test_undo_leaves_a_note_that_was_only_saved_again(self):
      self.app.note("n1", "Shopping", BODY)
      done = self.add()
      self.app.notes["n1"]["stamp"] = "later"
      self.assertEqual(self.undo(done)["status"], "conflict")

   def test_notes_that_must_stay_as_they_are(self):
      cases = (("locked", {"locked": "true"}), ("shared", {"shared": "true"}), ("attached", {"attached": "1"}))
      for name, facts in cases:
         with self.subTest(name):
            self.app.note("n1", "Shopping", BODY, **facts)
            self.assertEqual(self.add()["status"], "off_limits")
            self.assertEqual(self.app.notes["n1"]["body"], BODY)

   def test_formatting_that_would_not_come_back_is_refused(self):
      for markup in ("<h1>x</h1>", "<ul>\n<li>x</li>\n</ul>", "<div><font face=\"Courier\">x</font></div>", "<div><object><table></table></object></div>", "<div><span style=\"font-size: 24px\">x</span></div>"):
         with self.subTest(markup=markup):
            self.app.note("n1", "Shopping", BODY + markup)
            self.assertEqual(self.add()["status"], "off_limits")
            self.assertEqual(self.app.notes["n1"]["body"], BODY + markup)

   def test_two_notes_with_one_title_are_both_left_alone(self):
      self.app.note("n1", "Shopping", BODY)
      self.app.note("n2", "Shopping", BODY)
      self.assertEqual(self.add()["status"], "ambiguous")
      self.assertEqual([row["body"] for row in self.app.notes.values()], [BODY, BODY])

   def test_old_text_that_notes_altered_is_written_back(self):
      self.app.note("n1", "Shopping", BODY)
      self.app.rewrites = lambda old, new: new if new == BODY else new.replace("milk", "Milk")
      done = self.add()
      self.assertEqual((done["status"], self.app.notes["n1"]["body"], self.kept()), ("not_applied", BODY, {}))

   def test_forgetting_everything_removes_the_kept_text(self):
      self.app.note("n1", "Shopping", BODY)
      self.add()
      self.assertEqual(len(self.kept()), 1)
      self.assertEqual(self.ask("forget", scope="all")["removed"]["note_texts"], 1)
      self.assertFalse(os.path.exists(os.path.join(self.data, "note-texts.json")))

   def test_the_oldest_kept_text_makes_room(self):
      with mock.patch.object(packs, "TEXTS_LIMIT", 400):
         for token in ("a", "b", "c"):
            packs.keep_text(token, token * 120)

      self.assertEqual(sorted(self.kept()), ["b", "c"])


class SearchTest(Case):
   def first(self, words):
      return [row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1]

   def test_plain_words_find_the_new_recipes_first(self):
      wanted = {
         "mark a reminder as done": "complete-reminder", "tick off my reminder": "complete-reminder",
         "make a new reminder list": "make-reminder-list", "create a todo list in reminders": "make-reminder-list",
         "add this line to my note": "add-to-note", "append to an existing note": "add-to-note",
         "remind me to call": "add-reminder", "add a reminder to my groceries list": "add-reminder",
         "jot this down": "add-note", "add a note to my work folder": "add-note",
      }
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual(self.first(words), [name])

   def test_asking_to_delete_a_reminder_or_note_offers_nothing(self):
      for words in ("delete a reminder", "remove my shopping note", "trash that reminder list", "get rid of my notes"):
         with self.subTest(words=words):
            self.assertEqual(self.ask("find_recipe", words=words)["status"], "not_found")

      self.assertEqual(self.first("delete old files in my notes folder"), ["trash-old-files"])


if __name__ == "__main__":
   unittest.main()
