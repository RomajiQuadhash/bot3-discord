"""A short reminder of the commands, and a link to the written guide. The list itself is in rp.helptext."""
from __future__ import annotations

from discord import Interaction, app_commands
from discord.ext import commands

import access
import sharing
from rp import helptext


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="help", description="What this bot's commands do, and where the full guide is.")
    async def show_help(self, i: Interaction) -> None:
        url = getattr(getattr(self.bot.settings, "help", None), "url", "")
        # Angle brackets keep Discord from adding a large preview under the link.
        guide = f"The full guide, with every command explained: <{url}>" if url else ""
        text = helptext.build(guide, dm=access.in_dm(i), owner=i.user.id == self.bot.dev_id)
        await sharing.send_private(self.bot, i, text, "/help")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Help(bot))
