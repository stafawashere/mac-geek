property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "find" then return findNotes(item 2 of argv)
   if verb is "read" then return readNote(item 2 of argv)
   if verb is "note-make" then
      if (count of argv) is 3 then return makeNote(item 2 of argv, item 3 of argv, "")
      return makeNote(item 2 of argv, item 3 of argv, text 8 thru -1 of item 4 of argv)
   end if
   if verb is "folders" then return allFolders()
   if verb is "note-named" then return notesNamed(item 2 of argv)
   if verb is "note-body" then return bodyOf(item 2 of argv)
   if verb is "note-body-set" then return writeBody(item 2 of argv, item 3 of argv)
   if verb is "note-exists" then return hasNote(item 2 of argv)
   if verb is "note-delete" then return removeNote(item 2 of argv)
   error "unknown verb" number 9000
end run

on findNotes(wanted)
   set found to ""
   set shownCount to 0
   tell application "Notes"
      set names to name of (every note whose name contains wanted)
      set keys to id of (every note whose name contains wanted)
      set stamps to modification date of (every note whose name contains wanted)
   end tell
   repeat with position from 1 to count of names
      if shownCount is 25 then exit repeat
      set found to found & (item position of names) & US & (item position of keys) & US & ((item position of stamps) as «class isot» as string) & RS
      set shownCount to shownCount + 1
   end repeat
   return ((count of names) as text) & RS & found
end findNotes

on readNote(wanted)
   tell application "Notes"
      set keys to id of (every note whose name is wanted)
      if (count of keys) is 0 then error "none" number 9001
      if (count of keys) > 1 then error "several" number 9002
      set one to note id (item 1 of keys)
      if password protected of one then error "locked" number 9003
      return (name of one) & US & (plaintext of one) & RS
   end tell
end readNote

on makeNote(title, bodyText, folderKey)
   tell application "Notes"
      if folderKey is "" then
         set made to make new note with properties {name:title, body:bodyText}
      else
         set made to make new note at folder id folderKey with properties {name:title, body:bodyText}
      end if
      return (id of made) & RS
   end tell
end makeNote

on hasNote(key)
   tell application "Notes"
      if not (exists note id key) then return "no" & RS
      if my isBinned(key) then return "no" & RS
      return "yes" & US & (name of note id key) & RS
   end tell
end hasNote

on removeNote(key)
   tell application "Notes" to delete note id key
   return "ok" & RS
end removeNote

on allFolders()
   set found to ""
   tell application "Notes"
      set names to name of every folder
      set keys to id of every folder
   end tell
   repeat with position from 1 to count of names
      if item position of names is not "Recently Deleted" then set found to found & (item position of names) & US & (item position of keys) & RS
   end repeat
   return found
end allFolders

on notesNamed(wanted)
   set found to ""
   tell application "Notes"
      set keys to id of (every note whose name is wanted)
      repeat with position from 1 to count of keys
         set noteKey to item position of keys
         set one to note id noteKey
         if not (my isBinned(noteKey)) then
            set isLocked to password protected of one
            set attachedCount to 0
            if not isLocked then set attachedCount to count of attachments of one
            set found to found & noteKey & US & (name of one) & US & (isLocked as text) & US & ((shared of one) as text) & US & (attachedCount as text) & RS
         end if
      end repeat
   end tell
   return found
end notesNamed

on bodyOf(key)
   tell application "Notes"
      if not (exists note id key) then return "no" & RS
      if my isBinned(key) then return "no" & RS
      set one to note id key
      set stamp to (modification date of one) as «class isot» as string
      return "yes" & US & (body of one) & US & stamp & RS
   end tell
end bodyOf

on writeBody(key, bodyText)
   tell application "Notes" to set body of note id key to bodyText
   return "ok" & RS
end writeBody

on isBinned(key)
   tell application "Notes"
      repeat with bin in (every folder whose name is "Recently Deleted")
         if (id of every note of bin) contains key then return true
      end repeat
   end tell
   return false
end isBinned
