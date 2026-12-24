"""Which apps are running, which one a name means, and which ones mac-geek never drives."""
import collections
import ctypes
import os
import time

import native
from observe import run
from store import Refusal

App = collections.namedtuple("App", "process name bundle is_active is_hidden has_windows")

PRIVATE = {
   "com.apple.Passwords": "holds passwords",
   "com.apple.keychainaccess": "holds passwords",
   "com.1password.1password": "holds passwords",
   "com.bitwarden.desktop": "holds passwords",
   "com.dashlane.dashlanephonefinal": "holds passwords",
   "org.keepassxc.keepassxc": "holds passwords",
}
PROMPTS = (
   "com.apple.UserNotificationCenter",
   "com.apple.SecurityAgent",
   "com.apple.LocalAuthentication.UIAgent",
   "com.apple.coreservices.uiagent",
   "com.apple.accessibility.universalAccessAuthWarn",
   "com.apple.loginwindow",
   "com.apple.PassKit.PaymentAuthorizationUIExtension",
)
OPEN_SECONDS = 8


def python_string(reference):
   if not reference:
      return ""

   return native.python_text(reference)


def running():
   """Every app macOS knows about right now."""
   pool = native.runtime.objc_autoreleasePoolPush()
   try:
      ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
      native.let_system_catch_up()
      workspace = native.send(native.owner("NSWorkspace"), "sharedWorkspace")
      listed = native.send(workspace, "runningApplications")
      found = []

      for index in range(native.core.CFArrayGetCount(listed)):
         item = native.core.CFArrayGetValueAtIndex(listed, index)
         found.append(App(
            native.send(item, "processIdentifier", result=ctypes.c_int),
            python_string(native.send(item, "localizedName")),
            python_string(native.send(item, "bundleIdentifier")),
            native.send(item, "isActive", result=ctypes.c_bool),
            native.send(item, "isHidden", result=ctypes.c_bool),
            native.send(item, "activationPolicy", result=ctypes.c_long) == 0,
         ))
   finally:
      native.runtime.objc_autoreleasePoolPop(pool)

   if not found:
      raise Refusal("unavailable", "macOS did not list the running apps.")

   return found


def find(name):
   """Return the one running app with this name or bundle identifier."""
   listed = running()
   wanted = name.casefold()
   matches = [app for app in listed if wanted in (app.name.casefold(), app.bundle.casefold())]
   in_front = [app for app in matches if app.has_windows]
   matches = in_front or matches

   if not matches:
      raise Refusal("not_running", "No running app is called " + name + ". Open it first with open_app.")

   if len(matches) > 1:
      raise Refusal("ambiguous", "%d running apps are called %s. Quit the extra one, or use its bundle identifier." % (len(matches), name))

   return matches[0]


def ancestors():
   """The processes that started this command, up to the app that shows its permission prompts."""
   chain = []
   process = os.getppid()
   while process > 1 and len(chain) < 32:
      chain.append(process)
      try:
         process = int(run("/bin/ps", "-o", "ppid=", "-p", str(process)))
      except Exception:
         raise Refusal("unavailable", "The app that runs this command could not be worked out, so nothing was pressed.") from None

   return chain


def readable(app):
   """Refuse apps whose contents are secrets."""
   if app.bundle in PRIVATE:
      raise Refusal("off_limits", app.name + " " + PRIVATE[app.bundle] + ", so mac-geek does not read or use it.")

   return app


def drivable(app):
   """Refuse anything that would let Claude answer a prompt meant for the person."""
   readable(app)
   if app.bundle in PROMPTS:
      raise Refusal("off_limits", "This is a macOS permission or password prompt. Only the person at the Mac can answer it.")

   is_claude = app.bundle.startswith("com.anthropic.")
   if is_claude or app.process in ancestors():
      raise Refusal("off_limits", app.name + " runs Claude and shows its permission prompts, so mac-geek does not press or type there.")

   return app


def open_app(name):
   """Open an app without bringing it to the front, and wait until macOS lists it with a menu bar."""
   try:
      app = find(name)
      return {"status": "already_open", "app": app.name, "bundle": app.bundle}
   except Refusal as error:
      if error.status != "not_running":
         raise

   is_identifier = "." in name and " " not in name and not name.endswith(".app")
   try:
      run("/usr/bin/open", "-g", "-b" if is_identifier else "-a", name)
   except Exception as error:
      raise Refusal("not_found", "macOS could not open an app called " + name + ".") from error

   give_up = time.monotonic() + OPEN_SECONDS
   while time.monotonic() < give_up:
      app = next((app for app in running() if name.casefold() in (app.name.casefold(), app.bundle.casefold())), None)
      if app and is_ready(app):
         return {"status": "done", "app": app.name, "bundle": app.bundle}

      time.sleep(0.05)

   raise Refusal("not_verified", name + " was started but did not show a menu bar in time.")


def activate(app):
   """The same as a click on its Dock icon, so a closed or minimized window can come back."""
   if not app.bundle:
      return

   try:
      run("/usr/bin/open", "-b", app.bundle)
   except Exception:
      pass


def is_ready(app):
   if not native.is_trusted():
      return True

   try:
      return native.attribute(native.application(app.process), "AXMenuBar") is not None
   except native.Failure:
      return False
