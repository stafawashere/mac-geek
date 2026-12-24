"""Every shipped tree is sound, and a walk takes the branch that the facts support."""
import copy
import unittest
from unittest import mock

import helper
import follow
import registry

GOOD = {"start": "look", "nodes": {
   "look": {"test": {"area": "speed", "depth": "glance"}, "branches": [{"fact": "swap_used_gb", "above": 5, "go": "end"}, {"finding": "hot", "go": "end"}], "otherwise": "ask", "unread": "blind"},
   "ask": {"ask": "Which?", "answers": {"this": "end", "that": "blind"}},
   "end": {"advice": "Done.", "guide": "slow", "stop": "Stop here."},
   "blind": {"advice": "It could not be read."},
}}
FACTS = {"swap_used_gb": 1, "thermal_state": "nominal"}


class Trees(unittest.TestCase):
   def test_every_tree_is_sound(self):
      self.assertGreaterEqual(len(registry.problems()), 8)
      for problem in registry.problems():
         self.assertEqual(follow.mistakes(follow.load(problem)), [], problem)

   def test_a_problem_in_plain_words_is_understood_when_it_fits_one(self):
      wanted = {
         "Mac feels slow": "slow", "SLOW": "slow", "my fans are loud": "fans-hot", "the wifi is down": "no-internet", "my mac won't sleep": "wont-sleep",
         "the disk is full": "storage-full", "battery dies fast": "battery-drain", "an app keeps crashing": "app-crashes", "Safari is frozen": "app-hangs",
      }
      with mock.patch("follow.follow", side_effect=lambda problem: {"status": "conclusion", "problem": problem}):
         for words, name in wanted.items():
            with self.subTest(words=words):
               self.assertEqual(registry.respond("follow", {"problem": words})[0].get("problem"), name)

         for words in ("my printer is broken", "slow and the fans are loud", "", 5):
            with self.subTest(words=words):
               result, is_error = registry.respond("follow", {"problem": words})
               self.assertEqual((result["status"], is_error), ("refused", True))
               self.assertIn("must be one of: app-crashes", result["reason"])

   def test_no_word_leads_to_two_problems(self):
      listed = [word for problem in registry.problems() for word in follow.load(problem)["words"].split()]
      self.assertEqual(len(listed), len(set(listed)))

   def test_the_validator_names_each_mistake(self):
      self.assertEqual(follow.mistakes(GOOD), [])
      cases = (
         ("wrong fields", lambda nodes: nodes["look"].pop("unread")),
         ("does not exist", lambda nodes: nodes["ask"]["answers"].update(this="nowhere")),
         ("leads back", lambda nodes: nodes["ask"]["answers"].update(this="look")),
         ("nothing leads here", lambda nodes: nodes.update(lost={"advice": "Lost."})),
         ("is not read there", lambda nodes: nodes["look"]["branches"][0].update(fact="top_cpu")),
         ("cannot be drawn there", lambda nodes: nodes["look"]["branches"][1].update(finding="growing")),
         ("is not read there", lambda nodes: nodes["look"].update(show=["top_cpu"])),
         ("one comparison", lambda nodes: nodes["look"]["branches"][0].update(below=1)),
         ("does not fit", lambda nodes: nodes["look"]["branches"][0].update(above="5")),
         ("guide topic", lambda nodes: nodes["end"].update(guide="nothing")),
      )
      for expected, spoil in cases:
         tree = copy.deepcopy(GOOD)
         spoil(tree["nodes"])
         with self.subTest(expected=expected):
            self.assertTrue(any(expected in mistake for mistake in follow.mistakes(tree)))


class Walk(unittest.TestCase):
   def walk(self, facts=None, missing=(), drawn=(), **fields):
      facts = {**FACTS, **(facts or {}), **dict.fromkeys(missing)}
      result = {"facts": facts, "missing": list(missing), "reasons": dict.fromkeys(missing, "denied"), "drawn": list(drawn)}
      with mock.patch("follow.load", return_value=GOOD), mock.patch("diagnose.examine", return_value=result):
         return follow.follow("slow", **fields)

   def test_facts_pick_the_branch_and_the_reason_is_told(self):
      high = self.walk({"swap_used_gb": 9})
      self.assertEqual((high["status"], high["advice"], high["next"]), ("conclusion", "Done.", "guide topic=slow"))
      self.assertEqual(high["path"], [{"step": "look", "because": "swap_used_gb is 9", "then": "end"}])

      low = self.walk()
      self.assertEqual((low["status"], low["answers"]), ("question", ["this", "that"]))
      self.assertIn("at=ask", low["next"])

   def test_a_passed_step_gives_the_values_it_looked_at(self):
      self.assertEqual(self.walk()["path"][0]["because"], "swap_used_gb is 1, thermal_state is nominal")

   def test_a_finding_that_did_not_decide_is_still_told(self):
      low_power = (mock.Mock(**{"needs": ()}), "Low Power Mode is on.")
      low_power[0].name = "low-power"
      hot = (mock.Mock(**{"needs": ("thermal_state",)}), "It is hot.")
      hot[0].name = "hot"
      result = self.walk(drawn=[hot, low_power])
      self.assertEqual((result["path"][0]["because"], result["findings"]), ("It is hot.", ["Low Power Mode is on."]))
      self.assertNotIn("findings", self.walk())

   def test_a_busy_program_is_named_also_when_memory_is_short(self):
      rows = [{"name": name, "cpu_percent": 95.0} for name in ("Editor", "Player", "Sync", "Clock")]
      facts = {"usable_gb": 90, "free_gb": 90, "total_gb": 400, "thermal_state": "fair", "top_cpu": rows, "top_memory": rows[1:], "busiest_cpu_percent": 95.0, "processor_percent_in_use": 20, "cpu_measured_over": "one second"}
      cases = (("slow", "normal", "whole processor core"), ("slow", "warning", "Memory is short and one program"), ("fans-hot", "normal", "explains the heat"))
      for problem, pressure, advice in cases:
         with self.subTest(problem=problem, pressure=pressure):
            result = {"facts": {**facts, "pressure": pressure}, "missing": [], "reasons": {}, "drawn": []}
            with mock.patch("diagnose.examine", return_value=result):
               found = follow.follow(problem)

            self.assertIn(advice, found["advice"])
            self.assertIn("Do not quit kernel_task, WindowServer", found["stop"])
            self.assertEqual(found["path"][-1]["seen"]["cpu_measured_over"], "one second")
            self.assertEqual([row["name"] for row in found["path"][-1]["seen"]["top_cpu"]], ["Editor", "Player", "Sync"])

   def test_the_program_that_uses_the_battery_is_named(self):
      facts = {"charge_percent": 60, "battery_condition": "Normal", "max_capacity_percent": 90, "highest_energy_score": 95.0, "top_energy": [{"name": "Player", "score": 95.0}]}
      with mock.patch("diagnose.examine", return_value={"facts": facts, "missing": [], "reasons": {}, "drawn": []}):
         found = follow.follow("battery-drain")

      self.assertEqual(found["path"][-1]["seen"]["top_energy"], [{"name": "Player", "score": 95.0}])

   def test_every_program_that_prevents_sleep_is_named(self):
      holders = [{"name": name, "minutes": 5} for name in ("Editor", "Player", "Sync", "Clock", "Mail")]
      facts = {"keeping_awake_count": 5, "awake_holders": holders}
      with mock.patch("diagnose.examine", return_value={"facts": facts, "missing": [], "reasons": {}, "drawn": []}):
         found = follow.follow("wont-sleep")

      self.assertEqual(found["path"][-1]["seen"]["awake_holders"], holders)
      self.assertIn("every one of them", found["advice"])

   def test_short_memory_without_a_busy_program_names_the_biggest(self):
      facts = {"usable_gb": 90, "free_gb": 90, "total_gb": 400, "thermal_state": "fair", "pressure": "critical", "top_cpu": [{"name": "Clock"}], "top_memory": [{"name": "Editor"}], "busiest_cpu_percent": 5.0}
      with mock.patch("diagnose.examine", return_value={"facts": facts, "missing": [], "reasons": {}, "drawn": []}):
         found = follow.follow("slow")

      self.assertIn("close the biggest app", found["advice"])
      self.assertEqual(found["path"][-1]["seen"]["top_memory"], [{"name": "Editor"}])

   def test_a_missing_fact_takes_the_unread_branch(self):
      for missing in ("swap_used_gb", "thermal_state"):
         result = self.walk(missing=[missing])
         self.assertEqual((result["path"][0]["then"], result["missing"], result["reasons"]), ("blind", [missing], {missing: "denied"}))

      self.assertEqual(self.walk({"swap_used_gb": "unknown"})["path"][0]["then"], "blind")

   def test_an_answer_goes_on_from_its_question(self):
      self.assertEqual(self.walk(at="ask", answer="THIS")["advice"], "Done.")
      for fields in ({"at": "ask"}, {"at": "look", "answer": "this"}, {"at": "ask", "answer": "maybe"}):
         with self.assertRaises(follow.Refusal):
            self.walk(**fields)

   def test_when_time_is_up_the_next_test_is_unread(self):
      with mock.patch("follow.SECONDS", 0):
         result = follow.follow("battery-drain")

      self.assertEqual((result["path"][0]["then"], result["reasons"]["charge_percent"]), ("energy", "timed_out"))

   def test_every_problem_runs_with_the_command_and_an_app_can_be_left_out(self):
      result = follow.follow("app-hangs")
      self.assertEqual((result["path"][0]["because"], result["status"]), ("no app was named", "question"))
      self.assertEqual(helper.mac_geek("follow", "problem=app-hangs", "at=ask-wait", "answer=no")[0]["status"], "conclusion")
      wanted_room = helper.mac_geek("follow", "problem=storage-full", "at=ask-message", "answer=none, I want more room")[0]
      self.assertIn("offer the largest rows", wanted_room["advice"])


if __name__ == "__main__":
   unittest.main()
