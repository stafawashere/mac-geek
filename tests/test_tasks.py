"""Quitting, hiding, placing and teaching on the fixture app, with the real helper and real clicks."""
import json
import os
import subprocess
import time
import unittest
from unittest import mock

import fixture_app
import apps
import companion
import native
import screen
import windows
from store import Refusal


class LiveCase(fixture_app.FixtureCase):
   def recipe(self, recipe_name, confirm=None, **inputs):
      return self.call("run_recipe", recipe=recipe_name, inputs=json.dumps(inputs), **({"confirm": confirm} if confirm else {}))


class AppTest(LiveCase):
   def test_hiding_shows_in_macos_and_undo_brings_it_back(self):
      done = self.recipe("hide-app", app=fixture_app.NAME)
      self.assertEqual((done["status"], apps.find(fixture_app.NAME).is_hidden), ("done", True))
      self.assertEqual(self.recipe("hide-app", app=fixture_app.NAME)["status"], "already_there")
      self.assertEqual(self.call("undo", change=done["undo"].partition("=")[2])["status"], "undone")
      self.assertFalse(apps.find(fixture_app.NAME).is_hidden)

   def test_an_app_quits_and_the_result_is_proven(self):
      done = self.recipe("quit-app", app=fixture_app.NAME)
      self.assertEqual(done["status"], "done")
      self.assertEqual(self.app.process.wait(5), 0)
      self.assertEqual(self.recipe("quit-app", app=fixture_app.NAME)["status"], "not_running")

   def test_an_app_that_asks_about_a_sheet_is_not_called_closed(self):
      self.assertEqual(self.call("press", control="button:Ask Me", until="appears sheet")["status"], "done")
      with mock.patch("tasks.QUIT_SECONDS", 1), mock.patch("tasks.ask_to_quit"):
         self.assertEqual(self.recipe("quit-app", app=fixture_app.NAME)["status"], "not_verified")

      self.assertIsNone(self.app.process.poll())

   def test_two_apps_go_side_by_side_and_back(self):
      first = fixture_app.NAME
      with mock.patch.object(fixture_app, "NAME", first + "B"):
         other = fixture_app.Running()

      self.addCleanup(other.stop)
      places = lambda: [windows.frame(screen.roots(apps.find(name))[0]) for name in (first, first + "B")]
      before = places()
      done = self.recipe("side-by-side", left=first, right=first + "B")
      self.assertEqual(done["status"], "done", done)
      left, right = places()
      self.assertLess(left[0], right[0])
      self.assertEqual(self.call("undo", change=done["undo_all"].partition("=")[2])["status"], "undone")
      self.assertEqual(places(), before)


class WatchTest(LiveCase):
   is_shown = True

   def setUp(self):
      try:
         allowed = companion.permissions()
      except Refusal as error:
         self.skipTest(str(error))

      if not allowed["send_events"]:
         self.skipTest("Sending events is not allowed for the app running the tests")

      super().setUp()

   def middle(self, name):
      node = next(node for node in screen.read(apps.find(fixture_app.NAME)).nodes if node.name == name)
      x, y, width, height = windows.frame(node.element)

      return node, (x + width / 2, y + height / 2)

   def test_a_real_click_becomes_a_recipe_that_does_the_same(self):
      node, place = self.middle("Add")
      window = next(above for above in node.ancestors() if above.role == "window")
      companion.bring_forward(apps.find(fixture_app.NAME), window, *place)
      watching = subprocess.Popen([companion.build(), "watch", str(self.app.process.pid), "4"], stdout=subprocess.PIPE, text=True)
      self.assertIn("watching", watching.stdout.readline())
      companion.call("click", *place)
      answer = json.loads(watching.communicate(timeout=20)[0].splitlines()[-1])
      self.assertEqual(self.notes(), ["add"])

      with mock.patch.object(companion, "call", return_value=answer):
         watched = self.call("teach", do="watch", seconds="5")

      self.assertEqual(watched["steps"], ["press app=" + fixture_app.NAME + " control=button:Add"])
      asked = self.call("teach", do="save", app=fixture_app.NAME, name="press-add", title="Press Add")
      self.assertEqual(self.call("teach", do="save", app=fixture_app.NAME, name="press-add", title="Press Add", confirm=asked["confirm"])["status"], "done")
      self.assertEqual(self.recipe("press-add")["status"], "done")
      self.assertEqual(self.notes(), ["add", "add"])


if __name__ == "__main__":
   unittest.main()
