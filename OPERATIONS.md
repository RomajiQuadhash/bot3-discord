# Operating the bot

For whoever runs the bot on their PC: starting it, stopping it, keeping its
notes current, and where its files are.

What the bot does in Discord and what every command does is in
[COMMANDS.md](COMMANDS.md), which is written for everyone on the server and
is the page `/help` links to. Setup from scratch is in
[README.md](README.md). Updating the code, changing the model, and where
things are in the code are in [DEVELOPMENT.md](DEVELOPMENT.md).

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

While it runs, the bot asks Windows not to put the PC to sleep for being
idle, because a sleeping PC means an offline bot. The start-up log says so.
No power setting is changed: the screen can still turn off, sleeping the PC
yourself still works, and the usual sleep timer applies again as soon as the
bot stops. To let the PC sleep on its timer even with the bot running, set
`host.keep_awake = false` in `settings.local.toml`.

## Stop safely

Any of these is a clean stop:

- Press **Ctrl+C once** in the bot's window and wait for "The bot has stopped."
- Run **`/shutdown`** in Discord (owner only). Use this when you are not at
  the PC.
- Double-click **`stop.bat`** in the project folder. Use this from a script,
  or when the bot's window is not to hand.
- Close the bot's window, log off, or shut the PC down. Windows gives the bot
  a few seconds, which is enough.

The bot saves its place after every batch of messages, so stopping never
loses anything already read. At most, the batch in progress (a minute or two
of work) is done again next time. The model server stops with the bot. The
log ends with `The bot has stopped cleanly`.

Ending the process from Task Manager is not a clean stop. Nothing is lost,
and the model server is still stopped automatically, but see the next
section for what it does to the bot's status. The one thing a hard kill can
interrupt is a file being written at that instant. Sheets are copied to
`_superseded/` before every bulk change, so that is recoverable.

If the bot is stopped while a queued job (see "Edited or deleted messages"
below) is running, the job carries on the next time the bot finishes a read.
A rebuild keeps a record of the channels it has finished and does not redo
them.

## Online and offline in Discord

The bot shows as online only while it can answer:

- After any clean stop it shows as offline at once.
- If the PC is put to sleep, it shows as offline just before, and as online
  again when the PC wakes and the connection is back.
- If the process is ended from Task Manager, or the PC loses power or its
  network, the bot has no chance to say so. Discord goes on showing it as
  online until it notices the silence, which can take a minute or more.

So a bot that looks online but does not answer has most likely been cut off
abruptly a moment ago, or is busy: check the window or `logs/bot.log`.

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
"Canon notes" sections of every sheet. It posts a line in the status channel
when it has finished.

A rebuild keeps roleplay notes, your own notes and anything removed with
`/notes remove`. It overwrites hand edits made *inside* the two canon
sections, because those are regenerated from the channels.

### Checking everything again: the full rebuild

`/notes rebuild everything: True` reads the roleplay channels again too, not
only the descriptions. Use it when what counts as roleplay has changed (a
channel excluded, a rule added, species marked) or when notes have been
moved about and you want them checked against the server.

- Each roleplay channel is read from the earliest message notes were ever
  taken from. A channel never read before gets the usual recent stretch.
- Everything the bot gathered is replaced: descriptions, canon notes and
  notes seen in roleplay, on characters, species and worlds alike. Notes
  from a channel that is no longer read are gone afterwards.
- Kept as they are: your own notes, and the list of notes you removed, which
  are not filed again.
- It takes many hours. The new notes are built aside and swapped in at the
  end, so replies meanwhile use the old notes, whole. Routine reads wait
  until it is done. A restart carries on from the last finished batch.
- It posts in the status channel when it starts, after a restart, and when
  it has finished. `/status` shows how far it has got.
- It sends you, the owner, a direct message every 10% of the way. Set
  `owner_progress_percent` under `[collate]` to change the step, or to 0
  for no messages, which suits a fast machine.

### A new version of the code, or a different model

Both need a restart and are covered in [DEVELOPMENT.md](DEVELOPMENT.md).
After updating, record the new version with `/add-version` so that
`/version` reports it.

### A short run on a hosted model, with note taking off

To try the hosted fallback without changing `settings.toml`, and without
sending it the channels the bot reads for its notes, add this to
`settings.local.toml` and restart:

```toml
[llm]
backend = "deepseek"

[collate]
enabled = false
```

With `collate.enabled = false` the bot reads nothing for its notes, on a
timer or when asked, and starts no rebuild; `/status` says so. Replies go
on from the notes it has, so a reply still sends the scene and the
characters' notes to the hosted model. Take the lines out and restart to go
back: the next read picks up everything posted in between.

If the account has no credit, each reply fails and the log says
`DeepSeek returned 402`. A `401` means the key in `.env` is wrong.

## Its notes, on disk

The notes are plain Markdown in the docs folder and you can edit them in any
editor. But a note deleted by hand can come back the next time its source is
read or rebuilt. Corrections made with the `/notes` commands are remembered,
so prefer those; they are described in [COMMANDS.md](COMMANDS.md).

Two places in the docs folder are worth knowing when checking what changed:
`tidy-report.md` lists every note the bot itself moved or removed during a
clean-up, and `_superseded/` holds copies of the sheets from before each bulk
change, along with sheets set aside by a merge. The files that record
corrections are listed in [DEVELOPMENT.md](DEVELOPMENT.md).

Player tags on names ("Rook (pat)") are ignored when filing notes. On a
server where two different characters share a name and the tag is what tells
them apart, turn this off with `collate.ignore_name_tags = false`.

A name joined with "and", "&" or "+", such as "Ada and Bram", is taken to be
several characters. Notes reported under it are filed on each character's
own sheet: a note goes to whoever it names, and to all of them when it names
none. A sheet already on file under such a name is taken apart the same way
at the next check for new messages, after a backup, and the old sheet is set
aside in `_superseded/`. If a name like that is one character on your
server, list it in `collate.joint_names` and it is left whole. Names where a
piece is not a name of its own, such as "Beauty and the Beast", are left
whole without being listed.

## Rules for particular channels

`channel-rules.toml` in the docs folder states conventions the bot cannot
guess, by channel name: that every character named in a channel is an
alternate version (`character_prefix`), that a channel is setting lore only
(`only = "world"`), which world it belongs to (`world`), that what it holds
is restricted (`restricted = true`, see "Restricted notes" below), or that
it should not be read (`skip = true`). The file explains each setting.

A rule can be named after a channel, a thread or a whole channel group.
Capitals, spaces, punctuation and emoji in the name do not matter. If a rule
matches nothing the bot reads, it says so in the log and tries again at each
later read, so a misspelt name is easy to spot and fix.

No restart is needed. After its next routine read the bot re-reads just the
channels whose rule changed and refiles their notes.

A rule can also say that a name means one individual in that place:

```toml
["World +1"]
names = { Ditto = "God Ditto" }
```

In that channel group "Ditto" is then filed under the character "God
Ditto", though elsewhere Ditto is a species. The model is told so when it
reads there. Signs count in a group's name: "World +1" and "World -1" are
different.

## Restricted notes

For material that should not be used everywhere. Three things decide it, and
none of them needs anything specific to your server in the code.

**What is restricted.** A channel rule with `restricted = true` marks
everything the bot learns from that channel or thread. Named after a channel
group, the rule makes a whole world restricted:

```toml
["Name of the channel group"]
restricted = true
```

Turning the setting on or off needs no re-read. At its next check the bot
marks, or unmarks, the notes it already has from those channels, using its
record of where each note came from, and moves a character's word-for-word
description into or out of a "Restricted description" section. A note
learned from both a restricted and an unrestricted place stays unmarked, and
marks set by hand are left alone. Single notes are marked with
`/notes restrict`. In the sheets a restricted note starts with
`(restricted)`.

**Letting the model do the marking.** Channel rules only help when such
material sits in channels of its own. With `content.mark_with_model = true`
in `settings.local.toml`, the bot's own model reads its notes and marks what
it judges restricted, and moves a description that contains any to the
restricted section. `content.restricted_means` is the sentence that tells it
what counts.

- The first pass covers every note on file. It runs in the background after
  the next check for new messages and takes a long while (roughly as long as
  a notes review); replies still go first. `/status` shows how far it has
  got, and it carries on where it stopped if the bot is restarted.
- After that, only what each read adds is judged.
- Each note is judged once. A mark you lift by hand is not put back, and the
  owner's own notes are never judged.
- A description is also held back whenever a note taken from it is
  restricted, however that note came to be marked, and put back when none
  is. The model judges a long description less reliably than a single note.
- It will get some wrong in both directions. Every mark it sets is listed in
  `tidy-report.md`, and `/notes restrict` sets or lifts a mark.

**Where restricted notes may be used.** `content.allow_restricted_in` in
`settings.local.toml` lists the kinds of place: `"age_restricted"` (channels
Discord marks age-restricted, and their threads), `"threads"`, `"dms"`. The
default is age-restricted channels only. For threads and direct messages
only:

```toml
[content]
allow_restricted_in = ["threads", "dms"]
```

This needs a restart. `"dms"` matters only when roleplay in direct messages
is turned on (see "Roleplay in direct messages" below). A direct message has
no moderator and no `/rp content`, so think about who can reach the bot
there before allowing restricted notes in them.

**One channel at a time.** `/rp content` in Discord lifts the restriction
for a channel or thread, enforces it there, or goes back to the setting
above. It takes effect at once, and works in any channel: `/discuss` follows
it wherever it is run, the status channel included. `/rp status` and
`/status` both say what applies in the channel they are run in.

Where restricted notes are left out, the model is also asked to keep the
scene, or the `/discuss` answer, suitable for a general audience. That is a request to a language
model, not a guarantee; `content.general_audience_elsewhere = false` turns
it off.

Notes the bot merged into one when a section grew long lose the record of
where they came from, so a rule changed later may miss them. `/notes show`
and `/notes restrict` cover those.

## Roleplay in direct messages

Off by default. To turn it on, in `settings.local.toml`:

```toml
[dm]
enabled = true
```

and restart. The bot then answers people who message it directly.

- **Who:** any member of your server. To limit it to particular people, list
  their user IDs in `.env` as `DM_ALLOWED_IDS`, separated by commas; then
  only they get an answer. Anyone else is told once that it is not set up
  for them, and nothing more.
- **What the bot knows there:** the same notes as on the server, with no
  world set. Restricted notes are used only if `"dms"` is in
  `content.allow_restricted_in`.
- **What it keeps:** nothing. Direct messages are never read into the notes.
  The output file records that a reply was written, with its timings, but
  not the text.
- **Cost:** the bot writes one reply at a time. Private scenes queue with
  the server's.

**Commands there.** The bot's slash commands are registered with Discord
once, for its server and for direct messages with it, and not for group
chats or for anyone's own account. In a direct message:

- `/rp start`, `world`, `pin`, `unpin`, `reserve`, `release`, `length`,
  `style`, `status` and `characters` work, each on that private scene only,
  and need no permission: the scene is the person's own. `/help` and
  `/version` work too, and the owner's `/status`, `/add-version` and
  `/shutdown`.
- `/discuss`, `/correct`, `/collate`, `/guide` and everything under `/notes`
  answer that they must be done on the server, whoever runs them.
- `/rp respond` and `/rp content` say there is nothing to set. Nothing done
  in a direct message can change the content setting: that stays the
  owner's decision.
- `/reveal` and the "Show everyone" button are not offered.

Before any command runs, the bot checks the same thing it checks before
answering a message: in a direct message, that direct messages are turned
on and the person is a member of the server or on `DM_ALLOWED_IDS`. Anyone
else is told privately that it is not set up for them. A command arriving
from any other server is refused. The owner is always let through.

The typed commands still work alongside (`!start`, `!world`, `!pin`,
`!unpin`, `!reserve`, `!release`, `!length`, `!style`, `!status`, `!help`).
`dm.command_prefix` changes the `!`, and leaving it empty turns them off.

After an update that adds or changes a command, Discord can take a few
minutes to show it; restarting the Discord app (Ctrl+R) fetches the list
again. The bot's log says at start-up how many commands it registered and
which are offered in direct messages.

## Scenes, and stepping out of character

Two settings under `[rp]` decide what the bot treats as the scene. Both
work in channels and in direct messages.

**`scene_break`** (`-|-`). A message that begins with it starts a new scene.
The bot reads the recent messages back only as far as that message, so
nothing from the earlier scene reaches the model. The rest of the message,
if there is any, opens the new scene.

**`rp_toggle`** (`---`). A message that begins with it switches the channel
between roleplay and out-of-character talk. While a channel is out of
character the bot says nothing there. The message that switches back also
starts a new scene, like a scene break. The switch is remembered across
restarts, with the channel's other settings. If a `---` is posted while the
bot is off, the bot does not see it and will be out of step: `/rp status`
shows which way round it is, and one more `---` puts it right.

Setting either marker to an empty string turns that feature off.

`/rp start` (and `!start` in a direct message) does the same job as a scene
break without relying on a marker: it records where the new scene begins
and what its opening was, with the channel's settings, puts the channel
back in character, and turns replies on if a moderator runs it where they
were off.

A single message is out of character, and gets no reply, if it starts with
`((`, `[[`, `//` or `ooc`, or sits wholly inside one pair of brackets.

**What this means for the notes.** Out-of-character talk in roleplay
channels is not learned from: marked messages, and everything between a
`---` that pauses and the one that resumes. Note-taking also makes one guess
that replies never make. `collate.ooc_run` (3) messages in a row that read
as chat, meaning each has a link, a mention or chat shorthand and no action,
quoted speech or character name, are left out as chatter. A wrong guess
there costs a note or two; in a live scene it would make the bot go quiet
for no visible reason, which is why replies do not use it. `0` turns the
guess off. Description channels are read in full, whatever they contain.

Notes taken before this was added are not revisited.

## Where the characters' notes go in the prompt

There are two layouts, chosen with `sheets` under `[rp]`.

`"prefix"`, the layout before 1.0, puts the sheets of everyone in the scene in the
system prompt: the speaker's at `sheet_chars`, the others at
`other_sheet_chars`. A model server keeps what it has already read and only
reads what is new, but only while everything before the new part is
unchanged. Each time the speaker changes or someone joins, the sheets
change, and the scene is read again from there. (llama-server keeps the last
few prompts it was given and goes back to one a new request continues, so a
scene that alternates between two speakers is not read afresh each time,
only on each speaker's first turn. A hosted model's cached prefix has no
such memory.)

`"stream"` is the default. The system prompt names no character. A character's
notes are placed in the scene, once, in front of the message at which they
came in, and stay there exactly as they were, even if a note is taken on
them meanwhile. The last line of each turn says who is the bot's to voice.
A reply then only adds to what the model has read.

- Every character gets the same room, so nothing depends on guessing who
  will speak.
- The notes placed are a summary of the whole sheet (the description and
  what was only seen in roleplay included, which the loose style otherwise
  leaves out; the owner's notes outrank the rest), at most
  `stream_summary_words` words, made by the model once and kept in
  `state/sheet-summaries.json` until the sheet changes. A summary that names
  anything the sheet does not is thrown away, and the sheet is cut to
  `stream_sheet_chars` instead. A sheet already that short is given whole.
- A fast model (`stream_summary_inline_tps`) makes a missing summary on the
  spot. A slow one makes them ahead of need: after each routine read, in the
  idle time, the bot writes the short version of every long sheet that has
  none or has changed, giving way to replies as note taking does. `/status`
  shows it while it runs. A sheet that changes and is needed before then is
  cut to size for that scene.
- Most sheets are short enough to be given whole, and get no summary.
- Old messages are let go `stream_block` at a time, not one per reply, so
  the scene starts at the same message for several replies running.
- What was placed in each channel's scene is in `state/scene-streams.json`.

What still makes the model read everything again: a block of old messages
being let go, and a change to the directions or the players. An autoplay
scene is written from two prompts, one for each side; llama-server keeps
both and goes back and forth between them, so only the first post of each
side is read in full.

To go back to the old layout, set it in `settings.local.toml` and restart:

```toml
[rp]
sheets = "prefix"
```

The bench plays each made-up scene both ways with
`python bench/run_bench.py --sheets both`.

## Testing how it writes

The note checks say whether the notes are right. These are for the other
half: whether the writing is any good.

- **`/rp propose <setup>`** has the bot open a scene. Say who is there,
  where, what is going on and who you will play; it writes the first post.
  The setup stays in force as a direction for the whole scene. "I will play
  Rook" in the setup keeps Rook for you, as `/rp reserve` would.
- **Another try.** React to the bot's latest reply with 🔄 or 🔃 and it
  writes that reply again, in place of what it said. Only the latest reply
  can be redone. On the server the reaction is taken off when it is done, so
  the same click asks again; in a direct message Discord does not let the
  bot remove it, so take it off and put it back. `regenerate = false` in
  `[rp]` turns this off.

  Every reply written again is recorded in `output/rp_regenerated.md` in
  the docs folder, for a later look at what gets redone and why. Each
  entry has the three messages before the reply, the reply that was
  replaced, the one written instead, and what differs: whether the speaker
  changed, the length of each, and how much of the wording is new. If the
  notes on a character in the scene changed between the two tries, or in
  the day before, the entry says so, because then the notes and not the
  writing may have been at fault. From a direct message only your own
  scenes are kept in words; for anyone else's, only that it happened and
  the figures. `record_regenerated = false` in `[rp]` turns the record off.
- **`/conclude [feedback]`** ends the scene and keeps what you said of the
  writing. Leave the feedback out and a box opens for it. Each piece of
  feedback is added to `output/rp_feedback.md` in the docs folder, headed
  with the model, the play style, the length setting and how many posts the
  scene had, so feedback on two models can be set side by side. The scene's
  own text is not copied there. Anyone in a scene can conclude it, as
  anyone can start one.
- **`/rp autoplay <messages> [starter] [player]`**, in a direct message,
  has the bot write both sides of a scene: its own, exactly as it would
  write in any scene, and a player's. The starter is the player's first
  post. A starter written from Wren's point of view makes Wren the
  player's, so the bot's side answers as someone else, and the post after
  is Wren again. Where the starter does not show whose view it is from, or
  describes several characters, say who with `player`. The count is of
  posts on both sides. Then it stops and offers **Continue** and **Conclude
  with feedback**. Send a message of your own at any time and it stops and
  you have the player's side. With `setup` in place of a starter you only
  describe the scene, and the bot writes the opening too, as `/rp propose`
  does: that tests the whole of it with nothing written by you. Given both,
  the starter opens the scene and the setup stays as a direction. Leave
  both out and a box opens for them, which takes several lines; where a
  scene is already there, sending the box empty carries it on. The bot's own posts are written by the same code as any
  reply, so what you see is what a real scene would get; the player's posts
  are the model's guess at a partner.
  It is yours alone unless `autoplay = "everyone"` in `[rp]`, because it
  keeps the model busy: at the local model's speed, ten posts is a quarter
  of an hour or more. `autoplay_max_messages` caps one run.

Replies in a direct message are not written to `output/rp_output.md`,
autoplay included: only that a reply was made, and its timings.

## Rebuilding the notes from the command line

`/notes rebuild` and `/notes sample` can also be asked for from outside
Discord, with one thing the commands cannot do: name a model server to
take the notes for that one job. Run it from the repository folder while
the bot is running:

```
.venv\Scripts\python tools\rebuild_notes.py descriptions
.venv\Scripts\python tools\rebuild_notes.py everything
.venv\Scripts\python tools\rebuild_notes.py sample --where "a channel" --limit 200 --label trial
```

- **The tool only asks.** It leaves a request in `state/` in the docs
  folder. The bot, which is the one thing that reads the server, picks it
  up within a few seconds and does the work, exactly as the command would.
  If the bot is not running, the request waits until it is.
- **`--url` and `--model`** name a chat-completions server to take the
  notes for this job. Nothing in `settings.toml` changes, and the bot
  goes back to its usual note-taker when the job is done. This is the way
  to rebuild with a larger model on a rented machine, or to take the same
  sample with two models and compare. A key is read by the bot from
  `NOTES_LLM_API_KEY` in `.env`.
- **Taking notes sends the model everything the bot reads.** A server
  that is not on this machine or network has to be allowed for the job
  with `--send-outside`.
- **`--same-machine`** says the server at `--url` is on this PC, so notes
  and replies must take turns. Without it the bot assumes another machine
  is doing the work and keeps the local model free for replies.
- **`--wait`** stays until the job is done and prints how it went.
  `--show` prints the request on file and its state. `--cancel` withdraws
  one the bot has not started. `/status` in Discord shows progress.
- One request at a time. A job cut short by a restart carries on from its
  last finished batch, with the same model.

## Summing up the corrections

The bot keeps three records of being corrected: each reply written again
(`output/rp_regenerated.md`), each verdict in `/notes check`
(`state/checks.jsonl`), and each note removed or reworded by hand
(`state/rejected.jsonl`). A script adds them up. It is run by hand, outside
Discord, from the repository folder:

```
.venv\Scripts\python tools\summarize_corrections.py
```

That writes `output/corrections-summary.md` in the docs folder: how many
replies were redone, for whom, on which model and play style, how often
the notes may have been at fault; the verdicts on notes and which sheets
fare worst; and what was removed or reworded. It only counts. It needs no
model, the bot need not be running, and it sends nothing anywhere.

Add `--write` and a model reads the records and says in words what keeps
going wrong, once for the replies and once for the notes:

- With nothing else, it asks the bot's own model server on this machine,
  so the bot must be running. The small model the bot plays with is not
  good at this.
- `--url` points it at any chat-completions server, with `--model` if the
  server needs a name. This is the reason the summary is a script and not
  a command: a larger model, on a rented machine or a service, does it
  far better.
- The records hold what people wrote on the server. A server that is not
  on this machine or network has to be asked for with `--send-outside`,
  and `--no-context` leaves other people's messages out of what is sent
  (the bot's own replies still go). A key is read from `SUMMARY_API_KEY`
  in `.env`.
- `--since 2026-12-01` covers only what happened from that date.

What the model writes is headed as a model's reading, to be checked
against the records. The counts above it are exact.

## A model of its own for the notes

Writing replies and taking notes are different jobs. A model tuned for
roleplay writes good replies and takes untidy notes, and reading a whole
server is slow on a small card. The notes can be given to a second
`llama-server`, with a larger or more careful model, while replies stay on
the first:

```toml
# settings.local.toml
[notes_llm]
url = "http://127.0.0.1:8178"
model = "the name to show in /status"
```

With `url` empty, which is the default, one model does both jobs.

Everything the bot reads from the server is sent to that address, so it
should be a `llama-server` you started yourself, with weights you put there.
A rented GPU machine is fine on those terms: nothing is trained, because the
only program that sees the messages is the server you ran. A hosted model
service is a different thing, and this setting is not meant for one.

- **Reaching another machine.** `llama-server` speaks plain http. Forward a
  port over SSH (`ssh -N -L 8178:127.0.0.1:8080 user@machine`) and give the
  bot the local end, as above. The bot warns at start-up if the address is
  on another machine and is not https.
- **A key.** Start the server with `--api-key` and put the same key in
  `.env` as `NOTES_LLM_API_KEY`. It is never written to the log.
- **Nothing left behind.** Start the server without prompt logging, and
  delete the machine when you are done with it.
- **Taking turns.** Notes taken on another machine do not wait for replies,
  and Folding@home keeps running. If the second server is on this PC, set
  `same_machine = true`: note-taking then gives way to replies as it does
  with one model.
- **If the server is unreachable**, the read fails with an error in the log
  and is tried again at the next check. Replies are not affected.

`/status` names the note-taking model when there is one. After changing the
model, `/notes rebuild everything: True` takes all the notes again with it.

### How good are the notes? Checking by sample

There are far too many notes to read. `/notes check` shows one picked at
random, and you say whether it is right. Fifty verdicts tell you about all
of them.

- **What you see.** The note, whose sheet it is on, whether it came from
  the descriptions or from roleplay, and the channel it was taken from. If
  the channel still has that name there is a link to the first of the
  messages it was read from. A note reworded when duplicates were merged
  has no source on record, and says so.
- **The verdicts.** *Right*. *Wrong: remove it* takes the note off the
  sheet for good, as `/notes remove` does, and `/notes undo` puts it back.
  *True, wrong sheet* leaves it where it is for you to move. *Incomplete*
  is for a note that is true as far as it goes but leaves out what
  matters ("Wren believes in the old gods" of which nothing is said); it
  stays as it is and counts as not right. *Not sure* counts neither way.
- **Complete it** is *Incomplete* with the cure. A box opens holding the
  note as it stands. Fill in what is missing and send it: your wording
  replaces the note, as `/notes edit` would, and `/notes undo` brings the
  old one back. Close the box, or send it unchanged, and you are back at
  the buttons with no verdict kept.
- **Every note has the same chance** of coming up, and none comes up
  twice. That is what makes the result fair: do not skip the dull ones.
- **The result.** `/notes check action: results` gives the share not
  right, and the range the true share very likely lies in. After 30 checks
  the range is still wide; 50 gives a fair idea and 100 a good one. It also
  splits the count by descriptions and roleplay, which shows where the
  note-taker is weaker.
- **After a rebuild or a new model**, `/notes check action: start over`
  begins a new count. The old verdicts are kept in `state/`, not deleted.
- **One sheet.** `/notes check name: <a character>` draws only from that
  sheet, for going through one character's notes. Those verdicts count
  towards the overall figure too, so for a fair overall estimate use the
  command without a name.

To compare two models, run a check after each has taken the notes and set
the two results side by side.

**Letting other people help.** You cannot judge notes on characters that
are not yours. Make a role on the server, give it to the people you trust
with this, and name it in `settings.local.toml`:

```toml
[notes]
check_role = "the role's name"
```

Restart the bot. People with the role can use `/notes check`, with a name
or without, and see the results. They get nothing else under `/notes`.

- Ask them to give a name, `/notes check name: <their character>`, so that
  what comes up is something they can judge. On anything else, *Not sure*
  is the honest answer and counts neither way.
- They can remove a note they judge wrong. Each verdict is kept with who
  gave it, and `/notes removed` and `/notes restore` bring a note back.
- They are never shown a restricted note. Those stay with the moderators.
- Only a moderator can start the count over.
- Their verdicts and yours go into the one estimate.

### Long notes

Now and then the note-taker hands back a whole paragraph as one note. A
note longer than `split_notes_over` characters (in `[collate]`; 250 to
begin with, and a typical note is under 100) is sent back to the model to
be split into one note per fact.

- The split is kept only if nothing was lost and nothing added. If the
  model's answer fails that test, the note stays as it was.
- New notes are split as they are taken. Long notes already on file are
  split once, after the next read of the server. The sheets are copied to
  `_superseded/` first and every split is listed in `tidy-report.md`.
- Your own notes are never touched. `0` turns splitting off.

### Comparing two note-takers on a sample

Before a model takes all the notes, it can take a few into a folder of its
own, where they can be read beside another model's.

1. `/notes sample where: <a channel group> limit: 200 label: current`
   with the model in use now.
2. Point `[notes_llm]` at the other model and restart the bot.
3. The same command again with another label, such as the model's name.
4. Compare `samples/current` and `samples/<the other label>` in the docs
   folder: the same sheets, taken from the same messages. `summary.txt` in
   each says which model took them, how many messages were read, how many
   notes and sheets came of it, and how long the model spent.

What to know about a sample:

- **It changes nothing else.** The bot's notes are not touched, and no
  message counts as read because a sample read it.
- **It starts with no notes.** The folder is given the names of the species
  and the lists of which names are people or words of the setting, so notes
  are filed as they would be for real. Every note in it was taken by the
  model in use, with nothing on file to lean on.
- **What is read.** Description channels first, then roleplay, oldest
  first, until the limit. `where` narrows it to the channels, forums or
  channel groups named. One world's channel group is a good sample: the
  same names keep coming back, which is where a careless note-taker goes
  wrong. If that world's descriptions are kept in a channel outside the
  group, name that channel as well.
- **It is slow in the same way a read is.** `/status` shows how far along
  it is. A restart carries on from the last finished batch. Routine reads
  wait until it is done.
- **A label is used once.** A finished sample keeps its folder; delete the
  folder by hand to use the name again.

## Folding@home in the idle time

With `folding.enabled = true` in `settings.local.toml`, the bot lets a
Folding@home client on the same PC use the processor whenever the model is
not in use. The model stays loaded; nothing is unloaded to make room.

- It pauses folding just before it uses the model, for a reply, a question
  or note-taking, and resumes it after the model has been idle for
  `folding.resume_after_seconds` (two minutes unless changed).
- It leaves folding paused when it stops, and starts each run paused.
- It only sends "pause" and "unpause" to the client's local command port. It
  changes none of the client's settings. The client must be version 7 and
  already running.
- If the client is not running, the log says so once and the bot carries on.
- Use a CPU slot only. A GPU slot would compete with the model for the
  graphics card's memory.

The log has a line each time folding is paused or resumed.

## Species

Some names on a server are not anybody's name: they are what some characters
are. The bot cannot tell "Marsh Hound" the kind of animal from a character
called that, so a moderator says so, with `/notes kind <name> species`.
`/notes species` lists the ones marked and suggests others, from how the
notes use each name.

Once a sheet is marked as a species:

- It is never chosen as the speaker and is left out of `/rp characters`.
- When the kind is named in a scene, or on the sheet of someone in the
  scene, its notes are given to the model as notes on a kind, not on an
  individual. `rp.max_species` and `rp.species_chars` set how many and how
  much; the `freeform` style leaves them out.
- Naming the kind in a channel still draws a reply, as naming a character
  does, but the model picks who answers: one of that kind with no name of
  their own, or a character in the scene.
- New notes about a named character of that kind go to that character. A
  name that merely contains the species' name, such as "Moss the Marsh
  Hound", is no longer filed on the species' sheet.
- When reading messages that name the kind, the model is told it is a kind
  and not a character.

### Finding species in bulk

`/notes species find` has the model read every world and character sheet
and list what looks like a species: kinds invented for the setting, and
kinds from published games, shows and books. On slow hardware this takes
up to an hour. It gives way to roleplay replies, and a restart carries on
from where it stopped. It changes nothing. When it has finished it posts a
line and leaves `species-candidates.txt` in the docs folder:

    Marsh Hound    # in 5 files
    Pikachu    # in 2 files; HAS A SHEET, which would stop being played as a character

Open the file in any editor and delete the lines that are not a species.
The model errs on the side of listing too much: expect places, titles and
some individuals among them. Lines marked `HAS A SHEET` deserve a second
look, because a character who is simply called by their species' name
would stop being played. You can add lines of your own. Anything after a
`#` is ignored.

Two more things can be said in the file:

    Marsh Hound = Mire Dog
    word: gullwise

The first says the two names are one species, kept under the first name.
The other name's sheet, if it has one, is folded in, and either name means
that species from then on, in notes and in scenes. The second is for a name
that is neither a species nor a character, such as a piece of slang that
ended up with a character sheet: the sheet is set aside, its notes go to
the notes of the world it names (or of the setting as a whole), and nothing
is filed as a character under that name again. `/notes kind <name> word`
does the same for one name.

A name that turns out to be a character needs nothing: delete its line.

Then run `/notes species apply`. It uses no model:

- Every name left in the file is marked as a species.
- A note on a species' own sheet that opens with a named character's name
  is moved to that character.
- The sheets are backed up first, and each move is listed in
  `tidy-report.md`.

Notes already in a world's notes or on a character's sheet are left where
they are, even when they mention a species. What such a note is really
about cannot be told from its wording: a god, a person and a kind of
creature can share a name. A species' sheet fills from the sources instead.
Once the species are marked, the model is told which names are kinds
whenever it reads messages that use them, so `/notes rebuild` re-reads the
descriptions with that knowledge and files what is said of a kind under
it. A note filed under a species says which world it holds in.

Applying a list only ever adds species. To take one back, use
`/notes kind <name> character`.

A name can be marked before the bot has a sheet for it. Nothing is played
under that name, and if the bot later learns something about the whole kind,
the sheet it files that on is a species from the start.

Species are kept in their own folder, `species/`, beside `characters/`. A
sheet there is a species; moving a file between the two folders is all that
marking does. A species the bot knows by name alone has a file with only
its title, which is enough to stop a character being made of it. Every
`/notes` command works on a species by its plain name, or as
`species: Name` where a character has the same name.

A character whose name contains a species' name, such as "Marsh Hound
Moss", brings that species' notes with them into a scene.

## People are not characters

The bot reads who posts, and a message's poster is not its subject. Even so,
the model sometimes reports what a person's characters do under the
person's own name, and a sheet appears under a Discord handle. Such a sheet
is never played, but it can still be drawn on by `/discuss`, and it is
information about a real person's account that should not be on file.

`/notes kind <name> person` deals with one:

- The sheet is set aside in `_superseded/`, with its notes. They are not
  moved to any character, because it cannot be told whose each one was.
  Open the file to move anything worth keeping by hand, with `/notes add`.
- The name goes in `state/people.json`. Nothing is filed under it again,
  from descriptions or from roleplay, and when the model reads messages by
  or about that person it is told the name is a person's.
- `/notes species` lists the names marked this way.

Setting a sheet aside does not erase it: the file stays in `_superseded/`,
and so do the copies in earlier backups there. Delete those by hand if the
information should not exist at all.

A name that is both a person's and a character's goes in `rp.shared_names`
instead, and is left alone.

## How freely it plays

`rp.style` in `settings.toml` sets how closely the bot keeps to its notes
wherever a channel has not chosen for itself with `/rp style`:

| Style | What the model is given | What it is told |
|---|---|---|
| `strict` | The speaker's full sheet, short sheets for the rest, the world's notes | The notes are true |
| `loose` (the default) | The owner's notes and the notes drawn from descriptions, cut short; less of the world's notes | The notes are background; the scene comes first |
| `freeform` | Names and the premise only | Improvise, and stay consistent within the scene |

The looser styles send a smaller prompt, which on slow hardware is the
larger part of the wait for a reply. `rp.loose_sheet_chars`,
`rp.loose_other_chars` and `rp.loose_world_chars` set the sizes for `loose`.

`rp.read_ooc` (on by default) has the bot read out-of-character lines for
instructions: who may play whom, and directions for the scene. It is pattern
matching, with no model call, and it answers in small print whenever it
acts. Turn it off if it misreads your server's chatter.

The bot never plays a name that belongs to a person on the server. It knows
those names from reading the server (`state/players.json` in the docs
folder), and roleplay adds no notes under them. A sheet that already exists
under such a name is left on disk and set aside; `/rp characters` lists
them. If a name is both a person's and a character the bot should play, add
it to `rp.shared_names`.

## Watching a long read

- **`/status`** in Discord (owner only) says what the bot is doing right
  now, from anywhere: the job in hand and how far along it is, what is
  queued behind it, and whether anything has gone wrong since it started.
- `progress.html` in the docs folder, opened in a browser on the same PC,
  reloads itself every 30 seconds: how much has been read, and an estimate.
- Every batch also logs a line with the same estimate in the bot's window.

The estimate covers the read only. Queued jobs that follow it (a rebuild, the
notes review) are logged as they go but not included.

## Which channels it uses

Which channels the bot roleplays in, reads, or ignores is set in `.env`
(`RP_CHANNEL_IDS`, `LORE_CHANNEL_IDS`, `CANON_CHANNEL_IDS`,
`EXCLUDED_CHANNEL_IDS`) and needs a restart to change. The README explains
each. How it behaves inside a roleplay channel is set from Discord with the
`/rp` commands.

Set `STATUS_CHANNEL_ID` in `.env` to a channel kept for the bot. The lines it
posts on its own (a big read finished, a rebuild finished, a notes review
finished, a new version recorded) go there, and it never roleplays or learns
in that channel. Without one, those lines go to the first roleplay channel.
The bot needs View Channel and Send Messages there; the start-up log says
whether it can reach it.

## Who may ask it questions

`/discuss` answers from the bot's notes, and by default anyone on the server
can use it. The notes can draw on channels that not every member can see. If
that matters on your server, set `discuss.who = "moderators"` in
`settings.local.toml` and restart. The same section sets how much of the
notes the model is given and how long an answer may be.

## If something looks wrong

| What you see | What to do |
|---|---|
| The bot went quiet for a while and Remote Desktop would not connect | The PC had gone to sleep. A connection attempt wakes it, but the first few fail while it resumes. Check that `host.keep_awake` is on and that the start-up log has the line about keeping the PC from sleeping. |
| A warning at start that the model writes slower than expected | Something else was using the graphics card when the model loaded. Close it and restart the bot; a bad load stays slow until restart. |
| "The bot is not a member of the server" | It was removed, or `GUILD_ID` is wrong. The log prints an invite link with the right permissions. |
| "Configuration problem: …" and the bot exits | A channel list in `.env` has something that is not a numeric ID. The message names the setting. |
| A roleplay channel "is missing permissions" | Give the bot's role the permissions named in the message for that channel. |
| Replies are slow to start during a long read | Expected to a degree: a reply interrupts the batch in progress, but the model still has to read the scene. It should begin within seconds, not minutes. |
| The PC becomes unresponsive when the model loads | Too much of the model is on the graphics card. Lower `gpu_layers` in `settings.local.toml`. Do not use `"auto"` on a card that also drives the display without `extra_args = ["-fitt", "2048"]`. |
| A character has two sheets | `/notes merge` the duplicate into the one to keep. |
| A note is on the wrong sheet, or wrong | `/notes move` or `/notes remove`. |
| Notes look generally off after changing descriptions | `/notes rebuild`. |
