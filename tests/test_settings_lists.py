"""Reading a page of System Settings, with made-up pages standing in for the app."""
import unittest
from unittest import mock

import helper
import drive
import registry
import screen
import tasks
from test_clock import node

OLD = ("Login Items", [{"list": "Open at Login", "count": 1, "rows": ["Stats | Application"]}])
NEW = ("Camera", [{"list": "outline", "count": 2, "rows": ["Zoom [on]", "Zed [off]"]}])


class SettingsListTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.pages, self.nodes, self.asked_to_quit = [NEW], [], []
      self.is_open = True
      app = mock.Mock(bundle=tasks.SETTINGS, process=7)
      for owner, name, value in (
         (tasks, "settings_title", self.title),
         (tasks, "ask_to_quit", self.asked_to_quit.append),
         (tasks.observe, "run", mock.Mock()),
         (tasks.apps, "running", lambda: [app] if self.is_open else []),
         (tasks.apps, "find", lambda name: app),
         (tasks.screen, "require_access", mock.Mock()),
         (tasks.screen, "read_lists", lambda app, within, start: (self.pages[0][1], None, 2, False, True)),
         (tasks.screen, "read", lambda app, closed=(): screen.Reading(self.nodes, False, 0)),
         (tasks, "LIST_SECONDS", 4),
      ):
         patched = mock.patch.object(owner, name, value)
         patched.start()
         self.addCleanup(patched.stop)

   def title(self):
      if len(self.pages) > 1:
         self.pages.pop(0)

      return self.pages[0][0]

   def ask(self, page):
      return registry.respond("run_recipe", {"recipe": "list-app-permissions", "inputs": '{"page": "%s"}' % page})[0]

   def test_the_page_that_was_open_before_is_not_taken_for_the_answer(self):
      self.pages = [OLD, OLD, OLD, OLD, NEW]
      found = self.ask("camera")
      self.assertEqual((found["status"], found["window"], found["lists"]), ("ok", "Camera", [{**NEW[1][0], "list": "Camera"}]))

   def test_old_rows_under_a_new_title_are_not_taken_for_the_answer(self):
      stale = ("Camera", OLD[1])
      self.pages = [OLD, OLD, stale, stale, stale, NEW]
      self.assertEqual(self.ask("camera")["lists"][0]["rows"], NEW[1][0]["rows"])

   def test_a_page_that_was_already_open_is_read(self):
      self.assertEqual(self.ask("camera")["status"], "ok")

   def test_switches_without_a_list_take_the_name_before_them(self):
      self.pages = [("Camera", [{"list": "Sidebar", "count": 1, "rows": ["General"]}])]
      self.nodes = [node("text", "Allow the apps below."), node("text", "Zoom"), node("switch", "#Zoom_Toggle", 1), node("text", "Zed"), node("switch", "#Zed_Toggle", 0), node("switch", "", 0)]
      for each in self.nodes:
         each.has_label = each.role == "text"

      self.assertEqual(self.ask("camera")["lists"], [{"list": "Camera", "count": 3, "rows": ["Zoom [on]", "Zed [off]", "no name [off]"]}])

   def test_switches_beside_a_list_are_read_too(self):
      self.nodes = [node("text", "Helper Tool"), node("switch", "", 1)]
      found = self.ask("camera")["lists"]
      self.assertEqual([(row["list"], row["rows"]) for row in found], [("Camera", ["Zoom [on]", "Zed [off]"]), ("Camera", ["Helper Tool [on]"])])

   def test_a_background_item_keeps_its_own_name(self):
      self.nodes = [
         node("heading", "Background Activity"), node("text", "These may run."),
         node("text", "bash"), node("text", "Last ran 3 days ago"), node("checkbox", "Show in Finder", 1), node("switch", "", 1, "background-switch-bash"),
         node("text", "Zoom"), node("text", "Not running"), node("switch", "", 0, "background-switch-Zoom"),
      ]
      found = self.ask("camera")["lists"][1]
      self.assertEqual((found["list"], found["rows"]), ("Background Activity", ["bash | Last ran 3 days ago [on]", "Zoom | Not running [off]"]))

   def test_rows_that_do_not_say_on_or_off_are_partial(self):
      self.pages = [("Accessibility", [{"list": "outline", "count": 1, "rows": ["Zoom | Control your entire Mac"]}])]
      found = self.ask("accessibility")
      self.assertEqual(found["status"], "partial")
      self.assertIn("which rows are on", found["missing"][0])

   def test_system_settings_is_closed_again_only_when_it_was_closed_before(self):
      self.ask("camera")
      self.assertEqual(self.asked_to_quit, [])
      self.is_open = False
      self.ask("camera")
      self.assertEqual(self.asked_to_quit, [{"process": 7}])


class RowTest(unittest.TestCase):
   def test_every_way_a_row_can_be_named(self):
      row = node("row")
      cases = {
         "Buy milk [off]": [row, node("checkbox", "Buy milk", 0)],
         "Folder": [row, node("triangle", "", 0), node("text", "Folder")],
         "Only the cell knows": [row, node("cell", "Only the cell knows")],
         "Zoom": [row, node("cell", "Zoom, allowed"), node("text", "Zoom"), node("button", "Details for Zoom")],
         "": [row, node("group")],
      }
      for line, nodes in cases.items():
         with self.subTest(line=line):
            self.assertEqual(screen.row_line(nodes), line)

   def test_a_window_that_was_not_read_whole_is_never_a_whole_answer(self):
      listed = node("table", "Things", element="table")
      reading = lambda nodes, is_cut: mock.patch.object(screen, "read", return_value=screen.Reading(nodes, is_cut, 0))
      with mock.patch.object(screen, "rows_of", return_value=[]):
         with reading([listed], True):
            self.assertTrue(screen.read_lists(None, (), 1)[3])

         with reading([listed], False):
            self.assertFalse(screen.read_lists(None, (), 1)[3])

      with reading([], True), mock.patch.object(drive.apps, "find"), mock.patch.object(drive.apps, "readable", return_value=mock.Mock()) as app:
         app.return_value.name = "Mail"
         self.assertEqual(registry.respond("see", {"app": "Mail", "part": "list"})[0]["status"], "too_large")


if __name__ == "__main__":
   unittest.main()
