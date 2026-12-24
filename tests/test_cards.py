import datetime
import json
import os
import unittest

from helper import ROOT

import guide
import registry

TOPICS = set("""accessibility apps audio backup battery bluetooth browser calls checkup danger desktop display files focus handoff
hardware heat icloud login-help login-items migration model printer privacy reset restore sharing shortcuts slow startup storage
update wifi""".split())
FIELDS = {"title", "first", "next", "check", "stop", "source", "reviewed", "os"}
MAP_COUNTS = {"support": 18, "guides": 25, "tracks": 25, "phases": 7, "goals": 200, "playbook": 20, "knowledge": 8}
DASHES = (chr(0x2014), chr(0x2013))


def load(*parts):
   with open(os.path.join(ROOT, *parts), encoding="utf-8") as saved:
      return json.load(saved)


def card_files():
   return sorted(name for name in os.listdir(os.path.join(ROOT, "cards")) if name.endswith(".json"))


def every_card():
   return [(name[:-5], load("cards", name)) for name in card_files()]


class Cards(unittest.TestCase):

   def test_topic_list(self):
      self.assertEqual({name[:-5] for name in card_files()}, TOPICS)

   def test_shape(self):
      for topic, card in every_card():
         with self.subTest(topic):
            self.assertEqual(set(card), FIELDS)
            self.assertEqual(card["os"], "27")
            self.assertIsInstance(card["next"], list)
            self.assertIn(len(card["next"]), range(1, 5))
            for text in [card["title"], card["first"], card["check"], card["stop"], *card["next"]]:
               self.assertIsInstance(text, str)
               self.assertTrue(text.strip())

   def test_file_size(self):
      for name in card_files():
         with self.subTest(name):
            self.assertLessEqual(os.path.getsize(os.path.join(ROOT, "cards", name)), 1400)

   def test_guide_result_size(self):
      for topic, _ in every_card():
         with self.subTest(topic):
            encoded = registry.encode(guide.guide(topic))
            self.assertLessEqual(len(encoded.encode("utf-8")), 2000)

   def test_apple_source(self):
      for topic, card in every_card():
         with self.subTest(topic):
            self.assertTrue(card["source"].startswith("https://support.apple.com/"), card["source"])

   def test_review_date(self):
      today = datetime.date.today()
      oldest = today - datetime.timedelta(days=365)
      for topic, card in every_card():
         with self.subTest(topic):
            if card["reviewed"] is None:
               continue

            self.assertRegex(card["reviewed"], r"^\d{4}-\d{2}-\d{2}$")
            reviewed = datetime.date.fromisoformat(card["reviewed"])
            self.assertLessEqual(reviewed, today)
            self.assertGreaterEqual(reviewed, oldest)

   def test_no_long_dashes(self):
      for name in card_files():
         with self.subTest(name):
            with open(os.path.join(ROOT, "cards", name), encoding="utf-8") as saved:
               text = saved.read()

            for dash in DASHES:
               self.assertNotIn(dash, text)


class Checkup(unittest.TestCase):

   def test_the_checkup_card_names_calls_that_exist(self):
      text = " ".join(dict(every_card())["checkup"]["next"])
      for kind in ("space", "backup", "startup", "memory", "power", "processes"):
         self.assertIn(kind, text.split("observe kind=")[1].split("diagnose")[0])
         self.assertIsNone(registry.problem("observe", {"kind": kind}))

      self.assertIn("diagnose area=software depth=check", text)


class OldTopics(unittest.TestCase):

   def setUp(self):
      self.mapping = load("tests", "old-topics.json")

   def entries(self):
      return [(section, key, value) for section, values in self.mapping.items() for key, value in values.items()]

   def test_counts(self):
      self.assertEqual({section: len(values) for section, values in self.mapping.items()}, MAP_COUNTS)

   def test_every_goal_is_listed(self):
      self.assertEqual(set(self.mapping["goals"]), {"g%03d" % number for number in range(1, 201)})

   def test_each_entry_is_one_card_or_one_reason(self):
      for section, key, value in self.entries():
         with self.subTest(section + " " + key):
            self.assertIn(set(value), ({"card"}, {"dropped"}))

   def test_mapped_cards_exist(self):
      for section, key, value in self.entries():
         if "card" in value:
            with self.subTest(section + " " + key):
               self.assertTrue(os.path.isfile(os.path.join(ROOT, "cards", value["card"] + ".json")), value["card"])

   def test_dropped_reasons(self):
      for section, key, value in self.entries():
         if "dropped" in value:
            with self.subTest(section + " " + key):
               self.assertGreaterEqual(len(value["dropped"].split()), 5)


if __name__ == "__main__":
   unittest.main()
