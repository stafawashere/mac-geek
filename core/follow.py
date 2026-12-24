"""Walk a diagnosis tree. Trees are data in trees/, and a test node only picks between a few fixed comparisons."""
import json
import os
import re
import shlex
import time

import diagnose
import registry
from store import Refusal

SECONDS = 45
HOW = "Offer to do this yourself: find_recipe, show its preview, one yes. Do not hand over a list of steps."
SHOWN = 3
COMPARISONS = ("equals", "one_of", "above", "below")
FIELDS = {
   "test": ({"test", "branches", "otherwise", "unread"}, {"no_app", "show", "show_all"}),
   "ask": ({"ask", "answers"}, set()),
   "advice": ({"advice"}, {"guide", "stop"}),
}


def load(problem):
   with open(os.path.join(registry.TREES, problem + ".json"), encoding="utf-8") as source:
      return json.load(source)


def meant(told):
   """The one problem whose words were said, or None when there is none or more than one."""
   said = set(re.findall(r"[a-z]+", told.casefold().replace("'", "").replace("\u2019", "")))
   fitting = [name for name in registry.problems() if said & set(load(name)["words"].split())]

   return fitting[0] if len(fitting) == 1 else None


def kind_of(node):
   return next((kind for kind in FIELDS if kind in node), None)


def targets(node):
   kind = kind_of(node)
   if kind == "ask":
      return list(node["answers"].values())

   if kind == "advice":
      return []

   return [branch["go"] for branch in node["branches"]] + [node[name] for name in ("otherwise", "unread", "no_app") if name in node]


def known(area, depth):
   facts = {name for names, _ in diagnose.readers(area, depth) for name in names}
   rules = {rule.name: rule for rule in diagnose.area_module(area).RULES}

   return facts, rules


def branch_mistakes(branch, area, depth):
   facts, rules = known(area, depth)
   if set(branch) == {"finding", "go"}:
      rule = rules.get(branch["finding"])

      return [] if rule and set(rule.needs) <= facts else ["finding " + branch["finding"] + " cannot be drawn there"]

   compared = [word for word in COMPARISONS if word in branch]
   if len(compared) != 1 or set(branch) != {"fact", "go", compared[0]}:
      return ["a branch needs one fact, one comparison and one target"]

   value = branch[compared[0]]
   is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
   is_fitting = is_number if compared[0] in ("above", "below") else isinstance(value, list) if compared[0] == "one_of" else True
   found = [] if branch["fact"] in facts else ["fact " + branch["fact"] + " is not read there"]

   return found if is_fitting else found + ["the value does not fit " + compared[0]]


def node_mistakes(node):
   kind = kind_of(node)
   if kind is None:
      return ["it is not a test, a question or a conclusion"]

   needed, allowed = FIELDS[kind]
   if not needed <= set(node) <= needed | allowed:
      return ["wrong fields, a " + kind + " node needs " + ", ".join(sorted(needed))]

   if kind == "ask":
      return [] if len(node["answers"]) >= 2 else ["a question needs two answers"]

   if kind == "advice":
      return [] if node.get("guide") in (None, *registry.topics()) else ["guide topic does not exist"]

   area, depth = node["test"].get("area"), node["test"].get("depth")
   if area not in registry.AREAS or depth not in registry.DEPTHS:
      return ["area or depth does not exist"]

   found = [mistake for branch in node["branches"] for mistake in branch_mistakes(branch, area, depth)]
   found += [name + " is not read there" for name in named(node) if name not in known(area, depth)[0]]
   if (area == "app") != ("no_app" in node):
      found.append("no_app is needed for area app and only there")

   return found if node["branches"] else found + ["a test needs a branch"]


def mistakes(tree):
   """Everything wrong with a tree. An empty list means it is safe to walk."""
   nodes, start = tree.get("nodes", {}), tree.get("start")
   found = [name + ": " + mistake for name, node in nodes.items() for mistake in node_mistakes(node)]
   if found or start not in nodes:
      return found or ["start does not exist"]

   found = [name + ": target " + target + " does not exist" for name, node in nodes.items() for target in targets(node) if target not in nodes]
   if found:
      return found

   reached, looping = set(), []

   def visit(name, above):
      if name in above:
         looping.append(name + ": it leads back to itself")
      elif name not in reached:
         reached.add(name)
         for target in targets(nodes[name]):
            visit(target, above + (name,))

   visit(start, ())

   return looping + [name + ": nothing leads here" for name in sorted(set(nodes) - reached)]


def compare(value, branch):
   if "equals" in branch:
      return value == branch["equals"]

   if "one_of" in branch:
      return value in branch["one_of"]

   return value > branch["above"] if "above" in branch else value < branch["below"]


def named(node):
   return (*node.get("show", ()), *node.get("show_all", ()))


def wanted(node):
   """The facts one test needs, so that nothing else is read."""
   rules = known(**node["test"])[1]
   names = set(named(node))
   for branch in node["branches"]:
      names.update(rules[branch["finding"]].needs if "finding" in branch else (branch["fact"],))

   return names


def pick(node, result):
   """Return the next node and why. The first fact that is missing, or is no number where one is needed, stops the comparison."""
   facts, missing = result["facts"], result["missing"]
   drawn = {rule.name: sentence for rule, sentence in result["drawn"]}
   rules = known(**node["test"])[1]
   seen = []

   for branch in node["branches"]:
      needs = rules[branch["finding"]].needs if "finding" in branch else (branch["fact"],)
      unread = [name for name in needs if name in missing or name not in facts]
      if unread:
         why = result["reasons"].get(unread[0], "unavailable")

         return node["unread"], "could not read " + unread[0] + " (" + why + ")", unread

      if "finding" in branch:
         if branch["finding"] in drawn:
            return branch["go"], drawn[branch["finding"]], []

         seen += [name + " is " + str(facts[name]) for name in needs if not isinstance(facts[name], (list, dict))]
         continue

      name, value = branch["fact"], facts[branch["fact"]]
      needs_number = "above" in branch or "below" in branch
      is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
      if needs_number and not is_number:
         return node["unread"], name + " has no number (" + str(value) + ")", [name]

      reason = name + " is " + str(value)
      if compare(value, branch):
         return branch["go"], reason, []

      seen.append(reason)

   return node["otherwise"], ", ".join(dict.fromkeys(seen)) or "none of the signs were there", []


def shown(node, facts):
   """The facts a test wants the person to see, such as the names behind a number."""
   found = {name: facts[name] for name in named(node) if facts.get(name)}
   is_cut = lambda name, value: isinstance(value, list) and name not in node.get("show_all", ())

   return {name: value[:SHOWN] if is_cut(name, value) else value for name, value in found.items()}


def answered(nodes, at, answer):
   """Continue from a question that was asked before."""
   if at not in nodes or kind_of(nodes[at]) != "ask":
      raise Refusal("refused", "at must name a question from this problem: " + ", ".join(name for name in nodes if kind_of(nodes[name]) == "ask"))

   choices = {text.casefold(): text for text in nodes[at]["answers"]}
   if answer.strip().casefold() not in choices:
      raise Refusal("refused", "answer must be one of: " + ", ".join(choices.values()))

   text = choices[answer.strip().casefold()]

   return nodes[at]["answers"][text], text


def follow(problem, at=None, answer=None, app=None):
   if (at is None) != (answer is None):
      raise Refusal("refused", "at and answer go together.")

   nodes = load(problem)["nodes"]
   current, path, unread, reasons, drawn = load(problem)["start"], [], [], {}, []
   if at is not None:
      current, text = answered(nodes, at, answer)
      path.append({"step": at, "because": "you answered " + text, "then": current})

   give_up = time.monotonic() + SECONDS
   while kind_of(nodes[current]) == "test":
      node, rows = nodes[current], {}
      if "no_app" in node and not app:
         following, reason = node["no_app"], "no app was named"
      else:
         is_app = node["test"]["area"] == "app"
         result = diagnose.examine(**node["test"], app=app if is_app else None, only=wanted(node), seconds=max(0, give_up - time.monotonic()))
         following, reason, failed = pick(node, result)
         unread += failed
         rows = shown(node, result["facts"])
         drawn += [sentence for _, sentence in result["drawn"] if sentence != reason]
         reasons.update({name: result["reasons"].get(name, "unavailable") for name in failed})

      path.append({"step": current, "because": reason, "then": following, **({"seen": rows} if rows else {})})
      current = following

   node = nodes[current]
   found = {"problem": problem, "path": path, "missing": unread, "reasons": reasons}
   if drawn:
      found["findings"] = list(dict.fromkeys(drawn))

   if kind_of(node) == "ask":
      command = "follow problem=" + problem + " at=" + current + " answer=..." + (" app=" + shlex.quote(app) if app else "")

      return {**found, "status": "question", "question": node["ask"], "answers": list(node["answers"]), "next": command}

   guide = "guide topic=" + node["guide"] if "guide" in node else None

   return {**found, "status": "conclusion", "advice": node["advice"], "stop": node.get("stop"), "next": guide, "how": HOW}
