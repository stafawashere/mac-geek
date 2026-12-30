"""The awake engine and its front, run for real in a cache folder of their own."""
import concurrent.futures
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import helper
import engine
import registry

READY_SECONDS = 30


class EngineCase(unittest.TestCase):
   root = helper.ROOT

   def setUp(self):
      holder = tempfile.mkdtemp(prefix="mge", dir="/tmp")
      self.addCleanup(shutil.rmtree, holder, ignore_errors=True)
      self.holder = os.path.realpath(holder)
      self.cache = os.path.join(self.holder, "c")
      self.addCleanup(self.stop)

   def ask(self, *words, **settings):
      chosen = {"MAC_GEEK_ENGINE": "on", "MAC_GEEK_CACHE": self.cache, "MAC_GEEK_DATA": os.path.join(self.holder, "data"), **settings}
      done = subprocess.run([os.path.join(self.root, "bin", "mac-geek"), *words], capture_output=True, text=True, timeout=40, env={**os.environ, **chosen})

      return done.stdout, done.returncode

   def sockets(self):
      return [path for path in glob.glob(os.path.join(self.cache, "engine-*")) if not path.endswith(".lock")]

   def process(self):
      with open(glob.glob(os.path.join(self.cache, "engine-*.lock"))[0]) as lock:
         return int(lock.read())

   def engines(self):
      """Every engine of this test, also one that is still starting."""
      running = subprocess.run(["/bin/ps", "-axwwEo", "pid=,command="], capture_output=True, text=True).stdout

      return [int(line.split()[0]) for line in running.splitlines() if "engine.py" in line and self.cache in line]

   def stop(self):
      for _ in range(3):
         for process in self.engines():
            try:
               os.kill(process, signal.SIGKILL)
            except ProcessLookupError:
               pass

         time.sleep(0.1)

   def wait(self, is_reached, what):
      until = time.monotonic() + READY_SECONDS
      while not is_reached():
         self.assertLess(time.monotonic(), until, what)
         time.sleep(0.05)

   def wake(self, **settings):
      self.ask("guide", "topic=slow", **settings)
      self.wait(self.sockets, "the engine did not start")

   def calls(self, folder="data"):
      with open(os.path.join(self.holder, folder, "calls.json"), encoding="utf-8") as saved:
         return json.load(saved)


class AnswerTest(EngineCase):
   def test_an_awake_engine_gives_the_answers_of_a_new_start(self):
      self.wake()
      before = self.process()
      for words in (("find_recipe", "words=zip a file"), ("find_recipe", "words=caf\u00e9 \U0001f600"), ("find_recipe", "words="), ("find_recipe",), ("guide", "topic=slow"), ("guide", "topic=nope"), ("guide", "topic=slow", "topic=slow"), ("recall",)):
         with self.subTest(words=words):
            self.assertEqual(self.ask(*words), self.ask(*words, MAC_GEEK_ENGINE="off"))

      self.assertEqual(self.process(), before)

   def test_the_front_itself_answers_when_the_engine_is_awake(self):
      self.wake()
      front = os.path.join(self.cache, engine.front_name())
      environment = {**os.environ, "MAC_GEEK_DATA": os.path.join(self.holder, "data")}
      done = subprocess.run([front, self.cache, self.root, "1", "guide", "topic=slow"], capture_output=True, text=True, env=environment)
      self.assertEqual((done.returncode, json.loads(done.stdout)["status"]), (engine.ANSWERED, "ok"))
      refused = subprocess.run([front, self.cache, self.root, "1", "press", "app=Finder", "target=button:x"], capture_output=True, text=True, env=environment)
      self.assertEqual((refused.returncode, refused.stdout), (99, ""))

   def test_each_caller_keeps_its_own_data_and_session(self):
      self.wake()
      self.ask("remember", "field=tone", "value=brief", MAC_GEEK_DATA=os.path.join(self.holder, "one"))
      kept = [json.loads(self.ask("recall", MAC_GEEK_DATA=os.path.join(self.holder, name))[0])["preferences"] for name in ("one", "two", "one")]
      self.assertEqual([bool(row) for row in kept], [True, False, True])
      for session in ("first", "second"):
         self.ask("guide", "topic=slow", CLAUDE_CODE_SESSION_ID=session)
         self.ask("guide", "topic=slow", CLAUDE_CODE_SESSION_ID=session, MAC_GEEK_ENGINE="off")

      without = {name: value for name, value in os.environ.items() if name != "CLAUDE_CODE_SESSION_ID"}
      with mock.patch.dict(os.environ, without, clear=True):
         self.ask("guide", "topic=slow")
         self.ask("guide", "topic=slow", MAC_GEEK_ENGINE="off")

      last = [row["s"] for row in self.calls()[-2:]]
      self.assertEqual(last[0], last[1], "the calling process stands in for a session without a name")
      self.ask("guide", "topic=slow", CLAUDE_CODE_SESSION_ID="")
      self.ask("guide", "topic=slow", CLAUDE_CODE_SESSION_ID="", MAC_GEEK_ENGINE="off")
      empty = [row["s"] for row in self.calls()[-2:]]
      self.assertEqual(empty[0], empty[1], "an empty name counts as none")
      named = [row["s"] for row in self.calls()[-8:-4]]
      self.assertEqual((named[0] == named[1], named[2] == named[3], named[1] == named[2]), (True, True, False), named)


class CallerTest(EngineCase):
   """macOS gives rights to the app behind a program, and the engine has those of the app that started it."""

   def front(self, *before):
      command = [os.path.join(self.cache, engine.front_name()), self.cache, self.root, "1", "guide", "topic=slow"]

      return subprocess.run([*before, *command], capture_output=True, text=True).returncode

   def test_a_caller_with_other_rights_is_not_answered_and_ends_the_engine(self):
      self.wake()
      self.assertEqual(self.front(), engine.ANSWERED)
      alone = (
         "import ctypes, os, sys; mac = ctypes.CDLL(None); choice = ctypes.c_void_p(); mac.posix_spawnattr_init(ctypes.byref(choice)); "
         "mac.responsibility_spawnattrs_setdisclaim(ctypes.byref(choice), 1); words = [word.encode() for word in sys.argv[1:]]; number = ctypes.c_int(); "
         "listed = lambda items: (ctypes.c_char_p * (len(items) + 1))(*items, None); "
         "mac.posix_spawn(ctypes.byref(number), words[0], None, ctypes.byref(choice), listed(words), listed([b'HOME=' + os.environb[b'HOME']])); "
         "sys.exit(os.waitpid(number.value, 0)[1] >> 8)"
      )
      self.assertEqual(self.front("/usr/bin/python3", "-I", "-c", alone), 99)
      self.wait(lambda: not self.sockets(), "the engine stayed")

   def test_a_sandboxed_caller_is_not_answered(self):
      self.wake()
      self.assertEqual(self.front("/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)"), 99)
      self.assertEqual(self.front(), engine.ANSWERED)

   def test_no_engine_starts_inside_a_sandbox(self):
      settings = {**os.environ, "MAC_GEEK_ENGINE": "on", "MAC_GEEK_CACHE": self.cache}
      subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", helper.COMMAND, "guide", "topic=slow"], capture_output=True, env=settings, check=True)
      time.sleep(1.5)
      self.assertEqual(self.sockets(), [])

   def test_what_takes_long_or_may_be_old_keeps_the_usual_way(self):
      for words in (["see", "app=Finder", "part=words"], ["observe", "kind=displays"], ["observe", "kind=audio"], ["press"], []):
         self.assertFalse(engine.is_served(words), words)

      self.assertFalse(engine.is_served(["see", '{"app":"Finder","part":"words"}']))

      for words in (["see", "app=Finder"], ["see", "app=Finder", "part=list"], ["observe", "kind=memory"], ["windows"], ["observe"]):
         self.assertTrue(engine.is_served(words), words)

   def test_a_changed_dock_ends_the_engine_before_it_lists_windows(self):
      known = (engine.sources(), {"tilesize": "48"})
      with mock.patch.object(engine, "dock", return_value={"tilesize": "64"}):
         self.assertEqual((engine.is_current(["windows"], known), engine.is_current(["guide"], known)), (False, True))

      with mock.patch.object(engine, "dock", return_value={"tilesize": "48"}):
         self.assertTrue(engine.is_current(["windows"], known))


class FailureTest(EngineCase):
   def test_a_damaged_front_does_not_stand_in_the_way(self):
      self.wake()
      front = os.path.join(self.cache, engine.front_name())
      with open(front, "rb") as source:
         whole = source.read()

      for name, damage in {"empty": b"", "cut short": whole[:5000], "words": b"exit 0\\n"}.items():
         with self.subTest(name):
            os.unlink(front)
            with open(front, "wb") as target:
               target.write(damage)

            os.chmod(front, 0o700)
            output, code = self.ask("guide", "topic=slow")
            self.assertEqual((json.loads(output or "{}").get("status"), code), ("ok", 0))

      os.kill(self.process(), signal.SIGKILL)
      self.ask("guide", "topic=slow")
      self.wait(lambda: os.path.getsize(front) == len(whole), "the front was not built again")

   def test_an_old_engine_leaves_the_socket_of_a_new_one(self):
      self.wake(MAC_GEEK_ENGINE_IDLE="2")
      path = self.sockets()[0]
      os.unlink(path)
      with open(path, "w") as other:
         other.write("a new one")

      self.wait(lambda: not self.engines(), "the engine stayed")
      self.assertTrue(os.path.exists(path))

   def test_a_frozen_engine_does_not_hold_up_an_answer(self):
      self.wake()
      os.kill(self.process(), signal.SIGSTOP)
      began = time.monotonic()
      output, code = self.ask("guide", "topic=slow")
      self.assertEqual((json.loads(output)["status"], code), ("ok", 0))
      self.assertLess(time.monotonic() - began, 5)

   def test_a_dead_engine_is_replaced(self):
      self.wake()
      before = self.process()
      os.kill(before, signal.SIGKILL)
      self.assertEqual(self.ask("guide", "topic=slow")[1], 0)
      self.wait(lambda: self.process_or_none() not in (None, before), "no new engine")

   def process_or_none(self):
      try:
         return self.process()
      except ValueError:
         return None

   def test_many_first_commands_leave_one_engine(self):
      with concurrent.futures.ThreadPoolExecutor(6) as pool:
         answers = list(pool.map(lambda _: self.ask("guide", "topic=slow"), range(6)))

      self.assertEqual(len(set(answers)), 1)
      self.wait(self.sockets, "the engine did not start")
      time.sleep(1)
      self.assertEqual(len(self.engines()), 1)

   def test_an_engine_nobody_asks_ends_and_cleans_up(self):
      self.wake(MAC_GEEK_ENGINE_IDLE="1")
      process = self.process()
      self.wait(lambda: not self.sockets(), "the engine stayed")
      self.wait(lambda: subprocess.run(["/bin/ps", "-p", str(process)], capture_output=True).returncode != 0, "the process stayed")

   def test_switched_off_means_no_engine(self):
      self.ask("guide", "topic=slow", MAC_GEEK_ENGINE="off")
      time.sleep(1)
      self.assertEqual(glob.glob(os.path.join(self.cache, "engine-*")), [])


class ChangeTest(EngineCase):
   def test_changed_files_are_used_at_once(self):
      self.root = os.path.join(self.holder, "copy")
      shutil.copytree(helper.ROOT, self.root, ignore=shutil.ignore_patterns(".git", ".claude", "__pycache__", "tests"), symlinks=True)
      self.wake()
      card = os.path.join(self.root, "core", "guide.py")
      with open(card, encoding="utf-8") as source:
         text = source.read()

      with open(card, "w", encoding="utf-8") as target:
         target.write(text + "\n\ndef guide(topic):\n   return {\"status\": \"ok\", \"topic\": \"changed\"}\n")

      self.assertEqual(json.loads(self.ask("guide", "topic=slow")[0])["topic"], "changed")


class RuleTest(unittest.TestCase):
   def launcher(self):
      with open(helper.COMMAND, encoding="utf-8") as source:
         return source.read()

   def test_only_reading_operations_are_served(self):
      self.assertEqual([name for name in engine.SERVED if not registry.OPERATIONS[name]["read_only"]], [])

   def test_the_launcher_asks_for_the_same_operations(self):
      asked = re.search(r"(?m)^   ([a-z_ |]+)\)$", self.launcher()).group(1)
      self.assertEqual(tuple(sorted(asked.split(" | "))), engine.SERVED)

   def test_the_launcher_names_the_front_made_from_this_source(self):
      self.assertIn("/" + engine.front_name() + "\n", self.launcher())

   def test_both_sides_pass_the_same_settings(self):
      with open(engine.front_source(), encoding="utf-8") as source:
         passed = re.search(r"PASSED\[\] = \{(.+?), NULL\}", source.read()).group(1)

      self.assertEqual(tuple(json.loads("[" + passed + "]")), engine.PASSED)


if __name__ == "__main__":
   unittest.main()
