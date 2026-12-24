property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "tabs" then return allTabs()
   if verb is "page" then return frontPage()
   if verb is "tab-make" then return openTab(item 2 of argv)
   if verb is "tab-exists" then return hasTab(item 2 of argv)
   if verb is "tab-delete" then return closeTab(item 2 of argv)
   error "unknown verb" number 9000
end run

on allTabs()
   set found to ""
   tell application "Safari"
      repeat with one in (get every window)
         try
            repeat with each in (get every tab of one)
               set found to found & (id of one) & US & (name of each) & US & (URL of each) & RS
            end repeat
         end try
      end repeat
   end tell
   return found
end allTabs

on frontPage()
   tell application "Safari"
      if (count of windows) is 0 then error "no window" number 9001
      set shown to current tab of front window
      return (name of shown) & US & (URL of shown) & US & (text of shown) & RS
   end tell
end frontPage

on openTab(address)
   tell application "Safari"
      if (count of windows) is 0 then
         make new document with properties {URL:address}
         return ((id of front window) as text) & ":1" & RS
      end if
      set made to make new tab at end of tabs of front window with properties {URL:address}
      return ((id of front window) as text) & ":" & (index of made) & RS
   end tell
end openTab

on tabOf(key)
   set cut to offset of ":" in key
   set windowNumber to (text 1 thru (cut - 1) of key) as integer
   set tabNumber to (text (cut + 1) thru -1 of key) as integer
   tell application "Safari"
      return tab tabNumber of window id windowNumber
   end tell
end tabOf

on hasTab(key)
   try
      set one to tabOf(key)
      tell application "Safari" to return "yes" & US & (URL of one) & RS
   on error number code
      if code is -1728 or code is -1719 then return "no" & RS
      error "unreadable" number code
   end try
end hasTab

on closeTab(key)
   set one to tabOf(key)
   tell application "Safari" to close one
   return "ok" & RS
end closeTab
