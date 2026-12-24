"""Timers in Apple's Clock app, set through its window while it stays behind."""
import re
import time

import actions
import apps
import native
import observe
import screen
from store import Refusal

CLOCK = "com.apple.clock"
OPEN_SECONDS = 8
SHOW_SECONDS = 4
STEP_SECONDS = 0.4
STEP_TRIES = 4
CHOOSE_SECONDS = 0.3
ROUNDS = 4
REST_SECONDS = 0.5
COUNT_SECONDS = 3
GONE_SECONDS, CANCEL_TRIES = 2, 3
APPEAR_SECONDS = 8
PAUSE = 0.05
LONGEST = 24 * 3600 - 1
SPANS = (3600, 60, 1)
PICKER, START, STOP = "TimePicker", "PauseResumeButton", "CancelButton"
UNSURE = "It is not certain which timer Clock would cancel, so none was cancelled."
TIMER_ID = re.compile(r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}")


def controls():
   reading = screen.read(apps.find(CLOCK))
   if reading.is_cut:
      raise Refusal("timed_out", "Clock could not be read whole.")

   return reading.nodes


def with_identifier(nodes, wanted):
   return next((node for node in nodes if node.identifier == wanted), None)


def timers(nodes):
   """What Clock says about each timer it lists, by the timer's own identifier."""
   return {node.identifier: str(node.value or node.name) for node in nodes if node.role == "text" and TIMER_ID.fullmatch(node.identifier)}


def is_timer_page(nodes):
   return with_identifier(nodes, PICKER) is not None or bool(timers(nodes))


def shown(check, seconds, problem):
   """Read Clock until the check finds something."""
   give_up = time.monotonic() + seconds
   while True:
      try:
         nodes = controls()
         found = check(nodes)
      except Refusal as error:
         if error.status not in ("timed_out", "not_running", "gone"):
            raise

         found = None

      if found:
         return found

      if time.monotonic() > give_up:
         raise Refusal("not_verified", problem)

      time.sleep(PAUSE)


def press(node):
   code = native.perform(node.element, "AXPress")
   if code not in (native.OK, native.CANNOT_COMPLETE):
      raise Refusal("failed", "Clock did not take a press on " + node.selector() + ".")


def tabs(nodes):
   """World Clock, Alarms, Stopwatch and Timers, whatever the language."""
   found = [node for node in nodes if node.role == "radio" and node.parent.role == "radiogroup"]

   return found if len(found) == 4 else None


def show_timers():
   """Open Clock behind the other apps, on its Timers page."""
   screen.require_access()
   try:
      observe.run("/usr/bin/open", "-g", "-b", CLOCK)
   except observe.Unread as error:
      raise Refusal(error.status, "macOS could not open Clock.") from None

   listed = shown(tabs, OPEN_SECONDS, "Clock did not show its window.")
   if any(node.role == "sheet" for node in controls()):
      raise Refusal("busy", "Clock has an unfinished question or a new timer open. The person can finish or cancel it first.")

   if listed[3].value not in (1, True):
      press(listed[3])

   return shown(lambda nodes: nodes if is_timer_page(nodes) else None, SHOW_SECONDS, "Clock did not show its Timers page.")


def show_picker(nodes):
   """The wheels are on the page while no timer is kept, and in a sheet once there is one."""
   if with_identifier(nodes, PICKER):
      return nodes

   adding = next((node for node in nodes if node.role == "menubutton"), None)
   if adding is None:
      raise Refusal("not_found", "Clock shows no button to add a timer.")

   press(adding)
   first = shown(lambda now: next((node for node in now if node.role == "menuitem"), None), SHOW_SECONDS, "Clock did not show its list of timers.")
   is_preset = re.search(r"\d", first.name) is not None
   if is_preset:
      native.perform(first.parent.element, "AXCancel")
      raise Refusal("not_found", "Clock offers no custom timer.")

   press(first)

   return shown(lambda now: now if with_identifier(now, PICKER) else None, SHOW_SECONDS, "Clock did not show the wheels for a new timer.")


def number(wheel):
   found = re.search(r"\d+", str(native.attribute(wheel.element, "AXValue")))
   if found is None:
      raise Refusal("unavailable", "A wheel in Clock could not be read.")

   return int(found.group())


def turn(wheel, wanted):
   """A wheel moves one step at a time. A step made right after the press still goes to the wheel chosen before."""
   now, ignored = number(wheel), 0
   if now != wanted:
      press(wheel)
      time.sleep(CHOOSE_SECONDS)

   while now != wanted:
      if ignored == STEP_TRIES:
         raise Refusal("failed", "A wheel in Clock did not move, so no timer was started.")

      native.perform(wheel.element, "AXIncrement" if wanted > now else "AXDecrement")
      moved = moved_from(wheel, now)
      ignored = ignored + 1 if moved == now else 0
      now = moved


def set_wheels(wheels, wanted):
   """A step can arrive late, so the wheels count as set only when they still read right after a rest."""
   for _ in range(ROUNDS):
      for wheel, value in zip(wheels, wanted):
         turn(wheel, value)

      time.sleep(REST_SECONDS)
      if [number(wheel) for wheel in wheels] == wanted:
         return

   raise Refusal("failed", "The wheels in Clock did not stay as set, so no timer was started.")


def moved_from(wheel, before):
   give_up = time.monotonic() + STEP_SECONDS
   while time.monotonic() < give_up:
      now = number(wheel)
      if now != before:
         return now

      time.sleep(0.01)

   return before


def parts(seconds):
   return [seconds // 3600, seconds // 60 % 60, seconds % 60]


def prepare(what):
   """The timers that are there already are saved first, so a start that is cut off is not taken for nothing."""
   what["earlier"] = sorted(timers(show_timers()))


def start(what):
   nodes = show_timers()
   try:
      nodes = show_picker(nodes)
      wheels = [node for node in nodes if node.role == "slider" and node.parent.identifier == PICKER]
      if len(wheels) != 3:
         raise Refusal("unavailable", "Clock shows other wheels than hours, minutes and seconds.")

      wanted = parts(what["seconds"])
      set_wheels(wheels, wanted)
   except (Refusal, native.Failure):
      close_sheet()
      raise

   in_sheet = sheet_buttons(nodes)
   press(in_sheet[-1] if in_sheet else with_identifier(nodes, START))
   what["rings_at"] = time.strftime("%H:%M", time.localtime(time.time() + what["seconds"]))
   fresh = shown(lambda now: fresh_timers(what, now), APPEAR_SECONDS, "Clock did not list a new timer.")
   if len(fresh) != 1:
      raise Refusal("not_verified", "More than one new timer appeared in Clock.")

   what["timer"] = fresh.pop()


def fresh_timers(what, nodes):
   return set(timers(nodes)) - set(what["earlier"])


def sheet_buttons(nodes):
   """Cancel and Start above the wheels. The ones below them do nothing while they are in a sheet."""
   title = next((node for node in nodes if node.role == "heading" and any(above.role == "sheet" for above in node.ancestors())), None)

   return [node for node in nodes if node.role == "button" and node.parent is title.parent] if title else []


def close_sheet():
   """Leave no half-made timer behind."""
   try:
      buttons = sheet_buttons(controls())
      if buttons:
         press(buttons[0])
   except Refusal:
      return


def is_counting(timer):
   """Whether what Clock shows for this timer goes on changing."""
   first = None
   give_up = time.monotonic() + COUNT_SECONDS
   while time.monotonic() < give_up:
      try:
         now = timers(controls()).get(timer)
      except Refusal:
         now = None

      if first is not None and now not in (None, first):
         return now

      first = first or now
      time.sleep(0.2)

   return None


def start_timer(minutes, seconds="0", run_id=""):
   length = int(minutes) * 60 + int(seconds)
   if not 0 < length <= LONGEST:
      raise Refusal("refused", "A timer in Clock runs from 1 second to 23 hours, 59 minutes and 59 seconds.")

   hours, whole_minutes, rest = parts(length)
   what = {"seconds": length, "timer": None}
   result = actions.perform("timer", what, "Start a timer for %d:%02d:%02d in Clock" % (hours, whole_minutes, rest), run_id)
   if result["status"] != "done":
      return result

   now = is_counting(what["timer"])
   if now is None:
      return {**result, "status": "not_verified", "reason": "The timer is in Clock, but it was not seen counting."}

   return {**result, "clock_shows": screen.tidy(now), "rings_at": what["rings_at"]}


# The journal's side of a timer


def side(kind, what):
   """A new timer whose start was cut off counts as other, because it may be the person's own."""
   if what["timer"] is None:
      may_be_ours = fresh_timers(what, show_timers()) if "earlier" in what else None
      return "other" if may_be_ours else "before"

   return "after" if what["timer"] in timers(show_timers()) else "before"


def write(kind, what, target):
   if target == "after":
      start(what)
   else:
      stop(what["timer"])


def stop(timer):
   """Cancel exactly this timer. Clock has one Cancel button for the timer it has chosen, so that choice is proven before each press. A press made while the page rearranges itself does nothing."""
   row = shown(lambda nodes: next((node for node in nodes if node.role == "text" and node.identifier == timer), None), SHOW_SECONDS, "Clock no longer lists this timer.")
   press(row)
   for attempt in range(CANCEL_TRIES):
      is_last = attempt == CANCEL_TRIES - 1
      shown(lambda nodes: cancel_button(nodes, timer), SHOW_SECONDS, UNSURE)
      time.sleep(CHOOSE_SECONDS)
      button = cancel_button(controls(), timer)
      if button is None and is_last:
         raise Refusal("not_verified", UNSURE)

      if button is None:
         continue

      press(button)
      try:
         shown(lambda nodes: tabs(nodes) and timer not in timers(nodes), GONE_SECONDS, "Clock still lists the timer.")
         return
      except Refusal:
         if is_last:
            raise


def cancel_button(nodes, timer):
   """The Cancel button, but only while the large clock shows the time left of this timer and of no other."""
   large = next((node.name for node in nodes if node.role == "text" and re.fullmatch(r"\d+(?::\d\d)+", node.name)), None)
   if large is None:
      return None

   left = spoken_numbers(large)
   fitting = [identifier for identifier, words in timers(nodes).items() if spoken_numbers(words)[: len(left)] == left]

   return with_identifier(nodes, STOP) if fitting == [timer] else None


def spoken_numbers(words):
   """04:58 and "4 minutes, 58 seconds, 5 min" both start with 4 and 58. Clock does not say the zeros."""
   return [int(found) for found in re.findall(r"\d+", words) if int(found)]
