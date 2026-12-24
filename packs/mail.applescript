property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "unread" then return unreadOnes()
   if verb is "find" then return findOnes(item 2 of argv)
   if verb is "draft-make" then return makeDraft(item 2 of argv, item 3 of argv, item 4 of argv)
   if verb is "draft-exists" then return hasDraft(item 2 of argv)
   if verb is "draft-delete" then return removeDraft(item 2 of argv)
   error "unknown verb" number 9000
end run

on rowsOf(listed)
   set found to ""
   set shownCount to 0
   tell application "Mail"
      repeat with one in listed
         if shownCount is 20 then exit repeat
         set found to found & (subject of one) & US & (sender of one) & US & ((date received of one) as «class isot» as string) & RS
         set shownCount to shownCount + 1
      end repeat
   end tell
   return ((count of listed) as text) & RS & found
end rowsOf

on unreadOnes()
   tell application "Mail" to set listed to (messages of inbox whose read status is false)
   return rowsOf(listed)
end unreadOnes

on findOnes(wanted)
   tell application "Mail" to set listed to (messages of inbox whose subject contains wanted or sender contains wanted)
   return rowsOf(listed)
end findOnes

on makeDraft(address, title, bodyText)
   tell application "Mail"
      set made to make new outgoing message with properties {subject:title, content:bodyText, visible:true}
      tell made to make new to recipient at end of to recipients with properties {address:address}
      return ((id of made) as text) & RS
   end tell
end makeDraft

on hasDraft(key)
   tell application "Mail"
      set listed to (every outgoing message whose id is (key as integer))
      if (count of listed) is 0 then return "no" & RS
      return "yes" & US & (subject of item 1 of listed) & RS
   end tell
end hasDraft

on removeDraft(key)
   tell application "Mail" to close (first outgoing message whose id is (key as integer)) saving no
   return "ok" & RS
end removeDraft
