property US : character id 31
property RS : character id 30

-- Raw codes, so this compiles on a Mac without Spotify and never asks where the app is.

on run argv
   set verb to item 1 of argv
   if verb is "now" then return songNow()
   if verb is "playing-get" then return isPlaying()
   if verb is "playing-set" then return setPlaying(item 2 of argv)
   if verb is "skip" then return skipOne()
   error "unknown verb" number 9000
end run

on isPlaying()
   tell application id "com.spotify.client"
      if «property pPlS» is «constant ****kPSP» then return "on" & RS
      return "off" & RS
   end tell
end isPlaying

on songNow()
   tell application id "com.spotify.client"
      set current to «property pPlS»
      if current is «constant ****kPSS» then return "stopped" & RS
      set doing to "paused"
      if current is «constant ****kPSP» then set doing to "playing"
      set song to «property pTrk»
      return doing & US & (name of song) & US & («property pArt» of song) & US & («property pAlb» of song) & RS
   end tell
end songNow

on setPlaying(wanted)
   tell application id "com.spotify.client"
      if wanted is "on" then
         «event spfyPlay»
      else
         «event spfyPaus»
      end if
   end tell
   return "ok" & RS
end setPlaying

on skipOne()
   tell application id "com.spotify.client" to «event spfyNext»
   return songNow()
end skipOne
