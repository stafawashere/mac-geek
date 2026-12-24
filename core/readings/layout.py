"""The six Dock and Finder settings that mac-geek can change."""
import preferences


def reader(setting):
   def stored():
      value = preferences.read(setting)

      return {setting: None if value == "unknown" else value}

   return stored


READERS = tuple(((setting,), reader(setting)) for setting in preferences.SETTINGS)
