# bot3-discord (local roleplay fork)

A Discord roleplay bot that runs a quantized model on your own machine through
[llama.cpp](https://github.com/ggml-org/llama.cpp). It plays characters from a
folder of Markdown notes and matches reply length to the scene. No hosted API
is used by default.

## Setup

1. Create a virtual environment (Python 3.11+) and install the requirements:
   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```
2. Download a llama.cpp release for your hardware and a GGUF model.
3. Copy `.env.example` to `.env` and fill in the token and IDs.
4. Create `settings.local.toml` next to `settings.toml` with your paths:
   ```toml
   [llama]
   server_exe = "C:/path/to/llama-server.exe"
   model = "C:/path/to/model.gguf"

   [paths]
   docs_dir = "C:/path/to/docs"
   ```
5. In the Discord Developer Portal, enable **Message Content Intent** for the bot.
6. Start it. The bot launches `llama-server` itself and stops it on exit:
   ```
   .venv\Scripts\python src\bot.py
   ```

## Configuration

| File | Holds | Committed |
|---|---|---|
| `settings.toml` | Default tuning: context size, sampling, time budget, prompt limits | yes |
| `settings.local.toml` | Paths and the chosen model for this machine | no |
| `.env` | Bot token and Discord IDs | no |

## The docs folder

Everything the bot knows about the world lives under `paths.docs_dir`:

| Path | Purpose |
|---|---|
| `premise.md` | The setting in a few paragraphs |
| `world.md` | Notes on the setting as a whole |
| `worlds/<name>.md` | Notes on one world (one channel group) |
| `characters/<name>.md` | One sheet per character, starting with a `# Name` heading |
| `state/channels.json` | Per-channel reply mode, length and optional pinned character |
| `state/voices.json` | Which character each recent bot message was spoken as |
| `state/checkpoint.json` | Last message read in each channel and thread |
| `output/rp_output.md` | Every reply the bot has written, with model and timing |

A character with no sheet can still be voiced; the bot improvises and stays
consistent with the scene.

## Who speaks, and when

`RP_CHANNEL_IDS` says where the bot may roleplay. It is either a list of
channel IDs or the word `all`, meaning every channel in the server, including
ones created later, except those in `EXCLUDED_CHANNEL_IDS` and the canon
channels. An excluded ID can be a channel, a thread or a whole category; the
bot neither speaks in nor reads anything excluded.

`LORE_CHANNEL_IDS` takes the same two forms and controls where the bot learns
without speaking. For example, `RP_CHANNEL_IDS` set to one test channel and
`LORE_CHANNEL_IDS=all` gives a bot that reads the whole server but only talks
in that channel.

Nobody tells the bot which character to play. Where it may roleplay, it
behaves like a chat partner that knows the cast:

- It reads the recent messages and replies when it is mentioned or replied
  to, when one of its characters is named, or when the person it was just
  talking to carries on. A bystander's remark, or a line marked out of
  character (`((...))`, `//`, `ooc`), does not draw a reply.
- It answers as whoever was named, or carries on as the character it was
  already voicing. When the scene does not make that clear, the model is given
  the characters present and chooses for itself, including a minor character
  of its own invention or a narrator.
- Any character a person is playing in the scene is off limits, even if the
  bot has a sheet for them. Posts made through character-proxy webhooks count
  as people.
- Each reply carries the speaker's name in bold above it (`rp.name_tag`).

This step uses no extra model call. `/rp pin` remains for the rare scene where
you want to force one character.

## How the bot learns the server

The bot is the only reader of the server. When it starts, and then every
`collate.interval_minutes`, it reads what was posted since its checkpoint in
the channels named in `.env` and updates the docs folder:

- `CANON_CHANNEL_IDS` are the server's own descriptions. They are read in
  full and treated as authoritative. Facts go under **Canon notes**; when a
  batch of messages is about a single character, its text is also kept word
  for word under **Canon description**.
- `LORE_CHANNEL_IDS` are roleplay channels. Only durable facts are kept, under
  **Observed in roleplay**, and they never replace canon. The bot's own
  replies are not used as a source. The channels the bot roleplays in are
  read this way too unless `collate.include_rp_channels` is turned off, so it
  keeps learning from the scenes it takes part in.

### Worlds

With `rp.worlds_from_categories` on (the default), each channel group that
contains roleplay channels is treated as its own world, named after the group:

- Notes taken from a world's channels are filed in `worlds/<name>.md`; notes
  from anywhere else go in `world.md`, for the setting as a whole.
- Each character sheet gets a **Worlds** section listing the worlds they are
  described or seen in.
- The model is told the list of worlds, which one the current scene is in, and
  that world's notes, and that a character finds other worlds unfamiliar unless
  their notes say otherwise.

Rules about how the worlds relate, such as who can cross between them, belong
in `premise.md`.

### Rules for particular channels

Some channels follow conventions the bot cannot guess. `channel-rules.toml` in
the docs folder lets you state them, by channel name:

```toml
["side-stories"]
character_prefix = "Alternate-"   # names here mean an alternate version of each character
note = "Talk here is about the alternate versions of the characters."

["setting-notes"]
only = "world"              # setting lore: world notes only, no character sheets
world = "Minus One"         # file it under this world
```

`skip = true` leaves a channel unread. The file is created with a commented
template the first time the bot runs.

When a rule is added or edited, the bot applies it after its next read: it
re-reads only the channels the rule covers, takes back any text it had
attached to the wrong sheet, and removes notes that restate what now belongs
elsewhere. Where two versions of a character had shared a sheet it can also
ask the model to sort the remaining notes (`collate.tidy_with_model`). Sheets
are copied to `_superseded/` first, and every removal or move is listed in
`tidy-report.md`.

Three safeguards apply everywhere, with or without rules:

- A longer or prefixed name is a different character. Only a title may differ
  for two names to share a sheet ("Vex" and "Captain Vex").
- The person who posted a message is never taken to be its subject. A
  character is only recorded when the text, or the channel or thread it sits
  in, names them, or when they posted through a character proxy.
- `state/provenance.jsonl` records which channel each note came from, so later
  corrections can be exact.

Each sheet puts canon first, so when a prompt has to be cut to size it is the
roleplay observations that are dropped. Sheets are plain Markdown: edit them
by hand at any time, and add your own `## ` sections freely.

If `GUIDE_CHANNEL_ID` is set, the bot posts a Markdown digest of its notes to
that channel. The `[guide]` settings bound how often; inside those bounds it
posts when enough has changed to be worth reading.

## Commands

[COMMANDS.md](COMMANDS.md) explains every command and how the bot behaves in
roleplay, for everyone on the server; `/help` links to it from Discord.
Running the bot day to day (starting, stopping safely, keeping notes current)
is in [OPERATIONS.md](OPERATIONS.md). Where things are in the code, and how
to change them, is in [DEVELOPMENT.md](DEVELOPMENT.md).

The main ones, in brief. Changing settings requires the Manage Messages
permission.

| Command | Effect |
|---|---|
| `/rp respond <conversational, addressed, always, off>` | When to reply. `conversational` (default) also keeps an exchange going; `addressed` needs a mention, reply or name every time |
| `/rp length <auto, brief, short, medium, long>` | Set reply length; `auto` mirrors the scene |
| `/rp pin <character>` | Optional: force one character in this channel |
| `/rp unpin` | Go back to choosing the speaker from the scene |
| `/rp status` | Show this channel's setup |
| `/rp characters` | List characters with a sheet |
| `/collate` | Read new messages now and update the notes |
| `/guide` | Post the guide now |
| `/help` | A short list of the commands, and a link to the operating guide |
| `/version [number]` | The current version and its release notes, or those of an earlier version |
| `/add-version <number> [notes]` | Owner only: record a version and its release notes |

## Reply length and the time budget

`llm.max_seconds` is the target time for one reply. The bot measures how fast
the model reads and writes on this machine, and picks the longest length
preset that fits after reading whatever part of the prompt is new. The first
reply in a scene has to read the whole prompt and may overrun; later replies
in the same scene only read the new messages.

## Measuring speed and comparing models

`bench/probe_runtime.py` starts one llama.cpp build with one model and prints
load time, prompt/generation speed and how much it slows other programs:

```
.venv\Scripts\python bench\probe_runtime.py --exe C:/path/to/llama-server.exe --model C:/path/to/model.gguf --ngl auto
```

`bench/run_bench.py` plays the made-up scenes in `bench/scenarios.json`
through each model listed in `bench/candidates.local.toml` and writes one
Markdown report to `bench/results/`, using the same prompt builder and time
budget as the bot. The file format is described at the top of the script.
