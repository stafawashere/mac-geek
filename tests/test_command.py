import json
import os
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import helper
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
