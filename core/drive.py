"""See, find, press, type, choose and wait. Every action reads the app again and reports what changed."""
import ctypes
import json
import os
import time

import actions
import apps
import consent
import native
import risk
import screen
import toggles
import typed
import windows
from store import Refusal

EFFECT_SECONDS = 2
PAUSE = 0.04
STEP_LIMIT = 40
EACH_LIMIT = 40
EACH = "{each}"
SEVERAL = "For the same change in several places, batch with each=[...] asks once for the whole list."
KEY_TRIES = 3
STEP_CHANGES = 3
BATCH_SECONDS = 90
KEPT_ARROW = "\ue000"
STATES = ("appears", "gone", "enabled", "disabled", "on", "off", "has")
HARMLESS = ("cancel", "close", "back", "not now", "later")
CHOOSING = ("row", "cell", "radio", "tab", "triangle", "popup", "column", "window", "text", *screen.TEXT_FIELDS)
NAMING = ("text", "cell")
EVERY_ROW = "see with part=list reads every row to the end, also those out of sight"
STEPS = ("open_app", "choose_menu", "press", "type_text", "wait_for", "see", "find_element", "arrange_window")


class NeedsYes(Exception):
   """Raised before anything is touched, with a plain description of the final step."""

   def __init__(self, what):
      super().__init__(what)
      self.what = what


def parts(value):
   """window:Notes > sheet becomes its parts. A name put in by a recipe can hold the arrow itself."""
   if not value:
      return []

   listed = value if isinstance(value, list) else value.split(">")

   return [part if isinstance(part, native.Held) else part.replace(KEPT_ARROW, ">").strip() for part in listed]


def see(app, within=None, depth="8", limit="80", part="windows", start="1"):
   found = apps.readable(apps.find(app))
   if part == "list":
      return see_list(found, parts(within), int(start))

   if start != "1":
      raise Refusal("refused", "start goes with part=list.")

   if part == "menus":
      return see_menus(found, parts(within))

   if part == "words":
      import companion

      return companion.see_words(found, parts(within))

   inside = parts(within)
   reading = screen.read(found, inside)
   if inside:
      kept = [node for node in reading.nodes if screen.is_within(node, inside)]
      if not kept:
         raise Refusal("not_found", found.name + " shows nothing inside " + " > ".join(map(screen.describe, inside)) + ".")

      reading = reading._replace(nodes=kept)

   shown, left_out = screen.lines(reading, int(depth), int(limit))
   result = {"status": "partial" if reading.is_cut else "ok", "app": found.name, "controls": shown}
   if left_out:
      result["left_out"] = left_out

   has_more_rows = bool(left_out or reading.hidden_rows) and any(node.role in screen.LIST_ROLES for node in reading.nodes)
   if has_more_rows:
      result["next"] = EVERY_ROW

   if reading.hidden_rows:
      result["rows_out_of_sight"] = reading.hidden_rows

   if reading.is_cut:
      result["missing"] = ["controls after the reading limit"]

   if not shown:
      result["note"] = "The app has no open window on this desktop."

   return result


def see_list(app, inside, start):
   """Every row of the lists in an app, also those scrolled out of sight. Nothing is scrolled or brought to the front."""
   lists, following, total, is_cut, has_lists = screen.read_lists(app, inside, start)
   if not has_lists and is_cut:
      raise Refusal("too_large", app.name + " has more controls than could be read, so its lists are not certain. Add within to name its window.")

   if not has_lists:
      raise Refusal("not_found", app.name + " shows no list there. Use see without part.")

   result = {"status": "partial" if is_cut else "ok", "app": app.name, "lists": lists, "rows_in_all": total}
   if following:
      result["next"] = "The lists go on. Repeat with start=" + str(following)

   if is_cut:
      result["missing"] = ["part of the window or of a row that did not answer in time"]

   return result


def see_menus(app, path):
   screen.require_access()
   if path:
      element, _, _ = screen.menu_item(app, path)
   else:
      element = native.attribute(native.application(app.process), "AXMenuBar")

   if element is None:
      raise Refusal("unavailable", app.name + " has no menu bar that can be read.")

   try:
      rows = screen.menu_children(element)
   except native.Failure as error:
      raise screen.silent(app, error) from None

   listed = [title + (" [on]" if is_ticked else "") + ("" if is_enabled else " [disabled]") for _, title, is_enabled, is_ticked in rows]

   return {"status": "ok", "app": app.name, "menu": " > ".join(path) or "menu bar", "items": listed}


def find_element(app, text, role="any", within=None):
   """Controls whose name or value holds this text."""
   found = apps.readable(apps.find(app))
   inside = parts(within)
   reading = screen.read(found, inside, all_rows=True)
   wanted = screen.normal(text)
   matches = []
   for node in reading.nodes:
      is_role = role in ("any", node.role)
      is_text = wanted in node.name.casefold() or wanted in screen.tidy(node.value or "", 2000).casefold()
      is_box = node.role in screen.PLAIN and not node.has_label
      if is_role and is_text and not is_box and screen.is_within(node, inside):
         matches.append(node)

   rows = [{"control": node.selector(), "line": node.line(), "path": node.path()} for node in matches[:10]]
   result = {"status": "partial" if reading.is_cut else "ok" if rows else "not_found", "app": found.name, "matches": rows}
   if len(matches) > len(rows):
      result["left_out"] = len(matches) - len(rows)

   if reading.is_cut:
      result["missing"] = ["controls after the reading limit"]

   return result


def clipboard_count():
   ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
   board = native.send(native.owner("NSPasteboard"), "generalPasteboard")

   return native.send(board, "changeCount", result=ctypes.c_long)


def is_running(app):
   try:
      os.kill(app.process, 0)
   except ProcessLookupError:
      return False
   except PermissionError:
      return True

   return True


def is_met(reading, state, control, within, text=None):
   """True, False, or None when the reading cannot tell."""
   found = screen.candidates(reading, control, within)
   if state in ("appears", "gone"):
      if found:
         return state == "appears"

      is_whole = not (reading.is_cut or reading.hidden_rows)

      return state == "gone" if is_whole else None

   if len(found) != 1:
      return None

   node = found[0]
   if state in ("enabled", "disabled"):
      return node.is_enabled == (state == "enabled")

   if state in ("on", "off"):
      return None if node.value is None else (node.value in (1, True)) == (state == "on")

   value = None if node.is_secure else screen.field_text(node.element) if node.role in screen.TEXT_FIELDS else node.value

   return None if value is None else text in str(value)


def condition(until):
   """'gone sheet' or 'appears button:Save'."""
   state, _, control = until.partition(" ")
   is_valid = state in STATES and state != "has" and control.strip() != ""
   if not is_valid:
      raise Refusal("refused", "until must be a state and a control, such as: appears window:Untitled")

   return state, control.strip()


def quit_result(app):
   return {"status": "done", "changes": {"app": app.name + " quit"}}


class Watch:
   """What an app showed before an action, kept to compare with what it shows after."""

   def __init__(self, app, node=None, tick=None):
      self.tick = tick
      self.was_ticked = tick() if tick else None
      tops = [node, *node.ancestors()] if node else []
      self.app = app
      self.focus = tops[-1].element if tops else front_window(app)
      self.known = screen.roots(app)
      self.before = screen.around(app, self.focus, self.known)
      self.clipboard = clipboard_count()
      self.selection = selection(app)

   def changes(self, reading):
      found = screen.difference(self.before, reading)
      if clipboard_count() != self.clipboard:
         found["clipboard"] = "changed"

      selected = selection(self.app)
      if selected is not None and selected != self.selection:
         found["selected_characters"] = selected[1]

      is_ticked = self.tick() if self.tick else None
      if is_ticked is not None and is_ticked != self.was_ticked:
         found["menu_item"] = "now on" if is_ticked else "now off"

      return found


def come_forward(app):
   """An app in the background ignores most keys and greys out menu items. Returns whether it is in front."""
   element = native.application(app.process)
   if native.attribute(element, "AXFrontmost") is True:
      return True

   native.set_attribute(element, "AXFrontmost", True)
   give_up = time.monotonic() + EFFECT_SECONDS
   while time.monotonic() < give_up:
      if native.attribute(element, "AXFrontmost") is True and front_window(app) is not None:
         return True

      time.sleep(PAUSE)

   return False


def send_keys(app, value):
   """Send keys only while the app is in front. Another try is safe, because a refused one sent nothing."""
   import companion

   for _ in range(KEY_TRIES):
      come_forward(app)
      watch = Watch(app)
      try:
         companion.keys(app, value)
         return watch
      except Refusal as error:
         if error.status != "not_in_front":
            raise

   raise Refusal("not_in_front", app.name + " did not stay in front, so no keys were sent.")


def selection(app):
   """Which part of the field in use is selected, or None."""
   try:
      focused = native.attribute(native.application(app.process), "AXFocusedUIElement")
      found = native.attribute(focused, "AXSelectedTextRange") if isinstance(focused, native.Held) else None
   except native.Failure:
      return None

   return found if isinstance(found, tuple) else None


def front_window(app):
   element = native.application(app.process)
   for name in ("AXFocusedWindow", "AXMainWindow"):
      window = native.attribute(element, name)
      if isinstance(window, native.Held):
         return window

   return None


def after_effect(watch, until, names, seconds=EFFECT_SECONDS):
   """Read the app until the wanted condition holds, or until the changes stop growing."""
   app = watch.app
   wanted = condition(until) if until else None
   give_up = time.monotonic() + seconds
   last = None
   changes = {}

   while True:
      if not is_running(app):
         return quit_result(app)

      try:
         reading = screen.around(app, watch.focus, watch.known)
      except Refusal as error:
         if error.status not in ("timed_out", "not_running", "gone"):
            raise

         reading = None

      if reading is not None:
         changes = watch.changes(reading)
         if wanted:
            control = resolve(wanted[1], names)
            if is_met(reading, wanted[0], control, []):
               return {"status": "done", "until": until, "changes": changes}
         elif changes and changes == last:
            return {"status": "done", "changes": changes}

         last = changes

      if time.monotonic() > give_up:
         break

      time.sleep(PAUSE)

   if wanted:
      return {"status": "not_verified", "reason": "This did not happen in time: " + until, "changes": changes}

   if changes:
      return {"status": "done", "changes": changes, "note": "The app was still changing."}

   return {"status": "no_effect_seen", "reason": "Nothing in the app looked different afterwards."}


def resolve(value, names):
   """A batch can name a window it opened, such as $doc."""
   if isinstance(value, str) and value.startswith("$"):
      if value[1:] not in (names or {}):
         raise Refusal("refused", "No earlier step was saved as " + value + ".")

      return names[value[1:]]

   return value


def has_dialog(node):
   """Whether the control sits in a sheet or dialog, where any answer can be final."""
   for above in node.ancestors():
      if above.role == "sheet":
         return True

      if above.role == "window":
         return native.attribute(above.element, "AXSubrole") in ("AXDialog", "AXSystemDialog")

   return False


def only_chooses(role, name):
   is_disguised_button = role in NAMING and risk.names_an_action(name)

   return role in CHOOSING and not is_disguised_button


def press_risk(app, node):
   is_settings = app.bundle in risk.SETTINGS or app.bundle in risk.SHOPS
   if only_chooses(node.role, node.name) and not is_settings:
      return risk.REVERSIBLE

   if node.name.casefold() in HARMLESS:
      return risk.REVERSIBLE

   return risk.IRREVERSIBLE if has_dialog(node) else risk.of_label(app.bundle, node.selector(), risk.speaks_english())


def refuse_privacy_pane(app):
   if app.bundle not in risk.SETTINGS:
      return

   titles = [screen.read_node(top, None, 0)[0].name.casefold() for top in screen.roots(app)]
   if any("privacy" in title for title in titles):
      raise Refusal("off_limits", "Privacy permissions are only changed by the person. Open the page and let them do it.")


def refuse_password_focus(app):
   """Paste, Dictation and AutoFill in a menu reach a password field without a key press."""
   try:
      focused = native.attribute(native.application(app.process), "AXFocusedUIElement")
      is_secret = isinstance(focused, native.Held) and native.attribute(focused, "AXSubrole") == "AXSecureTextField"
   except native.Failure:
      return

   if is_secret:
      raise Refusal("off_limits", "A password field has the keyboard, so no menu command was chosen. Only the person at the Mac works there.")


def ask(level, is_agreed, what):
   if level == risk.IRREVERSIBLE and not is_agreed:
      raise NeedsYes(what)


def do_press(app, control, within=None, until=None, names=None, is_agreed=False, run=""):
   found = apps.drivable(apps.find(app))
   inside = [resolve(part, names) for part in parts(within)]
   kind, _, rest = control.partition(":")
   if kind in ("key", "words"):
      return press_with_events(found, kind, rest, inside, until, names, is_agreed)

   screen.require_access()
   refuse_privacy_pane(found)
   node = screen.find_one(found, resolve(control, names), inside)
   if not node.is_enabled:
      raise Refusal("disabled", node.path() + " is greyed out.")

   is_toggle = node.role in toggles.ROLES and node.value in (0, 1)
   if is_toggle and until and stands_so(node, until, names):
      return {"status": "already_there", "control": node.path(), "until": until}

   level = press_risk(found, node)
   ask(level, is_agreed, "press " + node.path() + " in " + found.name)

   watch = Watch(found, node)
   if is_toggle:
      result = actions.perform("toggle", toggles.plan(found, node), "Switch " + node.selector() + " in " + found.name, run)
      return {**result, "risk": level, "changes": watch.changes(screen.around(found, watch.focus, watch.known))}

   code = send_press(found, node)
   result = doubted(after_effect(watch, until, names), code, node.selector(), watch, until, names)

   return {**result, "pressed": node.path(), "risk": level}


def stands_so(node, until, names):
   """Whether a switch already has the state that is wanted of it, so that pressing it would undo that."""
   state, control = condition(until)
   is_about_it = state in ("on", "off") and screen.matches(node, resolve(control, names))

   return is_about_it and (node.value == 1) == (state == "on")


def held_before(watch, until, names):
   state, control = condition(until)

   return is_met(watch.before, state, resolve(control, names), [])


def doubted(result, code, shown, watch, until, names):
   """An app can answer with an error to a press that worked, as when macOS asks for a password next. Then only the end of the app or a condition that did not hold before is proof."""
   if code in (native.OK, native.CANNOT_COMPLETE):
      return result

   has_quit = "app" in result.get("changes", ())
   is_proven = result["status"] == "done" and (has_quit or (until and held_before(watch, until, names) is False))
   if is_proven:
      return result

   reason = "macOS answered %s to %s. It may have worked all the same, as when macOS asks for a password next. Look before doing it again." % (code, shown)

   return {**result, "status": "not_verified", "reason": reason}


def send_press(app, node):
   """Press and return what macOS answered. The answer settles nothing alone, because a press that opens a dialog can answer late or with an error."""
   offered = native.action_names(node.element)
   action = next((name for name in ("AXPress", "AXPick", "AXConfirm", "AXOpen") if name in offered), None)
   if action:
      code = native.perform(node.element, action)
   elif native.is_settable(node.element, "AXSelected"):
      code = native.set_attribute(node.element, "AXSelected", True)
   elif native.is_settable(node.element, "AXFocused"):
      code = native.set_attribute(node.element, "AXFocused", True)
   else:
      import companion

      companion.click(app, node)
      code = native.OK

   return code


def press_with_events(app, kind, value, inside, until, names, is_agreed):
   import companion

   screen.require_access()
   refuse_privacy_pane(app)
   if kind == "key":
      is_answering = any(node.role == "sheet" for node in screen.read(app).nodes) and risk.ordered_keys(value).split("+")[-1] in risk.CONFIRMING_KEYS
      level = risk.IRREVERSIBLE if is_answering else risk.of_keys(app.bundle, value)
      ask(level, is_agreed, "press the keys " + value + " in " + app.name)
      watch = send_keys(app, value)
   else:
      level = risk.of_label(app.bundle, "words:" + value, risk.speaks_english())
      ask(level, is_agreed, "click the words " + value + " in " + app.name)
      watch = Watch(app)
      companion.click_words(app, value, inside)

   return {**after_effect(watch, until, names), "pressed": kind + ":" + value, "risk": level}


def do_menu(app, path, until=None, names=None, is_agreed=False, run=""):
   found = apps.drivable(apps.find(app))
   screen.require_access()
   refuse_privacy_pane(found)
   titles = parts(path)
   element, is_enabled, _ = screen.menu_item(found, titles)
   shown = " > ".join(titles)
   offered = screen.items_under(found, element)
   if offered is not None:
      listed = ", ".join(offered[:30]) or "none listed until it is opened"
      raise Refusal("refused", shown + " is a menu, so nothing was pressed. Add one of its items to the path: " + listed + ".")

   if not is_enabled:
      element, is_enabled = enabled_in_front(found, titles)

   if not is_enabled:
      raise Refusal("disabled", shown + " is greyed out in " + found.name + ".")

   level = risk.of_label(found.bundle, "menu:" + titles[-1], risk.speaks_english())
   ask(level, is_agreed, "choose " + shown + " in " + found.name)

   refuse_password_focus(found)
   watch = Watch(found, tick=lambda: tick_of(found, titles))
   code = native.perform(element, "AXPress")
   result = doubted(after_effect(watch, until, names), code, shown, watch, until, names)

   return {**result, "chose": shown, "risk": level}


def enabled_in_front(app, titles):
   """Look at a grey menu item again with the app in front, because many items need that."""
   come_forward(app)
   give_up = time.monotonic() + EFFECT_SECONDS / 2
   while True:
      element, is_enabled, _ = screen.menu_item(app, titles)
      if is_enabled or time.monotonic() > give_up:
         return element, is_enabled

      time.sleep(PAUSE)


def tick_of(app, titles):
   """Whether a menu item is ticked, or None when it can no longer be found."""
   try:
      return screen.menu_item(app, titles)[2]
   except Refusal:
      return None


def do_type(app, text, control, within=None, mode="end", names=None, is_agreed=False, run=""):
   found = apps.drivable(apps.find(app))
   inside = [resolve(part, names) for part in parts(within)]
   screen.require_access()
   refuse_privacy_pane(found)
   node = screen.find_one(found, resolve(control, names), inside)
   what = typed.plan(found, node, text, mode)
   level = risk.of_typing(found.bundle, text)
   ask(level, is_agreed, "type " + screen.tidy(text) + " into " + node.path() + " in " + found.name)

   result = actions.perform("typed", what, "Type into " + node.selector() + " in " + found.name, run)

   return {**result, "characters": len(text), "risk": level}


def wait_for(app, control, state, text=None, within=None, seconds="10", names=None):
   """Poll until the condition holds. A reading that cannot tell is never taken as a yes."""
   needs_text = (state == "has") != (text is not None)
   if needs_text:
      raise Refusal("refused", "Use text with state=has, and only there.")

   started = time.monotonic()
   give_up = started + int(seconds)
   inside = [resolve(part, names) for part in parts(within)]
   wanted = resolve(control, names)
   problem = None

   while True:
      try:
         found = apps.readable(apps.find(app))
         met = is_met(screen.read(found, inside), state, wanted, inside, text)
         problem = "It could not be read." if met is None else None
      except Refusal as error:
         if error.status not in ("timed_out", "not_running", "gone"):
            raise

         met, problem = None, str(error)

      waited = round((time.monotonic() - started) * 1000)
      if met:
         return {"status": "done", "state": state, "waited_ms": waited}

      if time.monotonic() > give_up:
         result = {"status": "timed_out", "state": state, "waited_ms": waited}
         return {**result, "reason": problem} if problem else result

      time.sleep(PAUSE)


def alone(operation, action, confirm, **fields):
   """Run one action, asking first when it is final."""
   plan = {name: value for name, value in fields.items() if value is not None}
   if confirm:
      consent.spend(operation, plan, confirm)

   try:
      return action(is_agreed=bool(confirm), **fields)
   except NeedsYes as error:
      return consent.preview(operation, plan, risk=risk.IRREVERSIBLE, will=error.what, several=SEVERAL)


def press(app, control, within=None, until=None, confirm=None):
   return alone("press", do_press, confirm, app=app, control=control, within=within, until=until)


def choose_menu(app, path, until=None, confirm=None):
   return alone("choose_menu", do_menu, confirm, app=app, path=path, until=until)


def type_text(app, text, control, within=None, mode="end", confirm=None):
   return alone("type_text", do_type, confirm, app=app, text=text, control=control, within=within, mode=mode)


def open_app(app):
   if "/" in app or app.startswith("-"):
      raise Refusal("refused", "Give the app's name, not a path.")

   result = apps.open_app(app)

   return windows.told_front(result, windows.show_app(apps.find(app)))


def arrange_window(app, place, window=None):
   return windows.arrange(app, place, window)


RUNNERS = {
   "open_app": lambda names, is_agreed, run, **fields: open_app(**fields),
   "see": lambda names, is_agreed, run, **fields: see(**{**fields, "within": [resolve(part, names) for part in parts(fields.get("within"))]}),
   "find_element": lambda names, is_agreed, run, **fields: find_element(**{**fields, "within": [resolve(part, names) for part in parts(fields.get("within"))]}),
   "wait_for": lambda names, is_agreed, run, **fields: wait_for(names=names, **fields),
   "press": lambda names, is_agreed, run, **fields: do_press(names=names, is_agreed=is_agreed, run=run, **fields),
   "choose_menu": lambda names, is_agreed, run, **fields: do_menu(names=names, is_agreed=is_agreed, run=run, **fields),
   "type_text": lambda names, is_agreed, run, **fields: do_type(names=names, is_agreed=is_agreed, run=run, **fields),
   "arrange_window": lambda names, is_agreed, run, **fields: windows.arrange(fields["app"], fields["place"], resolve(fields.get("window"), names), run),
}
GOOD = ("ok", "done", "already_open", "already_there")


def check_steps(steps):
   """Check every step before the first one runs."""
   import registry

   is_list = isinstance(steps, list) and 0 < len(steps) <= STEP_LIMIT
   if not is_list:
      raise Refusal("refused", "steps must be a list of 1 to %d steps." % STEP_LIMIT)

   for number, step in enumerate(steps, 1):
      is_step = isinstance(step, dict) and step.get("do") in STEPS
      if not is_step:
         raise Refusal("refused", "Step %d needs do set to one of: %s" % (number, ", ".join(STEPS)))

      fields = {name: value for name, value in step.items() if name not in ("do", "as", "ask")}
      reason = "confirm belongs to the batch, not to a step" if "confirm" in fields else registry.problem(step["do"], fields)
      is_named = isinstance(step.get("as", "x"), str) and step.get("as", "x").isidentifier()
      if reason or not is_named:
         raise Refusal("refused", "Step %d: %s" % (number, reason or "as must be one plain word."))


def expected_risk(step, bundles, speaks_english):
   """What the step's own words say about its risk, before the app is looked at."""
   bundle = bundles.get(step.get("app", "").casefold(), "")
   if step.get("ask") is True:
      return risk.IRREVERSIBLE

   if step["do"] in ("see", "find_element", "wait_for", "open_app"):
      return risk.READ if step["do"] != "open_app" else risk.REVERSIBLE

   if step["do"] == "choose_menu":
      return risk.of_label(bundle, "menu:" + parts(step["path"])[-1], speaks_english)

   if step["do"] == "type_text":
      return risk.of_typing(bundle, step["text"])

   if step["do"] == "press":
      kind, _, rest = step["control"].partition(":")
      if kind == "key":
         return risk.of_keys(bundle, rest)

      return risk.REVERSIBLE if only_chooses(kind, rest) else risk.of_label(bundle, step["control"], speaks_english)

   return risk.REVERSIBLE


def told(step):
   """One plain line for the preview."""
   details = " ".join(name + "=" + screen.tidy(str(value).replace(KEPT_ARROW, ">")) for name, value in step.items() if name not in ("do", "as", "ask"))

   return step["do"] + " " + details


def weigh(steps):
   """The risk of each step, in order."""
   listed = {}
   for app in apps.running():
      listed[app.name.casefold()] = app.bundle
      listed[app.bundle.casefold()] = app.bundle

   speaks_english = risk.speaks_english()

   return [expected_risk(step, listed, speaks_english) for step in steps]


def names_of(each):
   """The names a list of steps is repeated for. A name written twice would switch something on and off again."""
   try:
      names = json.loads(each)
   except ValueError:
      names = None

   is_list = isinstance(names, list) and 0 < len(names) <= EACH_LIMIT and all(isinstance(name, str) and name.strip() for name in names)
   if not is_list or len({screen.normal(name) for name in names}) != len(names):
      raise Refusal("refused", "each must be a JSON list of 1 to %d different names." % EACH_LIMIT)

   return names


def filled(steps, name):
   return [{field: value.replace(EACH, name) if isinstance(value, str) else value for field, value in step.items()} for step in steps]


def batch(steps, each=None, confirm=None):
   try:
      listed = json.loads(steps)
   except ValueError:
      raise Refusal("refused", "steps must be JSON, such as [{\"do\":\"open_app\",\"app\":\"TextEdit\"}].") from None

   check_steps(listed)
   uses_each = any(EACH in str(value) for step in listed for field, value in step.items() if field not in ("do", "as", "ask"))
   if uses_each != (each is not None):
      raise Refusal("refused", "%s in a step and the list in each go together." % EACH)

   if each is not None:
      return batch_each(listed, names_of(each), confirm)

   levels = weigh(listed)
   if confirm:
      consent.spend("batch", listed, confirm)
   elif risk.IRREVERSIBLE in levels:
      final = [told(step) for step, level in zip(listed, levels) if level == risk.IRREVERSIBLE]
      return consent.preview("batch", listed, risk=risk.IRREVERSIBLE, steps=[told(step) for step in listed], cannot_be_undone=final)

   return carry_out(listed, levels, actions.new_run())


def batch_each(steps, names, confirm):
   """Run the same steps for every name after one yes. It stops at the first name that is not proven, because the app may then stand anywhere."""
   rounds = [filled(steps, name) for name in names]
   for listed in rounds:
      check_steps(listed)

   levels = [weigh(listed) for listed in rounds]
   plan = {"each": names, "steps": steps}
   if confirm:
      consent.spend("batch", plan, confirm)
   elif any(risk.IRREVERSIBLE in row for row in levels):
      final = [told(step) for index, step in enumerate(steps) if any(row[index] == risk.IRREVERSIBLE for row in levels)]
      return consent.preview("batch", plan, risk=risk.IRREVERSIBLE, for_each=names, steps=[told(step) for step in steps], cannot_be_undone=final)

   run, started = actions.new_run(), time.monotonic()
   result = {"status": "done", "done_for": [], "of": len(names)}
   for index, (name, listed, row) in enumerate(zip(names, rounds, levels)):
      found = carry_out(listed, row, run, started=started)
      if "undo_all" in found:
         result["undo_all"] = found["undo_all"]

      if found["status"] != "done":
         has_begun = found["steps"][0]["status"] != "not_started"
         result.update(status=found["status"], not_started=names[index + has_begun :])
         if has_begun:
            result.update(stopped_at=name, steps=found["steps"])

         break

      result["done_for"].append(name)

   return {**result, "ms": round((time.monotonic() - started) * 1000)}


def carry_out(steps, levels, run, names=None, started=None):
   """Run the steps in order and stop at the first one that is not proven."""
   names = {} if names is None else names
   started = time.monotonic() if started is None else started
   done = []
   status = "done"

   for number, (step, level) in enumerate(zip(steps, levels), 1):
      if time.monotonic() - started > BATCH_SECONDS:
         status = "timed_out"
         done.append({"step": number, "status": "not_started", "reason": "The batch ran out of time."})
         break

      result = shorter(run_step(step, level, names, run))
      done.append({"step": number, "do": step["do"], **result})
      if result["status"] not in GOOD:
         status = "stopped"
         break

   result = {"status": status, "steps": done, "of": len(steps), "ms": round((time.monotonic() - started) * 1000)}
   if any("undo" in row for row in done):
      result["undo_all"] = "undo change=" + run

   return result


def shorter(result):
   """A step that proved its own condition needs no list of changes, and the others show the first few."""
   if result["status"] == "done" and "until" in result:
      return {name: value for name, value in result.items() if name != "changes"}

   if "changes" in result:
      kept = {name: value for name, value in result["changes"].items() if not name.endswith("_left_out")}
      result["changes"] = {name: value[:STEP_CHANGES] if isinstance(value, list) else value for name, value in kept.items()}

   return result


def run_step(step, level, names, run):
   fields = {name: value for name, value in step.items() if name not in ("do", "as", "ask")}
   try:
      before = open_windows(step["app"]) if "as" in step else None
      result = RUNNERS[step["do"]](names, level == risk.IRREVERSIBLE, run, **fields)
      if before is not None and result["status"] in GOOD:
         names[step["as"]] = new_window(step["app"], before)
   except NeedsYes as error:
      return {"status": "needs_yes", "will": error.what, "next": "This step is final and was not in the preview. Add \"ask\":true to it and run the remaining steps as a new batch."}
   except Refusal as error:
      return {"status": error.status, "reason": str(error)}

   return result


def open_windows(app):
   try:
      return screen.roots(apps.find(app))
   except Refusal as error:
      if error.status == "not_running":
         return []

      raise


def new_window(app, before):
   """The one window that was not there before, waited for."""
   give_up = time.monotonic() + EFFECT_SECONDS
   while True:
      fresh = [window for window in open_windows(app) if window not in before]
      if len(fresh) == 1:
         return fresh[0]

      if time.monotonic() > give_up:
         raise Refusal("ambiguous" if fresh else "not_found", "%d new windows appeared, so the step has no single window to name." % len(fresh))

      time.sleep(PAUSE)
