# Operating the bot

Day-to-day instructions: starting, stopping, keeping its notes current and
correcting them. `/help` in Discord gives a short list of the commands and a
link to this page.

Setup from scratch is in [README.md](README.md). Updating the code, changing
the model, and where things are in the code and the docs folder are in
[DEVELOPMENT.md](DEVELOPMENT.md).

Throughout, "the docs folder" means the folder set as `paths.docs_dir` in
`settings.local.toml`. Everything the bot knows about your server lives there
and none of it is ever committed to git.

## Start

Double-click `start.bat` in the project folder, or from a terminal there:

```
.venv\Scripts\python.exe src\bot.py
```

Leave the window open; the bot runs in it. Everything it logs is also kept
in `logs/bot.log` in the docs folder, so the history survives closing the
window. The log holds counts, timings and errors, never message text.

A healthy start logs, in order:

1. `Model ready in …s`, then `Model writes at … tokens/s`.
2. `Synced … application commands` and `Bot is ready!`.
3. A line saying the roleplay channels are reachable.
4. `Survey: N new messages in M channels or threads`, then one line per batch
   as it reads them.

Run only one copy. A second copy loads a second model onto the graphics card
and both become very slow. If in doubt, look for `llama-server.exe` in Task
Manager before starting.

## Stop safely

Any of these is safe:

- Press **Ctrl+C once** in the bot's window and wait for "The bot has stopped."
- Run **`/shutdown`** in Discord (owner only). Use this when you are not at
  the PC.

The bot saves its place after every batch of messages, so stopping never
loses anything already read. At most, the batch in progress (a minute or two
of work) is done again next time. The model server stops with the bot.

Closing the window or ending the process also works and is nearly as safe:
the model server is still stopped automatically. The one thing a hard kill
can interrupt is a file being written at that instant. Sheets are copied to
`_superseded/` before every bulk change, so that is recoverable.

If the bot is stopped while a queued job (see "Rebuild" below) is running,
the job carries on the next time the bot finishes a read. A rebuild keeps a
record of the channels it has finished and does not redo them.

## Keeping it up to date

### New messages: nothing to do

While the bot runs, it checks every `collate.interval_minutes` (30 by
default) and reads whatever is new in each channel. When it has been off, the
first thing it does on start is read everything posted since it stopped.

To make it check immediately, run **`/collate`** in Discord.

New channels and threads are picked up on their own. A new roleplay channel
starts with its latest `collate.first_run_lore_messages` messages; a new
description channel is read in full.

### Edited or deleted messages: rebuild

The bot only notices **new** messages. If you edit a character's description
in place, or delete a message, its notes do not change. To bring them in
line, run **`/notes rebuild`**. After its next routine read the bot re-reads
all the description channels and regenerates the "Canon description" and
"Canon notes" sections of every sheet. It posts a line in the roleplay
channel when it has finished.

A rebuild keeps roleplay notes, your own notes and anything you removed (see
"Correcting its notes"). It overwrites hand edits made *inside* the two canon
sections, because those are regenerated from the channels.

### A new version of the code, or a different model

Both need a restart and are covered in [DEVELOPMENT.md](DEVELOPMENT.md).

## Correcting its notes

The notes are plain Markdown in the docs folder and you can edit them in any
editor. But a note deleted by hand can come back the next time its source is
read or rebuilt. Corrections made through Discord are remembered.

All `/notes` commands answer privately and need the Manage Messages
permission, or to be the configured owner.

| Command | What it does |
|---|---|
| `/notes show <name>` | Lists the notes on a character with a number beside each. Long sheets arrive as an attached file. |
| `/notes remove <name> <numbers> [reason]` | Deletes one note or several: `3`, or `3, 5, 8-10`. The bot will not file the same statements on that sheet again, even reworded. |
| `/notes undo` | Reverses the last remove, move, edit or add, and can be repeated to step further back (up to 30 steps). A removal of several notes at once comes back as one step. |
| `/notes removed <name>` | Lists everything removed from a sheet, newest first, with a number beside each. |
| `/notes restore <name> <number>` | Puts a note from that list back on the sheet, and lets the bot file it again. |
| `/notes edit <name> <number> <text>` | Rewords a note that is nearly right, for example one in the wrong tense. Your wording replaces the bot's and is kept under "Owner's notes"; the old wording does not come back. |
| `/notes move <name> <number> <to>` | Moves a note that is really about someone else. It lands under "Owner's notes" on the other sheet. |
| `/notes add <name> <text>` | Adds a fact in your own words under "Owner's notes". |
| `/notes duplicates` | Lists sheets that look like the same character but that the bot did not merge itself, mostly where one name is a shorter form of the other and more than one sheet could fit. Nothing is merged; it is a list for you to judge. |
| `/notes merge <source> <into>` | Folds a duplicate sheet into the one to keep. The old name means the kept character from then on: new notes under it are filed there, someone addressing the old name in roleplay reaches that character, and the model is told the character also goes by it. Use it too for one character who is known by a different name in one place. |
| `/notes rebuild` | Re-reads the description channels from scratch (see above). |

For a world's notes instead of a character's, give the name as
`world: Name`, or `world: general` for notes on the setting as a whole. The
name box offers both kinds as you type.

Numbers stay put. They are the ones from your last `/notes show` of that
sheet, and they do not shift when you remove, move or reword a note, so a
list of numbers written down from one `show` stays right however many
commands it takes to work through it. A number whose note is already gone is
reported as not found rather than hitting its neighbour. Running `show`
again gives a fresh numbering. Each person has their own.

Names are matched without their player tag. "Rook (pat)", "Rook | pat" and
"Rook - pat" are all filed as Rook, because the tag says who is playing, not
who the character is. Accents and capitals do not matter either. A hyphen
inside a word is part of the name, so "Alternate-Rook" stays a separate character.
On a server where two different characters share a name and the tag is what
tells them apart, turn this off with `collate.ignore_name_tags = false`.

"Owner's notes" sit at the top of a sheet. The bot never rewrites them, and
when a sheet has to be shortened to fit a prompt they are the last thing cut.

Two places in the docs folder are worth knowing when checking what changed:
`tidy-report.md` lists every note the bot itself moved or removed during a
clean-up, and `_superseded/` holds copies of the sheets from before each bulk
change, along with sheets set aside by a merge. The files that record your
corrections are listed in [DEVELOPMENT.md](DEVELOPMENT.md).

## Rules for particular channels

`channel-rules.toml` in the docs folder states conventions the bot cannot
guess, by channel name: that every character named in a channel is an
alternate version (`character_prefix`), that a channel is setting lore only
(`only = "world"`), which world it belongs to (`world`), or that it should
not be read (`skip = true`). The file explains each setting.

A rule can be named after a channel, a thread or a whole channel group.
Capitals, spaces, punctuation and emoji in the name do not matter. If a rule
matches nothing the bot reads, it says so in the log and tries again at each
later read, so a misspelt name is easy to spot and fix.

No restart is needed. After its next routine read the bot re-reads just the
channels whose rule changed and refiles their notes.

## Watching a long read

- `progress.html` in the docs folder, opened in a browser on the same PC,
  reloads itself every 30 seconds: how much has been read, and an estimate.
- Every batch also logs a line with the same estimate in the bot's window.

The estimate covers the read only. Queued jobs that follow it (a rebuild, the
notes review) are logged as they go but not included.

## Where it speaks

Per channel, with Manage Messages:

| Command | Effect |
|---|---|
| `/rp respond <conversational, addressed, always, off>` | When it replies in this channel |
| `/rp length <auto, brief, short, medium, long>` | How long its replies are |
| `/rp pin <character>` / `/rp unpin` | Force one character, or go back to choosing from the scene |
| `/rp status` | Show this channel's setup |

Which channels count at all is set in `.env` (`RP_CHANNEL_IDS`,
`EXCLUDED_CHANNEL_IDS`, `LORE_CHANNEL_IDS`, `CANON_CHANNEL_IDS`) and needs a
restart to change.

## Versions and release notes

| Command | Effect |
|---|---|
| `/version` | Shows the current version and its release notes. Anyone can run it; the answer is private. |
| `/version <number>` | Shows the release notes for that version. The box offers the versions on record as you type. |
| `/add-version <number> [notes]` | Owner only. Records a version, which becomes the current one, and posts it with its release notes in the status channel. |

A version number is any text up to 40 characters: `1.2`, `2026-11`, `beta 3`.
A leading "v" does not matter when looking one up.

For release notes of several lines, leave `notes` empty: a box opens to type
them in, up to 1,800 characters. Notes given on the command line are a single
line, where a typed `\n` starts a new line.

Running `/add-version` with a number already on record replaces that
version's notes, with the box showing the old ones to edit. It keeps its
place in the history, so correcting an old version does not make it the
current one. A correction is not posted again; only a new version is.

The bot does not work its version out from the code. The current version is
whichever one was recorded last, so record one after updating.

## Where its status lines go

Set `STATUS_CHANNEL_ID` in `.env` to a channel kept for the bot. The lines it
posts on its own (a big read finished, a rebuild finished, a notes review
finished, a new version recorded) go there, and it never roleplays or learns in that channel. Without
one, those lines go to the first roleplay channel. The bot needs View Channel
and Send Messages there; the start-up log says whether it can reach it.

## If something looks wrong

| What you see | What to do |
|---|---|
| A warning at start that the model writes slower than expected | Something else was using the graphics card when the model loaded. Close it and restart the bot; a bad load stays slow until restart. |
| "The bot is not a member of the server" | It was removed, or `GUILD_ID` is wrong. The log prints an invite link with the right permissions. |
| "Configuration problem: …" and the bot exits | A channel list in `.env` has something that is not a numeric ID. The message names the setting. |
| A roleplay channel "is missing permissions" | Give the bot's role the permissions named in the message for that channel. |
| Replies are slow to start during a long read | Expected to a degree: a reply interrupts the batch in progress, but the model still has to read the scene. It should begin within seconds, not minutes. |
| The PC becomes unresponsive when the model loads | Too much of the model is on the graphics card. Lower `gpu_layers` in `settings.local.toml`. Do not use `"auto"` on a card that also drives the display without `extra_args = ["-fitt", "2048"]`. |
| A character has two sheets | `/notes merge` the duplicate into the one to keep. |
| A note is on the wrong sheet, or wrong | `/notes move` or `/notes remove`. |
| Notes look generally off after changing descriptions | `/notes rebuild`. |
