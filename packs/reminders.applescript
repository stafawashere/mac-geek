property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "open" then
      if (count of argv) is 1 then return openOnes("")
      return openOnes(item 2 of argv)
   end if
   if verb is "lists" then return allLists()
   if verb is "list-make" then return makeList(item 2 of argv)
   if verb is "list-exists" then return hasList(item 2 of argv)
   if verb is "list-delete" then return removeList(item 2 of argv)
   if verb is "reminder-named" then return openNamed(item 2 of argv)
   if verb is "reminder-state" then return stateOf(item 2 of argv)
   if verb is "reminder-complete" then return markOne(item 2 of argv, true)
   if verb is "reminder-reopen" then return markOne(item 2 of argv, false)
   if verb is "reminder-make" then
      if (count of argv) is 2 then return makeOne(item 2 of argv, "", {})
      set extra to items 3 thru -1 of argv
      if item 1 of extra does not start with "list=" then return makeOne(item 2 of argv, "", extra)
      set listKey to text 6 thru -1 of item 1 of extra
      if (count of extra) is 1 then return makeOne(item 2 of argv, listKey, {})
      return makeOne(item 2 of argv, listKey, items 2 thru -1 of extra)
   end if
   if verb is "reminder-exists" then return hasOne(item 2 of argv)
   if verb is "reminder-delete" then return removeOne(item 2 of argv)
   error "unknown verb" number 9000
end run

on openOnes(listKey)
   set found to ""
   tell application "Reminders"
      if listKey is "" then
         set names to name of (every reminder whose completed is false)
         set stamps to due date of (every reminder whose completed is false)
      else
         set names to name of (every reminder of list id listKey whose completed is false)
         set stamps to due date of (every reminder of list id listKey whose completed is false)
      end if
   end tell
   repeat with position from 1 to count of names
      if position > 40 then exit repeat
      set due to item position of stamps
      if due is missing value then
         set due to ""
      else
         set due to due as «class isot» as string
      end if
      set found to found & (item position of names) & US & due & RS
   end repeat
   return ((count of names) as text) & RS & found
end openOnes

on dateFrom(dateParts)
   set made to current date
   set day of made to 1
   set year of made to (item 1 of dateParts) as integer
   set month of made to (item 2 of dateParts) as integer
   set day of made to (item 3 of dateParts) as integer
   set time of made to ((item 4 of dateParts) as integer) * 3600 + ((item 5 of dateParts) as integer) * 60
   return made
end dateFrom

on makeOne(title, listKey, dateParts)
   tell application "Reminders"
      if listKey is "" then
         set destinationList to default list
      else
         set destinationList to list id listKey
      end if
      if (count of dateParts) is 5 then
         set due to my dateFrom(dateParts)
         set made to make new reminder at end of reminders of destinationList with properties {name:title, due date:due}
      else
         set made to make new reminder at end of reminders of destinationList with properties {name:title}
      end if
      return (id of made) & RS
   end tell
end makeOne

on hasOne(key)
   tell application "Reminders"
      if not (exists reminder id key) then return "no" & RS
      return "yes" & US & (name of reminder id key) & RS
   end tell
end hasOne

on removeOne(key)
   tell application "Reminders" to delete reminder id key
   return "ok" & RS
end removeOne

on allLists()
   set found to ""
   tell application "Reminders"
      set names to name of every list
      set keys to id of every list
   end tell
   repeat with position from 1 to count of names
      set found to found & (item position of names) & US & (item position of keys) & RS
   end repeat
   return found
end allLists

on makeList(title)
   tell application "Reminders"
      set made to make new list with properties {name:title}
      return (id of made) & RS
   end tell
end makeList

on hasList(key)
   tell application "Reminders"
      if not (exists list id key) then return "no" & RS
      return "yes" & US & (name of list id key) & US & ((count of reminders of list id key) as text) & RS
   end tell
end hasList

on removeList(key)
   tell application "Reminders"
      if (count of reminders of list id key) > 0 then error "not empty" number 9004
      delete list id key
   end tell
   return "ok" & RS
end removeList

on openNamed(title)
   set found to ""
   tell application "Reminders"
      repeat with eachReminder in (every reminder whose completed is false and name is title)
         set dueStamp to due date of eachReminder
         set dueText to ""
         if dueStamp is not missing value then set dueText to dueStamp as «class isot» as string
         set found to found & (id of eachReminder) & US & (name of eachReminder) & US & (name of container of eachReminder) & US & dueText & RS
      end repeat
   end tell
   return found
end openNamed

on stateOf(key)
   tell application "Reminders"
      if not (exists reminder id key) then return "no" & RS
      return "yes" & US & ((completed of reminder id key) as text) & RS
   end tell
end stateOf

on markOne(key, isDone)
   tell application "Reminders" to set completed of reminder id key to isDone
   return "ok" & RS
end markOne
