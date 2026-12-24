"""Known places that grow, with what it costs to get each one back. Nothing here is ever deleted.

The list of places draws on macos-cleanup and whyslow, both under the MIT licence. See docs/third-party.md.
"""
import json
import os
import time

from diagnosis import folders
from diagnosis.shared import MEASURE_FROM, shared
from observe import Unread, gigabytes, label, run

SMALLEST = 1e8
AGAIN = "downloads again when it is needed"
BUILT = "is built again, and the next build is slow"
BY_HAND = "comes back only when its tool is told to install it again"
IN_USE = "a running program uses it now, so quit that program first"
SIMULATORS = "Library/Developer/CoreSimulator/Devices"
SIMULATOR_ROWS = 8
COMES_BACK = (
   ("npm downloads", ".npm", AGAIN),
   ("Yarn downloads", "Library/Caches/Yarn", AGAIN),
   ("Bun downloads", ".bun/install/cache", AGAIN),
   ("pip downloads", "Library/Caches/pip", AGAIN),
   ("uv downloads", ".cache/uv", AGAIN),
   ("Rust downloads", ".cargo/registry", AGAIN),
   ("Go downloads", "go/pkg/mod", AGAIN),
   ("Go build cache", "Library/Caches/go-build", BUILT),
   ("Maven downloads", ".m2/repository", AGAIN),
   ("Gradle cache", ".gradle/caches", BUILT),
   ("CocoaPods cache", "Library/Caches/CocoaPods", AGAIN),
   ("Swift package cache", "Library/Caches/org.swift.swiftpm", AGAIN),
   ("Homebrew downloads", "Library/Caches/Homebrew", AGAIN),
   ("JetBrains cache", "Library/Caches/JetBrains", "is built again, and the next start is slow"),
   ("Xcode build output", "Library/Developer/Xcode/DerivedData", BUILT),
   ("Xcode device files", "Library/Developer/Xcode/iOS DeviceSupport", "is copied again when the device is connected"),
   ("simulator cache", "Library/Developer/CoreSimulator/Caches", BUILT),
   ("Spotify cache", "Library/Caches/com.spotify.client", AGAIN),
   ("Chrome cache", "Library/Caches/Google/Chrome", AGAIN),
   ("Brave cache", "Library/Caches/BraveSoftware", AGAIN),
   ("Playwright browsers", "Library/Caches/ms-playwright", BY_HAND),
   ("Puppeteer browsers", ".cache/puppeteer", BY_HAND),
   ("Ollama models", ".ollama/models", BY_HAND),
   ("Hugging Face models", ".cache/huggingface", AGAIN),
   ("Rust toolchains", ".rustup/toolchains", BY_HAND),
   ("Codex runtimes", ".cache/codex-runtimes", AGAIN),
)
ONLY_COPY = (
   ("iPhone and iPad backups", "Library/Application Support/MobileSync/Backup", "may be the only copy of a lost device. Manage them in Finder"),
   ("Xcode archives", "Library/Developer/Xcode/Archives", "needed to read crash reports of released apps. Manage them in the Xcode Organizer"),
   ("simulators", "Library/Developer/CoreSimulator/Devices", "hold the apps and data put on them. Manage them in Xcode"),
   ("Docker data", "Library/Containers/com.docker.docker", "holds containers and volumes. Manage it in Docker"),
   ("UTM machines", "Library/Containers/com.utmapp.UTM", "hold whole systems with their files. Manage them in UTM"),
   ("Parallels machines", "Parallels", "hold whole systems with their files. Manage them in Parallels"),
   ("Messages attachments", "Library/Messages/Attachments", "deleting them removes them from the chats. Manage them in System Settings, General, Storage"),
   ("Claude session history", ".claude/projects", "old conversations could not be resumed or searched after"),
   ("Claude virtual machine", "Library/Application Support/Claude/vm_bundles", "it downloads again, and what is only inside it is lost. Manage it in Claude"),
   ("Trash", ".Trash", "gives its room back when emptied, and then nothing in it can be restored"),
)


def simulators():
   """One row for each device, because one booted device can hold nearly all of the room."""
   try:
      listed = json.loads(run("/usr/bin/xcrun", "simctl", "list", "-j", "devices"))["devices"]
      found = [
         {"name": label(device["name"], 40), "gb": gigabytes(device["dataPathSize"]), "booted": device["state"] == "Booted"}
         for devices in listed.values()
         for device in devices
         if device.get("dataPathSize", 0) >= SMALLEST
      ]
   except (ValueError, KeyError, TypeError):
      raise Unread("unavailable") from None

   return sorted(found, key=lambda row: -row["gb"])[:SIMULATOR_ROWS]


def known(seconds):
   """The sizes of the known places on this Mac, in two lists."""
   home = os.path.expanduser("~")
   until = time.monotonic() + seconds
   there = {os.path.join(home, place): name for name, place, _ in COMES_BACK + ONLY_COPY if os.path.isdir(os.path.join(home, place))}
   measured = folders.measure_all(list(there), seconds)
   not_read = sorted(there[path] for path, (_, state) in measured.items() if state != "whole")
   if there and len(not_read) == len(there):
      raise Unread(next(iter(measured.values()))[1])

   busy = folders.running_from(list(there))
   alone, _ = shared({path: size for path, (size, state) in measured.items() if state == "whole" and size >= MEASURE_FROM}, until)

   def rows(places, can_come_back=False):
      found = []
      for name, place, cost in places:
         path = os.path.join(home, place)
         size, state = measured.get(path, (0, "whole"))
         if size >= SMALLEST:
            entry = {"name": name, "gb": gigabytes(size), "cost": cost, **({} if state == "whole" else {"at_least": True})}
            if path in alone:
               entry["frees_at_least_gb"] = gigabytes(alone[path])

            if can_come_back and busy is None:
               entry["use"] = "not checked"
            elif can_come_back and path in busy:
               entry.update(cost=IN_USE, in_use=True)

            found.append(entry)

      return sorted(found, key=lambda row: -row["gb"])

   devices = []
   if os.path.isdir(os.path.join(home, SIMULATORS)):
      try:
         devices = simulators()
      except Unread as error:
         devices = error

   return {"comes_back": rows(COMES_BACK, True), "only_copy": rows(ONLY_COPY), "places_not_read": not_read, "simulators": devices}
