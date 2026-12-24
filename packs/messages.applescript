property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "chats" then return allChats()
   if verb is "send" then return sendOne(item 2 of argv, item 3 of argv)
   error "unknown verb" number 9000
end run

on allChats()
   set found to ""
   tell application "Messages"
      repeat with one in (get every chat)
         set people to ""
         repeat with each in (get every participant of one)
            set people to people & (full name of each) & ", "
         end repeat
         set found to found & (id of one) & US & people & RS
      end repeat
   end tell
   return found
end allChats

on sendOne(chatKey, bodyText)
   tell application "Messages"
      if not (exists chat id chatKey) then error "none" number 9001
      send bodyText to chat id chatKey
   end tell
   return "sent" & RS
end sendOne
