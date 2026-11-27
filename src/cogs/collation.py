"""Read the configured channels since the last checkpoint and update the docs.

Runs once when the bot wakes, then again on a timer. Each source (a channel
or a thread) has its own checkpoint, saved after every batch, so an
interrupted run resumes where it stopped.
"""
from __future__ import annotations

import asyncio
import logging

import discord
from decouple import config
from discord import Interaction, app_commands
from discord.ext import commands, tasks

from rp.collate import Collator, SourceMessage, chunk_messages
from rp.docs import DocsStore
from rp.progress import Progress, summary_line
from settings import resolve_path



class Collation(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings.collate
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.collator = Collator(self.docs, bot.llm, self.cfg)
        self.logger = logging.getLogger(__name__)
        self._running = asyncio.Lock()
        self._unreadable = 0
        self._wake_run_done = False
        self._progress: Progress | None = None
        self.last_totals: dict[str, int] = {}
        self.last_summary = "No collation run yet."

    def _sources(self) -> dict[str, list[int]]:
        """Channel IDs to read, by kind. Worked out on every run, so channels
        created since the last run are picked up."""
        bot = self.bot
        canon = sorted(bot.canon_channel_ids)
        learn_from_rp = self.cfg.include_rp_channels
        if bot.lore_everywhere or (learn_from_rp and bot.rp_everywhere):
            guild = bot.get_guild(bot.guild_id)
            everywhere = [*guild.text_channels, *guild.forums] if guild else []
            lore = [c.id for c in everywhere if bot.is_open_channel(c)]
        else:
            lore = sorted(bot.lore_channel_ids | (bot.rp_channel_ids if learn_from_rp else set()))
        # A channel listed as canon is never also read as roleplay.
        return {"canon": canon, "lore": [c for c in lore if c not in canon]}

    async def cog_load(self) -> None:
        if self.cfg.interval_minutes > 0:
            self.periodic.change_interval(minutes=self.cfg.interval_minutes)
            self.periodic.start()

    async def cog_unload(self) -> None:
        self.periodic.cancel()

    # The first run of the loop happens as soon as the bot is ready: that is
    # the catch-up on wake.
    @tasks.loop(minutes=30)
    async def periodic(self) -> None:
        try:
            await self.run()
            if not self._wake_run_done and self.last_totals.get("messages"):
                await self._announce_caught_up()
        except Exception:
            self.logger.exception("Collation run failed")
        finally:
            self._wake_run_done = True

    async def _announce_caught_up(self) -> None:
        """Say in the roleplay channel that the catch-up read has finished."""
        if not self.cfg.announce_catch_up:
            return
        bot = self.bot
        # With a list of roleplay channels, use the first; with "all" there is
        # no obvious place, so fall back to the guide channel if one is set.
        channel_id = min(bot.rp_channel_ids) if bot.rp_channel_ids else config(
            "GUIDE_CHANNEL_ID", default=0, cast=lambda v: int(v) if v else 0
        )
        channel = bot.get_channel(channel_id) if channel_id else None
        if channel is None:
            self.logger.info("Catch-up finished; no channel to announce it in")
            return
        totals = self.last_totals
        await channel.send(
            f"-# Finished reading the server: {totals['messages']} new messages from "
            f"{totals['sources']} channels and threads. I now have notes on "
            f"{len(self.docs.character_names())} characters"
            + (f" across {len(worlds)} worlds." if (worlds := self.docs.world_names()) else "."),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @periodic.before_loop
    async def _wait_until_ready(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_configured_server_joined(self) -> None:
        # Invited after start-up: do the catch-up read now rather than at the next tick.
        try:
            await self.run()
        except Exception:
            self.logger.exception("Collation run failed")

    # --- finding sources ----------------------------------------------------
    async def _expand(self, channel_id: int) -> list[discord.abc.Messageable]:
        """A configured ID plus every thread under it, archived ones included."""
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException as exc:
                self.logger.warning(f"Cannot open a configured channel: {exc}")
                return []
        if getattr(channel, "guild", None) is None or channel.guild.id != self.bot.guild_id:
            self.logger.warning("Skipping a configured channel outside the configured server")
            return []

        # A category stands for every text and forum channel inside it.
        if isinstance(channel, discord.CategoryChannel):
            members = [*channel.text_channels, *channel.forums]
        else:
            members = [channel]

        sources: list[discord.abc.Messageable] = []
        for member in members:
            if self.bot.is_excluded(member):
                continue
            access = member.permissions_for(member.guild.me)
            if not (access.view_channel and access.read_message_history):
                self._unreadable += 1
                continue
            if isinstance(member, (discord.TextChannel, discord.Thread)):
                sources.append(member)
            if isinstance(member, (discord.TextChannel, discord.ForumChannel)):
                sources.extend(member.threads)
                try:
                    async for thread in member.archived_threads(limit=None):
                        sources.append(thread)
                except discord.HTTPException as exc:
                    self.logger.warning(f"Cannot list archived threads: {exc}")
        return [s for s in sources if not self.bot.is_excluded(s)]

    async def _new_messages(self, source, kind: str) -> tuple[list[SourceMessage], int | None]:
        """Usable messages since the checkpoint, and the newest message ID seen at all."""
        last_seen = self.collator.checkpoint().get(str(source.id))
        after = discord.Object(id=last_seen) if last_seen else None
        # On the very first read of a roleplay channel, take only the recent tail.
        limit = self.cfg.first_run_lore_messages if (kind == "lore" and not after) else None
        messages: list[SourceMessage] = []
        newest: int | None = None
        world = self.bot.world_of(source)
        async for msg in source.history(limit=limit, after=after, oldest_first=after is not None):
            newest = max(newest or 0, msg.id)
            # The bot's own replies are never treated as a source of facts.
            if not msg.content or msg.author.id == self.bot.user.id:
                continue
            is_proxy = msg.webhook_id is not None
            if msg.author.bot and not is_proxy:
                continue
            messages.append(
                SourceMessage(
                    msg.id, source.name, msg.author.display_name, msg.clean_content, is_proxy, world
                )
            )
        messages.sort(key=lambda m: m.id)
        return messages, newest

    async def _ingest_politely(self, chunk: list[SourceMessage], kind: str) -> dict[str, int]:
        """Process one batch, giving way whenever a roleplay reply wants the model.

        A batch can take minutes on slow hardware. If a reply comes due meanwhile,
        the batch is abandoned (its checkpoint is not yet saved) and redone after.
        """
        while True:
            await self.bot.replies_idle.wait()
            async with self.bot.llm_lock:
                work = asyncio.create_task(self.collator.ingest(chunk, kind))
                interrupt = asyncio.create_task(self.bot.reply_wanted.wait())
                await asyncio.wait({work, interrupt}, return_when=asyncio.FIRST_COMPLETED)
                interrupt.cancel()
                if work.done():
                    return work.result()
                # Dropping the request makes llama-server stop generating.
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            if self._progress:
                self._progress.paused()
            self.logger.info("Paused note-taking to let a reply through")

    # --- the run ------------------------------------------------------------
    async def run(self) -> str:
        if self._running.locked():
            return "A collation run is already in progress."
        async with self._running:
            totals = {"messages": 0, "characters": 0, "world": 0, "sources": 0}
            self._unreadable = 0
            # The progress files describe the big read at start-up; a routine
            # check that finds nothing new leaves them alone.
            progress = Progress(self.docs.root)
            show = not self._wake_run_done
            progress.begin_survey() if show else progress.begin_survey_quietly()

            # First pass: fetch what is waiting everywhere, so the total is
            # known before the slow part starts. This uses no model time.
            waiting = []
            for kind, channel_ids in self._sources().items():
                for channel_id in channel_ids:
                    for source in await self._expand(channel_id):
                        try:
                            messages, newest = await self._new_messages(source, kind)
                        except discord.HTTPException as exc:
                            self.logger.warning(f"Cannot read a source: {exc}")
                            continue
                        progress.surveyed(kind, len(messages), sum(len(m.text) for m in messages), show)
                        if not messages:
                            # Nothing usable, but remember how far we have looked.
                            if newest:
                                self.collator.save_checkpoint(source.id, newest)
                            continue
                        waiting.append((kind, source, messages, newest))
            pending = sum(len(messages) for _, _, messages, _ in waiting)
            self.logger.info(f"Survey: {pending} new messages in {len(waiting)} channels or threads")
            show = show or pending > 0
            if show:
                progress.begin_reading()

            # Second pass: the model turns each batch into notes.
            self._progress = progress
            for kind, source, messages, newest in waiting:
                totals["sources"] += 1
                for chunk in chunk_messages(messages, self.cfg.chunk_chars):
                    added = await self._ingest_politely(chunk, kind)
                    self.collator.save_checkpoint(source.id, chunk[-1].id)
                    totals["messages"] += len(chunk)
                    totals["characters"] += added["characters"]
                    totals["world"] += added["world"]
                    progress.batch_done(
                        kind,
                        len(chunk),
                        sum(len(m.text) for m in chunk),
                        added,
                        len(self.docs.character_names()),
                        len(self.docs.world_names()),
                    )
                    self.logger.info(
                        f"Collated {totals['messages']} of {pending} messages "
                        f"(+{added['characters']} character notes, +{added['world']} world notes). "
                        + summary_line(progress.data)
                    )
                progress.source_done(kind)
                self.collator.save_checkpoint(source.id, newest)
            if show:
                progress.finish()
            self.last_summary = (
                f"Read {totals['messages']} new messages from {totals['sources']} channels or threads; "
                f"added {totals['characters']} character notes and {totals['world']} world notes."
            )
            if self._unreadable:
                self.last_summary += (
                    f" Skipped {self._unreadable} channels the bot cannot view or read history in."
                )
            self.logger.info(self.last_summary)
            self.last_totals = totals
            if totals["messages"]:
                self.bot.dispatch("docs_updated", totals)
            return self.last_summary

    @app_commands.command(name="collate", description="Read new messages now and update the notes.")
    async def collate(self, i: Interaction) -> None:
        if not (i.user.guild_permissions.manage_messages or i.user.id == self.bot.dev_id):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        await i.response.defer(ephemeral=True, thinking=True)
        summary = await self.run()
        await i.followup.send(f"-# {summary}", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Collation(bot))
