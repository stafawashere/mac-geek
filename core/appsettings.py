"""Reset the main settings of one app, with a private copy that puts them back. Nothing is removed before its copy was read back."""
import hashlib
import os
import plistlib
import re
import secrets
import subprocess

import actions
import apps
import files
import preferences
import screen
import tasks
from store import Refusal

DEFAULTS = "/usr/bin/defaults"
SECONDS = 5
SIZE_LIMIT = 5000000
PARTS = {"plain": (), "host": ("-currentHost",)}
NOTHING = {"plain": None, "host": None}
COPY = re.compile(re.escape(actions.COPY) + r"[0-9a-f]{16}\.plist")
MANAGED = "/Library/Managed Preferences"
GUARDED = (
   "1password", "agilebits", "lastpass", "dashlane", "bitwarden", "keepass", "enpass", "authy", "yubi", "keeper", "callpod", "nordpass", "strongbox", "protonpass",
   "crowdstrike", "sentinelone", "eset", "jamf", "kandji", "mosyle", "paloaltonetworks", "cisco", "sophos", "malwarebytes", "norton", "symantec", "mcafee", "bitdefender", "kaspersky", "obdev", "objective-see",
)
PERSONAL = re.compile(r"licen[cs]e|serial|token|auth|account|log-?in|sign-?in|register|registration|profile|session|history", re.IGNORECASE)
UNREAD = "macOS did not hand over the settings of this app, or they are too large to copy. Nothing was changed."


def defaults(*arguments):
   """The only route in and out. What it writes is readable by this person alone."""
   try:
      done = subprocess.run(
         [DEFAULTS, *arguments],
         stdin=subprocess.DEVNULL,
         capture_output=True,
         env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
         timeout=SECONDS,
         umask=0o077,
      )
   except subprocess.TimeoutExpired:
      raise Refusal("timed_out", "macOS took too long over the settings of this app.") from None
   except OSError:
      raise Refusal("unavailable", UNREAD) from None

   if done.returncode != 0:
      raise Refusal("failed", "macOS refused to read or change the settings of this app.")

   return done.stdout


def parsed(raw):
   try:
      value = plistlib.loads(raw)
   except Exception:
      value = None

   if not isinstance(value, dict):
      raise Refusal("unavailable", UNREAD)

   return value


def digest(value):
   """The same for equal settings only. Python calls 1, 1.0 and True equal, and an app does not."""
   if not value:
      return None

   return hashlib.sha256(plistlib.dumps(value, fmt=plistlib.FMT_BINARY, sort_keys=True)).hexdigest()


def export(bundle, part):
   """The settings as macOS has them now, and the bytes it wrote. An exit code of 0 does not prove that it wrote anything."""
   store = actions.journal()
   name = actions.COPY + secrets.token_hex(8) + ".part"
   with store.folder(create=True):
      pass

   try:
      defaults(*PARTS[part], "export", bundle, os.path.join(store.root, name))
      try:
         raw = store.take(name, SIZE_LIMIT)
      except Refusal:
         raise Refusal("unavailable", UNREAD) from None
   finally:
      store.drop([name])

   return parsed(raw), raw


def read_now(bundle):
   return {part: export(bundle, part)[0] for part in PARTS}


# Copies


def copies(what):
   return {kept["file"] for side in ("before", "after") for kept in (what[side] or NOTHING).values() if kept}


def read_copy(kept):
   if kept is None:
      return {}

   is_ours = COPY.fullmatch(kept["file"]) is not None
   value = parsed(actions.journal().take(kept["file"], SIZE_LIMIT)) if is_ours else {}
   if digest(value) != kept["digest"]:
      raise Refusal("damaged", "The saved copy of the settings is not what was saved. Nothing was changed.")

   return value


def capture(bundle, part):
   """Copy one part, read the copy back from the disk and compare it with a second look at the settings."""
   value, raw = export(bundle, part)
   if not value:
      return None

   kept = {"file": actions.COPY + secrets.token_hex(8) + ".plist", "digest": digest(value), "count": len(value)}
   try:
      actions.journal().put(kept["file"], raw)
   except OSError:
      raise Refusal("full", "The copy of the settings could not be saved, so nothing was changed.") from None

   if digest(read_copy(kept)) != digest(export(bundle, part)[0]):
      raise Refusal("conflict", "The settings changed while they were being copied. Nothing was changed. Try again.")

   return kept


def clear():
   """Forget every copy. A reset from before can no longer be undone after this."""
   store = actions.journal()
   if not (store.beside(actions.COPY) or store.beside(actions.STRAY)):
      return 0

   with store.locked():
      names = store.beside(actions.COPY) + store.beside(actions.STRAY)
      store.drop(names)

   return len(names)


# What is left alone


def is_guarded(bundle):
   words = re.split(r"[.]", bundle.casefold())
   is_private = bundle.casefold() in {name.casefold() for name in apps.PRIVATE}

   return is_private or any(word.startswith(GUARDED) for word in words)


def refuse_kind(bundle):
   """Apps whose settings are never touched, judged by the name the app has for itself."""
   if not tasks.IDENTIFIER.fullmatch(bundle):
      raise Refusal("off_limits", "This app does not say clearly what it is, so its settings were left alone.")

   if bundle.casefold().startswith(("com.apple.", "com.anthropic.")):
      raise Refusal("off_limits", "mac-geek does not reset apps from Apple or Claude itself.")

   if is_guarded(bundle):
      raise Refusal("off_limits", "This app guards passwords or the security of this Mac, so its settings are left alone.")

   if os.path.lexists(os.path.join(files.home(), "Library", "Containers", bundle)):
      raise Refusal("off_limits", "macOS keeps the settings of this app in a closed place of its own, which mac-geek does not touch.")


def refuse_surroundings(bundle):
   """The apps that run Claude, up to the one that shows its permission prompts."""
   above = set(apps.ancestors())
   wanted = bundle.casefold()
   around = [app.bundle.casefold() for app in apps.running() if app.process in above]
   if any(name == wanted or name.startswith(wanted + ".") for name in around):
      raise Refusal("off_limits", "This app runs Claude, so mac-geek does not reset it.")


def is_managed(bundle, names):
   import pwd

   account = pwd.getpwuid(os.getuid()).pw_name
   if any(os.path.lexists(os.path.join(MANAGED, *folder, bundle + ".plist")) for folder in ((), (account,))):
      return True

   for name in names:
      with preferences.strings(name, bundle) as made:
         if not made:
            raise Refusal("unavailable", UNREAD)

         if preferences.library.CFPreferencesAppValueIsForced(*made):
            return True

   return False


# Planning and doing


def plan(app):
   """What a reset would do. This reads the settings and writes nothing."""
   path, bundle = tasks.installed(app)
   refuse_kind(bundle)
   if tasks.system_parts(path) & {"SystemExtensions", "LaunchDaemons"}:
      raise Refusal("off_limits", "This app adds parts to macOS itself, so its settings are left alone.")

   refuse_surroundings(bundle)
   tasks.refuse_open(app, bundle)
   found = {part: parsed(defaults(*option, "export", bundle, "-")) for part, option in PARTS.items()}
   names = sorted({name for value in found.values() for name in value})
   if is_managed(bundle, names):
      raise Refusal("managed", "An organisation manages settings of this app, so they were left alone.")

   if not names:
      raise Refusal("nothing_to_do", "This app has no main settings to reset.")

   name = os.path.basename(path)[: -len(".app")]

   return {"app": name, "bundle": bundle, "now": {part: digest(value) for part, value in found.items()}, "lines": lines(screen.tidy(name), names)}


def lines(app, names):
   personal = sum(PERSONAL.search(name) is not None for name in names)
   hint = " %d of its settings look like that kind." % personal if personal else ""

   return [
      "Reset the %d main settings of %s, so it starts as if new. A private copy is kept first, and undo puts it back." % (len(names), app),
      app + " may ask to sign in or for a licence until this is undone, and it may not find its library or recent files." + hint,
      "Only the main settings are covered. Documents, saved passwords and other files of the app stay as they are.",
      "If the app keeps its settings online, they may come back by themselves.",
   ]


def reset(app, bundle, now, run_id=""):
   what = {"app": app, "bundle": bundle, "before": None, "after": dict(NOTHING)}

   return actions.perform("settings", what, "Reset the settings of " + app, run_id)


# The journal's side


def prepare(what):
   refuse_kind(what["bundle"])
   tasks.refuse_open(what["app"], what["bundle"])
   what["before"] = {part: capture(what["bundle"], part) for part in PARTS}


def kept_digest(kept):
   return kept["digest"] if kept else None


def side(kind, what):
   """Without a recorded copy nothing was removed yet. Partly means every part is at one of the two sides."""
   if what["before"] is None:
      return "before"

   now = {part: digest(value) for part, value in read_now(what["bundle"]).items()}
   at = {name: [now[part] == kept_digest(what[name][part]) for part in PARTS] for name in ("before", "after")}
   if all(at["before"]):
      return "before"

   if all(at["after"]):
      return "after"

   return "partly" if all(map(any, zip(at["before"], at["after"]))) else "other"


def write(kind, what, target):
   """Every part that is about to go must be equal to a copy that can be read, and every copy to put back must be whole."""
   bundle = what["bundle"]
   wanted, leaving = what[target], what["after" if target == "before" else "before"]
   refuse_kind(bundle)
   for kept in (*wanted.values(), *leaving.values()):
      read_copy(kept)

   tasks.refuse_open(what["app"], bundle)
   now = {part: digest(value) for part, value in read_now(bundle).items()}
   parts = [part for part in PARTS if now[part] != kept_digest(wanted[part])]
   if any(now[part] not in (None, kept_digest(leaving[part])) for part in parts):
      raise Refusal("conflict", "The app changed its settings meanwhile. Nothing was changed.")

   for part in parts:
      if now[part]:
         defaults(*PARTS[part], "delete", bundle)

      if wanted[part]:
         defaults(*PARTS[part], "import", bundle, os.path.join(actions.journal().root, wanted[part]["file"]))


def stopped(what, found):
   """Why these settings cannot be put back now, or None."""
   if found == "before":
      return None

   if found not in ("after", "partly", "other"):
      return Refusal(found, UNREAD)

   try:
      refuse_kind(what["bundle"])
      tasks.refuse_open(what["app"], what["bundle"])
      for kept in what["before"].values():
         read_copy(kept)
   except Refusal as error:
      return error

   return None


def since(what):
   """The settings as they are now, and how many of them differ from what the change left."""
   now = read_now(what["bundle"])
   changed = 0
   for part, value in now.items():
      left = read_copy(what["after"][part])
      changed += sum(digest({name: value.get(name)} if name in value else None) != digest({name: left[name]} if name in left else None) for name in {*value, *left})

   return {part: digest(value) for part, value in now.items()}, changed


def told(what, count):
   app = screen.tidy(what["app"])

   return ["%s changed %d settings since. The ones from before replace them, and a private copy of the newer ones is kept so they can come back." % (app, count)]
