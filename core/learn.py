"""Better ways of doing repeated work, kept as data in the data folder. Each is proved, judged by later use and can be removed."""
import contextlib
import hashlib
import json
import os
import re
import time
import catalogue
import consent
import risk
import usage
from store import Refusal, Store, data_root

ITEM_LIMIT = 30
CHAIN_LIMIT = 4
CODE_LIMIT = 4000
PROOF_TRIES = 3
FIXTURE_FILES = 200
FIXTURE_BYTES = 20000000
UNUSED_DAYS = 45
RECENT = 5
BUILD_LIMIT = "Spend at most five calls on one idea, after the person's task is done. If it is not proven by then, leave it."
FILE_STEPS = ("read_files", "change_files", "make_file", "new_folder")
SEARCH_WORDS = re.compile(r"[a-z0-9]+( [a-z0-9]+){0,7}")
PYTHON_VALUES = ("path", "text", "number", "choice", "app")
KINDS = ("chain", "words", "script")
CHECKS = {"chain": "each part reports its own check, and the first one without proof stops the rest", "script": "the script ended without an error"}
proving = False


def saved():
   return Store("learned.json", dict)


def blank():
   return {"on": True, "items": {}, "retired": {}, "hinted": {}}


def is_item(item):
   fields = {"kind", "made", "used", "body", "proof", "baseline", "tries"}
   has_shape = isinstance(item, dict) and set(item) == fields and item["kind"] in KINDS
   if not has_shape:
      return False

   are_numbers = all(isinstance(item[name], (int, float)) for name in ("made", "used")) and isinstance(item["tries"], int)

   return are_numbers and isinstance(item["body"], dict) and is_body(item["kind"], item["body"])


def is_body(kind, body):
   if kind == "words":
      words = body.get("words")
      return isinstance(body.get("recipe"), str) and isinstance(words, list) and all(isinstance(word, str) for word in words)

   if kind == "chain":
      parts = body.get("parts")
      return isinstance(parts, list) and all(isinstance(part, dict) and isinstance(part.get("recipe"), str) and isinstance(part.get("inputs"), dict) for part in parts)

   are_texts = all(isinstance(body.get(name), str) for name in ("title", "words", "code", "digest", "risk"))
   inputs = body.get("inputs")

   return are_texts and isinstance(body.get("seconds"), int) and isinstance(inputs, dict) and all(catalogue.is_input(one) for one in inputs.values())


def state(store=None):
   kept = (store or saved()).load()
   if kept is None:
      return blank()

   has_shape = set(kept) == set(blank()) and isinstance(kept["on"], bool) and all(isinstance(kept[name], dict) for name in ("items", "retired", "hinted"))
   if not (has_shape and all(is_item(item) for item in kept["items"].values())):
      raise Refusal("damaged", "learned.json has an entry mac-geek did not write. It was left unchanged. Move it aside to start again.")

   return kept


@contextlib.contextmanager
def editing():
   store = saved()
   with store.locked():
      kept = state(store)
      yield kept

      store.save(kept)


def is_switched_off(kept):
   return os.environ.get("MAC_GEEK_LEARN") == "off" or not kept["on"]


def usable():
   """What may be offered and run. A damaged file or a switch set to off leaves only what ships."""
   try:
      kept = state()
   except (Refusal, OSError):
      return blank()

   return blank() if is_switched_off(kept) else kept


def now_on():
   import platform

   return platform.mac_ver()[0]


# Learned items seen as recipes


def part_recipe(name):
   found = catalogue.shipped().get(name)
   if found is None:
      raise Refusal("not_found", "There is no shipped recipe called " + str(name) + ".")

   return found


def merged_inputs(parts):
   inputs = {}
   for part in parts:
      for name, details in part_recipe(part["recipe"])["inputs"].items():
         if name in part["inputs"]:
            continue

         if inputs.setdefault(name, details) != details:
            raise Refusal("refused", "Two parts use " + name + " in different ways, so they cannot share one call.")

   return inputs


def as_recipe(item):
   body = item["body"]
   if item["kind"] == "chain":
      parts = [part_recipe(part["recipe"]) for part in body["parts"]]
      title = ", then ".join(part["title"] for part in parts)
      words = " ".join(part["words"] for part in parts)
      inputs = merged_inputs(body["parts"])
      level = risk.highest([part["risk"] for part in parts])
      undo = "each part that changed something gives its own undo"
   else:
      title, words, inputs, level, undo = body["title"], body["words"], body["inputs"], risk.READ, "nothing to undo"

   proof = item["proof"]
   tested = proof["macos"] if proof and proof["same"] else None

   return {"title": title, "words": words, "inputs": inputs, "steps": [], "check": CHECKS[item["kind"]], "undo": undo, "risk": level, "needs": ["files"], "tested": tested}


def recipes(kept):
   found = {}
   for name, item in kept["items"].items():
      if item["kind"] == "words" or name in kept["retired"]:
         continue

      with contextlib.suppress(Refusal, KeyError, TypeError):
         found[name] = as_recipe(item)

   return found


def extra_words(kept):
   found = {}
   for name, item in kept["items"].items():
      if item["kind"] == "words" and name not in kept["retired"]:
         found[item["body"].get("recipe")] = " ".join(item["body"].get("words", []))

   return found


# Keeping


def keep(name, kind, body, baseline=None):
   """One item for one content, also when two sessions build it at the same moment."""
   with editing() as kept:
      known = kept["items"].get(name)
      if known and known["body"] == body:
         return False

      if not known and len(kept["items"]) >= ITEM_LIMIT:
         raise Refusal("full", "There is room for %d learned items. Delete one first." % ITEM_LIMIT)

      add_item(kept, name, kind, body, baseline)

   return True


def add_item(kept, name, kind, body, baseline=None):
   now = time.time()
   kept["items"][name] = {"kind": kind, "made": now, "used": now, "body": body, "proof": None, "baseline": baseline, "tries": 0}
   kept["retired"].pop(name, None)


def fingerprint(value):
   return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def parsed(text, kind, what):
   try:
      found = json.loads(text)
   except ValueError:
      found = None

   if not isinstance(found, kind):
      raise Refusal("refused", what)

   return found


def seen_chain(names):
   """What the log says the old way costs, when it has seen it."""
   with contextlib.suppress(Refusal, OSError):
      for found in usage.chains(usage.load(), set(catalogue.shipped())):
         if found["recipes"] == names:
            return {"calls": found["calls_now"], "bytes": found["bytes_now"], "ms": found["ms_now"]}

   return None


def save_chain(recipes_given):
   """Only shipped recipes, with fixed values only from their own choices and numbers, so no free text is kept."""
   usage_line = "recipes must be JSON, such as [\"trash-empty-folders\",\"zip-file\"] or [{\"recipe\":\"list-folder\",\"inputs\":{\"sort\":\"size\"}}]."
   listed = parsed(recipes_given, list, usage_line)
   if not 2 <= len(listed) <= CHAIN_LIMIT:
      raise Refusal("refused", "A chain takes 2 to %d recipes." % CHAIN_LIMIT)

   parts = []
   for entry in listed:
      entry = {"recipe": entry} if isinstance(entry, str) else entry
      is_shaped = isinstance(entry, dict) and set(entry) <= {"recipe", "inputs"} and isinstance(entry.get("inputs", {}), dict)
      if not is_shaped:
         raise Refusal("refused", usage_line)

      recipe = part_recipe(entry.get("recipe"))
      if recipe["risk"] == risk.IRREVERSIBLE:
         raise Refusal("refused", entry["recipe"] + " cannot be undone, so it is never learned. It asks each time, as now.")

      fixed = {}
      for name, value in entry.get("inputs", {}).items():
         wanted = recipe["inputs"].get(name)
         if not wanted or wanted["kind"] not in ("choice", "number"):
            raise Refusal("refused", "Only a choice or a number can be fixed. Leave " + str(name)[:30] + " as an input.")

         catalogue.one_input(name, wanted, value)
         fixed[name] = str(value)

      parts.append({"recipe": entry["recipe"], "inputs": fixed})

   body = {"parts": parts}
   merged_inputs(parts)
   name = "chain-" + fingerprint(body)[:6]
   is_new = keep(name, "chain", body, seen_chain([part["recipe"] for part in parts]))
   now = state()
   kept = as_recipe(now["items"][name])
   if name in now["retired"]:
      return {"status": "retired", "recipe": name, "reason": now["retired"][name], "next": "teach do=restore name=" + name}

   line = "Kept " + name + " (" + kept["title"] + "). Say so in one line. Remove it with teach do=delete name=" + name + "."

   return {"status": "done" if is_new else "already_there", "recipe": name, "inputs": sorted(kept["inputs"]), "verified": kept["tested"] or "not verified",
           "tell": line, "next": "teach do=prove name=" + name + " inputs= with paths in a temporary folder."}


def save_words(recipe, words, confirm):
   part_recipe(recipe)
   added = words.strip().lower()
   if not SEARCH_WORDS.fullmatch(added):
      raise Refusal("refused", "words must be up to eight plain lower case words.")

   name = "words-" + recipe
   plan = {"name": name, "words": sorted(set(added.split()))}
   if not confirm:
      return consent.preview("teach", plan, recipe=recipe, risk=risk.REVERSIBLE, will="Also find " + recipe + " by the words: " + added)

   consent.spend("teach", plan, confirm)
   with editing() as kept:
      known = kept["items"].get(name)
      if not known and len(kept["items"]) >= ITEM_LIMIT:
         raise Refusal("full", "There is room for %d learned items. Delete one first." % ITEM_LIMIT)

      listed = sorted(set(known["body"]["words"] if known else []) | set(plan["words"]))[:24]
      add_item(kept, name, "words", {"recipe": recipe, "words": listed})

   return {"status": "done", "recipe": name, "finds": recipe}


def save_script(title, words, code, inputs, confirm):
   import sandbox

   if not (title and code):
      raise Refusal("refused", "Use: teach do=save title= words=(optional) code= inputs=(optional)")

   wanted = parsed(inputs or "{}", dict, "inputs must be JSON, such as {\"folder\":{\"kind\":\"path\"}}.")
   are_sound = all(re.fullmatch("[a-z_]{1,20}", name) and catalogue.is_input(details) and details["kind"] in PYTHON_VALUES for name, details in wanted.items())
   if not are_sound or len(code) > CODE_LIMIT:
      raise Refusal("refused", "A script takes at most %d characters and inputs of kind %s." % (CODE_LIMIT, ", ".join(PYTHON_VALUES)))

   words = words or title
   is_one_line = all(text.isprintable() and len(text) <= 80 for text in (title, words))
   if not is_one_line:
      raise Refusal("refused", "title and words are one line of at most 80 characters.")

   if any(details["kind"] == "path" and "default" in details for details in wanted.values()):
      raise Refusal("refused", "A path input takes no default, so every folder a script reads is named when it runs.")

   body = {"title": title, "words": words, "code": code, "inputs": wanted, "risk": risk.READ, "seconds": sandbox.SECONDS}
   body["digest"] = fingerprint(body)
   name = "script-" + body["digest"][:6]
   if not confirm:
      return consent.preview("teach", body, recipe=name, risk=risk.READ, title=title, words=words, code=code, takes=wanted,
                             reads="only the files and folders given as inputs, not hidden ones", changes="nothing",
                             enforced="no network, no writing, no other programs, %d seconds" % body["seconds"],
                             will="Say in plain words what this code does, then ask for a yes to exactly this code.")

   consent.spend("teach", body, confirm)
   keep(name, "script", body)

   return {"status": "done", "recipe": name, "run": "run_recipe recipe=" + name}


# Running


def fallback(item):
   if item["kind"] == "chain":
      names = ", then ".join(part["recipe"] for part in item["body"]["parts"])

      return "Do it the old way, one run_recipe at a time: " + names + ". Steps already done stay done."

   return "Do it the old way. find_recipe and the other steps still work."


def run(name, item, given, confirm):
   if item["kind"] == "script":
      return run_script(name, item, given)

   if confirm:
      raise Refusal("refused", "A learned chain takes no confirm. Run the part that asked on its own.")

   return run_chain(name, item, given)


def check_signed(name, body):
   signed = {field: value for field, value in body.items() if field != "digest"}
   if fingerprint(signed) != body["digest"] or name != "script-" + body["digest"][:6]:
      raise Refusal("refused", name + " changed since the yes. Show it again with teach do=save and ask for a new one.")


def run_script(name, item, given):
   import sandbox

   body = item["body"]
   check_signed(name, body)

   values = catalogue.checked(as_recipe(item), given)
   paths = [values[field] for field, wanted in body["inputs"].items() if wanted["kind"] == "path" and field in values]
   arguments = [str(values.get(field, "")) for field in body["inputs"]]
   result = sandbox.run(body["code"], arguments, paths, body["seconds"])

   return {**result, "recipe": name, **({} if result["status"] == "done" else {"fallback": fallback(item)})}


def run_chain(name, item, given):
   parts = item["body"]["parts"]
   wanted = merged_inputs(parts)
   missing = [field for field, details in wanted.items() if field not in given and "default" not in details and not details.get("optional")]
   if missing or set(given) - set(wanted):
      raise Refusal("refused", "This recipe takes: " + (", ".join(wanted) or "no inputs") + ".")

   done, undo, status = [], [], "ok"
   for number, part in enumerate(parts):
      recipe = part_recipe(part["recipe"])
      inputs = {**{field: given[field] for field in recipe["inputs"] if field in given}, **part["inputs"]}
      try:
         result = catalogue.run_recipe(part["recipe"], json.dumps(inputs))
      except Refusal as error:
         result = {"status": error.status, "reason": str(error)}

      if result["status"] == "needs_yes":
         rest = [later["recipe"] for later in parts[number + 1:]]
         return {**result, "recipe": name, "done": done, "asks": part["recipe"], "rest": rest,
                 **({"undo_each": list(dict.fromkeys(undo))[::-1]} if undo else {}),
                 "next": consent.WAIT + " Then run_recipe recipe=%s with its inputs and confirm=%s, then the rest one at a time." % (part["recipe"], result["confirm"])}

      undo += [result[field] for field in ("undo", "undo_all") if field in result]
      done.append({field: value for field, value in result.items() if field not in ("undo", "undo_all")})
      if result["status"] not in usage.GOOD:
         status = "stopped"
         break

      if recipe["risk"] != risk.READ:
         status = "done"

   result = {"status": status, "recipe": name, "steps": done, "of": len(parts)}
   if undo:
      result["undo_each"] = list(dict.fromkeys(undo))[::-1]

   if status == "stopped":
      result["fallback"] = fallback(item)

   return result


# Proof


def fixture_of(paths):
   """The one temporary folder that holds every path given, small enough to copy twice."""
   import tempfile

   temporary = {os.path.realpath(tempfile.gettempdir()), "/private/tmp"}
   found = [os.path.realpath(os.path.expanduser(path)) for path in paths]
   common = os.path.commonpath(found)
   common = common if os.path.isdir(common) else os.path.dirname(common)
   is_throwaway = any(common.startswith(folder + os.sep) for folder in temporary)
   if not is_throwaway:
      raise Refusal("refused", "A proof changes files, so every path must be inside one folder under the temporary folder.")

   count = size = 0
   for folder, folders, files in os.walk(common):
      for entry in folders + files:
         count += 1
         size += os.lstat(os.path.join(folder, entry)).st_size
         is_link = os.path.islink(os.path.join(folder, entry))
         if is_link or count > FIXTURE_FILES or size > FIXTURE_BYTES:
            raise Refusal("refused", "The proof folder must be small and hold no links.")

   return common


def tree(root):
   found = []
   for folder, folders, files in os.walk(root):
      for entry in folders:
         found.append((os.path.relpath(os.path.join(folder, entry), root), "folder"))

      for entry in files:
         with open(os.path.join(folder, entry), "rb") as source:
            digest = "packed" if entry.endswith(".zip") else hashlib.sha256(source.read()).hexdigest()

         found.append((os.path.relpath(os.path.join(folder, entry), root), digest))

   return sorted(found)


def comparable(value, root):
   if isinstance(value, dict):
      return {name: comparable(one, root) for name, one in value.items() if name not in ("undo", "undo_all", "change", "run", "hint", "modified", "added", "created")}

   if isinstance(value, list):
      return [comparable(one, root) for one in value]

   return value.replace(root, "") if isinstance(value, str) else value


def measured(recipe, inputs):
   import registry

   started = time.monotonic()
   result, _ = registry.respond("run_recipe", {"recipe": recipe, "inputs": json.dumps(inputs)})

   return result, len(registry.encode(result).encode()), round((time.monotonic() - started) * 1000)


def take_back(results):
   import actions

   for result in results[::-1]:
      lines = result.get("undo_each", []) + [result[field] for field in ("undo", "undo_all") if field in result]
      for part in result.get("steps", []):
         lines += [part[field] for field in ("undo", "undo_all") if field in part]

      for line in dict.fromkeys(lines):
         with contextlib.suppress(Refusal):
            actions.undo(line.rpartition("=")[2])


def prove_chain(name, item, given):
   parts = item["body"]["parts"]
   recipe = as_recipe(item)
   for part in parts:
      found = part_recipe(part["recipe"])
      is_safe = found["risk"] == risk.READ or all(step["do"] in FILE_STEPS for step in found["steps"])
      if not is_safe:
         raise Refusal("unavailable", part["recipe"] + " changes more than files, so it cannot be tried on a copy. The item stays not verified.")

   paths = {field: given[field] for field, wanted in recipe["inputs"].items() if wanted["kind"] == "path" and field in given}
   import shutil
   import tempfile

   with tempfile.TemporaryDirectory() as holder:
      holder = os.path.realpath(holder)
      sides = {}
      root = fixture_of(paths.values()) if paths else None
      for side in ("old", "new"):
         sides[side] = os.path.join(holder, side)
         if root:
            shutil.copytree(root, sides[side])

      def moved(side, inputs):
         return {field: os.path.join(sides[side], os.path.relpath(os.path.realpath(value), root)) if field in paths else value for field, value in inputs.items()}

      old, old_bytes, old_ms = [], 0, 0
      for part in parts:
         wanted = part_recipe(part["recipe"])["inputs"]
         inputs = {**{field: given[field] for field in wanted if field in given}, **part["inputs"]}
         result, size, spent = measured(part["recipe"], moved("old", inputs))
         old.append(result)
         old_bytes, old_ms = old_bytes + size, old_ms + spent
         if result["status"] not in usage.GOOD:
            break

      new, new_bytes, new_ms = measured(name, moved("new", given))
      is_whole = len(old) == len(parts) and all(result["status"] in usage.GOOD for result in old) and new["status"] in usage.GOOD
      is_file_work = all(step["do"] in FILE_STEPS for part in parts for step in part_recipe(part["recipe"])["steps"])
      is_same = is_whole and (not root or tree(sides["old"]) == tree(sides["new"]))
      if is_same and is_file_work:
         is_same = comparable([row for result in old for row in [result]], sides["old"]) == comparable(new.get("steps", []), sides["new"])

      take_back(old)
      take_back([new])

   return {"same": is_same, "finished": is_whole, "calls": [len(parts), 1], "bytes": [old_bytes, new_bytes], "ms": [old_ms, new_ms]}


def prove_script(name, item, given, expect):
   if not expect:
      raise Refusal("refused", "Give expect= with text the right answer must hold for these inputs.")

   result, size, spent = measured(name, given)
   before = item["baseline"] or {}
   is_right = result["status"] == "done" and expect in result.get("output", "")

   return {"same": is_right, "finished": result["status"] == "done", "calls": [before.get("calls"), 1], "bytes": [before.get("bytes"), size], "ms": [before.get("ms"), spent]}


def prove(name, inputs, expect):
   global proving

   given = parsed(inputs or "{}", dict, "inputs must be JSON, such as {\"folder\":\"/tmp/proof\"}.")
   with editing() as kept:
      item = kept["items"].get(name)
      if item is None or item["kind"] == "words":
         raise Refusal("not_found", "There is no learned recipe called " + name + ".")

      if name in kept["retired"]:
         raise Refusal("refused", name + " is retired. Restore it first.")

      if item["tries"] >= PROOF_TRIES:
         raise Refusal("refused", "%s was tried %d times. Delete it or leave it." % (name, PROOF_TRIES))

      item["tries"] += 1

   proving = True
   try:
      found = prove_chain(name, item, given) if item["kind"] == "chain" else prove_script(name, item, given, expect)
   finally:
      proving = False

   finished = found.pop("finished")
   with editing() as kept:
      if name in kept["items"]:
         kept["items"][name]["proof"] = {**found, "macos": now_on()}
         if finished and not found["same"]:
            kept["retired"][name] = "its proof gave a different result from the old way"

   status = "done" if found["same"] else "not_verified"

   return {"status": status, "recipe": name, "old_then_new": {field: found[field] for field in ("calls", "bytes", "ms")}, "same_result": found["same"]}


# Judging


def judged(name, rows, baseline):
   """keep, fix, retire or not enough data, from real use only. A refusal or a yes still waiting says nothing."""
   uses = [row for row in rows if row.get("r") == name and row["op"] == "run_recipe" and not row.get("p") and row["st"] not in usage.NOT_A_FAILURE]
   failed = [row["st"] not in usage.GOOD for row in uses]
   found = {"uses": len(uses), "failed": sum(failed)}
   if sum(failed[-3:]) >= 2:
      return {**found, "verdict": "retire", "why": "it failed 2 of its last 3 uses"}

   if any(failed[-RECENT:]):
      return {**found, "verdict": "fix", "why": "a recent use failed"}

   if len(uses) < usage.REPEATS:
      return {**found, "verdict": "not enough data"}

   spent, size = usage.middle([row["ms"] for row in uses]), usage.middle([row["b"] for row in uses])
   found.update(ms=spent, bytes=size)
   if baseline and baseline.get("ms") is not None:
      found["before"] = baseline
      is_slower = spent > 2 * baseline["ms"] + 1000
      is_larger = size > 2 * baseline["bytes"] + 500
      if is_slower or is_larger:
         return {**found, "verdict": "retire", "why": "it costs more than the old way"}

   return {**found, "verdict": "keep"}


def judge_use(name, rows):
   """After a use, retire what has stopped paying. It can be restored."""
   if name in state()["items"]:
      with editing() as kept:
         if name in kept["items"]:
            kept["items"][name]["used"] = time.time()

   kept = state()
   item = kept["items"].get(name)
   is_taught = item is None and name not in catalogue.shipped() and name in (catalogue.taught().load() or {})
   if name in kept["retired"] or not (item or is_taught):
      return None

   found = judged(name, rows, item["baseline"] if item else None)
   if found["verdict"] != "retire":
      return None

   with editing() as kept:
      kept["retired"][name] = found["why"]

   return "mac-geek retired " + name + " because " + found["why"] + ". teach do=restore name=" + name + " brings it back."


# Telling


def built(one, kept):
   for name, item in kept["items"].items():
      if one["kind"] == "chain" and item["kind"] == "chain" and [part["recipe"] for part in item["body"]["parts"]] == one["recipes"]:
         return True

      if one["kind"] == "words" and name == "words-" + one["recipe"]:
         return True

   return False


def fitting(one, operation, row):
   kind, name, app = one["kind"], row.get("r"), row.get("a")
   if operation == "run_recipe":
      wanted = one.get("recipes", [None])[0] if kind == "chain" else one.get("recipe") or one.get("what")
      return wanted == name and name is not None

   if kind == "batch":
      return app == one["app"] and operation in one["operations"]

   if kind == "reread":
      return app == one["app"] and operation in usage.LOOKS

   return kind in ("large", "slow") and one["what"] == operation + (" in " + app if app else "")


def told(one):
   times = str(one["times"])
   if one["kind"] == "chain":
      return "You often run " + " then ".join(one["recipes"]) + " (" + times + " times). After this task: teach do=ideas."

   if one["kind"] == "words":
      return "Searches missed " + one["recipe"] + " " + times + " times. After this task: teach do=ideas."

   if one["kind"] == "batch":
      return "These steps in " + one["app"] + " repeat (" + times + " times). Use batch, or keep them with teach do=save."

   if one["kind"] == "reread":
      return one["app"] + " is read over and over. Use find_element, within= or wait_for."

   if one["kind"] == "fails":
      return one["recipe"] + " keeps failing. After this task, look at teach do=ideas."

   return "This is " + ("slow" if one["kind"] == "slow" else "a large answer") + " every time. After this task: teach do=ideas."


def hint(operation, row, rows):
   kept = state()
   shipped = set(catalogue.shipped())
   chainable = {name for name, recipe in catalogue.shipped().items() if recipe["risk"] != risk.IRREVERSIBLE}
   for one in usage.opportunities(rows, shipped, chainable):
      is_good = row["st"] in usage.GOOD or one["kind"] == "fails"
      is_fresh = kept["hinted"].get(one["id"]) != usage.today()
      if is_good and is_fresh and fitting(one, operation, row) and not built(one, kept):
         with editing() as changed:
            changed["hinted"] = {name: day for name, day in changed["hinted"].items() if day == usage.today()}
            changed["hinted"][one["id"]] = usage.today()

         return told(one)

   return None


def known_names(kept):
   names = set(catalogue.shipped()) | set(kept["items"])
   with contextlib.suppress(Refusal):
      names |= set(catalogue.taught().load() or {})

   return names


def after(operation, arguments, result, milliseconds, size):
   """Record one call, judge what it used and return at most one hint. Never gets in the way of the call."""
   kept = state()
   if is_switched_off(kept) or operation == "forget":
      return {}

   status = str(result.get("status", "ok" if result.get("ok") else "failed"))
   row = {"t": int(time.time()), "s": usage.session(), "op": operation, "st": status if re.fullmatch("[a-z_]{1,24}", status) else "other", "ms": milliseconds, "b": size}
   arguments = arguments if isinstance(arguments, dict) else {}
   recipe, app = arguments.get("recipe"), arguments.get("app")
   if operation == "run_recipe" and recipe in known_names(kept):
      row["r"] = recipe

   if isinstance(app, str) and status in usage.GOOD and len(app) <= 80 and app.isprintable() and "/" not in app:
      row["a"] = app

   if operation == "find_recipe":
      row["f"] = [found["recipe"] for found in result.get("recipes", [])]

   if arguments.get("confirm"):
      row["y"] = 1

   if proving:
      row["p"] = 1

   rows = usage.add(row)
   if proving:
      return {}

   note = judge_use(row["r"], rows) if "r" in row else None
   extra = {"note_learned": note} if note else {}
   line = None if note or operation == "teach" else hint(operation, row, rows)

   return {**extra, "hint": line} if line else extra


# What the person can see and do


def ideas():
   rows = usage.load()
   kept = state()
   shipped = catalogue.shipped()
   chainable = {name for name, recipe in shipped.items() if recipe["risk"] != risk.IRREVERSIBLE}
   found = [one for one in usage.opportunities(rows, set(shipped), chainable) if not built(one, kept)][:5]
   how = {
      "chain": "teach do=save recipes=JSON list of names",
      "words": "teach do=save name=RECIPE words=the words the person used (needs a yes)",
      "batch": "batch, or teach do=save name= title= steps= (needs a yes)",
      "fails": "see why it fails, then teach a better one",
      "reread": "find_element, within= or wait_for instead",
      "large": "a narrower input, or a read-only script: teach do=save title= code= inputs= (needs a yes)",
      "slow": "a narrower recipe, or a read-only script (needs a yes)",
   }
   if not found:
      return {"status": "ok", "ideas": [], "note": "Not enough repeated work yet. One occurrence is never an idea."}

   return {"status": "ok", "ideas": [{**one, "how": how[one["kind"]]} for one in found], "limit": BUILD_LIMIT}


def cost_now():
   """What recording and noticing add to one call, timed on the log as it is."""
   started = time.monotonic()
   store = usage.saved()
   with store.locked():
      rows = usage.load(store)
      store.save(rows)

   usage.opportunities(rows, set(catalogue.shipped()), set(catalogue.shipped()))

   return round((time.monotonic() - started) * 1000)


def retire_unused(kept):
   for name, item in kept["items"].items():
      is_old = time.time() - item["used"] > UNUSED_DAYS * 86400
      if item["kind"] != "words" and is_old:
         kept["retired"].setdefault(name, "not used in %d days" % UNUSED_DAYS)


def show():
   rows = usage.load()
   with editing() as kept:
      retire_unused(kept)

   listed = []
   for name, item in kept["items"].items():
      found = {"recipe": name, "kind": item["kind"]}
      if item["kind"] == "words":
         found["words"] = item["body"]["words"]
      else:
         found.update(title=as_recipe(item)["title"], verified=as_recipe(item)["tested"] or "not verified", **judged(name, rows, item["baseline"]))
         found.pop("before", None)

      if name in kept["retired"]:
         found["retired"] = kept["retired"][name]

      listed.append(found)

   taught = [name for name in kept["retired"] if name not in kept["items"]]

   return {"on": kept["on"], "learned": listed, **({"retired_taught": taught} if taught else {}), "log": usage.summary(rows), "added_ms_per_call": cost_now()}


def switch(is_on):
   with editing() as kept:
      kept["on"] = is_on

   return {"status": "done", "learning": "on" if is_on else "off"}


def set_retired(name, is_retired):
   with editing() as kept:
      if name not in kept["items"] and name not in (catalogue.taught().load() or {}):
         raise Refusal("not_found", "There is nothing learned or taught called " + str(name) + ".")

      if is_retired:
         kept["retired"][name] = "the person asked"
      else:
         kept["retired"].pop(name, None)
         if name in kept["items"]:
            kept["items"][name]["used"] = time.time()

   if not is_retired:
      usage.forget_uses(name)

   return {"status": "done", "recipe": name, "retired": is_retired}


def delete(name, confirm):
   if not confirm:
      return consent.preview("teach", {"delete": name}, risk=risk.IRREVERSIBLE, will=["Delete the learned item " + name])

   consent.spend("teach", {"delete": name}, confirm)
   with editing() as kept:
      was_kept = kept["items"].pop(name, None)
      kept["retired"].pop(name, None)

   if was_kept:
      remove_exports(name)

   return {"status": "done", "deleted": name}


def export(name):
   import proposal

   kept = state()
   item = kept["items"].get(name)
   if item is None:
      raise Refusal("not_found", "There is no learned item called " + str(name) + ".")

   if name in kept["retired"]:
      raise Refusal("refused", name + " is retired. Restore it first.")

   if item["kind"] == "script":
      check_signed(name, item["body"])

   if not (item["kind"] == "words" or (item["proof"] and item["proof"]["same"])):
      raise Refusal("refused", "Prove it first with teach do=prove.")

   return proposal.write(name, item, os.path.join(data_root(), "exports", name))


def remove_exports(name=None):
   """Links are removed as links, so nothing outside the data folder is touched."""
   folder = os.path.join(data_root(), "exports")
   if os.path.islink(folder):
      os.unlink(folder)
      return

   target = os.path.join(folder, name) if name else folder
   if os.path.islink(target):
      os.unlink(target)
   elif os.path.isdir(target):
      import shutil

      shutil.rmtree(target)


def clear():
   """Delete everything learned and the call log, without reading them, so damage cannot keep them."""
   count, failed = 0, []
   for store in (saved(), usage.saved()):
      try:
         with store.folder(create=False) as folder:
            is_there = folder is not None and store.name in os.listdir(folder)

         if is_there:
            with store.locked():
               store.remove()

            count += 1
      except OSError:
         failed.append(store.name)

   remove_exports()
   if failed:
      raise Refusal("damaged", "Everything else learned was deleted. Remove this by hand from the data folder: " + ", ".join(failed))

   return count
