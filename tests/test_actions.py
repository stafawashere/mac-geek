import json
import os
import tempfile
import time
from unittest import mock

import fixture_app
import helper
import actions
import apps
import change
import files
import native
import preferences
import registry
import screen
import toggles
import typed
import windows
from store import Refusal


class ShownWindowTest(helper.DataFolder):
   def test_a_dropped_request_to_come_forward_is_made_again(self):
      asked = []
      answers = {"AXMainWindow": "window"}

      def attribute(element, name):
         if name == "AXFrontmost":
            return len(asked) > 1

         return answers.get(name)

      for name, stand_in in (("application", lambda process: "application"), ("attribute", attribute), ("perform", lambda *given: None), ("set_attribute", lambda *given: asked.append(given))):
         patcher = mock.patch.object(native, name, stand_in)
         patcher.start()
         self.addCleanup(patcher.stop)

      self.assertIs(windows.show(mock.Mock(process=1), "window"), True)


class LeftWindowTest(helper.DataFolder):
   def test_an_app_the_person_switched_away_from_is_not_pulled_back(self):
      asked = []
      front = iter([True, False])
      stand_ins = {
         "application": lambda process: "application",
         "attribute": lambda element, name: next(front, True) if name == "AXFrontmost" else None,
         "perform": lambda *given: None,
         "set_attribute": lambda *given: asked.append(given),
      }
      for name, stand_in in stand_ins.items():
         patcher = mock.patch.object(native, name, stand_in)
         patcher.start()
         self.addCleanup(patcher.stop)

      self.assertIs(windows.show(mock.Mock(process=1), "window"), False)
      self.assertEqual(len(asked), 1)


class MovedWindowTest(helper.DataFolder):
   """Which window a change may touch, with the screen stood in for."""

   def looking_at(self, process, roots):
      app = mock.Mock(process=process)
      app.name = "Notes"
      for target, name, answer in ((apps, "find", app), (apps, "drivable", app), (screen, "roots", roots)):
         patcher = mock.patch.object(target, name, return_value=answer)
         patcher.start()
         self.addCleanup(patcher.stop)

   def test_a_hash_two_windows_share_is_refused(self):
      self.looking_at(1, [7, 7])
      with self.assertRaises(Refusal) as caught:
         windows.element_of({"bundle": "notes", "app": "Notes", "process": 1, "identity": hash(7), "window": "A"})

      self.assertEqual(caught.exception.status, "conflict")

   def test_a_restarted_app_does_not_say_where_the_window_settled(self):
      self.looking_at(2, [])
      what = {"bundle": "notes", "app": "Notes", "process": 1, "identity": 7, "window": "A", "shared": False, "before": [0, 0, 100, 100], "after": [100, 0, 100, 100]}
      with mock.patch.object(windows, "named_windows", return_value=[mock.Mock(element=7)]), mock.patch.object(windows, "frame", return_value=[500, 500, 100, 100]):
         windows.adopt("window", what)

      self.assertEqual(what["after"], [100, 0, 100, 100])


class TypingTest(fixture_app.FixtureCase):
   def text(self):
      import apps
      import screen

      return screen.field_text(screen.find_one(apps.find(fixture_app.NAME), "textarea:Page").element)

   def test_typed_text_arrives_and_can_be_taken_out(self):
      first = self.call("type_text", control="textarea:Page", text="One \U0001F600 two")
      second = self.call("type_text", control="textarea:Page", text=" four")

      self.assertEqual((first["status"], second["status"]), ("done", "done"))
      self.assertEqual(self.text(), "One \U0001F600 two four")
      self.assertEqual(self.call("undo", change=second["change"])["status"], "undone")
      self.assertEqual(self.call("undo", change=first["change"])["status"], "undone")
      self.assertEqual(self.text(), "")

   def test_a_line_break_asks_first_where_it_could_send(self):
      self.assertEqual(self.call("type_text", control="textarea:Page", text="One\ntwo")["status"], "needs_yes")
      self.assertEqual(self.text(), "")

   def test_replace_gives_the_old_text_back(self):
      self.call("type_text", control="textarea:Page", text="Old words")
      changed = self.call("type_text", control="textarea:Page", text="New", mode="replace")
      self.assertEqual(self.text(), "New")

      self.call("undo", change=changed["change"])
      self.assertEqual(self.text(), "Old words")

   def test_undo_never_overwrites_what_came_later(self):
      first = self.call("type_text", control="textarea:Page", text="Mine")
      self.call("type_text", control="textarea:Page", text=" and theirs")

      self.assertEqual(self.call("undo", change=first["change"])["status"], "conflict")
      self.assertEqual(self.text(), "Mine and theirs")

   def test_a_password_field_and_a_button_are_refused(self):
      self.assertEqual(self.call("type_text", control="textfield:Secret", text="x")["status"], "off_limits")
      self.assertEqual(self.call("type_text", control="button:Add", text="x")["status"], "refused")

   def test_what_was_typed_stays_out_of_recall(self):
      self.call("type_text", control="textarea:Page", text="Private words")

      self.assertNotIn("Private words", registry.encode(actions.history()))


class WindowTest(fixture_app.FixtureCase):
   def frame(self):
      return self.call("windows")["windows"][0]["frame"]

   def test_a_window_moves_and_comes_back(self):
      before = self.frame()
      moved = self.call("arrange_window", place="300,200,500,560")
      self.assertEqual(moved["status"], "done")
      self.assertEqual(self.frame(), moved["frame"])
      self.assertNotEqual(self.frame(), before)

      self.assertEqual(self.call("undo", change=moved["change"])["status"], "undone")
      self.assertEqual(self.frame(), before)

   def test_an_arranged_window_is_shown_even_when_the_app_was_hidden(self):
      application = native.application(apps.find(fixture_app.NAME).process)
      native.set_attribute(application, "AXHidden", True)
      time.sleep(0.5)
      self.assertIs(native.attribute(application, "AXHidden"), True)

      moved = self.call("arrange_window", place="300,200,500,560")

      self.assertIs(moved["in_front"], True)
      self.assertIs(native.attribute(application, "AXHidden"), False)
      self.assertIs(native.attribute(application, "AXFrontmost"), True)

   def test_a_window_moved_by_one_command_is_put_back_by_the_next(self):
      before = self.frame()
      moved, _ = helper.mac_geek("arrange_window", "app=" + fixture_app.NAME, "place=300,200,500,560")
      undone, _ = helper.mac_geek("undo", "change=" + moved["change"])

      self.assertEqual((moved["status"], undone["status"], self.frame()), ("done", "undone", before))

   def test_a_window_moved_by_hand_is_left_alone(self):
      first = self.call("arrange_window", place="300,200,500,560")
      self.call("arrange_window", place="360,240,520,600")
      now = self.frame()

      self.assertEqual(self.call("undo", change=first["change"])["status"], "conflict")
      self.assertEqual(self.frame(), now)

   def test_wrong_places_and_unclear_windows_are_refused(self):
      self.assertEqual(self.call("arrange_window", place="somewhere")["status"], "refused")
      self.assertEqual(self.call("arrange_window", place="0,0,5,5")["status"], "refused")
      self.assertEqual(self.call("arrange_window", place="left", window="Nope")["status"], "not_found")
      self.call("choose_menu", path="Things > New Window", until="appears window:Extra")
      self.assertEqual(self.call("arrange_window", place="left")["status"], "ambiguous")


class CrashTest(fixture_app.FixtureCase):
   """A crash is a journal row left at pending or undoing, with the app on either side."""

   def interrupted(self, state):
      rows = actions.journal().load()
      rows[-1]["state"] = state
      saved = actions.journal()
      with saved.locked():
         saved.save(rows)

      typed.live.clear()
      toggles.live.clear()

   def test_undo_works_after_a_crash_that_came_after_the_write(self):
      change = self.call("press", control="checkbox:Option")["change"]
      self.interrupted("pending")

      self.assertEqual(self.call("undo", change=change)["status"], "undone")
      self.assertIn(".checkbox:Option [off]", self.call("see")["controls"])

   def test_a_crash_before_the_write_is_settled_as_not_applied(self):
      change = self.call("press", control="checkbox:Option")["change"]
      self.call("undo", change=change)
      self.interrupted("pending")
      result = self.call("type_text", control="textarea:Page", text="x")

      self.assertEqual([row["state"] for row in result["recovered"]], ["not_applied"])

   def test_a_crash_during_undo_is_finished(self):
      change = self.call("type_text", control="textarea:Page", text="Hello")["change"]
      self.interrupted("undoing")

      self.assertEqual(self.call("undo", change=change)["status"], "undone")
      self.assertNotIn("Hello", registry.encode(self.call("see")))


class UndoByTimeTest(helper.DataFolder):
   """One file moved for each change, dated by hand."""

   def setUp(self):
      super().setUp()
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.folder = os.path.realpath(holder.name)

   def moved(self, name, days_ago, run=""):
      source, target = os.path.join(self.folder, name), os.path.join(self.folder, "moved-" + name)
      open(source, "w").close()
      made = actions.perform("file", files.row(source, target), "Move " + name, run)["change"]
      self.redate(made, days_ago)

      return made

   def redate(self, made, days_ago):
      saved = actions.journal()
      rows = saved.load()
      for row in rows:
         if row["id"] == made:
            row["at"] = int(time.time()) - days_ago * 86400
            row["on"] = time.strftime("%Y-%m-%d", time.localtime(row["at"]))

      with saved.locked():
         saved.save(rows)

   def undo(self, **fields):
      return registry.respond("undo", fields)[0]

   def names(self):
      return sorted(os.listdir(self.folder))

   def test_yesterday_is_shown_first_and_then_only_yesterday_goes_back(self):
      for name, days in (("old", 3), ("first", 1), ("second", 1), ("new", 0)):
         self.moved(name, days)

      shown = self.undo(when="yesterday")
      self.assertEqual((shown["status"], [row["action"] for row in shown["will_undo"]]), ("needs_yes", ["Move second", "Move first"]))
      self.assertEqual(self.names(), ["moved-first", "moved-new", "moved-old", "moved-second"])

      result = self.undo(when="yesterday", confirm=shown["confirm"])
      self.assertEqual((result["status"], self.names()), ("undone", ["first", "moved-new", "moved-old", "second"]))
      self.assertEqual(self.undo(when="yesterday")["status"], "nothing_to_do")

   def test_two_changes_to_one_file_go_back_newest_first(self):
      first, second, third = (os.path.join(self.folder, name) for name in "abc")
      open(first, "w").close()
      actions.perform("file", files.row(first, second), "Move a")
      actions.perform("file", files.row(second, third), "Move b")

      result = self.undo(when="last-hour", confirm=self.undo(when="last-hour")["confirm"])
      self.assertEqual((result["status"], self.names()), ("undone", ["a"]))

   def test_settings_are_put_back_with_the_rest(self):
      self.moved("file", 0)
      row = {"id": "0a0a0a0a", "on": time.strftime("%Y-%m-%d"), "setting": "path-bar", "before": "off", "after": "on", "state": "applied"}
      with change.journal().locked():
         change.journal().save([row])

      now = {"path-bar": "on"}
      with mock.patch.object(preferences, "read", side_effect=now.get), mock.patch.object(preferences, "write", side_effect=lambda name, value: now.update({name: value}) or True):
         result = self.undo(when="today", confirm=self.undo(when="today")["confirm"])

      self.assertEqual((result["status"], now, self.names()), ("undone", {"path-bar": "off"}, ["file"]))

   def test_one_that_cannot_go_back_makes_the_answer_partial(self):
      self.moved("kept", 0)
      self.moved("gone", 0)
      os.rename(os.path.join(self.folder, "moved-gone"), os.path.join(self.folder, "elsewhere"))

      result = self.undo(when="today", confirm=self.undo(when="today")["confirm"])
      self.assertEqual((result["status"], [row["status"] for row in result["actions"]]), ("partial", ["conflict", "undone"]))

   def test_changes_the_journal_dropped_are_admitted(self):
      with mock.patch.object(actions, "ROW_LIMIT", 2):
         for name in ("a", "b", "c"):
            self.moved(name, 3)

         self.assertNotIn("reason", self.undo(when="yesterday"))
         for name in ("d", "e", "f"):
            self.moved(name, 0)

      shown = self.undo(when="today")
      self.assertIn("reason", shown)
      self.assertEqual(self.undo(when="today", confirm=shown["confirm"])["status"], "partial")

   def test_a_yes_does_not_cover_a_change_made_after_it(self):
      self.moved("a", 0)
      shown = self.undo(when="today")
      self.moved("b", 0)

      self.assertEqual(self.undo(when="today", confirm=shown["confirm"])["status"], "refused")
      self.assertEqual(self.names(), ["moved-a", "moved-b"])

   def in_session(self, name):
      return mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": name})

   def test_changes_of_another_session_are_named_and_can_be_left_out(self):
      with self.in_session("other"):
         self.moved("theirs", 0)

      with self.in_session("here"):
         self.moved("ours", 0)
         shown = self.undo(when="today")
         self.assertEqual([(row["action"], row.get("session")) for row in shown["will_undo"]], [("Move ours", None), ("Move theirs", "another")])
         self.assertEqual(shown["from_elsewhere"], 1)

         only_ours = self.undo(when="this-session")
         self.assertNotIn("from_elsewhere", only_ours)
         result = self.undo(when="this-session", confirm=only_ours["confirm"])

      self.assertEqual((result["status"], self.names()), ("undone", ["moved-theirs", "ours"]))

   def test_a_change_without_a_mark_is_not_claimed_by_this_session(self):
      self.moved("older", 0)
      os.unlink(os.path.join(self.data, "sessions.json"))

      self.assertEqual(self.undo(when="today")["will_undo"][0]["session"], "not known")
      self.assertEqual(self.undo(when="this-session")["status"], "nothing_to_do")

   def test_a_setting_belongs_to_the_session_that_changed_it(self):
      now = {"path-bar": "off"}
      with mock.patch.object(preferences, "read", side_effect=now.get), mock.patch.object(preferences, "write", side_effect=lambda name, value: now.update({name: value}) or True):
         with self.in_session("other"):
            change.apply("path-bar", "on", "off")

         with self.in_session("here"):
            self.assertEqual(self.undo(when="today")["will_undo"][0]["session"], "another")
            self.assertEqual(self.undo(when="this-session")["status"], "nothing_to_do")

   def test_a_dropped_change_of_this_session_is_admitted(self):
      with mock.patch.object(actions, "ROW_LIMIT", 2):
         for name in ("a", "b", "c"):
            self.moved(name, 0)

      self.assertIn("reason", self.undo(when="this-session"))

   def test_forgetting_everything_removes_the_session_marks(self):
      self.moved("a", 0)
      registry.respond("forget", {"scope": "all"})
      self.assertFalse(os.path.exists(os.path.join(self.data, "sessions.json")))

   def test_one_of_change_and_since_is_needed(self):
      self.assertEqual(self.undo()["status"], "refused")
      self.assertEqual(self.undo(change="0a0a0a0a", when="today")["status"], "refused")


class JournalTest(helper.DataFolder):
   def row(self, name, state="applied"):
      return {"id": name, "run": "", "on": "2026-12-21", "kind": "window", "label": "Move", "what": {}, "state": state}

   def test_nothing_is_done_when_the_journal_cannot_be_saved(self):
      full = OSError(28, "No space left on device")
      with mock.patch.object(actions.Store, "save", side_effect=full), mock.patch.object(windows, "write") as write:
         self.assertRaises(OSError, actions.perform, "window", {}, "Move")

      write.assert_not_called()

   def test_a_damaged_journal_is_left_unchanged(self):
      os.mkdir(self.data, 0o700)
      path = os.path.join(self.data, "actions.json")
      for damage in ("[{}]", "[1]", "{", json.dumps([{**self.row("a"), "kind": "os"}]), json.dumps([{**self.row("a"), "lost": "3"}])):
         with self.subTest(damage):
            with open(path, "w") as target:
               target.write(damage)

            os.chmod(path, 0o600)
            result, _ = registry.respond("undo", {"change": "00000000"})
            self.assertEqual(result["status"], "damaged")
            with open(path) as saved:
               self.assertEqual(saved.read(), damage)

   def test_old_rows_go_first_and_unfinished_ones_stay(self):
      rows = [self.row("first", "pending")] + [self.row(str(number)) for number in range(actions.ROW_LIMIT + 5)]
      kept = actions.bounded(rows)

      self.assertEqual((len(kept), kept[0]["id"], kept[1]["id"]), (actions.ROW_LIMIT, "first", "6"))

   def test_an_unknown_change_is_not_undone(self):
      self.assertEqual(registry.respond("undo", {"change": "00000000"})[0]["status"], "unknown_change")
