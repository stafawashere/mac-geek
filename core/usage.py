"""The shape of recent calls on this Mac, and the repeated waste that shows in it. Names of operations, recipes and apps only, never input values."""
import collections
import hashlib
import os
import time

from store import Refusal, Store

ROWS = 600
RUN_GAP = 600
REPEATS = 3
SLOW_MS = 8000
LARGE_BYTES = 4000
GOOD = ("ok", "done", "already_open", "already_there", "already_set", "applied", "conclusion", "question", "undone")
NOT_A_FAILURE = ("refused", "needs_yes", "busy", "retired", "off_limits")
LOOKS = ("see", "find_element", "windows")
DRIVING = ("open_app", "choose_menu", "press", "type_text", "wait_for", "see", "find_element", "arrange_window")
ROW_KINDS = {"t": int, "s": str, "op": str, "st": str, "ms": int, "b": int, "r": str, "a": str, "f": list, "y": int, "p": int}


def saved():
   return Store("calls.json", list)


def is_sound(row):
   has_shape = isinstance(row, dict) and {"t", "s", "op", "st", "ms", "b"} <= set(row) <= set(ROW_KINDS)

   return has_shape and all(isinstance(value, ROW_KINDS[name]) for name, value in row.items())


def load(store=None):
   rows = (store or saved()).load() or []
   if not all(is_sound(row) for row in rows):
      raise Refusal("damaged", "calls.json has an entry mac-geek did not write. It was left unchanged. Move it aside to start again.")

   return rows


def session():
   named = os.environ.get("CLAUDE_CODE_SESSION_ID") or str(os.getppid())

   return hashlib.sha256(named.encode()).hexdigest()[:8]


def add(row):
   """Keep one row and return every row."""
   store = saved()
   with store.locked():
      rows = (load(store) + [row])[-ROWS:]
      store.save(rows)

   return rows


def forget_uses(name):
   """A restored item is judged on what happens from now on."""
   store = saved()
   with store.locked():
      rows = load(store)
      store.save([{field: value for field, value in row.items() if field != "r" or value != name} for row in rows])


def runs(rows):
   """Rows of one session with no long pause between them, oldest first."""
   by_session = collections.defaultdict(list)
   for row in rows:
      if not row.get("p"):
         by_session[row["s"]].append(row)

   for listed in by_session.values():
      run = [listed[0]]
      for row in listed[1:]:
         if row["t"] - run[-1]["t"] > RUN_GAP:
            yield run
            run = []

         run.append(row)

      yield run


def is_link(row, chainable):
   return row["op"] == "run_recipe" and row["st"] in GOOD and row.get("r") in chainable and not row.get("y")


def stretches(run, belongs, key=lambda row: True):
   """Neighbouring rows that belong together."""
   found, last = [], None
   for row in run:
      if belongs(row):
         if found and key(row) != last:
            yield found
            found = []

         found.append(row)
         last = key(row)
      elif found:
         yield found
         found = []

   if found:
      yield found


def middle(values):
   return int(sorted(values)[len(values) // 2])


def chains(rows, chainable):
   seen = collections.defaultdict(list)
   for run in runs(rows):
      for stretch in stretches(run, lambda row: is_link(row, chainable)):
         for length in (4, 3, 2):
            start = 0
            while start + length <= len(stretch):
               part = stretch[start : start + length]
               names = tuple(row["r"] for row in part)
               if len(set(names)) == 1:
                  start += 1
                  continue

               seen[names].append((sum(row["ms"] for row in part), sum(row["b"] for row in part)))
               start += length

   frequent = {names: found for names, found in seen.items() if len(found) >= REPEATS}
   for names, found in frequent.items():
      joined = "+".join(names)
      is_inside_longer = any(joined != "+".join(other) and joined in "+".join(other) for other in frequent)
      if not is_inside_longer:
         yield {"id": "chain:" + joined, "kind": "chain", "recipes": list(names), "times": len(found), "calls_now": len(names),
                "bytes_now": middle([size for _, size in found]), "ms_now": middle([spent for spent, _ in found]), "saves_calls": len(found) * (len(names) - 1)}


def batches(rows):
   seen = collections.defaultdict(list)
   for run in runs(rows):
      for stretch in stretches(run, lambda row: row["op"] in DRIVING and row["st"] in GOOD and "a" in row, lambda row: row["a"]):
         if len(stretch) >= 3:
            seen[(stretch[0]["a"], tuple(row["op"] for row in stretch))].append(sum(row["b"] for row in stretch))

   for (app, operations), sizes in seen.items():
      if len(sizes) >= REPEATS:
         yield {"id": "batch:" + app + ":" + "+".join(operations), "kind": "batch", "app": app, "operations": list(operations),
                "times": len(sizes), "calls_now": len(operations), "bytes_now": middle(sizes), "saves_calls": len(sizes) * (len(operations) - 1)}


def rereads(rows):
   seen = collections.Counter()
   sizes = collections.defaultdict(list)
   for run in runs(rows):
      for stretch in stretches(run, lambda row: row["op"] in LOOKS and "a" in row, lambda row: row["a"]):
         if len(stretch) >= 4:
            seen[stretch[0]["a"]] += 1
            sizes[stretch[0]["a"]].append(sum(row["b"] for row in stretch))

   for app, times in seen.items():
      if times >= REPEATS:
         yield {"id": "reread:" + app, "kind": "reread", "app": app, "times": times, "bytes_now": middle(sizes[app]), "saves_calls": times * 3}


def misses(rows, shipped):
   """Searches that did not offer the recipe run soon after."""
   seen = collections.Counter()
   for run in runs(rows):
      waiting = 0
      for row in run:
         if row["op"] == "find_recipe":
            waiting, offered = 3, set(row.get("f", ()))
            continue

         if row["op"] == "run_recipe" and waiting and row.get("r") in shipped and row["st"] in GOOD:
            if row["r"] not in offered:
               seen[row["r"]] += 1

            waiting = 0
         else:
            waiting = max(0, waiting - 1)

   for name, times in seen.items():
      if times >= REPEATS:
         yield {"id": "words:" + name, "kind": "words", "recipe": name, "times": times, "saves_calls": times}


def troubles(rows, names):
   grouped = collections.defaultdict(list)
   for run in runs(rows):
      for row in run:
         key = row.get("r") if row["op"] == "run_recipe" else row["op"] + (" in " + row["a"] if "a" in row else "")
         if key and row["st"] != "needs_yes":
            grouped[(row["op"], key)].append(row)

   for (operation, key), found in grouped.items():
      failed = [row for row in found if row["st"] not in GOOD and row["st"] not in NOT_A_FAILURE]
      base = {"times": len(found)}
      if operation == "run_recipe" and key in names and len(failed) >= REPEATS and len(failed) * 2 > len(found):
         yield {**base, "id": "fails:" + key, "kind": "fails", "recipe": key, "times": len(failed)}

      if len(found) >= REPEATS:
         spent, size = middle([row["ms"] for row in found]), middle([row["b"] for row in found])
         if spent >= SLOW_MS:
            yield {**base, "id": "slow:" + key, "kind": "slow", "what": key, "ms_now": spent}

         if size >= LARGE_BYTES:
            yield {**base, "id": "large:" + key, "kind": "large", "what": key, "bytes_now": size}


def opportunities(rows, shipped, chainable):
   """Most calls saved first. A single occurrence is never one."""
   found = [*chains(rows, chainable), *batches(rows), *rereads(rows), *misses(rows, shipped), *troubles(rows, shipped)]

   return sorted(found, key=lambda one: (-one.get("saves_calls", 0), one["id"]))


def today():
   return time.strftime("%Y-%m-%d")


def summary(rows):
   real = [row for row in rows if not row.get("p")]
   if not real:
      return {"calls": 0}

   learning = [row for row in real if row["op"] == "teach"]

   return {"calls": len(real), "answer_bytes": sum(row["b"] for row in real), "tokens_estimate": sum(row["b"] for row in real) // 4,
           "seconds": sum(row["ms"] for row in real) // 1000,
           "learning_calls": len(learning), "learning_bytes": sum(row["b"] for row in learning)}
