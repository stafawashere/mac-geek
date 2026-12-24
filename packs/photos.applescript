property US : character id 31
property RS : character id 30

on run argv
   set verb to item 1 of argv
   if verb is "albums" then return allAlbums()
   if verb is "find" then return findOnes(item 2 of argv)
   if verb is "export" then return exportAlbum(item 2 of argv, item 3 of argv)
   error "unknown verb" number 9000
end run

on allAlbums()
   set found to ""
   tell application "Photos"
      repeat with one in (get every album)
         set found to found & (name of one) & US & (count of media items of one) & RS
      end repeat
   end tell
   return found
end allAlbums

on findOnes(wanted)
   set found to ""
   set shownCount to 0
   tell application "Photos"
      set listed to search for wanted
      repeat with one in listed
         if shownCount is 25 then exit repeat
         set found to found & (filename of one) & US & ((date of one) as «class isot» as string) & RS
         set shownCount to shownCount + 1
      end repeat
   end tell
   return ((count of listed) as text) & RS & found
end findOnes

on exportAlbum(wanted, folderPath)
   set place to (POSIX file folderPath) as alias
   tell application "Photos"
      set listed to (every album whose name is wanted)
      if (count of listed) is 0 then error "none" number 9001
      if (count of listed) > 1 then error "several" number 9002
      set found to media items of item 1 of listed
      export found to place
   end tell
   return ((count of found) as text) & RS
end exportAlbum
