# Working on the bot

For whoever changes the code or the machine it runs on. Running the bot day
to day is in [OPERATIONS.md](OPERATIONS.md), what its commands do is in
[COMMANDS.md](COMMANDS.md), and first-time setup is in [README.md](README.md).

Functions are named here rather than given line numbers, which go stale.
Search for the name in the file.

## Updating and reconfiguring

### A new version of the code

```
git pull
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Then stop the bot and start it again. The second command only matters when
`requirements.txt` has changed; it is harmless otherwise.

The version that `/version` reports is not taken from the code. After an
update, record it with `/add-version` in Discord.

### A different model or graphics settings

Edit `settings.local.toml` (model path, `gpu_layers`, `extra_args`), then
restart. After changing models, set `llama.min_write_tps` a little under the
speed the new model logs at start-up.

### Restarting after a change

Stop the bot with `stop.bat`, Ctrl+C or `/shutdown` rather than by ending the
process: a clean stop is what makes it show as offline in Discord.

Nothing is reloaded while the bot runs: every code or settings change needs a
restart. `channel-rules.toml` is the one exception and is re-read at each
routine read.

Before restarting, check the end of `logs/bot.log` in the docs folder. A read
and a canon rebuild both save their place after every batch, so stopping them
costs a minute or two. Applying a changed channel rule does **not** save its
place: stopped part-way, it starts again from the beginning. Wait for the
line `Applied N channel rule(s)` if one is in progress.

## Where the files are

### The repository

```
start.bat                 starts the bot in its own window
stop.bat                  asks the running bot to stop cleanly
settings.toml             default tuning, safe to commit (see "Settings")
.env.example              the keys .env needs, with no values
requirements.txt          what the bot needs, pinned
requirements-dev.txt      what the tests need on top
pytest.ini
README.md                 setup, and how the bot behaves
COMMANDS.md               what the bot does and every command, for the whole server; /help links here
OPERATIONS.md             running it day to day, for whoever hosts it
DEVELOPMENT.md            this file

src/
  bot.py                  the Bot class: start-up, which channels count, the model lock
  settings.py             reads settings.toml and settings.local.toml
  stop.py                 what stop.bat runs: leaves a stop request and waits for the bot to take it
  sharing.py              private answers with a "Show everyone" button, kept for /reveal
  access.py               who may run a command and where: the server, direct messages, moderators
  cogs/                   everything that touches Discord; one file per feature
    roleplay.py           replying in a scene, and the /rp commands
    collation.py          reading the server into notes, and /collate
    notes.py              the /notes commands
    guide.py              posting the digest of notes, and /guide
    discuss.py            /discuss
    correct.py            /correct
    reveal.py             /reveal
    conclude.py           /conclude; the work is Roleplay.conclude
    help.py               /help
    status.py             /status
    version.py            /version and /add-version
    admin.py              /shutdown
  rp/                     the logic, with no Discord in it; this is what gets tested
    cast.py               who speaks: name matching and the casting decision
    prompt.py             building the prompt, and reading the speaker off a reply
    stream.py             the other prompt layout: notes placed in the scene, kept short by summaries
    length.py             choosing a reply length that fits the time budget
    helptext.py           the one table of commands that /help is built from
    gitlog.py             what the code's own history says: the commit checked out, and the commits since another
    summary.py            adds up the records of correction; used by tools/summarize_corrections.py, outside Discord
    docs.py               reading the docs folder (DocsStore)
    collate.py            turning messages into notes (Collator), and the sheet format
    notes.py              corrections: remove, move, edit, undo, restore, merge
    discuss.py            looking up the notes that bear on a question
    correct.py            turning "that answer is wrong" into changes to those notes
    rules.py              channel-rules.toml
    content.py            restricted notes: the mark, and where they may be used
    ooc.py                telling roleplay from out-of-character talk
    versions.py           the version history and release notes
    check.py              checking the notes by sample: the draw, the verdicts, the estimate
    progress.py           the progress page for a long read
    status.py             the report /status gives
    guide.py              building the guide text and deciding when to post it
  services/
    llm.py                the model backends, and the speed tracker (Pace)
    llama_server.py       starting and stopping llama-server.exe
    keep_awake.py         asking Windows not to sleep while the bot runs
    folding.py            pausing Folding@home while the model is in use
    host_events.py        notice from Windows of the window closing and of sleep and wake

tests/                    the test suite (see "Tests")
  conftest.py             shared set-up: a temporary docs folder, the committed settings
  standins.py             stand-ins for Discord and the model

bench/
  probe_runtime.py        speed of one runtime with one model
  run_bench.py            plays made-up scenes through several models
  scenarios.json          those scenes
```

`src/cogs` holds thin wrappers. A cog collects what Discord gives it, calls
into `src/rp`, and sends the answer. Put new behaviour in `src/rp`, where it
can be run without a Discord connection.

### The docs folder

Set by `paths.docs_dir`. Everything in it is private to the server and none
of it is ever committed.

| Path | Holds | Written by |
|---|---|---|
| `premise.md` | The setting in a few paragraphs | You |
| `world.md`, `worlds/<name>.md` | Notes on the setting, and on each world | `Collator` |
| `characters/<name>.md` | One sheet per character | `Collator`, `rp/notes.py`, you |
| `species/<name>.md` | One sheet per species: a kind of creature or people, never played. Title only where nothing is known but the name | `DocsStore.set_species`, `Collator`, you |
| `channel-rules.toml` | Conventions for particular channels | You; template from `rp/rules.py` |
| `output/rp_output.md` | Every reply the bot wrote, with timing | `DocsStore.append_output` |
| `output/rp_regenerated.md` | Each reply written again: the three messages before, the old and new reply, what changed, and whether notes changed around then | `Roleplay._note_again` |
| `output/corrections-summary.md` | What the records of correction add up to, written by `tools/summarize_corrections.py` when it is run | `rp/summary.py` |
| `output/rp_feedback.md` | What people said of the writing when they concluded a scene, with the model and settings | `DocsStore.append_feedback` |
| `logs/bot.log` | The log: counts, timings, errors, never message text | `Bot._log_to_file` |
| `progress.html`, `state/progress.json` | Progress of a long read | `rp/progress.py` |
| `tidy-report.md` | Every note the bot itself moved or removed | `Collator._report` |
| `state/tool-request.json` | A rebuild or sample asked for with `tools/rebuild_notes.py`: what was asked, the model named for it, and how it went | `Collation.run_tool_request` |
| `state/split-tried.json` | Long notes the model was asked to split, and what they became, so that none is tried twice | `Collator.split_on_file` |
| `state/checks.jsonl` | Each verdict a person gave on a note drawn at random; `checks-<time>.jsonl` are earlier rounds | `rp/check.py` |
| `samples/<label>/` | Notes taken apart from the live ones, to compare note-taking models: sheets, `summary.txt`, and `done.json` (how far it got) | `Collation.sample` |
| `state/sample.json` | The sample asked for and not yet finished, so a restart carries on with it | `Collation.start_sample`, `_carry_on_sample` |
| `_superseded/` | Sheets as they were before each bulk change, and merged-away sheets | `Collation._backup_sheets`, `merge_sheets` |
| `state/checkpoint.json` | Last message read in each channel and thread | `Collator.save_checkpoint` |
| `state/provenance.jsonl` | Which channel each note came from: its name, its ID, the world, and the first and last message read | `Collator._record_origin`; `Collation.fill_in_channels` adds the ID to older entries |
| `state/players.json` | Names of the people who post, for stripping player tags | `Collation._save_players` |
| `state/rules-applied.json` | The channel rules already applied, to spot changes | `Collation.apply_rule_changes` |
| `state/restricted-applied.json` | Which rules were restricted when notes were last marked | `Collator.apply_restrictions` |
| `state/descriptions-held.json` | Descriptions held back because a note taken from them is restricted | `Collator.hold_back_descriptions` |
| `state/content-reviewed.json` | Fingerprints of the notes the model has already judged for content level | `Collator.review_content_of` |
| `state/after-scan.json` | Jobs queued to run after the next read | `Collation._after_scan_tasks` |
| `state/ooc-modes.json` | Whether each roleplay channel was in or out of character where its last read ended | `Collation._in_character` |
| `state/stop-request` | Left by `stop.bat`; the bot removes it and stops | `src/stop.py`, `Bot._watch_for_stop_request` |
| `state/rebuild/` | A canon rebuild in progress, built aside from the live sheets | `Collation.rebuild_canon` |
| `state/channels.json` | Per-channel reply mode, length and pinned character | `DocsStore.save_channel` |
| `state/voices.json` | Which character each recent bot message was spoken as | `DocsStore.record_voice` |
| `state/guide.json` | When the guide was last posted | `rp/guide.py` |
| `state/rejected.jsonl` | Every removed note, so it stays removed | `rp/notes.py` |
| `state/undo.json` | The last 30 corrections, for `/notes undo` | `rp/notes.py` |
| `state/note-views.json` | The numbering each person last saw for each sheet | `rp/notes.py` |
| `state/aliases.json` | Names merged away, and the sheet each now means | `merge_sheets` |
| `state/words.json` | Names that are a word of the setting, neither character nor species | `DocsStore.set_word` |
| `state/people.json` | Names a moderator said are a person's; nothing is ever filed under them | `DocsStore.set_person` |
| `state/corrections.jsonl` | A dated log of every correction made by command | `rp/notes.py` |
| `state/versions.json` | Each version's number and release notes, oldest first | `rp/versions.py` |

A sheet is Markdown with a `# Name` heading and `## ` sections. The sections
and their order are `SECTION_ORDER` in `rp/collate.py`; `parse_sheet` and
`render_sheet` read and write them. Order matters: a sheet cut to fit a
prompt is cut from the end, so the owner's notes and canon survive longest.

## Settings

| File | Holds | Read by |
|---|---|---|
| `settings.toml` | Defaults for every tunable value, with a comment on each | `settings.load_settings` |
| `settings.local.toml` | This machine's paths and model; overrides the file above | the same |
| `.env` | The token and every Discord ID | `Bot.__init__`, with `decouple.config` |

Settings arrive as `bot.settings.<section>.<name>`. To add one, add it with
a comment to `settings.toml` and read it where it is used. Anything that
names a server, a channel or a person belongs in `.env`, never in
`settings.toml`.

## Where each thing happens

### Slash commands

Every file in `src/cogs` is loaded at start-up by `Bot._load_extensions`,
and the commands are registered by `Bot._sync_commands`, once, for the server and for direct messages.
There is no list to add a new file to.

| Command | File | Function |
|---|---|---|
| `/help` | `cogs/help.py` | `Help.show_help`; the text is built from the table `ROWS` in `rp/helptext.py`, the link is `help.url` in settings |
| `/rp respond`, `length`, `pin`, `unpin`, `status`, `characters`, `content` | `cogs/roleplay.py` | methods of the same names on `Roleplay` (`content_level` for `/rp content`) |
| `/notes show`, `remove`, `restrict`, `undo`, `removed`, `restore`, `move`, `edit`, `add`, `merge`, `duplicates`, `rebuild` | `cogs/notes.py` | methods of the same names on `Notes`; the work is in `rp/notes.py` |
| `/collate` | `cogs/collation.py` | `Collation.collate` |
| `/guide` | `cogs/guide.py` | `Guide.guide` |
| `/version`, `/add-version` | `cogs/version.py` | `Version.version`, `Version.add_version`; the box for longer notes is `NotesForm`; storage is `rp/versions.py` |
| `/discuss` | `cogs/discuss.py` | `Discuss.discuss`; the lookup is `gather` and the wording is `INSTRUCTIONS`, both in `rp/discuss.py` |
| `/correct` | `cogs/correct.py` | `Correct.correct` and the `ApplyView` buttons; the wording, the JSON schema and the checks on the model's proposal (`read_changes`) are in `rp/correct.py`; `apply_changes` in `rp/notes.py` makes the changes |
| `/reveal` | `cogs/reveal.py` | `Reveal.reveal`; the button and the remembered answers are in `sharing.py` |
| `/status` | `cogs/status.py` | `Status.status` gathers the facts and `render` in `rp/status.py` words them; the job in hand comes from `Collation.activity`, which each long job keeps current with `_begin` and `_job_detail` |
| `/shutdown` | `cogs/admin.py` | `Admin.shutdown` |

To add a command:

1. Add a method decorated with `@app_commands.command` to the cog it belongs
   with. In a `GroupCog` (`Roleplay`, `Notes`) it becomes a subcommand of the
   group; in a plain `Cog` it is a top-level command and needs `name=`.
2. For a new group or feature, add a file to `src/cogs` ending in an
   `async def setup(bot)` that calls `bot.add_cog`.
3. Check permission at the top of the method, as the others do (`_denied`,
   or a comparison with `bot.dev_id`). Answer with `ephemeral=True` unless
   the whole channel should see it. If the answer is something a person
   might want to show others, send it with `sharing.send_private` instead:
   it adds the "Show everyone" button and makes `/reveal` work for it.
4. Restart. The new command appears at once, because registration is per
   server.
5. Add a row for it to `ROWS` in `rp/helptext.py`, saying which topic it comes under, whether it is one
   of the few `/help` shows without a topic (`key`), whether it works in a direct message, and
   add it to COMMANDS.md. A test fails until every command has a row.
6. Decide what it does in a direct message. Commands are registered for the server and for direct
   messages alike (`Bot._sync_commands`), and `access.Tree` has already checked that the person may use
   the bot there. A command that works on the shared notes begins with `access.server_only(i)`; one
   that needs a moderator uses `access.is_moderator`, never `guild_permissions` directly, which does
   not exist in a direct message.

### A message arrives, and the bot replies

All in `cogs/roleplay.py` unless marked.

1. `Roleplay.on_message` ignores other servers, other bots and channels out
   of scope (`Bot.is_rp_channel`, `Bot.is_excluded` in `bot.py`).
2. `_worth_a_look` is a cheap filter: is the bot mentioned, is a known name
   in the text, is an exchange under way.
3. `_reply_soon` waits `rp.debounce_seconds` so a burst of messages gets one
   reply, then calls `_reply`.
4. `_reply` reads the scene with `_scene_history` and asks `decide` in
   `rp/cast.py` whether to speak and as whom. That decision uses no model.
   `_scene_history` is also where a scene break (`rp.scene_break`), a scene
   begun with the start command (`Roleplay._begin_scene`, kept in the
   channel's settings), or a return from out-of-character talk cuts the
   scene short, and where typed
   commands and out-of-character messages are left out of it. The rules for
   what is out of character are in `rp/ooc.py`; `Roleplay._switch_mode`
   handles the marker that pauses and resumes the roleplay, and keeps the
   channel's mode in its settings.
5. It takes the model: `Bot.reply_priority()` tells background note-taking
   to give way, and `Bot.llm_lock` makes sure one request runs at a time.
6. `build_system_prompt` and `build_messages` in `rp/prompt.py` assemble the
   prompt. `plan_length` in `rp/length.py` sets the length, within the
   token budget from `Pace.budget_tokens` in `services/llm.py`.
7. The reply comes back from `bot.llm.chat`. `split_speaker` reads the
   speaker's name off it, and it is posted and recorded with
   `DocsStore.record_voice` and `DocsStore.append_output`.

A question asked with `/discuss` takes a shorter path through the same
model: `gather` in `rp/discuss.py` picks the notes without a model call,
`build_messages` there wraps them in `INSTRUCTIONS`, and `Discuss.discuss`
takes the model the same way a reply does. `gather` also returns the exact
notes it showed the model (`Found.notes`, each with its file and section).
`/discuss` keeps those for the person who asked, which is how `/correct` can
go back to them: the model is asked which of those notes a correction
changes, `read_changes` drops anything that does not check out, and nothing
is written until a person approves it. Anything the bot posts publicly
on its own account, such as a shared answer, begins with a small-print line
(`-# `); `_scene_history` skips those, so they never enter a scene.

A direct message joins the same path at step 3. `Roleplay.on_message` hands
it to `_on_direct_message`, which checks `dm.enabled` and who is writing
(`_dm_partner_ok`), greets a new chat once, and schedules the reply. From
there only two things differ, both in `_reply`: `_settings_for` treats every
line as addressed to the bot, and the output file gets a placeholder instead
of the reply's text. The typed commands are `DM_COMMANDS`: `_dm_command`
recognises one and `_run_dm_command` carries it out, saving to the same
per-channel settings the slash commands use. To add one, add its name to the
tuple and a branch to `_run_dm_command`. Nothing reads direct messages into the notes, because
note-taking only ever lists the server's channels.

To change **how it writes**, edit `RULES` in `rp/prompt.py` (the rule that
differs by play style is in `_NOTES_RULE` beside it, and `brief_sheet` is what
the `loose` style keeps of a sheet). To change what an out-of-character line
can tell the bot, edit `directives` in `rp/ooc.py`; `Roleplay._heed` acts on
it, and `Roleplay._scene_history` collects the lines passed to the model as
directions. To change
**when it speaks or as whom**, edit `decide` in `rp/cast.py`. To change
**what the model is told about a scene**, edit `build_system_prompt`.

### The bot reads the server

All in `cogs/collation.py` unless marked.

1. `Collation.periodic` runs every `collate.interval_minutes` and calls
   `run`. `/collate` calls the same `run`.
2. `run` lists what to read with `_sources` and `_expand` (channels, their
   threads, whole categories), then `_new_messages` fetches what is newer
   than the checkpoint. This is the only place message history is read for
   note-taking. For a roleplay channel it passes them through
   `_in_character`, which leaves out the out-of-character talk, including
   the runs of chat that only note-taking guesses at (`collate.ooc_run`).
3. Each batch goes to `Collator.ingest` in `rp/collate.py`: `extract` asks
   the model for facts as JSON, `_apply_rule` corrects the answer with what
   is certain (the channel's rule, who was actually named), and `_add_facts`
   files them, skipping duplicates and anything on the rejected list.
4. The checkpoint moves after every batch (`_advance_checkpoint`).
5. `_after_scan_tasks` then runs whatever is queued in
   `state/after-scan.json`: `rebuild_canon`, the merge of player-tagged
   sheets, `review_notes`. `apply_rule_changes` handles edited channel rules.
6. `_politely` wraps every model call made here, so a roleplay reply can
   interrupt.

The wording of what the model is asked is at the top of `rp/collate.py`:
`COMMON_RULES` and `INSTRUCTIONS` for note-taking, `REVIEW_INSTRUCTIONS`,
`SORT_INSTRUCTIONS` and `CONSOLIDATE_INSTRUCTIONS` for the clean-ups, each
with a JSON schema beside it that the answer is held to.

### Names

Deciding whether two names are one character is the part most likely to
need adjusting for a new server, and it lives in few places:

| Question | Function |
|---|---|
| Is this the same sheet? Strict: only a title may differ | `same_name` in `rp/cast.py` |
| Might a person be playing this character? Loose | `same_character` in `rp/cast.py` |
| Is a person writing this character, rather than speaking to them? | `narrates` in `rp/cast.py`; `decide` collects them as `Casting.written` and keeps the bot off them |
| Which characters does this text name? | `find_mentions`, `find_characters` in `rp/cast.py` |
| What is the name without the player's tag? | `base_name` in `rp/collate.py` |
| Which existing sheet does a new name belong to? | `match_sheet`, then `Collator._resolve_name` in `rp/collate.py` |
| What file does a name go in? | `slugify` in `rp/docs.py` |
| Which merged-away names still mean a character? | `other_names` in `rp/docs.py` |

Accents and capitals are folded by `fold`. A hyphenated name is one word
throughout (`_words`), which is what keeps a prefixed version of a character
apart from the plain one.

### Restricted notes

A restricted note is an ordinary note whose line begins with `MARK` from
`rp/content.py`, so the mark travels with the note through every move, merge
and review without any of that code knowing about it. A description from a
restricted source lives in the `RESTRICTED_TEXT` section.

| Question | Where |
|---|---|
| What gets marked as it is learned | `Collator.ingest`, when the batch's rule is restricted; `Collation._rule_for` works out the rule, inheriting `restricted` from the channel or group |
| Marking notes already on file when a rule changes | `Collator.apply_restrictions`, from `state/provenance.jsonl`; no model, no re-read |
| Marking by the model | `Collation.review_content` runs after each read when `content.mark_with_model` is on; `Collator.review_content_of` judges one file. The wording is `CONTENT_INSTRUCTIONS`, with the `content.restricted_means` setting filled in |
| Marking by hand | `restrict_notes` in `rp/notes.py` |
| Holding back a description when a note taken from it is restricted | `Collator.hold_back_descriptions`, run after each read; no model |
| Whether a place may use them | `Bot.restricted_allowed`, from `Bot.place_kinds`, the `content.allow_restricted_in` setting and the channel's own setting (`ChannelSettings.content`) |
| Leaving them out | `visible` in `rp/content.py`. Every path that hands notes to the model or to the public goes through it: `Roleplay._reply`, `gather` in `rp/discuss.py`, `build_guide` in `rp/guide.py` |

A new feature that shows notes to anyone has to pass them through `visible`
too. Comparisons between notes ignore the mark (`_content_words` in
`rp/collate.py`), so a note is the same note with or without it.

### Other entry points

| To change | Look at |
|---|---|
| Which channels are read, spoken in or excluded | `Bot.__init__` (reads `.env`), `Bot.is_excluded`, `is_open_channel`, `is_rp_channel` |
| Which world a channel belongs to | `Bot.world_of` |
| Who may roleplay in direct messages | `Roleplay._dm_partner_ok`; the `dm.enabled` setting and `DM_ALLOWED_IDS` in `.env` |
| Where the bot's own status lines go | `Bot.notice_channel`, `Collation._notice` |
| The start-up checks and their messages | `Bot._check_access`, `Bot._warm_up` |
| The model backend, or adding one | `ChatBackend` and its two implementations in `services/llm.py`; chosen in `Bot._start_llm` |
| Which model takes the notes | `Bot._start_notes_llm` (the `notes_llm` settings, `NOTES_LLM_API_KEY` in `.env`); `Collation._notes_llm` and `_notes_elsewhere` |
| Stopping, and showing as offline | `Bot.close` and `Bot._shut_down` (the order matters: look offline, stop the model, close the connection last); `Bot._show_online` and `_show_offline`; `watch` in `services/host_events.py` calls them when the window closes or the PC sleeps and wakes |
| Keeping the PC awake | `hold` and `release` in `services/keep_awake.py`; called from `Bot.setup_hook` and `Bot.close` |
| How llama-server is launched | `LlamaServerConfig.command` in `services/llama_server.py` |
| Corrections to notes | `rp/notes.py`; each command there records an undo step with `_remember` |
| Channel rules: the settings and the template | `Rule` and `TEMPLATE` in `rp/rules.py`; applied in `Collator._apply_rule` |
| The progress page | `render_html` in `rp/progress.py` |
| The guide's contents and timing | `build_guide`, `should_post` in `rp/guide.py` |

Two cogs talk to each other only through events: `Collation.run` dispatches
`docs_updated`, which `Guide.on_docs_updated` listens for.

## Tests

```
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
```

Everything runs on made-up names and notes in a temporary folder. No test
reads a real docs folder or connects to Discord.

| File | Covers | Needs |
|---|---|---|
| `tests/test_cast.py` | Name matching, narration against address, who the bot plays | nothing |
| `tests/test_ooc.py` | Out-of-character detection, and what note-taking leaves out | nothing |
| `tests/test_notes.py` | Corrections: numbering, undo, restore, merge, restricted marks by hand | nothing |
| `tests/test_content.py` | Restricted notes: by rule, by the model's judgement, where they are used, and that marks survive a rebuild and condensing | a stand-in model |
| `tests/test_discuss_correct.py` | The note lookup, and the checks on a proposed correction | nothing |
| `tests/test_roleplay.py` | Replies, scene markers, the starter, direct messages and their typed commands | stand-ins for Discord and the model |
| `tests/test_commands.py` | `/discuss`, `/correct`, sharing, versions, the status report, `/help` | the same stand-ins |
| `tests/test_repository.py` | No Discord IDs or private words in tracked files; every command is in COMMANDS.md; links between the guides work | git |
| `tests/test_model.py` | That the wording of each request still gets usable output from a real model | a running model server |

The first eight take a few seconds and run on every push (see
`.github/workflows/tests.yml`). `tests/test_model.py` is skipped unless a
model server answers on the configured port, which it does while the bot is
running; it takes about a minute and its checks are loose, because a model's
answers vary. Set `MODEL_URL` to use a different server.

`tests/standins.py` holds the stand-ins: channels that keep their messages in
a list, a model that returns a fixed line and records what it was asked, and
a slash-command interaction. `tests/conftest.py` loads the committed
settings only, so a machine's own `settings.local.toml` cannot change a
result.

To add a test for something that asks the model, subclass `Collator` and
replace `_ask` or `extract` with a function returning the answer you want to
test against, as `tests/test_content.py` does.

### The private-word check

`tests/test_repository.py` fails if a tracked file contains a word listed in
`tests/private_words.local.txt`: one word or phrase per line, such as names
from the server the bot runs on. The file is ignored by git, so the words
themselves are never committed, and the check is skipped where the file does
not exist. Add to it whenever a new name is worth guarding.

### What the tests cannot cover

Only a real server shows whether Discord itself behaves as expected. After a
change to anything a person sees, try it there:

1. `/help`, then **Show everyone** under it: the copy appears in the channel
   and the button goes away.
2. In a roleplay channel, name a character: a reply arrives with the name in
   bold above it.
3. `---`: a speech-bubble reaction, and silence until the next `---`, which
   gets theatre masks.
4. `/rp start` with an opening: a public "New scene" line, then a reply.
5. `/notes show` on a sheet, `/notes restrict` on one number, `/notes undo`.
6. `/discuss` with a question, then `/correct` as a moderator: a proposal
   with **Apply** and **Cancel**.
7. A direct message to the bot: the greeting once, then a reply; `!status`.
8. `/status`, and `/shutdown`: the bot's dot goes grey within a second or two.

## Keeping the server's data out of git

The repository is public and the docs folder is not. The `.gitignore` covers
the usual places (`.env`, `*.local.toml`, `data/`, `logs/`, `output/`,
`*.jsonl`), but an example in a comment or a document can leak just as
easily as a file. Before committing:

- Examples in code, comments and documents use made-up names ("Rook",
  "Alternate-"), never a character, channel, world or person from the server.
- No channel, server, message or user IDs anywhere outside `.env`.
- Run the tests before pushing. They fail on a Discord ID in any tracked
  file, and on any word in your local list of private words (see "The
  private-word check").

Commits are one idea each, with a message that says why, so the history can
be read as the path of development and any single change can be reverted.
