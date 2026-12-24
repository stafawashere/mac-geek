property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "events" then return eventsFrom(items 2 thru 6 of argv, item 7 of argv)
   if verb is "event-make" then return makeOne(item 2 of argv, item 3 of argv, item 4 of argv, items 5 thru -1 of argv)
   if verb is "event-exists" then return hasOne(item 2 of argv)
   if verb is "event-delete" then return removeOne(item 2 of argv)
   error "unknown verb" number 9000
end run

on dateFrom(dateParts)
   set made to current date
   set day of made to 1
   set year of made to (item 1 of dateParts) as integer
   set month of made to (item 2 of dateParts) as integer
   set day of made to (item 3 of dateParts) as integer
   set time of made to ((item 4 of dateParts) as integer) * 3600 + ((item 5 of dateParts) as integer) * 60
   return made
end dateFrom

on eventsFrom(dateParts, dayCount)
   set startsAt to dateFrom(dateParts)
   set endsAt to startsAt + ((dayCount as integer) * days)
   set found to ""
   tell application "Calendar"
      repeat with one in (get every calendar)
         set listed to (every event of one whose start date is greater than or equal to startsAt and start date is less than endsAt)
         repeat with each in listed
            set found to found & (summary of each) & US & ((start date of each) as «class isot» as string) & US & ((end date of each) as «class isot» as string) & US & (name of one) & RS
         end repeat
      end repeat
   end tell
   return found
end eventsFrom

on makeOne(calendarName, title, minuteCount, dateParts)
   set startsAt to dateFrom(dateParts)
   tell application "Calendar"
      set places to (every calendar whose name is calendarName and writable is true)
      if (count of places) is 0 then error "none" number 9001
      if (count of places) > 1 then error "several" number 9002
      tell item 1 of places
         set made to make new event with properties {summary:title, start date:startsAt, end date:startsAt + ((minuteCount as integer) * minutes)}
      end tell
      return calendarName & "/" & (uid of made) & RS
   end tell
end makeOne

on eventOf(key)
   set cut to (length of key) - (offset of "/" in ((reverse of characters of key) as text)) + 1
   set calendarName to text 1 thru (cut - 1) of key
   set eventKey to text (cut + 1) thru -1 of key
   tell application "Calendar"
      return (every event of (first calendar whose name is calendarName and writable is true) whose uid is eventKey)
   end tell
end eventOf

on hasOne(key)
   set listed to eventOf(key)
   if (count of listed) is 0 then return "no" & RS
   tell application "Calendar" to return "yes" & US & (summary of item 1 of listed) & RS
end hasOne

on removeOne(key)
   set listed to eventOf(key)
   if (count of listed) is not 1 then error "none" number 9001
   tell application "Calendar" to delete item 1 of listed
   return "ok" & RS
end removeOne
