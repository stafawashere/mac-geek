import glob
import json
import os
import re
import unittest

import helper
import registry


def read(*parts):
   with open(os.path.join(helper.ROOT, *parts), encoding="utf-8") as saved:
      return saved.read()


LOCAL_SOCKETS = ("engine.py", "fans.py", "fankeeper.py")


class PackageTest(unittest.TestCase):
   def test_skill_size(self):
      self.assertLessEqual(len(read("skills", "mac", "SKILL.md").encode()), 1500)

   def test_skill_lists_what_the_registry_accepts(self):
      skill = read("skills", "mac", "SKILL.md")
      topics = re.search(r"`guide topic=` ([a-z -]+)\n", skill).group(1).split()
      self.assertEqual(topics, registry.topics())
      self.assertIn("observe kind=" + "|".join(registry.KINDS) + "`", skill)
      self.assertIn("setting=" + "|".join(registry.SETTINGS) + " value=on|off`", skill)

      for name in registry.OPERATIONS:
         self.assertRegex(skill, r"`" + name + r"\b|its `change`" if name == "apply_setting" else r"`" + name + r"\b")

   def test_the_skill_blocks_computer_use_and_says_who_does_the_steps(self):
      skill = read("skills", "mac", "SKILL.md")
      settings, body = skill.split("---\n", 2)[1:]
      self.assertRegex(settings, r"(?m)^disallowed-tools: mcp__computer-use$")
      self.assertRegex(body, r"[Dd]o the steps yourself")
      self.assertIn("`part=list`", body)
      self.assertRegex(body, r"[Nn]ever computer-use tools or `sleep`")

   def test_the_description_claims_folder_questions_before_the_shell(self):
      description = re.search(r"(?m)^description: (.+)$", read("skills", "mac", "SKILL.md")).group(1)
      for wanted in ("before shell", "folders", "contents", "cleanup", "duplicates", "rename", "sort", "Not coding"):
         self.assertIn(wanted, description)

   def test_the_skill_sends_every_request_to_the_recipes_before_the_shell(self):
      body = read("skills", "mac", "SKILL.md").split("---\n", 2)[2]
      self.assertRegex(body, r"(?m)^Every request: `find_recipe words=` `run_recipe .*before shell\.$")

   def test_the_readme_counts_the_recipes(self):
      import catalogue

      self.assertIn("one of %d ready-made tasks" % len(catalogue.shipped()), read("README.md"))

   def test_versions_agree(self):
      self.assertEqual(json.loads(read(".claude-plugin", "plugin.json"))["version"], registry.VERSION)
      self.assertIn("## " + registry.VERSION, read("CHANGELOG.md"))

   def test_adapter_is_not_shipped_in_the_manifest(self):
      manifest = json.loads(read(".claude-plugin", "plugin.json"))
      self.assertNotIn("mcpServers", manifest)
      self.assertFalse(os.path.exists(os.path.join(helper.ROOT, ".mcp.json")))

   def test_every_handler_exists(self):
      for name, operation in registry.OPERATIONS.items():
         module, function = operation["handler"]
         self.assertTrue(callable(getattr(__import__(module), function)), name)

      for kind in registry.KINDS:
         self.assertTrue(os.path.isfile(os.path.join(helper.ROOT, "core", "readings", kind + ".py")), kind)

   def test_runtime_uses_no_network_or_forbidden_command(self):
      files = glob.glob(os.path.join(helper.ROOT, "core", "**", "*.py"), recursive=True)
      self.assertGreaterEqual(len(files), 17)

      forbidden = r"\b(urllib|socket|http|requests)\b|killall|networksetup|log show|-g[\"', ]+log|shell=True"
      for path in files:
         text = read(path)
         if os.path.basename(path) in LOCAL_SOCKETS:
            self.assertNotRegex(text, r"(from|as) +socket\b|import +socket +as|import +socket *,|, *socket\b(?!\.)", path)
            self.assertLessEqual(set(re.findall(r"\bsocket\.(\w+)", text)), {"socket", "socketpair", "AF_UNIX", "SOCK_STREAM"}, path)
            self.assertEqual(text.count("socket.socket("), text.count("socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)"), path)
            text = re.sub(r"\bsocket\b", "", text)

         self.assertNotRegex(text, forbidden, path)

   def test_every_eval_case_is_complete(self):
      cases = glob.glob(os.path.join(helper.ROOT, "evals", "*", "prompt.md"))
      self.assertGreaterEqual(len(cases), 20)
      for prompt in cases:
         graders = glob.glob(os.path.join(os.path.dirname(prompt), "graders", "*.md"))
         self.assertTrue(graders, prompt)


if __name__ == "__main__":
   unittest.main()
