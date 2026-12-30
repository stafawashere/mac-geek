"""File work in temporary folders. The Trash is a temporary folder too."""
import json
import os
import stat
import subprocess
import tarfile
import time
import unittest
import zipfile
import zlib
from unittest import mock

import helper
import actions
import archives
import catalogue
import files
import registry


class FileCase(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.root = os.path.join(os.path.realpath(os.path.dirname(self.data)), "work")
      self.trash = os.path.join(os.path.dirname(self.root), "trash")
      os.mkdir(self.root)
      os.mkdir(self.trash)
      patched = mock.patch.dict(os.environ, {"MAC_GEEK_TRASH": self.trash})
      patched.start()
      self.addCleanup(patched.stop)

   def put(self, name, text="x", days=0):
      path = os.path.join(self.root, name)
      os.makedirs(os.path.dirname(path), exist_ok=True)
      with open(path, "w") as target:
         target.write(text)

      if days:
         then = time.time() - days * 86400
         os.utime(path, (then, then))

      return path

   def names(self, folder=None):
      return sorted(os.path.relpath(os.path.join(place, name), folder or self.root) for place, _, found in os.walk(folder or self.root) for name in found)

   def recipe(self, recipe_name, confirm=None, **inputs):
      fields = {"recipe": recipe_name, "inputs": json.dumps(inputs), **({"confirm": confirm} if confirm else {})}

      return registry.respond("run_recipe", fields)[0]

   def agreed(self, recipe_name, **inputs):
      """The preview, then the same request with its yes."""
      asked = self.recipe(recipe_name, **inputs)
      self.assertEqual(asked["status"], "needs_yes", asked)

      return self.recipe(recipe_name, asked["confirm"], **inputs)

   def agreed_or_done(self, recipe_name, **inputs):
      result = self.recipe(recipe_name, **inputs)
      if result["status"] != "needs_yes":
         return result

      return self.recipe(recipe_name, result["confirm"], **inputs)

   def undo(self, result):
      return registry.respond("undo", {"change": result["undo"].partition("=")[2]})[0]["status"]


class ChangeTest(FileCase):
   def test_tidy_sorts_after_a_yes_and_undo_puts_everything_back(self):
      for name in ("a.jpg", "b.PDF", "c.zip", "d"):
         self.put(name, name)

      asked = self.recipe("tidy-folder", folder=self.root)
      self.assertEqual(asked["status"], "needs_yes")
      self.assertEqual(self.names(), ["a.jpg", "b.PDF", "c.zip", "d"])

      done = self.recipe("tidy-folder", asked["confirm"], folder=self.root)
      self.assertEqual(done["status"], "done")
      self.assertEqual(self.names(), ["Archives/c.zip", "Documents/b.PDF", "Other/d", "Pictures/a.jpg"])
      self.assertEqual(self.undo(done), "undone")
      self.assertEqual(self.names(), ["a.jpg", "b.PDF", "c.zip", "d"])
      self.assertEqual(len(os.listdir(self.root)), 4)

   def test_tidy_by_month(self):
      path = self.put("a.txt")
      then = time.mktime((2024, 3, 9, 12, 0, 0, 0, 0, -1))
      os.utime(path, (then, then))
      done = self.recipe("tidy-folder", folder=self.root, by="month")
      self.assertEqual((done["status"], self.names()), ("done", ["2024-03/a.txt"]))

   def test_a_yes_does_not_fit_when_the_folder_changed_since(self):
      self.put("a.jpg")
      self.put("b.jpg")
      asked = self.recipe("tidy-folder", folder=self.root)
      self.put("c.jpg")
      refused = self.recipe("tidy-folder", asked["confirm"], folder=self.root)
      self.assertEqual(refused["status"], "refused")
      self.assertEqual(self.names(), ["a.jpg", "b.jpg", "c.jpg"])

   def test_files_go_into_named_folders_and_one_undo_takes_the_folders_away_again(self):
      for name in ("report 1.txt", "report 2.txt", "photo.png", "copy/report 1.txt"):
         self.put(name, name)

      layout = {"Reports": ["report 1.txt", "report 2.txt"], "Images": ["photo.png"], "To review": ["copy/report 1.txt"]}
      asked = self.recipe("file-into-folders", folder=self.root, layout=layout)
      self.assertEqual(asked["status"], "needs_yes", asked)
      self.assertFalse(os.path.exists(os.path.join(self.root, "Reports")))
      done = self.recipe("file-into-folders", asked["confirm"], folder=self.root, layout=layout)
      self.assertEqual((done["status"], done["finished"]), ("done", 4), done)
      self.assertEqual(self.names(), ["Images/photo.png", "Reports/report 1.txt", "Reports/report 2.txt", "To review/report 1.txt"])
      self.assertEqual(self.undo(done), "undone")
      self.assertEqual(self.names(), ["copy/report 1.txt", "photo.png", "report 1.txt", "report 2.txt"])
      self.assertEqual(sorted(os.listdir(self.root)), ["copy", "photo.png", "report 1.txt", "report 2.txt"])

   def test_a_layout_that_cannot_be_carried_out_is_refused_whole(self):
      for name in ("a.txt", "b.txt", "deep/a.txt", "taken/b.txt"):
         self.put(name, name)

      outside = os.path.join(os.path.dirname(self.root), "outside.txt")
      with open(outside, "w") as target:
         target.write("x")

      os.link(self.put("c.txt"), os.path.join(self.root, "taken", "c.txt"))
      before = self.names()
      layouts = {
         "a file outside the folder": ({"New": ["a.txt", "../outside.txt"]}, "not inside"),
         "a missing file": ({"New": ["a.txt", "gone.txt"]}, "nothing at"),
         "one file twice": ({"New": ["a.txt"], "Other": ["a.txt"]}, "listed twice"),
         "a folder name with a slash": ({"New/Deeper": ["a.txt"]}, "cannot hold"),
         "a file where the folder should be": ({"b.txt": ["a.txt"]}, "not a folder"),
         "two files with one name": ({"New": ["a.txt", "deep/a.txt"]}, "same name"),
         "a name already there": ({"taken": ["a.txt", "b.txt"]}, "already there"),
         "a folder into itself": ({"deep": ["deep"]}, "inside itself"),
         "a folder and a file inside it": ({"New": ["deep", "deep/a.txt"]}, "listed twice"),
         "one folder spelled two ways": ({"New": ["a.txt"], "new": ["b.txt"]}, "one folder"),
         "no files": ({"New": []}, "must be"),
         "not a layout": (["a.txt"], "must be"),
         "one file in two spellings": ({"New": ["a.txt"], "Other": ["A.TXT"]}, "listed twice"),
         "a folder and its file in two spellings": ({"New": ["deep"], "Other": ["DEEP/a.txt"]}, "listed twice"),
         "a folder that moves and takes files": ({"taken": ["deep"], "deep": ["a.txt"]}, "inside itself"),
         "an app as the folder": ({"New.app": ["a.txt"]}, "app or a library"),
         "a document as the folder": ({"Letter.rtfd": ["a.txt"]}, "app or a library"),
         "a name too long": ({"New": ["a" * 300]}, "too long"),
         "the same file already there": ({"taken": ["c.txt"]}, "already there"),
      }
      for fault, (layout, reason) in layouts.items():
         with self.subTest(fault=fault):
            result = self.recipe("file-into-folders", folder=self.root, layout=layout)
            self.assertIn(reason, result.get("reason", ""), result)
            self.assertNotIn("confirm", result)
            self.assertEqual(self.names(), before)

   def test_a_layout_with_something_locked_is_refused_before_anything_moves(self):
      for name in ("a.txt", "b.txt", "shut/c.txt", "full/d.txt"):
         self.put(name)

      locked, shut, full = (os.path.join(self.root, name) for name in ("b.txt", "shut", "full"))
      os.chflags(locked, stat.UF_IMMUTABLE)
      self.addCleanup(os.chflags, locked, 0)
      os.chmod(shut, 0o555)
      self.addCleanup(os.chmod, shut, 0o755)
      os.chflags(full, stat.UF_IMMUTABLE)
      self.addCleanup(os.chflags, full, 0)
      before = self.names()
      layouts = {
         "a locked file": ({"New": ["a.txt", "b.txt"]}, "b.txt is locked"),
         "a locked target": ({"full": ["a.txt"]}, "full is locked"),
         "a target without permission": ({"shut": ["a.txt"]}, "folder shut do not allow"),
         "a file in a folder without permission": ({"New": ["a.txt", "shut/c.txt"]}, "folder shut do not allow"),
         "a listed folder without permission": ({"New": ["a.txt", "shut"]}, "folder shut do not allow"),
      }
      for fault, (layout, reason) in layouts.items():
         with self.subTest(fault=fault):
            result = self.recipe("file-into-folders", folder=self.root, layout=layout)
            self.assertIn(reason, result.get("reason", ""), result)
            self.assertNotIn("Privacy", result["reason"])
            self.assertNotIn("confirm", result)
            self.assertEqual(self.names(), before)

   def test_a_preview_never_writes_two_long_names_the_same_way(self):
      ending = ", with the comments of everyone who was there.pdf"
      drafts = ["Minutes of the residents meeting, " + version + " version" + ending for version in ("draft", "final")]
      years = ["Client documents and invoices and receipts for " + year for year in ("2024", "2025")]
      for name in drafts:
         self.put(name)

      asked = self.recipe("file-into-folders", folder=self.root, layout={years[0]: [drafts[0]], years[1]: [drafts[1]]})
      lines = asked["will"][0]["changes"]
      for line, version, year in zip(lines, ("draft", "final"), ("2024", "2025")):
         source, target = line.split(" -> ")
         self.assertIn(version, source)
         self.assertIn(year, target)

   def test_a_screenshot_name_with_a_narrow_space_can_be_filed(self):
      name = "Screenshot 2026-12-22 at 2.41.29\u202fPM.png"
      self.put(name)
      fields = {"recipe": "file-into-folders", "inputs": json.dumps({"folder": self.root, "layout": {"Shots": [name]}}, ensure_ascii=False)}
      self.assertIsNone(registry.problem("run_recipe", fields))
      done = registry.respond("run_recipe", fields)[0]
      self.assertEqual((done["status"], self.names()), ("done", ["Shots/" + name]), done)
      self.assertEqual(files.shown("a\u202eb\u2028c"), "a?b?c")

   def test_the_duplicates_preview_names_the_copy_that_stays(self):
      self.put("first.txt", "same", days=3)
      self.put("later/second.txt", "same")
      asked = self.recipe("trash-duplicates", folder=self.root)
      self.assertEqual(asked["status"], "needs_yes", asked)
      self.assertEqual(asked["will"][0]["changes"], ["later/second.txt -> the Trash, first.txt stays"])
      done = self.recipe("trash-duplicates", asked["confirm"], folder=self.root)
      self.assertEqual((done["status"], self.names()), ("done", ["first.txt"]))
      self.assertEqual(self.undo(done), "undone")

   def test_a_move_to_a_folder_that_does_not_exist_says_so(self):
      source = self.put("a.txt")
      result = self.recipe("move-file", source=source, target=os.path.join(self.root, "New", "a.txt"))
      self.assertEqual(result["status"], "not_found")
      self.assertIn("no folder at", result["reason"])
      self.assertIn("file-into-folders", result["reason"])

   def test_filing_keeps_how_a_name_is_written_on_the_disk(self):
      self.put("Report.txt")
      done = self.agreed_or_done("file-into-folders", folder=self.root, layout={"Kept": ["report.TXT"]})
      self.assertEqual(self.names(), ["Kept/Report.txt"], done)
      again = self.recipe("file-into-folders", folder=self.root, layout={"Kept": ["kept/Report.txt"]})
      self.assertEqual(again["status"], "nothing_to_do", again)
      self.assertEqual((self.undo(done), self.names()), ("undone", ["Report.txt"]))

   def test_a_long_path_in_a_preview_still_ends_in_the_file_name(self):
      self.put("d" * 120 + "/first-copy.txt", "same", days=3)
      self.put("e" * 120 + "/second-copy.txt", "same")
      line = self.recipe("trash-duplicates", folder=self.root)["will"][0]["changes"][0]
      self.assertIn("second-copy.txt -> the Trash", line)
      self.assertTrue(line.endswith("first-copy.txt stays"), line)

   def test_a_folder_that_cannot_be_made_still_leaves_a_way_back(self):
      self.put("a.txt")
      self.put("b.txt")
      made, real = [], files.make_folder

      def only_one(what):
         if made:
            raise files.Refusal("failed", "no room")

         made.append(what)
         real(what)

      with mock.patch.object(files, "make_folder", only_one):
         result = self.agreed("file-into-folders", folder=self.root, layout={"One": ["a.txt"], "Two": ["b.txt"]})

      self.assertNotEqual(result["status"], "done", result)
      self.assertEqual(self.undo(result), "undone")
      self.assertEqual(sorted(os.listdir(self.root)), ["a.txt", "b.txt"])

   def test_a_folder_written_twice_in_a_layout_is_refused(self):
      self.put("a.txt")
      self.put("b.txt")
      inputs = '{"folder": %s, "layout": {"New": ["a.txt"], "New": ["b.txt"]}}' % json.dumps(self.root)
      with self.assertRaisesRegex(files.Refusal, "twice"):
         catalogue.run_recipe("file-into-folders", inputs)

      self.assertEqual(self.names(), ["a.txt", "b.txt"])

   def test_move_never_replaces(self):
      source = self.put("a.txt", "new")
      self.put("into/a.txt", "old")
      result = self.recipe("move-file", source=source, target=os.path.join(self.root, "into"))
      self.assertNotEqual(result["status"], "done")
      self.assertIn("Nothing was replaced", result["reason"])
      with open(os.path.join(self.root, "into", "a.txt")) as kept:
         self.assertEqual(kept.read(), "old")

      self.assertTrue(os.path.exists(source))

   def test_undo_leaves_a_file_that_was_replaced_since(self):
      source = self.put("a.txt")
      os.mkdir(os.path.join(self.root, "into"))
      done = self.recipe("move-file", source=source, target=os.path.join(self.root, "into"))
      self.assertEqual(done["status"], "done")
      os.unlink(os.path.join(self.root, "into", "a.txt"))
      self.put("into/a.txt", "someone else's")
      self.assertEqual(self.undo(done), "partial")
      self.assertEqual(self.names(), ["into/a.txt"])

   def test_undo_brings_back_a_file_that_was_edited_in_place(self):
      source = self.put("a.txt")
      os.mkdir(os.path.join(self.root, "into"))
      done = self.recipe("move-file", source=source, target=os.path.join(self.root, "into"))
      with open(os.path.join(self.root, "into", "a.txt"), "a") as target:
         target.write("more")

      self.assertEqual(self.undo(done), "undone")
      self.assertEqual(self.names(), ["a.txt"])

   def test_rename_can_change_only_the_case(self):
      source = self.put("report.txt")
      done = self.recipe("rename-file", source=source, name="Report.txt")
      self.assertEqual((done["status"], self.names()), ("done", ["Report.txt"]))
      self.assertEqual((self.undo(done), self.names()), ("undone", ["report.txt"]))

   def test_rename_many_refuses_two_files_with_one_name(self):
      for names in (("a-1.txt", "a_1.txt", "b-1.txt"), ("c-_1.txt", "c_-1.txt")):
         with self.subTest(names=names):
            for name in names:
               self.put(name)

            result = self.recipe("rename-many-files", folder=self.root, find="-", replace="_")
            self.assertEqual((result["status"], self.names()), ("conflict", sorted(names)))
            for name in names:
               os.unlink(os.path.join(self.root, name))

   def test_rename_many_and_number(self):
      self.put("img a.jpg", days=2)
      self.put("img b.jpg", days=9)
      self.assertEqual(self.agreed("rename-many-files", folder=self.root, find="img", replace="trip")["status"], "done")
      self.assertEqual(self.names(), ["trip a.jpg", "trip b.jpg"])
      self.assertEqual(self.agreed("number-files", folder=self.root, name="Trip")["status"], "done")
      self.assertEqual(self.names(), ["Trip 01.jpg", "Trip 02.jpg"])

   def test_numbers_are_padded_and_kept(self):
      names = ["scan 1.pdf", "scan 2.jpg", "scan 10.pdf", "page 3 v2.txt", "page 12 v2.txt", "report 7.txt", "size 3.5.txt", "size 10.25.txt", "plain.txt"]
      for name in names:
         self.put(name, name)

      done = self.agreed("pad-numbers", folder=self.root)
      self.assertEqual(done["status"], "done", done)
      wanted = {"scan 1.pdf": "scan 01.pdf", "scan 2.jpg": "scan 02.jpg", "page 3 v2.txt": "page 03 v2.txt", "size 3.5.txt": "size 03.5.txt"}
      self.assertEqual(self.names(), sorted(wanted.get(name, name) for name in names))
      for name in names:
         with open(os.path.join(self.root, wanted.get(name, name))) as source:
            self.assertEqual(source.read(), name)

      self.assertEqual(self.undo(done), "undone")
      self.assertEqual(self.names(), sorted(names))

   def test_the_digits_after_a_decimal_mark_are_left_alone(self):
      names = ["size 3,5.txt", "size 3,25.txt", "gap .5.txt", "gap .25.txt", "part.2.txt", "part.10.txt"]
      for name in names:
         self.put(name, name)

      self.assertEqual(self.agreed_or_done("pad-numbers", folder=self.root)["status"], "done")
      self.assertEqual(self.names(), sorted("part.02.txt" if name == "part.2.txt" else name for name in names))

   def test_numbers_can_be_padded_to_more_digits_than_the_longest(self):
      for name in ("scan 1.pdf", "scan 2.pdf", "report 7.txt"):
         self.put(name)

      self.assertEqual(self.recipe("pad-numbers", folder=self.root)["status"], "nothing_to_do")
      self.assertEqual(self.agreed("pad-numbers", folder=self.root, digits="3")["status"], "done")
      self.assertEqual(self.names(), ["report 7.txt", "scan 001.pdf", "scan 002.pdf"])

   def test_padding_never_gives_two_files_one_name(self):
      for name in ("scan 1.pdf", "scan 01.pdf", "scan 10.pdf"):
         self.put(name, name)

      self.assertEqual(self.recipe("pad-numbers", folder=self.root)["status"], "conflict")
      self.assertEqual(self.names(), ["scan 01.pdf", "scan 1.pdf", "scan 10.pdf"])

   def test_a_failure_part_way_stops_and_can_be_undone(self):
      for name in ("a.txt", "b.txt", "c.txt"):
         self.put(name)

      moved = []
      whole = files.move

      def second_fails(source, target):
         moved.append(source)
         if len(moved) == 2:
            raise files.denied(source)

         whole(source, target)

      with mock.patch.object(files, "move", second_fails):
         result = self.agreed("tidy-folder", folder=self.root)

      self.assertEqual((result["finished"], result["of"]), (1, 3))
      self.assertNotEqual(result["status"], "done")
      self.assertEqual(self.undo(result), "undone")
      self.assertEqual(self.names(), ["a.txt", "b.txt", "c.txt"])

   def test_a_move_cut_short_is_settled_and_undone_later(self):
      source, target = self.put("a.txt"), os.path.join(self.root, "b.txt")
      with mock.patch.object(actions, "finish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
         files.carry_out("rename", [files.row(source, target)], "0000aaaa")

      os.rename(source, target)
      self.assertEqual(registry.respond("undo", {"change": "0000aaaa"})[0]["status"], "undone")
      self.assertEqual(self.names(), ["a.txt"])


class OffLimitsTest(FileCase):
   def test_places_that_are_left_alone(self):
      home = files.home()
      for path in (home + "/Library/Mail", home + "/library/Mail", home + "/.ssh/id_rsa", "/etc/hosts", "/System", home + "/Pictures/Photos Library.photoslibrary/database", "/private/var/db"):
         with self.subTest(path=path):
            self.assertEqual(self.recipe("file-facts", path=path)["status"], "off_limits")

      for path in (home, home + "/Documents", home + "/documents", home + "/Desktop"):
         with self.subTest(path=path):
            self.assertEqual(self.recipe("trash-file", path=path)["status"], "off_limits")

   def test_a_link_out_of_the_folder_is_followed_before_the_check(self):
      os.symlink("/etc", os.path.join(self.root, "link"))
      self.assertEqual(self.recipe("file-facts", path=os.path.join(self.root, "link", "hosts"))["status"], "off_limits")

   def test_a_folder_that_cannot_be_read_is_denied_not_empty(self):
      closed = os.path.join(self.root, "closed")
      os.mkdir(closed, 0o000)
      self.addCleanup(os.chmod, closed, 0o700)
      self.assertEqual(self.recipe("list-folder", path=closed)["status"], "denied")
      self.assertEqual(self.recipe("find-files", path=self.root, name="a")["status"], "partial")
      self.assertEqual(self.recipe("tidy-folder", folder=closed)["status"], "denied")

   def test_missing_and_wrong_places(self):
      self.assertEqual(self.recipe("list-folder", path=self.root + "/none")["status"], "not_found")
      self.assertEqual(self.recipe("list-folder", path=self.put("a.txt"))["status"], "refused")
      self.assertEqual(self.recipe("rename-file", source=self.put("a.txt"), name="../b.txt")["status"], "refused")
      self.assertEqual(self.names(), ["a.txt"])


class TrashTest(FileCase):
   def test_every_trash_recipe_asks_and_undo_brings_it_back(self):
      self.put("new.txt", "1")
      self.put("old.dmg", "2", days=400)
      self.put("one.bin", "same", days=5)
      self.put("two.bin", "same")
      os.mkdir(os.path.join(self.root, "empty"))
      before = self.names()
      with mock.patch.object(files.time, "time", return_value=time.time() + 30 * 86400):
         installers = self.recipe("trash-installers", folder=self.root, days="14")

      self.assertEqual(installers["will"][0]["changes"], ["old.dmg -> the Trash"])
      for name, inputs, gone in (("trash-file", {"path": os.path.join(self.root, "new.txt")}, ["new.txt"]), ("trash-duplicates", {"folder": self.root}, ["two.bin"]), ("trash-empty-folders", {"folder": self.root}, [])):
         with self.subTest(recipe=name):
            done = self.agreed(name, **inputs)
            self.assertEqual(done["status"], "done")
            self.assertEqual(self.names(self.trash), gone)
            self.assertEqual(self.undo(done), "undone")
            self.assertEqual((self.names(), os.listdir(self.trash)), (before, []))

   def test_several_chosen_files_go_with_one_yes_and_come_back_with_one_undo(self):
      for name in ("a.txt", "b.txt", "deep/a.txt", "deep/A.TXT copy", "stays.txt"):
         self.put(name, name)

      before = self.names()
      chosen = ["a.txt", "b.txt", "deep/a.txt"]
      asked = self.recipe("trash-files", folder=self.root, files=chosen)
      self.assertEqual((asked["status"], self.names()), ("needs_yes", before), asked)
      self.assertEqual(asked["will"][0]["changes"], ["a.txt -> the Trash", "b.txt -> the Trash", "deep/a.txt -> the Trash"])

      done = self.recipe("trash-files", asked["confirm"], folder=self.root, files=chosen)
      self.assertEqual((done["status"], done["finished"]), ("done", 3), done)
      self.assertEqual(self.names(), ["deep/A.TXT copy", "stays.txt"])
      self.assertEqual(self.names(self.trash), ["a 2.txt", "a.txt", "b.txt"])
      self.assertEqual(self.undo(done), "undone")
      self.assertEqual((self.names(), os.listdir(self.trash)), (before, []))

   def test_two_names_that_differ_by_case_both_fit_in_the_trash(self):
      self.put("one/Note.txt", "1")
      self.put("two/note.txt", "2")
      done = self.agreed("trash-files", folder=self.root, files=["one/Note.txt", "two/note.txt"])
      self.assertEqual((done["status"], self.names(self.trash)), ("done", ["Note.txt", "note 2.txt"]), done)

   def test_a_yes_fits_only_the_files_that_were_named(self):
      for name in ("a.txt", "b.txt", "c.txt"):
         self.put(name, name)

      before = self.names()
      for later in (["a.txt", "b.txt", "c.txt"], ["a.txt", "c.txt"], ["a.txt"]):
         with self.subTest(later=later):
            asked = self.recipe("trash-files", folder=self.root, files=["a.txt", "b.txt"])
            self.assertEqual(self.recipe("trash-files", asked["confirm"], folder=self.root, files=later)["status"], "refused")
            self.assertEqual(self.names(), before)

      asked = self.recipe("trash-files", folder=self.root, files=["a.txt", "b.txt"])
      os.unlink(os.path.join(self.root, "b.txt"))
      self.put("spare.txt", "other")
      os.rename(os.path.join(self.root, "spare.txt"), os.path.join(self.root, "b.txt"))
      replaced = self.recipe("trash-files", asked["confirm"], folder=self.root, files=["a.txt", "b.txt"])
      self.assertEqual((replaced["status"], self.names()), ("refused", before))

   def test_a_list_that_cannot_go_whole_is_refused_before_anything_moves(self):
      for name in ("a.txt", "deep/b.txt", "locked.txt", ".hidden"):
         self.put(name, name)

      locked = os.path.join(self.root, "locked.txt")
      os.chflags(locked, stat.UF_IMMUTABLE)
      self.addCleanup(os.chflags, locked, 0)
      before = self.names()
      lists = {
         "outside": (["a.txt", "../work"], "not inside"),
         "missing": (["a.txt", "gone.txt"], "nothing at"),
         "twice": (["a.txt", "A.txt"], "listed twice"),
         "inside a listed folder": (["deep", "deep/b.txt"], "listed twice"),
         "locked": (["a.txt", "locked.txt"], "is locked"),
         "hidden": (["a.txt", ".hidden"], "leaves it alone"),
         "no names": ([], "must be JSON"),
         "one text": ("a.txt", "must be JSON"),
         "a number": (["a.txt", 4], "must be JSON"),
      }
      for reason, (listed, said) in lists.items():
         with self.subTest(reason=reason):
            result = self.recipe("trash-files", folder=self.root, files=listed)
            self.assertNotIn(result["status"], ("needs_yes", "done"))
            self.assertIn(said, result["reason"])
            self.assertEqual((self.names(), os.listdir(self.trash)), (before, []))

   def test_a_file_with_a_rule_against_deleting_stops_the_whole_plan_first(self):
      for name in ("scan 1.txt", "scan 2.txt", "scan 10.txt"):
         self.put(name, name)

      kept = os.path.join(self.root, "scan 2.txt")
      subprocess.run(["/bin/chmod", "+a", "everyone deny delete", kept], check=True)
      self.addCleanup(subprocess.run, ["/bin/chmod", "-N", kept])
      before = self.names()

      for recipe, inputs in {"trash-files": {"files": ["scan 1.txt", "scan 2.txt"]}, "pad-numbers": {}}.items():
         with self.subTest(recipe=recipe):
            result = self.recipe(recipe, folder=self.root, **inputs)
            self.assertNotIn(result["status"], ("needs_yes", "done"))
            self.assertIn("scan 2.txt do not allow", result["reason"])
            self.assertEqual((self.names(), os.listdir(self.trash)), (before, []))

   def test_a_link_to_a_file_with_a_rule_against_deleting_can_go(self):
      self.put("kept.txt")
      subprocess.run(["/bin/chmod", "+a", "everyone deny delete", os.path.join(self.root, "kept.txt")], check=True)
      self.addCleanup(subprocess.run, ["/bin/chmod", "-N", os.path.join(self.root, "kept.txt")])
      os.symlink(os.path.join(self.root, "kept.txt"), os.path.join(self.root, "link"))
      self.put("other.txt")

      done = self.agreed("trash-files", folder=self.root, files=["link", "other.txt"])
      self.assertEqual((done["status"], self.names()), ("done", ["kept.txt"]))

   def test_a_list_goes_to_a_trash_that_is_not_there_yet(self):
      self.put("a.txt")
      self.put("b.txt")
      os.rmdir(self.trash)

      self.assertEqual(self.agreed("trash-files", folder=self.root, files=["a.txt", "b.txt"])["status"], "done")
      self.assertEqual(sorted(os.listdir(self.trash)), ["a.txt", "b.txt"])

   def test_a_list_on_another_disk_than_the_trash_is_refused_whole(self):
      self.put("a.txt")
      self.put("b.txt")
      real = files.details

      def elsewhere(path):
         found = real(path)
         is_far = found is not None and path.endswith("b.txt")

         return mock.Mock(wraps=found, st_dev=found.st_dev + 1, st_ino=found.st_ino, st_mode=found.st_mode, st_size=found.st_size, st_flags=0) if is_far else found

      with mock.patch.object(files, "details", elsewhere):
         result = self.recipe("trash-files", folder=self.root, files=["a.txt", "b.txt"])

      self.assertEqual((result["status"], "another disk" in result["reason"]), ("refused", True), result)

   def test_at_most_sixty_files_go_at_once_and_all_are_named(self):
      names = ["%02d.txt" % number for number in range(61)]
      for name in names:
         self.put(name)

      self.assertEqual(self.recipe("trash-files", folder=self.root, files=names)["status"], "too_many")
      asked = self.recipe("trash-files", folder=self.root, files=names[:60])
      self.assertEqual(asked["will"][0]["changes"], [name + " -> the Trash" for name in names[:60]])

   def test_old_files_only(self):
      self.put("new.txt")
      self.put("old.txt", days=400)
      with mock.patch.object(files.time, "time", return_value=time.time()):
         self.assertEqual(self.recipe("trash-old-files", folder=self.root, days="30")["status"], "nothing_to_do")

      with mock.patch.object(files.time, "time", return_value=time.time() + 100 * 86400):
         asked = self.recipe("trash-old-files", folder=self.root, days="90")

      self.assertEqual(asked["will"][0]["files"], 2)

   def test_old_dates_on_files_that_came_lately_are_explained(self):
      self.put("old.txt", days=400)
      answer = self.recipe("trash-old-files", folder=self.root, days="90")
      self.assertEqual(answer["status"], "nothing_to_do")
      self.assertIn("older date: 1.", answer["reason"])

      other = self.recipe("trash-old-files", folder=self.root, days="90", group="Pictures")
      self.assertNotIn("older date", other["reason"])

   def test_a_run_cut_short_by_a_busy_undo_list_keeps_the_way_back(self):
      real = files.actions.perform
      for error in (files.Refusal("busy", "Another one is running."), OSError(28, "full")):
         for kind in ("file", "folder"):
            for name in ("a.txt", "b.jpg"):
               self.put(name)

            seen = []

            def second_fails(what_kind, *arguments):
               seen.append(what_kind)
               if seen.count(kind) == 2:
                  raise error

               return real(what_kind, *arguments)

            with self.subTest(error=error, kind=kind):
               with mock.patch.object(files.actions, "perform", second_fails):
                  result = self.agreed("tidy-folder", folder=self.root)

               self.assertEqual(result["status"], "busy" if isinstance(error, files.Refusal) else "failed", result)
               self.assertEqual(self.undo(result), "undone")
               self.assertEqual(sorted(os.listdir(self.root)), ["a.txt", "b.jpg"])

   def test_a_move_that_never_happened_offers_no_undo(self):
      source = self.put("a.txt", "new")
      self.put("Into/a.txt", "kept")
      result = self.recipe("move-file", source=source, target=os.path.join(self.root, "Into"))
      self.assertEqual((result["status"], result["finished"], "undo" in result), ("not_applied", 0, False), result)

   def test_a_name_taken_in_the_trash_gets_a_number(self):
      with open(os.path.join(self.trash, "a.txt"), "w") as kept:
         kept.write("older")

      self.agreed("trash-file", path=self.put("a.txt", "newer"))
      self.assertEqual(self.names(self.trash), ["a 2.txt", "a.txt"])

   def test_nothing_in_this_module_deletes(self):
      with open(files.__file__) as source:
         text = source.read()

      self.assertEqual((text.count("os.unlink"), text.count("rmtree"), text.count("os.rmdir")), (2, 1, 1))


class MakeTest(FileCase):
   def test_copy_zip_and_unzip(self):
      source = self.put("a.txt", "hello")
      self.assertEqual(self.recipe("copy-file", source=source)["status"], "done")
      zipped = self.recipe("zip-file", source=source)
      self.assertEqual(zipped["status"], "done")
      opened = self.recipe("unzip-file", source=os.path.join(self.root, "a.zip"))
      self.assertEqual(opened["status"], "done")
      self.assertEqual(self.names(), ["a copy.txt", "a.txt", "a.zip", "a/a.txt"])
      self.assertEqual(registry.respond("undo", {"change": opened["change"]})[0]["status"], "undone")
      self.assertEqual(self.names(), ["a copy.txt", "a.txt", "a.zip"])

   def test_pictures(self):
      source = os.path.join(self.root, "p.png")
      subprocess.run(["/usr/bin/sips", "-z", "40", "80", os.path.join(helper.ROOT, "icon.png"), "--out", source], capture_output=True, check=True)
      self.assertEqual(self.recipe("convert-picture", source=source, format="jpeg")["status"], "done")
      self.assertEqual(self.recipe("resize-picture", source=source, longest_side="20")["status"], "done")
      self.assertEqual(self.names(), ["p 20.png", "p.jpg", "p.png"])
      shown = subprocess.run(["/usr/bin/sips", "-g", "pixelWidth", os.path.join(self.root, "p 20.png")], capture_output=True, text=True).stdout
      self.assertIn("pixelWidth: 20", shown)

   def test_a_file_that_is_no_picture_fails_and_leaves_nothing(self):
      result = self.recipe("convert-picture", source=self.put("a.png", "not a picture"), format="jpeg")
      self.assertNotEqual(result["status"], "done")
      self.assertEqual(os.listdir(self.root), ["a.png"])

   def test_documents_folder_and_sound(self):
      source = self.put("a.txt", "hello there")
      self.assertEqual(self.recipe("convert-document", source=source, format="rtf")["status"], "done")
      self.assertEqual(self.recipe("read-text-to-sound", source=source)["status"], "done")
      made = self.recipe("new-folder", path=os.path.join(self.root, "New"))
      self.assertEqual(made["status"], "done")
      self.assertEqual(registry.respond("undo", {"change": made["change"]})[0]["status"], "undone")
      self.assertEqual(sorted(os.listdir(self.root)), ["a.aiff", "a.rtf", "a.txt"])

   def test_undo_of_a_folder_with_something_in_it_leaves_it(self):
      made = self.recipe("new-folder", path=os.path.join(self.root, "New"))
      self.put("New/a.txt")
      self.assertNotEqual(registry.respond("undo", {"change": made["change"]})[0]["status"], "undone")
      self.assertEqual(self.names(), ["New/a.txt"])


class ArchiveTest(FileCase):
   def folder_of_two(self, name="Notes"):
      self.put(name + "/a.txt", "hello " * 5000)
      self.put(name + "/in/b.txt", "there " * 5000)

      return os.path.join(self.root, name)

   def hurt(self, path, at=None):
      with open(path, "r+b") as target:
         target.seek(os.path.getsize(path) // 2 if at is None else at)
         letter = target.read(1)
         target.seek(-1, os.SEEK_CUR)
         target.write(bytes([letter[0] ^ 255]))

   def tar(self, name, *options):
      self.folder_of_two()
      path = os.path.join(self.root, name)
      subprocess.run(["/usr/bin/tar", *options, "-cf", path, "-C", self.root, "Notes"], check=True)

      return path

   def flag(self, path):
      return subprocess.run(["/usr/bin/xattr", "-p", "com.apple.quarantine", path], capture_output=True, text=True).stdout.strip()

   def test_a_damaged_zip_is_named_and_not_opened(self):
      path = os.path.join(self.root, "z.zip")
      with zipfile.ZipFile(path, "w") as made:
         made.writestr("good.txt", "fine")
         made.writestr("bad.txt", "x" * 1000)

      self.hurt(path, at=600)
      result = self.recipe("unzip-file", source=path)
      self.assertEqual(result["status"], "failed", result)
      self.assertIn("bad.txt", result["reason"])
      self.assertEqual(self.names(), ["z.zip"])

   def test_a_damaged_packed_zip_is_not_opened(self):
      path = os.path.join(self.root, "z.zip")
      with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as made:
         made.writestr("bad.bin", os.urandom(5000).hex())

      with zipfile.ZipFile(path) as made:
         start = 30 + len(made.infolist()[0].filename)

      self.hurt(path, at=start)
      with zipfile.ZipFile(path) as made, self.assertRaises(zlib.error):
         made.read("bad.bin")

      result = self.recipe("unzip-file", source=path)
      self.assertEqual((result["status"], "bad.bin" in result["reason"]), ("failed", True), result)
      self.assertEqual(self.names(), ["z.zip"])

   def test_a_zip_that_could_not_be_checked_says_so(self):
      path = self.recipe("zip-file", source=self.put("a.txt", "hello"))["undo"] and os.path.join(self.root, "a.zip")
      self.assertNotIn("doubt", self.recipe("unzip-file", source=path))
      with mock.patch.object(archives, "CHECK_SECONDS", -1):
         self.assertIn("not checked", self.recipe("unzip-file", source=path)["doubt"])

   def test_a_zip_that_comes_out_damaged_is_not_kept(self):
      source = self.put("a.txt", "hello")
      with mock.patch.object(archives, "damaged_in_zip", return_value="a.txt"):
         self.assertEqual(self.recipe("zip-file", source=source)["status"], "not_applied")

      self.assertEqual(self.names(), ["a.txt"])

   def test_other_archives_open_into_a_folder_of_their_name(self):
      for name, options in (("one.tar", ()), ("two.tar.gz", ("-z",)), ("three.TGZ", ("-z",)), ("four.7z", ("--format", "7zip"))):
         with self.subTest(name=name):
            result = self.recipe("unzip-file", source=self.tar(name, *options))
            self.assertEqual(result["status"], "done", result)
            into = os.path.join(self.root, name.split(".")[0])
            self.assertEqual(self.names(into), ["Notes/a.txt", "Notes/in/b.txt"])
            self.assertEqual("doubt" in result, name == "one.tar", result)

   def test_a_damaged_tar_gz_is_not_opened(self):
      self.put("Notes/noise.txt", os.urandom(20000).hex())
      path = self.tar("n.tar.gz", "-z")
      self.hurt(path)
      result = self.recipe("unzip-file", source=path)
      self.assertEqual((result["status"], "damaged" in result["reason"]), ("failed", True), result)
      self.assertFalse(os.path.exists(os.path.join(self.root, "n")))

   def test_an_empty_archive_file_is_not_opened(self):
      for name in ("a.tar", "b.tar.gz", "c.7z", "d.aar", "e.zip"):
         with self.subTest(name=name):
            self.assertEqual(self.recipe("unzip-file", source=self.put(name, ""))["status"], "failed")

   def test_a_plain_tar_with_another_ending_still_carries_the_doubt(self):
      self.assertIn("no checksums", self.recipe("unzip-file", source=self.tar("n.tgz"))["doubt"])

   def noise(self):
      self.folder_of_two()
      self.put("Notes/empty.txt", "")
      self.put("Notes/caf\u00e9.txt")
      with open(os.path.join(self.root, "Notes", "noise.bin"), "wb") as target:
         target.write(os.urandom(3000000))

      return os.path.join(self.root, "Notes")

   def test_a_damaged_small_archive_is_not_opened(self):
      self.recipe("pack-folder-small", folder=self.noise())
      path = os.path.join(self.root, "Notes.aar")
      self.hurt(path)
      result = self.recipe("unzip-file", source=path)
      self.assertEqual((result["status"], "noise.bin" in result["reason"]), ("not_applied", True), result)
      self.assertFalse(os.path.exists(os.path.join(self.root, "Notes 2")))

   def test_a_small_archive_opens_without_a_doubt_also_after_a_download(self):
      self.recipe("pack-folder-small", folder=self.noise())
      path = os.path.join(self.root, "Notes.aar")
      subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", "0083;00000000;Safari;", path], check=True)
      result = self.recipe("unzip-file", source=path)
      self.assertEqual((result["status"], "doubt" in result), ("done", False), result)

   def test_an_aar_without_hashes_carries_a_doubt(self):
      path = os.path.join(self.root, "n.aar")
      subprocess.run(["/usr/bin/aa", "archive", "-d", self.folder_of_two(), "-o", path], check=True)
      self.assertIn("not checked", self.recipe("unzip-file", source=path)["doubt"])

   def test_a_change_that_keeps_size_and_date_is_noticed_while_packing(self):
      source = self.folder_of_two()
      path = os.path.join(source, "a.txt")
      before = os.stat(path)
      real = archives.run

      def changed_meanwhile(*command, **options):
         if command[1] == "verify":
            with open(path, "r+") as target:
               target.write("HELLO")

            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

         return real(*command, **options)

      with mock.patch.object(archives, "run", changed_meanwhile):
         self.assertEqual(self.recipe("pack-folder-small", folder=source)["status"], "not_applied")

   def test_a_marked_tar_with_a_folder_that_cannot_be_listed_is_refused_and_leaves_nothing(self):
      self.put("Notes/hidden/run.command")
      made = os.path.join(self.root, "n.tar")

      def lock(entry):
         entry.mode = 0o300 if entry.name == "Notes/hidden" else entry.mode
         return entry

      with tarfile.open(made, "w") as target:
         target.add(os.path.join(self.root, "Notes"), "Notes", filter=lock)

      subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", "0083;00000000;Safari;", made], check=True)
      result = self.recipe("unzip-file", source=made)
      self.assertEqual((result["status"], "download mark" in result["reason"]), ("not_applied", True), result)
      self.assertEqual(sorted(os.listdir(self.root)), ["Notes", "n.tar"])

   def test_a_half_made_folder_goes_away_even_when_locked(self):
      path = os.path.dirname(self.put("half/in/a.txt"))
      os.chmod(path, 0o555)
      os.chmod(os.path.dirname(path), 0o555)
      files.discard(os.path.dirname(path))
      self.assertEqual(os.listdir(self.root), [])

   def test_a_new_zip_that_was_not_read_back_says_so(self):
      with mock.patch.object(archives, "CHECK_SECONDS", -1):
         self.assertIn("not checked", self.recipe("zip-file", source=self.put("a.txt", "hello"))["doubt"])

   def test_an_unusual_zip_still_opens_with_a_doubt(self):
      path = self.put("n.zip", "")
      with zipfile.ZipFile(path, "w") as made:
         made.writestr("a.txt", "hello")

      with open(path, "rb") as source:
         whole = source.read()

      with open(path, "wb") as target:
         target.write(whole.replace(b"PK\x03\x04\x14", b"PK\x03\x04\x5a").replace(b"PK\x01\x02\x14\x03\x14", b"PK\x01\x02\x14\x03\x5a"))

      result = self.recipe("unzip-file", source=path)
      self.assertEqual((result["status"], "not checked" in result.get("doubt", "")), ("done", True), result)

   def test_a_damaged_7z_leaves_nothing(self):
      path = self.tar("n.7z", "--format", "7zip")
      self.hurt(path, at=60)
      self.assertEqual(self.recipe("unzip-file", source=path)["status"], "not_applied")
      self.assertEqual(self.names(), ["Notes/a.txt", "Notes/in/b.txt", "n.7z"])

   def test_a_download_stays_marked_as_one(self):
      flag = "0083;00000000;Safari;"
      os.chmod(self.put("Notes/locked.txt", "read only"), 0o444)
      for name, options in (("one.tar", ()), ("two.7z", ("--format", "7zip"))):
         with self.subTest(name=name):
            path = self.tar(name, *options)
            subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", flag, path], check=True)
            self.recipe("unzip-file", source=path)
            into = os.path.join(self.root, name.split(".")[0], "Notes")
            self.assertEqual([self.flag(os.path.join(into, inside)) for inside in ("a.txt", "in/b.txt", "locked.txt")], [flag] * 3)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(into, "locked.txt")).st_mode), 0o444)

   def test_a_folder_packed_small_comes_back_the_same(self):
      source = self.folder_of_two("Notes.v2")
      result = self.recipe("pack-folder-small", folder=source)
      self.assertEqual(result["status"], "done", result)
      self.assertLess(result["mb"], result["was_mb"])
      os.rename(source, os.path.join(self.root, "kept"))
      self.assertEqual(self.recipe("unzip-file", source=os.path.join(self.root, "Notes.v2.aar"))["status"], "done")
      subprocess.run(["/usr/bin/diff", "-r", source, os.path.join(self.root, "kept")], check=True)

   def test_a_packed_folder_that_does_not_match_is_not_kept(self):
      source = self.folder_of_two()
      real = archives.run

      def changed_meanwhile(*command, **options):
         if command[1] == "verify":
            self.put("Notes/a.txt", "changed")

         return real(*command, **options)

      with mock.patch.object(archives, "run", changed_meanwhile):
         result = self.recipe("pack-folder-small", folder=source)

      self.assertEqual(result["status"], "not_applied", result)
      self.assertIn("does not match", result["reason"])
      self.assertEqual(self.names(), ["Notes/a.txt", "Notes/in/b.txt"])

   def test_only_a_folder_is_packed_small(self):
      self.assertEqual(self.recipe("pack-folder-small", folder=self.put("a.txt"))["status"], "refused")


class LostRowsTest(FileCase):
   def make(self, run, *names):
      for name in names:
         files.new_folder(os.path.join(self.root, name), run)

   def folders(self):
      return sorted(os.listdir(self.root))

   def test_a_run_that_lost_rows_is_not_called_undone(self):
      with mock.patch.object(actions, "ROW_LIMIT", 5):
         self.make("aaaaaaaa", *"abcdefgh")
         result = registry.respond("undo", {"change": "aaaaaaaa"})[0]

      self.assertEqual((result["status"], result.get("lost"), len(result["actions"])), ("partial", 3, 5), result)
      self.assertEqual(self.folders(), ["a", "b", "c"])

   def test_only_the_run_that_lost_rows_is_partial(self):
      with mock.patch.object(actions, "ROW_LIMIT", 5):
         self.make("aaaaaaaa", "a", "b", "c")
         self.make("bbbbbbbb", "d", "e", "f")
         newer = registry.respond("undo", {"change": "bbbbbbbb"})[0]
         older = registry.respond("undo", {"change": "aaaaaaaa"})[0]

      self.assertEqual((newer["status"], "lost" in newer), ("undone", False), newer)
      self.assertEqual((older["status"], older.get("lost")), ("partial", 1), older)
      self.assertEqual(self.folders(), ["a"])

   def test_a_row_already_put_back_is_not_missed_when_it_goes(self):
      with mock.patch.object(actions, "ROW_LIMIT", 5):
         self.make("aaaaaaaa", "a", "b", "c")
         registry.respond("undo", {"change": "aaaaaaaa"})
         self.make("bbbbbbbb", "d", "e", "f")
         again = registry.respond("undo", {"change": "aaaaaaaa"})[0]

      self.assertEqual((again["status"], again.get("lost"), len(again["actions"])), ("undone", None, 2), again)


class ReadTest(FileCase):
   def test_reading_recipes(self):
      self.put("a.txt", "same")
      self.put("in/b.txt", "same")
      self.put("in/big.bin", "z" * 2100000, days=40)
      self.assertEqual(self.recipe("list-folder", path=self.root)["count"], 2)
      self.assertEqual([row["name"] for row in self.recipe("find-files", path=self.root, name="B.")["items"]], ["in/b.txt"])
      self.assertEqual([row["name"] for row in self.recipe("find-big-files", path=self.root, larger_mb="2")["items"]], ["in/big.bin"])
      self.assertEqual(self.recipe("find-recent-files", path=self.root)["count"], 2)
      self.assertEqual(self.recipe("find-duplicate-files", path=self.root)["items"][0]["same"], ["a.txt", "in/b.txt"])

   def test_copies_that_share_their_room_are_not_counted_as_space_to_win(self):
      first = self.put("a.bin", os.urandom(1000000).hex())
      self.recipe("copy-file", source=first)
      shared = self.recipe("find-duplicate-files", path=self.root)
      self.assertEqual((shared["extra_mb"], shared["frees_at_least_mb"]), (2.0, 0.0), shared)

   def test_the_copy_that_stays_is_not_counted_as_freed(self):
      text = os.urandom(1000000).hex()
      self.put("old.bin", text, days=3)
      self.recipe("copy-file", source=self.put("new.bin", text))
      result = self.recipe("find-duplicate-files", path=self.root)
      self.assertEqual((result["extra_mb"], result["frees_at_least_mb"]), (4.0, 0.0), result)

   def test_each_file_is_read_whole_only_once(self):
      large = "z" * 200000
      for name, text in (("a", "same"), ("b", "same"), ("c", large), ("d", large), ("e", large[:-1] + "y"), ("alone", "of its size")):
         self.put(name, text)

      read = []
      real = files.digest
      with mock.patch.object(files, "digest", lambda path, limit=None: read.append((os.path.basename(path), limit)) or real(path, limit)):
         groups, is_cut, unread = files.same_files(self.root)

      self.assertEqual([sorted(map(os.path.basename, group)) for group in groups], [["c", "d"], ["a", "b"]])
      self.assertEqual(sorted(name for name, limit in read if limit is None), ["a", "b", "c", "d", "e"])
      self.assertEqual(sorted(name for name, limit in read if limit), ["c", "d", "e"])

   def test_copies_with_room_of_their_own_carry_no_lower_figure(self):
      text = os.urandom(1000000).hex()
      for name in ("a.bin", "b.bin"):
         with open(self.put(name, text), "rb+") as kept:
            os.fsync(kept.fileno())

      self.assertNotIn("frees_at_least_mb", self.recipe("find-duplicate-files", path=self.root))

   def test_a_file_that_will_not_open_is_not_passed_over_in_silence(self):
      self.put("a.txt", "same")
      os.chmod(self.put("b.txt", "same"), 0)
      result = self.recipe("find-duplicate-files", path=self.root)
      self.assertEqual((result["status"], result["groups"]), ("partial", 0))
      self.assertTrue(result["missing"])

   def test_facts_match_a_second_source(self):
      path = self.put("a.txt", "hello")
      facts = self.recipe("file-facts", path=path)
      other = subprocess.run(["/usr/bin/shasum", "-a", "256", path], capture_output=True, text=True).stdout.split()[0]
      self.assertEqual((facts["sha256"], facts["bytes"]), (other, 5))

   def test_compare(self):
      self.put("one/a", "1")
      self.put("one/b", "1")
      self.put("two/b", "22")
      result = self.recipe("compare-folders", first=os.path.join(self.root, "one"), second=os.path.join(self.root, "two"))
      self.assertEqual((result["only_in_first"], result["only_in_second"], result["different_size"]), (["a"], [], ["b"]))

   def compared(self):
      return self.recipe("compare-folders", first=os.path.join(self.root, "one"), second=os.path.join(self.root, "two"))

   def test_files_of_one_size_with_other_contents_are_not_the_same(self):
      long_start = "x" * (1 << 20)
      self.put("one/ledger", long_start + "1200")
      self.put("two/ledger", long_start + "9900")
      self.put("one/kept", "same")
      self.put("two/kept", "same")

      result = self.compared()

      self.assertEqual((result["status"], result["same"], result["different_contents"], result["different_size"]), ("ok", 1, ["ledger"], []))

   def test_a_file_that_cannot_be_read_is_not_called_the_same(self):
      self.put("one/shut", "same")
      os.chmod(self.put("two/shut", "same"), 0)

      result = self.compared()

      self.assertEqual((result["status"], result["same"], result["not_compared"]), ("partial", 0, ["shut"]))

   def test_files_left_when_the_time_is_over_are_not_called_the_same(self):
      self.put("one/late", "same")
      self.put("two/late", "same")

      with mock.patch.object(files, "HASH_SECONDS", -1):
         result = self.compared()

      self.assertEqual((result["status"], result["same"], result["not_compared"]), ("partial", 0, ["late"]))


class SharedSizeTest(FileCase):
   def big(self, name, megabytes=20):
      path = self.put(name)
      with open(path, "wb") as target:
         target.write(os.urandom(megabytes * 1000000))
         target.flush()
         os.fsync(target.fileno())

      return path

   def clone(self, source, name):
      target = self.put(name)
      os.remove(target)
      subprocess.run(["/bin/cp", "-c", source, target], check=True)

   def test_a_build_folder_of_clones_is_not_counted_as_room(self):
      self.put("web/package.json")
      self.put("api/package.json")
      cloned = self.big("web/node_modules/lib")
      self.clone(cloned, "kept/lib")
      self.big("api/node_modules/lib")

      found = self.recipe("folder-sizes", path=self.root)

      rows = {row["name"]: row.get("frees_at_least_gb") for row in found["build_folders"]}
      self.assertEqual(rows, {"web/node_modules": 0.0, "api/node_modules": None})
      self.assertEqual(found["build_folders_gb"], 0.02)
      self.assertIn("shared with copies", found["shared_note"])

   def test_a_large_item_says_what_it_shares(self):
      cloned = self.big("copy/lib")
      self.clone(cloned, "kept/lib")

      with mock.patch("sizes.MEASURE_FROM", 1e6):
         found = self.recipe("folder-sizes", path=self.root)

      self.assertEqual({row["name"]: row.get("frees_at_least_gb") for row in found["items"]}, {"copy": 0.0, "kept": 0.0})

   def test_a_file_linked_from_outside_is_not_room(self):
      from diagnosis import shared

      outside = self.big("outside/blob")
      os.makedirs(os.path.join(self.root, "folder"))
      os.link(outside, os.path.join(self.root, "folder", "blob"))
      self.big("twice/first")
      os.link(os.path.join(self.root, "twice", "first"), os.path.join(self.root, "twice", "second"))

      until = time.monotonic() + 30
      linked_out = shared.freed(os.path.join(self.root, "folder"), until, {})
      linked_inside = shared.freed(os.path.join(self.root, "twice"), until, {})

      self.assertEqual(linked_out, 0)
      self.assertEqual(round(linked_inside / 1e6), 20)

   def test_a_check_cut_short_claims_nothing(self):
      from diagnosis import shared

      cloned = self.big("copy/lib")
      self.clone(cloned, "kept/lib")

      found, is_whole = shared.shared({os.path.join(self.root, "copy"): 2e7}, time.monotonic() - 1)

      self.assertEqual((found, is_whole), ({}, False))


class FolderSizeTest(FileCase):
   def setUp(self):
      super().setUp()
      patched = mock.patch("sizes.SCANNER", os.path.join(self.data, "no-scanner"))
      patched.start()
      self.addCleanup(patched.stop)

   def big(self, name, megabytes):
      path = self.put(name)
      with open(path, "wb") as target:
         target.write(os.urandom(megabytes * 1000000))

      return path

   def sizes(self):
      return self.recipe("folder-sizes", path=self.root)

   def test_every_direct_child_counts_toward_the_total(self):
      self.big("video.mov", 30)
      self.big(".hidden/blob", 20)
      self.big("App.app/Contents/binary", 10)
      for number in range(16):
         self.big("small-%02d" % number, 1)

      found = self.sizes()

      self.assertEqual([row["name"] for row in found["items"][:3]], ["video.mov", ".hidden", "App.app"])
      self.assertEqual((found["total_gb"], found["left_out"], found["left_out_gb"]), (0.08, 4, 0.0))

   def scanner(self, script):
      path = os.path.join(os.path.dirname(self.root), "scanner")
      with open(path, "w") as target:
         target.write("#!/bin/sh\n" + script + "\n")

      os.chmod(path, 0o700)
      patched = mock.patch("sizes.SCANNER", path)
      patched.start()
      self.addCleanup(patched.stop)

   def test_the_disk_scanner_gives_the_sizes_and_the_rest_are_measured(self):
      self.big("seen/blob", 1)
      self.big("unseen/blob", 20)
      self.scanner("[ \"$1\" = sizes ] && [ \"$2\" = '%s' ] && echo '{\"seen\": 70000000}'" % self.root)

      found = self.sizes()

      self.assertEqual([(row["name"], row["gb"]) for row in found["items"]], [("seen", 0.07), ("unseen", 0.02)])
      self.assertEqual(found["status"], "ok")

   def test_a_scanner_that_fails_or_answers_nonsense_changes_nothing(self):
      self.big("folder/blob", 20)
      for script in ("exit 1", "echo usage", "echo '[1]'", "echo '{\"folder\": \"big\"}'"):
         with self.subTest(script=script):
            self.scanner(script)
            self.assertEqual([(row["name"], row["gb"]) for row in self.sizes()["items"]], [("folder", 0.02)])

   def test_only_folders_with_proof_of_a_build_tool_are_build_folders(self):
      self.big("code/Cargo.toml", 1)
      self.big("code/target/out", 20)
      self.big("photos/target/keep", 20)
      self.put("web/package.json")
      self.big("web/node_modules/lib", 10)
      self.big("lib/node_modules/tool", 10)
      self.put(".editor/add-on/package.json")
      self.big(".editor/add-on/node_modules/lib", 10)

      found = self.sizes()

      self.assertEqual([row["name"] for row in found["build_folders"]], ["code/target", "web/node_modules"])
      self.assertEqual(found["build_folders_gb"], 0.03)

   def test_a_build_folder_a_program_runs_from_is_not_counted_as_free(self):
      self.put("café/package.json")
      script = self.put("café/node_modules/serve.sh", "sleep 30\n")
      self.big("café/node_modules/lib", 20)
      running = subprocess.Popen(["/bin/sh", script])
      self.addCleanup(running.wait)
      self.addCleanup(running.kill)

      found = self.sizes()

      self.assertEqual([(row["name"], row.get("in_use")) for row in found["build_folders"]], [("café/node_modules", True)])
      self.assertEqual(found["build_folders_gb"], 0.0)
      self.assertIn("marked in_use", found["build_folders_note"])

   def start(self, command, folder):
      running = subprocess.Popen(command, cwd=os.path.join(self.root, folder))
      self.addCleanup(running.wait)
      self.addCleanup(running.kill)

   def in_use(self):
      return [(row["name"], row.get("in_use")) for row in self.sizes()["build_folders"]]

   def test_a_program_started_by_a_relative_path_keeps_its_folder_in_use(self):
      self.put("web/package.json")
      self.put("web/node_modules/serve.sh", "sleep 30\n")
      self.start(["/bin/sh", "node_modules/serve.sh"], "web")

      self.assertEqual(self.in_use(), [("web/node_modules", True)])

   def test_a_program_working_inside_a_build_folder_keeps_it_in_use(self):
      self.put("web/package.json")
      self.put("web/node_modules/lib")
      self.start(["/bin/sleep", "30"], "web/node_modules")

      self.assertEqual(self.in_use(), [("web/node_modules", True)])

   def test_a_program_started_by_name_is_found_by_the_file_it_runs(self):
      from diagnosis import folders

      with mock.patch("diagnosis.folders.observe.run", return_value="  71 app --port 80\n"):
         with mock.patch("diagnosis.folders.places_of", return_value=("/", "/work/target/debug/app")):
            self.assertEqual(folders.running_from(["/work/target", "/work/other"]), {"/work/target"})

   def test_long_names_keep_their_ends(self):
      deep = "/".join(["a" * 60, "b" * 60])
      self.put(deep + "/web/package.json")
      self.big(deep + "/web/node_modules/lib", 1)
      self.big("c" * 120 + ".mov", 2)

      found = self.sizes()
      build = found["build_folders"][0]["name"]
      names = [row["name"] for row in found["items"]]

      self.assertTrue(build.endswith("/web/node_modules"), build)
      self.assertEqual(len(build), 100)
      self.assertTrue(any(name.endswith("c.mov") for name in names), names)

   def test_a_folder_that_could_not_be_measured_makes_the_total_a_lower_bound(self):
      self.put("slow/file")
      with mock.patch("diagnosis.folders.measure", return_value=(0, "timed_out")):
         found = self.sizes()

      self.assertEqual((found["status"], found["total_at_least"], found["missing_count"]), ("partial", True, 1))


class PackedTest(helper.DataFolder):
   def setUp(self):
      super().setUp()
      self.root = os.path.join(os.path.dirname(os.path.realpath(self.data)), "work")
      os.makedirs(os.path.join(self.root, "deep"))
      for name, text in (("deep/other name.txt", "hello"), ("b.txt", "BBBB")):
         with open(os.path.join(self.root, name), "w") as target:
            target.write(text)

      self.packed = os.path.join(self.root, "x.zip")
      with zipfile.ZipFile(self.packed, "w", zipfile.ZIP_DEFLATED) as made:
         for name, text in (("a.txt", "hello"), ("b.txt", "bbbb"), ("only.txt", "alone in here"), ("__MACOSX/._a.txt", "x"), (".DS_Store", "x"), ("folder/", "")):
            made.writestr(name, text)

   def compare(self):
      return registry.respond("run_recipe", {"recipe": "compare-archive", "inputs": json.dumps({"archive": self.packed, "folder": self.root})})[0]

   def test_a_file_counts_as_a_copy_by_its_contents_and_not_its_name(self):
      found = self.compare()
      self.assertEqual((found["status"], found["in_the_folder_too"], found["only_in_zip"], found["only_in_zip_count"], found["not_compared"]), ("ok", 1, ["b.txt", "only.txt"], 2, []))

   def test_what_could_not_be_read_is_never_called_a_copy_or_missing(self):
      with mock.patch.object(files, "HASH_SECONDS", -1):
         found = self.compare()

      self.assertEqual((found["status"], found["in_the_folder_too"], found["only_in_zip"], found["not_compared"]), ("partial", 0, ["only.txt"], ["a.txt", "b.txt"]))

      with mock.patch.object(files, "WALK_SECONDS", -1):
         found = self.compare()

      self.assertEqual((found["status"], found["in_the_folder_too"], found["only_in_zip"], found["not_compared_count"]), ("partial", 0, [], 3))

   def test_a_damaged_file_in_the_zip_is_not_compared(self):
      with open(self.packed, "r+b") as target:
         target.seek(30 + len("a.txt"))
         target.write(b"\xff\xff\xff")

      self.assertEqual((self.compare()["not_compared"], self.compare()["status"]), (["a.txt"], "partial"))

   def test_no_file_is_opened_once_the_time_is_over(self):
      with mock.patch.object(files, "HASH_SECONDS", -1), mock.patch.object(zipfile.ZipFile, "open") as opened:
         self.assertEqual(self.compare()["not_compared"], ["a.txt", "b.txt"])

      opened.assert_not_called()

   def test_a_zip_that_is_not_here_is_refused_before_it_is_opened(self):
      link = os.path.join(self.root, "link.zip")
      os.symlink(self.packed, link)
      away = mock.Mock(st_mode=stat.S_IFREG | 0o644, st_flags=files.ONLY_IN_ICLOUD)
      with mock.patch.object(zipfile, "ZipFile") as opened:
         with self.assertRaisesRegex(files.Refusal, "not a file on this Mac"):
            files.compare_archive(link, self.root)

         with mock.patch.object(files, "existing", return_value=away), self.assertRaisesRegex(files.Refusal, "only in iCloud"):
            files.compare_archive(self.packed, self.root)

      opened.assert_not_called()

   def test_a_folder_entry_with_data_in_it_is_not_passed_over(self):
      with zipfile.ZipFile(self.packed, "w") as made:
         made.writestr("secret/", "data")

      self.assertEqual(self.compare()["only_in_zip"], ["secret/"])

   def test_another_kind_of_archive_is_refused(self):
      with open(self.packed, "wb") as target:
         target.write(b"no zip")

      self.assertEqual(self.compare()["status"], "refused")


if __name__ == "__main__":
   unittest.main()
