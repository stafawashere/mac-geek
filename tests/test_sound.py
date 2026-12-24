"""Choosing a speaker or microphone, with made-up devices standing in for CoreAudio."""
import json
import os
import unittest
import wave
from unittest import mock

import helper
import registry
from readings import audio

BUILT_IN = {"name": "MacBook Speakers", "uid": "built-out", "scopes": ("outp",), "tran": "bltn"}
HEADSET = {"name": "Sam's Headset", "uid": "head", "scopes": ("outp", "inpt"), "tran": "blue"}
MICROPHONE = {"name": "MacBook Microphone", "uid": "built-in", "scopes": ("inpt",), "tran": "bltn"}


class FakeSound:
   def __init__(self):
      self.devices = {10: BUILT_IN, 11: HEADSET, 12: MICROPHONE}
      self.current = {"dOut": 10, "dIn ": 12}

   def ids(self):
      return list(self.devices)

   def offers(self, device, scope):
      return scope in self.devices[device]["scopes"]

   def name(self, device):
      return self.devices[device]["name"]

   def uid(self, device):
      return self.devices[device]["uid"]

   def read(self, device, selector, **rest):
      if device == audio.SYSTEM:
         return self.current[selector]

      return audio.code(self.devices[device][selector])

   def select(self, selector, device):
      self.current[selector] = device


class SoundTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.sound = FakeSound()
      for name, value in (("Sound", lambda: self.sound), ("SETTLE_SECONDS", 0)):
         patched = mock.patch.object(audio, name, value)
         patched.start()
         self.addCleanup(patched.stop)

   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def switch(self, **inputs):
      return self.ask("run_recipe", recipe="switch-sound", inputs=json.dumps(inputs))

   def test_the_devices_are_listed_by_direction_without_owner_names_or_ids(self):
      result = self.ask("run_recipe", recipe="list-sound-devices")
      self.assertEqual([(row["name"], row["in_use"]) for row in result["output"]], [("MacBook Speakers", True), ("Headset", False)])
      self.assertEqual([row["name"] for row in result["input"]], ["Headset", "MacBook Microphone"])
      self.assertNotIn("built-out", json.dumps(result))

   def test_a_device_is_switched_and_undo_returns_to_the_earlier_one(self):
      done = self.switch(device="headset")
      self.assertEqual((done["status"], self.sound.current["dOut"], self.sound.current["dIn "]), ("done", 11, 12))
      self.sound.devices = {20: BUILT_IN, 11: HEADSET, 12: MICROPHONE}
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(self.sound.current["dOut"], 20)

   def test_headphones_that_are_connected_but_silent_get_the_sound_after_one_yes(self):
      asked = self.ask("run_recipe", recipe="fix-sound-output")
      self.assertEqual((asked["status"], self.sound.current["dOut"]), ("needs_yes", 10))
      self.assertIn("Send the sound to Headset", json.dumps(asked))
      done = self.ask("run_recipe", recipe="fix-sound-output", confirm=asked["confirm"])
      self.assertEqual((done["status"], self.sound.current["dOut"]), ("done", 11))
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "undone")
      self.assertEqual(self.sound.current["dOut"], 10)

   def test_the_sound_is_not_moved_when_it_is_unclear_where_to(self):
      with self.subTest("already there"):
         self.sound.current["dOut"] = 11
         self.assertEqual(self.ask("run_recipe", recipe="fix-sound-output")["status"], "nothing_to_do")

      with self.subTest("a dock is in use while the headphones wait"):
         self.sound.devices[14] = {"name": "Dock", "uid": "dock", "scopes": ("outp",), "tran": "usb "}
         self.sound.current["dOut"] = 14
         self.assertEqual(self.ask("run_recipe", recipe="fix-sound-output")["status"], "needs_yes")
         del self.sound.devices[14]

      with self.subTest("two that fit"):
         self.sound.current["dOut"] = 10
         self.sound.devices[13] = {**HEADSET, "uid": "second", "name": "Desk Headset"}
         self.assertEqual(self.ask("run_recipe", recipe="fix-sound-output")["status"], "ambiguous")

      with self.subTest("none connected"):
         self.sound.devices = {10: BUILT_IN, 12: MICROPHONE}
         self.assertEqual(self.ask("run_recipe", recipe="fix-sound-output")["status"], "not_found")

      self.assertEqual(self.sound.current["dOut"], 10)

   def test_an_unplugged_earlier_device_is_a_conflict(self):
      done = self.switch(device="headset")
      del self.sound.devices[10]
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "conflict")
      self.assertEqual(self.sound.current["dOut"], 11)

   def test_a_device_changed_by_someone_else_is_left_alone(self):
      done = self.switch(direction="input", device="headset")
      self.sound.devices[13] = {**MICROPHONE, "uid": "other"}
      self.sound.current["dIn "] = 13
      self.assertEqual(self.ask("undo", change=done["change"])["status"], "conflict")
      self.assertEqual(self.sound.current["dIn "], 13)

   def test_a_name_that_fits_none_or_several_changes_nothing(self):
      self.sound.devices[13] = {**HEADSET, "uid": "second", "name": "Desk Headset"}
      for wanted, status in (("speaker tower", "not_found"), ("set", "ambiguous")):
         with self.subTest(wanted=wanted):
            self.assertEqual(self.switch(device=wanted)["status"], status)

      self.assertEqual(self.sound.current["dOut"], 10)

   def test_the_sound_recipes_are_found_first(self):
      wanted = {"switch sound output to headphones": "switch-sound", "use another microphone": "switch-sound", "list speakers and microphones": "list-sound-devices", "which audio devices are available": "list-sound-devices"}
      for words, name in wanted.items():
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], [name])


class ConvertTest(helper.DataFolder):
   def ask(self, operation, **fields):
      return registry.respond(operation, fields)[0]

   def test_a_recording_becomes_an_m4a_next_to_it_and_undo_removes_it(self):
      folder = os.path.realpath(os.path.dirname(self.data))
      source = os.path.join(folder, "memo.wav")
      with wave.open(source, "wb") as recording:
         recording.setparams((1, 2, 8000, 0, "NONE", ""))
         recording.writeframes(bytes(8000))

      with mock.patch.dict(os.environ, MAC_GEEK_TRASH=os.path.join(folder, "trash")):
         os.makedirs(os.path.join(folder, "trash"), exist_ok=True)
         done = self.ask("run_recipe", recipe="convert-sound", inputs=json.dumps({"source": source}))
         self.assertEqual(done["status"], "done")
         with open(os.path.join(folder, "memo.m4a"), "rb") as made:
            self.assertIn(b"ftypM4A", made.read(16))

         self.assertEqual(self.ask("undo", change=done["undo"].partition("=")[2])["status"], "undone")

      self.assertEqual((os.path.exists(source), os.path.exists(os.path.join(folder, "memo.m4a"))), (True, False))

   def test_converting_sound_is_found_first(self):
      for words in ("convert an mp3 to m4a", "extract the sound from a video"):
         with self.subTest(words=words):
            self.assertEqual([row["recipe"] for row in self.ask("find_recipe", words=words)["recipes"]][:1], ["convert-sound"])


if __name__ == "__main__":
   unittest.main()
