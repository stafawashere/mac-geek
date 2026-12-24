property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "now" then return songNow()
   if verb is "playlists" then return everyList()
   if verb is "playing-get" then return isPlaying()
   if verb is "playing-set" then return setPlaying(item 2 of argv)
   if verb is "shuffle-get" then return isShuffled()
   if verb is "shuffle-set" then return setShuffled(item 2 of argv)
   if verb is "repeat-get" then return repeating()
   if verb is "repeat-set" then return setRepeating(item 2 of argv)
   if verb is "skip" then return skipOne()
   if verb is "play-list" then return startList(item 2 of argv)
   error "unknown verb" number 9000
end run

on isPlaying()
   tell application "Music"
      if player state is playing then return "on" & RS
      return "off" & RS
   end tell
end isPlaying

on songNow()
   tell application "Music"
      if player state is stopped then return "stopped" & RS
      return ((player state) as text) & US & (name of current track) & US & (artist of current track) & US & (album of current track) & RS
   end tell
end songNow

on setPlaying(wanted)
   tell application "Music"
      if wanted is "on" then
         play
      else
         pause
      end if
   end tell
   return "ok" & RS
end setPlaying

on isShuffled()
   tell application "Music"
      if shuffle enabled then return "on" & RS
      return "off" & RS
   end tell
end isShuffled

on setShuffled(wanted)
   tell application "Music" to set shuffle enabled to (wanted is "on")
   return "ok" & RS
end setShuffled

on repeating()
   tell application "Music"
      if song repeat is one then return "one" & RS
      if song repeat is all then return "all" & RS
      return "off" & RS
   end tell
end repeating

on setRepeating(wanted)
   tell application "Music"
      if wanted is "one" then
         set song repeat to one
      else if wanted is "all" then
         set song repeat to all
      else
         set song repeat to off
      end if
   end tell
   return "ok" & RS
end setRepeating

on skipOne()
   tell application "Music" to next track
   return songNow()
end skipOne

on everyList()
   set found to ""
   tell application "Music"
      repeat with entry in (get every playlist)
         set found to found & (name of entry) & RS
      end repeat
   end tell
   return found
end everyList

on startList(wanted)
   tell application "Music"
      set found to (every playlist whose name is wanted)
      if (count of found) is 0 then error "none" number 9001
      if (count of found) > 1 then error "several" number 9002
      play item 1 of found
   end tell
   return songNow()
end startList
