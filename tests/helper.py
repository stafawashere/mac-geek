"""Shared test setup. Tests run the shipped code from this checkout."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
COMMAND = os.path.join(ROOT, "bin", "mac-geek")
sys.path.insert(0, os.path.join(ROOT, "core"))

shared_data = tempfile.mkdtemp()
atexit.register(shutil.rmtree, shared_data, ignore_errors=True)
os.environ["MAC_GEEK_DATA"] = shared_data
# Tests of the engine switch it on for themselves
os.environ["MAC_GEEK_ENGINE"] = "off"

import consent

# Tests give their yes at once. The ones about the wait set it back
READING_SECONDS, consent.READING_SECONDS = consent.READING_SECONDS, 0


def mac_geek(*arguments, **environment):
   """Run the real command. Returns the decoded result and the exit code."""
   done = subprocess.run([COMMAND, *arguments], capture_output=True, text=True, timeout=30, env={**os.environ, **environment})

   return json.loads(done.stdout), done.returncode


class DataFolder(unittest.TestCase):
   """Gives each test an empty data folder under the default macOS temporary folder."""

   def setUp(self):
      holder = tempfile.TemporaryDirectory()
      self.addCleanup(holder.cleanup)
      self.data = os.path.join(holder.name, "data")

      before = os.environ.get("MAC_GEEK_DATA")
      os.environ["MAC_GEEK_DATA"] = self.data
      self.addCleanup(self.restore, before)

   @staticmethod
   def restore(before):
      if before is None:
         os.environ.pop("MAC_GEEK_DATA", None)
      else:
         os.environ["MAC_GEEK_DATA"] = before
