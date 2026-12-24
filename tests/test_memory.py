import datetime
import json
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

import helper
import actions
import consent
import memory
import snapshots
import registry
import store

WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
import actions
import consent
import memory
import snapshots
for turn in range(6):
   memory.remember("problem", sys.argv[2] + str(turn), "restart", "fixed")
"""
MAC = {"hw.model": "Mac14,9", "kern.osproductversion": "27.4"}


def journal():
   return store.Store("changes.json", list)


def clear():
   count = len(journal().load() or [])
   journal().remove()

   return count


class MemoryTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.mac = dict(MAC)
      change = types.SimpleNamespace(history=lambda: journal().load() or [], clear=clear)
      for patch in (
         mock.patch.dict(sys.modules, {"change": change}),
         mock.patch("observe.sysctl_text", side_effect=lambda name: self.mac[name]),
      ):
         patch.start()
         self.addCleanup(patch.stop)

      self.set_day("2026-12-21")

   def set_day(self, day):
      patch = mock.patch("memory.today", return_value=day)
      patch.start()
      self.addCleanup(patch.stop)

   def path(self):
      return os.path.join(self.data, "profile.json")

   def write(self, value):
      memory.profile().save({})
      with open(self.path(), "w") as target:
         target.write(value if isinstance(value, str) else json.dumps(value))

   def saved(self):
      return memory.profile().load()

   def fill(self, count, words="slow"):
      with memory.editing() as kept:
         for turn in range(count):
            day = (datetime.date(2026, 1, 1) + datetime.timedelta(days=turn)).isoformat()
            row = {"on": day, "problem": words + " " + str(turn), "tried": words, "result": "fixed", "os": "27.4", "model": "Mac14,9"}
            memory.add_episode(kept, row)

   def add_changes(self, count):
      rows = [
         {"id": format(turn, "08x"), "on": "2026-12-01", "setting": "path-bar", "before": "off", "after": "on", "state": "applied"}
         for turn in range(count)
      ]
      journal().save(rows)

   def refused(self, status, action, *arguments, **fields):
      with self.assertRaises(store.Refusal) as caught:
         action(*arguments, **fields)

      self.assertEqual(caught.exception.status, status)

   def test_overlapping_remember_calls_lose_nothing(self):
      core = os.path.join(helper.ROOT, "core")
      writers = [subprocess.Popen([sys.executable, "-I", "-B", "-c", WRITER, core, name]) for name in "abcd"]
      for writer in writers:
         self.assertEqual(writer.wait(timeout=60), 0)

      rows = self.saved()["episodes"]
      self.assertEqual(sorted(row["problem"] for row in rows), sorted(name + str(turn) for name in "abcd" for turn in range(6)))
      self.assertEqual(len({row["id"] for row in rows}), 24)

   def test_newest_preference_wins(self):
      memory.remember("tone", "detailed")
      self.set_day("2026-12-22")
      reply = memory.remember("tone", "brief")

      self.assertEqual(reply, {"status": "ok", "stored": {"field": "tone", "value": "brief", "from": "asked", "on": "2026-12-22"}})
      self.assertEqual(memory.recall()["preferences"], {"tone": {"value": "brief", "from": "asked", "on": "2026-12-22"}})

   def test_unlisted_or_misplaced_input_is_refused_and_nothing_is_written(self):
      self.refused("refused", memory.remember, "tone", "loud")
      self.refused("refused", memory.remember, "tone", "brief", tried="x")
      self.refused("refused", memory.remember, "tone", "brief", result="fixed")
      self.refused("refused", memory.remember, "problem", "slow", tried="restart")
      self.refused("refused", memory.remember, "problem", "slow", result="fixed")
      self.assertFalse(os.path.exists(self.data))

   def test_episode_is_kept_for_one_year(self):
      stored = memory.remember("problem", "slow", "restart", "fixed")["stored"]
      self.assertEqual(stored, {
         "id": "e1", "on": "2026-12-21", "problem": "slow", "tried": "restart", "result": "fixed",
         "os": "27.4", "model": "Mac14,9", "expires": "2027-12-21",
      })

      self.set_day("2027-12-20")
      self.assertEqual(len(memory.recall()["episodes"]), 1)

      self.set_day("2027-12-21")
      expired = memory.recall()
      self.assertEqual((expired["episodes"], expired["older"]), ([], 0))
      self.assertEqual(len(self.saved()["episodes"]), 1)

      memory.remember("tone", "brief")
      self.assertEqual(self.saved()["episodes"], [])

   def test_leap_day_expires_on_a_day_that_exists(self):
      self.assertEqual(memory.year_after("2028-02-29"), "2029-02-28")

   def test_same_row_on_the_same_day_is_kept_once(self):
      first = memory.remember("problem", "slow", "restart", "fixed")
      self.assertEqual(memory.remember("problem", "slow", "restart", "fixed"), first)
      self.assertEqual(memory.remember("problem", "slow", "restart", "worse")["stored"]["id"], "e2")

      self.set_day("2026-12-22")
      self.assertEqual(memory.remember("problem", "slow", "restart", "fixed")["stored"]["id"], "e3")

   def test_only_the_newest_200_episodes_are_kept(self):
      self.fill(200)
      self.assertEqual(len(self.saved()["episodes"]), 200)
      memory.remember("problem", "new", "restart", "fixed")

      problems = [row["problem"] for row in self.saved()["episodes"]]
      self.assertEqual(len(problems), 200)
      self.assertNotIn("slow 0", problems)
      self.assertIn("slow 1", problems)
      self.assertIn("new", problems)

   def test_other_mac_or_major_system_is_context_only(self):
      memory.remember("problem", "slow", "restart", "fixed")
      for model, system, is_context in (
         ("Mac14,9", "27.4", None),
         ("Mac14,9", "27.5", None),
         ("Mac14,9", "28.0", True),
         ("Mac16,1", "27.4", True),
      ):
         with self.subTest(model=model, system=system):
            self.mac.update({"hw.model": model, "kern.osproductversion": system})
            self.assertEqual(memory.recall()["episodes"][0].get("context_only"), is_context)

   def test_recall_of_nothing_creates_nothing(self):
      self.assertEqual(memory.recall(), {"status": "ok", "device": None, "preferences": {}, "episodes": [], "changes": [], "older": 0})
      self.assertFalse(os.path.exists(self.data))

   def test_recall_stays_under_the_limit_and_counts_every_row_left_out(self):
      longest = {field: max(values, key=len) for field, values in registry.PREFERENCES.items()}
      self.add_changes(9)
      for words in ("slow", "\u00fc" * 100, "\U0001f9ea" * 100):
         for preferences in ({}, longest):
            with self.subTest(words=words[0], preferences=len(preferences)):
               memory.profile().remove()
               self.fill(30, words)
               for field, value in preferences.items():
                  memory.remember(field, value)

               found = memory.recall()
               self.assertLessEqual(len(registry.encode(found).encode("utf-8")), 1500)
               self.assertEqual(len(found["preferences"]), len(preferences))
               self.assertEqual(len(found["episodes"]) + len(found["changes"]) + found["older"], 39)

   def test_recall_shows_the_newest_rows_first(self):
      self.fill(30)
      self.add_changes(9)
      found = memory.recall()
      self.assertEqual([row["problem"] for row in found["episodes"][:3]], ["slow 29", "slow 28", "slow 27"])
      self.assertEqual([row["id"] for row in found["changes"][:3]], ["00000008", "00000007", "00000006"])

   def test_damaged_journal_does_not_hide_preferences(self):
      memory.remember("tone", "brief")
      journal().save([])
      with open(os.path.join(self.data, "changes.json"), "w") as target:
         target.write("[")

      found = memory.recall()
      self.assertEqual((found["status"], found["missing"], found["changes"]), ("partial", ["changes"], []))
      self.assertEqual(found["preferences"]["tone"]["value"], "brief")

   def test_forget_one_deletes_only_that_item(self):
      memory.remember("tone", "brief")
      memory.remember("use", "desk")
      memory.remember("problem", "slow", "restart", "fixed")
      memory.remember("problem", "hot", "restart", "worse")

      self.assertEqual(memory.forget("one", "e1"), {"status": "ok", "removed": {"episodes": 1}})
      self.assertEqual(memory.forget("one", "tone"), {"status": "ok", "removed": {"preferences": 1}})
      self.assertEqual([row["id"] for row in self.saved()["episodes"]], ["e2"])
      self.assertEqual(list(self.saved()["preferences"]), ["use"])

   def test_forget_needs_a_clear_target(self):
      memory.remember("tone", "brief")
      before = self.saved()
      self.refused("unknown_item", memory.forget, "one", "e9")
      self.refused("unknown_item", memory.forget, "one", "use")
      self.refused("refused", memory.forget, "one")
      self.refused("refused", memory.forget, "all", "tone")
      self.assertEqual(self.saved(), before)

   def test_forget_all_leaves_no_personal_data(self):
      memory.remember("tone", "brief")
      memory.remember("problem", "slow", "restart", "fixed")
      self.add_changes(2)
      with open(os.path.join(self.data, ".profile.json-0011223344556677"), "w") as scrap:
         scrap.write("left by a killed write")

      self.assertEqual(memory.forget("all"), {"status": "ok", "removed": {"preferences": 1, "episodes": 1, "changes": 2}})
      left = [name for name in os.listdir(self.data) if os.path.getsize(os.path.join(self.data, name))]
      self.assertEqual(left, [])
      self.assertEqual(memory.recall()["preferences"], {})

   def test_recall_and_forget_all_cover_actions_snapshots_and_previews(self):
      row = {"id": "00000001", "run": "", "on": "2026-12-20", "kind": "typed", "label": "Type into textarea", "what": {"inserted": "secret words"}, "state": "applied"}
      actions.journal().save([row])
      snapshots.saved_file().save([{"on": "2026-12-20 10:00", "facts": {"macos": "27.4"}}])
      consent.preview("press", {"app": "A"})

      shown = memory.recall()
      self.assertEqual([change["id"] for change in shown["changes"]], ["00000001"])
      self.assertNotIn("secret words", str(shown))
      self.assertEqual(memory.forget("all")["removed"], {"preferences": 0, "episodes": 0, "changes": 1, "snapshots": 1, "previews": 1})
      left = [name for name in os.listdir(self.data) if os.path.getsize(os.path.join(self.data, name))]
      self.assertEqual(left, [])

   def test_forget_all_names_an_old_profile_it_did_not_touch(self):
      memory.remember("tone", "brief")
      old = os.path.join(self.data, "optimal-v1", "profile.json")
      os.mkdir(os.path.dirname(old))
      with open(old, "w") as saved:
         saved.write("{}")

      self.assertIn("optimal-v1/profile.json", memory.forget("all")["still_there"])
      self.assertTrue(os.path.exists(old))

   def test_forget_all_says_when_the_journal_stayed(self):
      memory.remember("tone", "brief")
      refusal = store.Refusal("damaged", "changes.json is damaged.")
      with mock.patch.object(sys.modules["change"], "clear", side_effect=refusal):
         reply = memory.forget("all")

      self.assertEqual((reply["status"], reply["missing"]), ("partial", ["changes"]))
      self.assertFalse(os.path.exists(self.path()))

   def test_damaged_or_future_profile_is_refused_and_untouched(self):
      memory.remember("tone", "brief")
      memory.remember("problem", "slow", "restart", "fixed")
      good = self.saved()
      row = good["episodes"][0]
      tone = good["preferences"]["tone"]
      broken = {
         "cut short": "{",
         "future schema": {**good, "schema": 3},
         "old schema": {**good, "schema": 1},
         "no schema": {name: value for name, value in good.items() if name != "schema"},
         "boolean schema": {**good, "schema": True},
         "extra section": {**good, "notes": []},
         "missing section": {name: value for name, value in good.items() if name != "episodes"},
         "device": {**good, "device": {"model": 5}},
         "preferences kind": {**good, "preferences": []},
         "unknown preference": {**good, "preferences": {"mood": tone}},
         "unlisted value": {**good, "preferences": {"tone": {**tone, "value": "loud"}}},
         "unknown source": {**good, "preferences": {"tone": {**tone, "from": "guessed"}}},
         "episodes kind": {**good, "episodes": {}},
         "repeated id": {**good, "episodes": [row, row]},
         "bad id": {**good, "episodes": [{**row, "id": "e0"}]},
         "bad date": {**good, "episodes": [{**row, "on": "2026-02-30"}]},
         "bad result": {**good, "episodes": [{**row, "result": "maybe"}]},
         "control characters": {**good, "episodes": [{**row, "problem": "a\nb"}]},
         "missing field": {**good, "episodes": [{name: value for name, value in row.items() if name != "tried"}]},
         "imported": {**good, "imported": ["tone"]},
      }
      for name, value in broken.items():
         with self.subTest(name):
            self.write(value)
            with open(self.path(), "rb") as target:
               before = target.read()

            self.refused("damaged", memory.recall)
            self.refused("damaged", memory.remember, "tone", "normal")
            self.refused("damaged", memory.forget, "all")
            with open(self.path(), "rb") as target:
               self.assertEqual(target.read(), before)


if __name__ == "__main__":
   unittest.main()
