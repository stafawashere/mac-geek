property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "tabs" then return allTabs()
   error "unknown verb" number 9000
end run

on allTabs()
   set found to ""
   tell application "Terminal"
      repeat with one in (get every window)
         try
            repeat with each in (get every tab of one)
               set running to ""
               repeat with name_ in (get processes of each)
                  set running to running & name_ & " "
               end repeat
               set found to found & (name of one) & US & (busy of each) & US & running & RS
            end repeat
         end try
      end repeat
   end tell
   return found
end allTabs
