<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
  <img src="docs/images/banner-light.png" alt="mac-geek">
</picture></p>

A Claude Code plugin for working your Mac by asking. It can use your apps and windows, run one of 139 ready-made tasks, or look for what's causing a problem, and most of what it changes can be undone. You don't need to write code to use it.

It's written in Python with nothing outside the standard library, plus one small Swift helper. I've only tested it on macOS 27.4 with an M2 Pro, so I can't say how it does on an Intel Mac or another version.

## Installing it

You need a Mac with Claude Code. Run these in Terminal, then start a new Claude Code session.

```bash
claude plugin marketplace add stafawashere/mac-geek
```

```bash
claude plugin install mac-geek@mac-geek-local
```

It uses the Python that comes with Apple's developer tools, Homebrew or python.org. If your Mac has none of them, it says so and Claude carries on with general steps.

## First things to try

```
/mac-geek:mac My Mac got slow this week
/mac-geek:mac What is taking up space in Downloads?
/mac-geek:mac Put Safari and Notes next to each other
/mac-geek:mac Show the path bar in Finder
/mac-geek:mac What changed on this Mac since last week?
```

You can leave out `/mac-geek:mac`, because the plugin joins in when a question is about your Mac.

## What it can do

| Ask about | What happens |
|---|---|
| Files and cleanup | Finds, sorts, renames and compares files, opens and packs archives, finds duplicates and shows what is big. Cleanup moves things to the Trash and never empties it. |
| Apps and windows | Opens apps, presses controls, types, picks menu items and arranges windows, then checks that each step happened. |
| Apple apps and Spotify | Ready-made tasks for Finder, Safari, Mail, Calendar, Notes, Reminders, Contacts, Messages, Music, Photos, Preview and Terminal. |
| Problems | Looks into speed, crashes, power, storage, network, security, hardware and software, and says why it picked each step. |
| Settings | For six Finder and Dock settings, shows the current value and the change first. Volume, dark mode and a few others are ready-made tasks. |
| Disk space | Opens a map of a folder in [Mac Geek Disk](https://github.com/stafawashere/mac-geek-disk), a separate app. |

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/disk-map-dark.png">
  <img src="docs/images/disk-map-light.png" alt="A map of a home folder in Mac Geek Disk, with movies and downloads taking the most room">
</picture></p>

[docs/release.md](docs/release.md) lists the 48 tasks I haven't verified yet, and what else I haven't checked.

## What it asks before changing

Anything that sends, permanently deletes or can't be undone is shown to you first and needs a yes for exactly that. Changes it can reverse go on a list of the last 200 actions, so you can say "undo that" or "undo everything from today".

It never types in a password field, reads one or answers a macOS privacy prompt. It doesn't change hidden files or your Library folder, except to reset the settings of one app or switch a startup item when you ask, and both can be undone. Sizes in there are read, though. A step it couldn't check is reported as `not_verified`.

The yes depends partly on Claude. A step that can't be undone needs a code from its own preview, but Claude is the one told to wait for you. A code that comes back within 5 seconds is refused, because nobody can have read the preview by then. A script that waits longer still gets past that. If you run Claude Code with permission prompts turned off, it won't ask before smaller changes either.

## Permissions

macOS gives these to the app that runs Claude Code. You allow them in System Settings, under Privacy & Security.

| Permission | Needed for |
|---|---|
| Accessibility | Seeing and using the controls of an app |
| Screen & System Audio Recording | Screenshots and reading words in a picture of a window |
| Automation, once per app | Tasks in Finder, Safari, Mail, Notes and the other Apple apps |

Without one of them, only the parts that need it stop, and they say `denied`. Ask Claude to run the mac-geek `doctor` to see which ones are on.

## What it keeps

It has no server and sends nothing to me. Four things can keep running after a command ends: keeping your Mac awake, fan control, a one-time setup of the part that reads text in pictures, and a small engine. The engine stays awake for 5 minutes after a command that reads something, so the next one is quick. It only listens on your Mac, to your account, and changes nothing. `MAC_GEEK_ENGINE=off` turns it off. Two things use the network: the deepest network check pings your router and looks up one name, and `test-internet-speed` asks first and then runs Apple's own test, which can move several hundred MB. What a command prints goes into your Claude conversation, and that includes the text of an app window when it looks at one.

It keeps the undo list, the notes you agreed to, tasks you taught it, snapshots to compare with later, the names and sizes of your folders from the last storage check, copies of settings it reset and a log of its last 600 calls in `~/.claude/plugins/data/mac-geek-mac-geek-local`. Each log line has the task, the app, the status and the time, but not what you typed or your file names. Undo needs more than that, so its list does hold text that was typed or replaced. Only your account can open the files, but mac-geek does not encrypt them. `mac-geek forget scope=all` deletes all of it. The compiled helper stays in `~/Library/Caches/mac-geek`, and you can delete that folder yourself.

The log is there so it can notice work you repeat and offer to turn it into a task. `mac-geek teach do=off` turns that off.

## Using the command

Everything goes through one command that prints a line of JSON, so you can also run it from a clone without Claude.

```bash
bin/mac-geek preview_setting setting=path-bar value=off
```

```json
{"already_set":false,"change":"apply_setting setting=path-bar value=off expect=on","current":"on","effective":"on","requested":"off","setting":"path-bar","status":"ok","takes_effect":"Finder shows it after it relaunches. Hold Option, right-click Finder in the Dock and choose Relaunch.","tradeoff":"Shows where the open folder is. Uses a row of each window.","undo":"undo change=<id from apply_setting> puts back on"}
```

That changed nothing. `bin/mac-geek find_recipe words="duplicate files"` searches the tasks, and `bin/mac-geek guide topic=slow` prints the card for a topic.

## Removing it

Undo any setting you don't want first, because the undo list goes away with the plugin.

```bash
claude plugin uninstall mac-geek@mac-geek-local
```

## Running the tests

```bash
/usr/bin/python3 -m unittest discover -s tests
```

Some of the tests open windows and take over the screen for a while. The reasons behind the design are in [docs/decisions.md](docs/decisions.md).

## License

MIT, see [LICENSE](LICENSE). [docs/third-party.md](docs/third-party.md) credits the projects that parts of it draw on.
