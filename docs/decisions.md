# Decisions

Why mac-geek works the way it does, newest first. The numbers come from my own Mac, an M2 Pro on macOS 27.4, and often from when it was busy.

## Module contract

Every operation returns a dict with a `status`. The registry checks all input first, so a handler only sees listed values. A handler stops by raising `store.Refusal(status, reason)`, and the registry returns `{"status", "reason"}` with exit code 2. A normal outcome such as `conflict` or `managed` is returned, not raised.

| Operation | Function | Returns |
|---|---|---|
| observe | `core/readings/<kind>.py`, a tuple `READERS` of `(field names, function)` | `status`, `facts`, `missing` |
| guide | `guide.guide(topic)` | `status`, `topic` and the card |
| preview_setting | `change.preview(setting, value)` | `status`, `setting`, `current`, `effective`, `requested`, `already_set`, `change`, `undo`, `tradeoff`, `takes_effect` |
| apply_setting | `change.apply(setting, value, expect)` | `status` of applied, already_set, conflict, managed, not_verified, unavailable or recovered, then `change`, `before`, `after` |
| undo | `change.undo(change)` | `status` of undone, conflict, unknown_change, managed, not_verified, unavailable or recovered |
| recall | `memory.recall()` | `status`, `device`, `preferences`, `episodes`, `changes`, `older` |
| remember | `memory.remember(field, value, tried=None, result=None)` | `status` and the `stored` row |
| forget | `memory.forget(scope, item=None)` | `status` and `removed` counts |
| see, find_element, windows, wait_for | `core/drive.py` | `ok`, short `role:name` lines, and `left_out` when the limit cut them. `see part=list` returns `lists` with one line for each row, `rows_in_all`, and `next` when it stopped before the end |
| open_app, press, type_text, choose_menu, arrange_window, batch | `core/drive.py` | `done`, `already_there`, `needs_yes`, `ambiguous` or `not_verified`, the changes seen, and `undo` when there is one |
| find_recipe, run_recipe | `core/catalogue.py` | at most five recipes, or the result of the steps |
| teach | `core/teach.py` | the steps it saw, then a preview, then the kept recipe |
| doctor | `core/doctor.py` | one row for each check |
| diagnose | `core/diagnose.py` | the facts, findings and `missing` reasons for one area and depth |
| follow | `core/follow.py` | the next question or the conclusion, with the reason for each step |
| baseline | `core/snapshots.py` | the saved snapshot, or what changed since |

Between modules: `change.history()` returns the finished journal rows, oldest first, and `change.clear()` deletes them and returns how many. `memory.recall` and `memory.forget` call these.

## Entries

### An archive is checked before it counts as opened or made
`ditto` opened a zip with one changed byte, left a wrong file and reported success, so `unzip-file` said `done`. `tar` did the same for tar.gz, and `aa` for its own format when the contents hardly shrink. A zip or gzip is now read against its own checksums first, and a new zip is read back. `pack-folder-small` stores a hash for each file, and every opened `.aar` is compared with those. An `.aar` without hashes and a plain `.tar` get a `doubt`. `tar` reports damage in bz2, xz and 7z itself: 40 changed bytes in each were all caught. `tar` also drops the download mark, so mac-geek sets it again on every file and folder, and refuses the archive when it cannot. `rar` is left out because no sample was at hand to test with.

### The small archive is Apple's own format
On 150 MB of mixed system files, `aa` with lzma made 19% of the size and `ditto` 47%, in about the same time. On 150 MB of HEIC pictures neither saved anything. The archive opens in Finder on a Mac and not elsewhere, so `zip-file` stays the one for sending. Rejected: Furl 1.6.1, which has no macOS build and whose format only Furl opens, and `ditto --hfsCompression`, which left the sample at its full size.

### Speed work starts from a reading and is put back when it does not pay
The rules come from another project of mine. A command under 1 second is left alone, equal answers are proven on several folders, and a change stays only when it wins nine of nine alternating runs by 10% or more. The duplicates repair won 8 of 9 and then 9 of 9, at 2.0 against 1.05 seconds. On 2026-12-30 most commands took about 75 ms, and three took over a second. `find-duplicate-files` hashed every candidate twice, which is repaired. `find-unused-apps` waited a second for `system_profiler`, and the entry on the app list below replaces that. Rejected for `check-storage`: the disk scanner, which needed more than 20 seconds for a home folder, and measuring known heavy folders first, which covered 11 to 17 GB in the 5 seconds against 21 to 25 GB.

### The readings of a diagnosis run side by side
They were taken one after the other, though most only wait for a macOS tool. Six at once brought the network area from 1.67 to 1.18 seconds in 7 of 7 pairs and speed from 4.33 to 2.45 in 4 of 4, with the same facts named. The single readings of `observe` stay as they were, because they are too short to gain.

### The app list is read from the folders
`system_profiler` took 1.0 second for the apps in the two Applications folders. Reading the folders, each `Info.plist` and the first bytes of each program gives the same names, versions and Intel marks for 54 apps. The names come from macOS, because Finder shows some apps under another name than their file. The other `system_profiler` readings take 0.08 to 0.29 seconds and stay. Also tried and left out: asking the apps for their windows side by side, which won 7 of 9 pairs at 35 against 48 ms.

### Waiting updates come from the file macOS keeps
`softwareupdate --list --no-scan` moved the date of the last successful check from 16:54:01 to 16:54:21 while it ran, so it starts a scan, and it took 2.3 to 9.9 seconds on one day. `RecommendedUpdates` in `com.apple.SoftwareUpdate.plist` named the same two updates at once, and `MobileSoftwareUpdate` marked the one that needs a restart. The list is as old as `last_update_check`, which the answer gives beside it. A file without the list is told as not read, never as no updates.

### An error answer to a press is not proof that nothing happened
System Settings answered -25205 to Uninstall three times on 2026-12-23, and each time the press had worked and macOS asked for the password. So any error answer is settled by the wanted condition or by the app quitting, and is `not_verified` otherwise, also when something else in the app changed.

### Near names are understood, and two names for one field are not
In 16 of 117 sessions a call was refused for its form, most often `query` for `words` or a missing `depth`. A listed field always wins, a second name for it is refused, and the checks and the questions before a change see only the listed form. A control written without its role counts as one nobody can read, so a batch asks before it is pressed.

### The storage check looks outside the home folder
On 2026-12-30 the largest thing on a full disk was 76 GB of session files in `/private/tmp`, which the check never named. Those places are told apart from the home folder, because mac-geek does not change files there. What is left over is said as one number, since macOS, snapshots and closed folders cannot be measured by a normal account.

### The speed test asks, and removing a system extension stays with the person
Apple's `networkQuality` moved 444 MB in 6 seconds on a gigabit line, which costs money on a phone's connection, so it is a recipe of its own that asks. `check-network` comes first for a slow line, because it reads and moves nothing. macOS lets only its own page in System Settings remove a system extension and asks for the password there, so the recipe lists them and names the page. A zip is compared by contents and not by names or checksums, because the answer is used to decide what can be deleted.

### Weak matches are left out of a search
"storage full" offered the fans at full speed and "free up space" the status bar. In 130 recorded phrasings the right recipe never scored below 57% of the best one, so everything below half is left out.

### An engine stays awake for commands that read
Starting Python and connecting to macOS took most of each command. The first reading command leaves an engine behind: mac-geek's own code, loaded, behind a socket in the cache folder. A small program in C asks it, and the launcher answers the old way whenever the engine is missing, busy for 200 ms, frozen, cut off or older than any file of mac-geek. On a Mac in use a search went from 95 to 34 ms, `windows` from 479 to 91 and `see` from 471 to 253. Several window lists at once gain little, because the engine takes one caller after the other.

It serves `find_recipe`, `guide`, `recall`, `observe`, `windows`, `see` and `find_element` and nothing that presses, types or changes something, because those check which programs started them, and asking twice after a failure must do no harm. It takes callers of the same account only, uses the caller's own settings and session, ends after 5 minutes without a caller, after 25 seconds in one request and when a file changes, and uses about 30 to 40 MB. This is an exception to the rule against programs in the background. Rejected: writing the commands again in Swift, Rust, Go or Zig, which were equally fast in a small search and would have to repeat every rule.

### The storage check remembers folder sizes
With 2.8 million files in a home folder the check ran out of its 5 seconds and named Downloads with 4.4 GB, while Application Support held 46.9. No program is quick enough: a small one in Rust that reads folders in bulk with eight threads took 29.5 seconds, and 98% of its processor time was macOS itself. So a full measurement runs the first time and once a week, sizes are kept in `folder-sizes.json` with their day, and a check uses them for what it cannot finish. A folder that shrank since then is told at its old size with the day, until a check finishes it. Rejected: walking all folders in turn in Python, which saw 28 to 36 GB and missed the largest.

### CPython stays, and nothing moves to Rust
On 2026-12-30 a search took 53 ms with Apple's Python 3.9, 51 with 3.11, 48 with 3.13, 53 with 3.14 and 54 with 3.15, or 44 with 3.15 and all imports late. An empty Python took 18 ms and an empty Rust program 3. PyPy, Cython and Numba speed up long loops, and no command spends its time in one: the slow ones wait for `du` and `system_profiler` or hash in C already. Rust would save at most about 50 ms on a command that a model calls every few seconds, and would need a binary for each kind of Mac. What needs macOS frameworks goes into the Swift helper.

### A command loads only what it needs
Modules that only some work needs, such as `secrets`, `platform` and `subprocess`, are imported where they are used, and a test refuses them in a search. The launcher reads the link that `xcode-select` keeps instead of starting it, unless `DEVELOPER_DIR` is set. In nine alternating pairs each on a busy Mac, four commands took 25 to 35% less time and won 35 of 36 pairs.

### Asking macOS about an app has a time limit
macOS gave no answer about an open app that hung, and the question itself has no time limit, so `doctor` never ended. The question now runs beside the command and is left behind after 3 seconds.

### Copies that share their room say so
`copy-file` makes APFS clones, and `find-duplicate-files` counted each as space to win. It now gives the least that removing the extras frees, under the same rule as folder sizes.

### A code that comes back at once is refused, and a list needs one yes
Claude twice took the code out of the preview and sent it back in the same command or script, for three uninstalls and for a page of 20 switches. So a code younger than 5 seconds is refused, though I had rejected that before. The ones Claude gave itself took 3 seconds at most. A person's yes comes later than 5 seconds, because the reply has to end and be read first. The refused code is used up. A script that waits still passes. The same script showed why it was written: 20 switches meant 60 questions, and `batch` took 40 steps written out. With `each` the steps run for every name after one yes for the whole list, and it stops at the first name that is not proven. A switch that already has the state named in `until` is left alone, since a press would turn it back.

### Version numbers start again at 1.0.0
Nothing was public before, so the first public release is 1.0.0. The private builds went up to 5.8.0 and stay in the history as they were. From here the number says what an update does to someone who already uses mac-geek. The first number goes up when something they rely on stops working: a task, input or operation is renamed or removed, kept data can no longer be read, or a step that used to ask no longer does. The second goes up for a new task, reading or operation, and the third for a fix or better wording. One release holds everything that lands together and takes the highest number any part of it needs. The number stands in `plugin.json` and `core/registry.py`, a test checks that they agree and that the changelog has an entry, and each release gets a tag such as `v1.0.0`. Rejected: carrying on from 5.8.0, because a first release with that number suggests four earlier ones that nobody can find.

### A size says when removing it would free less
One cleanup was promised 14 to 28 GB and got 3.9, and build folders that measured 8.6 GB held 0.17 GB of their own, because APFS lets copies share blocks. `folder-sizes` and the known places now give `frees_at_least_gb` when a folder shares much of its size. It is a least figure and only appears when every file was read in time, and a check that ran out of time says so. Rejected: showing it as the size, because copies deleted together free more than each one alone.

### The storage reading lists each simulator and more known places
The same cleanup found its largest rooms late and with its own scripts. The reading now lists every simulator with its size, and Claude session history, the Claude virtual machine, Rust toolchains, Codex runtimes and the Trash with what each costs to lose.

### Unused apps are a reading with sizes
`find-unused-apps` names apps not opened for a chosen number of days. An app with no date is listed apart and never called unused, because a background helper has none.

### The Photos library can be counted and not changed
`audit-photos` reads a copy of the database, so the library is never written to, and says how much of each group is on this Mac, because a photo kept only in iCloud frees no room here. It deletes nothing. Rejected: deleting through PhotoKit or by scripting Photos, because macOS refused the first and the second needs a selection that cannot be checked.

### A chosen list goes to the Trash whole or not at all
Trashing three chosen files took three previews and three answers, and left three undos. `trash-files` takes a folder and the names in it, checks every one first, and refuses the list when one is missing, locked, listed twice or on another disk. The code belongs to the exact files, so a longer, shorter or changed list needs a new preview. The names are given from one folder, because 60 full paths do not fit in one request. Files from several places go with the folder above them. Rejected: letting `trash-file` take a list, because "this file" and "these files" would then find the same recipe and its input would have two shapes.

### Padding changes only numbers that differ between names
`pad-numbers` compares names that are the same except for their numbers, and pads only the places where the numbers differ. A version such as `v2` in every name and a single numbered file stay as they are. Digits after a decimal point are left alone, because 3.05 is not 3.5. Rejected: padding every number in a folder, because it renames files nobody asked about.

### `follow` reads plain words
A call with "Mac feels slow" was refused and cost a second call. Each tree now lists its own words, and no word stands in two trees. Words that fit no problem, or more than one, are refused with the names, as before.

### The iCloud Desktop needs no route of its own
Finder puts a file from an iCloud Desktop in the Trash of iCloud Drive. mac-geek moves it to `~/.Trash`. On 2026-12-22 a file made on an iCloud Desktop, already uploaded, went there under the same file number, was still there 15 s later, and came back with one undo and the same contents. Not tried: a file whose contents are only in iCloud.

### A long list is read, not scrolled
Claude once read nine rows of a Settings page, found no way to reach the other fifteen, and took over the screen with computer use. macOS already describes the rows that are out of sight, so `see part=list` reads them where they are, and nothing on screen moves. It stops at 200 rows or six seconds and says where to go on. Rejected: a scroll step, because it changes what the person is looking at and overlapping pages have to be matched up.

### The skill blocks computer-use tools
A line that forbids them can be ignored, so the skill names them under `disallowed-tools`. Claude Code then denies them for the rest of that reply. The code cannot check this, and other clients ignore the setting.

### A timer belongs to Clock
A shell `sleep` stood in for a timer and was killed before it rang. `set-timer` works Clock's own window while it stays behind, and reads the wheels again after a rest because a step can arrive late. Clock has one Cancel button for whichever timer it has chosen, so undo presses it only while the large clock shows the time left of that timer and of no other. Two timers with the same time left are both kept. A timer can be undone, so it needs no extra yes, as with other single changes.

### Undo by time says which session made a change
All sessions share one undo list, so undoing today in one session could take back what another was still using. The mark sits in its own file, because an older copy that is still running refuses a journal row with a field it does not know. The other sessions' changes stay in the list, because a person who says today can mean all of them. Rejected: leaving them out silently.

### Two files are the same only when their contents were read
`compare-folders` went by name and size, so a changed ledger of equal length counted as the same in a folder someone might then delete. Contents are now read side by side until the first difference, within the time a duplicate search gets. Rejected: a hash of each file, because it reads the rest of a file that already differs. Files kept only in iCloud are not read, because that would download them.

### A walk shows what it read
A check of a slow Mac ended with "one program is using a whole processor core" and no name, though the reading held it. A test in a tree can now list facts to `show`, and up to three rows of each are returned as `seen`. Findings drawn from the same readings are returned as `findings`. Short memory no longer ends the walk before the processor was read, because both can be true.

The average since a program started comes from the same kernel call as its memory, so it costs no extra command. It leaves out sleep. It is missing in the first half minute and for programs of another account, and a program that ran quietly for days and is busy only now still shows a low average. A program is called part of an app only when its file sits inside that app and macOS holds the same app responsible. A job started from a terminal gets no app, because advice to quit the app would then end the terminal. On a Mac at a load of 75 on 10 cores, `top` took 9.7 s and `ps` took 0.1 s, so the reading failed when it was needed most. After 4 s without an answer from `top` the rows come from `ps`, and `cpu_measured_over` says so. `ps` has no `kernel_task`, and it counts memory another way for programs of other accounts, so those are left out of the memory list. `top` stays first, because its second is now and the share from `ps` fades over a minute. Rejected: several samples in a row, because a longer wait costs every caller and still says nothing about the hours before. Program arguments, which would tell a graphics helper from a page helper, because they can hold private text.

### What mac-geek opens or moves is brought to the front
Asking to open or arrange an app means the person wants to see it, and a window that was moved but stayed behind another looked like a failure. `open_app` does what a click on the Dock icon does, and `arrange_window` raises the window it moved. Both say `in_front` only after reading it back. Preparing an app for a recipe still opens it behind, because nothing is shown then. An app that holds secrets is brought forward without being read. Claude, its terminal and permission prompts are left where they are. Rejected: an input to turn this off, because nothing needs it yet.

### The front window is asked for by name, and undo moves only the window that was moved
An app with several windows stopped the layout recipes, and windows with the same title could not be chosen at all. `window=front` takes the main window, and the layout recipes use it. A missing `window=` with several windows is still `ambiguous`. Undo finds the moved window by the app's process and the window's own identity. After the app restarts only a title no other window has can find it, and anything less certain is `conflict`. Rejected: numbers for windows, because they go stale.

### A checkup names its calls and says what it did not cover
An early checkup had to work out its own calls, told the person there was no backup when only Time Machine had been read, and lost the update facts to a slow app list. The card now names the calls, the backup reading carries `covers`, and the updates are asked first. `covers` sits outside `facts`, so a reading never looks like it measured it. Rejected: a new checkup operation, because the card does the same without more code. Longer time limits, because the two limits are what keep an operation inside 10 seconds.

### A preview says that the earlier request is not the yes
Claude once confirmed two previews two and three seconds after they came, without showing them. The request had asked for the action, so the old wording left room. Rejected: refusing a code that is only a few seconds old, because a pause or a second try passes it and a quick yes from a person is refused. A hook that records each message from the person, so that a code works only after a new one, would enforce it. It is not built, because the plugin has no hooks and answers given on a question card or through another client need their own handling.

### Filing into named folders is one recipe
A tidy layout the person had agreed to took a shell command to make the folders, eleven moves and thirteen undos, and the folders stayed outside the journal. `file-into-folders` takes a folder and a layout of folder names with their files, plans everything before it starts, and keeps one run id. It needed one new input kind, `layout`. Rejected: letting `move-file` make a missing target, because a mistyped target would then become a folder named like the file. A folder and a list of names, one call for each folder, because it asks once for each folder and leaves one undo for each.

### A planned layout is shown in Mac Geek Disk and carried out here
Mac Geek Disk can carry out a plan and take it back by itself. mac-geek does not use that, because its changes would sit outside the journal and `undo` could not name them. `preview-disk-plan` takes the same folder and layout as `file-into-folders`, sends the steps to the app in a link, and the person sees the folder as it would be. `file-into-folders` then asks once, moves the files and leaves one undo. The person can also choose Apply in the window, which has its own question and its own Undo in the app. Rejected: a second pair of recipes for apply and undo.

### Folder sizes come from the disk scanner where it is installed
On a 25 GB folder at a load of 38, listing the sizes with `du` took 5.0 s of 12.8 s, and the scanner of Mac Geek Disk read the same folder in 1.1 s. `folder-sizes` asks it first. The scanner names only folders it read whole, and `du` measures the rest, so a folder without permission is still named as missing. Without the app, or when it fails, everything is measured as before. One difference: a file with several names in different folders counts once in the scan, and once for each folder with `du`.

### Folder sizes are one recipe, not a new operation
An audit of several folders had no route: `list-folder` gives no size for a folder, `find-big-files` lists only files, and `diagnose` cannot be pointed at a folder. A recipe extends what exists. A folder counts as build output only with proof of the tool that makes it, such as `Cargo.toml` beside `target`, because a folder called `target` can hold anything. Rejected: a whole disk breakdown that adds up, because shared APFS blocks make the parts unreliable.

### A cache in use is not offered as free room
A cache can hold the programs that are running from it, such as tools started through `uv` or `npx`. The process list is searched for the path of each place. Only the yes or no leaves the reading, because arguments can hold private text. A program that uses a folder without naming it in its arguments is not seen, so the answer never calls a folder safe.

### A chain runs its parts one after another
`run_recipe` plans every step before the first one runs, so a later step would not see what an earlier one did. A learned chain therefore calls each shipped recipe in turn. A part that needs a yes stops the chain there.

### One Swift helper
Python can read and press controls through Apple's libraries, but text recognition, window pictures, key presses and event watching need frameworks that `ctypes` cannot use in a dependable way. The helper does only those things. It is compiled on first use into `~/Library/Caches/mac-geek`, under a name made from its source and the macOS version, so a changed source is always built again. The file must belong to the user and be closed to writing by others. If it cannot be built, or crashes, the caller gets `unavailable` and a reason.

### A locally built helper runs, and macOS asks about the app around it
Proved on 2026-12-21 on macOS 27.4 with a probe built by `swiftc` and started from Python. It ran without a signing step by hand. macOS named `claude.app` as the responsible process, not Python and not the helper. Accessibility, screen capture and both event checks answered true, because Claude already had them. So the person allows the app that runs Claude Code, and building the helper again does not lose the permission.

### A quick reading until the accurate one is ready
The accurate text model takes 35 to 50 seconds the first time each new program uses it. The helper prepares it once in the background and answers with the quick model until then. Each result says which one read the picture.

### Controls are named, not numbered
A control is `role:name`, with `within` to narrow it. Numbers from an earlier picture go stale when a window changes. Two controls with one name give `ambiguous`, and nothing is pressed.

### An action is done only with proof
Every step looks for a change it can name. Without one it says `not_verified` or `no_effect_seen`, and a batch stops there. Waiting looks for a condition and ends at a time limit. No fixed pause counts as proof.

### The yes is tied to the request
A preview returns a code made for that exact request. The code works once. If the folder or the steps changed since, the yes no longer fits and the preview comes again. This guards against a mix-up, not against a program that is set on ignoring the person.

### App scripts are fixed files
Text from the person or the screen reaches `osascript` as arguments. It is never put into a script. The recipes for Apple apps use each app's own scripting where it has it, and the interface for Preview.

### Nothing is deleted
Cleanup recipes move files to the Trash and can be undone. There is no recipe that empties the Trash. Moves use a system call that refuses to replace a file.

### Recipes carry their proof
The `tested` field holds the macOS version a recipe passed on, or nothing. An untested recipe says so when it is found and when it runs. The runner writes the field from saved results, so nobody types it in.

### Two time limits
One system command stops after 6 seconds. One reading that needs several commands stops after 9, which leaves room inside the 10 seconds an operation gets.

### Battery condition uses the words macOS shows
`system_profiler` returns the code "Good" where macOS shows "Normal", and "Fair" or "Poor" where it shows "Service Recommended". The reading uses the words from Apple's own table and reports any other code as missing.

### Processes are named by their file
A program can rewrite the title `ps comm` prints, and that title can hold its arguments. The reading asks the kernel for the program's path and keeps the last part. When there is no path it uses `ucomm`, which stops at 16 characters.

### Forgetting everything includes a cut-off change
`forget scope=all` deletes the whole journal, also a change that was cut short. A profile that is damaged is not deleted, because the command cannot tell what it is. The message says to move it aside.

### A result that could not be saved is not called a failure
When the setting was written and the second journal save fails, `apply_setting` returns `not_verified` with the change id and the current value. The next change settles it.

### An unread refresh rate is a word, not a missing field
Some screens report 0 Hz. The reading says "unknown" for that screen and stays `ok`, because the rest of the list was read.

### What a card's review date means
The date says the card was compared with its cited Apple page on that day, for macOS 27. General care advice that the page does not cover, such as the clicking drive steps, comes from an earlier version and was read for safety, not checked against a second source. Apple's migration page also suggests turning off antivirus, firewall and VPN during a transfer. The card leaves that out, because mac-geek does not tell people to turn protections off.

### Python starts without the Apple shim
`/usr/bin/python3` is a shim that finds the developer tools on every start. The launcher asks `xcode-select -p` once and runs the Python inside that folder with `-S`, which this Mac timed at 27 ms against 43 ms. It never touches `/usr/bin/python3`, so it cannot open the installer window.

### The data folder is worked out, not passed in
Claude Code does not set `CLAUDE_PLUGIN_DATA` for commands run through Bash. Passing the path in each command would fill the permission prompt with a long path. The command works out the documented folder, `plugins/data/mac-geek-mac-geek-local` under `CLAUDE_CONFIG_DIR` or `~/.claude`. A test ties the name to the two manifests. `MAC_GEEK_DATA` overrides it.

### Two files, one store
The journal (`changes.json`) and the profile (`profile.json`) are separate, so a damaged profile never costs someone an undo. Both go through `core/store.py`, which has the path guard, the lock and the atomic write.

### The lock open is retried
On macOS 27.4, 605 of 3,200 racing `openat` calls that create the same file answered "no such file". The lock open retries that one answer.

### An unset preference is its own value
`expect` accepts `unset`, and undo removes the key again instead of writing the default.

### Remember takes two optional fields
A past fix needs what was tried and how it went, so `remember field=problem` also takes `tried` and `result`.

### Fan control is the one feature that runs as root
Two short-lived processes hold the fans and nothing is installed. The text of the program goes to Python on the command line, so no file that could be swapped runs as root. A local socket takes only a plan, a status question and the request for automatic, from the user who gave the password. A percent means the share between a fan's slowest and fastest speed.

If both processes are killed at once, or the worker hangs, the fans stay as set until `fans_automatic` or a restart. macOS still protects the chip from heat.
