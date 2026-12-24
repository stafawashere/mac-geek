property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "volume-get" then return ((output volume of (get volume settings)) as text) & RS
   if verb is "volume-set" then return setVolume(item 2 of argv)
   if verb is "mute-get" then return muted()
   if verb is "mute-set" then return setMuted(item 2 of argv)
   if verb is "dark-get" then return dark()
   if verb is "dark-set" then return setDark(item 2 of argv)
   error "unknown verb" number 9000
end run

on setVolume(level)
   set volume output volume (level as integer)
   return "ok" & RS
end setVolume

on muted()
   if (output muted of (get volume settings)) then return "on" & RS
   return "off" & RS
end muted

on setMuted(wanted)
   set volume output muted (wanted is "on")
   return "ok" & RS
end setMuted

on dark()
   tell application "System Events"
      if dark mode of appearance preferences then return "on" & RS
   end tell
   return "off" & RS
end dark

on setDark(wanted)
   tell application "System Events" to set dark mode of appearance preferences to (wanted is "on")
   return "ok" & RS
end setDark
