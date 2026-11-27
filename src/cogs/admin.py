"""Owner-only housekeeping commands."""
from __future__ import annotations

import logging

from discord import Interaction, app_commands
from discord.ext import commands


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.logger = logging.getLogger(__name__)

    @app_commands.command(name="shutdown", description="Stop the bot safely (owner only).")
    async def shutdown(self, i: Interaction) -> None:
        if i.user.id != self.bot.dev_id:
            await i.response.send_message("-# Only the bot's owner can do that.", ephemeral=True)
            return
        await i.response.send_message(
            "-# Shutting down. Progress is saved after every batch, so nothing read so far is lost.", ephemeral=True)
        self.logger.info("Shutdown requested from Discord")
        await self.bot.close()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Admin(bot))
