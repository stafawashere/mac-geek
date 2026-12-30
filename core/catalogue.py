"""Ready-made tasks kept as data. Every plan is worked out before anything happens, and what needs a yes is shown first."""
import collections
import functools
import json
import math
import os
import re
import actions
import consent
import drive
import risk
from store import Refusal, Store, is_readable

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "recipes")
FIELDS = {"title", "words", "inputs", "steps", "check", "undo", "risk", "needs", "tested"}
NEEDS = ("accessibility", "screen", "helper", "files", "automation")
INPUT_KINDS = ("path", "text", "app", "number", "choice", "when", "layout", "names")
SELECTORS = ("control", "within", "path", "until", "window")
SHOWN = 5
UNKNOWN_SHOWN = 5
NAME = re.compile(r"[a-z][a-z0-9-]{1,39}")
HOLE = re.compile(r"\{([a-z_]+)\}")
DELETING = frozenset("delete remove erase trash clear discard rid".split())
# A recipe that fills the Trash is only offered when the request is about getting rid of something
CLEARING_OUT = DELETING | frozenset("empty deleting deleted removing removed trashing trashed clearing away bin toss throw dump clean cleaning cleanup tidy purge wipe free go".split())
NEVER_DELETED = frozenset("note notes reminder reminders".split())
FILE_WORDS = frozenset("file files folder folders download downloads desktop screenshot screenshots document documents duplicate duplicates".split())
UNDOING = frozenset("undo undone undid revert".split())
PUTTING_BACK = frozenset("everything all it that".split())
TO_UNDO = "No recipe. Use undo when=this-session, today, yesterday or last-hour. It lists what mac-geek changed and puts nothing back before a yes."
TRASH_STAYS = "mac-geek never empties the Trash. The person can do that in Finder."
NO_RECIPE = "No recipe fits those words. Do it yourself in the app: open_app, see, press. When it worked, offer to keep it with teach."
PLAIN = frozenset("a again am an any did get go got have make there thing things and are at by can do does for from how i in into is it its mac me my no not of on or please so the this to up what where which why with working you".split())
GOOD = (*drive.GOOD, "partial", "applied", "already_set")
UNCHANGED = ("already_open", "already_there", "already_set")
# Too common to say what a request is about. A recipe that shares only these with a longer request is not offered.
GENERAL = ("all", "computer", "off", "pause", "put", "turn", "using")
# A recipe that fits less than half as well as the best one is noise
LEAST_SHARE = 0.5
FAN_WORDS = frozenset("fan fans cool cooler cooling hot heat heating overheating warm temperature loud noise noisy quiet quieter blast".split())
# Apps with recipes of their own, which are only offered when the request names them
NAMED = ("spotify",)

Action = collections.namedtuple("Action", "fields plan act")
Plan = collections.namedtuple("Plan", "level lines details asks", defaults=(None, False))


# What a step can do. Each one has a plan, which touches nothing, and an act, which gets what the plan found.


def read_only(run):
   return lambda fields: (Plan(risk.READ, []), fields), lambda details, run_id: run(**details)


def plan_files(fields):
   import files

   fields = dict(fields)
   action = fields.pop("action")
   rows = files.PLANS[action](**fields)
   shown = files.listing(rows)
   is_big = len(rows) > 1 or action.startswith("trash")

   return Plan(risk.REVERSIBLE, [shown], None, is_big), {"action": action, "rows": rows}


def change_files(details, run_id):
   import files

   return files.carry_out(details["action"], details["rows"], run_id)


def read_files(read, **fields):
   import files

   return files.READS[read](**fields)


def make_file(details, run_id):
   import files

   return files.make(run_id=run_id, **details)


def make_folder(details, run_id):
   import files

   return files.new_folder(run_id=run_id, **details)


def simple(line, level=risk.REVERSIBLE):
   """A plan that only has to say in words what will happen."""
   return lambda fields: (Plan(level, [line.format_map(collections.defaultdict(str, fields))]), fields)


def in_app(line, name_of_pack):
   """A plan for something an app does, which first finds out whether macOS will ask the person."""

   def plan(fields):
      import packs

      pack, verb = name_of_pack(packs, fields)
      is_final = fields.get("act") in packs.FINAL_ACTS
      level = risk.IRREVERSIBLE if is_final else risk.READ if "read" in fields else risk.REVERSIBLE
      lines = [line.format_map(collections.defaultdict(str, fields)) + "".join(" " + screen_text(value) for value in fields.get("arguments", []))]
      permission = packs.prepare(pack, verb, can_open=not is_final)
      is_new = permission == "not_asked"
      if permission == "not_running" and is_final:
         lines.insert(0, packs.app_of(pack, verb)[0] + " will open. macOS may ask the person whether Claude may control it. Only the person answers that.")

      if is_new:
         lines.insert(0, "macOS will ask the person whether Claude may control " + packs.app_of(pack, verb)[0] + ". Only the person answers that.")

      return Plan(level, lines, None, is_new), fields

   return plan


def screen_text(value):
   import screen

   return screen.tidy(value, 300)


def ask_app(details, run_id):
   import packs

   return packs.read(details["read"], *details.get("arguments", []))


def act_in_app(details, run_id):
   import packs

   return packs.act(details["act"], *details.get("arguments", []))


def set_value(details, run_id):
   import packs

   return packs.set_value(details["value"], details["to"], run_id)


def make_item(details, run_id):
   import packs

   return packs.make_item(details["item"], *details["arguments"], run_id=run_id)


def edit_item(details, run_id):
   import packs

   return packs.edit_item(details["edit"], *details["arguments"], run_id=run_id)


def plan_setting(fields):
   import change

   found = change.preview(**fields)
   if found["status"] != "ok":
      raise Refusal(found["status"], "macOS did not let mac-geek read that setting, or an organisation manages it.")

   line = "Change %s from %s to %s. %s %s" % (fields["setting"], found["current"], fields["value"], found["tradeoff"], found["takes_effect"])

   return Plan(risk.REVERSIBLE, [line], None, not found["already_set"]), {**fields, "expect": found["current"]}


def set_setting(details, run_id):
   import change

   if details["expect"] == details["value"]:
      return {"status": "already_set", "setting": details["setting"]}

   result = change.apply(**details)
   if result["status"] == "applied":
      result["undo"] = "undo change=" + result["change"]

   return result


def plan_startup(fields):
   import startup_items

   what = startup_items.plan(**fields)

   return Plan(risk.REVERSIBLE, [startup_items.line(what)], None, what["before"] != what["after"]), {"what": what}


def switch_startup(details, run_id):
   import startup_items

   return startup_items.switch(run_id=run_id, **details)


def plan_quit(fields):
   import tasks

   found = tasks.quit_plan(fields["app"])
   is_forced = fields.get("force") is True
   line = "Quit " + found["app"] + (" at once. Unsaved work in it is lost." if is_forced else "")

   return Plan(risk.IRREVERSIBLE if is_forced else risk.REVERSIBLE, [line]), {"plan": found, "by_force": is_forced}


def plan_hide(fields):
   import tasks

   if "keep" in fields:
      plans = tasks.others(fields["keep"])
   else:
      plans = [tasks.hidden_plan(fields["app"], fields.get("hidden", True))]

   return Plan(risk.REVERSIBLE, [("Hide " if plan["after"] else "Show ") + plan["app"] for plan in plans]), {"plans": plans}


def plan_queue(fields):
   import tasks

   waiting = tasks.print_queue()["waiting"]
   if not waiting:
      raise Refusal("nothing_to_do", "Nothing is waiting to print.")

   return Plan(risk.IRREVERSIBLE, ["Cancel " + job for job in waiting]), {"waiting": waiting}


def plan_removal(fields):
   import files
   import tasks

   rows, notes = tasks.removal(fields["app"])

   return Plan(risk.REVERSIBLE, [{**files.listing(rows), **notes}], None, True), {"action": "trash", "rows": rows}


def plan_fans(fields):
   import fans

   what = fans.plan_of(**fields)

   return Plan(risk.REVERSIBLE, [fans.line(what), "Held now by " + what["held_before_by"] + "."], None, True), {"what": what}


def set_fans(details, run_id):
   import fans

   return fans.carry_out(details["what"], run_id)


def fans_automatic(details, run_id):
   import fans

   return fans.fans_automatic()


def plan_reset(fields):
   import appsettings

   found = appsettings.plan(fields["app"])

   return Plan(risk.REVERSIBLE, found.pop("lines"), None, True), found


def reset_settings(details, run_id):
   import appsettings

   return appsettings.reset(run_id=run_id, **details)


def plan_headphones(fields):
   from readings import audio

   where, device = audio.waiting()

   return Plan(risk.REVERSIBLE, ["Sound goes to " + where + " while " + device + " is connected. Send the sound to " + device + "."], None, True), {"direction": "output", "device": device}


def plan_speed(fields):
   import tasks

   line = "Download from Apple and upload to Apple for about %d seconds. On a fast line that is several hundred MB, so not on a phone's connection." % tasks.SPEED_SECONDS

   return Plan(risk.READ, [line], None, True), fields


def plan_timer(fields):
   minutes, seconds = int(fields["minutes"]), int(fields["seconds"])

   return Plan(risk.REVERSIBLE, ["Start a timer in Clock for %d minutes and %d seconds" % (minutes, seconds)]), fields


def set_timer(details, run_id):
   import clock

   return clock.start_timer(run_id=run_id, **details)


def task(name):
   def act(details, run_id):
      import inspect
      import tasks

      function = getattr(tasks, name)
      takes_run = "run_id" in inspect.signature(function).parameters

      return function(**details, **({"run_id": run_id} if takes_run else {}))

   return act


def diagnose(**fields):
   import diagnose as module

   return module.diagnose(**fields)


def observe_kind(kind):
   import observe

   return observe.observe(kind)


def coverage():
   import coverage as module

   return module.read()


ACTIONS = {
   "read_files": Action(("read", "path", "archive", "first", "second", "name", "larger_mb", "days", "group", "sort"), *read_only(read_files)),
   "change_files": Action(("action", "source", "target", "name", "by", "find", "replace", "days", "group", "layout", "names", "digits"), plan_files, change_files),
   "make_file": Action(("maker", "source", "extra", "target"), simple("Make a new file from {source}"), make_file),
   "new_folder": Action(("path",), simple("Make the folder {path}"), make_folder),
   "ask_app": Action(("read", "arguments"), in_app("Read {read}", lambda packs, fields: packs.READS[fields["read"]][:2]), ask_app),
   "act_in_app": Action(("act", "arguments"), in_app("{act}:", lambda packs, fields: packs.ACTS[fields["act"]]), act_in_app),
   "set_value": Action(("value", "to"), in_app("Set {value} to {to}", lambda packs, fields: packs.VALUES[fields["value"]]), set_value),
   "make_item": Action(("item", "arguments"), in_app("Make a {item}:", lambda packs, fields: (packs.ITEMS[fields["item"]], "")), make_item),
   "edit_item": Action(("edit", "arguments"), in_app("{edit} in the app:", lambda packs, fields: (packs.EDITS[fields["edit"]], "")), edit_item),
   "setting": Action(("setting", "value"), plan_setting, set_setting),
   "startup_item": Action(("name", "value"), plan_startup, switch_startup),
   "diagnose": Action(("area", "depth", "app"), *read_only(diagnose)),
   "observe": Action(("kind",), *read_only(observe_kind)),
   "coverage": Action((), *read_only(coverage)),
   "quit_app": Action(("app", "force"), plan_quit, task("quit_app")),
   "hide_apps": Action(("app", "keep", "hidden"), plan_hide, task("hide_all")),
   "list_apps": Action((), lambda fields: (Plan(risk.READ, []), fields), task("open_apps")),
   "stay_awake": Action(("minutes",), simple("Keep the Mac awake for {minutes} minutes"), task("stay_awake")),
   "screenshot": Action(("folder",), simple("Save a picture of the whole screen in {folder}"), task("screenshot")),
   "picture_words": Action(("path",), lambda fields: (Plan(risk.READ, []), fields), task("picture_words")),
   "sleep_display": Action((), simple("Turn off the screen"), task("lock_screen")),
   "list_sound_devices": Action((), lambda fields: (Plan(risk.READ, []), fields), task("list_sound_devices")),
   "set_sound_device": Action(("direction", "device"), simple("Use {device} for sound {direction}"), task("set_sound_device")),
   "use_headphones": Action((), plan_headphones, task("set_sound_device")),
   "set_timer": Action(("minutes", "seconds"), plan_timer, set_timer),
   "settings_list": Action(("page",), lambda fields: (Plan(risk.READ, []), fields), task("settings_list")),
   "open_page": Action(("page",), simple("Open the {page} page of System Settings"), task("open_page")),
   "show_disk_map": Action(("folder",), simple("Open a map of {folder} in Mac Geek Disk"), task("show_disk_map")),
   "show_disk_plan": Action(("folder", "layout"), simple("Open a map of {folder} with the planned layout in Mac Geek Disk"), task("show_disk_plan")),
   "forget_names": Action((), simple("Forget the web addresses macOS looked up"), task("forget_names")),
   "fresh_previews": Action((), simple("Restart the previews in Finder"), task("fresh_previews")),
   "system_extensions": Action((), lambda fields: (Plan(risk.READ, []), fields), task("system_extensions")),
   "internet_speed": Action((), plan_speed, task("internet_speed")),
   "print_queue": Action((), lambda fields: (Plan(risk.READ, []), fields), task("print_queue")),
   "clear_print_queue": Action((), plan_queue, task("clear_queue")),
   "set_fans": Action(("preset", "percent", "rpm", "curve", "fan", "minutes"), plan_fans, set_fans),
   "fans_automatic": Action((), simple("Let macOS control the fans again"), fans_automatic),
   "remove_app": Action(("app",), plan_removal, change_files),
   "reset_settings": Action(("app",), plan_reset, reset_settings),
}
LEAST_RISK = {"clear_print_queue": risk.IRREVERSIBLE, **{name: risk.READ for name in ("read_files", "ask_app", "diagnose", "observe", "coverage", "list_apps", "picture_words", "print_queue", "system_extensions", "internet_speed", "list_sound_devices", "settings_list")}}


# Loading and checking


def shipped():
   return json.loads(read_folder(FOLDER))


@functools.lru_cache(maxsize=1)
def read_folder(folder):
   found = {}
   for name in sorted(os.listdir(folder)):
      if name.endswith(".json"):
         with open(os.path.join(folder, name), encoding="utf-8") as saved:
            found.update(json.load(saved))

   return json.dumps(found)


def taught():
   return Store("recipes.json", dict)


def own():
   """The person's own recipes. One that no longer passes the checks is left out and named by doctor."""
   return {name: recipe for name, recipe in (taught().load() or {}).items() if not faults(name, recipe, is_own=True)}


def everything():
   import learn

   kept = learn.usable()
   mine = {name: recipe for name, recipe in own().items() if name not in kept["retired"]}

   return {**learn.recipes(kept), **mine, **shipped()}


def faults(name, recipe, is_own=False):
   """Everything wrong with a recipe, in words."""
   has_fields = isinstance(recipe, dict) and set(recipe) == FIELDS
   if not (NAME.fullmatch(str(name)) and has_fields):
      return ["it needs a plain name and exactly these fields: " + ", ".join(sorted(FIELDS))]

   found = [field + " must be text" for field in ("title", "words", "check", "undo") if not (isinstance(recipe[field], str) and recipe[field].strip())]
   is_shaped = isinstance(recipe["inputs"], dict) and isinstance(recipe["steps"], list) and recipe["steps"] and all(isinstance(step, dict) for step in recipe["steps"])
   if not is_shaped:
      return found + ["inputs must be a table and steps a list"]

   if recipe["risk"] not in risk.ORDER:
      found.append("risk must be one of " + ", ".join(risk.ORDER))

   if not (isinstance(recipe["needs"], list) and set(recipe["needs"]) <= set(NEEDS)):
      found.append("needs must only hold " + ", ".join(NEEDS))

   if not (recipe["tested"] is None or re.fullmatch(r"\d+(\.\d+)*", str(recipe["tested"]))):
      found.append("tested must be a macOS version or null")

   used = set(HOLE.findall(json.dumps(recipe["steps"])))
   if used != set(recipe["inputs"]):
      found.append("inputs and the places they are used differ: " + ", ".join(sorted(used ^ set(recipe["inputs"]))))

   for key, wanted in recipe["inputs"].items():
      if not is_input(wanted):
         found.append("input " + key + " is not described well")

   for number, step in enumerate(recipe["steps"], 1):
      found += ["step %d %s" % (number, fault) for fault in step_faults(step, is_own)]

   return found


def is_input(wanted):
   has_kind = isinstance(wanted, dict) and wanted.get("kind") in INPUT_KINDS and set(wanted) <= {"kind", "about", "values", "least", "most", "default", "optional", "lines"}
   if not has_kind:
      return False

   has_values = wanted["kind"] != "choice" or (isinstance(wanted.get("values"), list) and bool(wanted["values"]))
   has_limits = wanted["kind"] != "number" or all(isinstance(wanted.get(edge), int) for edge in ("least", "most"))

   return has_values and has_limits


def step_faults(step, is_own):
   name = step.get("do")
   if name in drive.STEPS:
      import registry

      allowed = {*registry.OPERATIONS[name]["properties"](), "do", "as", "ask"} - {"confirm"}
   elif name in ACTIONS and not is_own:
      allowed = {*ACTIONS[name].fields, "do"}
   else:
      return ["has an unknown do"]

   extra = set(step) - allowed

   return ["has unknown fields: " + ", ".join(sorted(extra))] if extra else []


# Inputs


def checked(recipe, given):
   if not isinstance(given, dict):
      raise Refusal("refused", "inputs must be JSON, such as {\"folder\":\"~/Downloads\"}.")

   wanted = recipe["inputs"]
   unknown = set(given) - set(wanted)
   missing = [name for name, details in wanted.items() if name not in given and "default" not in details and not details.get("optional")]
   if unknown or missing:
      raise Refusal("refused", "This recipe takes: " + (", ".join(name + " (" + told(details) + ")" for name, details in wanted.items()) or "no inputs") + ".")

   values = {}
   for name, details in wanted.items():
      if name in given or "default" in details:
         values[name] = one_input(name, details, given.get(name, details.get("default")))

   return values


def told(details):
   words = {"choice": "|".join(map(str, details.get("values", ()))), "number": "%s to %s" % (details.get("least"), details.get("most")), "when": "YYYY-MM-DD HH:MM", "path": "full path", "layout": "JSON such as {\"Reports\":[\"a.txt\",\"b.txt\"]}", "names": "JSON such as [\"a.txt\",\"Old/b.txt\"], in that folder"}
   shown = words.get(details["kind"], details["kind"])

   return shown + (", optional" if "default" in details or details.get("optional") else "")


def is_listed_name(value):
   return isinstance(value, str) and value.strip() != "" and is_readable(value) and len(value) <= 1000


def is_names(value):
   return isinstance(value, list) and bool(value) and all(map(is_listed_name, value))


def is_layout(value):
   if not isinstance(value, dict) or not value:
      return False

   return all(is_listed_name(name) and is_names(listed) for name, listed in value.items())


SHAPES = {"layout": is_layout, "names": is_names}


def one_input(name, details, value):
   kind = details["kind"]
   if kind in SHAPES:
      if not SHAPES[kind](value):
         raise Refusal("refused", name + " must be " + told(details) + ".")

      return value

   text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
   flat = text.replace("\n", " ") if details.get("lines") else text
   is_plain = flat.strip() != "" and is_readable(flat) and len(text) <= 4000
   is_fitting = is_plain
   if is_plain and kind == "choice":
      is_fitting = text in map(str, details["values"])
   elif is_plain and kind == "number":
      is_fitting = re.fullmatch(r"-?[0-9]{1,6}", text) is not None and details["least"] <= int(text) <= details["most"]
   elif is_plain and kind == "when":
      return moment(name, text)
   elif is_plain and kind == "path":
      is_fitting = text.startswith(("/", "~/")) or text == "~"

   if not is_fitting:
      raise Refusal("refused", name + " must be " + told(details) + ".")

   return os.path.expanduser(text) if kind == "path" else text


def moment(name, text):
   import datetime

   is_whole_day = re.fullmatch(r"\d{4}-\d\d-\d\d", text) is not None
   try:
      found = datetime.datetime.strptime(text + " 00:00" if is_whole_day else text, "%Y-%m-%d %H:%M")
   except ValueError:
      raise Refusal("refused", name + " must be written as YYYY-MM-DD HH:MM.") from None

   return [found.year, found.month, found.day, found.hour, found.minute]


def filled(value, values, is_selector=False):
   """Put the inputs into one field. None means an optional input was left out."""
   if isinstance(value, list):
      parts = []
      for item in value:
         found = filled(item, values, is_selector)
         parts += found if isinstance(found, list) else [] if found is None else [found]

      return parts

   if not isinstance(value, str):
      return value

   holes = HOLE.findall(value)
   if any(name not in values for name in holes):
      return None

   if value == "{" + "".join(holes) + "}" and not is_selector:
      return values[holes[0]]

   return HOLE.sub(lambda found: str(values[found.group(1)]).replace(">", drive.KEPT_ARROW if is_selector else ">"), value)


def fill(step, values):
   found = {}
   for name, value in step.items():
      is_selector = step["do"] in drive.STEPS and name in SELECTORS
      put = value if name == "do" else filled(value, values, is_selector)
      if put is not None:
         found[name] = put

   return found


# Finding


def stem(word):
   for ending in ("ing", "es", "ed", "s", "e"):
      if word.endswith(ending) and len(word) - len(ending) >= (4 if ending == "e" else 3):
         short = word[: -len(ending)]
         is_doubled = ending in ("ing", "ed") and short[-1] == short[-2] and short[-1] not in "lsz"

         return short[:-1] if is_doubled else short

   return word


def stems(text):
   return {stem(word) for word in re.findall(r"[a-z0-9]+", text.casefold()) if word not in PLAIN}


def find_recipe(words):
   """The few recipes whose name, title or keywords share the most with the request."""
   words = re.sub(r"\b(?:log|sign)(?:ging|ing)? in\b", "login", words.casefold())
   said = set(re.findall(r"[a-z0-9]+", words))
   is_deleting = bool(said & DELETING) and bool(said & NEVER_DELETED) and not said & FILE_WORDS
   if is_deleting:
      return {"status": "not_found", "reason": "mac-geek does not delete reminders, lists or notes. The person can do that in the app, or undo the change that made one."}

   asks_what_was_done = "you" in said and bool(said & {"changed", "did"})
   is_putting_back = {"put", "back"} <= said and bool(said & PUTTING_BACK)
   if said & UNDOING or asks_what_was_done or is_putting_back:
      return {"status": "not_found", "reason": TO_UNDO}

   is_emptying = bool(said & {"empty", "emptying"}) and bool(said & {"trash", "bin"}) and not said & FILE_WORDS
   if is_emptying:
      return {"status": "not_found", "reason": TRASH_STAYS}

   wanted = stems(words)
   import learn

   mine = own()
   kept = learn.usable()
   added = learn.extra_words(kept)
   listed = everything()
   strong = {name: stems(name.replace("-", " ") + " " + recipe["title"] + " " + added.get(name, "")) for name, recipe in listed.items()}
   weak = {name: stems(recipe["words"]) - strong[name] for name, recipe in listed.items()}
   uses = collections.Counter(word for name in listed for word in strong[name] | weak[name])
   worth = {word: math.log(1 + len(listed) / uses[word]) for word in wanted if uses[word]}
   general = stems(" ".join(GENERAL))
   is_specific = bool(wanted - general)
   scored = []
   for name in listed:
      is_only_general = is_specific and not wanted & (strong[name] | weak[name]) - general
      is_other_app = any(app in strong[name] and app not in wanted for app in NAMED)
      is_unasked_trash = name.startswith("trash-") and name not in mine and not said & CLEARING_OUT
      is_unasked_fan = "fans" in name.split("-") and name not in mine and not said & FAN_WORDS
      if is_only_general or is_other_app or is_unasked_trash or is_unasked_fan:
         continue

      score = 3 * sum(worth[word] for word in wanted & strong[name]) + 2.5 * sum(worth[word] for word in wanted & weak[name])
      # Words the person agreed to add win over the same words in a shipped recipe
      score += sum(worth[word] for word in wanted & stems(added.get(name, "")) if word in worth)
      # "programs running" asks for a list and "run a program" for an action, though the stems are the same
      if score:
         score += 0.1 * len(said & set(listed[name]["words"].casefold().split()))
         scored.append((0.05 * len(strong[name] - wanted) - score, name))

   best = min(scored, default=(0, ""))[0]
   scored = [row for row in scored if row[0] <= best * LEAST_SHARE]
   rows = [summary(name, listed[name], name in mine) for _, name in sorted(scored)[:SHOWN]]
   for row in rows:
      if row["recipe"] in kept["items"]:
         row["learned"] = True

   if not rows:
      return {"status": "not_found", "reason": NO_RECIPE}

   result = {"status": "ok", "recipes": rows, "left_out": max(0, len(scored) - SHOWN)}
   unknown = [word for word in dict.fromkeys(re.findall(r"[a-z0-9]+", words.casefold())) if word not in PLAIN and not uses[stem(word)]]
   if unknown:
      result.update(unknown_words=unknown[:UNKNOWN_SHOWN], note="No recipe knows the unknown words. Check that a title does what was asked before running it.")

   return result


def summary(name, recipe, is_own):
   found = {"recipe": name, "title": recipe["title"], "inputs": {key: told(details) for key, details in recipe["inputs"].items()}, "risk": recipe["risk"], "verified": recipe["tested"] or "not verified"}
   if is_own:
      found["taught"] = True

   return found


# Running


def once_each(pairs):
   """A name written twice would drop the first without a word."""
   if len(dict(pairs)) != len(pairs):
      raise Refusal("refused", "The inputs write one name twice.")

   return dict(pairs)


def run_recipe(recipe, inputs="{}", confirm=None):
   import learn

   kept = learn.usable()
   learned = kept["items"].get(recipe)
   if recipe in kept["retired"] and recipe not in shipped():
      way = learn.fallback(learned) if learned else "Do it the old way."
      raise Refusal("retired", recipe + " was retired because " + kept["retired"][recipe] + ". " + way)

   found = everything().get(recipe)
   if found is None:
      raise Refusal("not_found", "There is no recipe called " + recipe + ". Use find_recipe.")

   try:
      given = json.loads(inputs, object_pairs_hook=once_each)
   except ValueError:
      given = None

   if learned and isinstance(given, dict):
      return learn.run(recipe, learned, given, confirm)

   values = checked(found, given)
   steps = [fill(step, values) for step in found["steps"]]
   driven = [step for step in steps if step["do"] in drive.STEPS]
   if driven:
      drive.check_steps(driven)

   prepared = [prepare(step) for step in steps]
   agreed = {"recipe": recipe, "steps": [[step["do"], details] for step, (_, details) in zip(steps, prepared)]}
   plans = [plan for plan, _ in prepared]
   level = risk.highest([plan.level for plan in plans] + ([found["risk"]] if found["risk"] == risk.IRREVERSIBLE else []))
   needs_yes = level == risk.IRREVERSIBLE or any(plan.asks for plan in plans)

   if confirm:
      consent.spend("run_recipe", agreed, confirm)
   elif needs_yes:
      return consent.preview("run_recipe", agreed, recipe=recipe, risk=level, will=[line for plan in plans for line in plan.lines], undo_with=found["undo"], **unverified(found))

   result = perform(recipe, found, steps, prepared, bool(confirm))
   if result["status"] in ("ok", "done") and recipe not in shipped():
      note_success(recipe)

   return result


def note_success(name):
   """A taught recipe counts as verified on this macOS once it has run to the end."""
   import platform

   saved = taught()
   with saved.locked():
      kept = saved.load() or {}
      if name in kept:
         kept[name]["tested"] = platform.mac_ver()[0]
         saved.save(kept)


def unverified(recipe):
   return {} if recipe["tested"] else {"note": "This recipe has not been verified on a live app."}


def prepare(step):
   fields = {name: value for name, value in step.items() if name != "do"}
   if step["do"] in drive.STEPS:
      level = drive.weigh([step])[0]
      return Plan(level, [drive.told(step)], None, False), step

   return ACTIONS[step["do"]].plan(fields)


def perform(name, recipe, steps, prepared, is_agreed):
   """Run the steps in order and stop at the first one that is not proven."""
   run_id, names, done = actions.new_run(), {}, []
   status = "done" if recipe["risk"] != risk.READ else "ok"
   for step, (plan, details) in zip(steps, prepared):
      result = perform_step(step, plan, details, names, run_id, is_agreed)
      done.append({"do": step["do"], **result})
      if result["status"] not in GOOD:
         status = "stopped" if len(steps) > 1 else result["status"]
         break

      if result["status"] == "partial":
         status = "partial"

   if len(steps) == 1:
      is_unchanged = done[0]["status"] in UNCHANGED
      return {**done[0], "recipe": name, "status": "already_there" if is_unchanged else status, **unverified(recipe)}

   result = {"status": status, "recipe": name, "steps": done, "of": len(steps), **unverified(recipe)}
   has_way_back = any("undo change=" + run_id == row.get("undo") or ("change" in row and row["status"] != "not_applied") for row in done if "setting" not in row)
   if has_way_back:
      result["undo_all"] = "undo change=" + run_id

   return result


def perform_step(step, plan, details, names, run_id, is_agreed):
   try:
      if step["do"] in drive.STEPS:
         level = risk.IRREVERSIBLE if is_agreed and plan.level == risk.IRREVERSIBLE else risk.REVERSIBLE
         return drive.shorter(drive.run_step(step, level, names, run_id))

      return ACTIONS[step["do"]].act(details, run_id)
   except Refusal as error:
      return {"status": error.status, "reason": str(error)}
