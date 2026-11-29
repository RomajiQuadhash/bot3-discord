"""Post the bot's current world/character guide to a channel, when worthwhile.

Off unless GUIDE_CHANNEL_ID is set in .env. How often it may post is bounded
by the [guide] settings; within those bounds the bot decides for itself from
how much its notes have changed.
"""
from __future__ import annotations

import io
import logging
import time

import discord
from decouple import config
from discord import Interaction, app_commands

import access
from discord.ext import commands, tasks

from rp.docs import DocsStore
from rp.guide import build_guide, load_state, save_state, should_post, split_for_discord
from settings import resolve_path


class Guide(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.settings.guide
        self.docs = DocsStore(resolve_path(bot.settings.paths.docs_dir))
        self.channel_id = config("GUIDE_CHANNEL_ID", default=0, cast=lambda v: int(v) if v else 0)
        self.state_path = self.docs.root / "state" / "guide.json"
        self.logger = logging.getLogger(__name__)

    async def cog_load(self) -> None:
        if self.channel_id:
            self.check.start()

    async def cog_unload(self) -> None:
        self.check.cancel()

    @commands.Cog.listener()
    async def on_docs_updated(self, totals: dict) -> None:
        state = load_state(self.state_path)
        state.pending_notes += totals.get("characters", 0) + totals.get("world", 0)
        save_state(self.state_path, state)

    @tasks.loop(minutes=30)
    async def check(self) -> None:
        try:
            if should_post(load_state(self.state_path), self.cfg):
                await self.post()
        except Exception:
            self.logger.exception("Guide check failed")

    @check.before_loop
    async def _wait_until_ready(self) -> None:
        await self.bot.wait_until_ready()

    async def post(self) -> str:
        channel = self.bot.get_channel(self.channel_id)
        if channel is None or channel.guild.id != self.bot.guild_id:
            return "The guide channel is not set or not in this server."
        text = build_guide(self.docs, self.cfg)
        if len(text) > self.cfg.max_inline_chars:
            # Long guides go up as one Markdown file rather than a wall of messages.
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename="guide.md")
            await channel.send("-# Updated world and character guide attached.", file=file)
        else:
            for piece in split_for_discord(text):
                await channel.send(piece, allowed_mentions=discord.AllowedMentions.none())
        state = load_state(self.state_path)
        state.last_post, state.pending_notes = time.time(), 0
        save_state(self.state_path, state)
        self.logger.info("Posted the guide")
        return "Guide posted."

    @app_commands.command(name="guide", description="Post the current world and character guide now.")
    async def guide(self, i: Interaction) -> None:
        if await access.server_only(i):
            return
        if not access.is_moderator(self.bot, i):
            await i.response.send_message("-# You do not have permission to do that.", ephemeral=True)
            return
        await i.response.defer(ephemeral=True, thinking=True)
        await i.followup.send(f"-# {await self.post()}", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Guide(bot))
