property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "selection" then return chosen()
   if verb is "windows" then return folders()
   if verb is "reveal" then return showFile(item 2 of argv)
   if verb is "disks" then return disksThere()
   error "unknown verb" number 9000
end run

on chosen()
   set found to ""
   tell application "Finder"
      set listed to selection as alias list
   end tell
   repeat with one in listed
      set found to found & (POSIX path of one) & RS
   end repeat
   return found
end chosen

on folders()
   set found to ""
   tell application "Finder"
      repeat with one in (get every Finder window)
         try
            set shownPath to POSIX path of ((target of one) as alias)
         on error
            set shownPath to ""
         end try
         set found to found & (name of one) & US & shownPath & RS
      end repeat
   end tell
   return found
end folders

on showFile(wanted)
   set wantedFile to (POSIX file wanted) as alias
   tell application "Finder"
      reveal wantedFile
      set listed to selection as alias list
   end tell
   set found to ""
   repeat with one in listed
      set found to found & (POSIX path of one) & RS
   end repeat
   return found
end showFile

on disksThere()
   set found to ""
   tell application "Finder"
      repeat with one in (get every disk)
         set found to found & (name of one) & US & (ejectable of one) & RS
      end repeat
   end tell
   return found
end disksThere
