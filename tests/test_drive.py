import json
import os
import signal
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import fixture_app
import helper
import actions
import apps
import consent
import drive
import native
import registry
import risk
import screen
import windows
from store import Refusal

WINDOW = "window:Fixture Window"


class SeeTest(fixture_app.FixtureCase):
   def test_controls_are_short_lines_with_their_state(self):
      result = self.call("see")

      self.assertEqual(result["status"], "ok")
      for line in (WINDOW, ".text:Count is 0", ".button:Ready [disabled]", ".checkbox:Option [off]", ".button:close"):
         self.assertIn(line, result["controls"])

   def test_a_password_field_is_named_and_never_read(self):
      shown = self.call("see")
      found = self.call("find_element", text="hunter2")

      self.assertIn(".textfield:Secret [secure, not read]", shown["controls"])
      self.assertNotIn("hunter2", registry.encode([shown, found]).replace('"text":"hunter2"', ""))
      self.assertEqual(found["status"], "not_found")

   def test_what_does_not_fit_is_counted(self):
      result = self.call("see", limit="5")
      shallow = self.call("see", depth="1")

      self.assertEqual(len(result["controls"]), 5)
      self.assertGreater(result["left_out"], 5)
      self.assertEqual(shallow["controls"], [WINDOW])
      self.assertGreater(shallow["left_out"], 10)

   def test_a_cut_reading_is_partial_and_proves_nothing(self):
      with mock.patch.object(screen.walk, "__defaults__", (4, 6, False)):
         self.assertEqual(self.call("see")["status"], "partial")
         self.assertEqual(self.call("find_element", text="Secret")["status"], "partial")
         self.assertEqual(self.call("press", control="button:Add")["status"], "too_large")
         self.assertEqual(self.call("wait_for", control="button:Nope", state="gone", seconds="0")["status"], "timed_out")

      self.assertEqual(self.notes(), [])

   def test_menus_show_ticks_and_grey_items(self):
      self.call("choose_menu", path="Things > Shout")
      result = self.call("see", part="menus", within="Things")

      self.assertIn("Shout [on]", result["items"])
      self.assertIn("Greyed [disabled]", result["items"])

   def test_an_app_that_hangs_is_not_an_empty_app(self):
      os.kill(self.app.process.pid, signal.SIGSTOP)
      try:
         result = self.call("see")
      finally:
         os.kill(self.app.process.pid, signal.SIGCONT)

      self.assertEqual(result["status"], "timed_out")
      self.assertNotIn("controls", result)

   def test_an_app_that_is_not_open_is_named(self):
      self.assertEqual(self.call("see", app="No Such App")["status"], "not_running")

   def test_find_gives_a_path_for_a_control(self):
      result = self.call("find_element", text="opt")

      self.assertEqual([row["control"] for row in result["matches"]], ["checkbox:Option"])
      self.assertEqual(result["matches"][0]["path"], WINDOW + " > checkbox:Option")


class ListTest(fixture_app.FixtureCase):
   def setUp(self):
      super().setUp()
      self.assertIn(self.call("choose_menu", path="Things > Long List")["status"], ("done", "ok"))
      self.assertEqual(self.call("wait_for", control="window:Long", state="appears", seconds="5")["status"], "done")

   def test_a_long_list_is_read_to_its_last_row_without_moving_it(self):
      front = next(app.name for app in apps.running() if app.is_active)
      seen = self.call("see", within="window:Long")
      pages = [self.call("see", part="list", within="window:Long")]
      while "next" in pages[-1] and len(pages) < 8:
         pages.append(self.call("see", part="list", within="window:Long", start=pages[-1]["next"].partition("start=")[2]))

      self.assertGreater(seen["rows_out_of_sight"], 100)
      self.assertIn("part=list", seen["next"])
      self.assertGreater(len(pages), 1)
      self.assertEqual({page["rows_in_all"] for page in pages}, {230})
      names = [row.split(" [")[0].partition(" |")[0] for page in pages for row in page["lists"][0]["rows"]]
      self.assertEqual(names, ["App %d" % number for number in range(1, 231)])
      self.assertEqual(self.call("see", within="window:Long")["controls"], seen["controls"])
      self.assertEqual(next(app.name for app in apps.running() if app.is_active), front)
      self.assertEqual(self.notes(), ["long list"])

   def test_a_row_says_its_name_once_and_its_switch_and_never_a_password(self):
      rows = self.call("see", part="list", within="window:Long", start="201")["lists"][0]["rows"]

      self.assertEqual(rows[:2], ["App 201 [on]", "App 202 [off]"])
      self.assertEqual(rows[19], "App 220 | [secure, not read] [off]")

   def test_a_window_without_a_list_and_a_start_without_a_list_are_refused(self):
      self.assertEqual(self.call("see", part="list", within=WINDOW)["status"], "not_found")
      self.assertEqual(self.call("see", start="2")["status"], "refused")


class PressTest(fixture_app.FixtureCase):
   def test_a_press_reports_what_changed(self):
      result = self.call("press", control="button:Add")

      self.assertEqual(result["status"], "done")
      self.assertEqual(result["risk"], "reversible")
      self.assertIn("text:Count is 1", registry.encode(result["changes"]))
      self.assertEqual(self.notes(), ["add"])

   def test_two_controls_with_one_name_are_refused(self):
      result = self.call("press", control="button:Twin")

      self.assertEqual(result["status"], "ambiguous")
      self.assertIn("2 controls", result["reason"])
      self.assertEqual(self.notes(), [])

   def test_a_missing_control_and_a_grey_one_are_refused(self):
      self.assertEqual(self.call("press", control="button:Nope")["status"], "not_found")
      self.assertEqual(self.call("press", control="button:Ready")["status"], "disabled")
      self.assertEqual(self.notes(), [])

   def test_a_final_button_needs_one_yes_for_exactly_that_button(self):
      asked = self.call("press", control="button:Send")
      self.assertEqual(asked["status"], "needs_yes")
      self.assertIn("button:Send", asked["will"])
      self.assertEqual(self.notes(), [])

      other = self.call("press", control="button:Add", confirm=asked["confirm"])
      self.assertEqual(other["status"], "refused")
      self.assertEqual(self.notes(), [])

      asked = self.call("press", control="button:Send")
      self.call("press", control="button:Send", confirm=asked["confirm"])
      self.assertEqual(self.notes(), ["pressed Send"])

      again = self.call("press", control="button:Send", confirm=asked["confirm"])
      self.assertEqual(again["status"], "refused")
      self.assertEqual(self.notes(), ["pressed Send"])

   def test_a_press_without_an_effect_is_not_called_done(self):
      result = self.call("press", control="button:Dead")

      self.assertEqual(self.notes(), ["pressed Dead"])
      self.assertEqual(result["status"], "no_effect_seen")

   def test_until_waits_for_a_late_effect_and_says_when_it_never_came(self):
      late = self.call("press", control="button:Late", until="enabled button:Ready")
      never = self.call("press", control="button:Add", until="appears window:Never")

      self.assertEqual(late["status"], "done")
      self.assertEqual(never["status"], "not_verified")

   def test_an_answer_in_a_sheet_needs_a_yes_except_cancel(self):
      opened = self.call("press", control="button:Ask Me", until="appears sheet")
      self.assertEqual(opened["status"], "done")

      self.assertEqual(self.call("press", control="button:Go")["status"], "needs_yes")
      self.assertEqual(self.notes(), [])
      self.assertEqual(self.call("press", control="button:Cancel")["status"], "done")
      self.assertEqual(self.notes(), ["cancelled"])

   def test_a_checkbox_can_be_put_back_once(self):
      result = self.call("press", control="checkbox:Option")
      self.assertEqual(result["status"], "done")
      self.assertIn(".checkbox:Option [on]", self.call("see")["controls"])

      self.assertEqual(self.call("undo", change=result["change"])["status"], "undone")
      self.assertIn(".checkbox:Option [off]", self.call("see")["controls"])


class MenuTest(fixture_app.FixtureCase):
   def test_a_menu_command_opens_a_window(self):
      result = self.call("choose_menu", path="Things > New Window", until="appears window:Extra")

      self.assertEqual((result["status"], result["chose"]), ("done", "Things > New Window"))

   def test_a_tick_is_enough_proof(self):
      self.assertEqual(self.call("choose_menu", path="Things > Shout")["changes"], {"menu_item": "now on"})

   def test_wrong_menu_items_are_refused(self):
      expected = {"Things > Nope": "not_found", "Things > Double": "ambiguous", "Things > Greyed": "disabled", "Things > Delete Everything": "needs_yes"}
      for path, status in expected.items():
         with self.subTest(path):
            self.assertEqual(self.call("choose_menu", path=path)["status"], status)

      self.assertEqual(self.notes(), [])

   def test_no_menu_command_reaches_a_password_field(self):
      """Paste and Dictation in a menu would type into it without a key press."""
      secret = screen.find_one(apps.find(fixture_app.NAME), "textfield:Secret", [])
      native.set_attribute(secret.element, "AXFocused", True)
      self.app.wait_until(lambda: native.attribute(secret.element, "AXFocused") is True)

      self.assertEqual(self.call("choose_menu", path="Things > New Window")["status"], "off_limits")
      self.assertEqual(self.notes(), [])


class WaitTest(fixture_app.FixtureCase):
   def test_a_condition_that_holds_ends_the_wait(self):
      self.assertEqual(self.call("wait_for", control="text:Count is 0", state="appears")["status"], "done")
      self.assertEqual(self.call("wait_for", control="checkbox:Option", state="off")["status"], "done")
      self.assertEqual(self.call("wait_for", control="button:Nope", state="gone")["status"], "done")

   def test_a_condition_that_never_holds_times_out(self):
      self.assertEqual(self.call("wait_for", control="button:Ready", state="enabled", seconds="0")["status"], "timed_out")
      self.assertEqual(self.call("wait_for", control="button:Twin", state="enabled", seconds="0")["status"], "timed_out")

   def test_text_goes_only_with_has(self):
      self.assertEqual(self.call("wait_for", control="textarea:Page", state="has")["status"], "refused")


class WaitForAPersonTest(helper.DataFolder):
   def test_a_code_that_comes_back_at_once_is_refused_and_used_up(self):
      plan = {"app": "A"}
      with mock.patch.object(consent, "READING_SECONDS", helper.READING_SECONDS):
         started = time.time()
         for waited, is_taken in ((0.4, False), (3, False), (helper.READING_SECONDS, True)):
            with self.subTest(waited=waited), mock.patch.object(consent.time, "time", return_value=started) as clock:
               token = consent.preview("press", plan)["confirm"]
               clock.return_value = started + waited
               if is_taken:
                  consent.spend("press", plan, token)
                  continue

               with self.assertRaises(Refusal) as refused:
                  consent.spend("press", plan, token)

               self.assertIn("before a person", str(refused.exception))
               clock.return_value = started + 60
               with self.assertRaises(Refusal) as again:
                  consent.spend("press", plan, token)

               self.assertIn("unknown, used", str(again.exception))

   def test_a_command_that_answers_itself_changes_nothing(self):
      with mock.patch.object(consent, "READING_SECONDS", helper.READING_SECONDS), mock.patch.object(drive, "do_press", side_effect=self.asks) as pressed:
         asked = registry.respond("press", {"app": "Any", "control": "button:Uninstall"})[0]
         told = registry.respond("press", {"app": "Any", "control": "button:Uninstall", "confirm": asked["confirm"]})[0]

      self.assertEqual((asked["status"], told["status"], pressed.call_count), ("needs_yes", "refused", 1))
      self.assertIn("each", asked["several"])

   @staticmethod
   def asks(is_agreed, **fields):
      if not is_agreed:
         raise drive.NeedsYes("press it")

      return {"status": "done"}


class EachTest(helper.DataFolder):
   STEPS = [{"do": "press", "app": "Any", "control": "button:Details for {each}"}, {"do": "press", "app": "Any", "control": "button:Done"}]

   def run_each(self, names, confirm=None, steps=None, results=None, levels=(risk.IRREVERSIBLE, risk.REVERSIBLE)):
      self.ran = []

      def step(step, level, names, run):
         self.ran.append((step["control"], level))
         return dict((results or {}).get(step["control"], {"status": "done"}))

      fields = {"steps": json.dumps(steps or self.STEPS), "each": json.dumps(names), **({"confirm": confirm} if confirm else {})}
      with mock.patch.object(drive, "weigh", return_value=list(levels)), mock.patch.object(drive, "run_step", side_effect=step):
         return registry.respond("batch", fields)[0]

   def test_one_yes_covers_every_name_and_nothing_else(self):
      asked = self.run_each(["One", "Two"])
      self.assertEqual((asked["status"], asked["for_each"], self.ran), ("needs_yes", ["One", "Two"], []))
      self.assertEqual(asked["steps"], ["press app=Any control=button:Details for {each}", "press app=Any control=button:Done"])
      self.assertEqual(asked["cannot_be_undone"], asked["steps"][:1])

      other = self.run_each(["One", "Two", "Three"], asked["confirm"])
      self.assertEqual((other["status"], self.ran), ("refused", []))

      done = self.run_each(["One", "Two"], asked["confirm"])
      self.assertEqual((done["status"], done["done_for"], done["of"]), ("done", ["One", "Two"], 2))
      self.assertEqual(self.ran, [("button:Details for One", risk.IRREVERSIBLE), ("button:Done", risk.REVERSIBLE), ("button:Details for Two", risk.IRREVERSIBLE), ("button:Done", risk.REVERSIBLE)])
      self.assertEqual(self.run_each(["One", "Two"], asked["confirm"])["status"], "refused")

   def test_the_first_name_that_is_not_proven_ends_the_list(self):
      reversible = (risk.REVERSIBLE, risk.REVERSIBLE)
      found = self.run_each(["One", "Two", "Three"], levels=reversible, results={"button:Details for Two": {"status": "not_verified", "undo": "x"}})
      self.assertEqual((found["status"], found["done_for"], found["stopped_at"], found["not_started"]), ("stopped", ["One"], "Two", ["Three"]))
      self.assertEqual([row["status"] for row in found["steps"]], ["not_verified"])
      self.assertTrue(found["undo_all"].startswith("undo change="))
      self.assertNotIn(("button:Details for Three", risk.REVERSIBLE), self.ran)

   def test_the_whole_list_shares_one_time_limit(self):
      for seconds, done, stopped, waiting in ((50, [], "One", ["Two", "Three"]), (40, ["One"], None, ["Two", "Three"])):
         clock = iter(range(0, 100000, seconds))
         with self.subTest(seconds=seconds), mock.patch.object(drive.time, "monotonic", side_effect=lambda: next(clock)):
            found = self.run_each(["One", "Two", "Three"], levels=(risk.REVERSIBLE, risk.REVERSIBLE))
            self.assertEqual((found["status"], found["done_for"], found.get("stopped_at"), found["not_started"]), ("timed_out", done, stopped, waiting))

   def test_lists_that_are_not_clear_are_refused(self):
      for names in ([], ["One", "one"], ["One", 2], [" "], "One", ["n%d" % number for number in range(drive.EACH_LIMIT + 1)], ["One\u202e"]):
         self.assertEqual((self.run_each(names)["status"], self.ran), ("refused", []), names)

      self.assertEqual(self.run_each(["One"], steps=self.STEPS[1:])["status"], "refused")
      self.assertEqual(self.run_each(["One", "Two"], steps=[{**self.STEPS[1], "ask": drive.EACH}])["status"], "refused")
      alone = registry.respond("batch", {"steps": json.dumps(self.STEPS)})[0]
      self.assertEqual(alone["status"], "refused")
      self.assertIn("each=", registry.respond("batch", {})[0]["reason"])


class ShowTest(unittest.TestCase):
   APP = apps.App(1, "Any", "test.any", False, False, True)

   def open_it(self, comes_forward, bundle="test.any", main="window"):
      app = self.APP._replace(bundle=bundle)
      state = {"AXFrontmost": False, "AXMainWindow": main}
      opened = {"status": "already_open", "app": app.name, "bundle": app.bundle}
      with mock.patch.object(apps, "open_app", return_value=opened), mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "run") as ran, \
            mock.patch.object(apps, "ancestors", return_value=[]), \
            mock.patch.object(native, "is_trusted", return_value=True), mock.patch.object(native, "application", return_value="app"), \
            mock.patch.object(windows, "main_window", return_value="window") as looked, mock.patch.object(windows, "FRONT_SECONDS", 0.1), \
            mock.patch.object(native, "set_attribute", side_effect=lambda _, name, value: state.update({name: value and comes_forward})), \
            mock.patch.object(native, "attribute", side_effect=lambda _, name: state.get(name)), mock.patch.object(native, "perform") as performed:
         return drive.open_app("Any"), ran, performed, looked

   def test_an_app_that_is_already_open_is_brought_to_the_front(self):
      result, ran, performed, _ = self.open_it(True)

      ran.assert_called_once_with("/usr/bin/open", "-b", "test.any")
      performed.assert_called_once_with("window", "AXRaise")
      self.assertIs(result["in_front"], True)

   def test_an_app_that_stays_behind_is_not_called_in_front(self):
      result, _, _, _ = self.open_it(False)

      self.assertIs(result["in_front"], False)
      self.assertEqual(result["note"], windows.UNPROVEN_FRONT)

   def test_a_window_left_behind_another_is_not_called_in_front(self):
      result, _, _, _ = self.open_it(True, main="another")

      self.assertIs(result["in_front"], False)

   def test_a_permission_prompt_is_left_for_the_person(self):
      result, ran, performed, looked = self.open_it(True, "com.apple.SecurityAgent")

      ran.assert_not_called()
      performed.assert_not_called()
      looked.assert_not_called()
      self.assertNotIn("in_front", result)

   def test_an_app_that_holds_secrets_is_brought_forward_without_being_read(self):
      result, ran, _, looked = self.open_it(True, "com.apple.Passwords")

      ran.assert_called_once()
      looked.assert_not_called()
      self.assertNotIn("in_front", result)


class SharedNameTest(helper.DataFolder):
   APP = apps.App(1, "Any", "test.any", False, False, True)

   def among(self, frames, call, process=1):
      app = self.APP._replace(process=process)
      nodes = {element: SimpleNamespace(role="window", name="Start Page", element=element) for element in frames}
      with mock.patch.object(screen, "roots", return_value=list(frames)), mock.patch.object(screen, "read_node", side_effect=lambda element, *_: (nodes[element], None)), \
            mock.patch.object(screen, "require_access"), mock.patch.object(windows, "frame", side_effect=lambda element: list(frames[element])), \
            mock.patch.object(windows, "set_frame", side_effect=frames.__setitem__), mock.patch.object(windows, "screens", return_value=[[0, 0, 1000, 800]]), \
            mock.patch.object(windows, "main_window", return_value="second"), mock.patch.object(windows, "show", return_value=True), \
            mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "drivable", side_effect=lambda one: one):
         return call()

   def stacked(self):
      return {"first": [40, 60, 600, 500], "second": [40, 60, 600, 500]}

   def test_front_moves_only_the_main_window_and_a_later_call_puts_it_back(self):
      frames = self.stacked()

      moved = self.among(frames, lambda: windows.arrange("Any", "left", "front"))
      self.assertEqual((moved["status"], frames["first"], frames["second"]), ("done", [40, 60, 600, 500], [0, 0, 500, 800]))

      undone = self.among(frames, lambda: actions.undo(moved["change"]))
      self.assertEqual((undone["status"], frames), ("undone", self.stacked()))

   def test_a_shared_name_alone_is_still_unclear(self):
      self.assertRaisesRegex(Refusal, "window=front", self.among, self.stacked(), lambda: windows.arrange("Any", "left", "Start Page"))

   def moved_front(self):
      frames = {"first": [0, 0, 500, 800], "second": [40, 60, 600, 500]}

      return frames, self.among(frames, lambda: windows.arrange("Any", "left", "front"))["change"]

   def test_undo_leaves_another_window_that_stands_where_the_moved_one_was_put(self):
      frames, change = self.moved_front()
      frames["second"] = [90, 90, 600, 500]

      undone = self.among(frames, lambda: actions.undo(change))

      self.assertEqual((undone["status"], frames), ("conflict", {"first": [0, 0, 500, 800], "second": [90, 90, 600, 500]}))

   def test_undo_leaves_another_window_when_the_moved_one_is_closed(self):
      frames, change = self.moved_front()
      del frames["second"]

      undone = self.among(frames, lambda: actions.undo(change))

      self.assertEqual((undone["status"], frames), ("not_found", {"first": [0, 0, 500, 800]}))

   def test_a_shared_name_is_not_guessed_after_the_app_restarts(self):
      frames, change = self.moved_front()
      del frames["second"]

      undone = self.among(frames, lambda: actions.undo(change), process=2)

      self.assertEqual((undone["status"], frames), ("conflict", {"first": [0, 0, 500, 800]}))

   def test_the_only_window_of_a_name_is_put_back_after_the_app_restarts(self):
      frames = {"second": [40, 60, 600, 500]}
      change = self.among(frames, lambda: windows.arrange("Any", "left"))["change"]
      restarted = {"reopened": frames["second"]}

      undone = self.among(restarted, lambda: actions.undo(change), process=2)

      self.assertEqual((undone["status"], restarted), ("undone", {"reopened": [40, 60, 600, 500]}))


class LayoutRecipeTest(unittest.TestCase):
   def test_every_app_is_opened_before_any_window_is_moved(self):
      with open(os.path.join(helper.ROOT, "recipes", "modes.json"), encoding="utf-8") as shipped:
         recipes = json.load(shipped)

      for name in ("side-by-side", "three-across", "focus-on-app"):
         with self.subTest(name):
            opened = set()
            for step in recipes[name]["steps"]:
               if step["do"] == "open_app":
                  opened.add(step["app"])
               elif step["do"] == "arrange_window":
                  self.assertIn(step["app"], opened)


class ChangeReportTest(unittest.TestCase):
   def test_a_row_that_repeats_is_told_once_with_a_count(self):
      lines = ("image:Tabs", "image:Tabs", "image:Tabs", "button:Go")
      after = screen.Reading([SimpleNamespace(role="image", has_label=True, line=lambda line=line: line) for line in lines], False, 0)

      self.assertEqual(screen.difference(screen.Reading([], False, 0), after), {"appeared": ["image:Tabs x3", "button:Go"]})


class GuardTest(helper.DataFolder):
   def test_without_accessibility_every_operation_says_denied(self):
      app = apps.App(1, "Any", "test.any", False, False, True)
      calls = {
         "see": {"app": "Any"}, "find_element": {"app": "Any", "text": "x"}, "windows": {"app": "Any"},
         "wait_for": {"app": "Any", "control": "button:x", "state": "gone"}, "press": {"app": "Any", "control": "button:x"},
         "type_text": {"app": "Any", "control": "textarea", "text": "x"}, "choose_menu": {"app": "Any", "path": "A > B"},
         "arrange_window": {"app": "Any", "place": "left"},
      }
      with mock.patch.object(native, "is_trusted", return_value=False), mock.patch.object(apps, "find", return_value=app):
         for name, fields in calls.items():
            with self.subTest(name):
               result, is_error = registry.respond(name, fields)
               self.assertEqual((result["status"], is_error), ("denied", True), result)

   def test_apps_that_hold_secrets_or_prompts_are_off_limits(self):
      for bundle, can_read in (("com.apple.Passwords", False), ("com.apple.SecurityAgent", True), ("com.anthropic.claudefordesktop", True)):
         app = apps.App(1, "App", bundle, False, False, True)
         with self.subTest(bundle), mock.patch.object(apps, "find", return_value=app):
            for name, fields in (("press", {"control": "button:Allow"}), ("type_text", {"control": "textarea", "text": "x"}), ("choose_menu", {"path": "A > B"})):
               self.assertEqual(registry.respond(name, {"app": "App", **fields})[0]["status"], "off_limits")

            if not can_read:
               self.assertEqual(registry.respond("see", {"app": "App"})[0]["status"], "off_limits")

   def test_the_app_that_runs_claude_is_off_limits(self):
      app = apps.App(4242, "Some Terminal", "test.terminal", False, False, True)
      with mock.patch.object(apps, "ancestors", return_value=[4242]):
         self.assertRaisesRegex(Refusal, "permission prompts", apps.drivable, app)

   def test_final_words_keys_and_typing(self):
      final = ("button:Send", "button:Buy Now", "menu:Empty Trash...", "button:Don\u2019t Save", "button:#x12", "button:", "button:Allow", "words:OK")
      for label in final:
         self.assertEqual(risk.of_label("test.app", label), risk.IRREVERSIBLE, label)

      for label in ("button:Add", "menu:New Window", "button:Sender list", "button:Bold"):
         self.assertEqual(risk.of_label("test.app", label), risk.REVERSIBLE, label)

      self.assertEqual(risk.of_label("test.app", "button:Senden", speaks_english=False), risk.IRREVERSIBLE)
      self.assertEqual(risk.of_keys("test.app", "command+n"), risk.REVERSIBLE)
      self.assertEqual(risk.of_keys("test.app", "return"), risk.IRREVERSIBLE)
      self.assertEqual(risk.of_keys("test.app", "option+cmd+delete"), risk.IRREVERSIBLE)
      self.assertEqual(risk.of_typing("com.apple.MobileSMS", "hi\n"), risk.IRREVERSIBLE)
      self.assertEqual(risk.of_typing("com.apple.Terminal", "ls"), risk.IRREVERSIBLE)
      self.assertEqual(risk.of_typing("com.apple.TextEdit", "a\nb"), risk.REVERSIBLE)

   def test_labels_and_keys_that_cannot_be_taken_back_ask(self):
      for label in ("button:Archive", "button:Block Contact", "button:Move to Junk", "button:Unsubscribe", "button:Decline", "menu:Report Spam"):
         self.assertEqual(risk.of_label("com.apple.mail", label), risk.IRREVERSIBLE, label)

      self.assertEqual(risk.of_label("com.apple.Notes", "menu:Block Quote"), risk.REVERSIBLE)
      for keys in ("delete", "forwarddelete", "option+delete"):
         self.assertEqual(risk.of_keys("com.apple.mail", keys), risk.IRREVERSIBLE, keys)

      self.assertEqual(risk.of_keys("com.apple.Notes", "delete"), risk.IRREVERSIBLE)
      for keys in ("ctrl+cmd+a", "cmd+shift+j"):
         self.assertEqual(risk.of_keys("com.apple.mail", keys), risk.IRREVERSIBLE, keys)
         self.assertEqual(risk.of_keys("test.app", keys), risk.REVERSIBLE, keys)

      self.assertEqual(risk.of_keys("com.apple.TextEdit", "delete"), risk.REVERSIBLE)

   def test_text_and_cells_that_name_a_final_action_ask(self):
      app = apps.App(1, "Mail", "com.apple.mail", False, False, True)

      def rated(role, name):
         node = screen.Node()
         node.role, node.name, node.parent = role, name, None
         step = {"do": "press", "app": "Mail", "control": role + ":" + name}
         with mock.patch.object(risk, "speaks_english", return_value=True):
            return drive.press_risk(app, node), drive.expected_risk(step, {"mail": app.bundle}, True)

      for role in ("text", "cell"):
         for name in ("Unsubscribe", "Delete Account", "Move to Trash", "Send\u2026"):
            self.assertEqual(rated(role, name), (risk.IRREVERSIBLE, risk.IRREVERSIBLE), role + ":" + name)

      for role, name in (("text", "Count is 0"), ("cell", "Your order has shipped"), ("cell", "Delete the old draft today"), ("row", "Unsubscribe"), ("text", "")):
         self.assertEqual(rated(role, name), (risk.REVERSIBLE, risk.REVERSIBLE), role + ":" + name)

   def test_a_control_without_a_name_asks(self):
      app = apps.App(1, "Any", "test.app", False, False, True)
      for role, level in (("button", risk.IRREVERSIBLE), ("image", risk.IRREVERSIBLE), ("row", risk.REVERSIBLE), ("textfield", risk.REVERSIBLE)):
         node = screen.Node()
         node.role, node.name, node.parent = role, "", None
         with self.subTest(role), mock.patch.object(risk, "speaks_english", return_value=True):
            self.assertEqual(drive.press_risk(app, node), level)
            self.assertEqual(drive.expected_risk({"do": "press", "app": "Any", "control": role}, {"any": "test.app"}, True), level)

   def pressed(self, operation, code, effect, before=(), **fields):
      app = apps.App(1, "Any", "test.app", False, False, True)
      node = mock.Mock(element="button", role="button", value=None, is_enabled=True)
      node.selector.return_value, node.path.return_value = "button:Go", "window:Main > button:Go"
      with mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "drivable", side_effect=lambda one: one), \
            mock.patch.object(screen, "require_access"), mock.patch.object(drive, "refuse_privacy_pane"), mock.patch.object(drive, "refuse_password_focus"), \
            mock.patch.object(screen, "find_one", return_value=node), mock.patch.object(screen, "menu_item", return_value=("item", True, False)), \
            mock.patch.object(native, "attribute", return_value=None), mock.patch.object(drive, "press_risk", return_value=risk.REVERSIBLE), \
            mock.patch.object(risk, "speaks_english", return_value=True), \
            mock.patch.object(drive, "Watch", return_value=mock.Mock(before=screen.Reading(list(before), False, 0))), \
            mock.patch.object(native, "action_names", return_value=["AXPress"]), mock.patch.object(native, "perform", return_value=code), \
            mock.patch.object(drive, "after_effect", return_value=effect):
         return registry.respond(operation, {"app": "Any", **fields})[0]

   def test_an_error_from_macos_is_never_told_as_nothing_done(self):
      nothing, something = {"status": "no_effect_seen", "reason": "Nothing."}, {"status": "done", "changes": {"appeared": ["text:12:01"]}}
      for operation, fields in (("press", {"control": "button:Go"}), ("choose_menu", {"path": "Edit > Go"})):
         for effect in (nothing, something):
            with self.subTest(operation=operation, effect=effect["status"]):
               result = self.pressed(operation, -25205, effect, **fields)
               self.assertEqual(result["status"], "not_verified")
               self.assertIn("may have worked", result["reason"])
               self.assertEqual(result.get("changes"), effect.get("changes"))
               self.assertEqual(self.pressed(operation, native.OK, effect, **fields)["status"], effect["status"])

   def test_an_error_from_macos_does_not_outweigh_proof(self):
      seen = {"status": "done", "until": "gone sheet", "changes": {"went_away": ["sheet"]}}
      sheet = screen.Node()
      sheet.element, sheet.parent, sheet.role, sheet.name = "sheet", None, "sheet", ""
      for operation, fields in (("press", {"control": "button:Go"}), ("choose_menu", {"path": "Edit > Go"})):
         self.assertEqual(self.pressed(operation, -25205, seen, before=[sheet], until="gone sheet", **fields)["status"], "done")
         self.assertEqual(self.pressed(operation, -25205, seen, until="gone sheet", **fields)["status"], "not_verified")
         self.assertEqual(self.pressed(operation, native.OK, seen, until="gone sheet", **fields)["status"], "done")

      self.assertEqual(self.pressed("press", -25205, {"status": "done", "changes": {"app": "Any quit"}}, control="button:Go")["status"], "done")

   def test_a_switch_that_already_stands_as_wanted_is_left_alone(self):
      app = apps.App(1, "Any", "test.app", False, False, True)
      node = screen.Node()
      node.element, node.parent, node.role, node.name, node.is_enabled = "switch", None, "switch", "Live", True
      for value, until, is_left in ((0, "off switch:Live", True), (1, "on switch:Live", True), (1, "off switch:Live", False), (0, "off switch:Other", False), (0, "gone sheet", False), (0, None, False)):
         node.value = value
         with self.subTest(value=value, until=until), mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "drivable", side_effect=lambda one: one), \
               mock.patch.object(screen, "require_access"), mock.patch.object(drive, "refuse_privacy_pane"), mock.patch.object(screen, "find_one", return_value=node), \
               mock.patch.object(drive, "press_risk", return_value=risk.IRREVERSIBLE), mock.patch.object(drive.actions, "perform") as performed:
            result = registry.respond("press", {"app": "Any", "control": "switch:Live", **({"until": until} if until else {})})[0]
            self.assertEqual((result["status"], performed.called), ("already_there" if is_left else "needs_yes", False))

   def test_words_without_a_role_are_a_name_and_ask_like_an_unknown_control(self):
      self.assertEqual(screen.split("Details for Player"), ("any", "details for player"))
      self.assertEqual((screen.split("sheet"), screen.split("button:Save As")), (("sheet", None), ("button", "save as")))
      self.assertEqual(drive.expected_risk({"do": "press", "app": "Any", "control": "Details for Player"}, {"any": "test.app"}, True), risk.IRREVERSIBLE)

   def test_menu_commands_stop_while_a_password_field_has_the_keyboard(self):
      app = apps.App(1, "Any", "test.app", False, False, True)
      held = native.make_text("a control")
      for subrole, status in (("AXSecureTextField", "off_limits"), ("AXSearchField", "not_verified")):
         answers = {"AXFocusedUIElement": held, "AXSubrole": subrole}
         with self.subTest(subrole), mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "drivable", side_effect=lambda one: one), \
               mock.patch.object(screen, "require_access"), mock.patch.object(screen, "menu_item", return_value=(held, True, False)), \
               mock.patch.object(native, "application", return_value=held), mock.patch.object(native, "attribute", side_effect=lambda _, name: answers.get(name)), \
               mock.patch.object(risk, "speaks_english", return_value=True), mock.patch.object(drive, "Watch"), \
               mock.patch.object(drive, "after_effect", return_value={"status": "no_effect_seen"}), \
               mock.patch.object(native, "perform", return_value=-1) as performed:
            result, _ = registry.respond("choose_menu", {"app": "Any", "path": "Edit > Paste"})
            self.assertEqual((result["status"], performed.called), (status, status == "not_verified"), result)

   def test_a_menu_title_is_listed_and_never_opened(self):
      app = apps.App(1, "Any", "test.app", False, False, True)
      title, menu, item = (native.make_text(name) for name in ("title", "menu", "item"))
      answers = {
         (title, "AXChildren"): [menu], (menu, "AXRole"): "AXMenu", (menu, "AXChildren"): [item],
      }
      with mock.patch.object(apps, "find", return_value=app), mock.patch.object(apps, "drivable", side_effect=lambda one: one), \
            mock.patch.object(screen, "require_access"), mock.patch.object(screen, "menu_item", return_value=(title, True, False)), \
            mock.patch.object(native, "attribute", side_effect=lambda element, name: answers.get((element, name))), \
            mock.patch.object(native, "attributes", return_value=["Delete 3 Items", True, None]), \
            mock.patch.object(native, "perform") as performed:
         result, _ = registry.respond("choose_menu", {"app": "Any", "path": "Image"})

      self.assertEqual((result["status"], performed.called), ("refused", False), result)
      self.assertIn("Delete 3 Items", result["reason"])

   def test_pasting_into_a_terminal_asks_like_typing_there(self):
      for label in ("menu:Paste", "menu:Paste Selection", "menu:Paste Escaped Text"):
         self.assertEqual(risk.of_label("com.apple.Terminal", label), risk.IRREVERSIBLE, label)
         self.assertEqual(risk.of_label("com.apple.TextEdit", label), risk.REVERSIBLE, label)

      self.assertEqual(risk.of_label("com.apple.Terminal", "menu:New Window"), risk.REVERSIBLE)

   def test_every_known_terminal_asks_before_typing(self):
      for bundle in ("com.apple.Terminal", "com.github.wez.wezterm", "co.zeit.hyper", "org.tabby"):
         self.assertEqual(risk.of_typing(bundle, "ls"), risk.IRREVERSIBLE, bundle)

   def test_a_yes_runs_out(self):
      token = consent.preview("press", {"app": "A"})["confirm"]
      later = time.time() + consent.SECONDS + 1
      with mock.patch.object(consent.time, "time", return_value=later):
         self.assertRaises(Refusal, consent.spend, "press", {"app": "A"}, token)


class BatchTest(fixture_app.FixtureCase):
   def batch(self, *steps, **fields):
      return self.call("batch", steps=json.dumps([{"app": fixture_app.NAME, **step} for step in steps]), **fields)

   def test_steps_run_in_order_and_undo_together(self):
      result = self.batch(
         {"do": "choose_menu", "path": "Things > New Window", "as": "extra"},
         {"do": "type_text", "within": "$extra", "control": "textfield", "text": "Hi"},
         {"do": "type_text", "control": "textarea:Page", "text": "Hello"},
         {"do": "wait_for", "control": "textarea:Page", "state": "has", "text": "Hello"},
      )

      self.assertEqual((result["status"], len(result["steps"])), ("done", 4), result)
      undone = self.call("undo", change=result["undo_all"].split("=")[1])
      self.assertEqual(undone["status"], "undone", undone)
      self.assertNotIn("Hello", registry.encode(self.call("see")))

   def test_the_first_unproven_step_stops_the_rest(self):
      result = self.batch({"do": "press", "control": "button:Twin"}, {"do": "press", "control": "button:Add"})

      self.assertEqual((result["status"], len(result["steps"]), result["steps"][0]["status"]), ("stopped", 1, "ambiguous"))
      self.assertEqual(self.notes(), [])

   def test_a_final_step_asks_before_anything_runs(self):
      steps = ({"do": "press", "control": "button:Add"}, {"do": "press", "control": "button:Send"})
      asked = self.batch(*steps)

      self.assertEqual((asked["status"], len(asked["cannot_be_undone"])), ("needs_yes", 1))
      self.assertEqual(self.notes(), [])
      self.batch(*steps, confirm=asked["confirm"])
      self.assertEqual(self.notes(), ["add", "pressed Send"])

   def test_a_final_step_only_the_screen_can_show_still_stops(self):
      result = self.batch({"do": "press", "control": "button:Ask Me", "until": "appears sheet"}, {"do": "press", "control": "button:Go"})

      self.assertEqual((result["status"], result["steps"][-1]["status"]), ("stopped", "needs_yes"))
      self.assertEqual(self.notes(), [])

   def test_a_wrong_step_is_refused_before_the_first_one_runs(self):
      good = {"do": "press", "control": "button:Add"}
      for bad in ({"do": "forget", "scope": "all"}, {"do": "press"}, {"do": "press", "control": "button:Send", "confirm": "00000000"}):
         with self.subTest(bad):
            self.assertEqual(self.batch(good, bad)["status"], "refused")

      self.assertEqual(self.call("batch", steps="not json")["status"], "refused")
      self.assertEqual(self.notes(), [])
