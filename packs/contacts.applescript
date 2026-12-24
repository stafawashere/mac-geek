property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "find" then return findPeople(item 2 of argv)
   error "unknown verb" number 9000
end run

on findPeople(wanted)
   tell application "Contacts"
      set matches to (every person whose name contains wanted)
      set total to count of matches
      set found to (total as text) & RS
      if total > 25 then set matches to items 1 thru 25 of matches
      repeat with someone in matches
         set found to found & (name of someone) & US & my joined(value of phones of someone) & US & my joined(value of emails of someone) & RS
      end repeat
   end tell
   return found
end findPeople

on joined(parts)
   set AppleScript's text item delimiters to ", "
   set listed to parts as text
   set AppleScript's text item delimiters to ""
   return listed
end joined
