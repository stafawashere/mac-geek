"""The catalogue, app packs, teaching and the doctor. Apps are stood in for, and the scripts that fail run for real."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import helper
import catalogue
import companion
import consent
import doctor
import drive
import packs
import registry
import tasks
from diagnosis import security
import teach
from store import Refusal


class RecipeCase(helper.DataFolder):
   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def recipe(self, recipe_name, confirm=None, **inputs):
      return self.ask("run_recipe", recipe=recipe_name, inputs=json.dumps(inputs), **({"confirm": confirm} if confirm else {}))


class CatalogueTest(RecipeCase):
   def test_every_shipped_recipe_is_sound(self):
      listed = catalogue.shipped()
      self.assertGreater(len(listed), 90)
      for name, recipe in listed.items():
         with self.subTest(recipe=name):
            self.assertEqual(catalogue.faults(name, recipe), [])

   def test_a_recipe_never_claims_less_risk_than_its_steps(self):
      for name, recipe in catalogue.shipped().items():
         least = [catalogue.LEAST_RISK.get(step["do"], "reversible") for step in recipe["steps"] if step["do"] in catalogue.ACTIONS]
         is_final = any(step.get("act") in packs.FINAL_ACTS or step.get("force") for step in recipe["steps"])
         wanted = catalogue.risk.highest(least + (["irreversible"] if is_final else []))
         with self.subTest(recipe=name):
            self.assertGreaterEqual(catalogue.risk.ORDER.index(recipe["risk"]), catalogue.risk.ORDER.index(wanted))

   def test_plain_words_find_the_right_recipe_and_only_a_few(self):
      wanted = {"clean up my downloads folder": "tidy-folder", "uninstall zoom": "remove-app", "mac is slow": "check-speed", "split the screen": "side-by-side", "stop the mac from sleeping": "keep-awake", "text my friend": "send-message"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            found = self.ask("find_recipe", words=words)
            self.assertIn(name, [row["recipe"] for row in found["recipes"]])
            self.assertLessEqual(len(found["recipes"]), 5)
            self.assertLess(len(json.dumps(found)), 2000)

      self.assertEqual(self.ask("find_recipe", words="qwertyuiop")["status"], "not_found")

   def test_everyday_phrasings_mostly_find_their_recipe_first(self):
      with open(os.path.join(os.path.dirname(__file__), "phrasings.json"), encoding="utf-8") as saved:
         wanted = {words: name for group in json.load(saved).values() for words, name in group.items()}

      listed = {words: [row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])] for words in wanted}
      first = [words for words, name in wanted.items() if listed[words][:1] == [name]]
      found = [words for words, name in wanted.items() if name in listed[words]]

      self.assertGreaterEqual(len(first), 103, sorted(set(wanted) - set(first)))
      self.assertGreaterEqual(len(found), 116, sorted(set(wanted) - set(found)))
      self.assertEqual(listed["organize move files into folders"][:1], ["file-into-folders"])

   def test_warranty_sleep_and_battery_use_searches_find_their_recipe_first(self):
      wanted = {"do I have applecare": "check-warranty", "coverage details": "check-warranty", "why does my mac not sleep": "check-sleep", "what is using my battery": "check-battery-use"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], [name])

   def test_what_live_test_one_missed_is_found_first(self):
      wanted = {"timer": "set-timer", "set a timer for 5 minutes": "set-timer", "which apps can see my screen": "list-app-permissions", "my airpods are not working": "fix-sound-output", "what opens when I log in": "list-login-items"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_what_live_test_two_missed_is_offered(self):
      wanted = {"trash everything older than six months": "trash-old-files", "what is safe to get rid of in this folder": "folder-sizes", "make small jpg copies of all the pictures": "resize-picture", "is my mac safe": "check-security"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

      renaming = [row["recipe"] for row in self.ask("find_recipe", words="change scan to page in every file name")["recipes"]]
      self.assertIn("rename-many-files", renaming[:2])

   def test_getting_rid_of_several_files_finds_the_list_and_one_file_does_not(self):
      wanted = {"trash these files": "trash-files", "delete these three files": "trash-files", "move a few files to the trash": "trash-files", "throw these files away": "trash-files", "delete this file": "trash-file", "throw this file away": "trash-file", "get rid of old files": "trash-old-files"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_what_live_test_four_missed_is_found_first(self):
      wanted = {
         "which file is oldest": "list-folder", "what is the oldest file in this folder": "list-folder", "which file is newest": "list-folder",
         "pad the numbers in file names": "pad-numbers", "add leading zeros to the file names": "pad-numbers", "make the numbers two digits": "pad-numbers",
         "keep the numbers but make them line up when sorted": "pad-numbers",
         "number the files oldest first": "number-files", "rename a bunch of files": "rename-many-files",
      }
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_words_that_only_look_alike_are_not_offered(self):
      unwanted = {"storage full": {"fans-full"}, "free up space": {"show-status-bar", "hide-dock"}, "what is using all my storage": {"music-repeat", "check-battery-use"}, "remove a system extension": {"trash-empty-folders", "trash-file", "remove-app"}, "delete leftover files of an app": {"list-system-extensions"}, "test my connection": {"test-internet-speed"}}
      for words, names in unwanted.items():
         with self.subTest(words=words):
            listed = [row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]]
            self.assertEqual(set(listed) & names, set())

      for words, name in {"storage full": "check-storage", "fans at full speed": "fans-full", "show free space in finder": "show-status-bar", "repeat all songs": "music-repeat", "make my mac quieter": "fans-quiet", "uninstall zoom": "remove-app", "what is using my battery": "check-battery-use"}.items():
         with self.subTest(words=words):
            self.assertEqual(self.ask("find_recipe", words=words)["recipes"][0]["recipe"], name)

   def test_the_newest_recipes_are_found_first(self):
      wanted = {
         "remove a system extension": "list-system-extensions", "uninstall a network extension": "list-system-extensions", "compare this zip with the folder": "compare-archive", "is this zip already unpacked": "compare-archive", "zip a file": "zip-file", "compare two folders": "compare-folders",
         "iphone simulators taking space": "check-simulators", "what fills my simulator": "check-simulators", "how fast is my internet": "test-internet-speed", "sites loading so slow": "check-network", "test my connection": "check-network", "my wifi is lagging": "check-network",
      }
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_a_question_about_a_zip_offers_the_comparison_too(self):
      listed = [row["recipe"] for row in self.ask("find_recipe", words="which files in this zip are not in the folder")["recipes"]]
      self.assertIn("compare-archive", listed[:2])

   def test_a_request_for_room_finds_the_reading_that_answers_it(self):
      wanted = {"audit all junk files and free up space": "check-storage", "what can i delete to free storage": "check-storage", "audit my photos library for junk": "audit-photos", "unused apps i can remove": "find-unused-apps"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_a_dock_that_is_too_big_leads_to_its_settings_page(self):
      wanted = {"my dock is too big": "open-settings-page", "the dock is huge": "open-settings-page", "big files": "find-big-files", "my downloads folder is too big": "folder-sizes", "make the dock disappear": "hide-dock"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_a_question_that_only_reads_is_not_offered_the_trash(self):
      for words in ("what files changed this month", "find mail older than a year", "find notes older than a month", "show files older than six months", "list everything from last month", "find copies of the same file"):
         with self.subTest(words=words):
            offered = [row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])]
            self.assertEqual([name for name in offered if name.startswith("trash-")], [])

      self.assertEqual(self.ask("find_recipe", words="what files changed this month")["recipes"][0]["recipe"], "find-recent-files")
      self.assertEqual(self.ask("find_recipe", words="throw away old files")["recipes"][0]["recipe"], "trash-old-files")

   def test_a_miss_sends_claude_to_the_app_and_to_teach(self):
      missed = self.ask("find_recipe", words="zzgarble")
      self.assertEqual(missed["status"], "not_found")
      self.assertRegex(missed["reason"], r"Do it yourself in the app.*teach")

   def test_general_words_alone_do_not_offer_a_recipe(self):
      wanted = {"turn off wifi": "check-network", "turn off bluetooth": "open-settings-page", "pause spotify": "spotify-play-or-pause", "lock the computer": "lock-screen"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            listed = [row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])]
            self.assertEqual(listed[:1], [name] if name else [])
            self.assertFalse({"dark-mode", "hide-dock", "play-or-pause", "check-hardware"} & set(listed))

   def test_a_dock_size_search_offers_the_settings_page_first(self):
      for words in ("dock icon size", "make the dock icons smaller"):
         with self.subTest(words=words):
            listed = [row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]]
            self.assertEqual(listed[:1], ["open-settings-page"])

   def test_microphone_focus_and_wake_searches_do_not_lead_to_a_lookalike(self):
      wanted = {"mute my microphone": "open-settings-page", "turn on focus mode": "open-settings-page", "do not disturb": "open-settings-page", "why does my mac wake at night": "check-sleep", "what woke my mac": "check-sleep", "mute": "mute", "mute zoom": "mute", "keep the screen on at night": "keep-awake", "night mode": "dark-mode", "less distraction please": "focus-on-app"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], [name])

   def test_startup_backup_and_settings_searches_find_their_recipe_first(self):
      wanted = {
         "stop app opening at startup": "startup-item", "something opens every time I log in": "startup-item", "stop spotify from opening at login": "startup-item",
         "is my backup working": "check-backup", "when was my last backup": "check-backup",
         "airpods wont connect": "open-settings-page", "make text bigger": "open-settings-page",
         "stop the music": "play-or-pause", "compare a folder with its backup": "compare-folders",
      }
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words).get("recipes", [])][:1], [name])

   def test_an_exact_word_settles_a_tie_between_two_recipes(self):
      for words, name in {"what programs are running": "list-open-apps", "run a program": "open-app"}.items():
         with self.subTest(words=words):
            self.assertEqual(self.ask("find_recipe", words=words)["recipes"][0]["recipe"], name)

   def test_logging_out_is_not_opening_at_login(self):
      self.assertEqual(self.ask("find_recipe", words="log out")["status"], "not_found")

   def test_a_search_about_undoing_points_to_undo(self):
      for words in ("undo what you did", "what did you change today", "what have you changed on my mac", "put everything back"):
         with self.subTest(words=words):
            found = self.ask("find_recipe", words=words)
            self.assertEqual((found["status"], "undo when=" in found["reason"]), ("not_found", True))

      for words, name in {"can you change the volume": "set-volume", "put safari back on the left side by side": "side-by-side"}.items():
         with self.subTest(words=words):
            self.assertEqual(self.ask("find_recipe", words=words)["recipes"][0]["recipe"], name)

   def test_emptying_the_trash_is_refused_and_empty_folders_are_not(self):
      self.assertIn("never empties", self.ask("find_recipe", words="empty the trash").get("reason", ""))
      self.assertEqual(self.ask("find_recipe", words="trash empty folders")["recipes"][0]["recipe"], "trash-empty-folders")

   def test_words_no_recipe_knows_are_named(self):
      self.assertEqual(self.ask("find_recipe", words="merge PDFs")["unknown_words"], ["merge"])
      self.assertNotIn("unknown_words", self.ask("find_recipe", words="turn off the sound"))

   def test_every_settings_page_offered_has_an_address(self):
      import tasks

      self.assertEqual(catalogue.shipped()["open-settings-page"]["inputs"]["page"]["values"], sorted(tasks.PAGES))

   def test_a_run_that_changed_nothing_offers_no_undo(self):
      recipe = catalogue.shipped()["side-by-side"]
      steps = [{"do": "new_folder"}, {"do": "new_folder"}]
      prepared = [(catalogue.Plan("reversible", []), {})] * 2
      for status, has_undo in (("not_applied", False), ("not_verified", True)):
         with self.subTest(status=status), mock.patch.object(catalogue, "perform_step", return_value={"status": status, "change": "0a0a0a0a"}):
            self.assertEqual("undo_all" in catalogue.perform("x", recipe, steps, prepared, False), has_undo)

   def test_hiding_cut_short_keeps_the_way_back(self):
      import tasks

      plans = [{"app": name, "bundle": name, "before": False, "after": True} for name in ("One", "Two")]
      answers = [{"status": "done", "undo": "undo change=1"}, catalogue.Refusal("busy", "Another one is running.")]
      with mock.patch.object(tasks, "set_hidden", side_effect=answers):
         result = tasks.hide_all(plans, "0a0a0a0a")

      self.assertEqual((result["status"], result["hidden"], result["undo"]), ("not_verified", 1, "undo change=0a0a0a0a"))

   def test_hiding_that_never_happened_offers_no_undo(self):
      import tasks

      plans = [{"app": "One", "bundle": "a", "before": False, "after": True}]
      for answer, has_undo in (({"status": "not_applied"}, False), ({"status": "done", "undo": "undo change=1"}, True)):
         with self.subTest(answer=answer), mock.patch.object(tasks, "set_hidden", return_value=answer):
            self.assertEqual("undo" in tasks.hide_all(plans, "0a0a0a0a"), has_undo)

   def test_an_untested_recipe_says_so_when_found(self):
      found = {row["recipe"]: row["verified"] for row in self.ask("find_recipe", words="send message")["recipes"]}
      self.assertEqual(found["send-message"], "not verified")

   def test_wrong_inputs_are_refused_before_anything_runs(self):
      cases = (("keep-awake", {"minutes": "0"}), ("keep-awake", {"minutes": "5; ls"}), ("move-file", {"source": "a"}), ("file-facts", {"path": "relative"}), ("list-open-apps", {"extra": "x"}), ("calendar-events", {"from": "tomorrow"}), ("tidy-folder", {"folder": "~/x", "by": "colour"}))
      with mock.patch.object(catalogue, "perform") as performed:
         for name, inputs in cases:
            with self.subTest(recipe=name, inputs=inputs):
               self.assertEqual(self.recipe(name, **inputs)["status"], "refused")

      performed.assert_not_called()
      self.assertEqual(self.ask("run_recipe", recipe="no-such-thing")["status"], "not_found")

   def test_an_input_cannot_become_a_second_step_of_a_path(self):
      step = {"do": "choose_menu", "app": "Preview", "path": "File > {name}"}
      filled = catalogue.fill(step, {"name": "Close > Delete"})
      self.assertEqual(drive.parts(filled["path"]), ["File", "Close > Delete"])

   def test_an_input_that_looks_like_a_place_for_another_stays_text(self):
      step = {"do": "type_text", "app": "TextEdit", "control": "textarea", "text": "{one} {two}"}
      self.assertEqual(catalogue.fill(step, {"one": "{two}", "two": "x"})["text"], "{two} x")

   def test_a_settings_recipe_asks_and_can_be_undone(self):
      stored = {"path-bar": "off"}
      with mock.patch("preferences.read", stored.get), mock.patch("preferences.effective", stored.get), mock.patch("preferences.write", lambda name, value: stored.update({name: value}) or True):
         asked = self.recipe("show-path-bar", value="on")
         self.assertEqual((asked["status"], stored["path-bar"]), ("needs_yes", "off"))
         done = self.recipe("show-path-bar", asked["confirm"], value="on")
         self.assertEqual((done["status"], stored["path-bar"]), ("done", "on"))
         self.assertEqual(self.recipe("show-path-bar", value="on")["status"], "already_there")
         self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")

      self.assertEqual(stored["path-bar"], "off")

   def test_a_yes_fits_one_set_of_inputs_and_one_use(self):
      with mock.patch.object(packs, "prepare", return_value="allowed"), mock.patch.object(packs, "script", return_value=[["sent"]]) as sent:
         asked = self.recipe("send-message", chat="any;-;1", text="hello")
         self.assertEqual((asked["status"], asked["risk"]), ("needs_yes", "irreversible"))
         self.assertIn("hello", str(asked["will"]))
         self.assertEqual(self.recipe("send-message", asked["confirm"], chat="any;-;2", text="hello")["status"], "refused")
         sent.assert_not_called()

         again = self.recipe("send-message", chat="any;-;1", text="hello")
         self.assertEqual(self.recipe("send-message", again["confirm"], chat="any;-;1", text="hello")["status"], "done")
         self.assertEqual(self.recipe("send-message", again["confirm"], chat="any;-;1", text="hello")["status"], "refused")
         sent.assert_called_once()


   def test_a_preview_of_something_final_does_not_open_the_app(self):
      with mock.patch.object(packs, "permission", return_value="not_running"), mock.patch.object(packs.apps, "open_app") as opened:
         asked = self.recipe("send-message", chat="Sam", text="Hello")

      self.assertEqual((asked["status"], opened.call_count), ("needs_yes", 0))
      self.assertIn("Messages will open", asked["will"][0])

   def test_a_final_action_asks_even_when_the_recipe_calls_itself_harmless(self):
      listed = catalogue.shipped()
      listed["send-message"]["risk"] = "reversible"
      with mock.patch.object(catalogue, "shipped", return_value=listed), mock.patch.object(packs, "prepare", return_value="allowed"), mock.patch.object(packs, "script") as sent:
         self.assertEqual(self.recipe("send-message", chat="any;-;1", text="hello")["status"], "needs_yes")

      sent.assert_not_called()


class StandIn:
   """An app that keeps its things in a table."""

   def __init__(self, **values):
      self.values, self.items = values, {}

   def __call__(self, pack, verb, *arguments):
      name, _, action = verb.rpartition("-")
      if action == "get":
         return [[self.values[name]]]

      if action == "set":
         self.values[name] = arguments[0]
      elif action == "make":
         self.items["k1"] = arguments[0]
         return [["k1"]]
      elif action == "exists":
         return [["yes", self.items[arguments[0]]]] if arguments[0] in self.items else [["no"]]
      elif action == "delete":
         del self.items[arguments[0]]

      return [["ok"]]


class PackTest(RecipeCase):
   def setUp(self):
      super().setUp()
      self.app = StandIn(volume="40", mute="off")
      for name, value in (("prepare", mock.Mock(return_value="allowed")), ("script", self.app)):
         patched = mock.patch.object(packs, name, value)
         patched.start()
         self.addCleanup(patched.stop)

   def test_a_value_is_set_read_back_and_undone(self):
      done = self.recipe("set-volume", percent="60")
      self.assertEqual((done["status"], self.app.values["volume"]), ("done", "60"))
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(self.app.values["volume"], "40")

   def test_a_value_changed_by_someone_else_is_left_alone(self):
      done = self.recipe("set-volume", percent="60")
      self.app.values["volume"] = "10"
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "conflict")
      self.assertEqual(self.app.values["volume"], "10")

   def test_a_value_that_does_not_stick_is_not_called_done(self):
      with mock.patch.object(packs, "SETTLE_SECONDS", 0), mock.patch.dict(self.app.values), mock.patch.object(packs, "script", lambda pack, verb, *rest: [["off"]] if verb.endswith("-get") else [["ok"]]):
         self.assertEqual(self.recipe("mute", mute="on")["status"], "not_verified")

   def test_undo_removes_only_the_thing_that_was_made(self):
      done = self.recipe("add-reminder", title="Milk")
      self.assertEqual((done["status"], self.app.items), ("done", {"k1": "Milk"}))
      self.app.items["k1"] = "Edited by the person"
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "conflict")
      self.assertEqual(self.app.items, {"k1": "Edited by the person"})
      self.app.items["k1"] = "Milk"
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(self.app.items, {})

   def test_a_note_keeps_its_lines_and_signs(self):
      with mock.patch.object(packs.actions, "perform", return_value={"status": "done"}) as made:
         self.recipe("add-note", title="List", text="a < b\nc & d")

      self.assertEqual(made.call_args[0][1]["arguments"], ["List", "a &lt; b<br>c &amp; d"])

   def test_only_web_addresses_open(self):
      for address in ("file:///etc/passwd", "javascript:alert(1)", "-x", "https:// spaced"):
         with self.subTest(address=address):
            self.assertEqual(self.recipe("open-web-page", address=address)["status"], "refused")

      self.assertEqual(self.app.items, {})

   def test_macos_asking_for_the_first_time_is_said_before(self):
      with mock.patch.object(packs, "prepare", return_value="not_asked"):
         asked = self.recipe("unread-mail")

      self.assertEqual(asked["status"], "needs_yes")
      self.assertIn("Only the person answers", asked["will"][0])


class ScriptTest(RecipeCase):
   """Real osascript with scripts that fail the way apps do."""

   def setUp(self):
      super().setUp()
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.folder = holder.name
      for patched in (mock.patch.dict(os.environ, MAC_GEEK_PACKS=self.folder), mock.patch.object(packs, "prepare", return_value="allowed")):
         patched.start()
         self.addCleanup(patched.stop)

   def app_says(self, text, recipe="unread-mail"):
      for name in ("mail", "safari"):
         with open(os.path.join(self.folder, name + ".applescript"), "w") as target:
            target.write("on run argv\n" + text + "\nend run\n")

      return self.recipe(recipe)

   def test_a_refusal_or_failure_never_looks_like_an_empty_inbox(self):
      for number, status in ((-1743, "denied"), (-600, "not_running"), (-1728, "not_found"), (-50, "failed")):
         for recipe in ("unread-mail", "safari-tabs"):
            with self.subTest(number=number, recipe=recipe):
               result = self.app_says('error "x" number %d' % number, recipe)
               self.assertEqual(result["status"], status)
               self.assertNotIn("items", result)

   def test_an_app_that_hangs_times_out(self):
      with mock.patch.object(packs, "SECONDS", 1):
         self.assertEqual(self.app_says("delay 20")["status"], "timed_out")

   def test_an_empty_inbox_is_ok_and_a_long_one_is_counted(self):
      row = '"s" & character id 31 & "f" & character id 31 & "d" & character id 30'
      self.assertEqual(self.app_says('return "0" & character id 30')["count"], 0)
      result = self.app_says('set found to "40" & character id 30\nrepeat 20 times\nset found to found & ' + row + "\nend repeat\nreturn found")
      self.assertEqual((result["status"], result["count"], len(result["items"]), result["left_out"]), ("ok", 40, 20, 20))

   def test_what_was_typed_reaches_the_script_as_one_argument(self):
      text = 'x" & (do shell script "id") & "'
      with open(os.path.join(self.folder, "mail.applescript"), "w") as target:
         target.write("on run argv\nreturn \"1\" & character id 30 & (item 2 of argv) & character id 30\nend run\n")

      self.assertEqual(self.recipe("find-mail", text=text)["items"], [{"subject": text}])

   def test_the_shipped_scripts_compile(self):
      for name in sorted(os.listdir(packs.FOLDER)):
         with self.subTest(script=name):
            out = os.path.join(self.folder, name + ".scpt")
            done = subprocess.run(["/usr/bin/osacompile", "-o", out, os.path.join(packs.FOLDER, name)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)


class EverydayPackTest(RecipeCase):
   def stood_in(self, **values):
      app = StandIn(**values)
      for name, value in (("prepare", mock.Mock(return_value="allowed")), ("script", app)):
         patched = mock.patch.object(packs, name, value)
         patched.start()
         self.addCleanup(patched.stop)

      return app

   def test_new_app_recipes_are_found_first(self):
      wanted = {
         "what is playing on spotify": "spotify-now-playing", "what song is spotify playing": "spotify-now-playing",
         "pause spotify": "spotify-play-or-pause", "resume spotify": "spotify-play-or-pause",
         "next song on spotify": "spotify-next-song", "skip the spotify track": "spotify-next-song",
         "shuffle my music": "music-shuffle", "turn on shuffle": "music-shuffle",
         "repeat this song": "music-repeat", "loop the music": "music-repeat",
         "find a phone number for Sam": "find-contact", "what is Sam's email address": "find-contact",
      }
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], [name])

   def test_spotify_recipes_wait_to_be_named(self):
      listed = [row["recipe"] for row in self.ask("find_recipe", words="next song")["recipes"]]
      self.assertFalse([name for name in listed if name.startswith("spotify")])

   def test_an_app_that_is_not_installed_is_refused_plainly(self):
      with mock.patch.object(packs, "is_installed", return_value=False), mock.patch.object(packs, "permission", return_value="not_running"), mock.patch.object(packs.apps, "open_app") as opened, mock.patch.object(packs, "script") as sent:
         result = self.recipe("spotify-next-song")

      self.assertEqual((result["status"], result["reason"]), ("not_found", "Spotify is not installed on this Mac."))
      opened.assert_not_called()
      sent.assert_not_called()

   def test_playing_shuffle_and_repeat_are_set_and_undone(self):
      cases = (("spotify-play-or-pause", "playing", "playing", "on", "off"), ("music-shuffle", "shuffle", "shuffle", "off", "on"), ("music-repeat", "repeat", "mode", "off", "all"))
      for name, value, given, before, after in cases:
         with self.subTest(recipe=name):
            app = self.stood_in(**{value: before})
            done = self.recipe(name, **{given: after})
            self.assertEqual((done["status"], app.values[value]), ("done", after))
            self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
            self.assertEqual(app.values[value], before)

   def test_a_contact_search_gives_only_name_phones_and_emails(self):
      rows = [["1"], ["Sam Stone", "555 0100", "sam@example.com", "1 Hidden Street"]]
      with mock.patch.object(packs, "prepare", return_value="allowed"), mock.patch.object(packs, "script", return_value=rows):
         result = self.recipe("find-contact", name="Sam")

      self.assertEqual(result["items"], [{"name": "Sam Stone", "phones": "555 0100", "emails": "sam@example.com"}])


class TaskTest(RecipeCase):
   def locked(self, status, is_asleep=True, is_locked=False):
      ran = []

      def command(*line, **limits):
         ran.append(line)

         if line[0].endswith("sysadminctl"):
            return "", "2026-12-22 04:10:00.000 sysadminctl[123:456] " + status + "\n"

         return ""

      with mock.patch.object(tasks.observe, "run", command), mock.patch.object(security, "run", command), mock.patch.object(tasks, "display_asleep", return_value=is_asleep), mock.patch.object(tasks, "session_locked", return_value=is_locked), mock.patch.object(tasks, "SLEEP_SECONDS", 0), mock.patch.object(tasks, "KEY_RELEASE_SECONDS", 0):
         result = self.recipe("lock-screen")

      self.assertIn(("/usr/bin/pmset", "displaysleepnow"), ran)

      return result

   def test_the_screen_is_called_locked_only_when_the_password_is_asked_at_once(self):
      cases = (("screenLock delay is immediate", "done", "password is needed"), ("screenLock delay is 300 seconds", "partial", "after 300 seconds"), ("screenLock is off", "partial", "does not lock"), ("something new", "partial", "could not be read"))
      for answer, status, words in cases:
         with self.subTest(answer=answer):
            result = self.locked(answer)
            self.assertEqual(result["status"], status)
            self.assertIn(words, result["lock"])

   def test_a_screen_that_stays_on_is_not_called_locked(self):
      result = self.locked("screenLock delay is immediate", is_asleep=False)
      self.assertEqual(result["status"], "not_verified")
      self.assertNotIn("lock", result)

   def test_a_screen_that_wakes_again_is_locked_only_when_macos_says_so(self):
      result = self.locked("something new", is_asleep=False, is_locked=True)
      self.assertEqual((result["status"], result["screen"]), ("done", "on again"))
      self.assertIn("is locked", result["lock"])

   def test_locking_the_screen_is_found_first(self):
      for words in ("lock the computer", "lock my screen"):
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], ["lock-screen"])

   def test_keeping_awake_runs_and_undo_ends_it(self):
      done = self.recipe("keep-awake", minutes="1")
      self.assertEqual(done["status"], "done")
      shown = subprocess.run(["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True).stdout
      process = str(tasks.actions.load(tasks.actions.journal())[0]["what"]["process"])
      self.assertIn("pid " + process + "(caffeinate)", shown)
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertIsNone(tasks.started_at(process))

   def test_undo_never_stops_a_program_that_got_the_same_number(self):
      other = subprocess.Popen(["/bin/sleep", "30"])
      self.addCleanup(other.wait)
      self.addCleanup(other.kill)
      what = {"minutes": 1, "process": other.pid, "started": "Mon Jan  1 00:00:00 2024 /usr/bin/caffeinate"}
      self.assertEqual(tasks.side("awake", what), "before")
      tasks.write("awake", what, "before")
      self.assertIsNone(other.poll())

   def made_app(self, bundle):
      folder = os.path.join(os.path.realpath(os.path.dirname(self.data)), "Applications")
      os.makedirs(os.path.join(folder, "Thing.app", "Contents"), exist_ok=True)
      trash = os.path.join(os.path.dirname(folder), "trash")
      os.makedirs(trash, exist_ok=True)
      with open(os.path.join(folder, "Thing.app", "Contents", "Info.plist"), "wb") as saved:
         tasks.plistlib.dump({"CFBundleIdentifier": bundle}, saved)

      patched = mock.patch.dict(os.environ, MAC_GEEK_APPLICATIONS=folder, MAC_GEEK_TRASH=trash)
      patched.start()
      self.addCleanup(patched.stop)

      return folder, trash

   def test_removing_an_app_asks_moves_it_and_brings_it_back(self):
      folder, trash = self.made_app("test.thing")
      asked = self.recipe("remove-app", app="Thing")
      self.assertEqual((asked["status"], os.listdir(folder)), ("needs_yes", ["Thing.app"]))
      done = self.recipe("remove-app", asked["confirm"], app="Thing")
      self.assertEqual((done["status"], os.listdir(folder), os.listdir(trash)), ("done", [], ["Thing.app"]))
      self.assertEqual(self.ask("undo", change=done["undo"].partition("=")[2])["status"], "undone")
      self.assertEqual(os.listdir(folder), ["Thing.app"])

   def test_an_open_app_or_one_from_apple_is_not_removed(self):
      self.made_app("com.apple.thing")
      self.assertEqual(self.recipe("remove-app", app="Thing")["status"], "off_limits")
      self.assertEqual(self.recipe("remove-app", app="../Thing")["status"], "refused")
      self.assertEqual(self.recipe("remove-app", app="Nothing")["status"], "not_found")
      self.made_app("test.thing")
      with mock.patch.object(tasks.apps, "running", return_value=[mock.Mock(bundle="test.thing")]):
         self.assertEqual(self.recipe("remove-app", app="Thing")["status"], "still_open")

   def test_finder_and_the_app_that_runs_claude_cannot_be_quit(self):
      self.assertEqual(self.recipe("quit-app", app="Finder")["status"], "off_limits")

   def test_a_printer_that_cannot_be_asked_is_not_an_empty_queue(self):
      with mock.patch.object(tasks.observe, "run", side_effect=tasks.observe.Unread("denied", "no")):
         self.assertEqual(self.recipe("show-print-queue")["status"], "denied")

   def test_the_screen_tool_gets_a_name_it_can_write(self):
      def screencapture(*command, **limits):
         if not os.path.basename(command[-1]).startswith("."):
            with open(command[-1], "w") as target:
               target.write("picture")

      folder = os.path.realpath(os.path.dirname(self.data))
      with mock.patch.object(tasks, "may_capture", return_value=True), mock.patch("files.run", screencapture):
         done = self.recipe("take-screenshot", folder=folder)

      self.assertEqual((done["status"], len([name for name in os.listdir(folder) if name.endswith(".png")])), ("done", 1))

   def test_a_planned_layout_is_shown_and_nothing_moves(self):
      folder = os.path.join(os.path.realpath(os.path.dirname(self.data)), "to sort")
      os.makedirs(os.path.join(folder, "Kept"))
      for name in ("a.txt", "b.txt"):
         with open(os.path.join(folder, name), "w") as target:
            target.write(name)

      address = "file://" + folder.replace(" ", "%20") + "/"
      says = iter(["", "Planning. Move things around", "Planning, 3 changes. Nothing on disk changes until you apply."])
      walk = mock.patch.object(tasks.screen, "walk", side_effect=lambda tops: mock.Mock(nodes=[mock.Mock(value=next(says, "")), mock.Mock(value=None)]))
      with walk:
         done, opened = self.map_shown(folder, [[address]], "preview-disk-plan", layout={"Kept": ["a.txt"], "New": ["b.txt"]})

      self.assertEqual((done["status"], done["moves"], done["new_folders"]), ("done", 2, 1))
      plan = json.loads(tasks.percent_decoded(opened.call_args[0][-1].partition("steps=")[2]))
      self.assertEqual(plan["root"], folder)
      self.assertEqual(plan["steps"][0], {"makeFolder": {"_0": folder + "/New"}})
      self.assertIn({"move": {"from": folder + "/b.txt", "to": folder + "/New/b.txt"}}, plan["steps"])
      self.assertEqual(sorted(os.listdir(folder)), ["Kept", "a.txt", "b.txt"])

   def map_shown(self, folder, documents, recipe="show-disk-map", *, layout=None, **command):
      """Runs a recipe that opens the disk map, with the app's windows before the call and after it."""
      readings = iter(documents)
      patches = (
         mock.patch.object(tasks.screen, "require_access"),
         mock.patch.object(tasks.apps, "find"),
         mock.patch.object(tasks.screen, "roots", side_effect=lambda app: next(readings, documents[-1])),
         mock.patch.object(tasks.native, "attribute", side_effect=lambda top, name: top),
         mock.patch.object(tasks, "PAGE_SECONDS", 0.5),
      )
      for patch in patches:
         patch.start()
         self.addCleanup(patch.stop)

      with mock.patch.object(tasks.observe, "run", **command) as opened:
         return self.recipe(recipe, folder=folder, **({"layout": layout} if layout else {})), opened

   def test_the_disk_map_is_done_once_a_new_window_shows_the_folder(self):
      folder = os.path.join(os.path.realpath(os.path.dirname(self.data)), "big & old files")
      os.mkdir(folder)
      address = "file://" + folder.replace(" ", "%20") + "/"
      done, opened = self.map_shown(folder, [[address], [address, address]])
      self.assertEqual((done["status"], opened.call_count), ("done", 1))
      self.assertTrue(opened.call_args[0][-1].endswith("/big%20%26%20old%20files"))

   def test_a_disk_map_address_may_spell_an_accent_as_two_characters(self):
      folder = os.path.join(os.path.realpath(os.path.dirname(self.data)), "caf\u00e9")
      os.mkdir(folder)
      address = "file://" + os.path.dirname(folder) + "/cafe%CC%81/"
      done, _ = self.map_shown(folder, [[], [address]])
      self.assertEqual(done["status"], "done")

   def test_a_disk_map_window_that_was_already_open_proves_nothing(self):
      folder = os.path.realpath(os.path.dirname(self.data))
      done, _ = self.map_shown(folder, [["file://" + folder + "/", "file:///Users/"]])
      self.assertEqual(done["status"], "not_verified")

   def test_without_the_disk_map_app_the_list_of_sizes_is_named(self):
      folder = os.path.realpath(os.path.dirname(self.data))
      done, _ = self.map_shown(folder, [[]], side_effect=tasks.observe.Unread("unavailable"))
      self.assertEqual(done["status"], "not_found")
      self.assertIn("folder-sizes", done["reason"])

   def test_a_screen_picture_without_permission_is_denied(self):
      with mock.patch.object(tasks, "may_capture", return_value=False):
         self.assertEqual(self.recipe("take-screenshot", folder=os.path.realpath(tempfile.gettempdir()))["status"], "denied")


def line(role, name="", subrole="", identifier=""):
   return {"role": role, "subrole": subrole, "name": name, "identifier": identifier}


WINDOW = [line("AXWindow", "Doc", "AXStandardWindow"), line("AXApplication", "App")]
WATCHED = [
   {"kind": "click", "chain": [line("AXButton", "Add"), *WINDOW]},
   {"kind": "click", "chain": [line("AXMenuItem", "New"), line("AXMenu"), line("AXMenuBarItem", "File"), line("AXMenuBar")]},
   {"kind": "typing", "chain": [line("AXTextArea", "Page"), *WINDOW]},
   {"kind": "keys", "keys": "cmd+b"},
   {"kind": "click", "chain": [line("AXGroup"), *WINDOW]},
]
UNDERSTOOD = WATCHED[:-1]


class TeachTest(RecipeCase):
   def watched(self, events=WATCHED):
      app = mock.Mock(process=1)
      app.name = "TextEdit"
      with mock.patch.object(teach.apps, "find", return_value=app), mock.patch.object(teach.apps, "drivable", return_value=app), mock.patch.object(companion, "call", return_value={"status": "ok", "steps": events}):
         return self.ask("teach", do="watch", app="TextEdit", seconds="5")

   def kept(self):
      self.watched(UNDERSTOOD)
      asked = self.ask("teach", do="save", name="my-task", title="My zebra task")
      done = self.ask("teach", do="save", name="my-task", title="My zebra task", confirm=asked["confirm"])

      return asked, done

   def test_what_was_done_becomes_steps_without_the_typed_letters(self):
      result = self.watched()
      self.assertEqual(result["steps"], ["press app=TextEdit control=button:Add", "choose_menu app=TextEdit path=File > New", "type_text app=TextEdit control=textarea:Page text={text_a}", "press app=TextEdit control=key:cmd+b"])
      self.assertEqual((result["inputs"], len(result["unclear"])), (["text_a"], 1))
      self.assertEqual(self.watched([])["status"], "nothing_seen")

   def test_nothing_is_kept_before_the_yes(self):
      self.watched(UNDERSTOOD)
      asked = self.ask("teach", do="save", name="my-task", title="My zebra task")
      self.assertEqual((asked["status"], len(asked["will"])), ("needs_yes", 4))
      self.assertEqual(self.ask("teach", do="show")["recipes"], [])
      changed = self.ask("teach", do="save", name="my-task", title="Another title", confirm=asked["confirm"])
      self.assertEqual((changed["status"], self.ask("teach", do="show")["recipes"]), ("refused", []))

   def test_a_taught_recipe_is_found_run_and_then_verified(self):
      _, done = self.kept()
      self.assertEqual(done["status"], "done")
      found = self.ask("find_recipe", words="zebra")["recipes"][0]
      self.assertEqual((found["recipe"], found["verified"], found["taught"]), ("my-task", "not verified", True))
      with mock.patch.object(drive, "run_step", return_value={"status": "done"}) as ran:
         self.assertEqual(self.recipe("my-task", text_a="hello")["status"], "done")

      self.assertEqual([call[0][0]["do"] for call in ran.call_args_list], ["press", "choose_menu", "type_text", "press"])
      self.assertNotEqual(self.ask("find_recipe", words="zebra")["recipes"][0]["verified"], "not verified")

   def test_a_final_step_still_asks_when_the_recipe_runs(self):
      self.watched([{"kind": "click", "chain": [line("AXButton", "Send"), *WINDOW]}])
      asked = self.ask("teach", do="save", name="my-send", title="Send it")
      self.assertEqual(asked["risk"], "irreversible")
      self.ask("teach", do="save", name="my-send", title="Send it", confirm=asked["confirm"])
      with mock.patch.object(drive, "run_step") as ran:
         self.assertEqual(self.recipe("my-send")["status"], "needs_yes")

      ran.assert_not_called()

   def test_a_taught_recipe_cannot_take_a_shipped_name_or_reach_other_actions(self):
      self.watched()
      self.assertEqual(self.ask("teach", do="save", name="mute", title="x")["status"], "conflict")
      steps = json.dumps([{"do": "change_files", "action": "trash", "source": "~/x"}])
      self.assertEqual(self.ask("teach", do="save", name="my-task", title="x", steps=steps)["status"], "refused")
      with self.assertRaises(Refusal):
         teach.parsed(steps)

   def test_an_edited_file_cannot_give_a_taught_recipe_more_power(self):
      recipe = {**catalogue.shipped()["trash-file"], "title": "zebra"}
      self.assertEqual(catalogue.faults("my-task", recipe), [])
      saved = catalogue.taught()
      with saved.locked():
         saved.save({"my-task": recipe})

      self.assertEqual(self.recipe("my-task", path="/tmp/x")["status"], "not_found")

   def test_deleting_asks_and_forgetting_everything_covers_it(self):
      self.kept()
      asked = self.ask("teach", do="delete", name="my-task")
      self.assertEqual((asked["status"], len(self.ask("teach", do="show")["recipes"])), ("needs_yes", 1))
      self.assertEqual(self.ask("teach", do="delete", name="my-task", confirm=asked["confirm"])["status"], "done")
      self.assertEqual(self.ask("teach", do="show")["recipes"], [])
      self.kept()
      self.assertEqual(self.ask("forget", scope="all")["status"], "ok")
      self.assertEqual(self.ask("teach", do="show")["recipes"], [])


class DoctorTest(RecipeCase):
   def test_an_app_that_never_answers_does_not_hold_up_a_task(self):
      never = threading.Event()
      self.addCleanup(never.set)
      with mock.patch.object(packs, "ask_macos", lambda bundle: never.wait(20) and "allowed"), mock.patch.object(packs, "ANSWER_SECONDS", 0.05), mock.patch.object(packs, "is_installed", return_value=True):
         self.assertEqual(packs.permission("com.apple.mail"), "no_answer")
         with self.assertRaisesRegex(Refusal, "Spotify is not answering") as refused:
            packs.prepare("spotify")

         listed = doctor.automation()

      self.assertEqual(refused.exception.status, "timed_out")
      self.assertEqual((listed["state"], "Mail" in listed["no_answer"], "Quit" in listed["fix"]), ("no_answer", True, True), listed)

   def test_the_permission_has_the_name_this_macos_shows(self):
      for version, name in (("26.4", "Accessibility"), ("27.0", "Device Control and Data Access"), ("27.2.1", "Device Control and Data Access"), ("27.3", "Accessibility"), ("28.0", "Accessibility")):
         with self.subTest(version), mock.patch("platform.mac_ver", return_value=(version, ("", "", ""), "arm64")), mock.patch("native.is_trusted", return_value=False):
            self.assertIn("Privacy & Security, " + name + ".", doctor.accessibility()["fix"])

   def states(self):
      result = self.ask("doctor")

      return result["status"], {row["check"]: row["state"] for row in result["checks"]}

   def test_a_healthy_mac_and_each_thing_that_can_be_wrong(self):
      fine = {"is_trusted": mock.patch.object(doctor.native, "is_trusted", return_value=True), "capture": mock.patch.object(doctor.tasks, "may_capture", return_value=True), "helper": mock.patch.object(doctor, "helper", lambda: doctor.row("helper", "ok")), "apps": mock.patch.object(packs, "permission", return_value="allowed")}
      fine["checks"] = mock.patch.dict(doctor.CHECKS, helper=lambda: doctor.row("helper", "ok"))
      for patched in fine.values():
         patched.start()
         self.addCleanup(patched.stop)

      self.assertEqual(self.states()[0], "ok")
      broken = {
         "accessibility": mock.patch.object(doctor.native, "is_trusted", return_value=False),
         "screen recording": mock.patch.object(doctor.tasks, "may_capture", return_value=False),
         "controlling apps": mock.patch.object(packs, "permission", return_value="denied"),
         "helper": mock.patch.dict(doctor.CHECKS, helper=mock.Mock(side_effect=Refusal("unavailable", "No compiler."))),
         "recipes": mock.patch.object(catalogue, "shipped", return_value={"bad": {"title": "x"}}),
      }
      for name, fault in broken.items():
         with self.subTest(check=name), fault:
            status, states = self.states()
            self.assertEqual(status, "partial")
            self.assertEqual([check for check, state in states.items() if state not in doctor.FINE], [name])

   def test_a_damaged_taught_recipe_is_named_and_not_offered(self):
      saved = catalogue.taught()
      with saved.locked():
         saved.save({"my-task": {"title": "zebra"}})

      row = next(row for row in self.ask("doctor")["checks"] if row["check"] == "recipes")
      self.assertEqual(row["state"], "damaged")
      self.assertIn("my-task", row["fix"])
      self.assertEqual(self.ask("find_recipe", words="zebra")["status"], "not_found")

   def test_it_shows_no_prompt_and_opens_nothing(self):
      with mock.patch.object(packs, "prepare") as prepared, mock.patch.object(packs.apps, "open_app") as opened:
         self.ask("doctor")

      prepared.assert_not_called()
      opened.assert_not_called()


class ReadingTasksTest(helper.DataFolder):
   LISTED = (
      "2 extension(s)\n--- com.apple.system_extension.network_extension (Go to 'System Settings > General > Login Items & Extensions > Network Extensions' to modify these system extension(s))\n"
      "enabled\tactive\tteamID\tbundleID (version)\tname\t[state]\n*\t*\tTEAM123456\tcom.example.filter (1.0/1)\tFilter\t[activated enabled]\n"
      "--- com.apple.system_extension.driver_extension (Go to somewhere else)\nenabled\tactive\tteamID\tbundleID (version)\tname\t[state]\n\t\tTEAM123456\tcom.example.driver (2.0/2)\t\t[terminated waiting to uninstall on reboot]\n"
   )
   SPEED = {"dl_throughput": 905123264, "ul_throughput": 364026464, "dl_bytes_transferred": 329214039, "ul_bytes_transferred": 115277825, "base_rtt": 13.4}

   def run_it(self, recipe, answer, **fields):
      given = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
      with mock.patch.object(tasks.observe, "run", **given) as ran:
         return registry.respond("run_recipe", {"recipe": recipe, **fields})[0], ran

   def test_system_extensions_are_listed_with_their_page_and_state(self):
      found, _ = self.run_it("list-system-extensions", self.LISTED)
      self.assertEqual((found["status"], found["count"]), ("ok", 2))
      self.assertEqual(found["extensions"], [
         {"name": "Filter", "id": "com.example.filter", "page": "Network Extensions", "state": "on"},
         {"name": "com.example.driver", "id": "com.example.driver", "page": "unknown", "state": "goes away with the next restart"},
      ])
      self.assertNotIn("TEAM123456", json.dumps(found))

      short, _ = self.run_it("list-system-extensions", self.LISTED.replace("2 extension(s)", "3 extension(s)", 1))
      self.assertEqual((short["status"], short["count"], len(short["extensions"]), "missing" in short), ("partial", 3, 2, True))
      self.assertEqual((self.run_it("list-system-extensions", "0 extension(s)\n")[0]["count"], self.run_it("list-system-extensions", "something new")[0]["status"]), (0, "unavailable"))

   def test_the_speed_test_asks_first_because_it_moves_much_data(self):
      asked, ran = self.run_it("test-internet-speed", json.dumps(self.SPEED))
      self.assertEqual((asked["status"], ran.called), ("needs_yes", False))
      self.assertIn("several hundred MB", asked["will"][0])

      found, _ = self.run_it("test-internet-speed", json.dumps(self.SPEED), confirm=asked["confirm"])
      self.assertEqual({name: found[name] for name in ("status", "down_mbps", "up_mbps", "answer_ms", "moved_mb")}, {"status": "ok", "down_mbps": 905.1, "up_mbps": 364.0, "answer_ms": 13, "moved_mb": 444})

   def test_a_speed_test_without_numbers_is_not_a_slow_line(self):
      for answer in ("no json", "[]", json.dumps({**self.SPEED, "dl_throughput": 0}), json.dumps({**self.SPEED, "ul_throughput": 0}), json.dumps({**self.SPEED, "base_rtt": None}), tasks.observe.Unread("timed_out")):
         with self.subTest(answer=str(answer)[:30]), mock.patch.object(tasks.observe, "run", **({"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer})):
            with self.assertRaises(Refusal):
               tasks.internet_speed()


if __name__ == "__main__":
   unittest.main()
