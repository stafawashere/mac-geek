"""The few Apple calls the drive core needs: Core Foundation values, accessibility elements and Objective-C messages."""
import ctypes

from store import Refusal

REFERENCE = ctypes.c_void_p
UTF8 = 0x08000100
SIGNED_64 = 4
DOUBLE = 13
MESSAGE_SECONDS = 1.5

OK = 0
GONE = -25202
CANNOT_COMPLETE = -25204
DISABLED = -25211

core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")


class Range(ctypes.Structure):
   _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


class Pair(ctypes.Structure):
   _fields_ = [("first", ctypes.c_double), ("second", ctypes.c_double)]


POINT, SIZE, RANGE = 1, 2, 4
STRUCTURES = {POINT: Pair, SIZE: Pair, RANGE: Range}

SIGNATURES = {
   core: {
      "CFRelease": (None, [REFERENCE]),
      "CFRetain": (REFERENCE, [REFERENCE]),
      "CFEqual": (ctypes.c_ubyte, [REFERENCE, REFERENCE]),
      "CFHash": (ctypes.c_ulong, [REFERENCE]),
      "CFGetTypeID": (ctypes.c_ulong, [REFERENCE]),
      "CFStringGetTypeID": (ctypes.c_ulong, []),
      "CFBooleanGetTypeID": (ctypes.c_ulong, []),
      "CFNumberGetTypeID": (ctypes.c_ulong, []),
      "CFArrayGetTypeID": (ctypes.c_ulong, []),
      "CFBooleanGetValue": (ctypes.c_ubyte, [REFERENCE]),
      "CFNumberIsFloatType": (ctypes.c_ubyte, [REFERENCE]),
      "CFNumberGetValue": (ctypes.c_ubyte, [REFERENCE, ctypes.c_long, REFERENCE]),
      "CFStringCreateWithBytes": (REFERENCE, [REFERENCE, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32, ctypes.c_ubyte]),
      "CFStringGetLength": (ctypes.c_long, [REFERENCE]),
      "CFStringGetCharacters": (None, [REFERENCE, Range, REFERENCE]),
      "CFArrayGetCount": (ctypes.c_long, [REFERENCE]),
      "CFArrayGetValueAtIndex": (REFERENCE, [REFERENCE, ctypes.c_long]),
      "CFArrayCreate": (REFERENCE, [REFERENCE, REFERENCE, ctypes.c_long, REFERENCE]),
      "CFRunLoopRunInMode": (ctypes.c_int32, [REFERENCE, ctypes.c_double, ctypes.c_ubyte]),
   },
   services: {
      "AXIsProcessTrusted": (ctypes.c_ubyte, []),
      "AXUIElementGetTypeID": (ctypes.c_ulong, []),
      "AXUIElementCreateApplication": (REFERENCE, [ctypes.c_int]),
      "AXUIElementCreateSystemWide": (REFERENCE, []),
      "AXUIElementSetMessagingTimeout": (ctypes.c_int, [REFERENCE, ctypes.c_float]),
      "AXUIElementCopyAttributeValue": (ctypes.c_int, [REFERENCE, REFERENCE, REFERENCE]),
      "AXUIElementCopyMultipleAttributeValues": (ctypes.c_int, [REFERENCE, REFERENCE, ctypes.c_uint32, REFERENCE]),
      "AXUIElementCopyParameterizedAttributeValue": (ctypes.c_int, [REFERENCE, REFERENCE, REFERENCE, REFERENCE]),
      "AXUIElementIsAttributeSettable": (ctypes.c_int, [REFERENCE, REFERENCE, REFERENCE]),
      "AXUIElementSetAttributeValue": (ctypes.c_int, [REFERENCE, REFERENCE, REFERENCE]),
      "AXUIElementCopyActionNames": (ctypes.c_int, [REFERENCE, REFERENCE]),
      "AXUIElementPerformAction": (ctypes.c_int, [REFERENCE, REFERENCE]),
      "AXUIElementCopyElementAtPosition": (ctypes.c_int, [REFERENCE, ctypes.c_float, ctypes.c_float, REFERENCE]),
      "AXUIElementGetPid": (ctypes.c_int, [REFERENCE, REFERENCE]),
      "AXValueGetTypeID": (ctypes.c_ulong, []),
      "AXValueGetType": (ctypes.c_uint32, [REFERENCE]),
      "AXValueGetValue": (ctypes.c_ubyte, [REFERENCE, ctypes.c_uint32, REFERENCE]),
      "AXValueCreate": (REFERENCE, [ctypes.c_uint32, REFERENCE]),
   },
}

for library, functions in SIGNATURES.items():
   for function, (result, arguments) in functions.items():
      getattr(library, function).restype = result
      getattr(library, function).argtypes = arguments

TYPES = {
   core.CFStringGetTypeID(): "text",
   core.CFBooleanGetTypeID(): "boolean",
   core.CFNumberGetTypeID(): "number",
   core.CFArrayGetTypeID(): "array",
   services.AXUIElementGetTypeID(): "element",
   services.AXValueGetTypeID(): "structure",
}


class Failure(Refusal):
   """An accessibility call that did not answer. The code says whether the control is gone or the app too slow."""

   def __init__(self, code):
      is_slow = code == CANNOT_COMPLETE
      reason = "The app did not answer in time." if is_slow else "The control went away while it was being read."
      super().__init__("timed_out" if is_slow else "gone", reason)
      self.code = code


class Held:
   """Owns one Core Foundation reference. Two holders of the same control are equal."""

   def __init__(self, reference, is_owned=True):
      self.reference = reference if is_owned else core.CFRetain(reference)

   def __del__(self, release=core.CFRelease):
      release(self.reference)

   def __eq__(self, other):
      return isinstance(other, Held) and bool(core.CFEqual(self.reference, other.reference))

   def __hash__(self):
      return core.CFHash(self.reference)


def make_text(value):
   encoded = value.encode("utf-8", "replace")
   made = core.CFStringCreateWithBytes(None, encoded, len(encoded), UTF8, 0)
   if not made:
      raise Failure(0)

   return Held(made)


NAMES = {}


def name(value):
   if value not in NAMES:
      NAMES[value] = make_text(value)

   return NAMES[value].reference


def make_structure(kind, first, second):
   value = STRUCTURES[kind](first, second)

   return Held(services.AXValueCreate(kind, ctypes.byref(value)))


def constant(library, symbol):
   return REFERENCE.in_dll(library, symbol).value


def python_text(reference):
   length = core.CFStringGetLength(reference)
   buffer = (ctypes.c_uint16 * length)()
   core.CFStringGetCharacters(reference, Range(0, length), buffer)

   return bytes(buffer).decode("utf-16-le", "replace")


def python_number(reference):
   is_float = core.CFNumberIsFloatType(reference)
   value = ctypes.c_double() if is_float else ctypes.c_int64()
   core.CFNumberGetValue(reference, DOUBLE if is_float else SIGNED_64, ctypes.byref(value))

   return value.value


def python_structure(reference):
   kind = services.AXValueGetType(reference)
   if kind not in STRUCTURES:
      return None

   value = STRUCTURES[kind]()
   services.AXValueGetValue(reference, kind, ctypes.byref(value))

   return tuple(getattr(value, field) for field, _ in value._fields_)


def python_value(reference):
   """Copy one value out. Elements stay as holders, and an error placeholder becomes None."""
   if not reference:
      return None

   kind = TYPES.get(core.CFGetTypeID(reference))
   if kind == "text":
      return python_text(reference)

   if kind == "boolean":
      return bool(core.CFBooleanGetValue(reference))

   if kind == "number":
      return python_number(reference)

   if kind == "array":
      return [python_value(core.CFArrayGetValueAtIndex(reference, index)) for index in range(core.CFArrayGetCount(reference))]

   if kind == "structure":
      return python_structure(reference)

   return Held(reference, is_owned=False) if kind == "element" else None


def taken(value):
   """Copy out a value a Copy call returned, then release it."""
   held = Held(value.value)

   return python_value(held.reference)


def is_trusted():
   return bool(services.AXIsProcessTrusted())


def control_permission():
   """macOS 27.0 to 27.2 had one permission for control and data. Every other version calls it Accessibility."""
   import platform

   version = tuple(int(part) for part in platform.mac_ver()[0].split(".")[:2])

   return "Device Control and Data Access" if (27,) <= version < (27, 3) else "Accessibility"


def application(process):
   made = Held(services.AXUIElementCreateApplication(process))
   services.AXUIElementSetMessagingTimeout(made.reference, MESSAGE_SECONDS)

   return made


def check(code):
   if code == DISABLED:
      raise Refusal("denied", "macOS did not allow this. Allow the app that runs Claude Code under System Settings, Privacy & Security, " + control_permission() + ".")

   if code != OK:
      raise Failure(code)


def attribute(element, wanted):
   """Return one attribute, or None when the control has none. A control that is gone or silent raises Failure."""
   value = REFERENCE()
   code = services.AXUIElementCopyAttributeValue(element.reference, name(wanted), ctypes.byref(value))
   is_silent = code in (GONE, CANNOT_COMPLETE, DISABLED)
   if is_silent:
      check(code)

   if code != OK or not value.value:
      return None

   return taken(value)


ARRAYS = {}


def attributes(element, wanted):
   """Return several attributes in one round trip, in the order asked for."""
   if wanted not in ARRAYS:
      references = (REFERENCE * len(wanted))(*(name(one) for one in wanted))
      callbacks = ctypes.addressof(ctypes.c_byte.in_dll(core, "kCFTypeArrayCallBacks"))
      ARRAYS[wanted] = Held(core.CFArrayCreate(None, references, len(wanted), callbacks))

   value = REFERENCE()
   check(services.AXUIElementCopyMultipleAttributeValues(element.reference, ARRAYS[wanted].reference, 0, ctypes.byref(value)))

   return taken(value)


def text_part(element, start, length):
   """Read part of a long text without copying all of it."""
   value = REFERENCE()
   wanted = make_structure(RANGE, start, length)
   code = services.AXUIElementCopyParameterizedAttributeValue(
      element.reference, name("AXStringForRange"), wanted.reference, ctypes.byref(value)
   )

   return taken(value) if code == OK and value.value else None


def is_settable(element, wanted):
   answer = ctypes.c_ubyte()
   code = services.AXUIElementIsAttributeSettable(element.reference, name(wanted), ctypes.byref(answer))

   return code == OK and bool(answer.value)


def set_attribute(element, wanted, value):
   if isinstance(value, bool):
      reference = constant(core, "kCFBooleanTrue" if value else "kCFBooleanFalse")
   elif isinstance(value, str):
      value = make_text(value)
      reference = value.reference
   else:
      reference = value.reference

   code = services.AXUIElementSetAttributeValue(element.reference, name(wanted), reference)
   if code == DISABLED:
      check(code)

   return code


def action_names(element):
   value = REFERENCE()
   code = services.AXUIElementCopyActionNames(element.reference, ctypes.byref(value))

   return taken(value) if code == OK and value.value else []


def perform(element, action):
   code = services.AXUIElementPerformAction(element.reference, name(action))
   if code == DISABLED:
      check(code)

   return code


def process_of(element):
   process = ctypes.c_int()
   check(services.AXUIElementGetPid(element.reference, ctypes.byref(process)))

   return process.value


def element_at(x, y):
   everything = Held(services.AXUIElementCreateSystemWide())
   value = REFERENCE()
   code = services.AXUIElementCopyElementAtPosition(everything.reference, x, y, ctypes.byref(value))

   return Held(value.value) if code == OK and value.value else None


def let_system_catch_up():
   """Apple's list of running apps is refreshed only while a run loop turns."""
   core.CFRunLoopRunInMode(constant(core, "kCFRunLoopDefaultMode"), 0.01, 0)


runtime = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
runtime.objc_getClass.restype = REFERENCE
runtime.objc_getClass.argtypes = [ctypes.c_char_p]
runtime.sel_registerName.restype = REFERENCE
runtime.sel_registerName.argtypes = [ctypes.c_char_p]
runtime.objc_autoreleasePoolPush.restype = REFERENCE
runtime.objc_autoreleasePoolPop.argtypes = [REFERENCE]
MESSAGE = ctypes.cast(runtime.objc_msgSend, REFERENCE).value


def owner(class_name):
   return runtime.objc_getClass(class_name.encode())


def send(target, selector, *arguments, result=REFERENCE, kinds=()):
   kinds = kinds or [REFERENCE] * len(arguments)
   prototype = ctypes.CFUNCTYPE(result, REFERENCE, REFERENCE, *kinds)

   return prototype(MESSAGE)(target, runtime.sel_registerName(selector.encode()), *arguments)
