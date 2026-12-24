"""Builds and runs the fixture app. A test that needs it is skipped with the reason when this Mac cannot show or read it."""
import atexit
import hashlib
import os
import plistlib
import shutil
import subprocess
import tempfile
import time
import unittest

import helper
import apps
import native
import screen

SOURCE = os.path.join(helper.ROOT, "tests", "fixture", "app.swift")
NAME = "MacGeekFixture" + str(os.getpid())


def program():
   """Compile once per source version, into the temporary folder."""
   with open(SOURCE, "rb") as source:
      version = hashlib.sha256(source.read()).hexdigest()[:12]

   place = os.path.join(tempfile.gettempdir(), "mac-geek-fixture-program-" + version)
   if os.path.exists(place):
      return place

   holder = tempfile.mkdtemp()
   built = os.path.join(holder, "fixture")
   try:
      done = subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-o", built, SOURCE], capture_output=True, text=True, timeout=120)
      if done.returncode != 0:
         raise RuntimeError(done.stderr)

      os.rename(built, place)
   finally:
      shutil.rmtree(holder)

   return place


def bundle():
   """An app with a name of its own for each test process, so modules can run side by side."""
   holder = os.path.join(tempfile.gettempdir(), NAME)
   started = os.path.join(holder, NAME + ".app", "Contents", "MacOS", NAME)
   if os.path.exists(started):
      return started

   os.makedirs(os.path.dirname(started))
   atexit.register(shutil.rmtree, holder, True)
   details = {"CFBundleName": NAME, "CFBundleIdentifier": "test.mac-geek." + NAME, "CFBundleExecutable": NAME}
   with open(os.path.join(holder, NAME + ".app", "Contents", "Info.plist"), "wb") as target:
      plistlib.dump(details, target)

   shutil.copy2(program(), started)

   return started


def refuse_full_screen():
   """A new window opens on another desktop than a full-screen app, and macOS does not list it from there."""
   front = next((app for app in apps.running() if app.is_active), None)
   window = native.attribute(native.application(front.process), "AXFocusedWindow") if front else None
   if isinstance(window, native.Held) and native.attribute(window, "AXFullScreen") is True:
      raise RuntimeError(front.name + " is in full screen, so the fixture window cannot be seen. Leave full screen and run this again.")


class Running:
   def __init__(self, is_shown=False):
      refuse_full_screen()
      descriptor, self.log = tempfile.mkstemp()
      os.close(descriptor)
      self.process = subprocess.Popen([bundle(), self.log, "shown" if is_shown else "hidden"], stderr=subprocess.DEVNULL)
      atexit.register(self.stop)
      try:
         self.wait_until(lambda: "ready" in self.notes())
         self.wait_until(lambda: apps.is_ready(apps.find(NAME)) and screen.roots(apps.find(NAME)))
      except RuntimeError:
         self.stop()
         raise

   def wait_until(self, check):
      give_up = time.monotonic() + 15
      last = None
      while time.monotonic() < give_up:
         try:
            if check():
               return
         except Exception as error:
            last = error

         time.sleep(0.05)

      raise RuntimeError("the fixture app did not get ready") from last

   def notes(self):
      with open(self.log) as saved:
         return saved.read().splitlines()

   def stop(self):
      if self.process.poll() is None:
         self.process.kill()
         self.process.wait()

      if os.path.exists(self.log):
         os.unlink(self.log)


class FixtureCase(helper.DataFolder):
   """One fixture app for each test, so a pressed button never leaks into the next one. Its windows are see-through unless a test needs a picture or a real click."""

   is_shown = False

   def setUp(self):
      super().setUp()
      if not native.is_trusted():
         raise unittest.SkipTest("Accessibility is not allowed for the app running the tests")

      self.app = Running(self.is_shown)
      self.addCleanup(self.app.stop)

   def notes(self):
      return self.app.notes()[1:]

   def call(self, operation, **fields):
      """Run one operation the way the command does, on the fixture unless another app is named."""
      import registry

      wants_app = "app" in registry.OPERATIONS[operation]["properties"]()
      result, _ = registry.respond(operation, {**({"app": NAME} if wants_app else {}), **fields})

      return result
