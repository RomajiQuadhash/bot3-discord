# Using the bot

For everyone on the server: how the bot behaves in roleplay, and what each
command does. `/help` in Discord gives the short version of this page.

Running the bot itself (starting, stopping, its files) is in
[OPERATIONS.md](OPERATIONS.md).

## Roleplaying with it

The bot plays the characters of the world that nobody is playing. Nobody
tells it which one: it reads the recent messages and works it out.

- **To talk to a character, name them.** It answers as whoever was named.
  Mentioning the bot or replying to one of its messages works too.
- **It keeps an exchange going.** Once it has answered you, it carries on
  with you for the next message or two without being named again. Someone
  else's remark in between does not draw a reply.
- **It never plays your character.** Any character a person is playing in
  the scene is off limits, including ones posted through a character proxy.
- **Writing a character makes them yours.** If you write what a character
  does ("Rook walks to the door", `*Rook sighs*`, `Rook: Not today.`), the
  bot takes it that you are playing them, even if it has notes on them. It
  will not speak for them, and answers as someone else in the scene or as a
  narrator. Speaking *to* a character ("Rook, are you there?") is what makes
  the bot answer as them. A character the bot is already voicing in the
  scene stays the bot's.
- **Out-of-character lines are left alone.** A message gets no reply, and is
  kept out of the scene, if it starts with `((`, `[[`, `//` or `ooc`, or if
  the whole message is inside one pair of brackets, `(like this)`.
- **Pause the roleplay with `---`.** A message that begins with `---` switches
  the channel to out-of-character talk: the bot says nothing there, whatever
  is said, until another message begins with `---`. It marks the message
  with a speech bubble when the roleplay pauses and with theatre masks when
  it resumes. Coming back starts a new scene: text after that `---` is its
  first line, and nothing from before the break is carried over.
- **Each reply starts with the speaker's name in bold**, so you can tell who
  is talking when it voices more than one character.
- **A character it has no notes on can still appear.** It improvises from
  the name, the setting and the scene, and may bring in a minor character or
  a narrator when the scene calls for one.
- **Start a scene with `/rp start`.** Give it an opening and the bot answers
  it straight away, choosing who speaks from what the opening says. Leave
  the opening out and the next message in the channel opens the scene, and
  is answered even if it names nobody. Either way the earlier scene is put
  aside and the channel is back in character.
- **Keep a character to yourself with `/rp reserve`.** The bot already stays
  away from a character you are plainly writing, but it has to work that out
  from the scene. `/rp reserve <character>` settles it: the bot will not
  speak or act as that character for the rest of the scene, even if someone
  calls them by name, and a name on its own no longer draws a reply. The
  bot still knows who they are, so its own characters can react to them.
  `/rp release <character>` gives one back, `/rp release` alone gives all of
  them back, and so does a new scene, however it is started.
- **Or just say so, out of character.** The bot reads out-of-character
  lines for plain instructions about who plays whom. `((the bot should not
  play Wren))`, `(bot, hands off Wren)` and `(I'm playing Wren)` keep her
  for the players; `(the bot can play Wren)` gives her back. It answers in
  small print with what it understood, so a wrong guess is easy to spot and
  undo. Said while the roleplay is paused with `---`, it holds for the scene
  that follows. Claiming a character for yourself only works for one the
  bot has notes on; for anyone else, tell the bot not to play them.
- **Direct it, out of character.** Any other out-of-character line that
  mentions the bot (or, in a direct message, any out-of-character line) is
  handed to it as a direction for the scene: `((bot, slow the pace down))`,
  `(bot: she is a robot, not a person)`. The last few are kept, from the
  scene so far and from the pause before it. It does not answer them.
- **It never plays the people here.** A name that belongs to someone on the
  server is not a character to the bot, even if it has notes filed under
  that name, and it is told not to speak to the account names in front of
  your messages. `/rp characters` lists any names it has set aside for this
  reason.
- **How closely it keeps to its notes is a setting.** `/rp status` shows the
  play style of a channel. **strict** treats the notes as true. **loose**
  uses only the short notes and lets the scene and your lead win where they
  disagree. **freeform** gives it names and the setting and has it improvise
  the rest. Whatever the style, a character who shares a name with someone
  from a published work is not that character, and the bot is told so.
- **Start a new scene with `-|-`.** A message that begins with `-|-` tells
  the bot to disregard everything said before it. Whatever follows on the
  same message opens the new scene. Use it when a scene ends, so the old one
  does not bleed into the next. (The server's owner can change both markers.)
- **Replies take a moment.** It runs on a home computer, not a data centre.
  Expect anything from a few seconds to about a minute, and longer for the
  first reply in a scene.

It only roleplays in the channels it has been set up for. `/rp status` says
whether the channel you are in is one of them.

### In a direct message

If the server's owner has turned it on, you can roleplay with the bot
privately by sending it a direct message.

- Every message you send is taken as part of the scene, so there is no need
  to name a character each time. Name one to choose who you are talking to.
- Out-of-character lines work as on the server: brackets around the whole
  message, `((`, `//` or `ooc` for one line, and `---` to pause, then again
  to come back in a new scene.
- A direct message belongs to no world. Any character can be there.
- Nothing you write there is added to the bot's notes, and the text of its
  replies is not kept in its log.
- Some slash commands work there, each for your private scene only. The
  same things can be typed as a message of their own, beginning with `!`:

  | Slash command | Typed | What it does |
  |---|---|---|
  | `/help` | `!help` | Lists these. |
  | `/rp start [opening]` | `!start [opening]` | Starts a new scene. With an opening the bot answers it; without, your next message opens the scene. |
  | `/rp world [name]` | `!world <name>` | Sets the world this private scene is in, so the bot uses that world's notes. With no name it lists the worlds, and `none` clears it. |
  | `/rp pin <character>` | `!pin <character>` | Makes the bot speak as that one character. |
  | `/rp unpin` | `!unpin` | Lets it choose the speaker from the scene again. |
  | `/rp reserve <character>` | `!reserve <character>` | Keeps that character for you: the bot does not play them in this scene. |
  | `/rp release [character]` | `!release [character]` | Gives one back, or all of them with no name. |
  | `/rp length` | `!length <auto, auto-shorter, brief, short, medium, long>` | How long its replies are. |
  | `/rp style` | `!style <strict, loose, freeform, default>` | How closely it keeps to its notes in this private scene. |
  | `/rp status` | `!status` | Shows the setup of this private scene. |
  | `/rp characters`, `/version` | | As on the server. |

  In a direct message the scene is yours, so these need no permission. They
  are answered in small print or privately and are not part of the scene.
  Anything else that happens to start with `!` is taken as roleplay.
- The commands that work on the notes the whole server shares do not run
  there: `/discuss`, `/correct`, `/collate`, `/guide` and everything under
  `/notes` answer that they must be done on the server. `/rp respond` and
  `/rp content` have nothing to set in a direct message, and `/reveal` is not
  offered: there is nobody else to show.
- `-|-` starts a new scene here too.
- The bot writes one reply at a time, for everyone, so a busy server makes
  for a slower private scene and the other way round.

### Restricted notes

Some of what the bot knows can be marked **restricted**: material the server
does not want used everywhere. Restricted notes are only given to the bot in
the places the server allows, such as age-restricted channels, threads or
direct messages, depending on how it is set up. Everywhere else the bot does
not see them at all, and is asked to keep the scene suitable for a general
audience. `/rp status` says which applies in the channel you are in.

The same goes for `/discuss`: an answer draws on restricted notes only where
they are allowed, and elsewhere it is asked to stay suitable for a general
audience. The guide the bot posts never includes them.

Marking is not perfect. A note nobody has marked is used everywhere, so if
the bot brings up something that should have been restricted, tell a
moderator: `/notes restrict` marks it.

## What it knows

The bot reads the server's description channels and its roleplay, and keeps
notes: a sheet for each character and notes on each world. Descriptions count
for more than anything it picked up from roleplay. A sheet can also be for a
species, a kind of creature or people that some characters are; the bot
knows about the kind, but does not play it as though it were one person. Each group of channels is
treated as its own world, and a character is expected to find other worlds
unfamiliar unless their notes say otherwise.

Out-of-character talk in roleplay channels is not taken into its notes:
lines marked as out of character, anything said while a channel is paused
with `---`, and stretches of plain chatter.

It checks for new messages about every half hour. It does not notice a
message that was edited or deleted afterwards; a moderator can make it read
the descriptions again with `/notes rebuild`.

To see what it has understood, ask it. `/discuss` takes a question in plain
words and answers out of character from its notes, and says so when the
notes do not cover something. `/rp characters` lists who it has notes on.

If it has something wrong about your character, tell a moderator. They can
see and correct its notes with the `/notes` commands below.

## Commands for everyone

Every answer is private: only you see it, until you choose to share it (see
"Sharing an answer" below).

| Command | What it does |
|---|---|
| `/help [topic]` | The few commands most people need, and a link to this page. `/help topic:` with one of `scenes`, `asking`, `channel`, `notes` or `upkeep` lists every command under that topic. In a direct message it lists only what works there. |
| `/discuss <question>` | Answers a question about the world or a character from the bot's notes, in plain prose. Not roleplay. Expect to wait up to a minute. |
| `/reveal` | Posts the last private answer the bot gave you in the channel, for everyone. On the server only. |
| `/rp start [opening]` | Starts a new scene in this channel (see "Roleplaying with it" above). Where replies have been turned off, only a moderator can start one. |
| `/rp propose <setup>` | Starts a new scene from a setup: say who is there, where, what is going on and who you will play, and the bot writes the opening post. The setup stays in force as a direction for the whole scene. |
| `/conclude [feedback]` | Ends the scene here: nothing said before it is carried into the next one. Say what you thought of the writing (style, pace, voice, length) and it is kept for the owner. With no feedback given, a box opens for it; send the box empty to just end the scene, or close it to leave the scene as it is. |
| A circling-arrows reaction (🔄 or 🔃) on the bot's latest reply | The bot writes that reply again, in place of what it said. Only its latest reply: an earlier one has been answered. On the server the reaction is taken off again when it is done; in a direct message, take it off and put it back to ask again. |
| `/rp world [name]` | In a direct message, sets the world the private scene is in. On the server a scene's world is its channel group, and this command says so. |
| `/rp reserve <character>` | Keeps a character for the players: the bot does not play them for the rest of the scene. Announced in the channel. |
| `/rp release [character]` | Lets the bot play that character again. With no name, every character kept for the players here. |
| `/rp status` | Whether the bot roleplays in this channel, how it is set up here, whether the roleplay is paused, and whether restricted notes are used here. Works in any channel. |
| `/rp characters` | The characters it has notes on. |
| `/version` | The bot's current version and what changed in it. |
| `/version <number>` | What changed in an earlier version. The box offers the versions on record as you type. |

### Asking it about the world

`/discuss Who keeps the lighthouse, and who else has a key?`

The bot looks through its notes for what bears on the question: the sheet of
any character you name, the notes on any world you name (or the world of the
channel you are in), and single notes from anywhere that share the
question's words. It then explains what those notes say. The small print
under the answer lists what it drew on.

It answers only from its notes. Those are its own reading of the server, so
an answer can be wrong in the same way a note can be, and a moderator can
correct the notes behind it with `/correct`. Naming the character or world you mean gets a
better answer than describing them.

### Sharing an answer

Discord cannot turn a message only you can see into a public one, so the bot
posts a copy instead. There are two ways:

- **Show everyone**, the button under an answer, shares that answer. It
  keeps working for as long as you can still see the answer.
- **`/reveal`** shares the last answer you were given, wherever you run it.

Both work for `/discuss`, `/version`, `/help`, `/rp characters` and
`/notes show`. The copy says who shared it and which command it came from.
A long one is posted as an attached file. What the bot remembers for
`/reveal` is lost when it restarts.

## Commands for moderators

These need the Manage Messages permission. Their answers are private too.

### How it behaves in a channel

Each of these applies to the channel it is run in.

| Command | What it does |
|---|---|
| `/rp respond <mode>` | When it replies. `conversational` (the usual setting): when mentioned, replied to or one of its characters is named, and to keep an exchange going. `addressed`: only when mentioned, replied to or named, every time. `always`: to every message. `off`: never. |
| `/rp style <style>` | How closely it keeps to its notes in this channel: `strict`, `loose` or `freeform` (see "Roleplaying with it" above), or `default` to follow the server's setting. |
| `/rp length <length>` | How long its replies are. `auto` matches the scene; `auto-shorter` follows the scene too and aims a little under the message it answers, without fixing a length; `brief`, `short`, `medium` and `long` fix it. |
| `/rp pin <character>` | Makes it speak as that one character here, whatever the scene suggests. |
| `/rp unpin` | Goes back to choosing the speaker from the scene. |
| `/rp content <lift, enforce, default>` | Restricted notes in this channel or thread. `lift`: they may be used here, whatever kind of channel it is. `enforce`: they are never used here, even in a place that would normally allow them. `default`: follow the server's setting again. Works in any channel, including ones the bot does not roleplay in, because `/discuss` follows it too. |

### Correcting an answer

`/correct Rook has a key as well, and it is Rook who fears deep water, not Wren.`

Run it after a `/discuss` whose answer was wrong, and say in a sentence or
two what was wrong and what is right. The bot goes back to the very notes
that answer was built from and proposes the smallest set of changes: notes to
reword, notes to remove, and anything new to add. Nothing is changed until
you press **Apply**; **Cancel** leaves the notes alone.

- A corrected sentence about a different character is filed on that
  character's sheet, not left where the wrong one was.
- Applied changes are remembered like any other correction: the wrong
  wording will not be filed again, and yours outranks what the bot gathered.
- `/notes undo` reverses the whole correction in one step.
- It works on your own last `/discuss`, which the bot remembers until it is
  restarted. Ask again afterwards to see the difference.
- The proposal comes from the model, so read it. If it has the wrong idea,
  cancel and word the correction more plainly, or use the `/notes` commands
  below to change a note directly.

A fact that came from a character's description rather than from a note
cannot be reworded this way, because descriptions are copied from the
server. The correction is added as a note of yours instead, and those
outrank the description.

### Correcting its notes

| Command | What it does |
|---|---|
| `/notes show <name>` | Lists the notes on a character with a number beside each. Long sheets arrive as an attached file. |
| `/notes remove <name> <numbers> [reason]` | Deletes one note or several: `3`, or `3, 5, 8-10`. The bot will not file the same statements on that sheet again, even reworded. |
| `/notes edit <name> <number> <text>` | Rewords a note that is nearly right, for example one in the wrong tense. Your wording replaces the bot's, and the old wording does not come back. |
| `/notes move <name> <number> <to>` | Moves a note that is really about someone else to their sheet. |
| `/notes add <name> <text>` | Adds a fact in your own words. |
| `/notes restrict <name> <numbers> [restricted]` | Marks notes as restricted, so they are only used where the server allows restricted notes. With `restricted: False` it lifts the mark instead. Takes several numbers, like `remove`. |
| `/notes undo` | Reverses the last remove, move, edit or add. Run it again to step further back, up to 30 steps. Several notes removed at once come back as one step. |
| `/notes removed <name>` | Lists everything removed from a sheet, newest first, with a number beside each. |
| `/notes restore <name> <number>` | Puts a note from that list back, and lets the bot file it again. |
| `/notes duplicates` | Lists sheets that look like the same character under two names. Nothing is merged; it is a list to judge. |
| `/notes merge <source> <into>` | Folds one sheet into another. The old name means the kept character from then on: new notes under it are filed there, and someone addressing the old name in roleplay reaches that character. Use it for duplicates, and for a character who goes by a different name in one place. A merge cannot be undone with `/notes undo`. |
| `/notes species` | Lists the sheets marked as a species, and sheets that look like one from how the notes use the name ("a Name", "Names"). Nothing is changed; it is a list to judge. |
| `/notes species find` | Has the model read every world and character sheet for names of species, including ones from published games, shows and books. It can take an hour and runs in the background. The result is `species-candidates.txt` in the docs folder, one presumed species per line. Nothing is marked. |
| `/notes species apply` | Marks every name left in `species-candidates.txt` as a species, after you have deleted the lines that are not. Notes on a species' own sheet that are about a named character move to that character; no other note is moved. Run `/notes rebuild` afterwards to have the descriptions read again with the species known. |
| `/notes kind <name> <species or character>` | Says whether a sheet is one character or a species: a kind of creature or people. A species is never played as one character. Its notes are given to the bot whenever one of that kind is in a scene. Marking a sheet also moves notes that open with a named character's name to that character's own sheet. A name with no sheet yet can be marked too, so that no character is ever made of it. `character` turns it back. |
| `/notes kind <name> word` | For a name that is neither: a word of the setting, such as a piece of slang, that ended up with a character sheet. The sheet is set aside, its notes move to the world's notes, and nothing is filed as a character under that name again. |
| `/notes kind <name> person` | For a sheet filed under the name of someone on the server, such as a Discord handle, holding details that are really about their characters or should not be on file at all. The sheet is set aside with its notes, which are not moved anywhere, and nothing is filed under that name again, from descriptions or from roleplay. |

Things to know when using them:

- **A world's notes.** Give the name as `world: Name`, or `world: general`
  for notes on the setting as a whole. The name box offers both kinds as you
  type.
- **Numbers stay put.** They are the ones from your last `/notes show` of
  that sheet and do not shift when you remove, move or reword a note, so a
  list of numbers written down from one `show` stays right. A number whose
  note is already gone is reported as not found. Running `show` again gives
  a fresh numbering, and each person has their own.
- **Notes you write outrank the bot's.** Anything added, reworded or moved
  by command is kept under "Owner's notes" at the top of the sheet. The bot
  never rewrites that section.
- **Restricted notes show their mark.** In `/notes show` a restricted note
  begins with `(restricted)`. Most are marked by the server's channel rules
  when the bot learns them; `/notes restrict` is for the ones those miss. A
  restricted note that is reworded or moved stays restricted.
- **Player tags are ignored in names.** "Rook (pat)", "Rook | pat" and
  "Rook - pat" are all filed as Rook, because the tag says who is playing,
  not who the character is. Accents and capitals do not matter either. A
  hyphen inside a word is part of the name, so "Alternate-Rook" is a
  different character from Rook.
- **A species is not a character.** A sheet such as "Marsh Hound" may be
  something several characters are, not somebody's name. The bot cannot tell
  on its own, so mark it with `/notes kind`. Until then it is treated as one
  character, can be chosen to speak, and collects notes about anyone of that
  kind. `/notes show`, `remove`, `edit` and the rest work on a species sheet
  as on any other.
- **A person is not a character.** The bot does not play anyone under the
  name of a person who posts on the server, and takes no roleplay notes
  under such a name. If a sheet exists under someone's handle anyway, mark
  it with `/notes kind <name> person`.
- **Two characters never share a sheet.** Notes about "Ada and Bram" are
  filed on Ada's sheet and on Bram's, each getting the notes that name them.

### Refreshing what it knows

| Command | What it does |
|---|---|
| `/collate` | Reads new messages now instead of waiting for the next check. |
| `/notes rebuild` | Re-reads the description channels from scratch, for when descriptions were edited or deleted. It starts after the bot's next check and can take a long while. Roleplay notes, your own notes and anything you removed are kept. |
| `/notes rebuild everything: True` | Reads the roleplay channels again as well, and replaces the notes taken from roleplay with what that gives, under today's rules: channels since excluded are not read, and out-of-character talk and scene markers are handled as they are now. It takes many hours. The bot says in its status channel when it starts and when it has finished, and keeps answering from the old notes until then. Your own notes and anything you removed are kept. |
| `/notes sample [where] [limit] [label]` | Takes notes from part of the server into a folder of their own, `samples/<label>` in the docs folder, and leaves the bot's notes as they are. For comparing note-taking models: run it once with each, with the same `where` and `limit` and a different `label`. `where` is one or more channels, forums or channel groups by name, with commas between; empty means everywhere the bot reads. `limit` is the most messages to read (200 unless you say; 0 for no limit). It sends you a direct message when it is done. |
| `/notes check [name]` | Shows you one note picked at random, with the channel it was taken from and, where it can, a link to the messages. Press **Right**, **Wrong: remove it**, **True, wrong sheet**, **Incomplete** or **Not sure**, and the next one comes up. **Complete it** opens a box with the note in it for you to fill in what it leaves out; close the box to go back to the buttons. A note judged wrong is removed as `/notes remove` would, and `/notes undo` puts it back. Only you see it. With `name`, only that sheet's notes come up. The owner can open this one command to people with a named role (`check_role` in the settings), so that players can check their own characters; they are never shown a restricted note. |
| `/notes check action: results` | What the checks so far say about all the notes: the share found not right, and the range the true share very likely lies in. |
| `/notes check action: start over` | Puts the verdicts away and starts a new count. Use it after a rebuild or a change of note-taking model, so the estimate is about the notes as they are now. |
| `/guide` | Posts the bot's digest of its notes now, if a channel has been set for it. |

## Commands for the owner

**`/unversioned`** says what has been committed to the code since the current
version was recorded: how many commits, how many of them are pushed, and the
newest of them by their first line. It is for deciding whether it is time to
write the next version note. A version records the commit it was made on, so
the count is exact; for a version recorded before that was kept, it counts
from the start of that day and says so. "Pushed" is what the bot's own
checkout last knew of GitHub: it does not go and ask.

**`/rp autoplay <messages> [starter] [player] [setup]`**, in a direct message only,
is for testing how a model writes. The bot writes both sides of a scene: its
own, as it would in any scene, and a player's. The starter is the player's
first post, so a starter written from one character's point of view is not
answered by that character; the bot's side answers as someone else, and the
post after that is the player's character again. If the starter does not
make plain who the player is, name them with `player`. It writes the number
of posts you gave, counting both sides, then offers **Continue** (as many
again) and **Conclude with feedback**. Send a message of your own at any
time to stop it and take the player's side yourself. With `setup` in place
of a starter you describe the scene (who, where, what is going on, who the
player is) and the bot writes the opening itself, as `/rp propose` does,
before the two sides take turns. Leave both out and a box opens for them,
with room for several lines; where a scene is already there, send the box
empty to carry that scene on.
`autoplay` in `[rp]` opens it to everyone who may message the bot, or turns
it off; `autoplay_max_messages` caps one run.

| Command | What it does |
|---|---|
| `/status` | What the bot is doing right now: how long it has been running, the job in hand and how far along it is, what is queued, when it last checked for new messages, how many replies it has written today, how many notes are marked restricted and whether they are used in the channel you ran it in, and any warnings or errors in its log. Counts and times only, no message text. |
| `/add-version <number> [notes]` | Records a new version, which becomes the current one, and posts it with its release notes in the bot's status channel. |
| `/shutdown` | Stops the bot safely. Nothing it has read is lost. |

About `/add-version`:

- A version number is any text up to 40 characters: `1.2`, `2026-11`,
  `beta 3`. A leading "v" does not matter when looking one up.
- For release notes of several lines, leave `notes` empty: a box opens to
  type them in, up to 1,800 characters. Notes given on the command line are
  a single line, where a typed `\n` starts a new line.
- Using a number already on record replaces that version's notes, with the
  box showing the old ones to edit. It keeps its place in the history, so
  correcting an old version does not make it the current one. A correction
  is not posted again; only a new version is.
- The bot does not work its version out from the code. The current version
  is whichever one was recorded last, so record one after each update.
