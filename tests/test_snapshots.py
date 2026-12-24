"""Snapshots: what is kept, what counts as a change and what cannot be compared."""
import json
import os
import unittest
from unittest import mock

import helper
import observe
import registry
import snapshots

FACTS = {
   "macos": "27.4", "build": "26E1", "free_gb": 100.0, "max_capacity_percent": 90, "battery_condition": "Normal", "filevault": "on",
   "system_integrity": "on", "gatekeeper": "on", "firewall": "on", "installs_security_files": "on",
   "person_agents": ["one"], "shared_agents": [], "apps": {"Editor": "1.0", "Player": "3.0"},
}


def reading(**changes):
   """Stand in for the readers. An Unread value fails the way a refused command does."""
   facts = {**FACTS, **changes}

   def reader(name):
      def read():
         if isinstance(facts[name], observe.Unread):
            raise facts[name]

         return {name: facts[name]}

      return read

   return mock.patch("snapshots.READERS", tuple(((name,), reader(name)) for name in facts))


class Snapshots(helper.DataFolder):
   def save(self, **changes):
      with reading(**changes):
         return snapshots.baseline("save")

   def compare(self, **changes):
      with reading(**changes):
         return snapshots.baseline("compare")

   def test_changes_are_named_with_before_and_after(self):
      self.assertEqual(self.save()["status"], "ok")
      result = self.compare(apps={"Editor": "2.0", "New": "1.0"}, firewall="off", person_agents=["two"], free_gb=100.4)
      self.assertEqual(result["status"], "ok")
      self.assertEqual(result["changes"], [
         {"field": "firewall", "change": "changed", "before": "on", "after": "off"},
         {"field": "person_agents", "name": "one", "change": "removed"},
         {"field": "person_agents", "name": "two", "change": "added"},
         {"field": "apps", "name": "Player", "change": "removed", "before": "3.0"},
         {"field": "apps", "name": "New", "change": "added", "after": "1.0"},
         {"field": "apps", "name": "Editor", "change": "changed", "before": "1.0", "after": "2.0"},
      ])

   def test_a_field_missing_now_or_then_is_not_compared(self):
      self.assertEqual(self.save(filevault=observe.Unread("denied"))["missing"], ["filevault"])
      result = self.compare(apps=observe.Unread("denied"))
      self.assertEqual((result["status"], result["changes"]), ("partial", []))
      self.assertEqual(result["not_compared"], ["apps", "filevault"])
      self.assertEqual(result["reasons"], {"apps": "denied"})

   def test_nothing_is_saved_when_every_read_fails(self):
      result = self.save(**{name: observe.Unread("denied") for name in FACTS})
      self.assertEqual((result["status"], result["saved"], snapshots.count()), ("denied", False, 0))

   def test_the_newest_twelve_are_kept_and_cleared(self):
      self.assertEqual(self.compare()["status"], "nothing_saved")
      for number in range(14):
         self.save(build=str(number))

      with open(os.path.join(self.data, "baselines.json")) as saved:
         self.assertEqual([row["facts"]["build"] for row in json.load(saved)], [str(number) for number in range(2, 14)])

      self.assertEqual((snapshots.count(), snapshots.clear(), snapshots.count(), snapshots.clear()), (12, 12, 0, 0))

   def test_a_damaged_file_is_left_alone(self):
      self.save()
      path = os.path.join(self.data, "baselines.json")
      with open(path, "w") as target:
         target.write('[{"on": "today", "facts": {"apps": 5}}]')

      self.assertEqual(registry.respond("baseline", {"do": "save"})[0]["status"], "damaged")
      with open(path) as saved:
         self.assertIn('"apps": 5', saved.read())

   def test_many_changes_stay_small(self):
      self.save(apps={"App " + str(number) + "x" * 40: "1.0" for number in range(300)})
      result = self.compare()
      self.assertLessEqual(len(registry.encode(result).encode()), 4000)
      self.assertEqual(len(result["changes"]) + result["left_out"]["changes"], 302)


if __name__ == "__main__":
   unittest.main()
