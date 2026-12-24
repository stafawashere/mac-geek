"""Each screen's pixel size, the size it looks like and its refresh rate."""
import ctypes

from observe import Unread

CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
MOST = 8


def graphics():
   library = ctypes.CDLL(CORE_GRAPHICS)
   display = ctypes.c_uint32
   mode = ctypes.c_void_p
   signatures = {
      "CGGetOnlineDisplayList": (ctypes.c_int32, [ctypes.c_uint32, ctypes.POINTER(display), ctypes.POINTER(ctypes.c_uint32)]),
      "CGDisplayCopyDisplayMode": (mode, [display]),
      "CGDisplayModeRelease": (None, [mode]),
      "CGDisplayModeGetPixelWidth": (ctypes.c_size_t, [mode]),
      "CGDisplayModeGetPixelHeight": (ctypes.c_size_t, [mode]),
      "CGDisplayModeGetWidth": (ctypes.c_size_t, [mode]),
      "CGDisplayModeGetHeight": (ctypes.c_size_t, [mode]),
      "CGDisplayModeGetRefreshRate": (ctypes.c_double, [mode]),
      "CGDisplayIsBuiltin": (ctypes.c_int32, [display]),
      "CGDisplayIsMain": (ctypes.c_int32, [display]),
   }
   for name, (result, arguments) in signatures.items():
      function = getattr(library, name)
      function.restype = result
      function.argtypes = arguments

   return library


def connected(library):
   identifiers = (ctypes.c_uint32 * MOST)()
   count = ctypes.c_uint32()
   error = library.CGGetOnlineDisplayList(MOST, identifiers, ctypes.byref(count))
   found = identifiers[:count.value]

   if error or not found:
      raise Unread("unavailable")

   return found


def describe(library, display):
   mode = library.CGDisplayCopyDisplayMode(display)
   if not mode:
      raise Unread("unavailable")

   try:
      pixels = (library.CGDisplayModeGetPixelWidth(mode), library.CGDisplayModeGetPixelHeight(mode))
      points = (library.CGDisplayModeGetWidth(mode), library.CGDisplayModeGetHeight(mode))
      refresh = library.CGDisplayModeGetRefreshRate(mode)
   finally:
      library.CGDisplayModeRelease(mode)

   return {
      "pixels": "%d x %d" % pixels,
      "looks_like": "%d x %d" % points,
      "refresh_hz": round(refresh) or "unknown",
      "built_in": bool(library.CGDisplayIsBuiltin(display)),
      "main": bool(library.CGDisplayIsMain(display)),
   }


def count():
   return {"display_count": len(connected(graphics()))}


def screens():
   library = graphics()

   return {"displays": [describe(library, display) for display in connected(library)]}


READERS = (
   (("display_count",), count),
   (("displays",), screens),
)
