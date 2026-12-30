"""Read an app's controls as short lines, find one by role and name, and compare two readings."""
import collections
import contextlib
import time

import native
from store import Refusal

NODE_LIMIT = 4000
WALK_SECONDS = 6
MANY_ROWS = 40
SHOWN_NAME = 60
SHOWN_CHANGES = 12
SHOWN_MATCHES = 6
TEXT_LIMIT = 100000
RAW_DEPTH = 60
LIST_ROWS = 200
LIST_ROLES = ("table", "outline", "list")

ROLES = {
   "statictext": "text",
   "radiobutton": "radio",
   "popupbutton": "popup",
   "disclosuretriangle": "triangle",
   "menubutton": "menubutton",
   "incrementor": "stepper",
}
TEXT_FIELDS = ("textfield", "textarea", "searchfield", "combobox")
VALUED = TEXT_FIELDS + ("text", "checkbox", "radio", "popup", "slider", "stepper", "triangle", "switch", "progressindicator")
SWITCHES = ("checkbox", "radio", "triangle", "switch")
PLAIN = ("group", "scrollarea", "splitgroup", "layoutarea", "layoutitem", "unknown", "splitter", "scrollbar", "column", "cell", "list", "webarea", "growarea", "ruler")
BASE = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXIdentifier", "AXEnabled", "AXChildren")
WINDOW_BUTTONS = {"AXCloseButton": "close", "AXMinimizeButton": "minimize", "AXZoomButton": "zoom", "AXFullScreenButton": "zoom"}
SUBROLES = {"AXSwitch": "switch", "AXSearchField": "searchfield", "AXToggle": "checkbox"}


class Node:
   __slots__ = ("element", "parent", "role", "name", "value", "is_enabled", "is_secure", "identifier", "depth", "has_label")

   def ancestors(self):
      node = self.parent
      while node is not None:
         yield node
         node = node.parent

   def selector(self):
      return self.role + (":" + self.name if self.name else "")

   def path(self):
      named = [node.selector() for node in self.ancestors() if node.name or node.role in ("sheet", "window")]

      return " > ".join(named[::-1] + [self.selector()])

   def state(self):
      """What a switch says, or nothing for any other control."""
      if self.role not in SWITCHES or self.value is None:
         return ""

      return "[on]" if self.value in (1, True) else "[mixed]" if self.value == 2 else "[off]"

   def line(self):
      shown = self.selector()
      if self.is_secure:
         return shown + " [secure, not read]"

      if self.state():
         shown += " " + self.state()
      elif self.value not in (None, "") and tidy(self.value) != self.name:
         shown += " = " + tidy(self.value)

      return shown if self.is_enabled else shown + " [disabled]"


Reading = collections.namedtuple("Reading", "nodes is_cut hidden_rows")


def tidy(value, limit=SHOWN_NAME):
   """One printable line. Long text ends in three dots, so nobody takes a part for the whole."""
   text = "".join(letter if letter.isprintable() else " " for letter in str(value))
   text = " ".join(text.split()).replace("\u2026", "...")

   return text if len(text) <= limit else text[: limit - 3] + "..."


def short_role(role, subrole):
   plain = SUBROLES.get(subrole) or str(role or "unknown").replace("AX", "", 1).lower()

   return ROLES.get(plain, plain)


def field_text(element, limit=TEXT_LIMIT):
   """The text of a field, or None when it could not be read or is longer than the limit."""
   length = native.attribute(element, "AXNumberOfCharacters")
   if isinstance(length, int) and length > limit:
      return None

   value = native.attribute(element, "AXValue")

   return value if isinstance(value, str) else None


def read_node(element, parent, depth):
   role, subrole, title, description, identifier, is_enabled, children = native.attributes(element, BASE)
   node = Node()
   node.element, node.parent, node.depth = element, parent, depth
   node.role = short_role(role, subrole)
   node.is_secure = subrole == "AXSecureTextField"
   node.is_enabled = is_enabled is not False
   node.identifier = identifier if isinstance(identifier, str) else ""
   node.value = None

   if node.role in VALUED and not node.is_secure:
      node.value = first_value(node)

   label = next((text for text in (title, description) if isinstance(text, str) and text.strip()), "")
   if not label:
      label = WINDOW_BUTTONS.get(subrole) or other_label(node)

   node.has_label = bool(label)
   node.name = tidy(label or ("#" + node.identifier if node.identifier and not node.identifier.startswith("_NS") else ""))

   return node, children if isinstance(children, list) else []


def first_value(node):
   if node.role not in TEXT_FIELDS:
      value = native.attribute(node.element, "AXValue")
      return value if isinstance(value, (str, int, float)) else None

   length = native.attribute(node.element, "AXNumberOfCharacters")
   is_long = isinstance(length, int) and length > SHOWN_NAME * 4

   return native.text_part(node.element, 0, SHOWN_NAME * 4) if is_long else native.attribute(node.element, "AXValue")


def other_label(node):
   if node.role == "text" and isinstance(node.value, str):
      return node.value

   if node.role in TEXT_FIELDS or node.is_secure:
      titled_by = native.attribute(node.element, "AXTitleUIElement")
      if isinstance(titled_by, native.Held):
         words = native.attribute(titled_by, "AXValue") or native.attribute(titled_by, "AXTitle")
         if isinstance(words, str) and words.strip():
            return words.strip().rstrip(":")

      placeholder = native.attribute(node.element, "AXPlaceholderValue")
      return placeholder if isinstance(placeholder, str) else ""

   return ""


def without_hidden_rows(node, children):
   """A long list can hold thousands of rows. Only the ones on screen are read, and the rest are counted."""
   rows = native.attribute(node.element, "AXRows") if node.role in ("table", "outline") else None
   visible = native.attribute(node.element, "AXVisibleRows") if rows and len(rows) > MANY_ROWS else None
   if not isinstance(visible, list):
      return children, 0

   every_row = set(rows)

   return [child for child in children if child not in every_row] + visible, len(rows) - len(visible)


def walk(roots, limit=NODE_LIMIT, seconds=WALK_SECONDS, all_rows=False, *, closed=()):
   """Read every control below the roots, top to bottom. is_cut says when anything was left out by a limit. What is inside a closed role is not read."""
   give_up = time.monotonic() + seconds
   waiting = [(root, None, 0) for root in reversed(roots)]
   nodes = []
   is_cut = False
   hidden_rows = 0

   while waiting:
      if len(nodes) >= limit or time.monotonic() > give_up:
         is_cut = True
         break

      element, parent, depth = waiting.pop()
      try:
         node, children = read_node(element, parent, depth)
         if not all_rows:
            children, hidden = without_hidden_rows(node, children)
            hidden_rows += hidden
      except native.Failure as error:
         is_cut = is_cut or error.code != native.GONE
         continue

      nodes.append(node)
      if node.role in closed:
         continue

      if depth >= RAW_DEPTH:
         is_cut = is_cut or bool(children)
         continue

      waiting += [(child, node, depth + 1) for child in reversed(children) if isinstance(child, native.Held)]

   name_rows(nodes)

   return Reading(nodes, is_cut, hidden_rows)


def name_rows(nodes):
   """A table row has no name of its own, so it takes the first text inside it."""
   for node in nodes:
      if node.role not in ("text", "textfield") or not (node.name or node.value):
         continue

      row = next((above for above in node.ancestors() if above.role == "row"), None)
      if row is not None and not row.name:
         row.name = tidy(node.value or node.name)
         row.has_label = True


def roots(app):
   """The app's windows, sheets and pop-ups, without its menu bar."""
   element = native.application(app.process)
   try:
      windows = native.attribute(element, "AXWindows")
      others = native.attribute(element, "AXChildren")
   except native.Failure as error:
      raise silent(app, error) from None

   if windows is None and others is None:
      raise Refusal("unavailable", app.name + " did not describe its windows.")

   found = []
   for item in (windows or []) + (others or []):
      is_new = isinstance(item, native.Held) and item not in found
      if is_new and native.attribute(item, "AXRole") != "AXMenuBar":
         found.append(item)

   return found


def silent(app, error):
   if error.code == native.GONE:
      return Refusal("not_running", app.name + " quit while it was being read.")

   return Refusal("timed_out", app.name + " did not answer. It may be busy or frozen.")


def require_access():
   if not native.is_trusted():
      native.check(native.DISABLED)


def around(app, focus, known):
   """Read one window and any new one in full, and the others by name only, so a big app is quick to compare."""
   tops = roots(app)
   is_whole = focus is None or focus not in tops
   full = [top for top in tops if is_whole or top == focus or top not in known]
   reading = walk(full)
   names = []
   for top in tops:
      if top not in full:
         with contextlib.suppress(native.Failure):
            names.append(read_node(top, None, 0)[0])

   return Reading(reading.nodes + names, reading.is_cut, reading.hidden_rows)


def read(app, within=(), all_rows=False, closed=()):
   """Read the app, or only the window the first part of within names."""
   require_access()
   tops = roots(app)
   if within:
      kept = [top for top in tops if matches_top(top, within[0])]
      tops = kept or tops

   return walk(tops, all_rows=all_rows, closed=closed)


def matches_top(element, wanted):
   if isinstance(wanted, native.Held):
      return element == wanted

   try:
      node, _ = read_node(element, None, 0)
   except native.Failure:
      return False

   return matches(node, wanted)


def split(selector):
   """button:Save becomes its role and name. A role alone means the only control of that kind, and no role has a space in it, so such words are a name."""
   is_only_a_name = ":" not in selector and " " in selector.strip()
   role, has_name, name = ("any", True, selector) if is_only_a_name else selector.partition(":")

   return role.strip().lower(), normal(name) if has_name else None


def normal(name):
   return tidy(name).casefold()


def matches(node, wanted):
   if isinstance(wanted, native.Held):
      return node.element == wanted

   role, name = split(wanted)
   is_role = role in ("any", node.role)

   return is_role and (name is None or node.name.casefold() == name)


def is_within(node, within):
   """Every part of within must be above the control, outermost first."""
   above = [node, *node.ancestors()][::-1]
   position = 0
   for wanted in within:
      position = next((index + 1 for index in range(position, len(above)) if matches(above[index], wanted)), None)
      if position is None:
         return False

   return True


def candidates(reading, selector, within=()):
   return [node for node in reading.nodes if matches(node, selector) and is_within(node, within)]


def is_in_list(node):
   return any(above.role in ("table", "outline") for above in node.ancestors())


def find_one(app, selector, within=()):
   """Read the app and return the only control that fits. Rows out of sight are read when they could matter."""
   reading = read(app, within)
   if reading.hidden_rows:
      found = candidates(reading, selector, within)
      is_settled = len(found) == 1 and not is_in_list(found[0])
      reading = reading if is_settled else read(app, within, all_rows=True)

   return one(reading, selector, within, app.name)


def one(reading, selector, within=(), app_name="The app"):
   """Return the only control that fits, or stop with the reason. A cut reading cannot prove there is only one."""
   found = candidates(reading, selector, within)
   if len(found) > 1:
      places = "; ".join(node.path() for node in found[:SHOWN_MATCHES])
      raise Refusal("ambiguous", "%d controls fit %s. Add within to choose one: %s" % (len(found), describe(selector), places))

   if reading.is_cut:
      raise Refusal("too_large", app_name + " has more controls than could be read, so the right one is not certain. Add within to name its window.")

   if not found:
      raise Refusal("not_found", app_name + " shows no control " + describe(selector) + ". Use see to list what is there.")

   return found[0]


def describe(selector):
   return "that window" if isinstance(selector, native.Held) else selector


def lines(reading, depth, limit):
   """Return the map with nameless boxes left out, and how many lines did not fit."""
   shown, levels, left_out = [], {}, 0
   for node in reading.nodes:
      level = levels.get(id(node.parent), -1) + 1 if node.parent is not None else 0
      is_box = node.role in PLAIN and not node.has_label
      labelled = next((above for above in node.ancestors() if above.name), None)
      is_repeat = node.role in ("text", "textfield") and labelled is not None and node.name and node.name == labelled.name
      is_silent = is_box or is_repeat or node.role in ("menubar", "valueindicator")
      levels[id(node)] = level - 1 if is_silent else level
      if is_silent:
         continue

      if level >= depth or len(shown) >= limit:
         left_out += 1
         continue

      shown.append("." * level + node.line())

   return shown, left_out


def rows_of(node):
   """Every row of a list, also those scrolled out of sight."""
   rows = native.attribute(node.element, "AXRows") if node.role != "list" else None
   rows = native.attribute(node.element, "AXChildren") if rows is None else rows

   return [row for row in rows or [] if isinstance(row, native.Held)]


def list_nodes(reading, within):
   """The lists on screen, each with the heading above it. A list inside another belongs to the outer one."""
   found, heading = [], ""
   for node in reading.nodes:
      if node.role == "heading" and node.name:
         heading = node.name

      is_inner = any(above.role in LIST_ROLES for above in node.ancestors())
      if node.role in LIST_ROLES and not is_inner and is_within(node, within):
         found.append((node.name or heading or node.role, node))

   return found


def row_line(nodes):
   """One row as one line: its words once each, then what its switches say. A box or the row itself gives its name when nothing inside it does."""
   words, states, boxes = [], [], []
   for node in nodes:
      if node.is_secure:
         words.append("[secure, not read]")
      elif node.role == "triangle":
         continue
      elif node.state():
         states.append(node.state())
         words += [node.name] if node.has_label and node.name not in words else []
      elif node.role in PLAIN or node.role == "row":
         boxes += [node.name] if node.has_label and node.name not in boxes else []
      else:
         repeats_row = node.role == "button" and any(word in node.name for word in words)
         shown = [node.name if node.has_label else "", tidy(node.value) if node.value not in (None, "") else ""]
         words += [text for text in dict.fromkeys(shown) if text and text not in words and not repeats_row]

   words = [box for box in boxes if not any(word in box or box in word for word in words)] + words

   return " | ".join(words) + (" " if words and states else "") + " ".join(states)


def switch_lists(nodes, title):
   """The switches of a page that are in no list, under the heading above them. Each has its own name, or the texts before it from the one its identifier names."""
   wanted = "switch" if any(node.role == "switch" for node in nodes) else "checkbox"
   found, heading, before = {}, title, []
   for node in nodes:
      if node.role == "heading" and node.name:
         heading, before = node.name, []
      elif node.role == "text" and node.name:
         before.append(node.name)
      elif node.role == wanted and node.state():
         named = [index for index, text in enumerate(before) if text.removesuffix("...") in node.identifier]
         words = before[named[0]:] if named else before[-1:]
         name = node.name if node.has_label else " | ".join(words) or "no name"
         found.setdefault(heading, []).append(name + " " + node.state())
         before = []

   return [{"list": name, "count": len(rows), "rows": rows} for name, rows in found.items()]


def read_lists(app, within, start):
   """Read up to LIST_ROWS rows from number start on, counted through all lists. Returns the lists, the row to go on from, how many rows there are, whether anything was left out and whether there is a list."""
   around = read(app, within, closed=LIST_ROLES)
   listed = list_nodes(around, within)
   give_up = time.monotonic() + WALK_SECONDS
   found, passed, following, is_cut = [], 0, None, around.is_cut
   for title, holder in listed:
      rows = rows_of(holder)
      lines, unnamed = [], 0
      for number, row in enumerate(rows, passed + 1):
         if number < start or following:
            continue

         left = give_up - time.monotonic()
         if number >= start + LIST_ROWS or left <= 0:
            following = number
            continue

         reading = walk([row], seconds=left, all_rows=True)
         if reading.is_cut and time.monotonic() >= give_up and number > start:
            following = number
            continue

         is_cut = is_cut or reading.is_cut
         line = row_line(reading.nodes)
         if line:
            lines.append(line)
         else:
            unnamed += 1

      passed += len(rows)
      if lines or unnamed:
         found.append({"list": title, "count": len(lines), "rows": lines, **({"rows_without_words": unnamed} if unnamed else {})})

   return found, following, passed, is_cut, bool(listed)


def summary(reading):
   return collections.Counter(node.line() for node in reading.nodes if node.role not in PLAIN or node.has_label)


def difference(before, after):
   """What appeared, went away or changed its value between two readings."""
   first, second = summary(before), summary(after)
   gone, new = list((first - second).elements()), list((second - first).elements())
   changed = []
   for line in list(gone):
      head = line.split(" = ")[0].split(" [")[0]
      match = next((other for other in new if other.split(" = ")[0].split(" [")[0] == head), None)
      if match is not None:
         gone.remove(line)
         new.remove(match)
         changed.append(line + " -> " + (match[len(head):].strip(" =") or "[enabled]"))

   result = {}
   for field, found in (("appeared", new), ("went_away", gone), ("changed", changed)):
      rows = [line if count == 1 else line + " x" + str(count) for line, count in collections.Counter(found).items()]
      if rows:
         result[field] = rows[:SHOWN_CHANGES]
         if len(rows) > SHOWN_CHANGES:
            result[field + "_left_out"] = len(rows) - SHOWN_CHANGES

   return result


def menu_children(element):
   """The titled items of a menu bar, a menu bar entry or a submenu."""
   children = native.attribute(element, "AXChildren") or []
   if len(children) == 1 and native.attribute(children[0], "AXRole") == "AXMenu":
      children = native.attribute(children[0], "AXChildren") or []

   found = []
   for child in children:
      title, is_enabled, mark = native.attributes(child, ("AXTitle", "AXEnabled", "AXMenuItemMarkChar"))
      if isinstance(title, str) and title.strip():
         found.append((child, tidy(title), is_enabled is not False, isinstance(mark, str) and mark != ""))

   return found


def items_under(app, element):
   """The items of a menu or submenu title. None for a menu item that is a command."""
   try:
      children = native.attribute(element, "AXChildren") or []
      if not any(native.attribute(child, "AXRole") == "AXMenu" for child in children):
         return None

      return [title for _, title, _, _ in menu_children(element)]
   except native.Failure as error:
      raise silent(app, error) from None


def menu_item(app, path):
   """Follow menu titles from the menu bar. Returns the element, whether it is enabled and whether it is ticked."""
   try:
      current = native.attribute(native.application(app.process), "AXMenuBar")
      if current is None:
         raise Refusal("unavailable", app.name + " has no menu bar that can be read.")

      for depth, title in enumerate(path):
         listed = menu_children(current)
         found = [row for row in listed if row[1].casefold() == normal(title)]
         if len(found) > 1:
            raise Refusal("ambiguous", "%d menu items are called %s in %s." % (len(found), title, app.name))

         if not found:
            offered = ", ".join(row[1] for row in listed[:30])
            raise Refusal("not_found", app.name + " has no menu item " + " > ".join(path[: depth + 1]) + ". There is: " + offered)

         current, _, is_enabled, is_ticked = found[0]
   except native.Failure as error:
      raise silent(app, error) from None

   return current, is_enabled, is_ticked
