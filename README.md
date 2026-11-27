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
| `world.md` | World notes |
| `characters/<name>.md` | One sheet per character, starting with a `# Name` heading |
| `state/channels.json` | Which character the bot plays in which channel |
| `state/checkpoint.json` | Last message read in each channel and thread |
| `output/rp_output.md` | Every reply the bot has written, with model and timing |

A character with no sheet can still be played; the bot improvises and stays
consistent with the scene.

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
  replies are not used as a source.

Each sheet puts canon first, so when a prompt has to be cut to size it is the
roleplay observations that are dropped. Sheets are plain Markdown: edit them
by hand at any time, and add your own `## ` sections freely.

If `GUIDE_CHANNEL_ID` is set, the bot posts a Markdown digest of its notes to
that channel. The `[guide]` settings bound how often; inside those bounds it
posts when enough has changed to be worth reading.

## Commands

All commands are under `/rp` and work in the channels listed in `RP_CHANNEL_IDS`.
Changing settings requires the Manage Messages permission.

| Command | Effect |
|---|---|
| `/rp play <character>` | Play a character in this channel |
| `/rp stop` | Stop roleplaying in this channel |
| `/rp length <auto, brief, short, medium, long>` | Set reply length; `auto` mirrors the scene |
| `/rp respond <addressed, always>` | Reply only when mentioned, replied to or named, or to every message |
| `/rp status` | Show this channel's setup |
| `/rp characters` | List characters with a sheet |
| `/collate` | Read new messages now and update the notes |
| `/guide` | Post the guide now |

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
