import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import helper
import cli
import observe
import registry
import store


class CommandTest(unittest.TestCase):
   def test_a_command_run_by_a_test_is_logged_in_the_test_folder(self):
      helper.mac_geek("guide", "topic=slow")
      self.assertNotIn(".claude", store.data_root())
      with open(os.path.join(store.data_root(), "calls.json"), encoding="utf-8") as saved:
         self.assertEqual(json.load(saved)[-1]["op"], "guide")

   def test_first_reading_and_card_work_end_to_end(self):
      reading, code = helper.mac_geek("observe", "kind=memory")
      self.assertEqual((code, reading["status"], reading["missing"]), (0, "ok", []))

      card, code = helper.mac_geek("guide", "topic=slow")
      self.assertEqual((code, card["status"], card["topic"]), (0, "ok", "slow"))

   def test_bad_input_is_refused_before_any_handler_runs(self):
      cases = [
         ("nothing",),
         ("observe",),
         ("observe", "kind=../memory"),
         ("observe", "kind=memory", "kind=memory"),
         ("observe", "kind=memory", "extra=1"),
         ("observe", "memory"),
         ("undo", "change=../../x"),
         ("apply_setting", "setting=path-bar", "value=on"),
         ("apply_setting", "setting=path-bar", "value=on", "expect=maybe"),
         ("remember", "field=password", "value=x"),
         ("remember", "field=problem", "value=" + "x" * 121),
         ("remember", "field=problem", "value=two\nlines"),
         ("remember", "field=problem", "value=red \x1b[31m text"),
      ]
      for case in cases:
         with self.subTest(case=case):
            result, code = helper.mac_geek(*case)
            self.assertEqual((result["status"], code), ("refused", 2))

   def test_internal_error_is_reported_without_its_text(self):
      with mock.patch("observe.observe", side_effect=RuntimeError("private detail")):
         result, is_error = registry.respond("observe", {"kind": "memory"})

      self.assertTrue(is_error)
      self.assertEqual(result["status"], "failed")
      self.assertNotIn("private detail", registry.encode(result))


class FieldNamesTest(unittest.TestCase):
   def test_every_other_name_leads_to_a_listed_field(self):
      for name, others in registry.ALSO_CALLED.items():
         listed = registry.OPERATIONS[name]["properties"]()
         for other, (field, _) in others.items():
            self.assertEqual((other in listed, field in listed), (False, True), (name, other))

      for name, fields in registry.ALSO_SAID.items():
         for field, values in fields.items():
            listed = registry.OPERATIONS[name]["properties"]()[field]["enum"]
            self.assertEqual((set(values) & set(listed), set(values.values()) - set(listed)), (set(), set()))

   def test_near_names_and_values_are_taken_as_the_listed_ones(self):
      cases = (
         ("find_element", {"app": "Finder", "words": "Trash"}, {"app": "Finder", "text": "Trash"}),
         ("press", {"app": "Finder", "title": "Details"}, {"app": "Finder", "control": "any:Details"}),
         ("press", {"app": "Finder", "title": "button:Save"}, {"app": "Finder", "control": "button:Save"}),
         ("press", {"app": "Finder", "key": "cmd+n"}, {"app": "Finder", "control": "key:cmd+n"}),
         ("press", {"app": "Finder", "keys": "key:cmd+n"}, {"app": "Finder", "control": "key:cmd+n"}),
         ("wait_for", {"app": "Finder", "control": "sheet", "state": "present"}, {"app": "Finder", "control": "sheet", "state": "appears"}),
      )
      for name, given, meant in cases:
         with self.subTest(given=given):
            self.assertEqual(registry.understood(name, given), meant)

      found, listed = (registry.respond("find_recipe", {field: "zip a file"})[0] for field in ("query", "words"))
      self.assertEqual((found["status"], found["recipes"]), ("ok", listed["recipes"]))

   def test_two_names_for_one_field_are_refused_and_a_strange_one_is_named(self):
      for fields in ({"query": "zip", "words": "mail"}, {"query": "zip", "search": "mail"}):
         self.assertEqual(registry.respond("find_recipe", fields)[0]["status"], "refused")

      result, _ = registry.respond("windows", {"colour": "red"})
      self.assertEqual(result["status"], "refused")
      self.assertTrue(result["reason"].startswith("windows has no field colour. Use: windows"), result)

   def test_fields_can_come_as_one_json_table(self):
      self.assertEqual(cli.parse(['{"app":"Finder","limit":60}']), {"app": "Finder", "limit": "60"})
      self.assertEqual(cli.parse(['{"steps":[{"do":"see"}]}']), {"steps": '[{"do": "see"}]'})
      for damaged in ('{"app":"Finder","app":"Mail"}', '{"app":', "{}x", '{"app":' + "[" * 100000):
         self.assertIsNone(cli.parse([damaged]), damaged)

      self.assertEqual(registry.respond("windows", cli.parse(['{"app":true}']))[0]["status"], "refused")

   def test_an_area_without_a_depth_is_checked(self):
      with mock.patch("diagnose.examine", side_effect=RuntimeError) as examined:
         registry.respond("diagnose", {"area": "storage"})

      examined.assert_called_once_with("storage", "check", None)


class StartTest(unittest.TestCase):
   def test_a_search_loads_nothing_that_only_other_work_needs(self):
      code = "import sys; sys.path.insert(0, 'core'); import registry; found = registry.respond('find_recipe', {'words': 'zip a file'})[0]; print(found['status'], *sys.modules)"
      done = subprocess.run([sys.executable, "-B", "-I", "-S", "-c", code], cwd=helper.ROOT, env=os.environ, capture_output=True, text=True, timeout=30)
      status, *loaded = done.stdout.split()
      self.assertEqual((status, "catalogue" in loaded), ("ok", True), done.stderr)
      self.assertEqual(sorted({"datetime", "platform", "plistlib", "secrets", "shutil", "subprocess", "tempfile"}.intersection(loaded)), [])


class LauncherTest(unittest.TestCase):
   def script(self, folder, name, body):
      path = os.path.join(folder, name)
      with open(path, "w") as target:
         target.write("#!/bin/sh\n" + body)

      os.chmod(path, stat.S_IRWXU)
      return path

   def test_no_developer_tools_and_no_python_returns_unsupported(self):
      with tempfile.TemporaryDirectory() as folder:
         missing = self.script(folder, "xcode-select", "exit 2\n")
         result, code = helper.mac_geek("observe", "kind=memory", MAC_GEEK_XCODE_SELECT=missing, MAC_GEEK_PYTHON_SEARCH="")

      self.assertEqual((result["status"], code), ("unsupported", 3))

   def test_runs_through_links_and_with_a_search_path_for_cd(self):
      with tempfile.TemporaryDirectory() as folder:
         os.symlink(helper.COMMAND, os.path.join(folder, "first"))
         os.symlink("first", os.path.join(folder, "second"))
         cases = (([os.path.join(folder, "second")], folder), (["bin/mac-geek"], helper.ROOT))
         for command, start in cases:
            with self.subTest(command=command):
               environment = {**os.environ, "CDPATH": ".:" + helper.ROOT}
               done = subprocess.run([*command, "guide", "topic=slow"], cwd=start, env=environment, capture_output=True, text=True, timeout=30)
               self.assertEqual(json.loads(done.stdout)["status"], "ok")

   def test_accents_survive_an_older_terminal_language(self):
      with tempfile.TemporaryDirectory() as folder:
         environment = {**os.environ, "LC_ALL": "en_US.ISO8859-1", "MAC_GEEK_DATA": os.path.join(folder, "data")}
         words = "Sam\u2019s caf\u00e9 printer"
         command = [helper.COMMAND, "remember", "field=problem", "value=" + words, "tried=restart", "result=fixed"]
         done = subprocess.run(command, env=environment, capture_output=True, timeout=30)

      self.assertEqual(json.loads(done.stdout.decode("utf-8"))["stored"]["problem"], words)

   def test_compiled_code_is_kept_in_the_cache_and_never_beside_the_source(self):
      with tempfile.TemporaryDirectory() as folder:
         cache = os.path.join(folder, "new")
         result, _ = helper.mac_geek("guide", "topic=slow", MAC_GEEK_CACHE=cache)
         kept = [name for _, _, names in os.walk(os.path.join(cache, "compiled")) for name in names]
         self.assertEqual(stat.S_IMODE(os.stat(cache).st_mode), 0o700)

      self.assertEqual(result["status"], "ok")
      self.assertTrue([name for name in kept if name.startswith("registry.")], kept[:5])
      self.assertTrue(all(name.endswith(".pyc") for name in kept))

   def test_compiled_code_is_not_trusted_where_others_can_write(self):
      for shared in ("", "compiled"):
         with self.subTest(shared=shared), tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "compiled"))
            os.chmod(os.path.join(folder, shared), 0o777)
            result, _ = helper.mac_geek("guide", "topic=slow", MAC_GEEK_CACHE=folder)
            self.assertEqual((result["status"], os.listdir(os.path.join(folder, "compiled"))), ("ok", []))

   def test_a_cache_that_cannot_be_written_changes_nothing(self):
      with tempfile.TemporaryDirectory() as folder:
         os.chmod(folder, stat.S_IRUSR | stat.S_IXUSR)
         results = [helper.mac_geek("guide", "topic=slow", MAC_GEEK_CACHE=place)[0]["status"] for place in (folder, "/dev/null", "relative")]
         os.chmod(folder, stat.S_IRWXU)

      self.assertEqual(results, ["ok"] * 3)
      self.assertFalse(os.path.exists("relative"))

   def test_falls_back_to_another_python(self):
      with tempfile.TemporaryDirectory() as folder:
         missing = self.script(folder, "xcode-select", "exit 2\n")
         other = self.script(folder, "python3", "printf '{\"used\":\"other\"}'\n")
         result, _ = helper.mac_geek("observe", "kind=memory", MAC_GEEK_XCODE_SELECT=missing, MAC_GEEK_PYTHON_SEARCH=other)

      self.assertEqual(result, {"used": "other"})


class SideBySideTest(unittest.TestCase):
   def readers(self):
      def refused():
         raise observe.Unread("denied")

      def broken():
         raise KeyError("x")

      return ((("a", "b"), lambda: {"a": 1, "b": None}), (("c",), refused), (("d",), broken), (("e",), lambda: {"e": observe.Unread("timed_out")}), (("f",), lambda: {"f": []}))

   def test_the_answer_is_the_same_as_one_after_the_other(self):
      told, told_too = {}, {}
      self.assertEqual(observe.collect(self.readers(), told, at_once=4), observe.collect(self.readers(), told_too))
      self.assertEqual((told, list(told)), (told_too, list(told_too)))

   def test_readings_wait_side_by_side(self):
      together = threading.Barrier(3, timeout=5)
      meeting = tuple(((name,), lambda name=name: {name: together.wait() >= 0}) for name in "abc")
      self.assertEqual(observe.collect(meeting, at_once=3)["facts"], {"a": True, "b": True, "c": True})

   def test_a_diagnosis_reads_side_by_side(self):
      import diagnose

      with mock.patch("observe.collect", return_value={"status": "ok", "facts": {}, "missing": []}) as collected:
         diagnose.examine("speed", "glance")

      self.assertEqual(collected.call_args.kwargs, {"at_once": diagnose.AT_ONCE})


class CollectTest(unittest.TestCase):
   def reader(self, status):
      def fail():
         raise observe.Unread(status)

      return fail

   def test_each_status(self):
      good = (("a",), lambda: {"a": []})
      for status in ("denied", "unavailable", "timed_out"):
         bad = (("b",), self.reader(status))
         self.assertEqual(observe.collect([bad]), {"status": status, "facts": {"b": None}, "missing": ["b"]})
         self.assertEqual(observe.collect([good, bad]), {"status": "partial", "facts": {"a": [], "b": None}, "missing": ["b"]})

      self.assertEqual(observe.collect([good])["status"], "ok")

   def test_failed_command_is_never_empty_output(self):
      cases = [
         (("/usr/bin/false",), "unavailable"),
         (("/nonexistent",), "unavailable"),
         (("/etc/hosts",), "denied"),
         (("/bin/sh", "-c", "echo 'Operation not permitted' >&2; exit 1"), "denied"),
      ]
      for command, status in cases:
         with self.subTest(command=command):
            with self.assertRaises(observe.Unread) as caught:
               observe.run(*command)

            self.assertEqual(caught.exception.status, status)

   def test_time_limits_are_the_promised_ones(self):
      self.assertEqual((observe.COMMAND_SECONDS, observe.OPERATION_SECONDS), (6, 9))

      with mock.patch("subprocess.run", side_effect=OSError) as started, mock.patch("observe.deadline", None):
         with self.assertRaises(observe.Unread):
            observe.run("/usr/bin/true")

      self.assertEqual(started.call_args[1]["timeout"], 6)

   def test_slow_command_times_out(self):
      with mock.patch("observe.COMMAND_SECONDS", 0.2):
         with self.assertRaises(observe.Unread) as caught:
            observe.run("/bin/sleep", "5")

      self.assertEqual(caught.exception.status, "timed_out")


if __name__ == "__main__":
   unittest.main()
