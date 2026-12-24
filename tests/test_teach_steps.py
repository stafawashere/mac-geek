"""From what was done to the steps that are kept. The helper is rehearsed on made-up windows, and nothing is posted."""
import json
import unittest
from unittest import mock

import helper
import apps
import companion
import native
import risk
import screen
import teach
from store import Refusal

APP = "Notes"
ESCAPE, RETURN, TAB, DELETE, DOWN, LEFT, LETTER_A, FIVE = 53, 36, 48, 51, 125, 123, 0, 23


def box(role, *children, **attributes):
   return {"AXRole": "AX" + role, "AXChildren": list(children), **{"AX" + name: value for name, value in attributes.items()}}


def text(value, **attributes):
   return box("StaticText", Value=value, **attributes)


def field(value, **attributes):
   return box("TextField", Value=value, NumberOfCharacters=len(value), **attributes)


def item(title):
   return {**box("MenuItem", Title=title), "actions": ["AXPress"]}


WINDOW = box(
   "Window",
   box("PopUpButton", box("Menu", item("PDF"), box("MenuItem", Title="Dimmed")), Description="Format"),
   box("Table", box("Row", box("Cell", text("report.txt"))), box("Row", box("Cell", text("Alice")), box("Button"))),
   field("secret letter", Description="Name"),
   box("Menu", item("Move to Trash")),
   box("TextField", Subrole="AXSecureTextField", Value="hunter2", NumberOfCharacters=7, PlaceholderValue="Password"),
   box("Table", box("Row", box("Cell", field("taxes.pdf")))),
   box("Slider", Description="Volume"),
   box("Button", Title="Add"),
   Title="Untitled",
)
POPUP, PDF, DIMMED = [0], [0, 0, 0], [0, 0, 1]
REPORT, UNNAMED_BUTTON = [1, 0, 0, 0], [1, 1, 1]
NAME, TRASH, SECRET, FILE, SLIDER, ADD = [2], [3, 0], [4], [5, 0, 0, 0], [6], [7]


def click(at, **more):
   return {"type": "down", "at": at, **more}


def key(code, *flags, focus=NAME, **more):
   return {"type": "key", "code": code, "flags": list(flags), "focus": focus, **more}


def rehearse(tree, *events):
   return companion.call("rehearse", json.dumps({"tree": tree, "events": list(events)}))["steps"]


def taught(*events):
   return teach.steps_from(rehearse(WINDOW, *events), APP)


def controls(steps):
   return [step.get("control") or step.get("path") for step in steps]


class Fake(native.Held):
   def __init__(self, fields):
      self.fields = fields
      self.children = [Fake(child) for child in fields.get("AXChildren", [])]

   def __del__(self):
      pass

   def __eq__(self, other):
      return self is other

   def __hash__(self):
      return id(self)

   def attribute(self, name):
      if name == "AXChildren":
         return self.children

      found = self.fields.get(name)

      return Fake(found) if name == "AXTitleUIElement" and found else found


def as_see_names(tree, at):
   """The selector core/screen.py makes for the control at this place."""
   root = Fake(tree)
   wanted = root
   for index in at:
      wanted = wanted.children[index]

   one = lambda element, name: element.attribute(name)
   many = lambda element, names: [element.attribute(name) for name in names]
   with mock.patch.object(screen.native, "attribute", one), mock.patch.object(screen.native, "attributes", many):
      reading = screen.walk([root])

   return next(node for node in reading.nodes if node.element is wanted).selector()


NAMES = {
   "a text is named by what it says": (box("Window", text("Documents")), "text:Documents"),
   "a button by its title": (box("Window", box("Button", Title="Save", Description="Keeps it")), "button:Save"),
   "a button by its description": (box("Window", box("Button", Title="  ", Description="Share")), "button:Share"),
   "a field by the text that titles it": (box("Window", field("typed", TitleUIElement=text("Folder name:"))), "textfield:Folder name"),
   "a field by its placeholder": (box("Window", field("typed", PlaceholderValue="Title")), "textfield:Title"),
   "a search field": (box("Window", field("typed", Subrole="AXSearchField", PlaceholderValue="Search", Identifier="_NS:5")), "searchfield:Search"),
   "a secure field": (box("Window", box("TextField", Subrole="AXSecureTextField", Value="hunter2", PlaceholderValue="Password")), "textfield:Password"),
   "an identifier macOS made up": (box("Window", box("Button", Identifier="_NS:8")), "button"),
   "an identifier the app chose": (box("Window", box("Button", Identifier="save-all")), "button:#save-all"),
   "a window button": (box("Window", box("Button", Subrole="AXCloseButton")), "button:close"),
   "a long name": (box("Window", box("Button", Title="word " * 30)), "button:" + ("word " * 30)[:57] + "..."),
   "a row by its first text": (box("Window", box("Row", box("Cell", text("Inbox"), text("12")))), "row:Inbox"),
   "a row with a name of its own": (box("Window", box("Row", text("Inbox"), Description="Mail")), "row:Mail"),
   "a row past an empty field": (box("Window", box("Row", field(""), text("Drafts"))), "row:Drafts"),
   "a row past an inner row": (box("Window", box("Row", box("Row", text("Inner")), text("Outer"))), "row:Outer"),
   "a row by a field that only has a hint": (box("Window", box("Row", field("", PlaceholderValue="New item"))), "row:New item"),
}


class HelperCase(helper.DataFolder):
   @classmethod
   def setUpClass(cls):
      try:
         companion.build()
      except Refusal as error:
         raise unittest.SkipTest(str(error))


class NamingTest(HelperCase):
   def first_row(self, tree, at):
      return rehearse(tree, click(at))[0]["chain"][0]

   def test_the_helper_and_see_give_a_control_the_same_name(self):
      for title, (tree, expected) in NAMES.items():
         with self.subTest(title):
            role, control = teach.selector_of(self.first_row(tree, [0]))
            self.assertEqual((as_see_names(tree, [0]), control or role), (expected, expected))

   def test_what_a_field_holds_never_names_anything(self):
      held = box("Window", box("Row", box("Cell", field("taxes.pdf")), text("4 KB")))
      titled = box("Window", field("x", TitleUIElement=field("my diary")))
      for title, tree in (("a row", held), ("a field titled by a field", titled)):
         with self.subTest(title):
            found = self.first_row(tree, [0])
            self.assertEqual((found["name"], found.get("unread")), ("", "yes"))

      self.assertEqual(as_see_names(held, [0]), "row:taxes.pdf")

   def test_no_text_of_a_field_leaves_the_helper(self):
      events = json.dumps(rehearse(WINDOW, click(NAME), click(SECRET), click(FILE), key(LETTER_A)))

      for held in ("secret letter", "hunter2", "taxes"):
         self.assertNotIn(held, events)


class ClickTest(HelperCase):
   def test_a_pop_up_choice_presses_the_item_and_not_the_pop_up_again(self):
      steps, _, unclear = taught(click(POPUP), click(PDF))

      self.assertEqual((controls(steps), unclear), (["popup:Format", "menuitem:PDF"], []))

   def test_a_menu_item_without_a_press_action_is_not_kept(self):
      steps, _, unclear = taught(click(POPUP), click(DIMMED))

      self.assertEqual((controls(steps), unclear), (["popup:Format"], [teach.UNPRESSABLE]))

   def test_a_right_click_and_its_menu_leave_no_press(self):
      for first in ({"type": "right", "at": REPORT}, click(REPORT, flags=["ctrl"])):
         with self.subTest(first["type"]):
            steps, _, unclear = taught(first, click(TRASH))
            self.assertEqual((steps, unclear), ([], [teach.RIGHT_CLICK, teach.NOT_OPENED]))

   def test_a_double_click_leaves_no_press(self):
      steps, _, unclear = taught(click(REPORT), click(REPORT, clicks=2), click(REPORT, clicks=3))

      self.assertEqual((steps, unclear), ([], [teach.DOUBLE_CLICK]))

   def test_a_drag_leaves_no_press_and_a_shaky_click_stays(self):
      steps, _, unclear = taught(click(REPORT), {"type": "drag", "x": 40})
      self.assertEqual((steps, unclear), ([], [teach.DRAG]))

      steps, _, unclear = taught(click(REPORT), {"type": "drag", "x": 3})
      self.assertEqual((controls(steps), unclear), (["row:report.txt"], []))

   def test_a_click_in_another_process_is_a_line(self):
      steps, _, unclear = taught(click(ADD), click(ADD, owner=77))

      self.assertEqual((controls(steps), unclear), (["button:Add"], [teach.ELSEWHERE]))

   def test_an_unnamed_control_is_not_swapped_for_the_row_around_it(self):
      steps, _, unclear = taught(click(UNNAMED_BUTTON))

      self.assertEqual((steps, unclear), ([], [teach.UNNAMED]))

   def test_a_row_named_by_a_field_is_a_line(self):
      steps, _, unclear = taught(click(FILE))

      self.assertEqual((steps, unclear), ([], [teach.HIDDEN]))

   def test_a_slider_is_a_line(self):
      steps, _, unclear = taught(click(SLIDER))

      self.assertEqual((steps, unclear), ([], [teach.SLIDER]))

   def test_a_field_click_in_a_named_row_presses_the_row_unless_typing_follows(self):
      tree = box("Window", box("Row", text("Due"), field("today", Description="When")))

      steps, _, _ = teach.steps_from(rehearse(tree, click([0, 1])), APP)
      self.assertEqual(controls(steps), ["row:Due"])

      steps, _, _ = teach.steps_from(rehearse(tree, click([0, 1]), key(LETTER_A, focus=[0, 1])), APP)
      self.assertEqual([step["do"] for step in steps], ["type_text"])

   def test_a_field_clicked_only_for_a_key_press_is_a_line(self):
      steps, _, unclear = taught(click(NAME), key(9, "cmd"))

      self.assertEqual((controls(steps), unclear), (["key:cmd+v"], [teach.NO_CURSOR]))


class KeyTest(HelperCase):
   def test_cmd_delete_keeps_its_name_and_is_final(self):
      steps, _, _ = taught(key(DELETE, "cmd"))

      self.assertEqual(controls(steps), ["key:cmd+delete"])
      self.assertEqual(risk.of_keys("com.apple.finder", "cmd+delete"), risk.IRREVERSIBLE)
      self.assertEqual(teach.build("Trash", "trash", json.dumps(steps))["risk"], risk.IRREVERSIBLE)

   def test_held_keys_are_named_from_the_key_and_not_the_symbol(self):
      steps, _, _ = taught(key(33, "cmd", "shift"), key(LEFT, "cmd"), key(96, "cmd"), key(ESCAPE, "cmd", "alt"))

      self.assertEqual(controls(steps), ["key:cmd+shift+[", "key:cmd+left", "key:cmd+f5", "key:alt+cmd+esc"])
      self.assertEqual(risk.of_keys("com.apple.finder", "cmd+alt+escape"), risk.IRREVERSIBLE)

   def test_keys_that_act_are_kept_after_typing_and_letters_are_not(self):
      steps, inputs, unclear = taught(key(LETTER_A), key(FIVE, "shift"), key(RETURN), key(LETTER_A), key(TAB), key(ESCAPE), key(DOWN))

      self.assertEqual(controls(steps), ["textfield:Name", "key:return", "textfield:Name", "key:tab", "key:esc", "key:down"])
      self.assertEqual((sorted(inputs), unclear), (["text_a", "text_b"], []))

   def test_nothing_done_in_a_password_field_is_kept(self):
      for title, event in (("secure input", key(RETURN, secret=True)), ("secure field", key(RETURN, focus=SECRET))):
         with self.subTest(title):
            steps, _, unclear = taught(event, key(LETTER_A, focus=SECRET))
            self.assertEqual((steps, unclear), ([], [teach.NOT_KEPT["password"]]))

   def test_a_menu_worked_by_keyboard_is_a_line(self):
      bar = box("MenuBar", box("MenuBarItem", Title="File"))

      steps, _, unclear = teach.steps_from(rehearse(bar, click([0]), key(RETURN, focus=[0])), APP)

      self.assertEqual((controls(steps), unclear), (["key:return"], [teach.MENU_KEYS]))


class SaveTest(HelperCase):
   def watch(self, *events):
      found = mock.Mock(process=1)
      found.name = APP
      answer = {"status": "ok", "steps": rehearse(WINDOW, *events)}
      with mock.patch.object(apps, "find", return_value=found), mock.patch.object(apps, "drivable", return_value=found):
         with mock.patch.object(apps, "ancestors", return_value=[77]), mock.patch.object(companion, "call", return_value=answer):
            return teach.watch(APP, 5)

   def refused(self):
      with self.assertRaises(Refusal) as caught:
         teach.save("press-add", "Press Add", None, None, None)

      return caught.exception.status, str(caught.exception)

   def test_a_watch_with_something_left_out_is_not_saved_as_it_is(self):
      self.watch(click(ADD), {"type": "right", "at": REPORT})
      status, reason = self.refused()

      self.assertEqual(status, "refused")
      self.assertIn(teach.RIGHT_CLICK, reason)

   def test_the_click_back_to_claude_does_not_stop_the_save_and_names_are_owned_up_to(self):
      watched = self.watch(click(ADD), click(ADD, owner=77))
      asked = teach.save("press-add", "Press Add", None, None, None)

      self.assertEqual((watched["unclear"], asked["status"]), ([teach.CAME_BACK], "needs_yes"))
      self.assertIn(teach.SCREEN_NAMES, watched["note"])
      self.assertEqual(asked["note"], teach.SCREEN_NAMES)

   def test_a_watch_with_nothing_to_keep_drops_the_one_before(self):
      self.watch(click(ADD))
      self.assertEqual(self.watch(click(SLIDER))["status"], "nothing_seen")
      self.assertEqual(self.refused()[0], "not_found")


if __name__ == "__main__":
   unittest.main()
