# Changelog

Version numbers follow [semantic versioning](https://semver.org). The rules for this project are in [docs/decisions.md](docs/decisions.md), under "Version numbers start again at 1.0.0".

## 1.1.0

2026-12-30. Faster answers, more archives, a storage check that finds the space, and stricter questions before a change.

### Added
- `pack-folder-small` packs a folder into an `.aar`, compares it with the folder before it is kept, and says how large both are. Only a Mac opens an `.aar`.
- `unzip-file` also opens tar, tar.gz, tar.bz2, tar.xz, 7z and aar archives. Files from a downloaded archive keep the mark that makes macOS warn before a program runs.
- `find-duplicate-files` gives `frees_at_least_mb` when the copies share their room on the disk.
- An engine stays awake for 5 minutes after a command that reads, so the next ones are answered 2 to 5 times as fast. `MAC_GEEK_ENGINE=off` turns it off.
- `batch` takes `each`, a list of names, and runs the same steps for every one of them after one yes for the whole list.
- `list-system-extensions` lists network filters, drivers and camera extensions, also those of deleted apps, with the page where each one is removed.
- `compare-archive` says which files of a zip are also in a folder, by their contents and under any name.
- `check-simulators` names the largest iPhone simulators and what fills them.
- `test-internet-speed` runs Apple's speed test after a yes, because it moves up to several hundred MB.

### Changed
- `find_recipe` leaves out recipes that fit less than half as well as the best one, and fans only come up when the words are about heat or fans.
- A confirm code that comes back within 5 seconds is refused and used up, because nobody can have read the preview by then.
- `press` leaves a switch alone that already has the state named in `until`.
- Fields under a near name are understood, such as `query` for `words`, and so are fields written as one JSON table. `diagnose` checks an area when no `depth` is given. A refusal names the field that does not exist.
- `diagnose area=storage` also measures `/private/tmp`, the temporary files of apps, `/Applications`, `/Library`, `/opt`, `/usr/local` and `/Users/Shared`, and says how much of the disk nothing it measured explains.
- `diagnose` and `follow` take their readings side by side, so a check ends 17 to 43% sooner.
- `find-unused-apps`, `diagnose area=software` and `baseline` read the list of apps from the two Applications folders, which takes a tenth of a second instead of one or more.

### Fixed
- `press` and `choose_menu` said that nothing was done when macOS answered with an error, also when the press had worked and macOS was asking for a password. They now say that it is not proven.
- `unzip-file` said `done` for a damaged zip and left a wrong file. It now names the damaged file and opens nothing. `doubt` says when damage could not be ruled out.
- `doctor` and the tasks for other apps waited without end for an app that hangs. They now stop after 3 seconds and name the app.
- `check-storage` named the wrong biggest folder when a large one took longer than 5 seconds to measure. It now measures the home folder for up to 38 seconds the first time and once a week, keeps the sizes, and gives an earlier size with its day for a folder it cannot finish.
- `find-duplicate-files` and `trash-duplicates` read each file whole once instead of twice.
- `diagnose area=software` started a new check for updates each time, which moved the date of the last check it reports, and it left the updates out when that took over 6 seconds. It now reads the list macOS keeps.
- Every command starts faster, because it starts fewer programs first, loads less and runs in the smaller shell `/bin/dash`.
- `zip-file` reads the new zip back and does not keep a damaged one. `doubt` says when there was no time to read all of it.

## 1.0.0

The first public release. Private builds before it were numbered up to 5.8.0.

### What is in it
- One skill, `/mac-geek:mac`, that joins in when you ask about your Mac, `/mac-geek:ask` as a shorter name for it, and one command, `mac-geek`, that prints JSON.
- 134 ready-made tasks for files, cleanup, apps, windows, Finder, Safari, Mail, Calendar, Notes, Reminders, Contacts, Messages, Music, Spotify, Photos, Preview, Terminal, setup and repairs.
- Diagnosis in nine areas at three depths, eight problems it can work through step by step, and 33 topic cards.
- A preview before a change, a yes for anything that cannot be undone, and one undo list for files, settings, windows and typed text.
- `teach`, which turns repeated work into a task of its own. `do=off` turns it off.
- `show-disk-map` and `preview-disk-plan`, which open a map of a folder in Mac Geek Disk, a separate app.
