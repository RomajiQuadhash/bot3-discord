# bot3-discord (local roleplay fork)

[![tests](https://github.com/RomajiQuadhash/bot3-discord/actions/workflows/tests.yml/badge.svg?branch=official)](https://github.com/RomajiQuadhash/bot3-discord/actions/workflows/tests.yml)

A Discord roleplay partner that runs on your own PC. It reads your server's
world and characters for itself, works out from the scene who should speak,
and answers within a time budget on a mid-range graphics card. The model runs
through [llama.cpp](https://github.com/ggml-org/llama.cpp); no hosted API is
used by default.

Forked from [starsnatched/bot3-discord](https://github.com/starsnatched/bot3-discord)
and rebuilt around local roleplay.

## What it is built for

- **Modest hardware.** A 12B model on a 6 GB Intel Arc card that also drives
  the display, at about 6 tokens a second. Reply length is planned from the
  speed measured on your machine, so an answer lands inside the time you set
  (45 seconds by default). See [Reply length and the time budget](#reply-length-and-the-time-budget).
- **A PC you are also using.** The model runs at low priority on a fixed
  share of the card, and a roleplay reply interrupts the bot's background
  reading.
- **Learning the server without being told.** It reads your description
  channels and past roleplay into one Markdown sheet per character, picks up
  where it left off after being switched off, and is the only thing that
  reads the server. See [How the bot learns the server](#how-the-bot-learns-the-server).
- **No commands to roleplay.** Name a character and it answers as them,
  keeps the exchange going, and never speaks for a character a person is
  playing, including ones posted through proxy tools. See
  [Who speaks, and when](#who-speaks-and-when).
- **Servers with more than one world.** Each channel group is its own world,
  alternate versions of a character stay separate, and a character known by
  another name in one place can be folded into one sheet. See
  [Worlds](#worlds) and [Rules for particular channels](#rules-for-particular-channels).
- **Notes you can correct from Discord.** Remove, reword, move or merge what
  it has on file, with undo. Your corrections outrank what it gathered and
  survive a rebuild. See [COMMANDS.md](COMMANDS.md#correcting-its-notes).
- **Private scenes.** Optionally, members of the server can roleplay with it
  in a direct message, with commands to set the world or the speaker. Nothing from there reaches the shared notes or the reply log. See [OPERATIONS.md](OPERATIONS.md#roleplay-in-direct-messages).
- **Material that is not for every channel.** Notes can be restricted, one at
  a time, for a whole channel or world, or by the model's own judgement, and
  are then only used where the server allows: age-restricted channels,
  threads or direct messages. See
  [OPERATIONS.md](OPERATIONS.md#restricted-notes).
- **Showing what it has understood.** Ask it a question in plain words and
  it answers out of character from its notes, and says when they do not
  cover something. Tell it what was wrong and it proposes the changes to the
  notes behind that answer. See [COMMANDS.md](COMMANDS.md#asking-it-about-the-world).
- **Characters it knows little about.** A name and a scene are enough: it
  improvises, accepts whatever strange thing is dropped into the scene, and
  stays consistent with what has been said.

### In a scene

Nobody picks a character for the bot. With sheets on file for Wren and Rook,
and Sam playing Rook:

> **Dana:** Wren, is the lighthouse lamp still out?
>
> **Bot:** **Wren**<br>
> *She sets down the oil can and wipes her hands.* "Out since the storm. I
> have the new wick, but nobody will row me across."
>
> **Dana:** Then who lit it last night?
>
> **Bot:** **Wren**<br>
> "Not me. And I hold the only key."
>
> **Sam:** *Rook looks up from the lock he is filing.* "Don't look at me."

The bot answered as Wren because she was named, carried on with Dana without
being named again, and stayed silent after Sam's line: Rook has a sheet, but
a person is playing him.

## What it runs on

Developed and measured on one PC: an Intel Arc A380 (6 GB) that also drives
the display, 32 GB of RAM, Windows 11, llama.cpp's Vulkan build, and
the MN-12B-Mag-Mell-R1 model at Q4_K_M (`MN-12B-Mag-Mell-R1-Q4_K_M.gguf` from
[bartowski/MN-12B-Mag-Mell-R1-GGUF](https://huggingface.co/bartowski/MN-12B-Mag-Mell-R1-GGUF))
with an 8,192-token context.

| Where the model runs | Writing | Reading the prompt |
|---|---|---|
| Arc A380, 16 of the model's layers on the card | about 6 tokens/s | about 100 tokens/s |
| CPU only, 3 threads | 4 to 5 tokens/s | about 20 tokens/s |

Reading speed is what the card buys. The first reply in a scene has to read
the whole prompt, which is where a CPU-only setup falls behind.

A card that also drives the display has less free memory than its label
says: about 4.4 GB of the 6 here. Putting more of the model on the card than
fits makes it slower than the CPU, so `gpu_layers` is set by hand rather
than left on `auto`.

**Other graphics cards.** Nothing in the bot is specific to Intel or to
Vulkan. It starts whichever `llama-server` you point `server_exe` at, and
llama.cpp publishes builds for most hardware: Vulkan runs on Intel, AMD and
NVIDIA cards, and there are CUDA builds for NVIDIA and Metal builds for Macs.
Only the combination above has been tested. On different hardware, run
`bench/probe_runtime.py` first (see
[Measuring speed and comparing models](#measuring-speed-and-comparing-models))
to find a `gpu_layers` value that is fast and leaves the PC usable.

**A second model for the notes.** Note-taking can be given to a
`llama-server` of its own, with a larger model or on another machine such as
a rented GPU, while replies stay on the local model. It is off by default.
See [A model of its own for the notes](OPERATIONS.md#a-model-of-its-own-for-the-notes).

## What it is not

- One server per running copy, and one reply at a time. See
  [One bot, one server](#one-bot-one-server).
- Not quick on a first reply: reading a new scene can take longer than the
  time budget. Later replies in the same scene are faster.
- It does not notice edited or deleted messages until asked to re-read the
  descriptions with `/notes rebuild`.
- Tested on Windows only. `start.bat` and the low-priority setting are the
  only Windows-specific parts, but nothing else has been tried elsewhere.

## One bot, one server

**A running copy of this bot belongs to exactly one Discord server, and
should not be shared between servers.** Everything it knows is that
server's: the notes it takes are that setting's characters, worlds and
history, and it plays from them. Pointed at a second server it would play
the first server's characters there, and file the second server's roleplay
in with the first's.

So the bot is built to stay in its one server:

- It serves only the server named in `GUILD_ID`. Messages from any other
  server are ignored, and a command run in any other server is refused.
- It reads only that server's channels, and only the ones you list.
- In direct messages it answers only people who are members of that server,
  or only the people listed in `DM_ALLOWED_IDS` if you set that. It asks
  Discord whether the person is a member; anyone else gets one short
  refusal and is then ignored. Commands run in a direct message pass the
  same check, and the ones that work on the shared notes do not run there
  at all.
- If it finds itself in another server, at start-up or when someone adds
  it, it leaves, and says so in its log. It will not leave anything while it
  cannot see its own server, in case `GUILD_ID` is mistyped.
  `server.leave_other_servers = false` makes it stay and do nothing there.

Two things are yours to do:

- **Keep your bot account private.** In the Discord Developer Portal, under
  your application's *Bot* page (or *Installation*, on newer layouts), turn
  off **Public Bot**. Then nobody but you can add your bot to a server.
- **Do not hand out your docs folder or your `.env`.** The docs folder is
  your server's notes, and `.env` holds your bot's token.

**Someone who wants this bot for their own server runs their own copy:**
their own Discord application and token, their own PC, their own docs
folder. Nothing in this repository is specific to any one setting. The notes
live outside it and are never committed, so a fresh copy starts knowing
nothing and learns its own server.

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
| `premise.md` | The setting in a few paragraphs. You write this. |
| `world.md` | Notes on the setting as a whole |
| `worlds/<name>.md` | Notes on one world (one channel group) |
| `characters/<name>.md` | One sheet per character, starting with a `# Name` heading |
| `species/<name>.md` | One sheet per species: a kind of creature or people that some characters are. Known about, never played |
| `channel-rules.toml` | Conventions for particular channels, if any |
| `output/rp_output.md` | Every reply the bot has written, with model and timing |

The bot writes the notes and sheets itself, and they are plain Markdown you
can read and edit. Its checkpoints, logs and records of corrections sit
beside them in `state/` and `logs/`; [DEVELOPMENT.md](DEVELOPMENT.md) lists
every file. None of it is ever committed to git.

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
  character (`((...))`, `//`, `ooc`, or wholly in brackets), does not draw a
  reply. `---` pauses the roleplay for out-of-character talk and brings it
  back in a new scene, and `-|-` starts a new scene without a pause.
- It answers as whoever was named, or carries on as the character it was
  already voicing. When the scene does not make that clear, the model is given
  the characters present and chooses for itself, including a minor character
  of its own invention or a narrator.
- Any character a person is playing in the scene is off limits, even if the
  bot has a sheet for them. Posts made through character-proxy webhooks count
  as people, and so does writing what a character does: naming a character
  is not the same as speaking to them, and the bot answers as someone else
  or as a narrator.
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
  **Observed in roleplay**, and they never replace canon. Out-of-character
  talk there is left out. The bot's own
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

`skip = true` leaves a channel unread, and `restricted = true` marks what is
learned there as restricted. The file is created with a commented template
the first time the bot runs.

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

## Commands and guides

| Guide | For | Covers |
|---|---|---|
| [COMMANDS.md](COMMANDS.md) | Everyone on the server | How the bot behaves in roleplay, and every command. `/help` in Discord links here. |
| [OPERATIONS.md](OPERATIONS.md) | Whoever runs the bot | Starting, stopping safely, keeping its notes current, troubleshooting |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Whoever changes it | Where things are in the code and the docs folder, how to add to them, and the tests |

In brief: `/discuss` answers a plain question from the bot's notes, out of
character; `/rp` sets how the bot behaves in a channel; `/notes` corrects
what it has on file; `/collate` reads new messages now; `/version` shows
what changed; and `/help` lists them all. Answers are private, with a button
to show everyone.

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
