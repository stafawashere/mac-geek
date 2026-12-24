import hashlib
import os
import sqlite3
import tempfile
import unittest

import helper
import photolibrary
from store import Refusal

PHOTO, VIDEO = 0, 1


class PhotoAuditTest(unittest.TestCase):
   def setUp(self):
      folder = tempfile.TemporaryDirectory()
      self.addCleanup(folder.cleanup)
      self.library = folder.name
      os.makedirs(os.path.join(self.library, "database"))
      self.database = os.path.join(self.library, photolibrary.DATABASE)
      connection = sqlite3.connect(self.database)
      connection.execute("create table ZASSET (Z_PK integer primary key, ZUUID, ZKIND, ZKINDSUBTYPE, ZISDETECTEDSCREENSHOT, ZFAVORITE, ZHIDDEN, ZTRASHEDSTATE, ZDURATION, ZDATECREATED, ZBUNDLESCOPE)")
      connection.execute("create table ZADDITIONALASSETATTRIBUTES (ZASSET, ZORIGINALFILESIZE, ZORIGINALSTABLEHASH, ZORIGINALFILENAME, ZIMPORTEDBYDISPLAYNAME)")
      connection.commit()
      connection.close()
      self.number = 0

   def add(self, name, gb, kind=PHOTO, stored=False, **values):
      self.number += 1
      uuid = "%036d" % self.number
      row = {"Z_PK": self.number, "ZUUID": uuid, "ZKIND": kind, "ZKINDSUBTYPE": 0, "ZISDETECTEDSCREENSHOT": 0, "ZFAVORITE": 0, "ZHIDDEN": 0, "ZTRASHEDSTATE": 0, "ZDURATION": 30, "ZDATECREATED": 0, "ZBUNDLESCOPE": 0}
      row.update({key: value for key, value in values.items() if key in row})
      connection = sqlite3.connect(self.database)
      connection.execute("insert into ZASSET (%s) values (%s)" % (",".join(row), ",".join("?" * len(row))), tuple(row.values()))
      connection.execute("insert into ZADDITIONALASSETATTRIBUTES values (?,?,?,?,?)", (self.number, int(gb * 1e9), values.get("hash"), name, values.get("source", "Camera")))
      connection.commit()
      connection.close()
      if stored:
         os.makedirs(os.path.join(self.library, "originals", uuid[0]), exist_ok=True)
         with open(os.path.join(self.library, "originals", uuid[0], uuid + ".jpeg"), "wb") as target:
            target.write(os.urandom(5000000))

   def fingerprint(self):
      with open(self.database, "rb") as source:
         return hashlib.sha256(source.read()).hexdigest()

   def audit(self):
      found = photolibrary.audit(self.library)

      return found, {group["group"]: group for group in found["groups"]}

   def test_each_group_holds_its_own_items_and_the_library_is_not_written(self):
      self.add("long.mov", 2, VIDEO)
      self.add("blink.mov", 0.1, VIDEO, ZDURATION=1)
      self.add("record.mov", 0.2, VIDEO, ZKINDSUBTYPE=103, ZDURATION=1)
      self.add("shot.png", 0.3, ZISDETECTEDSCREENSHOT=1)
      self.add("clip.mp4", 0.4, VIDEO, source="TikTok")
      self.add("secret.mov", 3, VIDEO, ZHIDDEN=1)
      self.add("gone.jpg", 0.5, ZTRASHEDSTATE=1)
      self.add("shared.mov", 7, VIDEO, ZBUNDLESCOPE=3)
      before = self.fingerprint()

      found, groups = self.audit()

      sizes = {name: (group["items"], group["gb"]) for name, group in groups.items()}
      self.assertEqual(sizes, {
         "videos over 500 MB": (1, 2.0), "videos under 2 seconds": (1, 0.1), "screen recordings": (1, 0.2), "screenshots": (1, 0.3),
         "saved from TikTok": (1, 0.4), "hidden, not looked at": (1, 3.0), "in Recently Deleted": (1, 0.5),
      })
      self.assertEqual(found["library"]["items"], 6)
      self.assertNotIn("secret.mov", [row["name"] for row in found["largest"]])
      self.assertEqual(found["largest"][0]["name"], "long.mov")
      self.assertEqual(self.fingerprint(), before)

   def test_a_screenshot_is_not_counted_again_under_the_app_that_saved_it(self):
      self.add("shot.png", 0.3, ZISDETECTEDSCREENSHOT=1, source="SpringBoard")

      _, groups = self.audit()

      self.assertEqual(sorted(groups), ["screenshots"])

   def test_every_set_of_copies_keeps_the_favorite_or_the_stored_one(self):
      self.add("a.jpg", 1, hash="one", ZFAVORITE=1)
      self.add("b.jpg", 1, hash="one")
      self.add("c.jpg", 2, hash="two")
      self.add("d.jpg", 2, hash="two", stored=True)
      self.add("e.jpg", 4, hash="three")
      self.add("f.jpg", 4, hash="three", ZHIDDEN=1)

      _, groups = self.audit()

      copies = groups["extra copies of the same picture"]
      self.assertEqual((copies["items"], copies["gb"], copies["gb_on_this_mac"]), (2, 3.0, 0.0))

   def test_a_folder_that_is_not_a_library_is_refused(self):
      os.remove(self.database)

      with self.assertRaises(Refusal) as refused:
         photolibrary.audit(self.library)

      self.assertEqual(refused.exception.status, "not_found")
