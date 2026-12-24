"""Write a learned item as a proposed change to the repository, with its test. Nothing installed is touched."""
import json
import os

import catalogue
from store import Refusal

HEAD = "import unittest\n\nimport helper\nimport catalogue\n\n\n"


def recipe_test(name, lines):
   title = "".join(part.title() for part in name.split("-"))

   return HEAD + "class %sTest(helper.DataFolder):\n%s\n\nif __name__ == \"__main__\":\n   unittest.main()\n" % (title, "\n".join(lines))


def chain_files(name, item):
   listed = catalogue.shipped()
   parts = item["body"]["parts"]
   steps, inputs = [], {}
   for part in parts:
      recipe = listed[part["recipe"]]
      for step in recipe["steps"]:
         filled = json.dumps(step)
         for field, value in part["inputs"].items():
            filled = filled.replace("\"{%s}\"" % field, json.dumps(value))

         steps.append(json.loads(filled))

      inputs.update({field: details for field, details in recipe["inputs"].items() if field not in part["inputs"]})

   levels = [listed[part["recipe"]]["risk"] for part in parts]
   recipe = {
      "title": ", then ".join(listed[part["recipe"]]["title"] for part in parts),
      "words": " ".join(listed[part["recipe"]]["words"] for part in parts),
      "inputs": inputs, "steps": steps, "check": "each step reports its own check", "undo": "undo with undo_all",
      "risk": max(levels, key=("read", "reversible").index),
      "needs": sorted({need for part in parts for need in listed[part["recipe"]]["needs"]}), "tested": None,
   }
   faults = catalogue.faults(name, recipe)
   if faults:
      raise Refusal("refused", "It cannot ship as one recipe, because " + "; ".join(faults[:3]) + ".")

   test = [
      "   def test_the_recipe_is_sound(self):",
      "      self.assertEqual(catalogue.faults(%s, catalogue.shipped()[%s]), [])" % (json.dumps(name), json.dumps(name)),
   ]
   note = "Add the entry to a file in recipes/. A shipped recipe plans every step before the first runs, so check that no step depends on an earlier one."

   return {"recipes/%s.json" % name: json.dumps({name: recipe}, indent=1) + "\n", "tests/test_%s.py" % name.replace("-", "_"): recipe_test(name, test)}, note


def word_files(name, item):
   recipe, words = item["body"]["recipe"], item["body"]["words"]
   wanted = " ".join(words)
   test = [
      "   def test_the_words_find_the_recipe(self):",
      "      found = catalogue.find_recipe(%s)" % json.dumps(wanted),
      "      self.assertIn(%s, [row[\"recipe\"] for row in found[\"recipes\"]])" % json.dumps(recipe),
   ]
   note = "Add these to the words of %s in recipes/: %s" % (recipe, wanted)

   return {"tests/test_%s.py" % name.replace("-", "_"): recipe_test(name, test)}, note


def script_files(name, item):
   body = item["body"]
   test = [
      "   def test_the_script_compiles(self):",
      "      compile(%s, %s, \"exec\")" % (repr(body["code"]), json.dumps(name)),
   ]
   note = "A script ships as a reviewed function in core/. Read the code, then give it an action in core/catalogue.py."

   return {"%s.py" % name: body["code"] + "\n", "tests/test_%s.py" % name.replace("-", "_"): recipe_test(name, test)}, note


def write(name, item, folder):
   if os.path.islink(folder) or os.path.islink(os.path.dirname(folder)):
      raise Refusal("unsafe_data", "The exports folder is a link, so nothing was written.")

   made, note = {"chain": chain_files, "words": word_files, "script": script_files}[item["kind"]](name, item)
   for relative, text in {**made, "NOTE.md": note + "\n"}.items():
      path = os.path.join(folder, relative)
      os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
      descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
      with os.fdopen(descriptor, "w", encoding="utf-8") as target:
         target.write(text)

   return {"status": "done", "folder": folder, "files": sorted(made), "note": note}
