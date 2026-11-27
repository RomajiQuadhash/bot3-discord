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
| `output/rp_output.md` | Every reply the bot has written, with model and timing |

A character with no sheet can still be played; the bot improvises and stays
consistent with the scene.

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

## Measuring speed

`bench/probe_runtime.py` starts one llama.cpp build with one model and prints
load time and prompt/generation speed:

```
.venv\Scripts\python bench\probe_runtime.py --exe C:/path/to/llama-server.exe --model C:/path/to/model.gguf --ngl auto
```
