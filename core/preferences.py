"""Six Dock and Finder settings, read and written through Core Foundation."""
import collections
import contextlib
import ctypes

Setting = collections.namedtuple("Setting", "domain key default tradeoff takes_effect")

FINDER = "com.apple.finder"
FINDER_STEP = "Finder shows it after it relaunches. Hold Option, right-click Finder in the Dock and choose Relaunch."
DOCK = "com.apple.dock"
DOCK_STEP = "The Dock shows it the next time it starts. To see it sooner, you can quit Dock yourself in Activity Monitor, and macOS starts it again. Logging out does that too."

SETTINGS = {
   "path-bar": Setting(FINDER, "ShowPathbar", "off", "Shows where the open folder is. Uses a row of each window.", FINDER_STEP),
   "status-bar": Setting(FINDER, "ShowStatusBar", "off", "Shows the item count and free space. Uses a row of each window.", FINDER_STEP),
   "recent-apps": Setting(DOCK, "show-recents", "on", "Recent apps are quick to reopen, but Dock icons move around.", DOCK_STEP),
   "hide-dock": Setting(DOCK, "autohide", "off", "Hiding the Dock frees screen space, but reaching it takes an extra move.", DOCK_STEP),
   "magnify": Setting(DOCK, "magnification", "off", "Icons grow under the pointer. The movement can distract.", DOCK_STEP),
   "minimize-app": Setting(DOCK, "minimize-to-application", "off", "Minimized windows tuck into their app icon and are harder to spot.", DOCK_STEP),
}

DOCK_SIZE_KEYS = {"icon_points": "tilesize", "magnified_points": "largesize"}

UTF8 = 0x08000100
DOUBLE = 13
REFERENCE = ctypes.c_void_p
BOOLEAN = ctypes.c_ubyte
SIGNATURES = {
   "CFStringCreateWithCString": (REFERENCE, [REFERENCE, ctypes.c_char_p, ctypes.c_uint32]),
   "CFRelease": (None, [REFERENCE]),
   "CFGetTypeID": (ctypes.c_ulong, [REFERENCE]),
   "CFNumberGetTypeID": (ctypes.c_ulong, []),
   "CFNumberGetValue": (BOOLEAN, [REFERENCE, ctypes.c_long, ctypes.c_void_p]),
   "CFBooleanGetTypeID": (ctypes.c_ulong, []),
   "CFBooleanGetValue": (BOOLEAN, [REFERENCE]),
   "CFPreferencesAppSynchronize": (BOOLEAN, [REFERENCE]),
   "CFPreferencesAppValueIsForced": (BOOLEAN, [REFERENCE, REFERENCE]),
   "CFPreferencesCopyAppValue": (REFERENCE, [REFERENCE, REFERENCE]),
   "CFPreferencesCopyValue": (REFERENCE, [REFERENCE] * 4),
   "CFPreferencesSetValue": (None, [REFERENCE] * 5),
   "CFPreferencesSynchronize": (BOOLEAN, [REFERENCE] * 3),
}

library = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
for function, (result, arguments) in SIGNATURES.items():
   getattr(library, function).restype = result
   getattr(library, function).argtypes = arguments


def constant(name):
   reference = REFERENCE.in_dll(library, name).value
   if not reference:
      raise OSError(name + " is missing")

   return reference


USER = constant("kCFPreferencesCurrentUser")
ANY_HOST = constant("kCFPreferencesAnyHost")
THIS_HOST = constant("kCFPreferencesCurrentHost")
STORED = {"on": constant("kCFBooleanTrue"), "off": constant("kCFBooleanFalse"), "unset": None}


@contextlib.contextmanager
def strings(*texts):
   """Yield the texts as Core Foundation strings, or None when one could not be made."""
   made = [library.CFStringCreateWithCString(None, text.encode(), UTF8) for text in texts]
   try:
      yield made if all(made) else None
   finally:
      for reference in filter(None, made):
         library.CFRelease(reference)


def names(setting):
   details = SETTINGS[setting]

   return strings(details.key, details.domain)


def size(value):
   """Name a copied size in whole points and release it."""
   if not value:
      return "not set"

   try:
      is_number = library.CFGetTypeID(value) == library.CFNumberGetTypeID()
      points = ctypes.c_double()
      is_read = is_number and library.CFNumberGetValue(value, DOUBLE, ctypes.byref(points))

      return round(points.value) if is_read else "unknown"
   finally:
      library.CFRelease(value)


def dock_sizes():
   """Return the Dock icon size at rest and under the pointer."""
   found = {}
   for field, key in DOCK_SIZE_KEYS.items():
      with strings(key, SETTINGS["magnify"].domain) as made:
         found[field] = size(library.CFPreferencesCopyAppValue(*made)) if made else "unknown"

   return found


def describe(value):
   """Name a copied value and release it."""
   if not value:
      return "unset"

   try:
      if library.CFGetTypeID(value) != library.CFBooleanGetTypeID():
         return "unknown"

      return "on" if library.CFBooleanGetValue(value) else "off"
   finally:
      library.CFRelease(value)


def read(setting):
   """Return on, off, unset, managed or unknown for what is stored for this person."""
   with names(setting) as made:
      is_fresh = made and library.CFPreferencesAppSynchronize(made[1])
      if not is_fresh:
         return "unknown"

      if library.CFPreferencesAppValueIsForced(*made):
         return "managed"

      if describe(library.CFPreferencesCopyValue(*made, USER, THIS_HOST)) != "unset":
         return "unknown"

      return describe(library.CFPreferencesCopyValue(*made, USER, ANY_HOST))


def effective(setting):
   """Return the value the app sees, from any source or the macOS default, or None when it is not on or off."""
   with names(setting) as made:
      found = describe(library.CFPreferencesCopyAppValue(*made)) if made else "unknown"

   return {"unset": SETTINGS[setting].default, "unknown": None}.get(found, found)


def write(setting, value):
   """Store on or off, or remove the key for unset. Returns whether macOS accepted it."""
   stored = STORED[value]
   with names(setting) as made:
      if not made:
         return False

      library.CFPreferencesSetValue(made[0], stored, made[1], USER, ANY_HOST)

      return bool(library.CFPreferencesSynchronize(made[1], USER, ANY_HOST))
