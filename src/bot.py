from __future__ import annotations

import asyncio
import contextlib
import logging
import logging.handlers
import sys
from pathlib import Path

import coloredlogs
import discord
from decouple import Csv, config
from discord.ext import commands

import sharing
from rp import content
import access
from services import host_events, keep_awake
from services.folding import Folding, ModelLock
from services.llama_server import LlamaServer, LlamaServerConfig
from services.llm import ChatBackend, DeepSeekBackend, GenParams, LlamaCppBackend, in_the_clear
from settings import load_settings, resolve_path

SRC_DIR = Path(__file__).resolve().parent


class Bot(commands.Bot):
    def __init__(self) -> None:
        self._setup_logging()
        self.settings = load_settings()
        self._log_to_file()
        self.dev_id = config("DEV_ID", cast=int)
        self.guild_id = config("GUILD_ID", cast=int)
        # RP_CHANNEL_IDS is a list of channels, or "all" for every channel in
        # the server except the excluded ones and the canon channels.
        rp_setting = config("RP_CHANNEL_IDS", default="").strip()
        self.rp_everywhere = rp_setting.lower() in ("all", "*")
        self.rp_channel_ids = set() if self.rp_everywhere else self._id_set("RP_CHANNEL_IDS")
        # Channels, threads or whole categories the bot never speaks in or reads.
        self.excluded_ids = self._id_set("EXCLUDED_CHANNEL_IDS")
        # Where the bot posts its own status lines. It never roleplays or
        # learns there, so it counts as excluded.
        status = self._id_set("STATUS_CHANNEL_ID")
        self.status_channel_id = min(status) if status else 0
        self.excluded_ids |= status
        self.canon_channel_ids = self._id_set("CANON_CHANNEL_IDS")
        # Extra channels to learn from without speaking in them; "all" works here too.
        lore_setting = config("LORE_CHANNEL_IDS", default="").strip()
        self.lore_everywhere = lore_setting.lower() in ("all", "*")
        self.lore_channel_ids = set() if self.lore_everywhere else self._id_set("LORE_CHANNEL_IDS")
        # People who may roleplay with the bot in direct messages. Empty means
        # any member of the server, when direct messages are turned on at all.
        self.dm_allowed_ids = self._id_set("DM_ALLOWED_IDS")
        self.llm: ChatBackend | None = None
        # The model that takes the notes: the same one, unless settings name a server for it.
        self.notes_llm: ChatBackend | None = None
        # The model serves one request at a time; replies and collation share it.
        # Taking it also pauses Folding@home, where that is turned on.
        fold = getattr(self.settings, "folding", None)
        self.folding = (
            Folding(fold.host, fold.port, fold.resume_after_seconds) if fold is not None and fold.enabled else None
        )
        self.llm_lock = ModelLock(self.folding)
        # Replies outrank background work: reply_wanted is set while any reply
        # is waiting for or using the model, replies_idle while none is.
        self._replies_pending = 0
        self.reply_wanted = asyncio.Event()
        self.replies_idle = asyncio.Event()
        self.replies_idle.set()
        self._llama_server: LlamaServer | None = None

        # Message content is the only privileged intent the bot needs.
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(
            command_prefix=":",
            intents=intents,
            case_insensitive=True,
            description="A roleplay partner.",
            # Commands are offered in the bot's server and in direct messages
            # with it, and nowhere else: not in group chats, and not as an app
            # a person attaches to their own account.
            tree_cls=access.Tree,
            allowed_contexts=discord.app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=False),
            allowed_installs=discord.app_commands.AppInstallationType(guild=True, user=False),
        )

    @staticmethod
    def _id_set(name: str) -> set[int]:
        entries = [x for x in config(name, default="", cast=Csv()) if x]
        bad = [x for x in entries if not x.isdigit()]
        if bad:
            raise ValueError(
                f"{len(bad)} of the {len(entries)} entries in {name} in .env "
                "are not numeric IDs. Use comma-separated IDs"
                + (", or the single word all." if name in ("RP_CHANNEL_IDS", "LORE_CHANNEL_IDS") else ".")
            )
        return {int(x) for x in entries}

    @contextlib.contextmanager
    def reply_priority(self):
        """Hold this while generating a reply, so background model work steps aside."""
        self._replies_pending += 1
        self.reply_wanted.set()
        self.replies_idle.clear()
        try:
            yield
        finally:
            self._replies_pending -= 1
            if not self._replies_pending:
                self.reply_wanted.clear()
                self.replies_idle.set()

    def notice_channel(self):
        """Where status lines go: the status channel if set, else the first
        listed roleplay channel, else the guide channel, else nowhere."""
        guide = config("GUIDE_CHANNEL_ID", default=0, cast=lambda v: int(v) if v else 0)
        for channel_id in (self.status_channel_id, min(self.rp_channel_ids, default=0), guide):
            channel = self.get_channel(channel_id) if channel_id else None
            if channel is not None:
                return channel
        return None

    def is_excluded(self, channel) -> bool:
        """True for an excluded channel or thread, or anything inside an excluded one."""
        related = {
            channel.id,
            getattr(channel, "parent_id", None),
            getattr(channel, "category_id", None),
        }
        return bool(related & self.excluded_ids)

    def is_open_channel(self, channel) -> bool:
        """What "all" means: not excluded, and not a canon channel or inside a canon category.

        Canon channels hold descriptions, not scenes.
        """
        if self.is_excluded(channel):
            return False
        related = {
            channel.id,
            getattr(channel, "parent_id", None),
            getattr(channel, "category_id", None),
        }
        return not (related & self.canon_channel_ids)

    @staticmethod
    def place_kinds(channel) -> set[str]:
        """What kind of place a channel is, in the words the content setting uses."""
        kinds = set()
        if isinstance(channel, (discord.DMChannel, discord.GroupChannel)):
            kinds.add("dms")
        if isinstance(channel, discord.Thread):
            kinds.add("threads")
        age_restricted = getattr(channel, "is_nsfw", None)
        if callable(age_restricted) and age_restricted():
            kinds.add("age_restricted")
        return kinds

    def restricted_allowed(self, channel, override: str = "") -> bool:
        """May notes marked restricted be used in this channel? `override` is the channel's own setting."""
        return content.allowed_here(
            self.place_kinds(channel), list(self.settings.content.allow_restricted_in), override
        )

    def world_of(self, channel) -> str:
        """The world a channel or thread belongs to: the name of its channel group.

        A group counts as a world only if roleplay can happen somewhere in it,
        so a group holding nothing but description channels is not one.
        """
        if not self.settings.rp.worlds_from_categories:
            return ""
        category = getattr(channel, "category", None)
        if category is None:
            return ""
        members = [*category.text_channels, *category.forums]
        return category.name if any(self.is_open_channel(c) for c in members) else ""

    def is_rp_channel(self, channel) -> bool:
        """May the bot roleplay in this channel or thread?"""
        if self.rp_everywhere:
            return self.is_open_channel(channel)
        own = {channel.id, getattr(channel, "parent_id", None)}
        return not self.is_excluded(channel) and bool(own & self.rp_channel_ids)

    def _setup_logging(self) -> None:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
        self.logger = logging.getLogger(__name__)
        coloredlogs.install(level="INFO", logger=self.logger)

    def _log_to_file(self) -> None:
        """Keep a copy of the log in the docs folder, whatever window the bot runs in.

        The log holds counts, timings and errors, never message text.
        """
        folder = resolve_path(self.settings.paths.docs_dir) / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            folder / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(handler)

    async def setup_hook(self) -> None:
        # Buttons under answers sent before this start must still work.
        self.add_dynamic_items(sharing.ShareButton)
        if self.settings.host.keep_awake:
            if keep_awake.hold():
                self.logger.info("Keeping the PC from sleeping when idle while the bot runs")
            elif sys.platform == "win32":
                self.logger.warning("Windows refused the request to stay awake; the PC may sleep when idle")
        # Whenever the bot stops being reachable it should also stop looking
        # online in Discord. A clean stop does that by itself; these cover the
        # ways of stopping that are not clean, and the PC going to sleep.
        host_events.watch(asyncio.get_running_loop(), self.close, self._show_offline, self._show_online)
        self._stop_watch = asyncio.create_task(self._watch_for_stop_request())
        await self._start_llm()
        self._start_notes_llm()
        await self._load_extensions()

    async def _start_llm(self) -> None:
        backend = self.settings.llm.backend
        if backend == "deepseek":
            key = config("DEEPSEEK_API_KEY", default="")
            if not key:
                raise ValueError("llm.backend is 'deepseek' but DEEPSEEK_API_KEY is empty in .env")
            deepseek = self.settings.deepseek
            self.logger.warning(
                "Using the DeepSeek API: prompts, including server messages, leave this machine."
            )
            self.llm = DeepSeekBackend(key, deepseek.model, deepseek.base_url)
            return
        if backend != "local":
            raise ValueError(f"Unknown llm.backend: {backend!r}")

        llama = self.settings.llama
        model = resolve_path(llama.model)
        if llama.external_url:
            self.logger.info(f"Using llama-server already running at {llama.external_url}")
            self.llm = LlamaCppBackend(llama.external_url, model=model.stem)
            return

        server_config = LlamaServerConfig(
            exe=resolve_path(llama.server_exe),
            model=model,
            ctx_size=llama.ctx_size,
            gpu_layers=str(llama.gpu_layers),
            threads=llama.threads,
            port=llama.port,
            extra_args=list(llama.extra_args),
            low_priority=llama.low_priority,
            log_path=resolve_path(self.settings.paths.docs_dir) / "logs" / "llama-server.log",
        )
        self.logger.info(f"Loading {model.name} ...")
        self._llama_server = LlamaServer(server_config)
        if self.folding:
            await self.folding.busy()  # loading and the speed check want the processor
        seconds = await self._llama_server.start()
        self.logger.info(f"Model ready in {seconds:.0f}s")
        self.llm = LlamaCppBackend(server_config.base_url, model=model.stem)
        await self._warm_up()
        if self.folding:
            self.folding.idle()  # nothing may ask for the model for hours

    def _start_notes_llm(self) -> None:
        """Note-taking uses the reply model unless a llama-server of its own is named for it."""
        notes = getattr(self.settings, "notes_llm", None)
        url = (notes.url or "").strip() if notes is not None else ""
        if not url:
            self.notes_llm = self.llm
            return
        name = notes.model or "its own model"
        self.notes_llm = LlamaCppBackend(
            url, model=name, timeout=notes.timeout_seconds, api_key=config("NOTES_LLM_API_KEY", default="")
        )
        self.logger.info(f"Notes are taken by {name}, on the llama-server at {url}")
        if in_the_clear(url):
            self.logger.warning(
                "That address is on another machine and is not https: everything the bot reads would "
                "cross the network unencrypted. Reach the server through an SSH tunnel or a private network."
            )

    async def _warm_up(self) -> None:
        """Generate a few tokens so the first real reply is budgeted from a measured speed.

        Also catches a bad load: a model that loads while the GPU is crowded is
        pushed into shared memory and stays slow until llama-server restarts.
        """
        result = await self.llm.chat(
            [{"role": "user", "content": "Count from one to forty in words."}],
            GenParams(max_tokens=48, temperature=0.0),
        )
        speed = result.tokens_per_second or 0.0
        self.logger.info(f"Model writes at {speed:.1f} tokens/s")
        floor = self.settings.llama.min_write_tps
        if floor and speed < floor:
            self.logger.warning(
                f"That is below the {floor} tokens/s expected on this machine. If another "
                "program was using the GPU while the model loaded, close it and restart the bot."
            )

    async def _load_extensions(self) -> None:
        for cog_file in (SRC_DIR / "cogs").glob("*.py"):
            if cog_file.name == "__init__.py":
                continue
            try:
                await self.load_extension(f"cogs.{cog_file.stem}")
                self.logger.info(f"Loaded extension: {cog_file.stem}")
            except Exception as e:
                self.logger.error(f"Failed to load {cog_file.stem}: {e}")

        await self._sync_commands()

    async def _sync_commands(self) -> None:
        # Commands are registered once, with Discord itself, which is the only
        # kind of registration that shows in a direct message. access.Tree
        # decides who may run them and where.
        try:
            synced = await self.tree.sync()
            # Read from what was sent: Discord's answer to a sync does not
            # reliably say where each command is offered.
            dm_channel = discord.app_commands.AppCommandContext.DM_CHANNEL
            in_dms = sorted(
                c.name for c in self.tree.get_commands() if dm_channel in (c.to_dict(self.tree).get("contexts") or [])
            )
            self.logger.info(
                f"Synced {len(synced)} application commands; offered in direct messages too: {', '.join(in_dms) or 'none'}"
            )
        except discord.HTTPException as e:
            self.logger.error(f"Failed to sync commands: {e}")
            return
        # Earlier versions registered the commands to the server alone. Those
        # copies are taken away, or every command would show twice there.
        guild = discord.Object(id=self.guild_id)
        try:
            self.tree.clear_commands(guild=guild)
            await self.tree.sync(guild=guild)
        except discord.Forbidden:
            self.logger.error(
                "Could not tidy the server's own copies of the slash commands: the bot is not in the "
                "server, or was invited without the applications.commands scope. Replies still work."
            )
        except discord.HTTPException as e:
            self.logger.error(f"Failed to tidy the server's own copies of the commands: {e}")

    async def _show_online(self) -> None:
        if self.is_closed() or self.ws is None:
            return
        try:
            await self.change_presence(
                status=discord.Status.online,
                # A custom status shows its text exactly as written. A "playing"
                # activity leaves the "Playing" label up to each Discord client,
                # and current clients show only the name.
                activity=discord.CustomActivity(name="Playing: a part"),
            )
        except Exception:
            # The connection is down, as after a long sleep. Reconnecting
            # brings on_ready or on_resumed, which call this again.
            pass

    async def _show_offline(self) -> None:
        """Look offline while still connected, for the moments before the PC sleeps."""
        if self.is_closed() or self.ws is None:
            return
        try:
            await self.change_presence(status=discord.Status.invisible)
        except Exception:
            pass

    async def on_resumed(self) -> None:
        # A connection picked up where it left off keeps whatever status was
        # last sent, which may be the "offline" sent before a sleep.
        await self._show_online()

    def _stop_request_path(self) -> Path:
        return resolve_path(self.settings.paths.docs_dir) / "state" / "stop-request"

    async def _watch_for_stop_request(self) -> None:
        """Stop cleanly when stop.bat asks, so a scripted stop need not kill the process."""
        path = self._stop_request_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)  # one left over from before this start
        while not self.is_closed():
            await asyncio.sleep(2)
            if path.exists():
                path.unlink(missing_ok=True)
                self.logger.info("Stop requested by stop.bat")
                await self.close()
                return

    async def on_ready(self) -> None:
        await self._show_online()
        self.logger.info(f"Bot is ready! Logged in as {self.user} (ID: {self.user.id})")
        self._check_access()
        await self._leave_other_servers()

    async def _leave_other_servers(self) -> int:
        """Leave every server but the one in GUILD_ID. Returns how many were left.

        What the bot knows is one server's setting, so it has no business in
        another. It only leaves while it can see its own server: if GUILD_ID
        is wrong, the server it would be walking out of may be the right one.
        """
        section = getattr(self.settings, "server", None)
        if not getattr(section, "leave_other_servers", True):
            return 0
        others = [guild for guild in self.guilds if guild.id != self.guild_id]
        if not others:
            return 0
        if self.get_guild(self.guild_id) is None:
            self.logger.warning(
                f"In {len(others)} server(s), none of them the one in GUILD_ID. Not leaving any: check GUILD_ID first."
            )
            return 0
        left = 0
        for guild in others:
            try:
                await guild.leave()
                left += 1
                self.logger.warning(f"Left a server other than the one in GUILD_ID (server ID {guild.id})")
            except discord.HTTPException as error:
                self.logger.warning(f"Could not leave a server other than the one in GUILD_ID (ID {guild.id}): {error}")
        return left

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Finish setting up when the bot is invited while it is already running."""
        if guild.id != self.guild_id:
            if not await self._leave_other_servers():
                self.logger.warning("Joined a server other than the one in GUILD_ID; ignoring it")
            return
        self.logger.info("Joined the configured server")
        await self._sync_commands()
        self._check_access()
        self.dispatch("configured_server_joined")

    def _check_access(self) -> None:
        """Say plainly what is missing when the bot cannot reach its server or channels."""
        needed = discord.Permissions(
            view_channel=True,
            send_messages=True,
            send_messages_in_threads=True,
            read_message_history=True,
        )
        guild = self.get_guild(self.guild_id)
        if guild is None:
            invite = discord.utils.oauth_url(
                self.user.id, permissions=needed, scopes=("bot", "applications.commands")
            )
            self.logger.error(
                f"The bot is not a member of the server in GUILD_ID (it is in {len(self.guilds)} "
                f"server(s)). Check the ID, or invite the bot with this link: {invite}"
            )
            return
        if self.status_channel_id:
            status = guild.get_channel(self.status_channel_id)
            granted = status.permissions_for(guild.me) if status else None
            if status is None:
                self.logger.error(
                    "The status channel is not visible: wrong ID in STATUS_CHANNEL_ID, or the bot "
                    "lacks View Channel there. Status lines will go to the roleplay channel instead."
                )
            elif not granted.send_messages:
                self.logger.error("The bot can see the status channel but cannot send messages in it.")
            else:
                self.logger.info("Status channel is reachable; status lines will be posted there")
        if self.rp_everywhere:
            channels = [c for c in guild.text_channels if self.is_rp_channel(c)]
            usable = [
                c for c in channels
                if (p := c.permissions_for(guild.me)).view_channel
                and p.send_messages
                and p.read_message_history
            ]
            self.logger.info(
                f"Roleplay is on in every channel except {len(self.excluded_ids)} excluded and "
                f"{len(self.canon_channel_ids)} canon entries: {len(usable)} text channels usable, "
                f"{len(channels) - len(usable)} not visible or not writable for the bot"
            )
            return
        for number, channel_id in enumerate(sorted(self.rp_channel_ids), start=1):
            channel = guild.get_channel_or_thread(channel_id)
            if channel is None:
                self.logger.error(
                    f"Roleplay channel {number} of {len(self.rp_channel_ids)} is not visible: "
                    "wrong ID in RP_CHANNEL_IDS, or the bot lacks View Channel there."
                )
                continue
            granted = channel.permissions_for(guild.me)
            missing = [name for name, wanted in needed if wanted and not getattr(granted, name)]
            if missing:
                self.logger.error(
                    f"Roleplay channel {number} is missing permissions: {', '.join(missing)}"
                )
            else:
                self.logger.info(f"Roleplay channel {number} is reachable with the permissions needed")

    async def close(self) -> None:
        # Stopping is asked for more than once: by whatever started it, and
        # again by the library as the bot winds down. Everyone waits for the
        # same shutdown, so the program does not exit with part of it undone.
        if getattr(self, "_shutdown", None) is None:
            self._shutdown = asyncio.ensure_future(self._shut_down())
        await asyncio.shield(self._shutdown)

    async def _shut_down(self) -> None:
        keep_awake.release()
        if self.folding:
            await self.folding.stop()
        # Look offline first. It takes a moment, and when the window is being
        # closed there are only a few seconds before Windows ends the program.
        await self._show_offline()
        if self.llm:
            await self.llm.aclose()
        if self.notes_llm and self.notes_llm is not self.llm:
            await self.notes_llm.aclose()
        if self._llama_server:
            await self._llama_server.stop()
        # Closing the connection comes last: the library lets the program
        # exit as soon as it is closed, finished or not.
        await super().close()
        self.logger.info("The bot has stopped cleanly")


def main() -> None:
    try:
        bot = Bot()
    except ValueError as e:
        sys.exit(f"Configuration problem: {e}")
    token = config("DISCORD_TOKEN", default="")
    if not token:
        bot.logger.critical("DISCORD_TOKEN is empty. Fill it in .env first.")
        sys.exit(1)

    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        bot.logger.critical("Invalid Discord token provided")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        bot.logger.critical(
            "Enable 'Message Content Intent' for the bot in the Discord Developer Portal."
        )
        sys.exit(1)
    except Exception as e:
        bot.logger.critical(f"Failed to start bot: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
