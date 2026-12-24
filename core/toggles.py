"""Checkboxes, switches and disclosure triangles, which a second press puts back."""
import apps
import native
import screen

ROLES = ("checkbox", "switch", "triangle")
live = {}


def plan(app, node):
   within = [above.selector() for above in list(node.ancestors())[::-1] if above.role in ("window", "sheet") or above.has_label]
   before = int(node.value)
   what = {"app": app.name, "bundle": app.bundle, "control": node.selector(), "within": within, "before": before, "after": 0 if before else 1}
   live[key(what)] = node.element

   return what


def key(what):
   return (what["bundle"], what["control"], tuple(what["within"]))


def element_of(what):
   if key(what) in live:
      return live[key(what)]

   app = apps.drivable(apps.find(what["bundle"] or what["app"]))

   return screen.find_one(app, what["control"], what["within"]).element


def side(kind, what):
   try:
      value = native.attribute(element_of(what), "AXValue")
   except native.Failure:
      return "unavailable"

   return "after" if value == what["after"] else "before" if value == what["before"] else "other"


def write(kind, what, target):
   if side(kind, what) != target:
      native.perform(element_of(what), "AXPress")
