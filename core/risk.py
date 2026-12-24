"""Decides whether an action only reads, can be put right, or cannot be taken back."""
import re

READ, REVERSIBLE, IRREVERSIBLE = "read", "reversible", "irreversible"
ORDER = (READ, REVERSIBLE, IRREVERSIBLE)

FINAL_WORDS = """
send|reply all|forward|post|publish|share|submit|tweet|upload|invite|rsvp|call|join|broadcast|
buy|pay|purchase|order|subscribe|donate|checkout|check out|transfer|rent|get|redeem|confirm|place|
delete|erase|remove|empty|discard|don't save|don\u2019t save|replace|overwrite|format|reset|clear|revert|uninstall|destroy|wipe|
allow|approve|authorize|authorise|grant|accept|agree|unlock|trust|install|update|upgrade|turn off|turn on|disable|enable|
archive|block(?! quote)|unsubscribe|decline|junk|spam|
sign in|sign out|log in|log out|shut down|restart|force quit|quit anyway|ok|yes|continue|proceed|open anyway|run|move to trash|move to bin
"""
PASTING = re.compile(r"\b(?:paste|insert)\b", re.IGNORECASE)
FINAL = re.compile(r"(?<![\w])(?:" + FINAL_WORDS.replace("\n", "") + r")(?![\w])", re.IGNORECASE)

MESSAGING = (
   "com.apple.mail", "com.apple.MobileSMS", "com.apple.FaceTime", "com.tinyspeck.slackmacgap", "com.hnc.Discord",
   "net.whatsapp.WhatsApp", "ru.keepcoder.Telegram", "org.whispersystems.signal-desktop", "com.microsoft.teams2", "com.microsoft.Outlook", "us.zoom.xos",
)
SHOPS = ("com.apple.AppStore", "com.apple.iBooksX", "com.apple.TV")
SETTINGS = ("com.apple.systempreferences", "com.apple.SystemSettings")
SHELLS = ("com.apple.Terminal", "com.googlecode.iterm2", "com.mitchellh.ghostty", "dev.warp.Warp-Stable", "net.kovidgoyal.kitty", "org.alacritty", "com.github.wez.wezterm", "co.zeit.hyper", "org.tabby", "com.apple.ScriptEditor2")
WRITING = ("com.apple.TextEdit", "com.apple.Notes", "com.apple.Stickies")
CONFIRMING_KEYS = ("return", "enter", "space")
DELETING_KEYS = ("delete", "forwarddelete")
TEXT_ONLY = ("com.apple.TextEdit", "com.apple.Stickies")
FINAL_KEYS = ("cmd+delete", "alt+cmd+delete", "cmd+shift+delete", "cmd+shift+d", "alt+cmd+esc", "alt+cmd+escape", "cmd+shift+q", "alt+cmd+shift+q")
MODIFIERS = ("alt", "cmd", "ctrl", "shift")
APP_FINAL_KEYS = {"com.apple.mail": ("cmd+ctrl+a", "cmd+shift+j")}


def highest(levels):
   return max(levels, key=ORDER.index, default=READ)


def ordered_keys(keys):
   parts = [part.strip() for part in keys.lower().replace("option", "alt").replace("command", "cmd").replace("control", "ctrl").split("+")]
   held = sorted(part for part in parts[:-1] if part in MODIFIERS)

   return "+".join(held + parts[-1:])


def of_label(bundle, label, speaks_english=True):
   """The risk of pressing something written as role:name. A name nobody can read, or none at all, counts as final."""
   text = label.partition(":")[2]
   has_words = bool(re.search(r"\w", text)) and not text.startswith("#")
   is_certain = has_words and speaks_english
   is_sensitive_app = bundle in SHOPS or bundle in SETTINGS
   runs_a_command = bundle in SHELLS and PASTING.search(text) is not None

   if not is_certain or is_sensitive_app or runs_a_command or FINAL.search(text):
      return IRREVERSIBLE

   return REVERSIBLE


def names_an_action(name):
   """A short label that opens with a final word is a button, whatever its role says."""
   return len(name.split()) <= 3 and FINAL.match(name.strip()) is not None


def of_keys(bundle, keys):
   pressed = ordered_keys(keys)
   key = pressed.split("+")[-1]
   confirms = key in CONFIRMING_KEYS and bundle not in WRITING
   deletes = key in DELETING_KEYS and bundle not in TEXT_ONLY
   is_sensitive_app = bundle in SHOPS or bundle in SETTINGS or bundle in SHELLS

   is_final_key = pressed in FINAL_KEYS or pressed in APP_FINAL_KEYS.get(bundle, ())

   return IRREVERSIBLE if confirms or deletes or is_sensitive_app or is_final_key else REVERSIBLE


def of_typing(bundle, text):
   """A new line sends in a messaging app and runs a command in a terminal."""
   is_acted_on = bundle in SHELLS or bundle in SETTINGS or (bundle not in WRITING and re.search(r"[\r\n]", text) is not None)

   return IRREVERSIBLE if is_acted_on else REVERSIBLE


def speaks_english():
   """The word list is English, so any other first language makes every press ask."""
   import observe

   try:
      languages = observe.run("/usr/bin/defaults", "read", "-g", "AppleLanguages")
   except observe.Unread:
      return False

   first = re.search(r"[A-Za-z][\w-]*", languages)

   return bool(first) and first.group(0).lower().startswith("en")
