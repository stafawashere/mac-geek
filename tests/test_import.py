"""Import tests. tests/profiles/saved-by-4.3.0.json was written by the real 4.3.0 code from made-up answers."""
import copy
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

import helper
import memory
import store

TOOL = os.path.join(helper.ROOT, "tools", "import-v4")
with open(os.path.join(helper.ROOT, "tests", "profiles", "saved-by-4.3.0.json")) as saved_profile:
   OLD = json.load(saved_profile)

loader = importlib.machinery.SourceFileLoader("import_v4", TOOL)
import_v4 = importlib.util.module_from_spec(importlib.util.spec_from_loader("import_v4", loader))
sys.dont_write_bytecode = True
loader.exec_module(import_v4)

MAC = {"hw.model": "Mac14,9", "kern.osproductversion": "27.4"}
CURRENT = {"path-bar": "on", "recent-apps": "off", "hide-dock": "off", "status-bar": "unset", "magnify": "unset", "minimize-app": "unset"}


def journal():
   return store.Store("changes.json", list)


def stop_at(point):
   """End this process, without any cleanup, just before the numbered disk step."""
   steps = [0]

   def stopping(real):
      def step(*arguments, **fields):
         steps[0] += 1
         if steps[0] == point:
            os._exit(9)

         return real(*arguments, **fields)

      return step

   for name in ("fsync", "replace", "unlink", "mkdir"):
      setattr(os, name, stopping(getattr(os, name)))


class ImportTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.current = dict(CURRENT)
      preferences = types.SimpleNamespace(read=lambda setting: self.current[setting])
      change = types.SimpleNamespace(history=lambda: journal().load() or [], clear=self.clear)
      for patch in (
         mock.patch.dict(sys.modules, {"preferences": preferences, "change": change}),
         mock.patch("observe.sysctl_text", side_effect=MAC.get),
         mock.patch("memory.today", return_value="2026-12-21"),
      ):
         patch.start()
         self.addCleanup(patch.stop)

      self.old = os.path.join(self.data, "optimal-v1", "profile.json")

   @staticmethod
   def clear():
      count = len(journal().load() or [])
      journal().remove()

      return count

   def put(self, value=OLD, mode=0o600):
      os.makedirs(os.path.dirname(self.old), 0o700, exist_ok=True)
      raw = value if isinstance(value, bytes) else json.dumps(value).encode()
      with open(self.old, "wb") as target:
         target.write(raw)

      os.chmod(self.old, mode)
      os.utime(self.old, ns=(1796000000000000000, 1796000000000000000))

   def state(self):
      found = os.lstat(self.old)
      with open(self.old, "rb") as target:
         return target.read(), found.st_mode, found.st_mtime_ns, found.st_ctime_ns, found.st_ino, os.listdir(os.path.dirname(self.old))

   def run_import(self, is_agreed=True):
      return import_v4.run(None, is_agreed)

   def refused(self, status, words):
      with self.assertRaises(store.Refusal) as caught:
         self.run_import()

      self.assertEqual(caught.exception.status, status)
      self.assertIn(words, str(caught.exception))
      self.assertFalse(os.path.exists(os.path.join(self.data, "profile.json")))
      self.assertFalse(os.path.exists(os.path.join(self.data, "changes.json")))

   def kept(self):
      return memory.profile().load()

   def told(self):
      return sorted((row["on"], row["problem"], row["tried"], row["result"]) for row in self.kept()["episodes"])

   def test_real_profile_is_copied_and_every_skipped_row_is_counted(self):
      self.put()
      before = self.state()
      result = self.run_import()

      self.assertEqual(result, {
         "status": "imported",
         "copied": {"preferences": 2, "episodes": 4, "changes": 1},
         "skipped": {
            "preferences": {"other_scope": 1},
            "episodes": {"no_outcome": 6, "unfinished": 1},
            "changes": {"value_changed": 1, "undone": 1},
         },
         "left_in_old_file": ["active", "revisions"],
      })
      self.assertEqual(self.kept()["preferences"], {
         "tone": {"value": "brief", "from": "imported", "on": "2026-12-03"},
         "priority": {"value": "speed", "from": "imported", "on": "2026-12-01"},
      })
      self.assertEqual(self.told(), [
         ("2026-12-01", "visit about memory", "pressure (noted as helped)", "fixed"),
         ("2026-12-03", "mic (app, call)", "not recorded in 4.3.0", "not-fixed"),
         ("2026-12-03", "visit about memory", "quit-one (noted as worse)", "worse"),
         ("2026-12-03", "wifi (system, travel)", "not recorded in 4.3.0", "fixed"),
      ])
      self.assertEqual({(row["model"], row["os"]) for row in self.kept()["episodes"]}, {("Mac14,9", "27.4")})

      row, = journal().load()
      self.assertRegex(row.pop("id"), "^[0-9a-f]{8}$")
      self.assertEqual(row, {"on": "2026-12-03", "setting": "path-bar", "before": "off", "after": "on", "state": "applied"})
      self.assertEqual(self.state(), before)

   def test_without_a_yes_nothing_is_written(self):
      self.put()
      before = self.state()
      result = self.run_import(is_agreed=False)

      self.assertEqual((result["status"], result["copied"]), ("preview", {"preferences": 2, "episodes": 4, "changes": 1}))
      self.assertEqual(os.listdir(self.data), ["optimal-v1"])
      self.assertEqual(self.state(), before)

   def test_second_import_adds_nothing(self):
      self.put()
      self.run_import()
      kept, rows = self.kept(), journal().load()
      again = self.run_import()

      self.assertEqual(again["copied"], {"preferences": 0, "episodes": 0, "changes": 0})
      self.assertEqual((self.kept(), journal().load()), (kept, rows))

   def test_deleted_or_changed_rows_do_not_come_back(self):
      self.put()
      self.run_import()
      memory.forget("one", "tone")
      memory.forget("one", "e1")
      memory.remember("priority", "calm")
      journal().save([])
      kept = self.kept()
      again = self.run_import()

      self.assertEqual(again["copied"], {"preferences": 0, "episodes": 0, "changes": 0})
      self.assertEqual((self.kept(), journal().load()), (kept, []))
      self.assertNotIn("tone", json.dumps(kept))

   def test_forget_all_also_removes_the_record_of_the_import(self):
      self.put()
      self.run_import()
      memory.forget("all")
      left = [name for name in os.listdir(self.data) if name != "optimal-v1" and os.path.getsize(os.path.join(self.data, name))]

      self.assertEqual(left, [])
      self.assertEqual(self.run_import()["copied"], {"preferences": 2, "episodes": 4, "changes": 1})

   def test_a_stop_at_any_disk_step_is_completed_by_a_second_run(self):
      self.put()
      self.run_import()
      clean = self.told(), self.kept()["preferences"], self.kept()["imported"], journal().load()
      point = 0
      status = 9
      while status == 9:
         point += 1
         memory.forget("all")
         child = os.fork()
         if child == 0:
            stop_at(point)
            self.run_import()
            os._exit(0)

         status = os.WEXITSTATUS(os.waitpid(child, 0)[1])
         with self.subTest(point=point):
            self.run_import()
            self.assertEqual((self.told(), self.kept()["preferences"], self.kept()["imported"], journal().load()), clean)
            self.assertEqual([name for name in os.listdir(self.data) if name.startswith(".profile.json-")], [])

      self.assertEqual(status, 0)
      self.assertGreater(point, 6)

   def test_newer_preference_in_the_new_profile_is_kept(self):
      self.put()
      memory.remember("tone", "normal")
      result = self.run_import()

      self.assertEqual(result["skipped"]["preferences"]["newer_kept"], 1)
      self.assertEqual(self.kept()["preferences"]["tone"]["value"], "normal")

   def test_newer_preference_in_the_old_profile_wins(self):
      self.put()
      with mock.patch("memory.today", return_value="2026-12-02"):
         memory.remember("tone", "normal")

      self.run_import()
      self.assertEqual(self.kept()["preferences"]["tone"]["value"], "brief")

   def test_unknown_date_is_kept_as_unknown(self):
      self.put({**OLD, "choices": []})
      self.run_import()
      self.assertEqual(self.kept()["preferences"]["tone"], {"value": "brief", "from": "imported", "on": None})
      self.assertEqual(memory.recall()["preferences"]["tone"]["on"], None)

   def test_handoff_without_a_failed_test_has_no_outcome(self):
      for facts in (None, ["after", "test", "reported", "low", "unclear"], ["after", "test", "reported", "low", "working"], ["after", "correction", "reported", "low", "failed"]):
         with self.subTest(facts=facts):
            row = copy.deepcopy(OLD["incidents"][0])
            row["events"] += [{"date": "2026-12-04", "seq": 2, "facts": facts}] if facts else []
            row["events"] = row["events"] if facts else []
            self.assertIsNone(import_v4.incident_outcome(row))

   def test_unknown_mac_stays_unknown(self):
      old = copy.deepcopy(OLD)
      old["machine"] = {}
      old["runs"] = []
      self.put(old)
      self.run_import()
      rows = {row["problem"]: row for row in self.kept()["episodes"]}

      self.assertEqual((rows["mic (app, call)"]["model"], rows["mic (app, call)"]["os"]), (None, None))
      self.assertIsNone(rows["visit, topic not recorded"]["model"])
      self.assertTrue(all(row["context_only"] for row in memory.recall()["episodes"]))

   def test_only_the_last_change_of_a_setting_on_this_mac_is_copied(self):
      first, second = copy.deepcopy(OLD["changes"][:2])
      again = {**first, "id": "aaaaaaaaaaaa", "date": "2026-12-04"}
      back = {**first, "id": "bbbbbbbbbbbb", "before": "on", "after": "off"}
      undated = {name: value for name, value in first.items() if name != "date"}
      stuck = {**first, "id": "cccccccccccc", "state": "pending"}
      cases = (
         ([first, back, again], 1, {"superseded": 2}),
         ([first, stuck], 0, {"superseded": 1, "unfinished": 1}),
         ([{**first, "machine": {"model": "Mac16,1"}}], 0, {"other_or_unknown_mac": 1}),
         ([{name: value for name, value in first.items() if name != "machine"}], 0, {"other_or_unknown_mac": 1}),
         ([undated], 0, {"no_date": 1}),
         ([second], 0, {"value_changed": 1}),
      )
      for rows, count, skipped in cases:
         with self.subTest(skipped=skipped):
            memory.forget("all")
            self.put({**OLD, "changes": rows})
            result = self.run_import()
            self.assertEqual((result["copied"]["changes"], result["skipped"]["changes"]), (count, skipped))

   def test_change_made_by_the_new_version_is_not_joined_by_an_older_one(self):
      self.put()
      newer = {"id": "0000000a", "on": "2026-12-20", "setting": "path-bar", "before": "off", "after": "on", "state": "applied"}
      journal().save([newer])
      result = self.run_import()

      self.assertEqual(result["skipped"]["changes"]["superseded"], 1)
      self.assertEqual(journal().load(), [newer])

   def test_expired_rows_and_rows_without_room_are_counted(self):
      self.put()
      with mock.patch("memory.today", return_value="2027-12-02"):
         self.assertEqual(self.run_import(is_agreed=False)["skipped"]["episodes"]["expired"], 1)

      with memory.editing() as kept:
         for turn in range(198):
            row = {"on": "2026-11-01", "problem": "own " + str(turn), "tried": "x", "result": "fixed", "os": None, "model": None}
            memory.add_episode(kept, row)

      result = self.run_import()
      self.assertEqual((result["copied"]["episodes"], result["skipped"]["episodes"]["no_room"]), (2, 2))
      self.assertEqual(sum(row["problem"].startswith("own") for row in self.kept()["episodes"]), 198)

   def test_sealed_profile_is_refused_with_the_way_to_open_it(self):
      self.put(b"OMX1:" + b"0" * 32 + b":gAAAAA")
      before = self.state()
      self.refused("sealed", "--sealed --include-private inspect")
      self.assertEqual(self.state(), before)

   def test_damaged_profile_is_refused_whole(self):
      def broken(section, **fields):
         changed = copy.deepcopy(OLD)
         changed[section][-1].update(fields)

         return changed

      for value in (
         b"", b"{", b'{"schema": 1}', b'{"schema": 1, "schema": 1}',
         {name: value for name, value in OLD.items() if name != "schema"},
         {**OLD, "schema": True},
         {**OLD, "prefs": {"tone": "loud"}},
         {**OLD, "active": 5},
         broken("choices", value="loud"), broken("choices", date="2026-02-30"), broken("events", result="great"),
         broken("incidents", state="closed"), broken("incidents", events=[5]), broken("changes", key="secret"), broken("changes", after=[]),
         broken("runs", scope=[9]), broken("runs", id=None),
      ):
         with self.subTest(value=str(value)[:40]):
            self.put(value)
            before = self.state()
            self.refused("damaged", "Restore it from a backup")
            self.assertEqual(self.state(), before)

   def test_unknown_schema_is_refused(self):
      self.put({**OLD, "schema": 4})
      before = self.state()
      self.refused("unknown_schema", "Open it with the version that wrote it")
      self.assertEqual(self.state(), before)

   def test_linked_or_shared_profile_is_refused(self):
      other = os.path.join(os.path.dirname(self.data), "other.json")
      for kind in ("symbolic", "hard", "shared"):
         with self.subTest(kind):
            self.put(mode=0o644 if kind == "shared" else 0o600)
            if kind == "hard":
               os.link(self.old, other)
            elif kind == "symbolic":
               os.rename(self.old, other)
               os.symlink(other, self.old)

            before = self.state()
            self.refused("unsafe_data", "chmod 600")
            self.assertEqual(self.state(), before)
            os.unlink(self.old)
            if os.path.exists(other):
               os.unlink(other)

   def test_missing_profile_creates_nothing(self):
      self.refused("nothing_to_import", "--from")
      self.assertFalse(os.path.exists(self.data))
      os.makedirs(os.path.dirname(self.old), 0o700)
      self.refused("nothing_to_import", "--from")

   def test_damaged_new_files_stop_the_import(self):
      self.put()
      for name in ("profile.json", "changes.json"):
         with self.subTest(name):
            path = os.path.join(self.data, name)
            with open(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600), "w") as target:
               target.write("{")

            with self.assertRaises(store.Refusal) as caught:
               self.run_import()

            self.assertEqual(caught.exception.status, "damaged")
            self.assertEqual({"profile.json", "changes.json"} & set(os.listdir(self.data)), {name})
            os.unlink(path)

   def test_command_prints_one_line_and_an_exit_code(self):
      def command(*arguments, **environment):
         return subprocess.run([TOOL, *arguments], capture_output=True, text=True, timeout=30, env={**os.environ, **environment})

      self.put(b"OMX1:x")
      for arguments, status in (
         (["--from", self.data, "--yes"], "sealed"),
         (["--from", os.path.dirname(self.data)], "nothing_to_import"),
         ([], "sealed"),
         (["--now"], "refused"),
         (["--from"], "refused"),
      ):
         with self.subTest(arguments=arguments):
            done = command(*arguments)
            self.assertEqual((json.loads(done.stdout)["status"], done.stdout.count("\n"), done.returncode, done.stderr), (status, 1, 2, ""))

      done = command(MAC_GEEK_XCODE_SELECT="/usr/bin/false", MAC_GEEK_PYTHON_SEARCH="")
      self.assertEqual((json.loads(done.stdout)["status"], done.returncode), ("unsupported", 3))


if __name__ == "__main__":
   unittest.main()
