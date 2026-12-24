"""Where windows are, and moving one with a way back."""
import ctypes
import time

import actions
import apps
import native
import screen
from store import Refusal

CLOSE_ENOUGH = 2
FRONT_SECONDS = 2
UNPROVEN_FRONT = "It is not proven that this is in front, so it may be hidden behind another window."
PLACES = {
   "left": (0, 0, 0.5, 1),
   "right": (0.5, 0, 0.5, 1),
   "top": (0, 0, 1, 0.5),
   "bottom": (0, 0.5, 1, 0.5),
   "full": (0, 0, 1, 1),
   "center": (0.15, 0.1, 0.7, 0.8),
   "left-third": (0, 0, 1 / 3, 1),
   "middle-third": (1 / 3, 0, 1 / 3, 1),
   "right-third": (2 / 3, 0, 1 / 3, 1),
}


class Rectangle(ctypes.Structure):
   _fields_ = [(name, ctypes.c_double) for name in ("x", "y", "width", "height")]


def screens():
   """Usable areas, main screen first, measured from the top left as windows are."""
   ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
   pool = native.runtime.objc_autoreleasePoolPush()
   try:
      listed = native.send(native.owner("NSScreen"), "screens")
      count = native.core.CFArrayGetCount(listed) if listed else 0
      items = [native.core.CFArrayGetValueAtIndex(listed, index) for index in range(count)]
      areas = [[native.send(item, name, result=Rectangle) for name in ("frame", "visibleFrame")] for item in items]
   finally:
      native.runtime.objc_autoreleasePoolPop(pool)

   if not areas:
      raise Refusal("unavailable", "macOS did not describe any screen.")

   height = areas[0][0].height

   return [(room.x, height - room.y - room.height, room.width, room.height) for _, room in areas]


def frame(element):
   position, size = native.attributes(element, ("AXPosition", "AXSize"))
   if not (isinstance(position, tuple) and isinstance(size, tuple)):
      raise Refusal("unavailable", "The window did not say where it is.")

   return [round(value) for value in position + size]


def set_frame(element, wanted):
   """Size, move, then size again, because an app limits the size by the screen the window is on."""
   for name, kind, pair in (("AXSize", native.SIZE, wanted[2:]), ("AXPosition", native.POINT, wanted[:2]), ("AXSize", native.SIZE, wanted[2:])):
      native.set_attribute(element, name, native.make_structure(kind, *pair))


def is_near(first, second):
   return all(abs(one - other) <= CLOSE_ENOUGH for one, other in zip(first, second))


def describe(app):
   rows = []
   for element in screen.roots(app):
      node, _ = screen.read_node(element, None, 0)
      if node.role != "window":
         continue

      is_minimized, is_full = native.attributes(element, ("AXMinimized", "AXFullScreen"))
      row = {"window": node.name, "frame": frame(element)}
      if is_minimized is True:
         row["minimized"] = True

      if is_full is True:
         row["full_screen"] = True

      rows.append(row)

   return rows


def windows(app=None):
   """List windows of one app, or of every app that has any."""
   screen.require_access()
   if app:
      found = apps.readable(apps.find(app))
      return {"status": "ok", "app": found.name, "windows": describe(found), "screens": [[round(value) for value in area] for area in screens()]}

   listed, unread = [], []
   for one in apps.running():
      if not one.has_windows or one.bundle in apps.PRIVATE:
         continue

      try:
         rows = describe(one)
      except (Refusal, native.Failure):
         unread.append(one.name)
         continue

      if rows:
         listed.append({"app": one.name, "windows": rows})

   result = {"status": "partial" if unread else "ok", "apps": listed, "screens": [[round(value) for value in area] for area in screens()]}
   if unread:
      result["not_read"] = unread

   return result


def named_windows(app, window):
   found = []
   for element in screen.roots(app):
      node, _ = screen.read_node(element, None, 0)
      wanted = window if isinstance(window, native.Held) else "window:" + window if window else "window"
      if node.role == "window" and screen.matches(node, wanted):
         found.append(node)

   return found


def find_window(app, window):
   """The only window with this name, or the app's only window. "front" also means the main one."""
   found = named_windows(app, window)
   asks_for_front = window == "front" and not found
   if asks_for_front:
      element = main_window(app)
      found = [screen.read_node(element, None, 0)[0]] if element else []

   if len(found) > 1:
      raise Refusal("ambiguous", "%d windows of %s fit: %s. window=front takes the one in front." % (len(found), app.name, "; ".join(node.name for node in found[:6])))

   if not found:
      raise Refusal("not_found", app.name + " has no such window.")

   return found[0]


def main_window(app):
   element = native.application(app.process)
   for name in ("AXMainWindow", "AXFocusedWindow"):
      window = native.attribute(element, name)
      if isinstance(window, native.Held) and native.attribute(window, "AXRole") == "AXWindow":
         return window

   return next((root for root in screen.roots(app) if native.attribute(root, "AXRole") == "AXWindow"), None)


def show(app, element):
   """Put one window where the person can see it. Returns whether macOS then says it is there."""
   application = native.application(app.process)
   try:
      if native.attribute(application, "AXHidden") is True:
         native.set_attribute(application, "AXHidden", False)

      if native.attribute(element, "AXMinimized") is True:
         native.set_attribute(element, "AXMinimized", False)

      give_up = time.monotonic() + FRONT_SECONDS
      was_in_front = False
      while time.monotonic() < give_up:
         has_left = was_in_front and native.attribute(application, "AXFrontmost") is not True
         if has_left:
            return False

         # macOS sometimes drops the request, so it is made again until it is proven
         native.perform(element, "AXRaise")
         native.set_attribute(application, "AXFrontmost", True)
         is_in_front = native.attribute(application, "AXFrontmost") is True
         was_in_front = was_in_front or is_in_front
         is_minimized = native.attribute(element, "AXMinimized") is True
         is_chosen = element in (native.attribute(application, "AXMainWindow"), native.attribute(application, "AXFocusedWindow"))
         if is_in_front and is_chosen and not is_minimized:
            return True

         time.sleep(0.05)
   except native.Failure:
      return False

   return False


def show_app(app):
   """Bring an app forward. Returns whether it is proven, or None when that cannot be looked at."""
   if app.bundle in apps.PRIVATE:
      apps.activate(app)
      return None

   try:
      apps.drivable(app)
   except Refusal:
      return None

   apps.activate(app)
   if not native.is_trusted():
      return None

   give_up = time.monotonic() + FRONT_SECONDS
   while time.monotonic() < give_up:
      try:
         window = main_window(app)
      except (Refusal, native.Failure):
         window = None

      if window:
         return show(app, window)

      time.sleep(0.05)

   return False


def told_front(result, is_in_front):
   if is_in_front is None:
      return result

   result["in_front"] = is_in_front
   if not is_in_front:
      result["note"] = UNPROVEN_FRONT

   return result


def wanted_frame(place, current):
   if place in PLACES:
      middle = (current[0] + current[2] / 2, current[1] + current[3] / 2)
      areas = screens()
      home = next((area for area in areas if area[0] <= middle[0] < area[0] + area[2] and area[1] <= middle[1] < area[1] + area[3]), areas[0])
      x, y, width, height = PLACES[place]

      return [round(home[0] + x * home[2]), round(home[1] + y * home[3]), round(width * home[2]), round(height * home[3])]

   try:
      numbers = [int(part) for part in place.split(",")]
   except ValueError:
      numbers = []

   is_frame = len(numbers) == 4 and min(numbers[2:]) >= 50 and max(map(abs, numbers)) <= 20000
   if not is_frame:
      raise Refusal("refused", "place must be x,y,width,height or one of: " + ", ".join(PLACES))

   return numbers


def arrange(app, place, window=None, run=""):
   found = apps.drivable(apps.find(app))
   screen.require_access()
   node = find_window(found, window)
   before = frame(node.element)
   after = wanted_frame(place, before)
   if is_near(before, after):
      return told_front({"status": "already_there", "window": node.name, "frame": before}, show(found, node.element))

   is_shared = not node.name or len(named_windows(found, node.name)) > 1
   what = {"bundle": found.bundle, "app": found.name, "window": node.name, "before": before, "after": after, "process": found.process, "identity": hash(node.element), "shared": is_shared}
   result = actions.perform("window", what, "Move " + found.name + " window " + node.name, run)
   result.update(frame=what["after"], asked=after)

   return told_front(result, show(found, node.element))


def element_of(what):
   """The very window a change moved. Its title finds it only after the app has restarted, and only when no other window could answer to it."""
   app = apps.drivable(apps.find(what["bundle"] or what["app"]))
   is_same_run = what.get("process") == app.process
   if is_same_run:
      found = [root for root in screen.roots(app) if hash(root) == what["identity"]]
      if len(found) > 1:
         raise Refusal("conflict", "Two windows look like the one that was moved, so neither was touched.")
   else:
      found = [node.element for node in named_windows(app, what["window"])]
      could_be_another = what.get("shared") or len(found) > 1
      if found and could_be_another:
         raise Refusal("conflict", "The app has restarted and which window was moved cannot be told.")

   if not found:
      raise Refusal("not_found", app.name + " no longer has the window that was moved.")

   return found[0]


def side(kind, what):
   current = frame(element_of(what))
   if is_near(current, what["after"]):
      return "after"

   return "before" if is_near(current, what["before"]) else "other"


def adopt(kind, what):
   """An app may refuse the exact size, so the place it settled on is what undo expects. A restarted app cannot say which window settled where."""
   try:
      if what.get("process") != apps.find(what["bundle"] or what["app"]).process:
         return

      current = frame(element_of(what))
   except (Refusal, native.Failure):
      return

   if not is_near(current, what["before"]):
      what["after"] = current


def write(kind, what, target):
   set_frame(element_of(what), what[target])
