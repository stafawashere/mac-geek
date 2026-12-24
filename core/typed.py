"""Put text into a field and take exactly that text out again."""
import hashlib

import apps
import native
import screen
from store import Refusal

REMOVED_LIMIT = 2000
MODES = ("end", "cursor", "replace")
live = {}


def fingerprint(text):
   return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def units(text):
   """Apple counts text in UTF-16 units, so an emoji is two."""
   return text.encode("utf-16-le", "surrogatepass")


def spliced(text, offset, length, insert):
   raw = units(text)

   return (raw[: offset * 2] + units(insert) + raw[(offset + length) * 2 :]).decode("utf-16-le", "replace")


def current_text(element):
   try:
      text = screen.field_text(element)
   except native.Failure:
      text = None

   if text is None:
      raise Refusal("unavailable", "The text in this field could not be read, so typing could not be checked.")

   return text


def plan(app, node, text, mode):
   """Work out what goes where, and keep what it replaces."""
   if node.is_secure:
      raise Refusal("off_limits", "This is a password field. Only the person at the Mac types there.")

   if node.role not in screen.TEXT_FIELDS:
      raise Refusal("refused", node.selector() + " is not a text field.")

   if not node.is_enabled:
      raise Refusal("disabled", node.selector() + " is greyed out.")

   before = current_text(node.element)
   length = len(units(before)) // 2
   offset, replaced = {"end": (length, 0), "replace": (0, length)}.get(mode, (None, None))
   if offset is None:
      selected = native.attribute(node.element, "AXSelectedTextRange")
      if not isinstance(selected, tuple):
         raise Refusal("unavailable", "The cursor position could not be read. Use mode=end.")

      offset, replaced = selected

   removed = units(before)[offset * 2 : (offset + replaced) * 2].decode("utf-16-le", "replace")
   if len(removed) > REMOVED_LIMIT:
      raise Refusal("too_long", "This would replace more than 2,000 characters, and that is more than undo can keep.")

   within = [above.selector() for above in list(node.ancestors())[::-1] if above.role in ("window", "sheet") or above.has_label]
   what = {
      "app": app.name,
      "bundle": app.bundle,
      "control": node.selector(),
      "within": within,
      "offset": offset,
      "inserted": text,
      "removed": removed,
      "before": fingerprint(before),
      "after": fingerprint(spliced(before, offset, replaced, text)),
   }
   live[key(what)] = node.element

   return what


def key(what):
   return (what["bundle"], what["control"], tuple(what["within"]), what["after"])


def element_of(what):
   if key(what) in live:
      return live[key(what)]

   app = apps.drivable(apps.find(what["bundle"] or what["app"]))
   node = screen.find_one(app, what["control"], what["within"])
   if node.is_secure:
      raise Refusal("off_limits", "This is a password field now. Nothing was typed.")

   return node.element


def side(kind, what):
   found = fingerprint(current_text(element_of(what)))

   return "after" if found == what["after"] else "before" if found == what["before"] else "other"


def write(kind, what, target):
   element = element_of(what)
   old, new = (what["removed"], what["inserted"]) if target == "after" else (what["inserted"], what["removed"])
   length = len(units(old)) // 2
   whole = spliced(current_text(element), what["offset"], length, new)

   can_select = native.is_settable(element, "AXSelectedTextRange") and native.is_settable(element, "AXSelectedText")
   if can_select:
      native.set_attribute(element, "AXSelectedTextRange", native.make_structure(native.RANGE, what["offset"], length))
      native.set_attribute(element, "AXSelectedText", new)
      if current_text(element) == whole:
         return

   if native.is_settable(element, "AXValue") and side(kind, what) != target:
      native.set_attribute(element, "AXValue", whole)
      return

   if not can_select:
      raise Refusal("unavailable", "This field does not accept text through accessibility.")
