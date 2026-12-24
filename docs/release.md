# What was checked for 1.0.0

Everything here was run on one Mac, an M2 Pro on macOS 27.4, in December 2026.

| Check | Result |
|---|---|
| Tests that open no window | 699 of 699 pass |
| Tests that open windows | Not run on 1.0.0. They last passed in full on 2026-12-22, on a private build from before the last few additions |
| Diagnosis | All nine areas ran at all three depths |
| Tasks | 86 of 134 passed a run on this Mac |

A call that reads something usually answers in under a second. Looking for the cause of a problem took up to 45 seconds at the deepest level.

## Tasks not verified yet

These 48 say "not verified" when they are found and when they run. Most of them would have touched my own data, settings or open apps, so I didn't run them for real. Their undo, their questions and what they do when something fails are tested with stand-ins.

- Calendar: `calendar-events`, `add-event`
- Contacts: `find-contact`
- Files: `trash-files`, `pad-numbers`. Both worked on a temporary folder, but haven't been through the check that marks a task as verified.
- Mail: `unread-mail`, `find-mail`, `draft-mail`
- Messages: `list-chats`, `send-message`
- Music: `now-playing`, `list-playlists`, `play-or-pause`, `next-song`, `play-playlist`, `music-shuffle`, `music-repeat`
- Spotify: `spotify-now-playing`, `spotify-play-or-pause`, `spotify-next-song`
- Notes: `read-note`
- Photos: `list-albums`, `find-photos`, `export-album`
- Reminders: `open-reminders`, `add-reminder`, `complete-reminder`, `make-reminder-list`
- Safari: `open-web-page`
- Sound and looks: `set-volume`, `mute`, `dark-mode`, `presentation`, `switch-sound`, `fix-sound-output`
- Windows of other apps: `focus-on-app`, `hide-other-apps`, `side-by-side`, `three-across`
- Fans: `fans-full`, `fans-cooler`, `fans-quiet`, `fans-automatic`
- System: `open-settings-page`, `clear-print-queue`, `startup-item`, `lock-screen`, `reset-app-settings`

## Other things I haven't checked

- Changing the fans for real. The one try failed and macOS kept control of them. The tests use a made-up chip.
- An Intel Mac, a mirrored display and any macOS other than 27.4.
- A Mac managed by a company or school.
- Backup dates from a connected Time Machine disk. My Mac has none set up.
- Moving files that are only in iCloud to the Trash.
- The cases in `evals`, which ask Claude a question and grade what it does. They're written but haven't been run.

## Known limits

- The preview of `trash-files` doesn't say when a name in the list is a folder. A file added to that folder after the preview goes along with it.
- One request takes at most 60 names, and fewer when the names are long.
- mac-geek finds the sidebar of System Settings by its English name.
