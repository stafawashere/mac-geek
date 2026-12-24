"""The sound devices in use, and the output volume where the device lets it be read."""
import ctypes
import re
import time

from observe import Unread, label
from store import Refusal

FRAMEWORKS = "/System/Library/Frameworks/"
SYSTEM = 1
UTF8 = 0x08000100
SETTLE_SECONDS = 1.5
DIRECTIONS = {"output": ("dOut", "outp"), "input": ("dIn ", "inpt")}
VOLUME_CONTROLS = (("vmvc", 0), ("volm", 0), ("volm", 1))
TRANSPORTS = {
   "bltn": "built-in",
   "usb ": "usb",
   "blue": "bluetooth",
   "blea": "bluetooth",
   "hdmi": "hdmi",
   "dprt": "displayport",
   "thun": "thunderbolt",
   "airp": "airplay",
   "virt": "virtual",
   "grup": "aggregate",
   "ccwd": "iphone",
   "ccwl": "iphone",
}


WORN = ("bluetooth", "usb")


def code(text):
   return int.from_bytes(text.encode(), "big")


class Address(ctypes.Structure):
   _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def address(selector, scope="glob", element=0):
   return ctypes.byref(Address(code(selector), code(scope), element))


class Sound:
   def __init__(self):
      self.audio = ctypes.CDLL(FRAMEWORKS + "CoreAudio.framework/CoreAudio")
      self.core = ctypes.CDLL(FRAMEWORKS + "CoreFoundation.framework/CoreFoundation")
      target = ctypes.c_uint32
      pointer = ctypes.POINTER(Address)
      size = ctypes.POINTER(ctypes.c_uint32)

      self.audio.AudioObjectHasProperty.restype = ctypes.c_bool
      self.audio.AudioObjectHasProperty.argtypes = [target, pointer]
      self.audio.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
      self.audio.AudioObjectGetPropertyDataSize.argtypes = [target, pointer, ctypes.c_uint32, ctypes.c_void_p, size]
      self.audio.AudioObjectGetPropertyData.restype = ctypes.c_int32
      self.audio.AudioObjectGetPropertyData.argtypes = [target, pointer, ctypes.c_uint32, ctypes.c_void_p, size, ctypes.c_void_p]
      self.audio.AudioObjectSetPropertyData.restype = ctypes.c_int32
      self.audio.AudioObjectSetPropertyData.argtypes = [target, pointer, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
      self.core.CFStringGetCString.restype = ctypes.c_bool
      self.core.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
      self.core.CFRelease.restype = None
      self.core.CFRelease.argtypes = [ctypes.c_void_p]

   def size_of(self, device, selector, scope="glob"):
      size = ctypes.c_uint32()
      if self.audio.AudioObjectGetPropertyDataSize(device, address(selector, scope), 0, None, ctypes.byref(size)):
         raise Unread("unavailable")

      return size.value

   def device_count(self):
      return self.size_of(SYSTEM, "dev#") // ctypes.sizeof(ctypes.c_uint32)

   def ids(self):
      found = (ctypes.c_uint32 * self.device_count())()
      size = ctypes.c_uint32(ctypes.sizeof(found))
      if self.audio.AudioObjectGetPropertyData(SYSTEM, address("dev#"), 0, None, ctypes.byref(size), ctypes.byref(found)):
         raise Unread("unavailable")

      return list(found[: size.value // ctypes.sizeof(ctypes.c_uint32)])

   def offers(self, device, scope):
      """Whether macOS would let the person pick this device for that direction."""
      if not self.size_of(device, "stm#", scope):
         return False

      return not self.has(device, "dflt", scope) or bool(self.read(device, "dflt", scope=scope))

   def select(self, selector, device):
      value = ctypes.c_uint32(device)
      if self.audio.AudioObjectSetPropertyData(SYSTEM, address(selector), 0, None, ctypes.sizeof(value), ctypes.byref(value)):
         raise Refusal("failed", "macOS did not take that device.")

   def has(self, device, selector, scope="glob", element=0):
      return self.audio.AudioObjectHasProperty(device, address(selector, scope, element))

   def read(self, device, selector, kind=ctypes.c_uint32, scope="glob", element=0):
      value = kind()
      size = ctypes.c_uint32(ctypes.sizeof(value))
      if self.audio.AudioObjectGetPropertyData(device, address(selector, scope, element), 0, None, ctypes.byref(size), ctypes.byref(value)):
         raise Unread("unavailable")

      return value.value

   def name(self, device):
      return self.text(device, "lnam")

   def uid(self, device):
      return self.text(device, "uid ")

   def text(self, device, selector):
      reference = self.read(device, selector, ctypes.c_void_p)
      if not reference:
         raise Unread("unavailable")

      buffer = ctypes.create_string_buffer(512)
      try:
         was_copied = self.core.CFStringGetCString(reference, buffer, len(buffer), UTF8)
      finally:
         self.core.CFRelease(reference)

      if not was_copied:
         raise Unread("unavailable")

      return buffer.value.decode("utf-8", "replace")


def short_name(text):
   """Drop an owner such as "Sam's" from the front of a device name."""
   return label(re.sub(r"^.*?(?:\w['\u2019]s|s['\u2019]) ", "", text), 32)


def transport_of(sound, device):
   kind = sound.read(device, "tran").to_bytes(4, "big").decode("ascii", "replace")

   return TRANSPORTS.get(kind, "other")


def in_use(sound, selector, prefix):
   device = sound.read(SYSTEM, selector)
   if not device:
      return {prefix + "_device": "none", prefix + "_transport": "none"}

   return {prefix + "_device": short_name(sound.name(device)) or None, prefix + "_transport": transport_of(sound, device)}


# Choosing a device


def choices(sound, direction):
   selector, scope = DIRECTIONS[direction]
   current = sound.read(SYSTEM, selector)
   found = []
   for device in sound.ids():
      try:
         if sound.offers(device, scope):
            full = sound.name(device)
            found.append({"id": device, "full": full, "name": short_name(full), "transport": transport_of(sound, device), "in_use": device == current})
      except Unread:
         continue

   return found


def listing():
   try:
      sound = Sound()
      found = {direction: [{key: row[key] for key in ("name", "transport", "in_use")} for row in choices(sound, direction)] for direction in DIRECTIONS}
   except Unread:
      raise Refusal("unavailable", "The sound devices could not be read.") from None

   return {"status": "ok", **found}


def picked(direction, wanted):
   """The one device a person means, by its whole name or a part that only one has."""
   try:
      sound = Sound()
      found = choices(sound, direction)
      asked = wanted.casefold()
      matches = [row for row in found if asked in (row["name"].casefold(), row["full"].casefold())]
      matches = matches or [row for row in found if asked in row["full"].casefold() or asked in row["name"].casefold()]
      listed = ", ".join(row["name"] for row in found) or "none"
      if not matches:
         raise Refusal("not_found", "There is no such sound " + direction + " device. There are: " + listed + ".")

      if len(matches) > 1:
         raise Refusal("ambiguous", "More than one device fits that name. There are: " + listed + ".")

      row = matches[0]
      current = sound.read(SYSTEM, DIRECTIONS[direction][0])

      return {**row, "uid": sound.uid(row["id"]), "before": sound.uid(current) if current else None}
   except Unread:
      raise Refusal("unavailable", "The sound devices could not be read.") from None


def waiting():
   """The one pair of headphones or speakers that is connected while the sound goes to the Mac itself."""
   rows = listing()["output"]
   current = next((row for row in rows if row["in_use"]), None)
   uses_usb = bool(current) and current["transport"] == "usb"
   wanted = ("bluetooth",) if uses_usb else WORN
   others = [row for row in rows if row["transport"] in wanted and not row["in_use"]]
   where = current["name"] if current else "no device"
   is_worn = bool(current) and current["transport"] in WORN
   is_settled = is_worn and not (uses_usb and others)
   if is_settled:
      raise Refusal("nothing_to_do", "Sound already goes to " + where + ".")

   if not others:
      raise Refusal("not_found", "Sound goes to " + where + ". macOS lists no headphones as connected, so they have to be connected first.")

   if len(others) > 1:
      raise Refusal("ambiguous", "Sound goes to " + where + ". These are connected too: " + ", ".join(row["name"] for row in others) + ". Use switch-sound with one of them.")

   return where, others[0]["name"]


# The journal's side of sound


def by_uid(sound):
   found = {}
   for device in sound.ids():
      try:
         found[sound.uid(device)] = device
      except Unread:
         continue

   return found


def side(kind, what):
   try:
      sound = Sound()
      current = sound.read(SYSTEM, DIRECTIONS[what["direction"]][0])
      present = by_uid(sound)
      uid = sound.uid(current) if current else None
   except Unread:
      return "unknown"

   if uid == what["before"]:
      return "before"

   is_earlier_gone = what["before"] not in present
   if is_earlier_gone or uid != what["after"]:
      return "other"

   return "after"


def write(kind, what, target):
   selector = DIRECTIONS[what["direction"]][0]
   sound = Sound()
   device = by_uid(sound).get(what[target])
   if device is None:
      raise Refusal("conflict", "That sound device is not connected any more.")

   sound.select(selector, device)
   give_up = time.monotonic() + SETTLE_SECONDS
   while sound.read(SYSTEM, selector) != device and time.monotonic() < give_up:
      time.sleep(0.1)


def output():
   return in_use(Sound(), "dOut", "output")


def microphone():
   return in_use(Sound(), "dIn ", "input")


def loudness():
   sound = Sound()
   device = sound.read(SYSTEM, "dOut")
   facts = {"output_volume_percent": "none", "output_muted": "none"}
   if not device:
      return facts

   for selector, element in VOLUME_CONTROLS:
      if sound.has(device, selector, "outp", element):
         level = sound.read(device, selector, ctypes.c_float, "outp", element)
         facts["output_volume_percent"] = round(level * 100)
         break

   if sound.has(device, "mute", "outp"):
      facts["output_muted"] = bool(sound.read(device, "mute", ctypes.c_uint32, "outp"))

   return facts


def devices():
   return {"device_count": Sound().device_count() or None}


READERS = (
   (("output_device", "output_transport"), output),
   (("input_device", "input_transport"), microphone),
   (("output_volume_percent", "output_muted"), loudness),
   (("device_count",), devices),
)
