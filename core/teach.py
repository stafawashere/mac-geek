"""Watch the person do a task once, turn it into steps they can read, and keep it as their own recipe after a yes."""
import json

import apps
import catalogue
import consent
import drive
import risk
import screen
from store import Refusal, Store

RECIPE_LIMIT = 60
CONTROLS = ("button", "checkbox", "radio", "popup", "menubutton", "tab", "row", "link", "triangle", "switch", "stepper", "slider")
CONTENTS = ("image", "cell", "text")
OPENERS = ("popup", "menubutton", "button", "menuitem")
CHECK = "every step reports what changed, and the first one without proof stops the rest"
TYPED = "Typed letters are never kept, so each place where something was typed is an input."
SCREEN_NAMES = "Names of rows and texts in these steps come from the screen, so they can hold file names or subjects."

RIGHT_CLICK = "A right click was not kept, because replay cannot do one."
DOUBLE_CLICK = "A double click was not kept, because replay cannot do one."
DRAG = "Something was dragged, and drags are not kept."
ELSEWHERE = "A click in another app or a system panel was not kept."
CAME_BACK = "The last click, back in the app that runs Claude, was not kept."
UNNAMED = "A click landed on something without a name."
HIDDEN = "A click landed on a row named by the text in a field, which is never read."
SLIDER = "A slider was moved, and replay cannot set it."
NOT_OPENED = "A menu item was chosen from a menu that replay cannot open."
UNPRESSABLE = "A menu item was chosen that replay cannot press."
MENU_KEYS = "A menu was worked with the keyboard, which cannot be kept."
NO_CURSOR = "A text field was clicked before a key press, and replay cannot put the cursor there."
NOT_KEPT = {
   "right_click": RIGHT_CLICK,
   "drag": DRAG,
   "elsewhere": ELSEWHERE,
   "unread": "A click or key press could not be read, so it was not kept.",
   "missed": "macOS paused the watching, so some of what was done may be missing.",
   "password": "A password field had the keyboard. Nothing typed or pressed there was kept.",
   "unnamed_key": "A key press had no name that replay could use.",
}


def draft():
   return Store("draft.json", dict)


def clear():
   """Delete the taught recipes and the draft, and return how many recipes there were."""
   count = 0
   for saved in (catalogue.taught(), draft()):
      kept = saved.load()
      if kept:
         with saved.locked():
            saved.remove()

         count += len(kept) if saved.name == "recipes.json" else 0

   return count


# From events to steps


def selector_of(row):
   """The role and the name see gives this control. The name is None when it has none."""
   role = screen.short_role(row["role"], row["subrole"])
   name = screen.tidy(row["name"])

   return role, role + ":" + name if name else None


def windows_above(chain):
   """The window or sheet a control was in. A document's window changes its name, so only sheets are kept."""
   roles = [screen.short_role(row["role"], row["subrole"]) for row in chain]

   return "sheet" if "sheet" in roles else None


def menu_path(chain):
   titles = [row["name"] for row in chain if row["role"] in ("AXMenuItem", "AXMenuBarItem")]

   return " > ".join(title.replace(">", drive.KEPT_ARROW) for title in titles[::-1])


def press(app, control, chain):
   place = {"within": "sheet"} if windows_above(chain) else {}

   return {"do": "press", "app": app, "control": control, **place}


def pressed(app, chain):
   """A press of the control the click meant. A control is never passed over for one above it."""
   content = None
   for row in chain:
      role, control = selector_of(row)
      if role in CONTENTS:
         content = content or control
      elif role in CONTROLS:
         if row.get("unread"):
            return HIDDEN

         if role == "slider":
            return SLIDER

         return press(app, control, chain) if control else UNNAMED

   return press(app, content, chain) if content else UNNAMED


def menu_choice(app, item, chain, earlier):
   """An item of a menu outside the menu bar, kept only when the step before opens that menu."""
   control = selector_of(item)[1]
   if not control:
      return UNNAMED

   if item.get("dead"):
      return UNPRESSABLE

   is_opened = isinstance(earlier, dict) and earlier.get("control", "").partition(":")[0] in OPENERS

   return press(app, control, chain) if is_opened else NOT_OPENED


def field_click(app, chain, later):
   """A click on a field is covered by the typing that follows it. A row around it may still need the click."""
   field = selector_of(chain[0])
   kinds = []
   for event in later:
      if event["kind"] in ("click", "right_click"):
         break

      is_typed_there = event["kind"] == "typing" and selector_of(event["chain"][0]) == field
      if is_typed_there:
         return None

      kinds.append(event["kind"])

   if any(selector_of(row)[0] == "row" for row in chain):
      return pressed(app, chain)

   return NO_CURSOR if "keys" in kinds else None


def click_step(event, app, earlier, later):
   chain = event["chain"]
   top = chain[0]["role"]
   if any(row["role"] == "AXMenuBarItem" for row in chain):
      if top == "AXMenuItem":
         return {"do": "choose_menu", "app": app, "path": menu_path(chain)}

      is_typed_into = bool(later) and later[0]["kind"] == "keys"
      return MENU_KEYS if is_typed_into else None

   if top in ("AXWindow", "AXMenu"):
      return None

   item = next((row for row in chain if row["role"] == "AXMenuItem"), None)
   if item:
      return menu_choice(app, item, chain, earlier)

   if selector_of(chain[0])[0] in screen.TEXT_FIELDS:
      return field_click(app, chain, later)

   return pressed(app, chain)


def step_of(event, app, inputs, earlier=None, later=()):
   """One step for one event, a sentence about why there is none, or None when nothing is missing."""
   kind = event["kind"]
   if kind in NOT_KEPT:
      return NOT_KEPT[kind]

   if kind == "keys":
      return {"do": "press", "app": app, "control": "key:" + event["keys"]}

   if kind == "click":
      return click_step(event, app, earlier, later)

   chain = event["chain"]
   role, control = selector_of(chain[0])
   if role not in screen.TEXT_FIELDS:
      return "Something was typed outside a text field."

   name = "text_" + "abcdefghijklmnopqrstuvwxyz"[len(inputs) % 26]
   inputs[name] = {"kind": "text", "lines": True}
   place = {"within": "sheet"} if windows_above(chain) else {}

   return {"do": "type_text", "app": app, "control": control or role, **place, "text": "{" + name + "}"}


def steps_from(events, app):
   inputs, done = {}, []
   for number, event in enumerate(events):
      is_double = event.get("clicks", 1) > 1
      takes_back = is_double or event["kind"] == "drag"
      if takes_back and done and done[-1][0] == "click":
         done.pop()

      if is_double:
         found = DOUBLE_CLICK
      else:
         earlier = done[-1][1] if done else None
         found = step_of(event, app, inputs, earlier, events[number + 1:])

      done.append((event["kind"], found))

   steps = [found for _, found in done if isinstance(found, dict)]
   unclear = list(dict.fromkeys(found for _, found in done if isinstance(found, str)))

   return steps, inputs, unclear


def before_return(events, host):
   """The events without the last clicks back into the app that runs Claude, which are no part of the task."""
   end = len(events)
   while end and events[end - 1]["kind"] == "elsewhere" and events[end - 1]["process"] in host:
      end -= 1

   return events[:end]


# Operations


def watch(app, seconds):
   import companion

   found = apps.drivable(apps.find(app))
   seconds = int(seconds or 30)
   answer = companion.call("watch", found.process, seconds, seconds=seconds + companion.CALL_SECONDS)
   events = answer["steps"]
   kept = before_return(events, apps.ancestors())
   steps, inputs, unclear = steps_from(kept, found.name)
   came_back = [CAME_BACK] if len(kept) < len(events) else []

   saved = draft()
   with saved.locked():
      saved.save({"steps": steps, "inputs": inputs, "unclear": unclear} if steps else {})

   if not steps:
      seen = "Nothing that was done in " + found.name + " could be kept." if unclear else "No click, shortcut or typing in " + found.name + " was seen in that time."
      return {"status": "nothing_seen", "reason": seen, "unclear": unclear + came_back}

   result = {"status": "ok", "app": found.name, "steps": shown_steps(steps), "inputs": sorted(inputs), "next": "Read the steps to the person. Then use teach do=save name= title= to keep them."}
   result["note"] = " ".join(([TYPED] if inputs else []) + [SCREEN_NAMES])
   if unclear or came_back:
      result["unclear"] = unclear + came_back

   if unclear:
      result["next"] = "Tell the person what could not be kept. It cannot be saved as watched, so watch again without that, or use teach do=save with steps=."

   return result


def shown_steps(steps):
   return [drive.told(step) for step in steps]


def save(name, title, words, steps, confirm):
   if not (name and title):
      raise Refusal("refused", "Use: teach do=save name= title= words=(optional) steps=(optional)")

   if name in catalogue.shipped():
      raise Refusal("conflict", "mac-geek already has a recipe called " + name + ". Choose another name.")

   recipe = build(title, words or title, steps)
   wrong = catalogue.faults(name, recipe, is_own=True)
   if wrong:
      raise Refusal("refused", "This cannot be kept as a recipe, because " + "; ".join(wrong[:3]) + ".")

   filler = {key: "x" for key in recipe["inputs"]}
   drive.check_steps([catalogue.fill(step, filler) for step in recipe["steps"]])
   is_new = name not in (catalogue.taught().load() or {})
   plan = {"name": name, "recipe": recipe}
   if not confirm:
      return consent.preview("teach", plan, recipe=name, title=title, will=shown_steps(recipe["steps"]), inputs=sorted(recipe["inputs"]), risk=recipe["risk"], replaces=not is_new, note=SCREEN_NAMES)

   consent.spend("teach", plan, confirm)
   saved = catalogue.taught()
   with saved.locked():
      kept = saved.load() or {}
      if name not in kept and len(kept) >= RECIPE_LIMIT:
         raise Refusal("full", "There is room for %d taught recipes. Delete one first." % RECIPE_LIMIT)

      kept[name] = recipe
      saved.save(kept)

   return {"status": "done", "recipe": name, "run": "run_recipe recipe=" + name}


def build(title, words, steps):
   kept = draft().load()
   if steps is None and not kept:
      raise Refusal("not_found", "Nothing was watched yet. Use teach do=watch app=NAME first, or give steps=.")

   left_out = kept.get("unclear") if kept and steps is None else None
   if left_out:
      raise Refusal("refused", "This cannot be kept as it was watched. " + " ".join(left_out[:3]) + " Watch again without that, or give steps= with what to keep.")

   inputs = dict(kept["inputs"]) if kept else {}
   if steps is None:
      steps = kept["steps"]
   else:
      steps = parsed(steps)
      used = set(catalogue.HOLE.findall(json.dumps(steps)))
      inputs = {name: inputs.get(name, {"kind": "text", "lines": True}) for name in used}

   level = risk.highest(drive.weigh(steps))

   return {
      "title": title, "words": words, "inputs": inputs, "steps": steps, "check": CHECK, "undo": "undo with undo_all, for the steps that can be undone",
      "risk": level, "needs": ["accessibility"], "tested": None,
   }


def parsed(steps):
   try:
      listed = json.loads(steps)
   except ValueError:
      listed = None

   is_list = isinstance(listed, list) and bool(listed) and all(isinstance(step, dict) and step.get("do") in drive.STEPS for step in listed)
   if not is_list:
      raise Refusal("refused", "steps must be a JSON list like the one batch takes.")

   return listed


def show(name):
   kept = catalogue.taught().load() or {}
   if name is None:
      return {"status": "ok", "recipes": [{"recipe": key, "title": row.get("title")} for key, row in kept.items()]}

   if name not in kept:
      raise Refusal("not_found", "There is no taught recipe called " + name + ".")

   return {"status": "ok", "recipe": name, **{field: kept[name][field] for field in ("title", "inputs", "risk", "tested")}, "steps": shown_steps(kept[name]["steps"])}


def delete(name, confirm):
   found = show(name) if name else None
   if not found:
      raise Refusal("refused", "Use: teach do=delete name=")

   plan = {"delete": name, "steps": found["steps"]}
   if not confirm:
      return consent.preview("teach", plan, risk=risk.IRREVERSIBLE, will=["Delete the taught recipe " + name])

   consent.spend("teach", plan, confirm)
   saved = catalogue.taught()
   with saved.locked():
      kept = saved.load() or {}
      kept.pop(name, None)
      saved.save(kept)

   return {"status": "done", "deleted": name}


def learned(do, name, inputs, expect, confirm):
   import learn

   if do in ("on", "off"):
      return learn.switch(do == "on")

   if do == "ideas":
      return learn.ideas()

   if not name:
      raise Refusal("refused", "Use: teach do=" + do + " name=")

   if do == "prove":
      return learn.prove(name, inputs, expect)

   return learn.export(name) if do == "export" else learn.set_retired(name, do == "retire")


def teach(do, name=None, app=None, seconds=None, title=None, words=None, steps=None, recipes=None, code=None, inputs=None, expect=None, confirm=None):
   if do in ("ideas", "prove", "retire", "restore", "export", "on", "off"):
      return learned(do, name, inputs, expect, confirm)
   if do == "watch":
      if not app:
         raise Refusal("refused", "Use: teach do=watch app=NAME seconds=(5 to 300, optional)")

      return watch(app, seconds)

   import learn

   if do == "save":
      if code is not None:
         return learn.save_script(title, words, code, inputs, confirm)

      if recipes is not None:
         return learn.save_chain(recipes)

      is_search_words = name in catalogue.shipped() and words and title is None and steps is None
      if is_search_words:
         return learn.save_words(name, words, confirm)

      return save(name, title, words, steps, confirm)

   if do == "delete":
      return learn.delete(name, confirm) if name in learn.state()["items"] else delete(name, confirm)

   return show(name) if name else {**show(None), **learn.show()}
