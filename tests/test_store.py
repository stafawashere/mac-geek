import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import helper
import store

WRITER = """
import sys, time
sys.path.insert(0, sys.argv[1])
import store
notes = store.Store("notes.json", list)
for turn in range(5):
   with notes.locked():
      rows = notes.load() or []
      time.sleep(0.01)
      notes.save(rows + [sys.argv[2] + str(turn)])
"""


class StoreTest(helper.DataFolder):
   def notes(self):
      return store.Store("notes.json", list)

   def test_overlapping_writers_keep_every_row(self):
      core = os.path.join(helper.ROOT, "core")
      writers = [subprocess.Popen([sys.executable, "-I", "-c", WRITER, core, name]) for name in "abcd"]
      for writer in writers:
         self.assertEqual(writer.wait(timeout=30), 0)

      self.assertEqual(len(self.notes().load()), 20)

   def test_default_temporary_folder_with_a_linked_parent_is_accepted(self):
      linked = os.path.join(os.path.dirname(self.data), "linked")
      real = os.path.join(os.path.dirname(self.data), "real")
      os.mkdir(real, 0o700)
      os.symlink(real, linked)

      with mock.patch.dict(os.environ, {"MAC_GEEK_DATA": os.path.join(linked, "data")}):
         self.notes().save(["kept"])
         self.assertEqual(self.notes().load(), ["kept"])

   def test_folder_others_can_change_is_refused(self):
      os.mkdir(self.data)
      os.chmod(self.data, 0o777)
      with self.assertRaises(store.Refusal) as caught:
         self.notes().save([])

      self.assertEqual(caught.exception.status, "unsafe_data")
      self.assertEqual(os.listdir(self.data), [])

   def test_folder_owned_by_someone_else_is_refused(self):
      os.mkdir(self.data, 0o700)
      with mock.patch("os.getuid", return_value=os.getuid() + 1):
         with self.assertRaises(store.Refusal) as caught:
            self.notes().load()

      self.assertEqual(caught.exception.status, "unsafe_data")

   def test_link_swapped_in_after_the_path_was_resolved_is_refused(self):
      notes = self.notes()
      other = os.path.join(os.path.dirname(self.data), "other")
      os.mkdir(other, 0o700)
      os.symlink(other, self.data)
      with self.assertRaises(store.Refusal):
         notes.save(["stray"])

      self.assertEqual(os.listdir(other), [])

   def test_linked_file_is_refused(self):
      os.mkdir(self.data, 0o700)
      target = os.path.join(os.path.dirname(self.data), "target")
      with open(os.open(target, os.O_CREAT | os.O_WRONLY, 0o600), "w") as other:
         other.write("[]")

      os.symlink(target, os.path.join(self.data, "notes.json"))
      with self.assertRaises(store.Refusal) as caught:
         self.notes().load()

      self.assertEqual(caught.exception.status, "unsafe_data")

   def test_damaged_file_is_refused_and_left_alone(self):
      self.notes().save(["kept"])
      path = os.path.join(self.data, "notes.json")
      for broken in ("[1, 2", "{}", "", '[{"a":1,"a":2}]'):
         with self.subTest(broken=broken):
            with open(path, "w") as target:
               target.write(broken)

            with self.assertRaises(store.Refusal) as caught:
               self.notes().load()

            self.assertEqual(caught.exception.status, "damaged")
            with open(path) as saved:
               self.assertEqual(saved.read(), broken)

   def test_failed_write_keeps_the_old_file_and_leaves_no_scraps(self):
      self.notes().save(["kept"])
      with mock.patch("os.replace", side_effect=OSError("disk full")):
         with self.assertRaises(OSError):
            self.notes().save(["lost"])

      self.assertEqual(self.notes().load(), ["kept"])
      self.assertEqual(os.listdir(self.data), ["notes.json"])

   def test_second_writer_is_told_to_wait(self):
      with self.notes().locked(), mock.patch("store.LOCK_SECONDS", 0.1):
         with self.assertRaises(store.Refusal) as caught:
            with self.notes().locked():
               self.fail("two writers at once")

      self.assertEqual(caught.exception.status, "busy")

   def test_file_never_grows_past_the_limit(self):
      self.assertEqual(store.SIZE_LIMIT, 500000)
      self.notes().save(["kept"])
      with self.assertRaises(store.Refusal) as caught:
         self.notes().save(["x" * 500000])

      self.assertEqual((caught.exception.status, self.notes().load()), ("full", ["kept"]))

   def test_next_writer_removes_only_its_own_scraps(self):
      saved = store.Store("notes.json", list)
      saved.save([1])
      for name in (".notes.json-0011223344556677", ".other.json-0011223344556677"):
         with open(os.path.join(self.data, name), "w") as scrap:
            scrap.write("left by a killed write")

      with saved.locked():
         self.assertEqual(sorted(os.listdir(self.data)), [".notes.json.lock", ".other.json-0011223344556677", "notes.json"])

   def test_file_is_private(self):
      self.notes().save([])
      mode = os.stat(os.path.join(self.data, "notes.json")).st_mode & 0o777
      self.assertEqual(mode, 0o600)

   def test_data_folder_name_matches_the_manifests(self):
      names = []
      for manifest in ("plugin.json", "marketplace.json"):
         with open(os.path.join(helper.ROOT, ".claude-plugin", manifest)) as saved:
            names.append(json.load(saved)["name"])

      self.assertEqual(store.DATA_NAME, "-".join(names))


if __name__ == "__main__":
   unittest.main()
