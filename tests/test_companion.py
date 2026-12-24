import os
import stat
import tempfile
from unittest import mock

import fixture_app
import helper
import companion
import registry
from store import Refusal


class CacheFolder(helper.DataFolder):
   def setUp(self):
      super().setUp()
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.cache = os.path.join(os.path.realpath(holder.name), "cache")
      changed = mock.patch.dict(os.environ, MAC_GEEK_CACHE=self.cache)
      changed.start()
      self.addCleanup(changed.stop)

   def stand_in(self, script):
      """A shell script where the finished helper would be."""
      os.makedirs(self.cache, mode=0o700, exist_ok=True)
      path = os.path.join(self.cache, companion.wanted_name())
      with open(path, "w") as target:
         target.write("#!/bin/sh\n" + script)

      os.chmod(path, 0o700)

      return path


class BuildTest(CacheFolder):
   def reason(self, action, *arguments):
      with self.assertRaises(Refusal) as caught:
         action(*arguments)

      return caught.exception.status, str(caught.exception)

   def test_without_a_compiler_it_is_unavailable_with_a_reason(self):
      with mock.patch.dict(os.environ, MAC_GEEK_XCODE_SELECT="/usr/bin/false"):
         status, reason = self.reason(companion.build)

      self.assertEqual(status, "unavailable")
      self.assertIn("command line tools", reason)
      self.assertIn("works without it", reason)

   def test_source_that_does_not_compile_leaves_nothing_behind(self):
      broken = os.path.join(os.path.dirname(self.cache), "broken.swift")
      with open(broken, "w") as target:
         target.write("this is not swift")

      with mock.patch.object(companion, "SOURCE", broken):
         status, _ = self.reason(companion.build)

      self.assertEqual((status, os.listdir(self.cache)), ("unavailable", []))

   def test_a_helper_others_can_write_to_is_not_run(self):
      path = self.stand_in("echo '{}'")
      os.chmod(path, 0o777)

      self.assertIsNone(companion.built_path())
      self.assertTrue(os.stat(path).st_mode & stat.S_IWOTH)

   def test_answers_that_make_no_sense_are_not_results(self):
      cases = {
         "kill -ABRT $$": "unavailable",
         "echo nonsense": "unavailable",
         "exit 0": "unavailable",
         "echo '{\"status\":\"denied\",\"reason\":\"No.\"}'; exit 2": "denied",
      }
      for script, status in cases.items():
         with self.subTest(script):
            self.stand_in(script)
            self.assertEqual(self.reason(companion.call, "check")[0], status)

   def test_a_helper_that_hangs_is_stopped(self):
      self.stand_in("exec sleep 30")

      with self.assertRaises(Refusal) as caught:
         companion.call("check", seconds=0.3)

      self.assertEqual(caught.exception.status, "timed_out")

   def test_the_quick_model_answers_while_the_accurate_one_is_prepared_once(self):
      self.stand_in("exit 0")
      with mock.patch.object(companion.subprocess, "Popen") as started:
         self.assertEqual([companion.reading_level(), companion.reading_level()], ["quick", "quick"])
         self.assertEqual(started.call_count, 1)

      ready = os.path.join(self.cache, companion.wanted_name().replace("helper-", "ready-"))
      with open(ready, "w"):
         self.assertEqual(companion.reading_level(), "accurate")


class EventTest(fixture_app.FixtureCase):
   """These use the real helper, so they need a compiler and the permissions this Mac gives."""

   is_shown = True

   def setUp(self):
      try:
         allowed = companion.permissions()
      except Refusal as error:
         self.skipTest(str(error))

      if not (allowed["screen_capture"] and allowed["send_events"]):
         self.skipTest("Screen capture or sending events is not allowed for the app running the tests")

      super().setUp()

   def test_words_are_read_from_the_window_picture(self):
      result = self.call("see", part="words")
      words = [row["text"] for row in result["words"]]

      self.assertEqual(result["status"], "ok")
      for word in ("Add", "Send", "Freeze"):
         self.assertIn(word, words)

      self.assertNotIn("hunter2", words)

   def test_a_picture_that_fails_is_unavailable_and_never_an_empty_window(self):
      crashed = os.path.join(os.path.dirname(self.data), "crashed")
      with open(crashed, "w") as target:
         target.write("#!/bin/sh\nkill -ABRT $$\n")

      os.chmod(crashed, 0o700)
      with mock.patch.object(companion, "build", return_value=crashed), mock.patch.object(companion, "reading_level", return_value="quick"):
         result = self.call("see", part="words")

      self.assertEqual(result["status"], "unavailable")
      self.assertTrue(result["reason"])
      self.assertNotIn("words", result)

   def test_a_window_that_is_not_there_has_no_words(self):
      with self.assertRaises(Refusal) as caught:
         companion.call("words", self.app.process.pid, 9000, 9000, 40, 40, "quick")

      self.assertEqual(caught.exception.status, "not_found")

   def test_a_key_reaches_the_app_and_a_final_one_asks(self):
      self.assertEqual(self.call("press", control="key:cmd+n", until="appears window:Extra")["status"], "done")
      self.assertEqual(self.call("press", control="key:return")["status"], "needs_yes")
      self.assertEqual(self.call("press", control="key:cmd+nonsense")["status"], "refused")

   def test_words_that_appear_twice_are_not_clicked(self):
      self.assertEqual(self.call("press", control="words:Twin")["status"], "ambiguous")
      self.assertEqual(self.call("press", control="words:Send")["status"], "needs_yes")
      self.assertEqual(self.notes(), [])

   def test_without_the_helper_the_rest_still_works(self):
      with mock.patch.object(companion, "build", side_effect=Refusal("unavailable", "No compiler.")):
         self.assertEqual(self.call("see", part="words")["status"], "unavailable")
         self.assertEqual(self.call("press", control="key:cmd+n")["status"], "unavailable")
         self.assertEqual(self.call("press", control="button:Add")["status"], "done")
